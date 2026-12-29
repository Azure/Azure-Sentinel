"""Timer triggered function: ingest Censys risk events into Microsoft Sentinel."""
import datetime
import re
import time
from typing import Dict, List, Optional

import azure.functions as func

from ..SharedCode import consts
from ..SharedCode.censys_client import CensysClient
from ..SharedCode.checkpoint import Checkpoint, CheckpointManager, checkpoint_key
from ..SharedCode.exceptions import (CensysCursorExpired, CensysException, CensysPageTokenInvalid,
                                     CensysTimeBudgetReached)
from ..SharedCode.logger import applogger
from ..SharedCode.sentinel import SentinelIngestor
from ..SharedCode.suppliers import RiskStore, SupplierStore, resolve
from ..SharedCode.validation import Settings, load_settings

_RFC3339 = "%Y-%m-%dT%H:%M:%SZ"


def _supplier_ids(settings: Settings) -> Optional[List[str]]:
    """Look up the ids of the supplier names, once per run. Returns None when no supplier names are set.

    A supplier added to Censys later is used from the next run on, without reading its earlier events. A name that
    matches no supplier is a warning, not an error. An empty list means that no id was found at all.
    """
    if not settings.supplier_names:
        return None
    store = SupplierStore(settings.storage_connection, consts.SUPPLIERS_TABLE_NAME, settings.organization_id)
    ids, missing = resolve(settings.supplier_names, store.load())
    for name in missing:
        applogger.warning(f"{consts.LOG_PREFIX} ingest: supplier name '{name}' was not found "
                          "in the suppliers table, it is skipped")
    if len(ids) > consts.MAX_SUPPLIER_IDS:
        raise CensysException(f"The supplier names in SupplierNames match {len(ids)} suppliers, at most "
                              f"{consts.MAX_SUPPLIER_IDS} are allowed in one request. Enter fewer names.")
    return ids


def _risk_type_ids(settings: Settings) -> Optional[List[str]]:
    """Look up the ids of the risk names, once per run. Returns None when no risk names are set.

    Works like _supplier_ids: an unknown name is a warning, and an empty list means that no id was found at all.
    """
    if not settings.risk_names:
        return None
    store = RiskStore(settings.storage_connection, consts.RISKS_TABLE_NAME, settings.organization_id)
    ids, missing = resolve(settings.risk_names, store.load())
    for name in missing:
        applogger.warning(f"{consts.LOG_PREFIX} ingest: risk name '{name}' was not found "
                          "in the risks table, it is skipped")
    if len(ids) > consts.MAX_RISK_TYPE_IDS:
        raise CensysException(f"The risk names in RiskNames match {len(ids)} risks, at most "
                              f"{consts.MAX_RISK_TYPE_IDS} are allowed in one request. Enter fewer names.")
    return ids


def ingest(start: float) -> int:
    """Read every new event, upload it page by page and move the checkpoint after each page."""
    settings = load_settings()
    supplier_ids = _supplier_ids(settings)
    risk_type_ids = _risk_type_ids(settings)
    for setting, ids in (("SupplierNames", supplier_ids), ("RiskNames", risk_type_ids)):
        if ids is not None and not ids:
            applogger.warning(f"{consts.LOG_PREFIX} ingest: no id found for the names set in {setting}, "
                              "nothing is collected in this run. The next run tries again.")
            return 0
    filters = settings.filters(supplier_ids, risk_type_ids)
    # The suppliers and risks are not part of the checkpoint key. When their names are changed, collection continues
    # from the current checkpoint with the new ids, and the earlier events of a newly selected supplier or risk
    # are not collected.
    key_parts = [f"{k}={v}" for k, v in sorted(filters.items()) if k not in ("supplier_ids", "risk_type_ids")]
    key = checkpoint_key(settings.organization_id, *key_parts)
    manager = CheckpointManager(settings.storage_connection, consts.CHECKPOINT_TABLE_NAME)
    client = CensysClient(settings.api_token, settings.organization_id, deadline=start + consts.MAX_RUN_SECONDS,
                          hard_deadline=start + consts.HARD_LIMIT_SECONDS)
    ingestor = SentinelIngestor(settings.data_collection_endpoint, settings.data_collection_rule_id,
                                consts.STREAM_NAME, consts.SCOPE)

    state = _ReadState(manager.get(key))
    if state.checkpoint and state.checkpoint.inserted_at:
        unfinished = ", continuing an unfinished read" if state.checkpoint.page_token else ""
        applogger.info(f"{consts.LOG_PREFIX} ingest: continuing from checkpoint "
                       f"inserted_at={state.checkpoint.inserted_at} id={state.checkpoint.event_id}{unfinished}")
    else:
        # Save the start time right away. Otherwise a first run without events saves nothing, and with an empty
        # InitialStartTime the next run would start from a new current time and skip the events in between.
        state.checkpoint = Checkpoint(settings.start_time)
        manager.set(key, state.checkpoint)
        applogger.info(f"{consts.LOG_PREFIX} ingest: no checkpoint, starting from {settings.start_time}")

    expired = token_rejected = False
    while True:
        try:
            _read(client, ingestor, manager, key, filters, state)
            return state.total
        except CensysTimeBudgetReached:
            applogger.info(f"{consts.LOG_PREFIX} ingest: time budget of {consts.MAX_RUN_SECONDS} seconds reached "
                           f"after {state.total} events. The checkpoint is saved and the next run continues from it.")
            return state.total
        except CensysPageTokenInvalid:
            if token_rejected:
                raise
            token_rejected = True
            state.checkpoint = Checkpoint(state.checkpoint.inserted_at, state.checkpoint.event_id)
            manager.set(key, state.checkpoint)
            applogger.warning(f"{consts.LOG_PREFIX} ingest: the saved page token was rejected, for example because "
                              f"it expired. Starting a new read from inserted_at={state.checkpoint.inserted_at}")
        except CensysCursorExpired:
            if expired:
                raise
            expired = True
            window = datetime.timedelta(days=consts.RETENTION_DAYS)
            state.checkpoint = Checkpoint((datetime.datetime.now(datetime.timezone.utc) - window).strftime(_RFC3339))
            manager.set(key, state.checkpoint)
            applogger.warning(f"{consts.LOG_PREFIX} ingest: the checkpoint is older than the retention window, "
                              f"restarting from {state.checkpoint.inserted_at}")


