import importlib.util
import json
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import requests


MODULE_PATH = Path(__file__).resolve().parents[1] / "asim_ingestion_harness.py"
SPEC = importlib.util.spec_from_file_location(
    "asim_ingestion_harness", MODULE_PATH
)
HARNESS = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = HARNESS
SPEC.loader.exec_module(HARNESS)

from asim_ingestion.azure.common import build_fixture_snapshot


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self.payload = payload
        self.headers = headers or {}
        self.text = (
            ""
            if payload is None
            else json.dumps(payload, separators=(",", ":"))
        )

    def json(self):
        if self.payload is None:
            raise ValueError("No JSON body")
        return self.payload


class FakeSession:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append(
            {"method": method, "url": url, **kwargs}
        )
        if not self.responses:
            raise AssertionError(f"Unexpected request: {method} {url}")
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        if callable(response):
            return response(method, url, kwargs)
        return response


class DeadlineResponse:
    def __init__(self, clock, deadline, response):
        self.clock = clock
        self.deadline = deadline
        self.response = response

    def __call__(self, method, url, kwargs):
        self.clock.value = self.deadline
        return self.response


class FakeTokenProvider:
    def __init__(self):
        self.scopes = []

    def get_token(self, scope):
        self.scopes.append(scope)
        return f"token-for-{scope}"


class FakeValidationRunner:
    def __init__(
        self,
        timestamp,
        output_result=None,
        parity_result=None,
    ):
        self.timestamp = timestamp
        self.output_result = output_result
        self.parity_result = parity_result
        self.filter_calls = 0
        self.output_calls = 0
        self.parity_calls = 0

    def evaluate_filter(
        self, query_client, source_snapshot, parser_document
    ):
        self.filter_calls += 1
        return {
            "status": "passed",
            "selectedCountsByTimestamp": {
                self.timestamp: 1,
            },
        }

    def validate_outputs(
        self,
        query_client,
        source_snapshot,
        parser_document,
        query_time_document,
    ):
        self.output_calls += 1
        return self.output_result or {
            "status": "passed",
            "parity": {"status": "not-applicable"},
        }

    def validate_parity(
        self,
        query_client,
        source_snapshot,
        parser_document,
        query_time_document,
    ):
        self.parity_calls += 1
        return self.parity_result or {
            "status": "passed",
            "queryTimeExecution": {
                "status": "passed",
                "rowCount": 1,
            },
            "parity": {"status": "passed"},
        }


class FailingFilterRunner:
    def evaluate_filter(
        self, query_client, source_snapshot, parser_document
    ):
        raise RuntimeError("filter validation failed")

    def validate_outputs(
        self,
        query_client,
        source_snapshot,
        parser_document,
        query_time_document,
    ):
        raise AssertionError("Output validation must not run.")

    def validate_parity(
        self,
        query_client,
        source_snapshot,
        parser_document,
        query_time_document,
    ):
        raise AssertionError("Parity validation must not run.")


class FakeClock:
    def __init__(self):
        self.value = 0.0
        self.sleeps = []

    def monotonic(self):
        return self.value

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.value += seconds


def query_payload(columns, rows):
    return {"tables": [{"columns": columns, "rows": rows}]}


def table_payload(columns, standard_columns=None):
    return {
        "properties": {
            "schema": {
                "columns": columns,
                "standardColumns": standard_columns or [],
            }
        }
    }


