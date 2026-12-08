import gzip
import io
import json
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

from azure.core import MatchConditions
from azure.core.exceptions import ResourceExistsError

import GetMDBALogs as connector
from GetMDBALogs.execution_lock import ExecutionLock
from GetMDBALogs.job_state_table_store import JobStateTableStore


def connection(clusters=("a",)):
    return connector.MongoDbConnection(connector.ConfigStore(
        mdba_client_id="id", mdba_client_secret="secret", mdba_group_id="project",
        mdba_cluster_ids=list(clusters), mdba_access_logs_filter_type="all",
        azure_max_upload_threads="2",
    ))


class CheckpointTests(unittest.TestCase):
    def test_compare_and_swap_uses_entity_etag(self):
        table = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = table
        with patch.object(connector.job_state_table_store.TableClient, "from_connection_string", return_value=context):
            JobStateTableStore("connection", "JobState").replace("LastRead", "a", "data", "etag")
        self.assertEqual(table.update_entity.call_args.kwargs["etag"], "etag")
        self.assertEqual(table.update_entity.call_args.kwargs["match_condition"], MatchConditions.IfNotModified)

    def test_window_boundaries_and_same_second(self):
        conn = connection()
        lines = [
            {"t": {"$date": f"1970-01-01T00:01:{seconds}"}, "c": "ACCESS", "id": index}
            for index, seconds in enumerate(("39.999Z", "40.000Z", "40.999Z", "41.000Z"))
        ]
        raw = gzip.compress("\n".join(map(json.dumps, lines)).encode())

        response = MagicMock()
        response.__enter__.return_value = response
        response.raw = io.BytesIO(raw)
        response.status_code = 200
        with patch.object(conn, "get_access_token", return_value="token"), \
             patch.object(connector.requests, "get", return_value=response) as get:
            result = conn.get_cluster_logs("a", 100, 101)
        self.assertEqual([entry["id"] for entry in result["logs"]], [1, 2])
        self.assertIn("startDate=99&endDate=101", get.call_args.args[0])

    def test_success_checkpointed_while_another_fetch_is_running(self):
        conn = connection(("a", "b"))
        completed = threading.Event()
        state = MagicMock()
        state.get_last_update_time.return_value = (90, "etag")
        state._process_and_chunk_logs.side_effect = lambda logs: [logs] if logs else []
        state.put_last_update_time.side_effect = lambda *args: completed.set()
        lock = MagicMock()

        def fetch(cluster, start, end):
            if cluster == "b":
                if not completed.wait(3):
                    raise AssertionError("a was not checkpointed before b completed")
            return {"status": 200, "logs": [{"cluster": cluster}]}

        with patch.object(connector.time, "time", return_value=100), \
             patch.object(conn, "get_cluster_logs", side_effect=fetch), \
             patch.object(connector, "_upload_worker", return_value=True), \
             patch.object(connector, "EXECUTOR_TYPE", ThreadPoolExecutor):
            conn._run_windows(state, lock)
        self.assertEqual(state.put_last_update_time.call_count, 2)
        state.put_last_update_time.assert_any_call("a", 99, "etag")

    def test_failed_upload_does_not_checkpoint(self):
        conn = connection()
        state = MagicMock()
        state.get_last_update_time.return_value = (90, "etag")
        state._process_and_chunk_logs.return_value = [[1], [2]]
        with patch.object(connector.time, "time", return_value=100), \
             patch.object(conn, "get_cluster_logs", return_value={"status": 200, "logs": [1, 2]}), \
             patch.object(connector, "_upload_worker", side_effect=[True, False]), \
             patch.object(connector, "EXECUTOR_TYPE", ThreadPoolExecutor):
            with self.assertRaises(RuntimeError):
                conn._run_windows(state, MagicMock())
        state.put_last_update_time.assert_not_called()

    def test_failed_fetch_does_not_checkpoint(self):
        conn = connection()
        state = MagicMock()
        state.get_last_update_time.return_value = (90, "etag")
        with patch.object(connector.time, "time", return_value=100), \
             patch.object(conn, "get_cluster_logs", return_value={"status": "error", "error": "failed"}), \
             patch.object(connector, "EXECUTOR_TYPE", ThreadPoolExecutor):
            with self.assertRaises(RuntimeError):
                conn._run_windows(state, MagicMock())
        state.put_last_update_time.assert_not_called()

    def test_missing_timestamp_fails_window(self):
        conn = connection()
        raw = gzip.compress(b'{"c":"ACCESS","id":1}\n')
        response = MagicMock()
        response.__enter__.return_value = response
        response.raw = io.BytesIO(raw)
        response.status_code = 200
        with patch.object(conn, "get_access_token", return_value="token"), \
             patch.object(connector.requests, "get", return_value=response):
            self.assertEqual(conn.get_cluster_logs("a", 100, 101)["status"], "error")

    def test_empty_and_first_windows(self):
        conn = connection(("a", "b", "c"))
        state = MagicMock()
        state.get_last_update_time.side_effect = [(None, None), (90, "v1"), (99, "v2")]
        state._process_and_chunk_logs.return_value = []
        with patch.object(connector.time, "time", return_value=100), \
             patch.object(conn, "get_cluster_logs", return_value={"status": 200, "logs": []}) as fetch, \
             patch.object(connector, "EXECUTOR_TYPE", ThreadPoolExecutor):
            conn._run_windows(state, MagicMock())
        fetch.assert_called_once_with("b", 91, 100)
        state.put_last_update_time.assert_any_call("a", 99)
        state.put_last_update_time.assert_any_call("b", 99, "v1")
        self.assertEqual(state.put_last_update_time.call_count, 2)

    def test_lost_lease_prevents_checkpoint(self):
        conn = connection()
        state = MagicMock()
        state.get_last_update_time.return_value = (90, "etag")
        state._process_and_chunk_logs.return_value = []
        lock = MagicMock()
        lock.ensure_owned.side_effect = RuntimeError("lease lost")
        with patch.object(connector.time, "time", return_value=100), \
             patch.object(conn, "get_cluster_logs", return_value={"status": 200, "logs": []}), \
             patch.object(connector, "EXECUTOR_TYPE", ThreadPoolExecutor):
            with self.assertRaisesRegex(RuntimeError, "lease lost"):
                conn._run_windows(state, lock)
        state.put_last_update_time.assert_not_called()

    def test_duplicate_cluster_ids_are_removed(self):
        self.assertEqual(connector._parse_cluster_ids("a\nb\na"), ["a", "b"])


