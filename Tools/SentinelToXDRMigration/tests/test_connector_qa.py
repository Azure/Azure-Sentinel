"""Focused unit tests for dedicated Data Connector UI QA (ADO 65357912)."""
from __future__ import annotations

import json
import os
import stat
from pathlib import Path

import pytest

from solution_manager.cli import main as cli_main
from solution_manager.core.artifacts import create_run
from solution_manager.qualification.connector_qa import (
    CONNECTOR_BLADE_PRODUCER,
    STATUS_FAILED,
    STATUS_HUMAN_REVIEW_REQUIRED,
    STATUS_NOT_APPLICABLE,
    STATUS_PASSED,
    VERIFICATION_SOURCE_AUTOMATED,
    VERIFICATION_SOURCE_MANUAL,
    VERIFICATION_SOURCE_UNVERIFIED,
    ConnectorBladeIntegrityError,
    _safe_connector_filename,
    build_connector_blade_runner,
    compute_connector_plan_sha256,
    guard_evidence_output_path,
    load_connector_plan,
    run_connector_blade_fixture,
    validate_connector_blade_proof,
    validate_connector_plan,
    verify_data_connectors_ui,
)


def _valid_plan(connector_id: str, target: dict[str, str]) -> dict:
    body = {
        "connectorId": connector_id,
        "target": dict(target),
        "bladeUrl": "https://security.microsoft.com/sentinel/data-connectors",
        "bladeAssertions": [
            {"kind": "blade-header", "selector": "[data-test='connector-blade-title']"},
            {"kind": "status-badge", "selector": "[data-test='connector-status']"},
        ],
    }
    return {**body, "planSha256": compute_connector_plan_sha256(body)}


def _valid_blade_proof(connector_id: str, target: dict[str, str], *, plan_sha256: str | None = None) -> dict:
    proof = {
        "producer": CONNECTOR_BLADE_PRODUCER,
        "connectorId": connector_id,
        "target": dict(target),
        "bladeOpened": True,
        "readOnly": True,
        "mutations": [],
        "performedActions": ["open-blade", "read-status"],
        "bladeUrl": "https://security.microsoft.com/sentinel/data-connectors",
        "bladeAssertions": [
            {"kind": "blade-header", "selector": "[data-test='connector-blade-title']", "passed": True},
            {"kind": "status-badge", "selector": "[data-test='connector-status']", "passed": True},
        ],
        "jsErrors": [],
    }
    if plan_sha256 is not None:
        proof["planSha256"] = plan_sha256
    return proof


def _valid_manual_approval(connector_id: str, target: dict[str, str], plan_sha256: str) -> dict:
    return {
        "approver": "alice@contoso.com",
        "approvedAt": "2026-12-03T12:00:00Z",
        "justification": "Verified ContosoCEF connector detail blade manually in portal.",
        "connectorId": connector_id,
        "target": dict(target),
        "planSha256": plan_sha256,
    }


def test_empty_connectors_returns_not_applicable(tmp_path: Path):
    result = verify_data_connectors_ui(tmp_path, connectors=[], target={"tenantId": "t1"})
    assert result["status"] == STATUS_NOT_APPLICABLE
    assert result["receiptPaths"] == []


def test_missing_blade_runner_reports_human_review_required_and_writes_separate_receipt(tmp_path: Path):
    target = {"tenantId": "tenant-1", "workspaceId": "ws-1"}
    result = verify_data_connectors_ui(
        tmp_path,
        connectors=["ContosoCEF"],
        target=target,
        run_id="run-123",
    )
    assert result["status"] == STATUS_HUMAN_REVIEW_REQUIRED
    assert len(result["receiptPaths"]) == 1
    receipt_path = Path(result["receiptPaths"][0])
    assert receipt_path.exists()
    assert receipt_path.parent.name == "run-123"
    assert receipt_path.name.startswith("connector-ui.ContosoCEF.")

    saved = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert saved["receiptKind"] == "connector-ui"
    assert saved["runId"] == "run-123"
    assert saved["connectorId"] == "ContosoCEF"
    assert saved["status"] == STATUS_HUMAN_REVIEW_REQUIRED
    assert saved["verificationSource"] == VERIFICATION_SOURCE_UNVERIFIED
    assert saved["automatedBladeProven"] is False
    assert saved["bladeProven"] is False
    assert saved["manualApproval"] is None
    assert saved["target"] == target


