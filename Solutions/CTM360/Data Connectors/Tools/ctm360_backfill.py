#!/usr/bin/env python3
"""Loads older CTM360 findings into Microsoft Sentinel, once.

The connectors collect findings from the moment you connect them. This script reads the time before that from the
CTM360 APIs and sends it through the data collection rules of the connectors, so old and new rows look the same.

    python3 ctm360_backfill.py --workspace <resource ID of the workspace> --days 30          # counts only
    python3 ctm360_backfill.py --workspace <resource ID of the workspace> --days 30 --send   # loads the findings

It needs Python 3.9 or later and the Azure CLI, signed in: Azure Cloud Shell has both. The CTM360 API key comes from
the environment variable CTM360_API_KEY, or the script asks for it. README.md of the solution has the full steps.
"""
import argparse
import getpass
import gzip
import hashlib
import http.client
import json
import os
import re
import shutil
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import NamedTuple, Optional

VERSION = "3.2.2"
HEADERS = {"Accept": "application/json", "User-Agent": f"CTM360-Sentinel/{VERSION} (Microsoft Sentinel integration)",
           "X-Integration": "ctm360-sentinel", "X-Integration-Version": VERSION,
           "X-Integration-Platform": "microsoft-sentinel"}
ARM = "https://management.azure.com"
INGESTION = "https://monitor.azure.com"
INGESTION_HOST = re.compile(r"https://[a-z0-9.-]+\.ingest\.monitor\.azure\.com", re.IGNORECASE)
WORKSPACE_ID = re.compile(r"/subscriptions/([0-9a-f-]{36})/resourceGroups/[^/]+/providers/"
                          r"Microsoft\.OperationalInsights/workspaces/[^/]+", re.IGNORECASE)
MAX_BATCH_BYTES = 900_000  # the Logs Ingestion API refuses calls above 1 MB, measured before compression
MAX_PAGES = 2000  # for one feed and one day
PARALLEL_FEEDS = 4
TOKEN_SECONDS = 240  # the Azure CLI can return a token with only 5 minutes left
TIMEOUT_SECONDS = 60
ATTEMPTS = 5
MAX_WAIT_SECONDS = 60
MAX_DAYS = 3650
RETRY_CODES = (408, 429, 500, 502, 503, 504)
MAX_DETAILS = 10  # the data collection rule keeps this many items of compromise_details when they are too large
CURRENT_TRANSFORM = "source | project TimeGenerated = now()"  # older versions start with: source | extend
OUR_RULES = re.compile(r"CTM360|HackerView|CBSLog|CBS_", re.IGNORECASE)


STOPPED = threading.Event()


class BackfillError(Exception):
    pass


class Feed(NamedTuple):
    stream: str
    url: str
    params: dict
    records: str = "hits"
    start: str = "date_from"
    end: str = "date_to"
    cursor_param: Optional[str] = "cursor"
    method: str = "GET"


def issues_feed(host, path, records, stream, module, **more):
    return Feed(stream, f"https://{host}.ctm360.com/api/v2/{path}/xsoar",
                {**more, "module_type": module, "order": "asc", "max_hits": "200", "paginate": "search_after"}, records)


def cbs(stream, module, **more):
    return issues_feed("cbs", "incidents", "hits", stream, module, **more)


def hackerview(stream, module):
    return issues_feed("hackerview", "issues", "issues", stream, module, date_field="@timestamp")


