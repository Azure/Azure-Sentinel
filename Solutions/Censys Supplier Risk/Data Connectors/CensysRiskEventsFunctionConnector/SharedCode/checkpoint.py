"""Checkpoint of the risk event collection, stored in an Azure Storage Table."""
import datetime
import hashlib
from dataclasses import dataclass
from typing import Optional

from azure.core.exceptions import ResourceNotFoundError
from azure.data.tables import TableServiceClient, UpdateMode

from .consts import CHECKPOINT_PARTITION_KEY, LOG_PREFIX
from .exceptions import CensysException
from .logger import applogger


def checkpoint_key(*parts: str) -> str:
    """Build a stable row key from the settings that define what is collected.

    A different organization or filter set (change types, severity, rapid response, risk type IDs) gets its own
    checkpoint, so changing one of them never skips events. The suppliers are not part of the key: changing the
    supplier names continues from the current checkpoint.
    """
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:32]


@dataclass
class Checkpoint:
    """Where the collection continues.

    inserted_at and event_id: the position to start a new read from (inserted_after_time and
    inserted_after_event_id). It is the last ingested event, the start time, or a time near the end of the last
    finished read. event_id is empty when the position is a time only.
    page_token: the next_page_token of a read that is not finished yet, or empty. The API returns one page per
    time window, so a read over a long period needs more than one run; the token lets the next run continue it.
    token_inserted_at and token_event_id: the inserted_after_time and inserted_after_event_id of that read.
    """
    inserted_at: str
    event_id: str = ""
    page_token: str = ""
    token_inserted_at: str = ""
    token_event_id: str = ""


class CheckpointManager:
    """Reads and writes the checkpoint."""

    def __init__(self, connection_string: str, table_name: str):
        """Create the table client, creating the table when needed."""
        self.table_name = table_name
        try:
            service = TableServiceClient.from_connection_string(conn_str=connection_string)
            self.table = service.create_table_if_not_exists(table_name)
        except Exception as err:
            applogger.error(f"{LOG_PREFIX} CheckpointManager.__init__: error accessing checkpoint table "
                            f"{table_name}: {err}")
            raise CensysException(f"Error accessing checkpoint table {table_name}: {err}")

    def get(self, row_key: str) -> Optional[Checkpoint]:
        """Return the checkpoint or None when no checkpoint exists. A row of an older version has no page token."""
        try:
            entity = self.table.get_entity(partition_key=CHECKPOINT_PARTITION_KEY, row_key=row_key)
            return Checkpoint(entity.get("InsertedAt") or "", entity.get("EventId") or "",
                              entity.get("PageToken") or "", entity.get("TokenInsertedAt") or "",
                              entity.get("TokenEventId") or "")
        except ResourceNotFoundError:
            return None
        except Exception as err:
            applogger.error(f"{LOG_PREFIX} CheckpointManager.get: error reading checkpoint: {err}")
            raise CensysException(f"Error reading checkpoint: {err}")

    def set(self, row_key: str, checkpoint: Checkpoint) -> None:
        """Store the checkpoint."""
        entity = {
            "PartitionKey": CHECKPOINT_PARTITION_KEY,
            "RowKey": row_key,
            "InsertedAt": checkpoint.inserted_at,
            "EventId": checkpoint.event_id,
            "PageToken": checkpoint.page_token,
            "TokenInsertedAt": checkpoint.token_inserted_at,
            "TokenEventId": checkpoint.token_event_id,
            "UpdatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        try:
            self.table.upsert_entity(mode=UpdateMode.REPLACE, entity=entity)
        except Exception as err:
            applogger.error(f"{LOG_PREFIX} CheckpointManager.set: error saving checkpoint: {err}")
            raise CensysException(f"Error saving checkpoint: {err}")
