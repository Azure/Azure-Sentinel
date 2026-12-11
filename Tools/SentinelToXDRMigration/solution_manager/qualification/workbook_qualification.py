from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Mapping, Sequence
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from solution_manager.core.artifacts import report_directory, write_json_artifact
from solution_manager.core.content_paths import content_path
from solution_manager.migration.workbook_workflow import enabled, selected_workbook_references, verify_inventory
from solution_manager.qualification.workbook_browser_contracts import REQUIRED_CHECK_KINDS
from solution_manager.qualification.workbook_constants import REQUIRED_UI_KINDS

WORKBOOK_VALIDATION_MODES: tuple[str, ...] = ("playwright", "kql-only")
_TARGET_IDENTITY_KEYS: tuple[str, ...] = (
    "tenantId",
    "subscriptionId",
    "workspaceResourceId",
    "workspaceCustomerId",
)


def _targets_match(expected_target: Mapping[str, Any], receipt_target: Any) -> bool:
    """Compare target identity keys when canonical keys are present; fail closed on missing/mismatched keys."""
    if not isinstance(receipt_target, Mapping) or not receipt_target:
        return False
    if all(key in expected_target for key in _TARGET_IDENTITY_KEYS):
        for key in _TARGET_IDENTITY_KEYS:
            expected_val = expected_target.get(key)
            actual_val = receipt_target.get(key)
            if (
                not isinstance(expected_val, str)
                or not expected_val.strip()
                or not isinstance(actual_val, str)
                or not actual_val.strip()
                or actual_val != expected_val
            ):
                return False
        return True
    return receipt_target == expected_target


def normalize_workbook_validation_mode(mode: str | None) -> str:
    """Validate and normalize workbook qualification mode (fail-closed on unknown values)."""
    if mode is None:
        return "playwright"
    if mode not in WORKBOOK_VALIDATION_MODES:
        raise ValueError(
            f"Unsupported workbook_validation_mode: {mode!r}; expected 'playwright' or 'kql-only'."
        )
    return mode


def validate_workbook_receipt_bindings(
    *,
    expected_run_id: str,
    expected_target: Mapping[str, Any],
    expected_content_id: str,
    query_receipt: Mapping[str, Any] | None = None,
    ui_receipt: Mapping[str, Any] | None = None,
    deployment_receipt: Mapping[str, Any] | None = None,
    expected_query_plan_sha256: str | None = None,
    expected_ui_plan_sha256: str | None = None,
    expected_deployment_plan_sha256: str | None = None,
    expected_workbook_sha256: str | None = None,
) -> dict[str, Any]:
    """Pure fail-closed receipt binding check across query, UI, and deployment receipts.

    Enforces consistent runId, target, contentId, and planSha256 (plus optional workbookSha256).
    """
    errors: list[str] = []
    if not isinstance(expected_run_id, str) or not expected_run_id.strip():
        errors.append("expected-run-id-missing")
    if not isinstance(expected_target, Mapping) or not expected_target:
        errors.append("expected-target-missing")
    if not isinstance(expected_content_id, str) or not expected_content_id.strip():
        errors.append("expected-content-id-missing")

    checks: tuple[tuple[str, Mapping[str, Any] | None, str | None], ...] = (
        ("query", query_receipt, expected_query_plan_sha256),
        ("ui", ui_receipt, expected_ui_plan_sha256),
        ("deployment", deployment_receipt, expected_deployment_plan_sha256),
    )
    for kind, receipt, expected_plan_sha in checks:
        if receipt is None:
            continue
        if not isinstance(receipt, Mapping):
            errors.append(f"{kind}-receipt-not-mapping")
            continue
        if receipt.get("runId") != expected_run_id:
            errors.append(f"{kind}-receipt-run-id-mismatch")
        if not _targets_match(expected_target, receipt.get("target")):
            errors.append(f"{kind}-receipt-target-mismatch")
        if receipt.get("contentId") != expected_content_id:
            errors.append(f"{kind}-receipt-content-id-mismatch")
        plan_sha = receipt.get("planSha256")
        if kind == "deployment" and plan_sha is None:
            binding_sha = receipt.get("scopeSha256")
        else:
            binding_sha = plan_sha
        if not isinstance(binding_sha, str) or not binding_sha.strip():
            errors.append(f"{kind}-receipt-plan-sha256-missing")
        else:
            if expected_plan_sha is not None and binding_sha != expected_plan_sha:
                errors.append(f"{kind}-receipt-plan-sha256-mismatch")
            embedded_plan = receipt.get("plan")
            if isinstance(embedded_plan, Mapping):
                embedded_sha = (
                    embedded_plan.get("scopeSha256")
                    if kind == "deployment" and plan_sha is None and "planSha256" not in embedded_plan
                    else embedded_plan.get("planSha256")
                )
                if embedded_sha != binding_sha:
                    errors.append(f"{kind}-receipt-plan-sha256-mismatch")
        if expected_workbook_sha256 is not None:
            if kind == "deployment":
                wb_sha = receipt.get("workbookSha256") or receipt.get("targetSha256")
                if wb_sha != expected_workbook_sha256:
                    errors.append("deployment-receipt-workbook-sha256-mismatch")
            elif kind == "ui":
                if receipt.get("targetSha256") != expected_workbook_sha256:
                    errors.append("ui-receipt-workbook-sha256-mismatch")
            elif kind == "query":
                embedded_plan = receipt.get("plan")
                if not isinstance(embedded_plan, Mapping) or embedded_plan.get("targetSha256") != expected_workbook_sha256:
                    errors.append("query-receipt-workbook-sha256-mismatch")

    return {"valid": not errors, "errors": errors}


