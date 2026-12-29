"""Client for the Censys supply chain API (risk events and suppliers)."""
import datetime
import time
from typing import Dict, Iterator, List, NamedTuple, Optional

import requests

from . import consts
from .exceptions import (CensysAuthError, CensysCursorExpired, CensysException, CensysPageTokenInvalid,
                         CensysTimeBudgetReached)
from .logger import applogger


class EventsPage(NamedTuple):
    """One page of risk events with the token of the next page (None on the last page)."""
    events: List[dict]
    next_page_token: Optional[str]
    requested_at: datetime.datetime


class CensysClient:
    """Reads risk events and suppliers page by page, following the Censys cursor rules."""

    def __init__(self, api_token: str, organization_id: str, deadline: Optional[float] = None,
                 hard_deadline: Optional[float] = None, session: Optional[requests.Session] = None):
        """Create the client with a bearer token.

        deadline: no API call is started at or after this time (epoch seconds).
        hard_deadline: no API call is allowed to run past this time.
        """
        self.deadline = deadline
        self.hard_deadline = hard_deadline
        self.organization_id = organization_id
        self.session = session or requests.Session()
        self.session.headers.update({
            "Authorization": f"Bearer {api_token}",
            "Accept": "application/json",
            "User-Agent": f"{consts.USER_AGENT_PRODUCT}/{consts.CONNECTOR_VERSION}",
        })

    @staticmethod
    def _request_headers() -> Dict[str, str]:
        """Headers that change with every request: the current epoch time in seconds."""
        return {"ts": str(int(time.time()))}

    def _check_budget(self) -> None:
        """Stop the run when the time budget is used up, so that no new API call is started."""
        if self.deadline is not None and time.time() >= self.deadline:
            raise CensysTimeBudgetReached("Time budget reached, no further Censys API call is started.")

    def _wait(self, seconds: float) -> None:
        """Sleep, but never past the deadline."""
        if self.deadline is not None:
            seconds = min(seconds, max(0.0, self.deadline - time.time()))
        time.sleep(seconds)

    def _timeout(self) -> float:
        """Return the timeout of one request, which never lets the request run past the hard limit."""
        if self.hard_deadline is None:
            return consts.REQUEST_TIMEOUT
        return max(1.0, min(consts.REQUEST_TIMEOUT, self.hard_deadline - time.time()))

    def get_page(self, params: Dict[str, str], path: Optional[str] = None) -> dict:
        """GET one page, retrying throttling and transient server errors within the time budget."""
        path = path or consts.RISK_EVENTS_PATH
        url = consts.API_BASE_URL + path
        for attempt in range(1, consts.MAX_RETRIES + 1):
            self._check_budget()
            try:
                resp = self.session.get(url, params=params, headers=self._request_headers(),
                                        timeout=self._timeout())
            except requests.RequestException as err:
                applogger.warning(f"{consts.LOG_PREFIX} get_page: request error (attempt {attempt}): {err}")
                self._wait(min(2 ** attempt, 60))
                continue
            status = resp.status_code
            if status == 200:
                return self._read_response(resp, path, params)
            if status in (401, 403):
                raise CensysAuthError(f"Censys API rejected the request (HTTP {status}). "
                                      f"Check the CensysApiToken and OrganizationId settings: {resp.text[:300]}")
            if status == 404:
                raise CensysException("Censys returned 404: the organization has no default supply chain. "
                                      "Check the OrganizationId setting.")
            if status == 400 and params.get("page_token"):
                raise CensysPageTokenInvalid(f"Censys rejected the page token (HTTP 400): {resp.text[:300]}")
            if status == 410:
                raise CensysCursorExpired("The checkpoint is older than the Censys retention window (HTTP 410).")
            if status in (429, 500, 502, 503, 504):
                try:
                    wait = int(resp.headers.get("Retry-After", ""))
                except ValueError:
                    wait = 2 ** attempt
                applogger.warning(f"{consts.LOG_PREFIX} get_page: HTTP {status}, "
                                  f"retrying in {min(wait, 60)}s (attempt {attempt})")
                self._wait(min(wait, 60))
                continue
            raise CensysException(f"Censys API error (HTTP {status}): {resp.text[:300]}")
        raise CensysException(f"Censys API still failing after {consts.MAX_RETRIES} attempts.")

    @staticmethod
    def _read_response(resp: requests.Response, path: str, params: Dict[str, str]) -> dict:
        """Parse a successful response and log a short summary of the call."""
        try:
            body = resp.json()
        except ValueError:
            raise CensysException(f"Censys returned HTTP 200 with a body that is not valid JSON: {resp.text[:200]}")
        result = (body or {}).get("result") or {}
        key = {consts.RISK_EVENTS_PATH: "risk_events", consts.RISKS_PATH: "risks"}.get(path, "suppliers")
        count = len(result.get(key) or [])
        has_next = "yes" if result.get("next_page_token") else "no"
        applogger.info(f"{consts.LOG_PREFIX} get_page: API call GET {path} -> HTTP 200, "
                       f"{count} {key.replace('_', ' ')}, next_page_token={has_next}")
        shown = {k: ("<set>" if k == "page_token" else v) for k, v in params.items()}
        applogger.debug(f"{consts.LOG_PREFIX} get_page: request parameters {shown}")
        return body

    def iter_pages(self, inserted_after_time: str, inserted_after_event_id: Optional[str],
                   filters: Dict[str, str], page_token: Optional[str] = None) -> Iterator[EventsPage]:
        """Yield each page of events, oldest first, until the last page (no next_page_token).

        The API returns one page per time window, so a page can be empty while next_page_token is set: the
        read only ends when it reaches the present. Every page is yielded, empty ones included, with its
        next_page_token, so the caller can save the token and a later run can continue the same read.
        Every request of one read keeps the same inserted_after_time and inserted_after_event_id, as the API
        requires when page_token is used. page_token continues a read that a previous run saved.
        """
        base = {
            "organization_id": self.organization_id,
            "page_size": consts.PAGE_SIZE,
            "inserted_after_time": inserted_after_time,
        }
        if inserted_after_event_id:
            base["inserted_after_event_id"] = inserted_after_event_id
        base.update(filters)
        seen = set()
        while True:
            params = dict(base)
            if page_token:
                params["page_token"] = page_token
            requested_at = datetime.datetime.now(datetime.timezone.utc)
            result = (self.get_page(params) or {}).get("result") or {}
            page_token = result.get("next_page_token") or None
            yield EventsPage(result.get("risk_events") or [], page_token, requested_at)
            if not page_token:
                return
            if page_token in seen:
                raise CensysException("Censys returned the same risk events page token twice, stopping to avoid "
                                      "a loop.")
            seen.add(page_token)

    def iter_suppliers(self) -> Iterator[List[dict]]:
        """Yield each page of suppliers of the default supply chain until the last page (no next_page_token)."""
        base = {
            "organization_id": self.organization_id,
            "page_size": consts.SUPPLIERS_PAGE_SIZE,
            "order_by": "created_at_asc",
        }
        return self._iter_list(base, consts.SUPPLIERS_PATH, "suppliers")

    def iter_risks(self) -> Iterator[List[dict]]:
        """Yield each page of risks of the default supply chain until the last page (no next_page_token)."""
        base = {"organization_id": self.organization_id, "page_size": consts.RISKS_PAGE_SIZE}
        return self._iter_list(base, consts.RISKS_PATH, "risks")

    def _iter_list(self, base: Dict[str, str], path: str, key: str) -> Iterator[List[dict]]:
        """Yield the pages of a list endpoint. key is the result field holding the items."""
        page_token, seen = None, set()
        while True:
            params = dict(base)
            if page_token:
                params["page_token"] = page_token
            result = (self.get_page(params, path) or {}).get("result") or {}
            items = result.get(key) or []
            if items:
                yield items
            page_token = result.get("next_page_token")
            if not page_token:
                return
            if page_token in seen:
                raise CensysException(f"Censys returned the same {key} page token twice, stopping to avoid a loop.")
            seen.add(page_token)
