"""Table-driven tests for workbook qualification pure evaluator, fail-closed gates,
receipt binding validation, KQL-first orchestrator dispatch, and CLI mode selection."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

from solution_manager import cli
from solution_manager.qualification import (
    QualificationOrchestrator,
    evaluate_qualification_promotion_gate,
    evaluate_workbook_contract_gate,
    evaluate_workbook_qualification_outcome,
    orchestrator as orchestrator_mod,
    validate_workbook_receipt_bindings,
    workbook_browser,
    workbook_qualification as wb_qual_mod,
)
from solution_manager.qualification.workbook_browser_contracts import REQUIRED_CHECK_KINDS
from solution_manager.qualification.workbook_playwright import (
    REQUIRED_UI_KINDS,
    verify_workbook_playwright_rendering,
)
from test_workbook_browser import Page, standalone_plan


def _valid_pw_result(
    wb_path: str = "XDR Workbooks/wb1.json",
    *,
    checked_kinds: Any = None,
    missing_kinds: Any = None,
    status: str = "passed",
    playwright_verified: bool = True,
    tiles_rendered: bool = True,
) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "workbook": wb_path,
        "status": status,
        "tilesRendered": tiles_rendered,
        "playwrightVerified": playwright_verified,
        "saveEditObserved": False,
        "queryErrors": [],
        "javascriptErrors": [],
    }
    if checked_kinds is not None:
        entry["checkedKinds"] = checked_kinds
    else:
        entry["checkedKinds"] = list(REQUIRED_UI_KINDS)
    if missing_kinds is not None:
        entry["missingKinds"] = missing_kinds
    else:
        entry["missingKinds"] = []
    return {
        "status": status,
        "playwrightVerified": playwright_verified,
        "workbooks": [entry],
        "reasons": [],
    }


def _valid_query_result(
    wb_path: str = "XDR Workbooks/wb1.json",
    *,
    status: str = "passed",
    executed: int = 2,
    failed: int = 0,
) -> dict[str, Any]:
    return {
        "workbook": wb_path,
        "status": status,
        "executedQueryCount": executed,
        "failedQueryCount": failed,
    }


def _base_receipts() -> dict[str, Any]:
    target = {
        "tenantId": "11111111-1111-1111-1111-111111111111",
        "workspaceId": "22222222-2222-2222-2222-222222222222",
    }
    return {
        "expectedRunId": "run-001",
        "expectedTarget": target,
        "expectedContentId": "wb-content-001",
        "expectedQueryPlanSha256": "qplan-sha-001",
        "expectedUiPlanSha256": "uiplan-sha-001",
        "expectedDeploymentPlanSha256": "dplan-sha-001",
        "expectedWorkbookSha256": "wb-sha-001",
        "queryReceipt": {
            "status": "passed",
            "runId": "run-001",
            "target": dict(target),
            "contentId": "wb-content-001",
            "planSha256": "qplan-sha-001",
            "plan": {
                "runId": "run-001",
                "target": dict(target),
                "contentId": "wb-content-001",
                "planSha256": "qplan-sha-001",
                "targetSha256": "wb-sha-001",
            },
        },
        "uiReceipt": {
            "status": "passed",
            "runId": "run-001",
            "target": dict(target),
            "contentId": "wb-content-001",
            "planSha256": "uiplan-sha-001",
            "targetSha256": "wb-sha-001",
            "plan": {
                "runId": "run-001",
                "target": dict(target),
                "contentId": "wb-content-001",
                "planSha256": "uiplan-sha-001",
                "targetSha256": "wb-sha-001",
            },
        },
        "deploymentReceipt": {
            "status": "passed",
            "runId": "run-001",
            "target": dict(target),
            "contentId": "wb-content-001",
            "planSha256": "dplan-sha-001",
            "workbookSha256": "wb-sha-001",
        },
    }


def _create_solution_fixture(tmp_path: Path, *, with_workbook: bool = True) -> Path:
    sol = tmp_path / "SampleSolution"
    (sol / "Data").mkdir(parents=True)
    (sol / "Analytic Rules").mkdir(parents=True)
    (sol / "XDR Detections").mkdir(parents=True)
    (sol / "Data" / "Solution_Sample.json").write_text(
        json.dumps({"Name": "SampleSolution", "Version": "3.2.2"}),
        encoding="utf-8",
    )
    if with_workbook:
        (sol / "Workbooks").mkdir(parents=True)
        (sol / "XDR Workbooks").mkdir(parents=True)
        (sol / "Workbooks" / "SampleWorkbook.json").write_text(
            json.dumps({"version": "Notebook/1.0", "items": []}),
            encoding="utf-8",
        )
        (sol / "XDR Workbooks" / "SampleWorkbook.json").write_text(
            json.dumps({
                "version": "Notebook/1.0",
                "xdrMetadata": {"contentId": "wb-sample-001"},
                "items": [],
            }),
            encoding="utf-8",
        )
    return sol


def test_single_pure_evaluator_shared_between_orchestrator_and_workbook_qualification() -> None:
    assert (
        orchestrator_mod.evaluate_workbook_qualification_outcome
        is wb_qual_mod.evaluate_workbook_qualification_outcome
    )
    assert (
        orchestrator_mod.evaluate_workbook_contract_gate
        is wb_qual_mod.evaluate_workbook_contract_gate
    )
    assert validate_workbook_receipt_bindings is wb_qual_mod.validate_workbook_receipt_bindings


@pytest.mark.parametrize(
    ("workbooks", "expected_count", "mode", "expected_status", "expected_kql", "expected_browser", "expected_accepted", "expected_verified"),
    [
        ([], None, "playwright", "not_applicable", "not_applicable", "not_applicable", True, "not_applicable"),
        ([], 0, "playwright", "not_applicable", "not_applicable", "not_applicable", True, "not_applicable"),
        ([], 0, "kql-only", "not_applicable", "not_applicable", "not_applicable", True, "not_applicable"),
        ([], 1, "playwright", "failed", "failed", "failed", False, False),
        ([], 2, "kql-only", "failed", "failed", "failed", False, False),
    ],
    ids=[
        "empty-selection-none-count",
        "empty-selection-zero-count-playwright",
        "empty-selection-zero-count-kql-only",
        "expected-workbooks-missing-inventory-playwright",
        "expected-workbooks-missing-inventory-kql-only",
    ],
)
def test_evaluate_outcome_empty_selection(
    workbooks: list[str],
    expected_count: int | None,
    mode: str,
    expected_status: str,
    expected_kql: str,
    expected_browser: str,
    expected_accepted: bool,
    expected_verified: bool | str,
) -> None:
    res = evaluate_workbook_qualification_outcome(
        workbooks=workbooks,
        mode=mode,
        expected_workbook_count=expected_count,
    )
    assert res["status"] == expected_status
    assert res["kqlStatus"] == expected_kql
    assert res["browserStatus"] == expected_browser
    assert res["accepted"] is expected_accepted
    assert res["workbookQualificationVerified"] == expected_verified


@pytest.mark.parametrize(
    ("mode", "kql_runner", "query_results", "pw_runner", "pw_result", "expected_status", "expected_kql", "expected_browser", "expected_accepted"),
    [
        (
            "playwright",
            False,
            None,
            False,
            None,
            "incomplete",
            "incomplete",
            "skipped",
            False,
        ),
        (
            "playwright",
            False,
            None,
            True,
            _valid_pw_result(),
            "incomplete",
            "incomplete",
            "skipped",
            False,
        ),
        (
            "playwright",
            True,
            [_valid_query_result()],
            False,
            None,
            "incomplete",
            "passed",
            "incomplete",
            False,
        ),
        (
            "kql-only",
            True,
            [_valid_query_result()],
            True,
            _valid_pw_result(),
            "incomplete",
            "passed",
            "incomplete",
            False,
        ),
        (
            "playwright",
            True,
            [_valid_query_result(status="failed", executed=1, failed=1)],
            True,
            _valid_pw_result(),
            "failed",
            "failed",
            "skipped",
            False,
        ),
        (
            "playwright",
            True,
            [_valid_query_result(status="passed", executed=0, failed=0)],
            True,
            _valid_pw_result(),
            "incomplete",
            "incomplete",
            "skipped",
            False,
        ),
        (
            "playwright",
            True,
            [_valid_query_result()],
            True,
            _valid_pw_result(),
            "passed",
            "passed",
            "passed",
            True,
        ),
    ],
    ids=[
        "both-runners-missing",
        "kql-runner-missing-even-if-pw-supplied",
        "pw-runner-missing-after-kql-pass",
        "kql-only-mode-never-accepts-full-qualification",
        "kql-failed-skips-browser",
        "kql-zero-executed-incomplete-skips-browser",
        "both-kql-and-pw-passed",
    ],
)
def test_evaluate_outcome_runners_and_kql_precondition(
    mode: str,
    kql_runner: bool,
    query_results: list[dict[str, Any]] | None,
    pw_runner: bool,
    pw_result: dict[str, Any] | None,
    expected_status: str,
    expected_kql: str,
    expected_browser: str,
    expected_accepted: bool,
) -> None:
    res = evaluate_workbook_qualification_outcome(
        workbooks=["XDR Workbooks/wb1.json"],
        mode=mode,
        kql_runner_present=kql_runner,
        query_results=query_results,
        playwright_runner_present=pw_runner,
        playwright_result=pw_result,
    )
    assert res["status"] == expected_status
    assert res["kqlStatus"] == expected_kql
    assert res["browserStatus"] == expected_browser
    assert res["accepted"] is expected_accepted


@pytest.mark.parametrize(
    ("query_runner_factory", "expected_kql_status", "expected_stage_status"),
    [
        (None, "incomplete", "incomplete"),
        (
            lambda: (lambda wb, target: {"workbook": wb, "status": "failed", "executedQueryCount": 1, "failedQueryCount": 1}),
            "failed",
            "failed",
        ),
        (
            lambda: (lambda wb, target: {"workbook": wb, "status": "passed", "executedQueryCount": 0, "failedQueryCount": 0}),
            "incomplete",
            "incomplete",
        ),
        (
            lambda: (lambda wb, target: {"workbook": wb, "status": "passed", "executedQueryCount": True, "failedQueryCount": 0}),
            "incomplete",
            "incomplete",
        ),
        (
            lambda: (lambda wb, target: {"workbook": wb, "status": "passed", "executedQueryCount": 1}),
            "incomplete",
            "incomplete",
        ),
        (
            lambda: (lambda wb, target: (_ for _ in ()).throw(RuntimeError("kql-boom"))),
            "failed",
            "failed",
        ),
    ],
    ids=[
        "missing-kql-runner",
        "failed-kql-query",
        "incomplete-kql-zero-executed",
        "incomplete-kql-boolean-count",
        "incomplete-kql-missing-failure-count",
        "kql-runner-exception",
    ],
)
def test_orchestrator_kql_failure_or_incomplete_makes_strictly_zero_browser_calls(
    tmp_path: Path,
    query_runner_factory: Any,
    expected_kql_status: str,
    expected_stage_status: str,
) -> None:
    sol = _create_solution_fixture(tmp_path, with_workbook=True)
    pw_calls: list[tuple[str, dict[str, Any]]] = []

    def _pw_runner(wb: str, target: dict[str, Any]) -> dict[str, Any]:
        pw_calls.append((wb, target))
        return _valid_pw_result(wb)["workbooks"][0]

    orch = QualificationOrchestrator(
        sol,
        workbook_query_runner=query_runner_factory() if query_runner_factory else None,
        playwright_runner=_pw_runner,
        workbook_validation_mode="playwright",
    )
    orch.state["mockIngestionVerified"] = True
    orch.state["ruleParityVerified"] = "not_applicable"
    orch.state["qualificationStages"]["rule_parity"]["status"] = "not_applicable"
    orch._validate_runtime_query_consent = lambda: (True, [])  # type: ignore[method-assign]

    state = orch.run_workbook_qualification()
    stage = state["qualificationStages"]["workbook_qualification"]

    assert len(pw_calls) == 0
    assert stage["kqlStatus"] == expected_kql_status
    assert stage["browserStatus"] == "skipped"
    assert stage["status"] == expected_stage_status
    assert state["workbookQualificationVerified"] is False
    assert state["workbookContractResult"]["accepted"] is False
    assert state["workbookContractResult"]["playwrightVerification"]["reason"] == "kql-precondition-not-met"


@pytest.mark.parametrize(
    ("step_mode", "expected_passed"),
    [
        ("missing-steps", False),
        ("empty-steps", False),
        ("partial-steps", False),
        ("all-required-steps", True),
    ],
    ids=[
        "missing-checkedKinds-fails-closed",
        "empty-checkedKinds-fails-closed",
        "partial-checkedKinds-fails-closed",
        "all-required-checkedKinds-passes",
    ],
)
def test_playwright_checked_kinds_fail_closed(
    tmp_path: Path,
    step_mode: str,
    expected_passed: bool,
) -> None:
    plan = standalone_plan()
    plan["workbook"] = "XDR Workbooks/wb1.json"
    target = dict(plan["target"])
    capture = workbook_browser._DOMRun(plan, lambda: None).run(mock.Mock(), Page(plan))
    if step_mode == "missing-steps":
        capture.pop("steps")
    elif step_mode == "empty-steps":
        capture["steps"] = []
    elif step_mode == "partial-steps":
        capture["steps"] = capture["steps"][:1]

    with mock.patch(
        "solution_manager.qualification.workbook_playwright.require_locked_target",
        return_value=target,
    ):
        res = verify_workbook_playwright_rendering(
            tmp_path,
            workbooks=["XDR Workbooks/wb1.json"],
            target=target,
            playwright_runner=lambda wb, tgt: {"plan": plan, "capture": capture},
        )
    entry = res["workbooks"][0]
    if not expected_passed:
        assert len(entry["missingKinds"]) == len(REQUIRED_CHECK_KINDS)
        assert res["status"] == "failed"
        assert res["playwrightVerified"] is False
        assert entry["playwrightVerified"] is False
    else:
        assert entry["missingKinds"] == []
        assert set(entry["checkedKinds"]) >= REQUIRED_CHECK_KINDS
        assert res["status"] == "passed"
        assert res["playwrightVerified"] is True
        assert entry["playwrightVerified"] is True


@pytest.mark.parametrize(
    ("contract_mutator", "stage_mutator", "expected_gate"),
    [
        (lambda c: c.pop("kqlStatus"), lambda s: None, False),
        (lambda c: c.pop("browserStatus"), lambda s: None, False),
        (lambda c: None, lambda s: s.pop("kqlStatus"), False),
        (lambda c: None, lambda s: s.pop("browserStatus"), False),
        (lambda c: c.__setitem__("kqlStatus", "incomplete"), lambda s: None, False),
        (lambda c: c.__setitem__("browserStatus", "skipped"), lambda s: None, False),
        (lambda c: c["playwrightVerification"]["workbooks"][0].__setitem__("checkedKinds", []), lambda s: None, False),
        (lambda c: c["playwrightVerification"]["workbooks"][0].pop("checkedKinds"), lambda s: None, False),
        (lambda c: None, lambda s: None, True),
    ],
    ids=[
        "missing-contract-kqlStatus",
        "missing-contract-browserStatus",
        "missing-stage-kqlStatus",
        "missing-stage-browserStatus",
        "incomplete-contract-kqlStatus",
        "skipped-contract-browserStatus",
        "empty-playwright-checkedKinds",
        "missing-playwright-checkedKinds",
        "all-fields-present-and-passed",
    ],
)
def test_promotion_gate_and_contract_gate_fail_closed_on_missing_statuses(
    contract_mutator: Any,
    stage_mutator: Any,
    expected_gate: bool,
) -> None:
    contract = evaluate_workbook_qualification_outcome(
        workbooks=["XDR Workbooks/wb1.json"],
        mode="playwright",
        kql_runner_present=True,
        query_results=[_valid_query_result()],
        playwright_runner_present=True,
        playwright_result=_valid_pw_result(),
    )
    wb_stage: dict[str, Any] = {
        "status": "passed",
        "kqlStatus": "passed",
        "browserStatus": "passed",
        "functionalQualificationVerified": True,
        "workbookContractResult": contract,
    }
    contract_mutator(contract)
    stage_mutator(wb_stage)

    assert evaluate_workbook_contract_gate(contract, wb_stage=wb_stage) is expected_gate

    state = {
        "preflightPassed": True,
        "deploymentVerified": True,
        "mockIngestionVerified": True,
        "ruleParityVerified": True,
        "alertParityVerified": True,
        "sanitizedEvidenceReady": True,
        "expectedContentCounts": {"workbooksCount": 1},
        "workbookContractResult": contract,
        "qualificationStages": {"workbook_qualification": wb_stage},
    }
    gate = evaluate_qualification_promotion_gate(state)
    assert gate["gates"]["workbookQualificationVerified"] is expected_gate
    assert gate["passed"] is expected_gate


@pytest.mark.parametrize(
    ("mutation_desc", "mutate"),
    [
        ("cross-run-query-runId", lambda b: b["queryReceipt"].__setitem__("runId", "run-other")),
        ("cross-run-ui-runId", lambda b: b["uiReceipt"].__setitem__("runId", "run-other")),
        ("cross-run-deployment-runId", lambda b: b["deploymentReceipt"].__setitem__("runId", "run-other")),
        ("cross-target-query-target", lambda b: b["queryReceipt"].__setitem__("target", {"tenantId": "other", "workspaceId": "other"})),
        ("cross-target-ui-target", lambda b: b["uiReceipt"].__setitem__("target", {"tenantId": "other", "workspaceId": "other"})),
        ("cross-target-deployment-target", lambda b: b["deploymentReceipt"].__setitem__("target", {"tenantId": "other", "workspaceId": "other"})),
        ("cross-artifact-query-contentId", lambda b: b["queryReceipt"].__setitem__("contentId", "wb-other")),
        ("cross-artifact-ui-contentId", lambda b: b["uiReceipt"].__setitem__("contentId", "wb-other")),
        ("cross-artifact-deployment-contentId", lambda b: b["deploymentReceipt"].__setitem__("contentId", "wb-other")),
        ("cross-artifact-query-planSha256", lambda b: b["queryReceipt"].__setitem__("planSha256", "wrong-plan-sha")),
        ("cross-artifact-ui-planSha256", lambda b: b["uiReceipt"].__setitem__("planSha256", "wrong-plan-sha")),
        ("cross-artifact-deployment-planSha256", lambda b: b["deploymentReceipt"].__setitem__("planSha256", "wrong-plan-sha")),
        ("missing-deployment-planSha256", lambda b: b["deploymentReceipt"].pop("planSha256")),
        ("cross-artifact-deployment-workbookSha256", lambda b: b["deploymentReceipt"].__setitem__("workbookSha256", "stale-wb-sha")),
        ("embedded-plan-sha-mismatch", lambda b: b["queryReceipt"]["plan"].__setitem__("planSha256", "tampered-sha")),
    ],
)
def test_receipt_binding_mismatches_fail_closed(
    mutation_desc: str,
    mutate: Any,
) -> None:
    binding = _base_receipts()
    # Baseline passes
    baseline = validate_workbook_receipt_bindings(
        expected_run_id=binding["expectedRunId"],
        expected_target=binding["expectedTarget"],
        expected_content_id=binding["expectedContentId"],
        query_receipt=binding["queryReceipt"],
        ui_receipt=binding["uiReceipt"],
        deployment_receipt=binding["deploymentReceipt"],
        expected_query_plan_sha256=binding["expectedQueryPlanSha256"],
        expected_ui_plan_sha256=binding["expectedUiPlanSha256"],
        expected_deployment_plan_sha256=binding["expectedDeploymentPlanSha256"],
        expected_workbook_sha256=binding["expectedWorkbookSha256"],
    )
    assert baseline["valid"] is True, f"baseline failed before {mutation_desc}"

    mutate(binding)
    res = evaluate_workbook_qualification_outcome(
        workbooks=["XDR Workbooks/wb1.json"],
        mode="playwright",
        kql_runner_present=True,
        query_results=[_valid_query_result()],
        playwright_runner_present=True,
        playwright_result=_valid_pw_result(),
        receipt_binding=binding,
    )
    assert res["accepted"] is False
    assert res["status"] == "failed"
    assert res["workbookQualificationVerified"] is False
    assert res["receiptBinding"]["valid"] is False
    assert res["receiptBinding"]["errors"]


@pytest.mark.parametrize(
    ("flag_name", "mode", "expected_exit_code", "expected_status", "expected_browser"),
    [
        ("--mode", "playwright", 0, "passed", "passed"),
        ("--workbook-validation-mode", "playwright", 0, "passed", "passed"),
        ("--mode", "kql-only", 1, "incomplete", "incomplete"),
        ("--workbook-validation-mode", "kql-only", 1, "incomplete", "incomplete"),
    ],
    ids=[
        "cli-mode-playwright",
        "cli-workbook-validation-mode-playwright",
        "cli-mode-kql-only",
        "cli-workbook-validation-mode-kql-only",
    ],
)
def test_cli_workbook_qualify_mode_selection(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    flag_name: str,
    mode: str,
    expected_exit_code: int,
    expected_status: str,
    expected_browser: str,
) -> None:
    sol = _create_solution_fixture(tmp_path, with_workbook=True)
    evidence_path = tmp_path / "evidence.json"
    evidence_path.write_text(
        json.dumps({
            "workbooks": ["XDR Workbooks/SampleWorkbook.json"],
            "kqlRunnerPresent": True,
            "queryResults": [_valid_query_result("XDR Workbooks/SampleWorkbook.json")],
            "playwrightRunnerPresent": True,
            "playwrightResult": _valid_pw_result("XDR Workbooks/SampleWorkbook.json"),
            "receiptBinding": _base_receipts(),
        }),
        encoding="utf-8",
    )

    rc = cli.main([
        "workbook-qualify",
        "--solution", str(sol),
        flag_name, mode,
        "--evidence", str(evidence_path),
    ])
    captured = json.loads(capsys.readouterr().out)
    assert rc == expected_exit_code
    assert captured["workbookValidationMode"] == mode
    assert captured["status"] == expected_status
    assert captured["browserStatus"] == expected_browser


def test_cli_workbook_qualify_rejects_invalid_mode(tmp_path: Path) -> None:
    sol = _create_solution_fixture(tmp_path, with_workbook=False)
    with pytest.raises(SystemExit) as exc_info:
        cli.main(["workbook-qualify", "--solution", str(sol), "--mode", "invalid-mode"])
    assert exc_info.value.code == 2


def test_receipt_binding_accepts_4key_target_with_scope_sha_and_rejects_identity_mismatch() -> None:
    target_4key = {
        "tenantId": "11111111-1111-1111-1111-111111111111",
        "subscriptionId": "22222222-2222-2222-2222-222222222222",
        "workspaceResourceId": "/subscriptions/22222222-2222-2222-2222-222222222222/resourceGroups/rg-lab/providers/Microsoft.OperationalInsights/workspaces/ws-lab",
        "workspaceCustomerId": "33333333-3333-4333-8333-333333333333",
    }
    target_8key = {
        **target_4key,
        "resourceGroup": "rg-lab",
        "workspaceName": "ws-lab",
        "location": "eastus",
        "workspaceId": "33333333-3333-4333-8333-333333333333",
    }
    deployment_receipt = {
        "status": "passed",
        "runId": "run-real-001",
        "target": dict(target_4key),
        "contentId": "wb-content-001",
        "scopeSha256": "scope-sha-real-001",
        "workbookSha256": "wb-sha-real-001",
    }

    ok = validate_workbook_receipt_bindings(
        expected_run_id="run-real-001",
        expected_target=target_8key,
        expected_content_id="wb-content-001",
        deployment_receipt=deployment_receipt,
        expected_workbook_sha256="wb-sha-real-001",
    )
    assert ok == {"valid": True, "errors": []}

    # Mismatched identity key must fail closed
    mismatched_target = dict(target_4key)
    mismatched_target["subscriptionId"] = "99999999-9999-9999-9999-999999999999"
    bad_mismatch = validate_workbook_receipt_bindings(
        expected_run_id="run-real-001",
        expected_target=target_8key,
        expected_content_id="wb-content-001",
        deployment_receipt={**deployment_receipt, "target": mismatched_target},
        expected_workbook_sha256="wb-sha-real-001",
    )
    assert bad_mismatch["valid"] is False
    assert "deployment-receipt-target-mismatch" in bad_mismatch["errors"]

    # Missing identity key must fail closed
    missing_key_target = dict(target_4key)
    missing_key_target.pop("workspaceCustomerId")
    bad_missing = validate_workbook_receipt_bindings(
        expected_run_id="run-real-001",
        expected_target=target_8key,
        expected_content_id="wb-content-001",
        deployment_receipt={**deployment_receipt, "target": missing_key_target},
        expected_workbook_sha256="wb-sha-real-001",
    )
    assert bad_missing["valid"] is False
    assert "deployment-receipt-target-mismatch" in bad_missing["errors"]


def test_orchestrator_run_workbook_qualification_wires_receipt_binding(tmp_path: Path) -> None:
    sol = _create_solution_fixture(tmp_path, with_workbook=True)
    orch = QualificationOrchestrator(
        sol,
        workbook_query_runner=lambda wb, target: _valid_query_result(wb),
        playwright_runner=lambda wb, target: _valid_pw_result(wb)["workbooks"][0],
        workbook_validation_mode="playwright",
    )
    orch.state["mockIngestionVerified"] = True
    orch.state["qualificationStages"]["rule_parity"]["status"] = "passed"
    orch.state["ruleParityVerified"] = True
    orch._validate_runtime_query_consent = lambda: (True, [])  # type: ignore[method-assign]

    bad_binding = {
        "expectedContentId": "wb-sample-001",
        "deploymentReceipt": {
            "status": "passed",
            "runId": "run-different",
            "target": dict(orch.plan["target"]),
            "contentId": "wb-sample-001",
            "scopeSha256": "scope-sha-001",
        },
    }
    state = orch.run_workbook_qualification(receipt_binding=bad_binding)
    assert state["workbookQualificationVerified"] is False
    assert state["workbookContractResult"]["status"] == "failed"
    assert state["workbookContractResult"]["receiptBinding"]["valid"] is False
    assert "deployment-receipt-run-id-mismatch" in state["workbookContractResult"]["receiptBinding"]["errors"]


@pytest.mark.parametrize(
    "plan_mutation",
    [
        lambda qr: qr.pop("plan"),
        lambda qr: qr.__setitem__("plan", None),
        lambda qr: qr.__setitem__("plan", "not-a-mapping"),
        lambda qr: qr.__setitem__("plan", ["not-a-mapping"]),
    ],
    ids=[
        "query-plan-missing",
        "query-plan-none",
        "query-plan-string",
        "query-plan-list",
    ],
)
def test_receipt_binding_query_missing_or_non_mapping_plan_fails_closed(
    plan_mutation: Any,
) -> None:
    binding = _base_receipts()
    plan_mutation(binding["queryReceipt"])

    res = validate_workbook_receipt_bindings(
        expected_run_id=binding["expectedRunId"],
        expected_target=binding["expectedTarget"],
        expected_content_id=binding["expectedContentId"],
        query_receipt=binding["queryReceipt"],
        expected_query_plan_sha256=binding["expectedQueryPlanSha256"],
        expected_workbook_sha256=binding["expectedWorkbookSha256"],
    )
    assert res["valid"] is False
    assert "query-receipt-workbook-sha256-mismatch" in res["errors"]


def test_evaluate_outcome_playwright_partial_workbook_coverage_is_incomplete() -> None:
    wb1 = "XDR Workbooks/wb1.json"
    wb2 = "XDR Workbooks/wb2.json"

    # 1 of 2 workbooks passes Playwright, 2nd is missing -> incomplete (must NOT pass)
    partial = evaluate_workbook_qualification_outcome(
        workbooks=[wb1, wb2],
        mode="playwright",
        kql_runner_present=True,
        query_results=[_valid_query_result(wb1), _valid_query_result(wb2)],
        playwright_runner_present=True,
        playwright_result=_valid_pw_result(wb1),
    )
    assert partial["kqlStatus"] == "passed"
    assert partial["browserStatus"] == "incomplete"
    assert partial["status"] == "incomplete"
    assert partial["accepted"] is False
    assert partial["workbookQualificationVerified"] is False

    # 1 of 2 workbooks fails Playwright, 2nd is missing -> failed
    partial_failed = evaluate_workbook_qualification_outcome(
        workbooks=[wb1, wb2],
        mode="playwright",
        kql_runner_present=True,
        query_results=[_valid_query_result(wb1), _valid_query_result(wb2)],
        playwright_runner_present=True,
        playwright_result=_valid_pw_result(wb1, status="failed", playwright_verified=False),
    )
    assert partial_failed["kqlStatus"] == "passed"
    assert partial_failed["browserStatus"] == "failed"
    assert partial_failed["status"] == "failed"
    assert partial_failed["accepted"] is False
    assert partial_failed["workbookQualificationVerified"] is False

    # Both workbooks pass Playwright -> passed
    full_pw = {
        "status": "passed",
        "playwrightVerified": True,
        "workbooks": [
            _valid_pw_result(wb1)["workbooks"][0],
            _valid_pw_result(wb2)["workbooks"][0],
        ],
        "reasons": [],
    }
    complete = evaluate_workbook_qualification_outcome(
        workbooks=[wb1, wb2],
        mode="playwright",
        kql_runner_present=True,
        query_results=[_valid_query_result(wb1), _valid_query_result(wb2)],
        playwright_runner_present=True,
        playwright_result=full_pw,
    )
    assert complete["kqlStatus"] == "passed"
    assert complete["browserStatus"] == "passed"
    assert complete["status"] == "passed"
    assert complete["accepted"] is True
    assert complete["workbookQualificationVerified"] is True