def _playwright_workbook_entry_passed(entry: Any) -> bool:
    if not isinstance(entry, Mapping):
        return False
    if entry.get("status") != "passed":
        return False
    if "tilesRendered" in entry and entry.get("tilesRendered") is not True:
        return False
    if "playwrightVerified" in entry and entry.get("playwrightVerified") is not True:
        return False
    if entry.get("saveEditObserved") is True:
        return False
    if entry.get("queryErrors") or entry.get("javascriptErrors"):
        return False
    if entry.get("missingKinds"):
        return False
    raw_checked = entry.get("checkedKinds")
    if not isinstance(raw_checked, (list, tuple, set)):
        return False
    checked = set(raw_checked)
    if not checked or not (
        set(REQUIRED_UI_KINDS).issubset(checked)
        or REQUIRED_CHECK_KINDS.issubset(checked)
    ):
        return False
    return True


def evaluate_workbook_contract_gate(
    contract_result: Any,
    wb_stage: Mapping[str, Any] | None = None,
    *,
    has_zero_workbooks: bool = False,
) -> bool | str:
    """Single pure fail-closed gate evaluator for workbook qualification promotion.

    Never defaults missing kqlStatus or browserStatus to 'passed'.
    """
    if has_zero_workbooks:
        return "not_applicable"
    if not isinstance(contract_result, Mapping):
        return False
    pw = contract_result.get("playwrightVerification")
    pw_workbooks = pw.get("workbooks") if isinstance(pw, Mapping) else None
    pw_entries_ok = (
        isinstance(pw_workbooks, Sequence)
        and not isinstance(pw_workbooks, (str, bytes))
        and len(pw_workbooks) > 0
        and all(_playwright_workbook_entry_passed(item) for item in pw_workbooks)
    )
    receipt_binding = contract_result.get("receiptBinding")
    binding_ok = (
        True
        if receipt_binding is None
        else isinstance(receipt_binding, Mapping) and receipt_binding.get("valid") is True
    )
    contract_verified = bool(
        contract_result.get("accepted") is True
        and contract_result.get("status") == "passed"
        and contract_result.get("kqlStatus") == "passed"
        and contract_result.get("browserStatus") == "passed"
        and isinstance(pw, Mapping)
        and pw.get("status") == "passed"
        and pw.get("playwrightVerified") is True
        and pw_entries_ok
        and binding_ok
    )
    if wb_stage is None:
        return contract_verified
    if not isinstance(wb_stage, Mapping):
        return False
    return bool(
        wb_stage.get("status") == "passed"
        and wb_stage.get("functionalQualificationVerified") is True
        and wb_stage.get("kqlStatus") == "passed"
        and wb_stage.get("browserStatus") == "passed"
        and contract_verified
    )