class IngestionHarnessUnitTests(unittest.TestCase):
    def config(self):
        return HARNESS.CanaryConfig(
            subscription_id="subscription",
            resource_group="resource-group",
            workspace_name="workspace",
            workspace_id="workspace-id",
            dce_name="dce",
            ingestion_endpoint="https://example.ingest.monitor.azure.com",
            location="eastus2euap",
        )

    def test_canary_config_rejects_missing_values(self):
        with self.assertRaisesRegex(ValueError, "subscription_id"):
            HARNESS.CanaryConfig(
                subscription_id="",
                resource_group="resource-group",
                workspace_name="workspace",
                workspace_id="workspace-id",
                dce_name="dce",
                ingestion_endpoint=(
                    "https://example.ingest.monitor.azure.com"
                ),
                location="eastus2euap",
            )

    def harness(self, responses, deadline=900):
        session = FakeSession(responses)
        clock = FakeClock()
        harness = HARNESS.AsimIngestionHarness(
            self.config(),
            FakeTokenProvider(),
            session=session,
            clock=clock,
            deadline_seconds=deadline,
            poll_delays=(1, 2, 3),
            random_source=__import__("random").Random(0),
        )
        return harness, session, clock

    def test_snapshot_rejects_case_insensitive_schema_duplicates(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"

        with self.assertRaisesRegex(
            HARNESS.HarnessError,
            "case-insensitive duplicate columns",
        ):
            build_fixture_snapshot(
                target_id="parser-a",
                table_name="Contoso_CL",
                timestamps=[timestamp],
                schema=[
                    {"name": "TimeGenerated", "type": "datetime"},
                    {"name": "DvcOs", "type": "string"},
                    {"name": "DvcOS", "type": "string"},
                ],
                fixture_rows=[
                    {
                        "TimeGenerated": timestamp,
                        "DvcOs": "Windows",
                    }
                ],
            )

    def test_builds_exact_timestamp_query(self):
        query = HARNESS.build_exact_timestamp_query(
            "Contoso_CL",
            [
                "2026-10-16T19:55:00.1234567Z",
                "2026-10-16T19:54:59.1234567Z",
                "2026-10-16T19:55:00.1234567Z",
            ],
        )
        self.assertIn("datatable(_AsimTestTime:datetime)", query)
        self.assertIn("Contoso_CL", query)
        self.assertEqual(
            1, query.count("2026-10-16T19:55:00.1234567Z")
        )
        self.assertIn("join kind=inner", query)

    def test_batches_keep_noncontiguous_equal_timestamps_together(self):
        rows = [
            {
                "TimeGenerated": "2026-10-16T19:55:00.0000001Z",
                "Value": "first",
            },
            {
                "TimeGenerated": "2026-10-16T19:54:59.0000001Z",
                "Value": "middle",
            },
            {
                "TimeGenerated": "2026-10-16T19:55:00.0000001Z",
                "Value": "second",
            },
        ]
        batches = HARNESS.build_upload_batches(rows, max_bytes=150)
        first_location = next(
            batch_index
            for batch_index, batch in enumerate(batches)
            if any(row["Value"] == "first" for row in batch)
        )
        second_location = next(
            batch_index
            for batch_index, batch in enumerate(batches)
            if any(row["Value"] == "second" for row in batch)
        )
        self.assertEqual(first_location, second_location)

    def test_dcr_creation_polls_404_then_succeeds(self):
        harness, session, clock = self.harness(
            [
                FakeResponse(202),
                FakeResponse(404),
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/dcr",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "dcr-immutable",
                        },
                    },
                ),
            ]
        )
        handle = harness.create_dcr(
            name="test-dcr",
            stream_name="Custom-test",
            destination_name="destination",
            schema=[
                {"name": "TimeGenerated", "type": "datetime"}
            ],
            transform_kql="source",
            output_stream="Custom-Contoso_CL",
        )
        self.assertEqual("dcr-immutable", handle.immutable_id)
        self.assertEqual([1], clock.sleeps)
        put_body = session.calls[0]["json"]
        flow = put_body["properties"]["dataFlows"][0]
        self.assertEqual("source", flow["transformKql"])
        self.assertEqual("Custom-Contoso_CL", flow["outputStream"])

    def test_management_request_retries_429(self):
        harness, _, clock = self.harness(
            [
                FakeResponse(429, headers={"Retry-After": "2"}),
                FakeResponse(200, {"properties": {}}),
            ]
        )
        response = harness._request(
            "GET",
            "https://management.azure.com/resource",
            scope=HARNESS.MANAGEMENT_SCOPE,
            stage="test",
        )
        self.assertEqual(200, response.status_code)
        self.assertEqual([2.0], clock.sleeps)
        self.assertEqual(
            2, harness.request_attempts[0]["attemptCount"]
        )

    def test_wait_for_rows_polls_until_exact_count(self):
        harness, _, clock = self.harness(
            [
                FakeResponse(
                    200,
                    query_payload(
                        [{"name": "TimeGenerated", "type": "datetime"}],
                        [],
                    ),
                ),
                FakeResponse(
                    200,
                    query_payload(
                        [{"name": "TimeGenerated", "type": "datetime"}],
                        [["2026-10-16T19:55:00.1234567Z"]],
                    ),
                ),
                FakeResponse(
                    200,
                    query_payload(
                        [{"name": "TimeGenerated", "type": "datetime"}],
                        [["2026-10-16T19:55:00.1234567Z"]],
                    ),
                ),
            ]
        )
        table = harness.wait_for_exact_rows(
            "Contoso_CL",
            ["2026-10-16T19:55:00.1234567Z"],
            {"2026-10-16T19:55:00.1234567Z": 1},
            stage="raw-visibility",
        )
        self.assertEqual(1, len(table["rows"]))
        self.assertEqual([1, 5], clock.sleeps)

    def test_wait_for_rows_canonicalizes_returned_timestamp(self):
        harness, _, clock = self.harness(
            [
                FakeResponse(
                    200,
                    query_payload(
                        [{"name": "TimeGenerated", "type": "datetime"}],
                        [["2026-10-16T19:55:00.123456Z"]],
                    ),
                ),
                FakeResponse(
                    200,
                    query_payload(
                        [{"name": "TimeGenerated", "type": "datetime"}],
                        [["2026-10-16T19:55:00.123456Z"]],
                    ),
                ),
            ]
        )

        table = harness.wait_for_exact_rows(
            "Contoso_CL",
            ["2026-10-16T19:55:00.1234560Z"],
            {"2026-10-16T19:55:00.1234560Z": 1},
            stage="raw-visibility",
        )

        self.assertEqual(1, len(table["rows"]))
        self.assertEqual([5], clock.sleeps)

    def test_wait_for_rows_deadline_preserves_latest_observation(self):
        first = "2026-10-16T19:55:00.1234567Z"
        second = "2026-10-16T19:54:59.1234567Z"
        third = "2026-10-16T19:54:58.1234567Z"
        filtered = "2026-10-16T19:54:57.1234567Z"
        columns = [{"name": "TimeGenerated", "type": "datetime"}]
        latest_table = query_payload(columns, [[first], [second]])["tables"][0]
        expected = {first: 1, second: 2, third: 1, filtered: 0}
        harness, session, clock = self.harness(
            [
                FakeResponse(200, query_payload(columns, [])),
                FakeResponse(200, {"tables": [latest_table]}),
            ],
            deadline=3,
        )

        with self.assertRaises(HARNESS.HarnessError) as caught:
            harness.wait_for_exact_rows(
                "Contoso_CL", list(expected), expected,
                stage="target-visibility",
            )

        self.assertEqual("query", caught.exception.stage)
        self.assertEqual(
            "Validation deadline expired.", str(caught.exception)
        )
        self.assertIsNone(caught.exception.status_code)
        self.assertEqual(
            {
                "expectedCounts": expected,
                "observedCounts": {first: 1, second: 1, third: 0, filtered: 0},
                "missingTimestamps": [second, third],
                "observedQueryTable": latest_table,
            },
            caught.exception.details,
        )
        self.assertEqual([1, 2], clock.sleeps)
        self.assertEqual(2, len(session.calls))
        self.assertEqual(2, len(harness.request_attempts))

    def test_wait_for_rows_deadline_before_first_query(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        harness, session, _ = self.harness([], deadline=0)

        with self.assertRaises(HARNESS.HarnessError) as caught:
            harness.wait_for_exact_rows(
                "Contoso_CL", [timestamp], {timestamp: 1},
                stage="target-visibility",
            )

        self.assertEqual(
            {
                "expectedCounts": {timestamp: 1},
                "observedCounts": {},
                "missingTimestamps": [timestamp],
                "observedQueryTable": None,
            },
            caught.exception.details,
        )
        self.assertEqual([], session.calls)

    def test_wait_for_rows_deadline_during_settling(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        payload = query_payload(
            [{"name": "TimeGenerated", "type": "datetime"}],
            [[timestamp]],
        )
        harness, session, _ = self.harness(
            [FakeResponse(200, payload)], deadline=1,
        )

        with self.assertRaises(HARNESS.HarnessError) as caught:
            harness.wait_for_exact_rows(
                "Contoso_CL", [timestamp], {timestamp: 1},
                stage="target-visibility",
            )

        self.assertEqual(
            {timestamp: 1}, caught.exception.details["observedCounts"]
        )
        self.assertEqual([], caught.exception.details["missingTimestamps"])
        self.assertEqual(
            payload["tables"][0],
            caught.exception.details["observedQueryTable"],
        )
        self.assertEqual(1, len(session.calls))

    def test_wait_for_rows_deadline_after_final_response(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        payload = query_payload(
            [{"name": "TimeGenerated", "type": "datetime"}], [],
        )
        for rows in ([], [[timestamp]]):
            with self.subTest(rows=rows):
                payload["tables"][0]["rows"] = rows
                harness, _, clock = self.harness([], deadline=1)

                def final_response(method, url, kwargs):
                    clock.value = 1
                    return FakeResponse(200, payload)

                harness.session.responses.append(final_response)
                with self.assertRaises(HARNESS.HarnessError) as caught:
                    harness.wait_for_exact_rows(
                        "Contoso_CL", [timestamp], {timestamp: 1},
                        stage="target-visibility",
                    )

                self.assertEqual(
                    [timestamp] if not rows else [],
                    caught.exception.details["missingTimestamps"],
                )
                self.assertEqual(
                    {timestamp: len(rows)},
                    caught.exception.details["observedCounts"],
                )
                self.assertEqual(
                    payload["tables"][0],
                    caught.exception.details["observedQueryTable"],
                )
                self.assertEqual(
                    "Timed out waiting for exact table rows."
                    if not rows else "Validation deadline expired.",
                    str(caught.exception),
                )

    def test_wait_for_rows_preserves_query_errors_at_deadline(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        for status, payload, message in (
            (
                400,
                {"error": {"code": "BadArgumentError"}},
                "POST failed with HTTP 400.",
            ),
            (
                403,
                {"error": {"code": "Forbidden"}},
                "POST failed with HTTP 403.",
            ),
            (
                200,
                {"tables": []},
                "Log Analytics returned no result table.",
            ),
        ):
            with self.subTest(status=status):
                harness, _, clock = self.harness(
                    [
                        FakeResponse(
                            200,
                            query_payload(
                                [{"name": "TimeGenerated", "type": "datetime"}],
                                [],
                            ),
                        ),
                    ],
                    deadline=2,
                )

                harness.session.responses.append(
                    DeadlineResponse(
                        clock,
                        2,
                        FakeResponse(status, payload),
                    )
                )
                with self.assertRaises(HARNESS.HarnessError) as caught:
                    harness.wait_for_exact_rows(
                        "Contoso_CL", [timestamp], {timestamp: 1},
                        stage="target-visibility",
                    )

                self.assertEqual("query", caught.exception.stage)
                self.assertEqual(message, str(caught.exception))
                self.assertEqual(
                    status if status != 200 else None,
                    caught.exception.status_code,
                )
                self.assertEqual(
                    payload if status != 200 else None,
                    caught.exception.details,
                )

    def test_wait_for_rows_enriches_deadline_error_without_replacing_it(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        harness, _, _ = self.harness([])
        cause = requests.Timeout("query transport timed out")
        error = HARNESS.HarnessError(
            "deadline", "Validation deadline expired."
        )
        error.__cause__ = cause
        with unittest.mock.patch.object(
            harness, "query_exact_rows", side_effect=error,
        ):
            with self.assertRaises(HARNESS.HarnessError) as caught:
                harness.wait_for_exact_rows(
                    "Contoso_CL", [timestamp], {timestamp: 1},
                    stage="target-visibility",
                )

        self.assertIs(error, caught.exception)
        self.assertIs(cause, caught.exception.__cause__)
        self.assertEqual("deadline", caught.exception.stage)
        self.assertEqual(
            {timestamp: 1}, caught.exception.details["expectedCounts"]
        )

    def test_wait_for_rows_fails_on_contamination(self):
        harness, _, _ = self.harness(
            [
                FakeResponse(
                    200,
                    query_payload(
                        [{"name": "TimeGenerated", "type": "datetime"}],
                        [
                            ["2026-10-16T19:55:00.1234567Z"],
                            ["2026-10-16T19:55:00.1234567Z"],
                        ],
                    ),
                )
            ]
        )
        with self.assertRaisesRegex(
            HARNESS.HarnessError, "more rows than expected"
        ):
            harness.wait_for_exact_rows(
                "Contoso_CL",
                ["2026-10-16T19:55:00.1234567Z"],
                {"2026-10-16T19:55:00.1234567Z": 1},
                stage="raw-visibility",
            )

    def test_wait_for_rows_requires_exact_per_timestamp_distribution(self):
        first = "2026-10-16T19:55:00.1234567Z"
        second = "2026-10-16T19:54:59.1234567Z"
        harness, _, _ = self.harness(
            [
                FakeResponse(
                    200,
                    query_payload(
                        [{"name": "TimeGenerated", "type": "datetime"}],
                        [[first], [second], [second]],
                    ),
                )
            ]
        )
        with self.assertRaisesRegex(
            HARNESS.HarnessError, "more rows than expected"
        ):
            harness.wait_for_exact_rows(
                "Contoso_CL",
                [first, second],
                {first: 2, second: 1},
                stage="raw-visibility",
            )

    def test_unknown_upload_reconciles_exact_batch(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        harness, session, _ = self.harness(
            [
                requests.Timeout("unknown"),
                FakeResponse(
                    200,
                    query_payload(
                        [{"name": "TimeGenerated", "type": "datetime"}],
                        [[timestamp]],
                    ),
                ),
                FakeResponse(
                    200,
                    query_payload(
                        [{"name": "TimeGenerated", "type": "datetime"}],
                        [[timestamp]],
                    ),
                ),
            ]
        )
        handle = HARNESS.DcrHandle(
            "dcr",
            "/resource/dcr",
            "immutable",
            "Custom-stream",
            "Custom-Contoso_CL",
        )
        results = harness.upload_rows(
            handle,
            [{"TimeGenerated": timestamp, "Value": "value"}],
            reconcile_table="Contoso_CL",
            expected_counts_by_timestamp={timestamp: 1},
        )
        self.assertEqual("reconciled", results[0]["status"])
        self.assertEqual(1, len([call for call in session.calls if "data" in call]))

    def test_unknown_upload_with_zero_expected_output_fails(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        harness, _, _ = self.harness(
            [requests.Timeout("unknown")]
        )
        handle = HARNESS.DcrHandle(
            "dcr",
            "/resource/dcr",
            "immutable",
            "Custom-stream",
            "Microsoft-ASimAuthenticationEventLogs",
        )
        with self.assertRaisesRegex(
            HARNESS.OutcomeUnknownError, "zero expected output"
        ):
            harness.upload_rows(
                handle,
                [{"TimeGenerated": timestamp}],
                reconcile_table="ASimAuthenticationEventLogs",
                expected_counts_by_timestamp={timestamp: 0},
            )

    def test_upload_retries_only_explicit_metadata_readiness_rejection(self):
        for first in (
            FakeResponse(503, {"error": {"code": "CouldNotFetchResourceMetadata"}}),
            FakeResponse(429, headers={"Retry-After": "2"}),
        ):
            with self.subTest(status=first.status_code):
                harness, session, clock = self.harness([first, FakeResponse(204)])
                rows = [{"TimeGenerated": "2026-10-16T19:55:00.1234567Z"}]
                result = harness.upload_rows(
                    HARNESS.DcrHandle("dcr", "/dcr", "id", "Custom-s", "Custom-t"),
                    rows,
                )
                self.assertEqual("accepted-after-retry", result[0]["status"])
                self.assertEqual(2, result[0]["attemptCount"])
                self.assertEqual(2, len(session.calls))
                self.assertEqual(session.calls[0]["data"], session.calls[1]["data"])
                self.assertTrue(clock.sleeps)
                self.assertEqual(
                    [first.status_code, 204],
                    [entry["statusCode"] for entry in harness.request_attempts],
                )

    def test_upload_does_not_retry_other_rejections_or_authentication(self):
        for status, code in (
            (400, "InvalidPayload"),
            (401, "CouldNotFetchResourceMetadata"),
            (403, "CouldNotFetchResourceMetadata"),
            (403, "OperationFailed"),
            (500, "InternalServerError"),
            (503, "ServiceUnavailable"),
            (503, "OperationFailed"),
        ):
            with self.subTest(status=status, code=code):
                payload = {"error": {"code": code}}
                harness, session, _ = self.harness([FakeResponse(status, payload)])
                with self.assertRaises(HARNESS.HarnessError) as caught:
                    harness.upload_rows(
                        HARNESS.DcrHandle("dcr", "/dcr", "id", "Custom-s", "Custom-t"),
                        [{"TimeGenerated": "2026-10-16T19:55:00.1234567Z"}],
                    )
                self.assertEqual(status, caught.exception.status_code)
                self.assertEqual(payload, caught.exception.details)
                self.assertEqual(1, len(session.calls))

    def test_upload_throttling_still_retries_only_once(self):
        harness, session, _ = self.harness([FakeResponse(429)] * 3)
        with self.assertRaises(HARNESS.HarnessError) as caught:
            harness.upload_rows(
                HARNESS.DcrHandle("dcr", "/dcr", "id", "Custom-s", "Custom-t"),
                [{"TimeGenerated": "2026-10-16T19:55:00.1234567Z"}],
            )
        self.assertEqual(429, caught.exception.status_code)
        self.assertEqual(2, len(session.calls))

    def test_upload_metadata_retry_is_bounded_by_attempts_and_shared_deadline(self):
        rejection = FakeResponse(503, {
            "error": {"code": "CouldNotFetchResourceMetadata"},
        })
        for deadline, expected_attempts in ((900, 3), (1, 1)):
            with self.subTest(deadline=deadline):
                harness, session, clock = self.harness(
                    [rejection] * 4, deadline=deadline,
                )
                with self.assertRaises(HARNESS.HarnessError):
                    harness.upload_rows(
                        HARNESS.DcrHandle("dcr", "/dcr", "id", "Custom-s", "Custom-t"),
                        [{"TimeGenerated": "2026-10-16T19:55:00.1234567Z"}],
                    )
                self.assertEqual(expected_attempts, len(session.calls))
                self.assertLessEqual(clock.monotonic(), deadline)

    def test_unknown_upload_failure_preserves_transport_type_and_exact_counts(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        empty_result = FakeResponse(200, query_payload(
            [{"name": "TimeGenerated", "type": "datetime"}], [],
        ))
        for prefix in (
            [],
            [FakeResponse(429)],
            [FakeResponse(503, {"error": {"code": "CouldNotFetchResourceMetadata"}})],
        ):
            with self.subTest(after_retry=bool(prefix)):
                harness, session, _ = self.harness(
                    [*prefix, requests.ReadTimeout("secret transport text"),
                     *([empty_result] * 10)],
                    deadline=8,
                )
                with self.assertRaises(HARNESS.HarnessError) as caught:
                    harness.upload_rows(
                        HARNESS.DcrHandle("dcr", "/dcr", "id", "Custom-s", "Custom-t"),
                        [{"TimeGenerated": timestamp}] * 2,
                        reconcile_table="Contoso_CL",
                        expected_counts_by_timestamp={timestamp: 2},
                    )
                details = caught.exception.details
                self.assertEqual({timestamp: 2}, details["expectedCounts"])
                self.assertEqual({timestamp: 0}, details["observedCounts"])
                self.assertEqual({
                    "outcome": "unknown",
                    "exceptionType": "ReadTimeout",
                    "batch": 0,
                    "rowCount": 2,
                    "attemptCount": len(prefix) + 1,
                }, details["uploadFailure"])
                uploads = [call for call in session.calls if "data" in call]
                self.assertEqual(len(prefix) + 1, len(uploads))
                self.assertNotIn("secret transport text", json.dumps(
                    {"details": details, "attempts": harness.request_attempts},
                ))
                self.assertEqual(
                    "ReadTimeout", harness.request_attempts[len(prefix)]["error"],
                )

    def test_cleanup_404_is_success(self):
        harness, _, _ = self.harness([FakeResponse(404)])
        result = harness.delete_dcr(
            HARNESS.DcrHandle(
                "dcr",
                "/resource/dcr",
                "immutable",
                "Custom-stream",
                "Custom-Contoso_CL",
            )
        )
        self.assertEqual("not-found", result["status"])

    def test_cleanup_uses_independent_deadline(self):
        harness, session, clock = self.harness([FakeResponse(204)])
        clock.value = 900
        result = harness.delete_dcr("/resource/dcr")
        self.assertEqual("deleted", result["status"])
        self.assertEqual("DELETE", session.calls[0]["method"])

    def test_full_run_uploads_fixture_directly_to_parser_dcr(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        query_result = query_payload(
            [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "Value", "type": "string"},
            ],
            [[timestamp, "one"]],
        )
        harness, session, _ = self.harness(
            [
                FakeResponse(201),  # parser DCR PUT
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/parser",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "parser-immutable",
                        },
                    },
                ),
                FakeResponse(204),  # parser upload
                FakeResponse(200, query_result),  # target visibility
                FakeResponse(200, query_result),  # target stable
                FakeResponse(204),  # parser cleanup
            ]
        )
        prepared = {
            "version": 1,
            "targetId": "parser-a",
            "sourceRawTable": "Contoso_CL",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "Value", "type": "string"},
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [
                {
                    "TimeGenerated": timestamp,
                    "Type": "Contoso_CL",
                    "Value": "one",
                }
            ],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "SourceRawTable": "Contoso_CL",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": (
                "    source // remove this comment\n"
                "      | project TimeGenerated, Type, Value"
            ),
        }
        with tempfile.TemporaryDirectory() as directory:
            snapshot_path = Path(directory) / "snapshot.json"
            result = harness.run(
                prepared,
                parser,
                snapshot_output=snapshot_path,
                expected_target_counts={timestamp: 1},
            )
            snapshot = json.loads(
                snapshot_path.read_text(encoding="utf-8")
            )

        self.assertEqual("completed", result["status"])
        self.assertEqual(
            ["deleted"],
            [entry["status"] for entry in result["cleanup"]],
        )
        self.assertEqual("prepared-fixture", snapshot["authority"])
        self.assertEqual([], snapshot["excludedColumns"])
        self.assertEqual(
            ["TimeGenerated", "Value", "Type"],
            [column["name"] for column in snapshot["schema"]],
        )
        self.assertEqual("Contoso_CL", snapshot["rows"][0]["Type"])
        self.assertIsNone(result["rawDcr"])
        self.assertEqual(
            "not-applicable",
            result["qtpSourceReplay"]["status"],
        )

        dcr_puts = [
            call
            for call in session.calls
            if call["method"] == "PUT"
            and "dataCollectionRules" in call["url"]
        ]
        self.assertEqual(1, len(dcr_puts))
        parser_flow = dcr_puts[0]["json"]["properties"]["dataFlows"][0]
        self.assertEqual(
            (
                "    source // remove this comment\n"
                "      | project TimeGenerated, Type, Value"
            ),
            parser_flow["transformKql"],
        )
        self.assertEqual(
            "Microsoft-ASimAuthenticationEventLogs",
            parser_flow["outputStream"],
        )

    def test_run_cleans_up_dcr_when_provisioning_fails(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        harness, session, _ = self.harness(
            [
                FakeResponse(201),  # parser DCR PUT
                FakeResponse(
                    200,
                    {"properties": {"provisioningState": "Failed"}},
                ),
                FakeResponse(204),  # parser cleanup
            ]
        )
        prepared = {
            "targetId": "parser-a",
            "sourceRawTable": "Contoso_CL",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"}
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [
                {
                    "TimeGenerated": timestamp,
                    "Type": "Contoso",
                }
            ],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "SourceRawTable": "Contoso_CL",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": "source",
        }
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(
                HARNESS.HarnessError, "entered Failed"
            ):
                harness.run(
                    prepared,
                    parser,
                    snapshot_output=Path(directory) / "snapshot.json",
                    expected_target_counts={timestamp: 1},
                )
        self.assertEqual("DELETE", session.calls[-1]["method"])
        self.assertEqual("failed", harness.last_result["status"])
        self.assertEqual(
            "deleted",
            harness.last_result["cleanup"][0]["status"],
        )
        self.assertIn(
            "cleanup",
            harness.last_result["telemetry"]["stageTimingsSeconds"],
        )
        self.assertEqual(
            "not-run",
            harness.last_result["targetVisibility"]["status"],
        )

    def test_run_persists_target_visibility_failure_details(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        query_table = query_payload(
            [{"name": "TimeGenerated", "type": "datetime"}],
            [],
        )["tables"][0]
        error = HARNESS.HarnessError(
            "query",
            "Validation deadline expired.",
            details={
                "expectedCounts": {timestamp: 1},
                "observedCounts": {timestamp: 0},
                "missingTimestamps": [timestamp],
                "observedQueryTable": query_table,
            },
        )
        harness, _, _ = self.harness(
            [
                FakeResponse(201),  # parser DCR PUT
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/parser",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "parser-immutable",
                        },
                    },
                ),
                FakeResponse(204),  # parser upload
                FakeResponse(204),  # parser cleanup
            ]
        )
        prepared = {
            "targetId": "parser-a",
            "sourceRawTable": "Contoso_CL",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"},
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [{"TimeGenerated": timestamp}],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "SourceRawTable": "Contoso_CL",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": "source",
        }

        with tempfile.TemporaryDirectory() as directory:
            with unittest.mock.patch.object(
                harness,
                "wait_for_exact_rows",
                side_effect=error,
            ):
                with self.assertRaises(HARNESS.HarnessError) as caught:
                    harness.run(
                        prepared,
                        parser,
                        snapshot_output=Path(directory) / "snapshot.json",
                        expected_target_counts={timestamp: 1},
                    )

        self.assertIs(error, caught.exception)
        visibility = harness.last_result["targetVisibility"]
        self.assertEqual("failed", visibility["status"])
        self.assertEqual("query", visibility["error"]["stage"])
        self.assertEqual(
            "Validation deadline expired.",
            visibility["error"]["message"],
        )
        self.assertEqual(
            error.details,
            visibility["error"]["details"],
        )
        self.assertIsNone(harness.last_result["outputValidation"])

    def test_full_run_uses_validation_runner_counts_and_outputs(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        query_result = query_payload(
            [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "Type", "type": "string"},
                {"name": "Value", "type": "string"},
            ],
            [[timestamp, "Contoso", "one"]],
        )
        harness, _, _ = self.harness(
            [
                FakeResponse(201),  # parser DCR PUT
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/parser",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "parser-immutable",
                        },
                    },
                ),
                FakeResponse(204),  # parser upload
                FakeResponse(200, query_result),  # target visibility
                FakeResponse(200, query_result),  # target stable
                FakeResponse(204),  # parser cleanup
            ]
        )
        prepared = {
            "version": 1,
            "targetId": "parser-a",
            "sourceRawTable": "Contoso",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "Value", "type": "string"},
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [
                {
                    "TimeGenerated": timestamp,
                    "Type": "Contoso",
                    "Value": "one",
                }
            ],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "SourceRawTable": "Contoso",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": (
                "source\n| project TimeGenerated, Type, Value"
            ),
        }
        validation_runner = FakeValidationRunner(timestamp)

        with tempfile.TemporaryDirectory() as directory:
            result = harness.run(
                prepared,
                parser,
                snapshot_output=Path(directory) / "snapshot.json",
                validation_runner=validation_runner,
            )

        self.assertEqual("completed", result["status"])
        self.assertEqual(1, validation_runner.filter_calls)
        self.assertEqual(1, validation_runner.output_calls)
        self.assertEqual(
            "passed", result["filterValidation"]["status"]
        )
        self.assertEqual(
            "passed", result["outputValidation"]["status"]
        )
        self.assertEqual(
            {
                "status": "passed",
                "expectedCounts": {timestamp: 1},
                "observedCounts": {timestamp: 1},
                "missingTimestamps": [],
            },
            result["targetVisibility"],
        )
        self.assertIn(
            "filter-validation",
            result["telemetry"]["stageTimingsSeconds"],
        )
        self.assertIn(
            "output-validation",
            result["telemetry"]["stageTimingsSeconds"],
        )
        self.assertTrue(result["telemetry"]["requestAttempts"])

    def test_raw_replay_transform_uses_management_destination_types(self):
        destination_schema = [
            {"name": "TimeGenerated", "type": "datetime"},
            {"name": "AwsEventId", "type": "guid"},
            {"name": "AwsRequestId", "type": "guid"},
            {"name": "SharedEventId", "type": "guid"},
            {"name": "Enabled", "type": "bool"},
            {"name": "Count", "type": "long"},
            {"name": "Properties", "type": "dynamic"},
            {"name": "PlatformOnly", "type": "string"},
        ]
        harness, session, _ = self.harness([
            FakeResponse(200, table_payload(
                destination_schema[:1], destination_schema[1:]
            )),
        ])
        schema = [
            {"name": column["name"], "type": "string"}
            for column in destination_schema
            if column["name"] != "PlatformOnly"
        ]
        schema[0]["type"] = "datetime"
        schema[4]["type"] = "boolean"
        original_schema = [dict(column) for column in schema]

        transform = harness.build_raw_replay_transform("AWSCloudTrail", schema)

        self.assertEqual(
            "source\n| extend AwsEventId = toguid(AwsEventId), "
            "AwsRequestId = toguid(AwsRequestId), "
            "SharedEventId = toguid(SharedEventId), "
            "Count = tolong(Count), Properties = parse_json(Properties)",
            transform,
        )
        self.assertEqual(original_schema, schema)
        self.assertEqual("GET", session.calls[0]["method"])
        self.assertEqual(
            "https://management.azure.com"
            f"{harness.config.workspace_resource_id}/tables/AWSCloudTrail"
            "?api-version=2022-10-01",
            session.calls[0]["url"],
        )
        self.assertEqual([HARNESS.MANAGEMENT_SCOPE], harness.token_provider.scopes)

    def test_raw_replay_transform_preserves_matching_types(self):
        schema = [
            {"name": "TimeGenerated", "type": "datetime"},
            {"name": "Value", "type": "string"},
        ]
        harness, _, _ = self.harness([
            FakeResponse(200, table_payload(schema)),
        ])
        self.assertEqual(
            "source",
            harness.build_raw_replay_transform("Contoso_CL", schema),
        )

    def test_raw_replay_transform_quotes_column_names(self):
        harness, _, _ = self.harness([
            FakeResponse(200, table_payload([
                {"name": "Event Id", "type": "guid"},
            ])),
        ])
        self.assertEqual(
            "source\n| extend ['Event Id'] = toguid(['Event Id'])",
            harness.build_raw_replay_transform(
                "Contoso", [{"name": "Event Id", "type": "string"}]
            ),
        )

    def test_raw_replay_transform_converts_supported_destination_types(self):
        conversions = {
            "bool": "tobool",
            "datetime": "todatetime",
            "dynamic": "parse_json",
            "guid": "toguid",
            "int": "toint",
            "long": "tolong",
            "real": "toreal",
            "string": "tostring",
        }
        for column_type, function in conversions.items():
            with self.subTest(column_type=column_type):
                harness, _, _ = self.harness([
                    FakeResponse(200, table_payload([
                        {"name": "Value", "type": column_type},
                    ])),
                ])
                input_type = "long" if column_type == "string" else "string"
                self.assertEqual(
                    f"source\n| extend Value = {function}(Value)",
                    harness.build_raw_replay_transform(
                        "Contoso", [{"name": "Value", "type": input_type}]
                    ),
                )

    def test_raw_replay_schema_read_failure_warns_and_blocks_parity(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        schema = [{"name": "TimeGenerated", "type": "datetime"}]
        query_result = query_payload(schema, [[timestamp]])
        harness, session, _ = self.harness([
            FakeResponse(201),
            FakeResponse(200, {
                "properties": {
                    "provisioningState": "Succeeded",
                    "immutableId": "parser-immutable",
                },
            }),
            FakeResponse(204),
            FakeResponse(200, query_result),
            FakeResponse(200, query_result),
            FakeResponse(403, {"error": {"code": "Forbidden"}}),
            FakeResponse(404),
            FakeResponse(204),
        ])
        prepared = {
            "targetId": "parser-a",
            "sourceRawTable": "Contoso",
            "rowCount": 1,
            "schema": schema,
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [{"TimeGenerated": timestamp}],
        }
        validation_runner = FakeValidationRunner(timestamp)
        with tempfile.TemporaryDirectory() as directory:
            result = harness.run(
                prepared,
                {
                    "InputStream": "Microsoft-Contoso",
                    "SourceRawTable": "Contoso",
                    "TargetASIMTable": "ASimAuthenticationEventLogs",
                    "ParserQuery": "source",
                },
                snapshot_output=Path(directory) / "snapshot.json",
                validation_runner=validation_runner,
                query_time_document={"ParserQuery": "Contoso"},
            )
        self.assertEqual("completed", result["status"])
        self.assertEqual("warning", result["qtpSourceReplay"]["status"])
        self.assertEqual(
            "raw-schema", result["qtpSourceReplay"]["error"]["stage"]
        )
        self.assertEqual(
            403, result["qtpSourceReplay"]["error"]["statusCode"]
        )
        self.assertIsNone(result["rawDcr"])
        self.assertEqual("blocked", result["outputValidation"]["parity"]["status"])
        self.assertEqual(0, validation_runner.parity_calls)
        self.assertEqual(
            1, sum(call["method"] == "PUT" for call in session.calls)
        )
        self.assertEqual(2, len(result["cleanup"]))

    def test_raw_replay_transform_rejects_invalid_destination_schema(self):
        for columns in (
            [],
            [{"name": "Value"}],
            [{"name": "Value", "type": "unknown"}],
            [
                {"name": "Value", "type": "string"},
                {"name": "Value", "type": "guid"},
            ],
        ):
            with self.subTest(columns=columns):
                harness, _, _ = self.harness([
                    FakeResponse(200, table_payload(columns)),
                ])
                with self.assertRaises(HARNESS.HarnessError) as caught:
                    harness.build_raw_replay_transform(
                        "Contoso", [{"name": "Value", "type": "string"}]
                    )
                self.assertEqual("raw-schema", caught.exception.stage)

    def test_raw_replay_transform_rejects_invalid_management_schema(self):
        for payload in (
            [],
            {},
            {"properties": None},
            {"properties": {"schema": None}},
            table_payload(None),
            table_payload({"name": "Value", "type": "guid"}),
            {
                "properties": {
                    "schema": {"columns": [], "standardColumns": "invalid"}
                }
            },
            table_payload(
                [{"name": "Value", "type": "string"}],
                [{"name": "Value", "type": "guid"}],
            ),
        ):
            with self.subTest(payload=payload):
                harness, _, _ = self.harness([FakeResponse(200, payload)])
                with self.assertRaises(HARNESS.HarnessError) as caught:
                    harness.build_raw_replay_transform(
                        "Contoso", [{"name": "Value", "type": "string"}]
                    )
                self.assertEqual("raw-schema", caught.exception.stage)

    def test_qtp_source_replay_uses_itp_input_stream(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        query_result = query_payload(
            [{"name": "TimeGenerated", "type": "datetime"}],
            [[timestamp]],
        )
        harness, session, _ = self.harness(
            [
                FakeResponse(201),  # parser DCR PUT
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/parser",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "parser-immutable",
                        },
                    },
                ),
                FakeResponse(204),  # parser upload
                FakeResponse(200, query_result),  # target visibility
                FakeResponse(200, query_result),  # target stable
                FakeResponse(200, table_payload([
                    {"name": "TimeGenerated", "type": "datetime"},
                    {"name": "id", "type": "string"},
                    {"name": "AwsEventId", "type": "guid"},
                    {"name": "AwsRequestId", "type": "guid"},
                    {"name": "SharedEventId", "type": "guid"},
                ])),
                FakeResponse(201),  # QTP raw DCR PUT
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/raw",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "raw-immutable",
                        },
                    },
                ),
                FakeResponse(204),  # raw upload
                FakeResponse(200, query_result),  # raw visibility
                FakeResponse(200, query_result),  # raw stable
                FakeResponse(204),  # raw cleanup
                FakeResponse(204),  # parser cleanup
            ]
        )
        prepared = {
            "targetId": "parser-a",
            "sourceRawTable": "Contoso",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "AwsEventId", "type": "string"},
                {"name": "AwsRequestId", "type": "string"},
                {"name": "SharedEventId", "type": "string"},
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [
                {
                    "TimeGenerated": timestamp,
                    "Type": "Contoso",
                    "TenantId": "tenant",
                    "id": "event-1",
                    "AwsEventId": "11111111-2222-4333-8444-555555555555",
                    "AwsRequestId": "",
                    "SharedEventId": "",
                }
            ],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "InputStream": "Microsoft-SentinelContoso",
            "SourceRawTable": "Contoso",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": "source",
        }
        validation_runner = FakeValidationRunner(timestamp)

        with tempfile.TemporaryDirectory() as directory:
            result = harness.run(
                prepared,
                parser,
                snapshot_output=Path(directory) / "snapshot.json",
                validation_runner=validation_runner,
                query_time_document={"ParserQuery": "Contoso"},
            )

        dcr_puts = [
            call["json"]["properties"]
            for call in session.calls
            if call["method"] == "PUT"
            and "dataCollectionRules" in call["url"]
        ]
        self.assertEqual(2, len(dcr_puts))
        self.assertEqual(
            "Microsoft-ASimAuthenticationEventLogs",
            dcr_puts[0]["dataFlows"][0]["outputStream"],
        )
        self.assertEqual(
            "Microsoft-SentinelContoso",
            dcr_puts[1]["dataFlows"][0]["outputStream"],
        )
        self.assertEqual("source", dcr_puts[0]["dataFlows"][0]["transformKql"])
        self.assertEqual(
            "source\n| extend AwsEventId = toguid(AwsEventId), "
            "AwsRequestId = toguid(AwsRequestId), "
            "SharedEventId = toguid(SharedEventId)",
            dcr_puts[1]["dataFlows"][0]["transformKql"],
        )
        parser_columns = next(
            iter(dcr_puts[0]["streamDeclarations"].values())
        )["columns"]
        raw_columns = next(
            iter(dcr_puts[1]["streamDeclarations"].values())
        )["columns"]
        self.assertIn(
            "Type",
            {column["name"] for column in parser_columns},
        )
        self.assertNotIn(
            "Type",
            {column["name"] for column in raw_columns},
        )
        self.assertNotIn(
            "TenantId",
            {column["name"] for column in raw_columns},
        )
        self.assertIn(
            "id",
            {column["name"] for column in raw_columns},
        )
        self.assertEqual(
            "string",
            next(
                column["type"] for column in raw_columns
                if column["name"] == "AwsEventId"
            ),
        )
        self.assertEqual(
            "passed", result["qtpSourceReplay"]["status"]
        )
        self.assertEqual(
            "Microsoft-SentinelContoso",
            result["rawDcr"]["outputStream"],
        )
        self.assertEqual(
            [{"name": "TimeGenerated", "type": "datetime"}],
            result["qtpSourceReplay"]["observedSchema"],
        )
        self.assertEqual(
            [{"TimeGenerated": timestamp}],
            result["qtpSourceReplay"]["observedRows"],
        )
        self.assertEqual(
            {timestamp: 1},
            result["qtpSourceReplay"][
                "observedCountsByTimestamp"
            ],
        )
        self.assertEqual(1, validation_runner.output_calls)
        self.assertEqual(1, validation_runner.parity_calls)

    def test_workspace_parser_marks_qtp_replay_not_applicable(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        query_result = query_payload(
            [{"name": "TimeGenerated", "type": "datetime"}],
            [[timestamp]],
        )
        harness, session, _ = self.harness(
            [
                FakeResponse(201),
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/parser",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "parser-immutable",
                        },
                    },
                ),
                FakeResponse(204),
                FakeResponse(200, query_result),
                FakeResponse(200, query_result),
                FakeResponse(204),
            ]
        )
        prepared = {
            "targetId": "parser-a",
            "sourceRawTable": "Contoso",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"},
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [
                {
                    "TimeGenerated": timestamp,
                    "Type": "Contoso",
                }
            ],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "DCRType": "Workspace",
            "InputStream": "none",
            "SourceRawTable": "Contoso",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": "source",
        }
        validation_runner = FakeValidationRunner(timestamp)

        with tempfile.TemporaryDirectory() as directory:
            result = harness.run(
                prepared,
                parser,
                snapshot_output=Path(directory) / "snapshot.json",
                validation_runner=validation_runner,
                query_time_document={"ParserQuery": "Contoso"},
            )

        self.assertEqual("completed", result["status"])
        self.assertIsNone(result["rawDcr"])
        self.assertEqual(
            "not-applicable",
            result["qtpSourceReplay"]["status"],
        )
        self.assertIsNone(result["qtpSourceReplay"]["error"])
        self.assertEqual(
            "blocked",
            result["outputValidation"]["queryTimeExecution"]["status"],
        )
        self.assertEqual(
            "blocked",
            result["outputValidation"]["parity"]["status"],
        )
        self.assertEqual(0, validation_runner.parity_calls)
        self.assertEqual(
            1,
            sum(
                call["method"] == "PUT"
                and "dataCollectionRules" in call["url"]
                for call in session.calls
            ),
        )

    def test_qtp_raw_dcr_failure_warns_and_blocks_parity(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        query_result = query_payload(
            [{"name": "TimeGenerated", "type": "datetime"}],
            [[timestamp]],
        )
        harness, _, _ = self.harness(
            [
                FakeResponse(201),  # parser DCR PUT
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/parser",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "parser-immutable",
                        },
                    },
                ),
                FakeResponse(204),  # parser upload
                FakeResponse(200, query_result),  # target visibility
                FakeResponse(200, query_result),  # target stable
                FakeResponse(200, table_payload(
                    [{"name": "TimeGenerated", "type": "datetime"}]
                )),
                FakeResponse(
                    400,
                    {
                        "error": {
                            "code": "InvalidPayload",
                            "details": [
                                {
                                    "code": "InvalidStream",
                                    "message": "Stream is unsupported.",
                                }
                            ],
                        }
                    },
                ),
                FakeResponse(404),  # raw cleanup
                FakeResponse(204),  # parser cleanup
            ]
        )
        prepared = {
            "targetId": "parser-a",
            "sourceRawTable": "Contoso",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"}
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [{"TimeGenerated": timestamp}],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "InputStream": "Microsoft-SentinelContoso",
            "SourceRawTable": "Contoso",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": "source",
        }
        validation_runner = FakeValidationRunner(timestamp)

        with tempfile.TemporaryDirectory() as directory:
            result = harness.run(
                prepared,
                parser,
                snapshot_output=Path(directory) / "snapshot.json",
                validation_runner=validation_runner,
                query_time_document={"ParserQuery": "Contoso"},
            )

        self.assertEqual("completed", result["status"])
        self.assertIsNone(result["rawDcr"])
        self.assertEqual(
            "warning", result["qtpSourceReplay"]["status"]
        )
        self.assertEqual(
            "dcr-create",
            result["qtpSourceReplay"]["error"]["stage"],
        )
        self.assertEqual(
            "blocked",
            result["outputValidation"]["queryTimeExecution"]["status"],
        )
        self.assertEqual(
            "blocked",
            result["outputValidation"]["parity"]["status"],
        )
        self.assertEqual(1, validation_runner.output_calls)
        self.assertEqual(0, validation_runner.parity_calls)

    def test_qtp_raw_visibility_failure_fails_and_persists_rows(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        target_result = query_payload(
            [{"name": "TimeGenerated", "type": "datetime"}],
            [[timestamp]],
        )
        duplicate_source_result = query_payload(
            [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "Value", "type": "string"},
            ],
            [
                [timestamp, "one"],
                [timestamp, "one"],
            ],
        )
        harness, _, _ = self.harness(
            [
                FakeResponse(201),  # parser DCR PUT
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/parser",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "parser-immutable",
                        },
                    },
                ),
                FakeResponse(204),  # parser upload
                FakeResponse(200, target_result),
                FakeResponse(200, target_result),
                FakeResponse(200, table_payload([
                    {"name": "TimeGenerated", "type": "datetime"},
                    {"name": "Value", "type": "string"},
                ])),
                FakeResponse(201),  # raw DCR PUT
                FakeResponse(
                    200,
                    {
                        "id": "/subscriptions/s/raw",
                        "properties": {
                            "provisioningState": "Succeeded",
                            "immutableId": "raw-immutable",
                        },
                    },
                ),
                FakeResponse(204),  # raw upload
                FakeResponse(200, duplicate_source_result),
                FakeResponse(204),  # raw cleanup
                FakeResponse(204),  # parser cleanup
            ]
        )
        prepared = {
            "targetId": "parser-a",
            "sourceRawTable": "Contoso",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "Value", "type": "string"},
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [
                {
                    "TimeGenerated": timestamp,
                    "Value": "one",
                }
            ],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "InputStream": "Microsoft-SentinelContoso",
            "SourceRawTable": "Contoso",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": "source",
        }
        validation_runner = FakeValidationRunner(timestamp)

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(
                HARNESS.HarnessError,
                "more rows than expected",
            ):
                harness.run(
                    prepared,
                    parser,
                    snapshot_output=Path(directory) / "snapshot.json",
                    validation_runner=validation_runner,
                    query_time_document={"ParserQuery": "Contoso"},
                )

        replay = harness.last_result["qtpSourceReplay"]
        self.assertEqual("failed", replay["status"])
        self.assertEqual("raw-visibility", replay["error"]["stage"])
        self.assertNotIn(
            "observedQueryTable",
            replay["error"]["details"],
        )
        self.assertEqual(2, len(replay["observedRows"]))
        self.assertEqual(
            {timestamp: 2},
            replay["observedCountsByTimestamp"],
        )
        self.assertEqual(
            "blocked",
            harness.last_result["outputValidation"][
                "queryTimeExecution"
            ]["status"],
        )
        self.assertEqual(
            "blocked",
            harness.last_result["outputValidation"]["parity"]["status"],
        )
        self.assertEqual(1, validation_runner.output_calls)
        self.assertEqual(0, validation_runner.parity_calls)

    def test_qtp_unknown_raw_upload_stays_unconfirmed_and_blocks_parity(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        target_result = FakeResponse(200, query_payload(
            [{"name": "TimeGenerated", "type": "datetime"}], [[timestamp]],
        ))
        harness, session, clock = self.harness([])
        session.responses = [
            FakeResponse(204), target_result, target_result,
            requests.ReadTimeout("transport failure"),
            DeadlineResponse(clock, harness.deadline, FakeResponse(200, query_payload(
                [{"name": "TimeGenerated", "type": "datetime"}], [],
            ))),
        ]
        prepared = {
            "targetId": "parser-a", "sourceRawTable": "Contoso_CL", "rowCount": 1,
            "schema": [{"name": "TimeGenerated", "type": "datetime"}],
            "namespace": {
                "pullRequest": "123", "runId": "456", "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [{"TimeGenerated": timestamp}],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "InputStream": "Custom-Contoso_CL",
            "SourceRawTable": "Contoso_CL",
            "TargetASIMTable": "ASimAuthenticationEventLogs", "ParserQuery": "source",
        }
        validation_runner = FakeValidationRunner(timestamp)
        handles = [
            HARNESS.DcrHandle(name, f"/dcr/{name}", name, "Custom-s", output)
            for name, output in (
                ("parser", "Microsoft-ASimAuthenticationEventLogs"),
                ("raw", "Custom-Contoso_CL"),
            )
        ]
        with (
            tempfile.TemporaryDirectory() as directory,
            unittest.mock.patch.object(harness, "create_dcr", side_effect=handles),
            unittest.mock.patch.object(harness, "ensure_raw_table"),
            unittest.mock.patch.object(
                harness, "build_raw_replay_transform", return_value="source",
            ),
            unittest.mock.patch.object(
                harness, "delete_dcr", return_value={"status": "deleted"},
            ) as cleanup,
        ):
            with self.assertRaises(HARNESS.HarnessError):
                harness.run(
                    prepared, parser,
                    snapshot_output=Path(directory) / "snapshot.json",
                    validation_runner=validation_runner,
                    query_time_document={"ParserQuery": "Contoso_CL"},
                )
        result = harness.last_result
        replay = result["qtpSourceReplay"]
        self.assertEqual("failed", replay["status"])
        self.assertEqual([], result["rawUpload"])
        self.assertEqual("accepted", result["parserUpload"][0]["status"])
        self.assertEqual("unknown", replay["error"]["details"]["uploadFailure"]["outcome"])
        self.assertEqual("ReadTimeout", replay["error"]["details"]["uploadFailure"]["exceptionType"])
        self.assertEqual({timestamp: 0}, replay["error"]["details"]["observedCounts"])
        self.assertIn("raw-upload", result["telemetry"]["stageTimingsSeconds"])
        self.assertNotIn("raw-visibility", result["telemetry"]["stageTimingsSeconds"])
        self.assertEqual("blocked", result["outputValidation"]["parity"]["status"])
        self.assertEqual("blocked", result["outputValidation"]["queryTimeExecution"]["status"])
        self.assertEqual(0, validation_runner.parity_calls)
        self.assertEqual(2, len([call for call in session.calls if "data" in call]))
        self.assertEqual(2, cleanup.call_count)

    def test_failed_output_validation_is_preserved_before_raise(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        query_table = {
            "columns": [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "Type", "type": "string"},
                {"name": "Value", "type": "string"},
            ],
            "rows": [[timestamp, "Contoso_CL", "one"]],
        }
        harness, _, _ = self.harness([])
        prepared = {
            "version": 1,
            "targetId": "parser-a",
            "sourceRawTable": "Contoso_CL",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "Value", "type": "string"},
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [
                {
                    "TimeGenerated": timestamp,
                    "Type": "Contoso_CL",
                    "Value": "one",
                }
            ],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "SourceRawTable": "Contoso_CL",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": "source",
        }
        output_result = {
            "status": "failed",
            "failure": {
                "stage": "parity",
                "message": "rows differ",
                "details": {"missingRowCount": 1},
            },
            "qtp_schema": [{"name": "Value", "type": "string"}],
            "qtp_rows": [{"Value": "expected"}],
            "itp_schema": [{"name": "Value", "type": "string"}],
            "itp_rows": [{"Value": "actual"}],
            "intersect_schema": [
                {"name": "Value", "type": "string"}
            ],
            "qtp_rows_filtered": [{"Value": "expected"}],
            "itp_rows_filtered": [{"Value": "actual"}],
            "parity": {"status": "failed"},
        }
        validation_runner = FakeValidationRunner(
            timestamp,
            output_result=output_result,
        )
        handles = [
            HARNESS.DcrHandle(
                "parser",
                "/dcr/parser",
                "parser-immutable",
                "Custom-parser",
                "Microsoft-ASimAuthenticationEventLogs",
            ),
        ]

        with tempfile.TemporaryDirectory() as directory:
            with (
                unittest.mock.patch.object(
                    harness,
                    "create_dcr",
                    side_effect=handles,
                ),
                unittest.mock.patch.object(
                    harness,
                    "upload_rows",
                    return_value=[{"status": "accepted"}],
                ),
                unittest.mock.patch.object(
                    harness,
                    "wait_for_exact_rows",
                    return_value=query_table,
                ),
                unittest.mock.patch.object(
                    harness,
                    "delete_dcr",
                    return_value={"status": "deleted"},
                ),
            ):
                with self.assertRaisesRegex(
                    HARNESS.HarnessError,
                    "rows differ",
                ):
                    harness.run(
                        prepared,
                        parser,
                        snapshot_output=(
                            Path(directory) / "snapshot.json"
                        ),
                        validation_runner=validation_runner,
                    )

        self.assertEqual(
            output_result,
            harness.last_result["outputValidation"],
        )

    def test_filter_validation_failure_creates_no_dcr(self):
        timestamp = "2026-10-16T19:55:00.1234567Z"
        harness, session, _ = self.harness([])
        prepared = {
            "targetId": "parser-a",
            "sourceRawTable": "Contoso",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"}
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [timestamp],
            },
            "rows": [{"TimeGenerated": timestamp}],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "SourceRawTable": "Contoso",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": "source",
        }

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(
                RuntimeError, "filter validation failed"
            ):
                harness.run(
                    prepared,
                    parser,
                    snapshot_output=Path(directory) / "snapshot.json",
                    validation_runner=FailingFilterRunner(),
                )

        self.assertEqual([], session.calls)
        self.assertEqual([], harness.last_result["cleanup"])

    def test_full_run_rejects_incomplete_expected_count_map(self):
        harness, _, _ = self.harness([])
        prepared = {
            "targetId": "parser-a",
            "sourceRawTable": "Contoso_CL",
            "rowCount": 1,
            "schema": [
                {"name": "TimeGenerated", "type": "datetime"}
            ],
            "namespace": {
                "pullRequest": "123",
                "runId": "456",
                "runAttempt": 1,
                "timestampValues": [
                    "2026-10-16T19:55:00.1234567Z"
                ],
            },
            "rows": [
                {
                    "TimeGenerated":
                        "2026-10-16T19:55:00.1234567Z"
                }
            ],
        }
        parser = {
            "ParserName": "ASimAuthenticationContoso",
            "SourceRawTable": "Contoso_CL",
            "TargetASIMTable": "ASimAuthenticationEventLogs",
            "ParserQuery": "source",
        }
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(
                ValueError, "every prepared timestamp"
            ):
                harness.run(
                    prepared,
                    parser,
                    snapshot_output=Path(directory) / "snapshot.json",
                    expected_target_counts={},
                )


if __name__ == "__main__":
    unittest.main()
