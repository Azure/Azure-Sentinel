"""Dedicated Data Connector UI QA (ADO 65357912) with blade-scoped proof.

Connector UI verification is intentionally decoupled from Defender Workbook
qualification. Until a runner proves exact navigation into the target
connector's detail blade on an allowed portal host for the locked target,
results report ``HUMAN_REVIEW_REQUIRED`` and emit a separate per-connector
receipt (``connector-ui.<connectorId>.json``).
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from solution_manager.core.artifacts import report_directory

CONNECTOR_BLADE_PRODUCER = "connector-blade-dom-v1"
ALLOWED_CONNECTOR_PORTAL_HOSTS = frozenset({"security.microsoft.com", "portal.azure.com"})
STATUS_PASSED = "passed"
STATUS_HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"
STATUS_FAILED = "failed"
STATUS_NOT_APPLICABLE = "not_applicable"

_SAFE_RECEIPT_ID = re.compile(r"[^A-Za-z0-9._-]+")


def _safe_connector_filename(connector_id: str) -> str:
    cleaned = _SAFE_RECEIPT_ID.sub("_", connector_id.strip()) or "connector"
    digest = hashlib.sha256(connector_id.encode("utf-8")).hexdigest()[:12]
    return f"connector-ui.{cleaned[:48]}.{digest}.json"


def _validate_portal_host(url: str) -> str:
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("connector blade URL must use https with an explicit host")
    if parsed.username or parsed.password:
        raise ValueError("connector blade URL must not contain userinfo")
    if parsed.query or parsed.fragment:
        raise ValueError("connector blade URL must not contain query parameters or fragments")
    host = parsed.hostname.lower()
    if host not in ALLOWED_CONNECTOR_PORTAL_HOSTS:
        raise ValueError(f"connector blade host {host!r} is not an allowed portal host")
    return host


def validate_connector_blade_proof(
    connector_id: str,
    target: Mapping[str, Any],
    proof: Mapping[str, Any],
) -> dict[str, Any]:
    """Validate blade-scoped fixture proof for a single Data Connector.

    Catalog-only scraping is rejected: the proof must show that the target
    connector's detail blade was opened and asserted on an allowed portal host
    against the locked target.
    """
    if not isinstance(proof, Mapping):
        raise ValueError("connector blade proof must be a mapping")
    if proof.get("producer") != CONNECTOR_BLADE_PRODUCER:
        raise ValueError(f"unsupported connector blade proof producer: {proof.get('producer')!r}")
    if proof.get("connectorId") != connector_id:
        raise ValueError("connector blade proof connectorId does not match requested connector")
    if proof.get("target") != dict(target):
        raise ValueError("connector blade proof target does not match locked target")
    if proof.get("bladeOpened") is not True:
        raise ValueError("connector blade proof must confirm bladeOpened=True (catalog-only scraping is insufficient)")
    host = _validate_portal_host(str(proof.get("bladeUrl") or ""))

    assertions = proof.get("bladeAssertions")
    if not isinstance(assertions, list) or not assertions:
        raise ValueError("connector blade proof must contain at least one bladeAssertion")
    validated_kinds: list[str] = []
    for entry in assertions:
        if not isinstance(entry, Mapping):
            raise ValueError("each bladeAssertion must be a mapping")
        kind = str(entry.get("kind") or "").strip()
        selector = str(entry.get("selector") or "").strip()
        passed = entry.get("passed")
        if not kind or not selector or passed is not True:
            raise ValueError("bladeAssertion must include non-empty kind, selector, and passed=True")
        validated_kinds.append(kind)

    js_errors = proof.get("jsErrors", [])
    if not isinstance(js_errors, list) or js_errors:
        raise ValueError("connector blade proof must have zero uncaught jsErrors")

    return {
        "producer": CONNECTOR_BLADE_PRODUCER,
        "portalHost": host,
        "bladeOpened": True,
        "assertionKinds": sorted(set(validated_kinds)),
    }


def verify_data_connectors_ui(
    solution_path: str | Path,
    *,
    connectors: list[str] | None = None,
    target: Mapping[str, Any] | None = None,
    blade_runner: Callable[[str, Mapping[str, Any]], Mapping[str, Any]] | None = None,
    run_id: str | None = None,
    write_receipts: bool = True,
) -> dict[str, Any]:
    """Verify Data Connector UI blades and emit separate per-connector receipts.

    Never couples to or overwrites workbook qualification verdicts. Reports
    ``HUMAN_REVIEW_REQUIRED`` until exact blade navigation is proven.
    """
    root = Path(solution_path).expanduser().resolve()
    connector_list = [str(c).strip() for c in (connectors or []) if str(c).strip()]
    if not connector_list:
        return {
            "receiptKind": "connector-ui-summary",
            "status": STATUS_NOT_APPLICABLE,
            "connectors": [],
            "receiptPaths": [],
            "reasons": [],
        }

    locked_target = dict(target) if isinstance(target, Mapping) else {}
    effective_run_id = str(run_id or "").strip() or None
    receipt_dir = report_directory(root) if write_receipts else None

    results: list[dict[str, Any]] = []
    receipt_paths: list[str] = []
    any_failed = False
    any_human_review = False

    for connector_id in connector_list:
        status = STATUS_HUMAN_REVIEW_REQUIRED
        blade_proven = False
        reason = "exact-blade-navigation-not-proven"
        proof_summary: dict[str, Any] | None = None

        if not locked_target:
            status = STATUS_HUMAN_REVIEW_REQUIRED
            reason = "locked-target-missing-for-connector-blade-verification"
        elif blade_runner is not None:
            try:
                raw_proof = blade_runner(connector_id, locked_target)
                proof_summary = validate_connector_blade_proof(connector_id, locked_target, raw_proof)
                status = STATUS_PASSED
                blade_proven = True
                reason = ""
            except ValueError:
                status = STATUS_HUMAN_REVIEW_REQUIRED
                reason = "connector-blade-proof-incomplete-or-unverified"
            except Exception:
                # Never echo raw runner exceptions that may include portal tokens.
                status = STATUS_FAILED
                reason = "connector-blade-runner-failed"

        if status == STATUS_FAILED:
            any_failed = True
        elif status == STATUS_HUMAN_REVIEW_REQUIRED:
            any_human_review = True

        receipt: dict[str, Any] = {
            "receiptKind": "connector-ui",
            "runId": effective_run_id,
            "connectorId": connector_id,
            "target": locked_target,
            "status": status,
            "bladeProven": blade_proven,
            "proofSummary": proof_summary,
            "reasons": [] if not reason else [reason],
        }

        receipt_path_str: str | None = None
        if receipt_dir is not None:
            receipt_dir.mkdir(parents=True, exist_ok=True)
            receipt_file = receipt_dir / _safe_connector_filename(connector_id)
            receipt_file.write_text(json.dumps(receipt, indent=2, sort_keys=True) + "\n", encoding="utf-8")
            receipt_path_str = str(receipt_file)
            receipt_paths.append(receipt_path_str)

        results.append({**receipt, "receiptPath": receipt_path_str})

    if any_failed:
        overall_status = STATUS_FAILED
        overall_reasons = ["One or more Data Connector UI blade checks failed."]
    elif any_human_review:
        overall_status = STATUS_HUMAN_REVIEW_REQUIRED
        overall_reasons = [
            "Data Connector UI verification requires human review until exact connector blade navigation is proven."
        ]
    else:
        overall_status = STATUS_PASSED
        overall_reasons = []

    return {
        "receiptKind": "connector-ui-summary",
        "runId": effective_run_id,
        "status": overall_status,
        "connectors": results,
        "receiptPaths": receipt_paths,
        "reasons": overall_reasons,
    }


__all__ = [
    "ALLOWED_CONNECTOR_PORTAL_HOSTS",
    "CONNECTOR_BLADE_PRODUCER",
    "STATUS_FAILED",
    "STATUS_HUMAN_REVIEW_REQUIRED",
    "STATUS_NOT_APPLICABLE",
    "STATUS_PASSED",
    "validate_connector_blade_proof",
    "verify_data_connectors_ui",
]