def evaluate_workbook_qualification_outcome(
    *,
    workbooks: Sequence[str],
    mode: str | None = "playwright",
    kql_runner_present: bool = True,
    query_results: Sequence[Mapping[str, Any]] | None = None,
    playwright_runner_present: bool = True,
    playwright_result: Mapping[str, Any] | None = None,
    expected_workbook_count: int | None = None,
    receipt_binding: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Single pure evaluator for workbook qualification outcome (KQL-first + fail-closed)."""
    validation_mode = normalize_workbook_validation_mode(mode)
    wb_list = [str(w) for w in workbooks]

    if not wb_list:
        if expected_workbook_count is None or expected_workbook_count == 0:
            return {
                "accepted": True,
                "status": "not_applicable",
                "kqlStatus": "not_applicable",
                "browserStatus": "not_applicable",
                "workbookQualificationVerified": "not_applicable",
                "workbookValidationMode": validation_mode,
                "workbooks": [],
                "kqlErrors": [],
                "queryValidation": [],
                "playwrightVerification": {
                    "status": "not_applicable",
                    "playwrightVerified": False,
                    "workbooks": [],
                    "reasons": [],
                },
                "receiptBinding": {"valid": True, "errors": []},
                "reasons": [],
            }
        missing_msg = "No converted Defender XDR Workbooks were found in inventory."
        return {
            "accepted": False,
            "status": "failed",
            "kqlStatus": "failed",
            "browserStatus": "failed",
            "workbookQualificationVerified": False,
            "workbookValidationMode": validation_mode,
            "workbooks": [],
            "kqlErrors": [missing_msg],
            "queryValidation": [],
            "playwrightVerification": {
                "status": "failed",
                "playwrightVerified": False,
                "workbooks": [],
                "reasons": [missing_msg],
            },
            "receiptBinding": {"valid": True, "errors": []},
            "reasons": [missing_msg],
        }

    kql_errors: list[str] = []
    normalized_query_results: list[dict[str, Any]] = []
    if not kql_runner_present:
        kql_status = "incomplete"
        kql_errors.append("Defender Workbook live KQL query runner was not provided.")
    else:
        any_kql_failed = False
        any_kql_incomplete = False
        supplied = list(query_results or [])
        by_wb: dict[str, list[dict[str, Any]]] = {}
        for item in supplied:
            entry = dict(item) if isinstance(item, Mapping) else {}
            normalized_query_results.append(entry)
            wb_key = str(entry.get("workbook") or "")
            by_wb.setdefault(wb_key, []).append(entry)
            for err in (entry.get("errors") or entry.get("reasons") or []):
                if str(err) and str(err) not in kql_errors:
                    kql_errors.append(str(err))

        if len(supplied) < len(wb_list):
            any_kql_incomplete = True

        for wb_path in wb_list:
            matches = by_wb.get(wb_path)
            if not matches:
                any_kql_incomplete = True
                continue
            for q_res in matches:
                executed = q_res.get("executedQueryCount")
                failed = q_res.get("failedQueryCount")
                if q_res.get("status") == "failed" or (type(failed) is int and failed > 0):
                    any_kql_failed = True
                elif (
                    q_res.get("status") != "passed"
                    or q_res.get("workbook") != wb_path
                    or type(executed) is not int
                    or executed <= 0
                    or type(failed) is not int
                    or failed != 0
                ):
                    any_kql_incomplete = True

        for entry in normalized_query_results:
            wb_key = entry.get("workbook")
            if wb_key not in wb_list:
                failed = entry.get("failedQueryCount")
                if entry.get("status") == "failed" or (type(failed) is int and failed > 0):
                    any_kql_failed = True
                else:
                    any_kql_incomplete = True

        if any_kql_failed:
            kql_status = "failed"
            if not kql_errors:
                kql_errors.append("One or more Defender Workbook live KQL queries failed validation.")
        elif any_kql_incomplete:
            kql_status = "incomplete"
            if not kql_errors:
                kql_errors.append("Defender Workbook live KQL query validation is incomplete.")
        else:
            kql_status = "passed"

    queries_ok = kql_status == "passed"

    if validation_mode == "kql-only":
        pw_res: dict[str, Any] = {
            "status": "skipped",
            "reason": "kql-only-mode-selected",
            "playwrightVerified": False,
            "workbooks": [],
            "reasons": [
                "Playwright UI verification was skipped (kql-only mode); full workbook qualification is incomplete."
            ],
        }
        browser_status = "incomplete"
        pw_ok = False
    elif not queries_ok:
        pw_res = {
            "status": "skipped",
            "reason": "kql-precondition-not-met",
            "playwrightVerified": False,
            "workbooks": [],
            "reasons": [],
        }
        browser_status = "skipped"
        pw_ok = False
    elif not playwright_runner_present:
        pw_res = {
            "status": "incomplete",
            "reason": "playwright-runner-missing",
            "playwrightVerified": False,
            "workbooks": [],
            "reasons": [
                "Playwright UI runner was not provided; workbook browser qualification is incomplete."
            ],
        }
        browser_status = "incomplete"
        pw_ok = False
    elif not isinstance(playwright_result, Mapping):
        pw_res = {
            "status": "incomplete",
            "reason": "playwright-result-missing",
            "playwrightVerified": False,
            "workbooks": [],
            "reasons": [
                "Playwright UI verification result was not provided; workbook browser qualification is incomplete."
            ],
        }
        browser_status = "incomplete"
        pw_ok = False
    else:
        pw_res = dict(playwright_result)
        pw_workbooks = pw_res.get("workbooks")
        if not isinstance(pw_workbooks, Sequence) or isinstance(pw_workbooks, (str, bytes)):
            pw_ok = False
            browser_status = "failed"
        else:
            by_pw_wb: dict[str, list[Any]] = {}
            any_pw_failed = False
            any_pw_incomplete = False
            for item in pw_workbooks:
                if not isinstance(item, Mapping):
                    any_pw_failed = True
                    continue
                wb_key = str(item.get("workbook") or "")
                by_pw_wb.setdefault(wb_key, []).append(item)
                if not _playwright_workbook_entry_passed(item):
                    any_pw_failed = True

            for wb_path in wb_list:
                if not by_pw_wb.get(wb_path):
                    any_pw_incomplete = True

            if (
                any_pw_failed
                or pw_res.get("status") == "failed"
                or (
                    not any_pw_incomplete
                    and (pw_res.get("playwrightVerified") is not True or pw_res.get("status") != "passed")
                )
            ):
                pw_ok = False
                browser_status = "failed"
            elif any_pw_incomplete or pw_res.get("status") != "passed" or pw_res.get("playwrightVerified") is not True:
                pw_ok = False
                browser_status = "incomplete"
            else:
                pw_ok = True
                browser_status = "passed"

    if receipt_binding is not None:
        binding_res = validate_workbook_receipt_bindings(
            expected_run_id=receipt_binding.get("expectedRunId", ""),
            expected_target=receipt_binding.get("expectedTarget") or {},
            expected_content_id=receipt_binding.get("expectedContentId", ""),
            query_receipt=receipt_binding.get("queryReceipt"),
            ui_receipt=receipt_binding.get("uiReceipt"),
            deployment_receipt=receipt_binding.get("deploymentReceipt"),
            expected_query_plan_sha256=receipt_binding.get("expectedQueryPlanSha256"),
            expected_ui_plan_sha256=receipt_binding.get("expectedUiPlanSha256"),
            expected_deployment_plan_sha256=receipt_binding.get("expectedDeploymentPlanSha256"),
            expected_workbook_sha256=receipt_binding.get("expectedWorkbookSha256"),
        )
    else:
        binding_res = {"valid": True, "errors": []}

    binding_ok = bool(binding_res["valid"])

    if not binding_ok or kql_status == "failed" or browser_status == "failed":
        aggregate_status = "failed"
    elif kql_status == "passed" and browser_status == "passed":
        aggregate_status = "passed"
    else:
        aggregate_status = "incomplete"

    wb_verified = bool(aggregate_status == "passed" and queries_ok and pw_ok and binding_ok)

    reasons: list[str] = []
    for err in kql_errors:
        if err not in reasons:
            reasons.append(err)
    if not pw_ok and browser_status != "skipped":
        for err in (
            pw_res.get("reasons")
            or ["Playwright visual/tile rendering verification did not complete."]
        ):
            if str(err) and str(err) not in reasons:
                reasons.append(str(err))
    for err in binding_res["errors"]:
        if err not in reasons:
            reasons.append(err)

    return {
        "accepted": wb_verified,
        "status": aggregate_status,
        "kqlStatus": kql_status,
        "browserStatus": browser_status,
        "workbookQualificationVerified": wb_verified,
        "kqlErrors": list(kql_errors),
        "workbookValidationMode": validation_mode,
        "workbooks": wb_list,
        "queryValidation": normalized_query_results,
        "playwrightVerification": pw_res,
        "receiptBinding": binding_res,
        "reasons": reasons,
    }


def _sha(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _seal(value: dict[str, Any]) -> str:
    return _sha(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode())


def _context(solution: str | Path) -> tuple[Path, dict[str, Any], dict[str, str]]:
    from solution_manager.core.workflow import _load

    root = Path(solution).expanduser().resolve()
    _, state = _load(root)
    context = state["context"]
    if not enabled(state) or context.get("workflowProfile") != "qualification":
        raise ValueError("workbook query/UI qualification requires an enabled Qualification run")
    if context.get("targetContextLocked") is not True:
        raise ValueError("workbook qualification requires the locked Qualification target")
    target = {
        key: context[key]
        for key in ("tenantId", "subscriptionId", "workspaceResourceId", "workspaceCustomerId")
    }
    if any(not isinstance(value, str) or not value for value in target.values()):
        raise ValueError("workbook qualification target is incomplete")
    verify_inventory(root, state)
    return root, state, target


def plan_workbook_queries(
    solution: str | Path,
    *,
    workbook: str,
    seed: int = 42,
    clock: str,
    scale: int = 1,
    recipe: str = "syslog-operational-v1",
) -> dict[str, Any]:
    from solution_manager.migration._workbook_core.workbook_fixtures import harness_files
    from solution_manager.migration._workbook_core.workbook_mock import build, configuration
    from solution_manager.migration.workbooks import validate_workbooks

    root, state, target = _context(solution)
    selected = selected_workbook_references(root)
    path = content_path(root, workbook)
    if path not in selected:
        raise ValueError("query qualification requires an explicitly selected Defender workbook")
    validation = validate_workbooks(root, selected_only=True)
    if validation["invalid"] or validation["valid"] != len(selected):
        raise ValueError("selected workbooks have unresolved structural or review blockers")
    converted = json.loads(path.read_text(encoding="utf-8-sig"))
    source = content_path(root, converted["contentProvenance"]["source"]["path"])
    if _sha(source.read_bytes()) != converted["contentProvenance"]["source"]["sha256"]:
        raise ValueError("workbook qualification source provenance is stale")
    config = configuration(
        seed, clock, scale, recipe, "run-" + _sha(state["runId"].encode())[:16]
    )
    bundle = build(source.read_bytes(), config)
    manifest = json.loads(bundle["manifest.json"])
    harnesses = harness_files(
        manifest, json.loads(source.read_text(encoding="utf-8-sig")), converted
    )
    entries = []
    for case in manifest["cases"]:
        for side, suffix in (("sentinel", "sentinel"), ("advanced-hunting", "ah")):
            name = f"{case['id']}.{suffix}.kql"
            query = harnesses[name]
            if query.encode() != bundle["harnesses/" + name]:
                raise ValueError("authored workbook queries differ from the reviewed fixture oracle")
            entries.append({
                "caseId": case["id"],
                "side": side,
                "sourcePath": case["sourcePath"],
                "outputPath": case["outputPath"],
                "originalQuerySha256": case["querySha256"],
                "query": query,
                "querySha256": _sha(query.encode()),
                "expected": case["expected"],
            })
    diagnostic = json.loads(bundle["diagnostic.json"])["expected"]
    for side, suffix in (("sentinel", "sentinel"), ("advanced-hunting", "ah")):
        query = bundle[f"harnesses/diagnostic-hourly.{suffix}.kql"].decode()
        entries.append({
            "caseId": "diagnostic-hourly",
            "side": side,
            "sourcePath": None,
            "outputPath": None,
            "originalQuerySha256": None,
            "query": query,
            "querySha256": _sha(query.encode()),
            "expected": diagnostic,
        })
    plan = {
        "schemaVersion": "1.0.0",
        "operation": "workbook-query-qualification",
        "runId": state["runId"],
        "target": target,
        "workbook": path.relative_to(root).as_posix(),
        "contentId": converted["xdrMetadata"]["contentId"],
        "sourceSha256": _sha(source.read_bytes()),
        "targetSha256": _sha(path.read_bytes()),
        "fixtureConfig": config,
        "fixtureProvenance": manifest["provenance"],
        "queries": entries,
        "ingestion": "not-ingestible",
        "uiStatus": "not-run",
    }
    plan["planSha256"] = _seal(plan)
    return plan


def _current_plan(solution: str | Path, plan: dict[str, Any]) -> dict[str, Any]:
    config = plan["fixtureConfig"]
    current = plan_workbook_queries(
        solution, workbook=plan["workbook"], seed=config["seed"],
        clock=config["clock"], scale=config["scale"], recipe=config["recipe"],
    )
    if current != plan:
        raise ValueError("workbook query plan is stale or has been edited")
    return current


def review_workbook_query_consent(
    plan: dict[str, Any], *, actor: str, reference: str, approved: bool,
) -> dict[str, Any]:
    if not actor.strip() or not reference.strip() or not isinstance(approved, bool):
        raise ValueError("workbook query consent requires an actor, reference, and affirmative decision")
    if plan.get("operation") not in {"workbook-query-qualification", "workbook-ui-qualification"}:
        raise ValueError("workbook consent cannot authorize other operations")
    return {
        "schemaVersion": "1.0.0",
        "operation": plan["operation"],
        "runId": plan["runId"],
        "target": plan["target"],
        "planSha256": plan["planSha256"],
        "approved": approved,
        "withdrawn": False,
        "actor": actor,
        "reference": reference,
    }


def _check_consent(plan: dict[str, Any], consent: dict[str, Any]) -> None:
    if (
        consent.get("schemaVersion") != "1.0.0"
        or consent.get("approved") is not True
        or consent.get("withdrawn") is not False
        or not str(consent.get("actor") or "").strip()
        or not str(consent.get("reference") or "").strip()
        or any(consent.get(key) != plan[key] for key in (
            "operation", "runId", "target", "planSha256",
        ))
    ):
        raise ValueError("current exact workbook harness query consent is missing, stale, or withdrawn")


def _current_inputs(solution: str | Path, plan: dict[str, Any]) -> None:
    root, state, target = _context(solution)
    path = content_path(root, plan["workbook"])
    if (
        state["runId"] != plan["runId"] or target != plan["target"]
        or path not in selected_workbook_references(root)
        or _sha(path.read_bytes()) != plan["targetSha256"]
    ):
        raise ValueError("workbook qualification inputs or target changed during execution")
    source = json.loads(path.read_text(encoding="utf-8-sig"))["contentProvenance"]["source"]
    if _sha(content_path(root, source["path"]).read_bytes()) != plan["sourceSha256"]:
        raise ValueError("workbook qualification source changed during execution")


def execute_workbook_queries(
    solution: str | Path,
    plan: dict[str, Any],
    *,
    read_consent: Callable[[], dict[str, Any]],
    providers: dict[str, Callable[[str, dict[str, str]], dict[str, Any]]],
    family_timeout_seconds: int = 1800,
) -> dict[str, Any]:
    from solution_manager.core.workflow import _run_writer_lock

    if isinstance(family_timeout_seconds, bool) or not isinstance(family_timeout_seconds, int) or not 1 <= family_timeout_seconds <= 21600:
        raise ValueError("workbook query family timeout must be an integer between 1 and 21600 seconds")
    with _run_writer_lock(report_directory(solution) / "workbook-qualification-executor"):
        return _execute_workbook_queries(
            solution, plan, read_consent=read_consent, providers=providers,
            family_timeout_seconds=family_timeout_seconds,
        )


def _execute_workbook_queries(
    solution: str | Path, plan: dict[str, Any], *,
    read_consent: Callable[[], dict[str, Any]],
    providers: dict[str, Callable[[str, dict[str, str]], dict[str, Any]]],
    family_timeout_seconds: int,
) -> dict[str, Any]:
    from solution_manager.migration._workbook_core.workbook_fixtures import assert_result

    _current_plan(solution, plan)
    _check_consent(plan, read_consent())
    if set(providers) != {"sentinel", "advanced-hunting"}:
        raise ValueError("qualification requires independent Sentinel and Advanced Hunting providers")
    if providers["sentinel"] is providers["advanced-hunting"]:
        raise ValueError("the two qualification sides must use independent providers")
    root = Path(solution).expanduser().resolve()
    path = report_directory(root) / f"workbook-queries.{plan['contentId']}.json"
    running = {
        "schemaVersion": "1.0.0", "status": "running", "runId": plan["runId"],
        "target": plan["target"], "contentId": plan["contentId"],
        "planSha256": plan["planSha256"], "plan": plan,
        "results": [], "uiStatus": "not-run", "ingestion": "not-run",
    }
    if path.is_file():
        prior = json.loads(path.read_text(encoding="utf-8-sig"))
        archive = path.with_name(f"{path.stem}.{_sha(path.read_bytes())}.json")
        write_json_artifact(root, archive, prior)
    write_json_artifact(root, path, running)
    deadline = time.monotonic() + family_timeout_seconds
    captured = []
    for entry in plan["queries"]:
        if time.monotonic() >= deadline:
            write_json_artifact(root, path, {
                **running, "status": "failed", "results": captured,
                "error": "query-family-timeout",
            })
            raise ValueError("bounded workbook query family timeout expired")
        _current_inputs(solution, plan)
        _check_consent(plan, read_consent())
        result = providers[entry["side"]](entry["query"], plan["target"])
        if time.monotonic() >= deadline:
            write_json_artifact(root, path, {
                **running, "status": "failed", "results": captured,
                "error": "query-family-timeout",
            })
            raise ValueError("bounded workbook query family timeout expired")
        if (
            not isinstance(result, dict)
            or result.get("status") != "passed"
            or result.get("complete") is not True
            or result.get("provider") != entry["side"]
            or result.get("target") != plan["target"]
            or result.get("querySha256") != entry["querySha256"]
        ):
            write_json_artifact(root, path, {
                **running, "status": "failed", "results": captured,
                "failedCase": {"caseId": entry["caseId"], "side": entry["side"]},
                "providerFailure": result,
            })
            raise ValueError(f"workbook query execution failed or is incomplete: {entry['side']}/{entry['caseId']}")
        try:
            assert_result(entry["expected"], result["result"])
        except (AssertionError, KeyError, TypeError, ValueError) as exc:
            write_json_artifact(root, path, {
                **running, "status": "failed", "results": captured,
                "failedCase": {"caseId": entry["caseId"], "side": entry["side"]},
                "error": "exact-result-mismatch",
            })
            raise ValueError(
                f"exact workbook result mismatch: {entry['side']}/{entry['caseId']}"
            ) from exc
        captured.append({
            "caseId": entry["caseId"],
            "side": entry["side"],
            "querySha256": entry["querySha256"],
            "status": "passed",
            "provider": result["provider"],
            "result": result["result"],
        })
    _current_plan(solution, plan)
    final_consent = read_consent()
    _check_consent(plan, final_consent)
    receipt = {
        "schemaVersion": "1.0.0",
        "status": "passed",
        "operation": plan["operation"],
        "runId": plan["runId"],
        "target": plan["target"],
        "contentId": plan["contentId"],
        "planSha256": plan["planSha256"],
        "plan": plan,
        "approval": final_consent,
        "results": captured,
        "completedAt": datetime.now(timezone.utc).isoformat(),
        "ingestion": "not-run",
        "uiStatus": "not-run",
    }
    write_json_artifact(root, path, receipt)
    return {"status": "passed", "cases": len(captured), "reportPath": str(path), "uiStatus": "not-run"}


def default_query_providers(
    *, state_dir: str | Path | None = None,
) -> dict[str, Callable[[str, dict[str, str]], dict[str, Any]]]:
    def sentinel(query: str, target: dict[str, str]) -> dict[str, Any]:
        from solution_manager.qualification.logs_query import (
            azure_cli_credential, execute_workspace_query, logs_query_client,
            verify_azure_cli_target,
        )

        verify_azure_cli_target(target)
        client = logs_query_client(azure_cli_credential(target))
        try:
            response = execute_workspace_query(client, target["workspaceCustomerId"], query)
        finally:
            client.close()
        tables = response.get("tables") or []
        complete = response.get("status") == "passed" and response.get("partial") is False and len(tables) == 1
        return {
            "status": "passed" if complete else "failed",
            "complete": complete, "provider": "sentinel", "target": target,
            "querySha256": _sha(query.encode()),
            "result": _normalize_result(tables[0]["columns"], tables[0]["rows"]) if complete else None,
            "error": response.get("error"),
        }

    def advanced_hunting(query: str, target: dict[str, str]) -> dict[str, Any]:
        from solution_manager.core.onboarding import _state_dir
        from solution_manager.qualification.runtime import _advanced_hunting_token, run_advanced_hunting_query

        token = _advanced_hunting_token(_state_dir(state_dir), tenant_id=target["tenantId"])
        response = run_advanced_hunting_query(
            query, _token=token, capture_full_results=True,
        )
        complete = response.get("ok") is True and isinstance(response.get("results"), list)
        return {
            "status": "passed" if complete else "failed",
            "complete": complete, "provider": "advanced-hunting", "target": target,
            "querySha256": _sha(query.encode()),
            "result": _normalize_result(response["schema"], response["results"]) if complete else None,
            "error": response.get("error"),
        }

    return {"sentinel": sentinel, "advanced-hunting": advanced_hunting}


def _normalize_result(columns: list[dict[str, str]], rows: list[Any]) -> dict[str, Any]:
    aliases = {
        "string": "string", "datetime": "datetime", "int64": "long",
        "long": "long", "int32": "int", "int": "int", "double": "real",
        "real": "real", "boolean": "bool", "bool": "bool", "dynamic": "dynamic",
    }
    normalized = []
    for column in columns:
        name = column.get("name", column.get("Name"))
        raw_type = column.get("type", column.get("Type"))
        if not isinstance(name, str) or not isinstance(raw_type, str) or raw_type.lower() not in aliases:
            raise ValueError("query provider returned an unsupported or malformed column schema")
        normalized.append({"name": name, "type": aliases[raw_type.lower()]})
    names = [column["name"] for column in normalized]
    if len(set(names)) != len(names):
        raise ValueError("query provider returned duplicate columns")
    values = []
    for row in rows:
        if isinstance(row, dict):
            if {key for key in row if not (isinstance(key, str) and key.endswith("@odata.type"))
                    or key in names} != set(names):
                raise ValueError("query provider row keys differ from its schema")
            cells = [row[name] for name in names]
        elif isinstance(row, list) and len(row) == len(names):
            cells = list(row)
        else:
            raise ValueError("query provider returned a malformed result row")
        for index, column in enumerate(normalized):
            if column["type"] == "datetime" and cells[index] is not None:
                value = cells[index]
                if isinstance(value, dict) and set(value) == {"$datetime"}:
                    value = value["$datetime"]
                if not isinstance(value, str):
                    raise ValueError("query provider returned an invalid datetime cell")
                timestamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if timestamp.tzinfo is None:
                    raise ValueError("query provider returned a timezone-less datetime cell")
                cells[index] = timestamp.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        values.append(cells)
    return {"columns": normalized, "rows": values}


def plan_workbook_ui(
    solution: str | Path, *, workbook: str, url: str,
    readiness_selectors: dict[str, str],
    steps: list[dict[str, Any]],
    background_activity_review: str,
    browser_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    root, state, target = _context(solution)
    path = content_path(root, workbook)
    if path not in selected_workbook_references(root):
        raise ValueError("UI qualification requires an explicitly selected Defender workbook")
    from solution_manager.qualification.workbook_browser_contracts import (
        OPTIONAL_CHECK_KINDS, REQUIRED_CHECK_KINDS, validate_portal_url,
    )

    portal = validate_portal_url(url)
    if (
        not {"tenant", "workbook", "ready"} <= readiness_selectors.keys()
        or readiness_selectors.keys() - {"tenant", "workbook", "ready", "workspace"}
        or any(not value.strip() for value in readiness_selectors.values())
        or not background_activity_review.strip()
    ):
        raise ValueError("UI readiness selectors and background/service-worker review are required")
    required = REQUIRED_CHECK_KINDS
    kinds = {step.get("kind") for step in steps}
    if (
        not required <= kinds or kinds - required - OPTIONAL_CHECK_KINDS
        or any(not str(step.get("id") or "").strip() for step in steps)
        or len({step["id"] for step in steps}) != len(steps)
        or any(step.get("action") not in {"observe", "select", "reload", "drill-down", "click"} for step in steps)
    ):
        raise ValueError("UI plan must include every reviewed check and only permitted non-edit actions")
    if (portal == "portal.azure.com" or kinds & OPTIONAL_CHECK_KINDS) and browser_config is None:
        raise ValueError("Azure fallback and extended UI checks require a reviewed versioned browser configuration")
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    plan = {
        "schemaVersion": "1.0.0",
        "operation": "workbook-ui-qualification",
        "runId": state["runId"],
        "target": target,
        "workbook": path.relative_to(root).as_posix(),
        "contentId": document["xdrMetadata"]["contentId"],
        "instanceId": document["xdrMetadata"]["instanceId"],
        "targetSha256": _sha(path.read_bytes()),
        "url": url,
        "readinessSelectors": readiness_selectors,
        "steps": steps,
        "backgroundActivityReview": background_activity_review,
        "saveEditAllowed": False,
        "browserWideNoWriteSandbox": False,
    }
    if browser_config is not None:
        from solution_manager.qualification.workbook_browser_contracts import validate_browser_config

        source = document["contentProvenance"]["source"]
        source_hash = _sha(content_path(root, source["path"]).read_bytes())
        if source_hash != source["sha256"]:
            raise ValueError("workbook UI qualification source provenance is stale")
        plan["schemaVersion"] = "1.1.0"
        plan["sourceSha256"] = source_hash
        plan["browserConfig"] = browser_config
        validate_browser_config(plan, browser_config)
    plan["planSha256"] = _seal(plan)
    return plan


def current_workbook_ui_plan(solution: str | Path, plan: dict[str, Any]) -> dict[str, Any]:
    return plan_workbook_ui(
        solution, workbook=plan["workbook"], url=plan["url"],
        readiness_selectors=plan["readinessSelectors"], steps=plan["steps"],
        background_activity_review=plan["backgroundActivityReview"],
        browser_config=plan.get("browserConfig"),
    )


def execute_workbook_ui(
    solution: str | Path, plan: dict[str, Any], *,
    read_consent: Callable[[], dict[str, Any]],
    browser_runner: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    from solution_manager.core.workflow import _run_writer_lock

    with _run_writer_lock(report_directory(solution) / "workbook-qualification-executor"):
        return _execute_workbook_ui(
            solution, plan, read_consent=read_consent, browser_runner=browser_runner,
        )


def _execute_workbook_ui(
    solution: str | Path, plan: dict[str, Any], *,
    read_consent: Callable[[], dict[str, Any]],
    browser_runner: Callable[[dict[str, Any]], dict[str, Any]],
) -> dict[str, Any]:
    current = current_workbook_ui_plan(solution, plan)
    if current != plan:
        raise ValueError("workbook UI plan is stale or has been edited")
    _check_consent(plan, read_consent())
    root = Path(solution).expanduser().resolve()
    if plan.get("browserConfig") is not None:
        from solution_manager.qualification.workbook_browser_contracts import prepare_private_browser_evidence

        prepare_private_browser_evidence(root)
    path = report_directory(root) / f"workbook-ui.{plan['contentId']}.json"
    running = {
        "schemaVersion": "1.0.0", "status": "running", "runId": plan["runId"],
        "target": plan["target"], "contentId": plan["contentId"],
        "targetSha256": plan["targetSha256"],
        "plan": plan, "planSha256": plan["planSha256"],
        "execution": "approved-browser-capture", "checksComplete": False,
    }
    if path.is_file():
        prior = json.loads(path.read_text(encoding="utf-8-sig"))
        archive = path.with_name(f"{path.stem}.{_sha(path.read_bytes())}.json")
        write_json_artifact(root, archive, prior)
    write_json_artifact(root, path, running)
    capture = None
    try:
        capture = browser_runner(plan)
        _check_consent(plan, read_consent())
        _validate_ui_capture(plan, capture)
        if current != current_workbook_ui_plan(solution, plan):
            raise ValueError("workbook UI target changed during capture")
        approval = read_consent()
        _check_consent(plan, approval)
    except Exception as exc:
        diagnostics = {}
        if plan.get("browserConfig") is not None:
            from solution_manager.qualification.workbook_browser_contracts import BrowserQualificationError

            if isinstance(exc, BrowserQualificationError):
                diagnostics["diagnosticEvents"] = getattr(exc, "diagnostic_events", [])
        elif capture is not None:
            diagnostics["capture"] = capture
        write_json_artifact(root, path, {
            **running, "status": "failed",
            "error": "incomplete-or-failed-ui-capture",
            **diagnostics,
        })
        if plan.get("browserConfig") is not None:
            from solution_manager.qualification.workbook_browser_contracts import BrowserQualificationError

            if not isinstance(exc, BrowserQualificationError):
                raise BrowserQualificationError("browser provider or capture validation failed; no raw exception was retained") from None
        raise
    receipt = {
        "schemaVersion": "1.0.0",
        "status": "passed",
        "runId": plan["runId"],
        "target": plan["target"],
        "contentId": plan["contentId"],
        "targetSha256": plan["targetSha256"],
        "plan": plan,
        "planSha256": plan["planSha256"],
        "approval": approval,
        "capture": capture,
        "execution": "approved-browser-capture",
        "queryErrors": capture["queryErrors"],
        "javascriptErrors": capture["javascriptErrors"],
        "checksComplete": True,
        "browserWideNoWriteSandbox": False,
    }
    write_json_artifact(root, path, receipt)
    return {"status": "passed", "reportPath": str(path), "queryQualification": "separate"}


def _validate_ui_capture(plan: dict[str, Any], capture: dict[str, Any]) -> None:
    if not isinstance(capture, dict):
        raise ValueError("workbook UI capture must be a complete result object")
    readiness = capture.get("readiness") or {}
    results = capture.get("steps")
    if (
        capture.get("target") != plan["target"] or capture.get("url") != plan["url"]
        or readiness.get("tenantId") != plan["target"]["tenantId"]
        or readiness.get("contentId") != plan["contentId"]
        or readiness.get("instanceId") != plan["instanceId"]
        or readiness.get("ready") is not True
        or capture.get("queryErrors") != [] or capture.get("javascriptErrors") != []
        or capture.get("saveEditObserved") is not False
        or capture.get("backgroundActivityReview") != plan["backgroundActivityReview"]
        or not isinstance(results, list) or len(results) != len(plan["steps"])
    ):
        raise ValueError("workbook UI capture has incomplete readiness, errors, or prohibited actions")
    if plan.get("browserConfig") is not None:
        for key in ("workspaceResourceId", "workspaceCustomerId"):
            if key in plan["browserConfig"]["readiness"] and readiness.get(key) != plan["target"][key]:
                raise ValueError("workbook UI capture has missing or mismatched observed workspace identity")
    for expected, actual in zip(plan["steps"], results, strict=True):
        if (
            not isinstance(actual, dict)
            or any(actual.get(key) != expected[key] for key in ("id", "kind"))
            or actual.get("status") != "passed"
            or not str(actual.get("evidence") or "").strip()
        ):
            raise ValueError("workbook UI capture has incomplete reviewed step evidence")
        if plan.get("browserConfig") is not None:
            from solution_manager.qualification.workbook_browser_contracts import validate_browser_step_proofs

            validate_browser_step_proofs(expected, actual)


def require_current_qualification(solution: str | Path, state: dict[str, Any]) -> None:
    if not enabled(state) or state["context"]["workflowProfile"] != "qualification":
        return
    root, current, target = _context(solution)
    if current["runId"] != state["runId"]:
        raise ValueError("workbook qualification run changed")
    for path in selected_workbook_references(root):
        document = json.loads(path.read_text(encoding="utf-8-sig"))
        content_id = document["xdrMetadata"]["contentId"]
        workbook_sha256 = _sha(path.read_bytes())
        query_path = report_directory(root) / f"workbook-queries.{content_id}.json"
        ui_path = report_directory(root) / f"workbook-ui.{content_id}.json"
        deploy_path = report_directory(root) / f"workbook-deployment.{content_id}.json"
        if not query_path.is_file() or not ui_path.is_file():
            raise ValueError("selected workbook query and UI qualification evidence is missing")
        deploy = json.loads(deploy_path.read_text(encoding="utf-8-sig")) if deploy_path.is_file() else None
        if deploy is not None and deploy.get("status") != "passed":
            raise ValueError("workbook deployment qualification evidence is failed, stale, or mismatched")
        query = json.loads(query_path.read_text(encoding="utf-8-sig"))
        plan = _current_plan(root, query["plan"])
        ui = json.loads(ui_path.read_text(encoding="utf-8-sig"))
        ui_plan = current_workbook_ui_plan(root, ui["plan"])
        if ui_plan != ui["plan"]:
            raise ValueError("workbook UI qualification plan is stale or edited")
        binding = validate_workbook_receipt_bindings(
            expected_run_id=state["runId"],
            expected_target=target,
            expected_content_id=content_id,
            query_receipt=query,
            ui_receipt=ui,
            deployment_receipt=deploy,
            expected_query_plan_sha256=plan["planSha256"],
            expected_ui_plan_sha256=ui_plan["planSha256"],
            expected_workbook_sha256=workbook_sha256,
        )
        if not binding["valid"]:
            raise ValueError(
                f"workbook qualification receipt binding failed: {', '.join(binding['errors'])}"
            )
        if query.get("status") != "passed":
            raise ValueError("workbook query qualification evidence failed or is stale")
        _check_consent(plan, query["approval"])
        from solution_manager.migration._workbook_core.workbook_fixtures import assert_result

        results = query.get("results") or []
        if len(results) != len(plan["queries"]):
            raise ValueError("workbook query evidence has incomplete case coverage")
        for expected, actual in zip(plan["queries"], results, strict=True):
            if any(actual.get(key) != expected[key] for key in ("caseId", "side", "querySha256")):
                raise ValueError("workbook query evidence has mismatched case identities")
            if actual.get("status") != "passed" or actual.get("provider") != expected["side"]:
                raise ValueError("workbook query evidence has unsuccessful provider execution")
            try:
                assert_result(expected["expected"], actual["result"])
            except (AssertionError, KeyError, TypeError, ValueError) as exc:
                raise ValueError("workbook captured result evidence does not match the exact oracle") from exc
        if (
            ui.get("status") != "passed"
            or ui.get("queryErrors") != [] or ui.get("javascriptErrors") != []
            or ui.get("checksComplete") is not True
            or ui.get("execution") != "approved-browser-capture"
        ):
            raise ValueError("workbook UI qualification remains failed, stale, or unverified")
        _check_consent(ui_plan, ui["approval"])
        _validate_ui_capture(ui_plan, ui["capture"])
        required_capture_kinds = {
            "pickers",
            "dependent-refresh",
            "filters",
            "drill-down",
            "reload",
            "layout",
            "conditional-visibility",
        }
        checked_capture_kinds = {
            step.get("kind")
            for step in (ui.get("capture") or {}).get("steps") or []
            if isinstance(step, Mapping) and step.get("status") == "passed"
        }
        mapped_checked_kinds = (
            list(REQUIRED_UI_KINDS)
            if required_capture_kinds.issubset(checked_capture_kinds)
            or set(REQUIRED_UI_KINDS).issubset(checked_capture_kinds)
            else sorted(k for k in checked_capture_kinds if isinstance(k, str))
        )
        wb_rel = path.relative_to(root).as_posix()
        outcome = evaluate_workbook_qualification_outcome(
            workbooks=[wb_rel],
            mode="playwright",
            kql_runner_present=True,
            query_results=[{
                "workbook": wb_rel,
                "status": query["status"],
                "executedQueryCount": len(results),
                "failedQueryCount": 0,
            }],
            playwright_runner_present=True,
            playwright_result={
                "status": "passed",
                "playwrightVerified": True,
                "workbooks": [{
                    "workbook": wb_rel,
                    "status": "passed",
                    "tilesRendered": True,
                    "playwrightVerified": True,
                    "checkedKinds": mapped_checked_kinds,
                    "missingKinds": [k for k in REQUIRED_UI_KINDS if k not in set(mapped_checked_kinds)],
                    "saveEditObserved": False,
                    "queryErrors": ui["queryErrors"],
                    "javascriptErrors": ui["javascriptErrors"],
                }],
            },
            receipt_binding={
                "expectedRunId": state["runId"],
                "expectedTarget": target,
                "expectedContentId": content_id,
                "queryReceipt": query,
                "uiReceipt": ui,
                "deploymentReceipt": deploy,
                "expectedQueryPlanSha256": plan["planSha256"],
                "expectedUiPlanSha256": ui_plan["planSha256"],
                "expectedWorkbookSha256": workbook_sha256,
            },
        )
        if not outcome["accepted"] or outcome["status"] != "passed":
            raise ValueError(
                f"workbook qualification outcome evaluation failed: {', '.join(outcome['reasons'])}"
            )
