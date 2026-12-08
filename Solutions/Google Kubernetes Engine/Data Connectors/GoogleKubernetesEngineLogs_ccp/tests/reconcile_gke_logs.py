"""Reconcile one complete, bounded Cloud Logging window against Log Analytics."""
import argparse
from collections import Counter, defaultdict
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess

from generate_gke_logs import AUDIT_STAGE_KQL, ROUTES, fullnames, operation_stage


TABLES = sorted(set(ROUTES.values()))
MAX_ROWS = 50000
STAGES = {"FIRST", "LAST", "BOTH", "NONE"}
FIELDS = {"Kind", "ActualTable", "NameKey", "IdKey", "EventSecond", "OperationStage", "Copies", "DetailKeys"}


def event_second(value):
    timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if timestamp.tzinfo is None:
        raise ValueError("An event timestamp needs a timezone.")
    return timestamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def query(state, routes):
    names = ", ".join(map(json.dumps, routes))
    branches = []
    for table in TABLES:
        audit = table == "GKEAudit"
        cluster = "tostring(Resource.labels.cluster_name)" if audit else "ClusterName"
        location = "tostring(Resource.labels.location)" if audit else "Location"
        log_name = "logName" if audit else "LogName"
        stage = AUDIT_STAGE_KQL if audit else '"NONE"'
        branches.append(f"""({table}
    | where TimeGenerated >= t0 and TimeGenerated < t1
    | where {log_name} in ({names})
    | where {cluster} == {json.dumps(state['cluster'])} and {location} == {json.dumps(state['location'])}
    | project TimeGenerated, NameKey={log_name}, IdKey=InsertId, ActualTable="{table}", OperationStage={stage})""")
    union = ",\n".join(branches)
    return f"""let t0 = datetime({state['start']});
let t1 = datetime({state['end']});
let details = materialize(union
{union}
| summarize Copies=count() by ActualTable, NameKey, IdKey, OperationStage,
    EventSecond=format_datetime(TimeGenerated, 'yyyy-MM-ddTHH:mm:ss'));
union (details | extend Kind="row", DetailKeys=long(0)),
      (details | summarize Copies=sum(Copies), DetailKeys=count()
       | extend Kind="control", ActualTable="", NameKey="", IdKey="", EventSecond="", OperationStage="")
| project Kind, ActualTable, NameKey, IdKey, EventSecond, OperationStage, Copies, DetailKeys
"""