class _ReadState:
    """The current checkpoint and the number of events ingested in this run, kept when a read stops early."""

    def __init__(self, checkpoint: Optional[Checkpoint]):
        self.checkpoint = checkpoint
        self.total = 0


def _read(client: CensysClient, ingestor: SentinelIngestor, manager: CheckpointManager, key: str,
          filters: Dict[str, str], state: _ReadState) -> None:
    """Read pages until the end of the data and save the checkpoint after every page, empty pages included.

    A read that was not finished by the previous run continues with its saved page token. While the read is not
    finished, the checkpoint keeps the next page token; when it ends, the start of the next read moves to the last
    event or to the time of the last request, whichever is later.
    """
    current = state.checkpoint
    if current.page_token:
        after_time, after_id, token = current.token_inserted_at, current.token_event_id, current.page_token
    else:
        after_time, after_id, token = current.inserted_at, current.event_id, None
    for page in client.iter_pages(after_time, after_id or None, filters, token):
        inserted_at, event_id = state.checkpoint.inserted_at, state.checkpoint.event_id
        if page.events:
            ingestor.upload(page.events)
            state.total += len(page.events)
            last = page.events[-1]
            if last.get("inserted_at") and last.get("id"):
                inserted_at, event_id = last["inserted_at"], last["id"]
            else:
                applogger.warning(f"{consts.LOG_PREFIX} ingest: last event of the page has no inserted_at "
                                  "or id, the position is not moved")
            applogger.info(f"{consts.LOG_PREFIX} ingest: ingested {len(page.events)} events, "
                           f"checkpoint inserted_at={inserted_at}")
        if page.next_page_token:
            state.checkpoint = Checkpoint(inserted_at, event_id, page.next_page_token, after_time, after_id or "")
        else:
            state.checkpoint = _after_end_of_read(Checkpoint(inserted_at, event_id), page.requested_at)
            applogger.info(f"{consts.LOG_PREFIX} ingest: reached the end of the data, the next read starts at "
                           f"inserted_at={state.checkpoint.inserted_at}")
        manager.set(key, state.checkpoint)


def _parse_time(value: str) -> Optional[datetime.datetime]:
    """Parse a UTC time such as 2026-12-22T10:35:42.34534Z (any number of fraction digits). None if invalid."""
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(?:Z|\+00:00)", value or "")
    if not match:
        return None
    moment = datetime.datetime.strptime(match.group(1), _RFC3339[:-1]).replace(tzinfo=datetime.timezone.utc)
    return moment + datetime.timedelta(microseconds=int((match.group(2) or "0")[:6].ljust(6, "0")))


def _after_end_of_read(position: Checkpoint, requested_at: datetime.datetime) -> Checkpoint:
    """Return where the next read starts after a finished read: the position, or the time of the last request.

    The API reads one page per time window up to the present, so without this a period without events would be
    read again by every run. requested_at is taken before the last request is sent, and the position never moves
    back.
    """
    current = _parse_time(position.inserted_at)
    if current is None or current >= requested_at:
        return Checkpoint(position.inserted_at, position.event_id)
    return Checkpoint(requested_at.strftime(_RFC3339))


def main(mytimer: func.TimerRequest) -> None:
    """Entry point called by the timer trigger."""
    start = time.time()
    applogger.info(f"{consts.LOG_PREFIX} main: start processing")
    if mytimer.past_due:
        applogger.info(f"{consts.LOG_PREFIX} main: the timer is past due")
    try:
        total = ingest(start)
    except CensysException as err:
        applogger.error(f"{consts.LOG_PREFIX} main: run failed: {err}")
        raise
    applogger.info(f"{consts.LOG_PREFIX} main: finished, {total} events ingested in {int(time.time() - start)} sec")