def test_blade_scoped_fixture_proof_passes_and_rejects_catalog_only_scraping(tmp_path: Path):
    target = {"tenantId": "tenant-1", "workspaceId": "ws-1"}

    passed = verify_data_connectors_ui(
        tmp_path,
        connectors=["ContosoCEF"],
        target=target,
        blade_runner=lambda cid, tgt: _valid_blade_proof(cid, dict(tgt)),
        run_id="run-456",
    )
    assert passed["status"] == STATUS_PASSED
    assert passed["connectors"][0]["verificationSource"] == VERIFICATION_SOURCE_AUTOMATED
    assert passed["connectors"][0]["automatedBladeProven"] is True
    assert passed["connectors"][0]["bladeProven"] is True
    assert passed["connectors"][0]["manualApproval"] is None
    assert passed["connectors"][0]["proofSummary"]["portalHost"] == "security.microsoft.com"

    # Catalog-only scraping (bladeOpened=False) without integrity violations -> HUMAN_REVIEW_REQUIRED.
    catalog_only = verify_data_connectors_ui(
        tmp_path,
        connectors=["ContosoCEF"],
        target=target,
        blade_runner=lambda cid, tgt: {**_valid_blade_proof(cid, dict(tgt)), "bladeOpened": False},
    )
    assert catalog_only["status"] == STATUS_HUMAN_REVIEW_REQUIRED
    assert catalog_only["connectors"][0]["automatedBladeProven"] is False
    assert catalog_only["connectors"][0]["bladeProven"] is False


@pytest.mark.parametrize(
    "mutation",
    [
        lambda p: p.update(producer="legacy-scraper"),
        lambda p: p.update(connectorId="WrongConnector"),
        lambda p: p.update(target={"tenantId": "wrong"}),
        lambda p: p.update(bladeUrl="https://evil.example.com/connector"),
        lambda p: p.update(bladeUrl="https://security.microsoft.com/sentinel/data-connectors?token=secret"),
        lambda p: p.update(bladeUrl="https://security.microsoft.com/sentinel/data-connectors#frag"),
        lambda p: p.update(bladeUrl="https://user:pass@security.microsoft.com/sentinel/data-connectors"),
        lambda p: p.update(bladeAssertions=[]),
        lambda p: p.update(jsErrors=["TypeError: boom"]),
        lambda p: p.update(readOnly=False),
        lambda p: p.update(mutations=["connect"]),
        lambda p: p.update(performedActions=["open-blade", "click-save"]),
        lambda p: p.update(
            bladeAssertions=[
                {"kind": "save-settings", "selector": "#save", "passed": True},
            ]
        ),
    ],
)
def test_validate_connector_blade_proof_rejects_invalid_proofs(mutation):
    target = {"tenantId": "tenant-1"}
    proof = _valid_blade_proof("ContosoCEF", target)
    mutation(proof)
    with pytest.raises(ValueError):
        validate_connector_blade_proof("ContosoCEF", target, proof)


@pytest.mark.parametrize(
    "label,mutation",
    [
        ("js_errors", lambda p: p.update(jsErrors=["Uncaught ReferenceError: x"])),
        ("wrong_host", lambda p: p.update(bladeUrl="https://evil.example.com/sentinel/data-connectors")),
        ("url_query", lambda p: p.update(bladeUrl="https://security.microsoft.com/sentinel/data-connectors?a=1")),
        ("url_fragment", lambda p: p.update(bladeUrl="https://security.microsoft.com/sentinel/data-connectors#tab")),
        ("url_userinfo", lambda p: p.update(bladeUrl="https://user:pass@security.microsoft.com/sentinel/data-connectors")),
        ("wrong_connector", lambda p: p.update(connectorId="OtherConnector")),
        ("wrong_target", lambda p: p.update(target={"tenantId": "other-tenant"})),
        ("invalid_producer", lambda p: p.update(producer="catalog-scraper-v0")),
        ("read_only_false", lambda p: p.update(readOnly=False)),
        ("mutations_present", lambda p: p.update(mutations=["disconnect"])),
        ("mutating_action", lambda p: p.update(performedActions=["edit"])),
        ("mutating_assertion", lambda p: p.update(bladeAssertions=[{"kind": "click-connect", "selector": "#btn", "passed": True}])),
        ("failed_assertion", lambda p: p.update(bladeAssertions=[{"kind": "blade-header", "selector": "#h", "passed": False}])),
    ],
)
def test_hard_integrity_failures_classify_as_failed_not_human_review(tmp_path: Path, label: str, mutation):
    target = {"tenantId": "tenant-1", "workspaceId": "ws-1"}

    def runner(cid, tgt):
        proof = _valid_blade_proof(cid, dict(tgt))
        mutation(proof)
        return proof

    result = verify_data_connectors_ui(
        tmp_path,
        connectors=["ContosoCEF"],
        target=target,
        blade_runner=runner,
        run_id=f"run-hard-fail-{label}",
    )
    assert result["status"] == STATUS_FAILED
    assert result["connectors"][0]["status"] == STATUS_FAILED
    assert result["connectors"][0]["automatedBladeProven"] is False
    assert result["connectors"][0]["verificationSource"] == VERIFICATION_SOURCE_UNVERIFIED