def prepare(args):
    state = json.loads(args.run.read_text(encoding="utf-8-sig"))
    for name in ("project", "cluster", "location"):
        if not re.fullmatch(r"[a-z0-9][-a-z0-9.]*", state.get(name) or ""):
            raise ValueError(f"Invalid {name} in run.json")
    for name in ("start", "end"):
        if not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", state.get(name) or ""):
            raise ValueError("Use the whole-second UTC timestamps from a completed run.")
        event_second(state[name])
    if state["start"] >= state["end"]:
        raise ValueError("Start must be before end.")
    if args.out.exists():
        raise ValueError("Choose a new --out directory; evidence is not overwritten.")

    routes = fullnames(state["project"])
    audit = [name for name, table in routes.items() if table == "GKEAudit"]

    def log_names(names):
        return "(" + " OR ".join(f"logName={json.dumps(name)}" for name in names) + ")"

    terms = [f'timestamp >= "{state["start"]}"', f'timestamp < "{state["end"]}"',
             f'resource.labels.cluster_name={json.dumps(state["cluster"])}',
             f'resource.labels.location={json.dumps(state["location"])}',
             f'((resource.type="k8s_cluster" AND {log_names(audit)}) OR '
             f'{log_names(name for name in routes if name not in audit)})']
    source_filter = " AND ".join(terms)
    raw = subprocess.check_output(
        ["gcloud", "logging", "read", source_filter, "--project", state["project"], "--order=asc",
         f"--limit={MAX_ROWS + 1}", "--format=json(logName,insertId,timestamp,operation)"], text=True
    )
    entries = json.loads(raw)
    if not isinstance(entries, list) or len(entries) > MAX_ROWS:
        raise ValueError("Incomplete or oversized source capture. Split the UTC window and rerun.")
    counts = Counter()
    for entry in entries:
        name, insert_id = entry.get("logName"), entry.get("insertId")
        if name not in routes or not isinstance(insert_id, str) or not insert_id:
            raise ValueError("Missing or invalid source key; cannot compare this window.")
        key = name, insert_id, event_second(entry["timestamp"]), operation_stage(routes[name], entry)
        counts[key] += 1
    manifest = {"scope": {key: state[key] for key in ("project", "location", "cluster", "start", "end")},
                "filter": source_filter, "readAt": datetime.now(timezone.utc).isoformat(),
                "source": [[*key, copies] for key, copies in sorted(counts.items())]}
    args.out.mkdir(parents=True)
    (args.out / "source.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    (args.out / "sentinel.kql").write_text(query(state, routes), encoding="utf-8")
    print(f"GCP: {len(entries)} entries, {len(counts)} keys. Query: {args.out / 'sentinel.kql'}")


def observed_rows(path, routes, scope):
    observed = defaultdict(Counter)
    control = None
    with path.open(encoding="utf-8-sig", newline="") as stream:
        data = csv.DictReader(stream) if path.suffix.lower() == ".csv" else json.load(stream)
        for row in data:
            if not isinstance(row, dict) or not FIELDS.issubset(row):
                raise ValueError("Use the complete CSV or Azure CLI JSON results of sentinel.kql.")
            copies = int(row["Copies"])
            if row["Kind"] == "control" and control is None:
                control = int(row["DetailKeys"]), copies
            elif row["Kind"] == "row":
                name, insert_id, second, stage = key = tuple(
                    row[field] for field in ("NameKey", "IdKey", "EventSecond", "OperationStage")
                )
                table = row["ActualTable"]
                if (name not in routes or not insert_id or table not in TABLES or copies < 1
                        or stage not in STAGES or table in observed[key]
                        or not (scope["start"][:-1] <= second < scope["end"][:-1])):
                    raise ValueError("Invalid, repeated, or out-of-scope LA detail row.")
                observed[key][table] = copies
            else:
                raise ValueError("Unexpected row kind or repeated control row.")
    totals = sum(map(len, observed.values())), sum(sum(counts.values()) for counts in observed.values())
    if control != totals:
        raise ValueError("LA control totals missing or inconsistent: export may be partial; no verdict.")
    return observed, totals[1]


def compare(args):
    manifest = json.loads((args.dir / "source.json").read_text(encoding="utf-8"))
    routes = fullnames(manifest["scope"]["project"])
    source = {(name, insert_id, second, stage): copies
              for name, insert_id, second, stage, copies in manifest["source"]}
    observed, total = observed_rows(args.result, routes, manifest["scope"])
    coverage = dict.fromkeys(routes, 0)
    stats = Counter()
    checked_at = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    output = args.dir / f"differences-{checked_at}.csv"
    with output.open("x", newline="", encoding="utf-8") as stream:
        writer = csv.writer(stream)
        writer.writerow(["logName", "insertId", "eventSecondUTC", "operationStage", "expectedTable",
                         "sourceCopies", "correctTableCopies", "wrongTableCounts", "flags"])
        for key in sorted(source.keys() | observed.keys()):
            name, _, _, _ = key
            table = routes[name]
            expected = source.get(key, 0)
            coverage[name] += expected
            actual = observed.get(key, {})
            correct = actual.get(table, 0)
            wrong = {target: copies for target, copies in actual.items() if target != table}
            flags = []
            if expected > 1:
                flags.append("SOURCE_KEY_REPEATED")
            if not expected:
                flags.append("LA_ONLY")
            elif not actual:
                flags.append("MISSING")
            elif correct < expected:
                flags.append("SHORT_IN_EXPECTED_TABLE")
            if wrong:
                flags.append("WRONG_TABLE")
            if expected and sum(actual.values()) > expected:
                flags.append("EXCESS_LA_COPIES")
            if flags:
                stats.update(flags)
                writer.writerow([*key, table, expected, correct, json.dumps(wrong), ";".join(flags)])

    print(f"GCP rows={sum(source.values())}; LA rows={total}; differences={output}")
    for name, copies in coverage.items():
        print(f"  {name.rsplit('/', 1)[-1]}: {copies} GCP rows")
    if stats:
        print("Flags (keys; flags can overlap):", dict(stats))
    missing_types = sum(not copies for copies in coverage.values())
    if missing_types:
        print(f"INCOMPLETE COVERAGE: {missing_types} of {len(routes)} log names have no source records.")
    if not stats and not missing_types:
        print("MATCH: every visible in-scope source key occurred once in its intended table; no LA-only keys.")
    return 2 if stats or missing_types else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    prep = sub.add_parser("prepare", help="Read visible in-scope GCP records and generate the LA query")
    prep.add_argument("--run", type=Path, required=True, help="Path to run.json")
    prep.add_argument("--out", type=Path, required=True, help="New evidence directory")
    diff = sub.add_parser("compare", help="Compare source evidence with a complete LA CSV or CLI JSON export")
    diff.add_argument("--dir", type=Path, required=True)
    diff.add_argument("--result", type=Path, required=True)
    args = parser.parse_args()
    try:
        raise SystemExit((prepare if args.action == "prepare" else compare)(args))
    except (ValueError, OSError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"Inconclusive: {exc}") from exc