# Keep these requests the same as in the connectors' *_PollingConfig.json.
FEEDS = {
    "hackerview-lightscan": hackerview("Custom-HackerViewLog_Azure_1_CL", "lightscan"),
    "hackerview-deepscan": hackerview("Custom-HackerViewDeepScan_CL", "deepscan"),
    "cbs-incidents": cbs("Custom-CBSLog_Azure_1_CL", "incidents"),
    "cbs-malware-logs": cbs("Custom-CBS_MalwareLogs_CL", "malware_logs"),
    "cbs-breached-credentials": cbs("Custom-CBS_BreachedCredentials_CL", "breached_credentials"),
    "cbs-compromised-cards": cbs("Custom-CBS_CompromisedCards_CL", "compromised_cards"),
    "cbs-domain-infringement": cbs("Custom-CBS_DomainInfringement_CL", "domain_infringement"),
    "cbs-subdomain-infringement": cbs("Custom-CBS_SubdomainInfringement_CL", "subdomain_infringement"),
    "cbs-social-media-fraud": cbs("Custom-CBS_SocialMediaFraud_CL", "social_media_fraud"),
    "cbs-gambling-sites": cbs("Custom-CBS_GamblingSites_CL", "gambling_sites"),
    "cbs-money-mules": cbs("Custom-CBS_MoneyMules_CL", "money_mules", date_field="last_seen"),
    "dmarc": Feed("Custom-CTM360DMARC_CL", "https://dmarc.ctm360.com/api/notifications", {}, start="begin_time",
                  end="end_time", cursor_param=None, method="POST"),
}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect could send the API key or the token to another host."""

    def redirect_request(self, *args):
        return None


OPENER = urllib.request.build_opener(NoRedirect)


def retry_wait(error, attempt):
    header = error.headers.get("Retry-After", "") if isinstance(error, urllib.error.HTTPError) else ""
    return min(int(header) if header.isdigit() else 2 ** attempt, MAX_WAIT_SECONDS)


def call(request):
    """Sends the request and returns the JSON answer, or None for an empty one. Tries again after a passing problem."""
    host = urllib.parse.urlsplit(request.full_url).hostname
    for attempt in range(1, ATTEMPTS + 1):
        try:
            with OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
                body = response.read()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as error:
            if error.code not in RETRY_CODES or attempt == ATTEMPTS:
                raise BackfillError(explain(host, error)) from error
            wait = retry_wait(error, attempt)
        except json.JSONDecodeError as error:
            raise BackfillError(f"{host} sent an answer that is not JSON") from error
        except (OSError, http.client.HTTPException) as error:  # no connection, connection lost, or timeout
            if isinstance(getattr(error, "reason", None), ssl.SSLCertVerificationError):
                # Windows gets a root certificate only when one of its own programs needs it, Python does not ask for it
                raise BackfillError(f"the certificate of {host} could not be checked. On Windows, run curl.exe -I "
                                    f"https://{host} once, then start again: {printable(error.reason)}") from error
            if attempt == ATTEMPTS:
                raise BackfillError(f"cannot reach {host}: {type(error).__name__} {error}") from error
            wait = retry_wait(error, attempt)
        time.sleep(wait)


def printable(text):
    """Keeps control characters of remote text off the terminal."""
    return "".join(character if character.isprintable() else "?" for character in str(text))


def explain(host, error):
    if host.endswith(".ctm360.com"):
        hint = "check the CTM360 API key and that your subscription includes this feed" if error.code in (401, 403) \
            else "try again later"
    elif error.code == 401:
        hint = "the sign-in has expired: run az login"
    elif error.code == 403:
        hint = ("your account needs the role Monitoring Metrics Publisher on the resource group of the workspace; "
                "a new role can take 30 minutes to work") if host.endswith(".ingest.monitor.azure.com") \
            else "your account needs read access to the resource group of the workspace"
    else:
        hint = printable(error.read(300).decode(errors="replace"))
    return f"{host} answered HTTP {error.code}: {hint}"


# ---- CTM360 -----------------------------------------------------------------------------------------------------------

def feed_request(feed, key, start, end, cursor):
    params = {**feed.params, feed.start: int(start.timestamp() * 1000), feed.end: int(end.timestamp() * 1000)}
    if cursor:
        params = {**params, feed.cursor_param: cursor}
    headers = {**HEADERS, "api-key": key}
    if feed.method == "POST":
        return urllib.request.Request(feed.url, json.dumps(params).encode(),
                                      {**headers, "Content-Type": "application/json"}, method="POST")
    return urllib.request.Request(f"{feed.url}?{urllib.parse.urlencode(params)}", headers=headers)


def read_feed(feed, key, start, end):
    """Yields the records of the period, page by page."""
    cursor = None
    for _ in range(MAX_PAGES):
        answer = call(feed_request(feed, key, start, end, cursor))
        records = answer.get(feed.records) if isinstance(answer, dict) else None
        if not isinstance(records, list):
            raise BackfillError(f"the answer of CTM360 has no list '{feed.records}'")
        yield from records
        token = answer.get("next_cursor") if feed.cursor_param else None
        if not answer.get("has_more", bool(token and records)):
            return
        if not token or token == cursor:
            raise BackfillError("CTM360 announced more pages, but sent no new page token")
        cursor = token
    raise BackfillError(f"more than {MAX_PAGES} pages for one day")


# ---- Azure ------------------------------------------------------------------------------------------------------------

class Azure:
    """Tokens of the signed-in Azure CLI user. They are kept in memory only."""

    def __init__(self, subscription):
        self.subscription = subscription
        self.lock = threading.Lock()
        self.tokens = {}

    def token(self, resource):
        with self.lock:
            value, expires = self.tokens.get(resource, (None, 0))
            if time.monotonic() >= expires:
                value = self.new_token(resource)
                self.tokens = {**self.tokens, resource: (value, time.monotonic() + TOKEN_SECONDS)}
            return value

    def new_token(self, resource):
        az = shutil.which("az")
        if not az:
            raise BackfillError("the Azure CLI (az) was not found: use Azure Cloud Shell, or install it and run az login")
        result = subprocess.run([az, "account", "get-access-token", "--resource", resource, "--subscription",
                                 self.subscription, "--query", "accessToken", "--output", "tsv"],
                                capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
        if result.returncode or not result.stdout.strip():
            raise BackfillError("the Azure CLI gave no token. Run az login (in Cloud Shell: az login --use-device-code) and "
                                f"start again: {printable(result.stderr.strip()[:300])}")
        return result.stdout.strip()

    def get(self, resource_id, api_version):
        return call(urllib.request.Request(f"{ARM}{resource_id}?api-version={api_version}",
                                           headers={"Authorization": f"Bearer {self.token(ARM)}"}))

    def list(self, resource_id, api_version):
        answer = self.get(resource_id, api_version)
        items = answer["value"]
        while answer.get("nextLink"):
            link = urllib.parse.urlsplit(answer["nextLink"])
            if (link.scheme, link.hostname) != ("https", urllib.parse.urlsplit(ARM).hostname):
                raise BackfillError("Azure sent a next page on another host")
            answer = call(urllib.request.Request(answer["nextLink"],
                                                 headers={"Authorization": f"Bearer {self.token(ARM)}"}))
            items = items + answer["value"]
        return items

    def send(self, url, body):
        call(urllib.request.Request(url, gzip.compress(body), {
            "Authorization": f"Bearer {self.token(INGESTION)}", "Content-Type": "application/json",
            "Content-Encoding": "gzip"}, method="POST"))


class Target(NamedTuple):
    url: str
    columns: frozenset


def find_targets(azure, workspace):
    """The upload address and the columns of every stream that the connectors created for this workspace."""
    group = workspace.split("/providers/")[0]
    targets = {}
    for rule in azure.list(f"{group}/providers/Microsoft.Insights/dataCollectionRules", "2023-03-11"):
        properties = rule["properties"]
        declared = properties.get("streamDeclarations") or {}
        destinations = (properties.get("destinations") or {}).get("logAnalytics") or []
        # A rule of an older version has fewer columns: leave it out
        streams = {stream for flow in properties.get("dataFlows") or [] for stream in flow["streams"]
                   if (flow.get("transformKql") or "").startswith(CURRENT_TRANSFORM)}
        streams = streams & set(declared) & {feed.stream for feed in FEEDS.values()}
        if not streams or workspace.lower() not in [item["workspaceResourceId"].lower() for item in destinations]:
            continue
        endpoint = azure.get(properties["dataCollectionEndpointId"], "2023-03-11")["properties"]["logsIngestion"]["endpoint"]
        if not INGESTION_HOST.fullmatch(endpoint):
            raise BackfillError(f"unexpected address of the data collection endpoint: {printable(endpoint)}")
        for stream in streams:
            if stream in targets:
                raise BackfillError(f"two data collection rules accept {stream}: remove the one that is not in use")
            url = f"{endpoint}/dataCollectionRules/{properties['immutableId']}/streams/{stream}?api-version=2023-01-01"
            targets = {**targets, stream: Target(url, frozenset(column["name"] for column in declared[stream]["columns"]))}
    return targets


def enabled_rules(azure, workspace):
    rules = azure.list(f"{workspace}/providers/Microsoft.SecurityInsights/alertRules", "2024-09-01")
    return sorted(printable(rule["properties"]["displayName"]) for rule in rules
                  if rule["properties"].get("enabled") and OUR_RULES.search(rule["properties"].get("query") or ""))


# ---- Backfill ---------------------------------------------------------------------------------------------------------

def days_between(start, end):
    while start < end:
        yield start, min(start + timedelta(days=1), end)
        start += timedelta(days=1)


def batches(lines):
    """Groups encoded records into JSON arrays below the size limit."""
    batch, size = [], 0
    for line in lines:
        if batch and size + len(line) + 1 > MAX_BATCH_BYTES:
            yield b"[" + b",".join(batch) + b"]"
            batch, size = [], 0
        batch, size = batch + [line], size + len(line) + 1
    if batch:
        yield b"[" + b",".join(batch) + b"]"


def stored_part(record, columns):
    """Only the fields that the data collection rule reads."""
    return {name: value for name, value in record.items() if name in columns}


def encoded(part):
    """The record as sent. One that is over the size limit gets the short details that the data collection rule would store."""
    line = json.dumps(part).encode()
    details = part.get("compromise_details")
    if len(line) <= MAX_BATCH_BYTES or not isinstance(details, list):
        return line
    return json.dumps({**part, "compromise_details": [short_detail(item) if isinstance(item, dict) else item
                                                      for item in details[:MAX_DETAILS]]}).encode()


def short_detail(item):
    websites = item.get("clientAt")  # can be thousands
    return {**{name: value for name, value in item.items() if "cookie" not in name and name != "clientAt"},
            **({"clientAtCount": len(websites)} if isinstance(websites, list) else {})}


def read_day(feed, key, columns, start, end, seen):
    """Returns the encoded records that were not seen before, and how many are too large to send."""
    lines, too_large = [], 0
    for record in read_feed(feed, key, start, end):
        line = encoded(stored_part(record, columns))
        digest = hashlib.sha256(line).digest()
        if digest in seen:
            continue
        seen.add(digest)
        if len(line) > MAX_BATCH_BYTES:
            too_large += 1
        else:
            lines.append(line)
    return lines, too_large


def load_feed(name, key, columns, start, end, send):
    """Returns (records, bytes, records too large). send is None for a count."""
    seen, total, size, too_large = set(), 0, 0, 0  # seen: a record on the border of two days comes twice
    for day_start, day_end in days_between(start, end):
        try:
            if STOPPED.is_set():
                raise BackfillError("stopped")
            lines, left_out = read_day(FEEDS[name], key, columns, day_start, day_end, seen)
            for body in batches(lines) if send else ():
                send(body)
        except Exception as error:  # whatever happened, say where to continue
            reason = error if isinstance(error, BackfillError) else f"{type(error).__name__}: {printable(error)}"
            raise BackfillError(
                f"{reason}. Done: {total} records before {day_start:%Y-%m-%d %H:%M} UTC. To continue, replace --days, "
                f"--since, --until and --feeds with: --feeds {name} --since {day_start:%Y-%m-%dT%H:%M:%S} "
                f"--until {end:%Y-%m-%dT%H:%M:%S}") from error
        total, size, too_large = total + len(lines), size + sum(map(len, lines)), too_large + left_out
    return total, size, too_large


def run(args, key, azure):
    targets = find_targets(azure, args.workspace)
    missing = [name for name in args.feeds if FEEDS[name].stream not in targets]
    names = [name for name in args.feeds if name not in missing]
    for name in missing:
        print(f"SKIP  {name}: not connected with version 3.2.2 or later")
    if not names:
        raise BackfillError("none of these feeds is connected in this workspace")
    if args.send and not args.allow_alerts:
        rules = enabled_rules(azure, args.workspace)
        if rules:
            raise BackfillError("these rules would raise alerts for old findings: " + "; ".join(rules) +
                                ". Disable them first and enable them one hour after the end, or add --allow-alerts")

    def work(name):
        target = targets[FEEDS[name].stream]
        try:
            count, size, too_large = load_feed(name, key, target.columns, args.since, args.until,
                                               (lambda body: azure.send(target.url, body)) if args.send else None)
        except BackfillError as error:
            print(f"FAIL  {name}: {error}", flush=True)
            return None
        note = f", {too_large} too large for Azure and left out" if too_large else ""
        print(f"{'SENT' if args.send else 'FOUND'}  {name}: {count} records, {size / 1e6:.1f} MB{note}", flush=True)
        return count, size, too_large

    print(f"{args.since:%Y-%m-%d %H:%M} to {args.until:%Y-%m-%d %H:%M} UTC, {len(names)} feeds", flush=True)
    with ThreadPoolExecutor(PARALLEL_FEEDS) as pool:
        futures = [pool.submit(work, name) for name in names]
        try:
            results = [future.result() for future in futures]
        except KeyboardInterrupt:
            STOPPED.set()  # the waiting feeds still run, to print where to continue
            print("Stopping after the calls in progress...", flush=True)
            results = [future.result() for future in futures]
    done = [result for result in results if result]
    print(f"Total: {sum(result[0] for result in done)} records, {sum(result[1] for result in done) / 1e6:.1f} MB")
    if not args.send:
        print("Nothing was sent. Add --send to load these records.")
    return len(done) == len(names) and not any(result[2] for result in done)


def moment(text):
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as error:
        raise argparse.ArgumentTypeError("use a UTC time such as 2026-12-01 or 2026-12-01T08:00") from error
    return value.astimezone(timezone.utc) if value.tzinfo else value.replace(tzinfo=timezone.utc)


def positive(text):
    if not re.fullmatch(r"[0-9]{1,4}", text) or not 1 <= int(text) <= MAX_DAYS:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_DAYS}")
    return int(text)


def workspace_id(text):
    if not WORKSPACE_ID.fullmatch(text):
        raise argparse.ArgumentTypeError("use the Resource ID from the Properties page of the Log Analytics workspace")
    return text


def feed_names(text):
    names = text.split(",")
    unknown = [name for name in names if name not in FEEDS]
    if unknown:
        raise argparse.ArgumentTypeError(f"unknown: {', '.join(unknown)}. Choose from: {', '.join(FEEDS)}")
    return list(dict.fromkeys(names))


def parse(argv):
    parser = argparse.ArgumentParser(description="Loads older CTM360 findings into Microsoft Sentinel, once.")
    parser.add_argument("--workspace", type=workspace_id, required=True, help="resource ID of the Log Analytics workspace")
    period = parser.add_mutually_exclusive_group(required=True)
    period.add_argument("--days", type=positive, help="how many days to go back")
    period.add_argument("--since", type=moment, help="start of the period, UTC, instead of --days")
    parser.add_argument("--until", type=moment, help="end of the period, UTC (default: now)")
    parser.add_argument("--feeds", type=feed_names, default=list(FEEDS), help="comma-separated: " + ", ".join(FEEDS))
    parser.add_argument("--send", action="store_true", help="load the records; without it the script only counts them")
    parser.add_argument("--allow-alerts", action="store_true", help="send although CTM360 rules are enabled")
    args = parser.parse_args(argv)
    args.until = args.until or datetime.now(timezone.utc)
    args.since = args.since or args.until - timedelta(days=args.days)
    if args.since >= args.until:
        parser.error("the period ends before it starts")
    return args


def read_key():
    key = os.environ.get("CTM360_API_KEY", "").strip() or getpass.getpass("CTM360 API key (not shown): ").strip()
    if not re.fullmatch(r"[!-~]+", key):  # anything else would end up in the text of an HTTP library error
        raise BackfillError("the API key is empty or has characters that a key cannot have: copy it again")
    return key


def main(argv=None):
    args = parse(argv)
    try:
        azure = Azure(WORKSPACE_ID.fullmatch(args.workspace)[1])
        azure.token(INGESTION)  # shows a sign-in problem before the key is typed, and in a count too
        return 0 if run(args, read_key(), azure) else 1
    except (KeyboardInterrupt, EOFError):
        print("Stopped.", file=sys.stderr)
    except BackfillError as error:
        print(f"Stopped: {error}", file=sys.stderr)
    except (KeyError, TypeError, AttributeError, subprocess.SubprocessError, OSError) as error:
        print(f"Stopped: unexpected answer or problem of Azure ({type(error).__name__}: {printable(error)[:300]})", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