def test_blade_opened_false_with_hard_integrity_violation_still_fails(tmp_path: Path):
    target = {"tenantId": "tenant-1"}
    result = verify_data_connectors_ui(
        tmp_path,
        connectors=["ContosoCEF"],
        target=target,
        blade_runner=lambda cid, tgt: {
            **_valid_blade_proof(cid, dict(tgt)),
            "bladeOpened": False,
            "jsErrors": ["TypeError: exploded"],
        },
    )
    assert result["status"] == STATUS_FAILED


def test_reviewed_plan_validation_and_digest_verification(tmp_path: Path):
    target = {"tenantId": "tenant-1", "workspaceId": "ws-1"}
    plan = _valid_plan("ContosoCEF", target)
    validated = validate_connector_plan(plan, expected_connector_id="ContosoCEF", expected_target=target)
    assert validated["planSha256"] == plan["planSha256"]

    # Tampering with plan contents breaks planSha256 validation.
    tampered = {**plan, "bladeUrl": "https://portal.azure.com/sentinel/data-connectors"}
    with pytest.raises(ConnectorBladeIntegrityError):
        validate_connector_plan(tampered)

    # Mutating assertion in plan is rejected.
    mutating_body = {
        "connectorId": "ContosoCEF",
        "target": target,
        "bladeUrl": "https://security.microsoft.com/sentinel/data-connectors",
        "bladeAssertions": [{"kind": "click-disconnect", "selector": "#disconnect"}],
    }
    mutating_plan = {**mutating_body, "planSha256": compute_connector_plan_sha256(mutating_body)}
    with pytest.raises(ConnectorBladeIntegrityError):
        validate_connector_plan(mutating_plan)

    # Plan file loading works and rejects missing required assertions in proof.
    plan_file = tmp_path / "contoso-plan.json"
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    loaded = load_connector_plan(plan_file)
    assert loaded["planSha256"] == plan["planSha256"]

    incomplete_proof = {
        **_valid_blade_proof("ContosoCEF", target, plan_sha256=plan["planSha256"]),
        "bladeAssertions": [
            {"kind": "blade-header", "selector": "[data-test='connector-blade-title']", "passed": True},
        ],
    }
    result = verify_data_connectors_ui(
        tmp_path,
        plan=plan_file,
        target=target,
        blade_runner=lambda _cid, _tgt: incomplete_proof,
    )
    assert result["status"] == STATUS_FAILED


def test_attributed_manual_approval_is_distinct_from_automated_blade_proof(tmp_path: Path):
    target = {"tenantId": "tenant-1", "workspaceId": "ws-1"}
    plan = _valid_plan("ContosoCEF", target)
    approval = _valid_manual_approval("ContosoCEF", target, plan["planSha256"])

    result = verify_data_connectors_ui(
        tmp_path,
        plan=plan,
        target=target,
        manual_approval=approval,
        run_id="run-manual-1",
    )
    assert result["status"] == STATUS_PASSED
    entry = result["connectors"][0]
    assert entry["verificationSource"] == VERIFICATION_SOURCE_MANUAL
    assert entry["automatedBladeProven"] is False
    assert entry["bladeProven"] is False
    assert entry["proofSummary"] is None
    assert entry["manualApproval"] == approval
    assert entry["planSha256"] == plan["planSha256"]

    saved = json.loads(Path(entry["receiptPath"]).read_text(encoding="utf-8"))
    assert saved["verificationSource"] == VERIFICATION_SOURCE_MANUAL
    assert saved["automatedBladeProven"] is False
    assert saved["bladeProven"] is False
    assert saved["manualApproval"]["approver"] == "alice@contoso.com"


