"""Focused unit tests for dedicated Data Connector UI QA (ADO 65357912)."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from solution_manager.cli import main as cli_main
from solution_manager.qualification.connector_qa import (
    CONNECTOR_BLADE_PRODUCER,
    STATUS_FAILED,
    STATUS_HUMAN_REVIEW_REQUIRED,
    STATUS_NOT_APPLICABLE,
    STATUS_PASSED,
    validate_connector_blade_proof,
    verify_data_connectors_ui,
)


def _valid_blade_proof(connector_id: str, target: dict[str, str]) -> dict:
    return {
        "producer": CONNECTOR_BLADE_PRODUCER,
        "connectorId": connector_id,
        "target": dict(target),
        "bladeOpened": True,
        "bladeUrl": "https://security.microsoft.com/sentinel/data-connectors",
        "bladeAssertions": [
            {"kind": "blade-header", "selector": "[data-test='connector-blade-title']", "passed": True},
            {"kind": "status-badge", "selector": "[data-test='connector-status']", "passed": True},
        ],
        "jsErrors": [],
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
    assert receipt_path.name.startswith("connector-ui.ContosoCEF.")

    saved = json.loads(receipt_path.read_text(encoding="utf-8"))
    assert saved["receiptKind"] == "connector-ui"
    assert saved["runId"] == "run-123"
    assert saved["connectorId"] == "ContosoCEF"
    assert saved["status"] == STATUS_HUMAN_REVIEW_REQUIRED
    assert saved["bladeProven"] is False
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
    assert passed["connectors"][0]["bladeProven"] is True
    assert passed["connectors"][0]["proofSummary"]["portalHost"] == "security.microsoft.com"

    # Catalog-only scraping (bladeOpened=False) must NOT pass.
    catalog_only = verify_data_connectors_ui(
        tmp_path,
        connectors=["ContosoCEF"],
        target=target,
        blade_runner=lambda cid, tgt: {**_valid_blade_proof(cid, dict(tgt)), "bladeOpened": False},
    )
    assert catalog_only["status"] == STATUS_HUMAN_REVIEW_REQUIRED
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
        lambda p: p.update(bladeAssertions=[]),
        lambda p: p.update(jsErrors=["TypeError: boom"]),
    ],
)
def test_validate_connector_blade_proof_rejects_invalid_proofs(mutation):
    target = {"tenantId": "tenant-1"}
    proof = _valid_blade_proof("ContosoCEF", target)
    mutation(proof)
    with pytest.raises(ValueError):
        validate_connector_blade_proof("ContosoCEF", target, proof)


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