class LeaseTests(unittest.TestCase):
    @patch("GetMDBALogs.execution_lock.BlobServiceClient")
    def test_lease_acquired_and_released(self, service):
        container = service.from_connection_string.return_value.get_container_client.return_value
        container.create_container.side_effect = ResourceExistsError()
        blob = container.get_blob_client.return_value
        blob.upload_blob.side_effect = ResourceExistsError()
        lease = blob.acquire_lease.return_value
        with ExecutionLock("connection", "project") as lock:
            lock.ensure_owned()
        blob.acquire_lease.assert_called_once_with(lease_duration=60)
        lease.renew.assert_called_once()
        lease.release.assert_called_once()

    @patch("GetMDBALogs.execution_lock.BlobServiceClient")
    def test_lease_contention_fails_before_execution(self, service):
        blob = service.from_connection_string.return_value.get_container_client.return_value.get_blob_client.return_value
        blob.acquire_lease.side_effect = ResourceExistsError()
        with self.assertRaises(ResourceExistsError):
            with ExecutionLock("connection", "project"):
                self.fail("execution should not start")

    @patch("GetMDBALogs.execution_lock.BlobServiceClient")
    def test_renewal_error_prevents_progress(self, service):
        with ExecutionLock("connection", "project") as lock:
            lock.renewal_error = RuntimeError("renewal failed")
            with self.assertRaisesRegex(RuntimeError, "lease was lost"):
                lock.ensure_owned()


if __name__ == "__main__":
    unittest.main()