def test_invalid_manual_approval_fails_and_cannot_mask_hard_runner_failure(tmp_path: Path):
    target = {"tenantId": "tenant-1", "workspaceId": "ws-1"}
    plan = _valid_plan("ContosoCEF", target)

    # Wrong planSha256 in manual approval -> STATUS_FAILED.
    bad_approval = _valid_manual_approval("ContosoCEF", target, "0" * 64)
    res_bad = verify_data_connectors_ui(
        tmp_path,
        plan=plan,
        target=target,
        manual_approval=bad_approval,
    )
    assert res_bad["status"] == STATUS_FAILED

    # Valid manual approval must NOT mask a hard integrity failure from blade_runner.
    good_approval = _valid_manual_approval("ContosoCEF", target, plan["planSha256"])
    res_masked = verify_data_connectors_ui(
        tmp_path,
        plan=plan,
        target=target,
        blade_runner=lambda cid, tgt: {**_valid_blade_proof(cid, dict(tgt)), "jsErrors": ["TypeError"]},
        manual_approval=good_approval,
    )
    assert res_masked["status"] == STATUS_FAILED
    assert res_masked["connectors"][0]["manualApproval"] is None


def test_prepare_private_session_0o700_and_blade_fixture_runner(tmp_path: Path):
    target = {"tenantId": "tenant-1", "workspaceId": "ws-1"}
    plan = _valid_plan("ContosoCEF", target)
    session_root = tmp_path / "private-sessions"

    observed_session_dirs: list[Path] = []

    def executor(validated_plan, session_dir: Path):
        observed_session_dirs.append(session_dir)
        assert session_dir.is_dir()
        if hasattr(os, "getuid"):
            mode = stat.S_IMODE(session_dir.lstat().st_mode)
            assert mode == 0o700
        return _valid_blade_proof(
            validated_plan["connectorId"],
            dict(validated_plan["target"]),
            plan_sha256=validated_plan["planSha256"],
        )

    runner = build_connector_blade_runner(
        plan=plan,
        fixture_executor=executor,
        session_root=session_root,
        solution_path=tmp_path,
        run_id="run-sess-1",
    )
    result = verify_data_connectors_ui(
        tmp_path,
        plan=plan,
        target=target,
        blade_runner=runner,
        run_id="run-sess-1",
    )
    assert result["status"] == STATUS_PASSED
    assert result["connectors"][0]["verificationSource"] == VERIFICATION_SOURCE_AUTOMATED
    assert result["connectors"][0]["automatedBladeProven"] is True
    assert len(observed_session_dirs) == 1
    assert observed_session_dirs[0].name == "connector-session-run-sess-1"


@pytest.mark.parametrize(
    "forbidden_rel",
    [
        Path("Solutions") / "Contoso" / "Evidence" / "screenshots" / "blade.png",
        Path("Evidence") / "screenshots" / "connector.png",
        Path("Solutions") / "Contoso" / "Evidence" / "connector-blade.png",
    ],
)
def test_guard_rejects_png_and_evidence_paths_under_solution_evidence_screenshots(
    tmp_path: Path, forbidden_rel: Path
):
    forbidden_path = tmp_path / forbidden_rel
    with pytest.raises(ConnectorBladeIntegrityError):
        guard_evidence_output_path(forbidden_path, solution_path=tmp_path)

    # Also verify run_connector_blade_fixture rejects forbidden screenshot_path before execution.
    target = {"tenantId": "tenant-1"}
    plan = _valid_plan("ContosoCEF", target)
    executed = False

    def executor(_plan, _session_dir):
        nonlocal executed
        executed = True
        return _valid_blade_proof("ContosoCEF", target, plan_sha256=plan["planSha256"])

    with pytest.raises(ConnectorBladeIntegrityError):
        run_connector_blade_fixture(
            "ContosoCEF",
            target,
            plan=plan,
            fixture_executor=executor,
            session_root=tmp_path / "private-sessions",
            solution_path=tmp_path,
            screenshot_path=forbidden_path,
        )
    assert executed is False

    # And verify proofs reporting a forbidden screenshotPath fail with STATUS_FAILED.
    res = verify_data_connectors_ui(
        tmp_path,
        connectors=["ContosoCEF"],
        target=target,
        blade_runner=lambda cid, tgt: {
            **_valid_blade_proof(cid, dict(tgt)),
            "screenshotPath": str(forbidden_path),
        },
    )
    assert res["status"] == STATUS_FAILED


def test_runner_exception_fails_without_leaking_secrets(tmp_path: Path):
    def boom(_cid, _tgt):
        raise RuntimeError("Bearer secret-token-xyz")

    result = verify_data_connectors_ui(
        tmp_path,
        connectors=["ContosoCEF"],
        target={"tenantId": "t1"},
        blade_runner=boom,
    )
    assert result["status"] == STATUS_FAILED
    assert "secret-token-xyz" not in json.dumps(result)


def test_run_id_scoping_selects_exact_existing_run_and_rejects_ambiguous_or_unknown(tmp_path: Path, capsys):
    run_a = create_run(tmp_path, run_id="run-alpha")
    run_b = create_run(tmp_path, run_id="run-beta")

    target = {"tenantId": "tenant-1", "workspaceId": "ws-1"}
    plan = _valid_plan("ContosoCEF", target)
    approval = _valid_manual_approval("ContosoCEF", target, plan["planSha256"])
    plan_file = tmp_path / "plan.json"
    approval_file = tmp_path / "approval.json"
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    approval_file.write_text(json.dumps(approval), encoding="utf-8")

    # Selecting run-beta via CLI writes receipt strictly inside run-beta.
    rc = cli_main(
        [
            "verify-data-connectors-ui",
            "--solution",
            str(tmp_path),
            "--plan",
            str(plan_file),
            "--target",
            json.dumps(target),
            "--manual-approval-file",
            str(approval_file),
            "--run-id",
            "run-beta",
        ]
    )
    assert rc == 0
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == STATUS_PASSED
    assert out["runId"] == "run-beta"
    receipt_path = Path(out["receiptPaths"][0])
    assert receipt_path.parent == run_b
    assert not list(run_a.glob("connector-ui.*"))

    # Omitting --run-id when multiple runs exist must fail instead of writing to Logs root.
    rc_ambiguous = cli_main(
        [
            "verify-data-connectors-ui",
            "--solution",
            str(tmp_path),
            "--connector",
            "ContosoCEF",
        ]
    )
    assert rc_ambiguous != 0
    capsys.readouterr()

    # Unknown --run-id when existing runs are present must fail.
    rc_unknown = cli_main(
        [
            "verify-data-connectors-ui",
            "--solution",
            str(tmp_path),
            "--connector",
            "ContosoCEF",
            "--run-id",
            "run-does-not-exist",
        ]
    )
    assert rc_unknown != 0
    capsys.readouterr()


def test_receipt_write_rejects_symlink(tmp_path: Path, monkeypatch):
    run_dir = create_run(tmp_path, run_id="run-sym")
    receipt_name = _safe_connector_filename("ContosoCEF")
    receipt_file = run_dir / receipt_name
    outside = tmp_path / "outside-target.json"
    outside.write_text("original", encoding="utf-8")

    created_real_symlink = False
    try:
        receipt_file.symlink_to(outside)
        created_real_symlink = True
    except OSError:
        # Windows hosts without Developer Mode / SeCreateSymbolicLinkPrivilege:
        # simulate symlink detection cleanly so the guard is still verified.
        orig_is_symlink = Path.is_symlink
        monkeypatch.setattr(
            Path,
            "is_symlink",
            lambda self: True if self == receipt_file else orig_is_symlink(self),
        )

    with pytest.raises(ConnectorBladeIntegrityError, match="symbolic link"):
        verify_data_connectors_ui(
            tmp_path,
            connectors=["ContosoCEF"],
            target={"tenantId": "t1"},
            run_id="run-sym",
        )
    if created_real_symlink:
        assert outside.read_text(encoding="utf-8") == "original"


def test_cli_verify_data_connectors_ui_returns_nonzero_when_human_review_required(tmp_path: Path, capsys):
    rc = cli_main(
        [
            "verify-data-connectors-ui",
            "--solution",
            str(tmp_path),
            "--connector",
            "ContosoCEF",
            "--run-id",
            "run-cli-1",
        ]
    )
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == STATUS_HUMAN_REVIEW_REQUIRED
    assert out["receiptKind"] == "connector-ui-summary"
    assert len(out["receiptPaths"]) == 1
    assert Path(out["receiptPaths"][0]).parent.name == "run-cli-1"


def test_cli_resolves_locked_target_from_qualification_workflow_state(tmp_path: Path, capsys):
    run_dir = create_run(tmp_path, run_id="run-locked")
    tenant_id = "11111111-1111-1111-1111-111111111111"
    sub_id = "22222222-2222-2222-2222-222222222222"
    ws_customer_id = "33333333-3333-3333-3333-333333333333"
    ws_resource_id = (
        f"/subscriptions/{sub_id}/resourceGroups/rg-lab/providers/"
        "Microsoft.OperationalInsights/workspaces/ws-lab"
    )
    (run_dir / "workflow-state.json").write_text(
        json.dumps(
            {
                "runId": "run-locked",
                "context": {
                    "workflowProfile": "qualification",
                    "targetContextLocked": True,
                    "tenantId": tenant_id,
                    "subscriptionId": sub_id,
                    "workspaceResourceId": ws_resource_id,
                    "workspaceCustomerId": ws_customer_id,
                },
            }
        ),
        encoding="utf-8",
    )

    rc = cli_main(
        [
            "verify-data-connectors-ui",
            "--solution",
            str(tmp_path),
            "--connector",
            "ContosoCEF",
            "--run-id",
            "run-locked",
        ]
    )
    assert rc == 1
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == STATUS_HUMAN_REVIEW_REQUIRED
    assert out["connectors"][0]["target"]["tenantId"] == tenant_id
    assert out["connectors"][0]["target"]["workspaceCustomerId"] == ws_customer_id
    assert Path(out["receiptPaths"][0]).parent == run_dir


def test_cli_handles_unlocked_authoring_workflow_state_without_crashing(tmp_path: Path, capsys):
    run_dir = create_run(tmp_path, run_id="run-authoring")
    (run_dir / "workflow-state.json").write_text(
        json.dumps(
            {
                "runId": "run-authoring",
                "context": {
                    "workflowProfile": "authoring",
                    "targetContextLocked": False,
                },
            }
        ),
        encoding="utf-8",
    )

    # Without --target or --plan, CLI returns structured HUMAN_REVIEW_REQUIRED instead of crashing.
    rc_review = cli_main(
        [
            "verify-data-connectors-ui",
            "--solution",
            str(tmp_path),
            "--connector",
            "ContosoCEF",
            "--run-id",
            "run-authoring",
        ]
    )
    assert rc_review == 1
    out_review = json.loads(capsys.readouterr().out)
    assert out_review["status"] == STATUS_HUMAN_REVIEW_REQUIRED
    assert Path(out_review["receiptPaths"][0]).parent == run_dir

    # With --plan and --manual-approval-file, CLI falls back to loaded_plan["target"] and passes.
    plan_target = {"tenantId": "tenant-plan-1", "workspaceId": "ws-plan-1"}
    plan = _valid_plan("ContosoCEF", plan_target)
    approval = _valid_manual_approval("ContosoCEF", plan_target, plan["planSha256"])
    plan_file = tmp_path / "plan-authoring.json"
    approval_file = tmp_path / "approval-authoring.json"
    plan_file.write_text(json.dumps(plan), encoding="utf-8")
    approval_file.write_text(json.dumps(approval), encoding="utf-8")

    rc_plan = cli_main(
        [
            "verify-data-connectors-ui",
            "--solution",
            str(tmp_path),
            "--plan",
            str(plan_file),
            "--manual-approval-file",
            str(approval_file),
            "--run-id",
            "run-authoring",
        ]
    )
    assert rc_plan == 0
    out_plan = json.loads(capsys.readouterr().out)
    assert out_plan["status"] == STATUS_PASSED
    assert out_plan["connectors"][0]["target"] == plan_target
    assert Path(out_plan["receiptPaths"][0]).parent == run_dir


def test_cli_rejects_manual_approval_without_plan(tmp_path: Path, capsys):
    target = {"tenantId": "tenant-1", "workspaceId": "ws-1"}
    plan = _valid_plan("ContosoCEF", target)
    approval = _valid_manual_approval("ContosoCEF", target, plan["planSha256"])
    approval_file = tmp_path / "approval.json"
    approval_file.write_text(json.dumps(approval), encoding="utf-8")

    rc = cli_main(
        [
            "verify-data-connectors-ui",
            "--solution",
            str(tmp_path),
            "--connector",
            "ContosoCEF",
            "--target",
            json.dumps(target),
            "--manual-approval-file",
            str(approval_file),
            "--run-id",
            "run-no-plan",
        ]
    )
    captured = capsys.readouterr()
    assert rc != 0
    assert "--plan" in captured.err
    assert captured.out == ""

    # Programmatic API also fails closed if manual_approval is supplied without a reviewed plan.
    result = verify_data_connectors_ui(
        tmp_path,
        connectors=["ContosoCEF"],
        target=target,
        manual_approval=approval,
        run_id="run-no-plan-api",
    )
    assert result["status"] == STATUS_FAILED
    assert result["connectors"][0]["manualApproval"] is None
    assert "reviewed plan is required" in result["connectors"][0]["reasons"][0]

