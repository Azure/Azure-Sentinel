"""Dedicated Data Connector UI QA (ADO 65357912) with blade-scoped proof.

Connector UI verification is intentionally decoupled from Defender Workbook
qualification. Until a runner proves exact navigation into the target
connector's detail blade on an allowed portal host for the locked target
(or an attributed manual approval is recorded), results report
``HUMAN_REVIEW_REQUIRED`` and emit a separate per-connector receipt
(``connector-ui.<connectorId>.<hash>.json``).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping
from urllib.parse import urlparse

from solution_manager.core.artifacts import (
    _validate_run_id,
    list_runs,
    report_directory,
    reports_base,
    requested_run_id,
    using_run,
)

CONNECTOR_BLADE_PRODUCER = "connector-blade-dom-v1"
VERIFICATION_SOURCE_AUTOMATED = "automated-blade-dom-v1"
VERIFICATION_SOURCE_MANUAL = "manual-attributed-approval"
VERIFICATION_SOURCE_UNVERIFIED = "unverified"

ALLOWED_CONNECTOR_PORTAL_HOSTS = frozenset({"security.microsoft.com", "portal.azure.com"})
FORBIDDEN_MUTATION_ACTIONS = frozenset(
    {
        "save",
        "edit",
        "connect",
        "disconnect",
        "delete",
        "remove",
        "create",
        "update",
        "patch",
        "post",
        "put",
        "apply",
        "submit",
        "enable",
        "disable",
        "install",
        "uninstall",
        "write",
        "mutate",
    }
)

STATUS_PASSED = "passed"
STATUS_HUMAN_REVIEW_REQUIRED = "HUMAN_REVIEW_REQUIRED"
STATUS_FAILED = "failed"
STATUS_NOT_APPLICABLE = "not_applicable"

_SAFE_RECEIPT_ID = re.compile(r"[^A-Za-z0-9._-]+")
_SHA256_HEX = re.compile(r"^[0-9a-f]{64}$")
_ACTION_TOKEN_SPLIT = re.compile(r"[^a-z0-9]+")


class ConnectorBladeIntegrityError(ValueError):
    """Hard proof, plan, approval, or path/symlink integrity violation."""


class ConnectorBladeIncompleteError(ValueError):
    """Blade navigation is incomplete or unproven without integrity violations."""


def _safe_connector_filename(connector_id: str) -> str:
    cleaned = _SAFE_RECEIPT_ID.sub("_", connector_id.strip()) or "connector"
    digest = hashlib.sha256(connector_id.encode("utf-8")).hexdigest()[:12]
    return f"connector-ui.{cleaned[:48]}.{digest}.json"


def _reject_symlinks(path: Path, *, label: str = "path") -> None:
    abs_path = Path(path).expanduser().absolute()
    if any(part.is_symlink() for part in (abs_path, *abs_path.parents)):
        raise ConnectorBladeIntegrityError(f"{label} must not use symbolic links")


def _validate_portal_host(url: str) -> str:
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme != "https" or not parsed.hostname:
        raise ConnectorBladeIntegrityError("connector blade URL must use https with an explicit host")
    if parsed.username or parsed.password:
        raise ConnectorBladeIntegrityError("connector blade URL must not contain userinfo")
    if parsed.query or parsed.fragment:
        raise ConnectorBladeIntegrityError("connector blade URL must not contain query parameters or fragments")
    host = parsed.hostname.lower()
    if host not in ALLOWED_CONNECTOR_PORTAL_HOSTS:
        raise ConnectorBladeIntegrityError(f"connector blade host {host!r} is not an allowed portal host")
    return host


def _is_forbidden_mutation_text(value: str) -> bool:
    tokens = [tok for tok in _ACTION_TOKEN_SPLIT.split(str(value or "").strip().lower()) if tok]
    return any(tok in FORBIDDEN_MUTATION_ACTIONS for tok in tokens)


def _assert_read_only_assertion(entry: Mapping[str, Any]) -> tuple[str, str]:
    if not isinstance(entry, Mapping):
        raise ConnectorBladeIntegrityError("each bladeAssertion must be a mapping")
    kind = str(entry.get("kind") or "").strip()
    selector = str(entry.get("selector") or "").strip()
    if not kind or not selector:
        raise ConnectorBladeIntegrityError("bladeAssertion must include non-empty kind and selector")
    if entry.get("mutating") is True or entry.get("readOnly") is False:
        raise ConnectorBladeIntegrityError("bladeAssertion must be read-only")
    if _is_forbidden_mutation_text(kind) or _is_forbidden_mutation_text(str(entry.get("action") or "")):
        raise ConnectorBladeIntegrityError(f"mutating bladeAssertion kind/action is forbidden: {kind!r}")
    return kind, selector


def guard_evidence_output_path(
    path: str | Path,
    *,
    solution_path: str | Path | None = None,
) -> Path:
    """Reject symlinks and any path under Solutions/<Solution>/Evidence/."""
    abs_path = Path(path).expanduser().absolute()
    _reject_symlinks(abs_path, label="connector evidence output path")
    resolved = abs_path.resolve()

    for candidate in (abs_path, resolved):
        parts = [part.lower() for part in candidate.parts]
        for idx, part in enumerate(parts):
            if part == "evidence" and idx + 1 < len(parts) and parts[idx + 1] == "screenshots":
                raise ConnectorBladeIntegrityError(
                    "writing connector UI screenshots or evidence under Evidence/screenshots/ is forbidden"
                )
            if part == "solutions" and idx + 2 < len(parts) and parts[idx + 2] == "evidence":
                raise ConnectorBladeIntegrityError(
                    "writing connector UI evidence inside Solutions/<Solution>/Evidence/ is forbidden"
                )

    if solution_path is not None:
        sol_evidence = (Path(solution_path).expanduser().resolve() / "Evidence").resolve()
        if resolved == sol_evidence or sol_evidence in resolved.parents:
            raise ConnectorBladeIntegrityError(
                "writing connector UI evidence inside the solution Evidence/ directory is forbidden"
            )

    return resolved


def prepare_private_connector_session(
    session_root: str | Path,
    *,
    run_id: str | None = None,
    solution_path: str | Path | None = None,
) -> Path:
    """Create and verify an isolated 0o700 private session directory."""
    base = Path(session_root).expanduser().absolute()
    _reject_symlinks(base, label="private connector session root")

    folder_name = "connector-session"
    if run_id:
        safe_run = _validate_run_id(str(run_id).strip())
        folder_name = f"connector-session-{safe_run}"
    session_dir = base / folder_name

    guard_evidence_output_path(session_dir, solution_path=solution_path)
    _reject_symlinks(session_dir, label="private connector session directory")

    try:
        session_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(session_dir, 0o700)
        if hasattr(os, "getuid"):
            info = session_dir.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or (info.st_mode & 0o077):
                raise ConnectorBladeIntegrityError(
                    "private connector session directory must be owner-only (0o700) and owned by this user"
                )
    except ConnectorBladeIntegrityError:
        raise
    except OSError as exc:
        raise ConnectorBladeIntegrityError("private connector session directory cannot be prepared") from exc

    return session_dir.resolve()


def compute_connector_plan_sha256(plan: Mapping[str, Any]) -> str:
    """Compute canonical SHA-256 digest of a connector UI plan excluding planSha256."""
    if not isinstance(plan, Mapping):
        raise ConnectorBladeIntegrityError("connector UI plan must be a mapping")
    payload = {key: value for key, value in plan.items() if key != "planSha256"}
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def validate_connector_plan(
    plan: Mapping[str, Any],
    *,
    expected_connector_id: str | None = None,
    expected_target: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate a connector-specific reviewed UI plan."""
    if not isinstance(plan, Mapping):
        raise ConnectorBladeIntegrityError("connector UI plan must be a mapping")
    connector_id = str(plan.get("connectorId") or "").strip()
    if not connector_id:
        raise ConnectorBladeIntegrityError("connector UI plan must specify non-empty connectorId")
    if expected_connector_id is not None and connector_id != expected_connector_id:
        raise ConnectorBladeIntegrityError("connector UI plan connectorId does not match requested connector")

    plan_target = plan.get("target")
    if not isinstance(plan_target, Mapping) or not plan_target:
        raise ConnectorBladeIntegrityError("connector UI plan must specify a non-empty target")
    if expected_target is not None and dict(plan_target) != dict(expected_target):
        raise ConnectorBladeIntegrityError("connector UI plan target does not match locked target")

    blade_url = str(plan.get("bladeUrl") or "").strip()
    _validate_portal_host(blade_url)

    assertions = plan.get("bladeAssertions")
    if not isinstance(assertions, list) or not assertions:
        raise ConnectorBladeIntegrityError("connector UI plan must contain at least one read-only bladeAssertion")
    normalized_assertions: list[dict[str, str]] = []
    for entry in assertions:
        kind, selector = _assert_read_only_assertion(entry)
        normalized_assertions.append({"kind": kind, "selector": selector})

    plan_sha256 = str(plan.get("planSha256") or "").strip().lower()
    if not _SHA256_HEX.fullmatch(plan_sha256):
        raise ConnectorBladeIntegrityError("connector UI plan must include a valid 64-hex planSha256")
    computed = compute_connector_plan_sha256(plan)
    if plan_sha256 != computed:
        raise ConnectorBladeIntegrityError("connector UI plan planSha256 does not match plan contents")

    return {
        "connectorId": connector_id,
        "target": dict(plan_target),
        "bladeUrl": blade_url,
        "bladeAssertions": normalized_assertions,
        "planSha256": plan_sha256,
    }


def load_connector_plan(path: str | Path) -> dict[str, Any]:
    """Load and validate a connector UI plan JSON file, rejecting symlinks."""
    plan_path = Path(path).expanduser().absolute()
    _reject_symlinks(plan_path, label="connector UI plan file")
    try:
        raw = json.loads(plan_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ConnectorBladeIntegrityError("connector UI plan file could not be read as valid JSON") from exc
    return validate_connector_plan(raw)


def validate_manual_approval(
    approval: Mapping[str, Any],
    *,
    connector_id: str,
    target: Mapping[str, Any],
    expected_plan_sha256: str | None = None,
) -> dict[str, Any]:
    """Validate an attributed manual approval record for a single connector."""
    if not isinstance(approval, Mapping):
        raise ConnectorBladeIntegrityError("manual approval record must be a mapping")
    approver = str(approval.get("approver") or "").strip()
    if not approver:
        raise ConnectorBladeIntegrityError("manual approval must specify non-empty approver")
    approved_at = str(approval.get("approvedAt") or "").strip()
    if not approved_at:
        raise ConnectorBladeIntegrityError("manual approval must specify non-empty approvedAt")
    try:
        datetime.fromisoformat(approved_at.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ConnectorBladeIntegrityError("manual approval approvedAt must be a valid ISO-8601 timestamp") from exc

    justification = str(approval.get("justification") or "").strip()
    if not justification:
        raise ConnectorBladeIntegrityError("manual approval must specify non-empty justification")

    approval_connector = str(approval.get("connectorId") or "").strip()
    if approval_connector != connector_id:
        raise ConnectorBladeIntegrityError("manual approval connectorId does not match requested connector")

    approval_target = approval.get("target")
    if not isinstance(approval_target, Mapping) or not approval_target or dict(approval_target) != dict(target):
        raise ConnectorBladeIntegrityError("manual approval target does not match locked target")

    plan_sha256 = str(approval.get("planSha256") or "").strip().lower()
    if not _SHA256_HEX.fullmatch(plan_sha256):
        raise ConnectorBladeIntegrityError("manual approval must include a valid 64-hex planSha256")
    if expected_plan_sha256 is not None and plan_sha256 != expected_plan_sha256.lower():
        raise ConnectorBladeIntegrityError("manual approval planSha256 does not match reviewed connector plan")

    return {
        "approver": approver,
        "approvedAt": approved_at,
        "justification": justification,
        "connectorId": approval_connector,
        "target": dict(approval_target),
        "planSha256": plan_sha256,
    }


def load_manual_approval(path: str | Path) -> dict[str, Any]:
    """Load a manual approval JSON file, rejecting symlinks."""
    approval_path = Path(path).expanduser().absolute()
    _reject_symlinks(approval_path, label="manual approval file")
    try:
        raw = json.loads(approval_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ConnectorBladeIntegrityError("manual approval file could not be read as valid JSON") from exc
    if not isinstance(raw, Mapping):
        raise ConnectorBladeIntegrityError("manual approval file must contain a JSON object")
    return dict(raw)


def validate_connector_blade_proof(
    connector_id: str,
    target: Mapping[str, Any],
    proof: Mapping[str, Any],
    *,
    plan: Mapping[str, Any] | None = None,
    solution_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate blade-scoped fixture proof for a single Data Connector.

    Hard proof integrity violations raise ``ConnectorBladeIntegrityError``.
    Incomplete blade navigation without integrity violations (such as
    ``bladeOpened=False``) raises ``ConnectorBladeIncompleteError``.
    """
    if not isinstance(proof, Mapping):
        raise ConnectorBladeIntegrityError("connector blade proof must be a mapping")
    if proof.get("producer") != CONNECTOR_BLADE_PRODUCER:
        raise ConnectorBladeIntegrityError(
            f"unsupported connector blade proof producer: {proof.get('producer')!r}"
        )
    if proof.get("connectorId") != connector_id:
        raise ConnectorBladeIntegrityError("connector blade proof connectorId does not match requested connector")
    if proof.get("target") != dict(target):
        raise ConnectorBladeIntegrityError("connector blade proof target does not match locked target")

    blade_url = str(proof.get("bladeUrl") or "").strip()
    host = _validate_portal_host(blade_url)

    # Read-only / mutation invariants.
    if proof.get("readOnly") is False:
        raise ConnectorBladeIntegrityError("connector blade proof must be strictly read-only")
    mutations = proof.get("mutations", [])
    if not isinstance(mutations, list) or mutations:
        raise ConnectorBladeIntegrityError("connector blade proof must have zero mutations")
    performed_actions = proof.get("performedActions", [])
    if not isinstance(performed_actions, list):
        raise ConnectorBladeIntegrityError("connector blade proof performedActions must be a list")
    for action in performed_actions:
        if _is_forbidden_mutation_text(str(action or "")):
            raise ConnectorBladeIntegrityError(f"forbidden mutating action recorded: {action!r}")

    # Guard any screenshot/evidence paths reported by the proof.
    for path_key in ("screenshotPath", "evidencePath"):
        raw_path = proof.get(path_key)
        if raw_path:
            guard_evidence_output_path(str(raw_path), solution_path=solution_path)
    artifacts = proof.get("artifacts", [])
    if artifacts:
        if not isinstance(artifacts, list):
            raise ConnectorBladeIntegrityError("connector blade proof artifacts must be a list")
        for item in artifacts:
            if isinstance(item, (str, Path)) and str(item).strip():
                guard_evidence_output_path(str(item), solution_path=solution_path)
            elif isinstance(item, Mapping) and item.get("path"):
                guard_evidence_output_path(str(item["path"]), solution_path=solution_path)

    js_errors = proof.get("jsErrors", [])
    if not isinstance(js_errors, list) or js_errors:
        raise ConnectorBladeIntegrityError("connector blade proof must have zero uncaught jsErrors")

    validated_plan: dict[str, Any] | None = None
    if plan is not None:
        validated_plan = validate_connector_plan(
            plan,
            expected_connector_id=connector_id,
            expected_target=target,
        )
        if blade_url != validated_plan["bladeUrl"]:
            raise ConnectorBladeIntegrityError("connector blade proof bladeUrl does not match reviewed plan")
        proof_plan_sha = proof.get("planSha256")
        if proof_plan_sha is not None and str(proof_plan_sha).strip().lower() != validated_plan["planSha256"]:
            raise ConnectorBladeIntegrityError("connector blade proof planSha256 does not match reviewed plan")

    assertions = proof.get("bladeAssertions")
    if assertions is not None and not isinstance(assertions, list):
        raise ConnectorBladeIntegrityError("connector blade proof bladeAssertions must be a list")

    validated_kinds: list[str] = []
    observed_pairs: set[tuple[str, str]] = set()
    for entry in assertions or []:
        kind, selector = _assert_read_only_assertion(entry)
        if entry.get("passed") is not True:
            raise ConnectorBladeIntegrityError("bladeAssertion must include passed=True")
        validated_kinds.append(kind)
        observed_pairs.add((kind, selector))

    # Only after all integrity checks pass, classify incomplete navigation as human review.
    if proof.get("bladeOpened") is not True:
        raise ConnectorBladeIncompleteError(
            "connector blade proof must confirm bladeOpened=True (catalog-only scraping is insufficient)"
        )
    if not validated_kinds:
        raise ConnectorBladeIncompleteError("connector blade proof must contain at least one bladeAssertion")

    if validated_plan is not None:
        required_pairs = {(a["kind"], a["selector"]) for a in validated_plan["bladeAssertions"]}
        missing_pairs = required_pairs - observed_pairs
        if missing_pairs:
            raise ConnectorBladeIntegrityError(
                "connector blade proof is missing required reviewed plan bladeAssertions"
            )

    summary: dict[str, Any] = {
        "producer": CONNECTOR_BLADE_PRODUCER,
        "portalHost": host,
        "bladeOpened": True,
        "readOnly": True,
        "assertionKinds": sorted(set(validated_kinds)),
    }
    if validated_plan is not None:
        summary["planSha256"] = validated_plan["planSha256"]
    return summary


def run_connector_blade_fixture(
    connector_id: str,
    target: Mapping[str, Any],
    *,
    plan: Mapping[str, Any],
    fixture_executor: Callable[[Mapping[str, Any], Path], Mapping[str, Any]],
    session_root: str | Path,
    solution_path: str | Path | None = None,
    screenshot_path: str | Path | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    """Execute a blade-scoped browser/fixture check inside an isolated 0o700 session."""
    validated_plan = validate_connector_plan(
        plan,
        expected_connector_id=connector_id,
        expected_target=target,
    )
    if screenshot_path is not None:
        guard_evidence_output_path(screenshot_path, solution_path=solution_path)

    session_dir = prepare_private_connector_session(
        session_root,
        run_id=run_id,
        solution_path=solution_path,
    )
    raw_proof = fixture_executor(validated_plan, session_dir)
    validate_connector_blade_proof(
        connector_id,
        target,
        raw_proof,
        plan=validated_plan,
        solution_path=solution_path,
    )
    return dict(raw_proof)


def build_connector_blade_runner(
    *,
    plan: Mapping[str, Any],
    fixture_executor: Callable[[Mapping[str, Any], Path], Mapping[str, Any]],
    session_root: str | Path,
    solution_path: str | Path | None = None,
    screenshot_path: str | Path | None = None,
    run_id: str | None = None,
) -> Callable[[str, Mapping[str, Any]], dict[str, Any]]:
    """Create a blade_runner callback backed by run_connector_blade_fixture."""
    def _runner(connector_id: str, target: Mapping[str, Any]) -> dict[str, Any]:
        return run_connector_blade_fixture(
            connector_id,
            target,
            plan=plan,
            fixture_executor=fixture_executor,
            session_root=session_root,
            solution_path=solution_path,
            screenshot_path=screenshot_path,
            run_id=run_id,
        )

    return _runner


def _resolve_receipt_directory(root: Path, effective_run_id: str | None) -> Path:
    selected = requested_run_id(root) or effective_run_id
    if selected:
        validated = _validate_run_id(selected)
        runs = list_runs(root)
        if validated in runs:
            return report_directory(root)
        if not runs:
            return reports_base(root) / validated
        # Existing runs are present and the requested run does not exist.
        return report_directory(root)
    return report_directory(root)


def _write_receipt_safely(root: Path, receipt_dir: Path, filename: str, receipt: Mapping[str, Any]) -> Path:
    abs_dir = Path(receipt_dir).expanduser().absolute()
    _reject_symlinks(abs_dir, label="connector UI receipt directory")
    resolved_base = reports_base(root).expanduser().resolve()
    resolved_dir = abs_dir.resolve()
    try:
        resolved_dir.relative_to(resolved_base)
    except ValueError as exc:
        raise ConnectorBladeIntegrityError(
            "connector UI receipt directory must stay within the solution Logs directory"
        ) from exc

    abs_dir.mkdir(parents=True, exist_ok=True)
    receipt_file = abs_dir / filename
    if receipt_file.is_symlink():
        raise ConnectorBladeIntegrityError("refusing to write connector UI receipt to a symbolic link")
    guard_evidence_output_path(receipt_file, solution_path=root)

    resolved_file = receipt_file.resolve()
    try:
        resolved_file.relative_to(resolved_dir)
    except ValueError as exc:
        raise ConnectorBladeIntegrityError(
            "connector UI receipt path escapes the receipt directory"
        ) from exc

    payload = (json.dumps(receipt, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if hasattr(os, "O_NOFOLLOW"):
        flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW
        fd = os.open(receipt_file, flags, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
    else:
        receipt_file.write_bytes(payload)
    return receipt_file


def verify_data_connectors_ui(
    solution_path: str | Path,
    *,
    connectors: list[str] | None = None,
    target: Mapping[str, Any] | None = None,
    blade_runner: Callable[[str, Mapping[str, Any]], Mapping[str, Any]] | None = None,
    plan: Mapping[str, Any] | str | Path | None = None,
    manual_approval: Mapping[str, Any] | str | Path | None = None,
    run_id: str | None = None,
    write_receipts: bool = True,
) -> dict[str, Any]:
    """Verify Data Connector UI blades and emit separate per-connector receipts.

    Never couples to or overwrites workbook qualification verdicts. Reports
    ``HUMAN_REVIEW_REQUIRED`` until exact blade navigation is proven or an
    attributed manual approval is validated. Hard proof/plan/approval integrity
    violations are classified as ``STATUS_FAILED``.
    """
    root = Path(solution_path).expanduser().resolve()

    loaded_plan: dict[str, Any] | None = None
    plan_error: str | None = None
    if plan is not None:
        try:
            loaded_plan = (
                load_connector_plan(plan)
                if isinstance(plan, (str, Path))
                else validate_connector_plan(plan)
            )
        except ConnectorBladeIntegrityError as exc:
            plan_error = str(exc)

    loaded_approval: dict[str, Any] | None = None
    approval_load_error: str | None = None
    if manual_approval is not None:
        try:
            loaded_approval = (
                load_manual_approval(manual_approval)
                if isinstance(manual_approval, (str, Path))
                else dict(manual_approval)
            )
        except ConnectorBladeIntegrityError as exc:
            approval_load_error = str(exc)

    connector_list = [str(c).strip() for c in (connectors or []) if str(c).strip()]
    if not connector_list and loaded_plan is not None:
        connector_list = [loaded_plan["connectorId"]]
    if not connector_list:
        if plan_error is not None:
            return {
                "receiptKind": "connector-ui-summary",
                "runId": str(run_id or "").strip() or requested_run_id(root),
                "status": STATUS_FAILED,
                "connectors": [],
                "receiptPaths": [],
                "reasons": [f"connector-ui-plan-invalid: {plan_error}"],
            }
        return {
            "receiptKind": "connector-ui-summary",
            "status": STATUS_NOT_APPLICABLE,
            "connectors": [],
            "receiptPaths": [],
            "reasons": [],
        }

    locked_target: dict[str, Any] = (
        dict(target)
        if isinstance(target, Mapping) and target
        else (dict(loaded_plan["target"]) if loaded_plan is not None else {})
    )
    effective_run_id = str(run_id or "").strip() or requested_run_id(root)

    with using_run(root, effective_run_id):
        receipt_dir = _resolve_receipt_directory(root, effective_run_id) if write_receipts else None

        results: list[dict[str, Any]] = []
        receipt_paths: list[str] = []
        any_failed = False
        any_human_review = False

        for connector_id in connector_list:
            status = STATUS_HUMAN_REVIEW_REQUIRED
            automated_blade_proven = False
            verification_source = VERIFICATION_SOURCE_UNVERIFIED
            reason = "exact-blade-navigation-not-proven"
            proof_summary: dict[str, Any] | None = None
            validated_approval: dict[str, Any] | None = None
            connector_plan: dict[str, Any] | None = None
            plan_sha256: str | None = None

            if plan_error is not None:
                status = STATUS_FAILED
                reason = f"connector-ui-plan-invalid: {plan_error}"
            elif loaded_plan is not None:
                try:
                    connector_plan = validate_connector_plan(
                        loaded_plan,
                        expected_connector_id=connector_id,
                        expected_target=locked_target if locked_target else None,
                    )
                    plan_sha256 = connector_plan["planSha256"]
                except ConnectorBladeIntegrityError as exc:
                    status = STATUS_FAILED
                    reason = f"connector-ui-plan-mismatch: {exc}"

            if status != STATUS_FAILED:
                if not locked_target:
                    status = STATUS_HUMAN_REVIEW_REQUIRED
                    reason = "locked-target-missing-for-connector-blade-verification"
                elif blade_runner is not None:
                    try:
                        raw_proof = blade_runner(connector_id, locked_target)
                        proof_summary = validate_connector_blade_proof(
                            connector_id,
                            locked_target,
                            raw_proof,
                            plan=connector_plan,
                            solution_path=root,
                        )
                        status = STATUS_PASSED
                        automated_blade_proven = True
                        verification_source = VERIFICATION_SOURCE_AUTOMATED
                        reason = ""
                    except ConnectorBladeIncompleteError:
                        status = STATUS_HUMAN_REVIEW_REQUIRED
                        reason = "connector-blade-navigation-incomplete"
                    except ConnectorBladeIntegrityError as exc:
                        status = STATUS_FAILED
                        reason = f"connector-blade-integrity-violation: {exc}"
                    except Exception:
                        # Never echo raw runner exceptions that may include portal tokens.
                        status = STATUS_FAILED
                        reason = "connector-blade-runner-failed"

            if manual_approval is not None and status == STATUS_HUMAN_REVIEW_REQUIRED:
                if approval_load_error is not None:
                    status = STATUS_FAILED
                    reason = f"manual-approval-invalid: {approval_load_error}"
                elif not locked_target:
                    status = STATUS_FAILED
                    reason = "manual-approval-invalid: locked target is required"
                elif plan_sha256 is None:
                    status = STATUS_FAILED
                    reason = "manual-approval-invalid: reviewed plan is required to bind planSha256"
                else:
                    try:
                        validated_approval = validate_manual_approval(
                            loaded_approval or {},
                            connector_id=connector_id,
                            target=locked_target,
                            expected_plan_sha256=plan_sha256,
                        )
                        status = STATUS_PASSED
                        automated_blade_proven = False
                        verification_source = VERIFICATION_SOURCE_MANUAL
                        reason = ""
                    except ConnectorBladeIntegrityError as exc:
                        status = STATUS_FAILED
                        reason = f"manual-approval-invalid: {exc}"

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
                "verificationSource": verification_source,
                "automatedBladeProven": automated_blade_proven,
                "bladeProven": automated_blade_proven,
                "planSha256": plan_sha256,
                "proofSummary": proof_summary,
                "manualApproval": validated_approval,
                "reasons": [] if not reason else [reason],
            }

            receipt_path_str: str | None = None
            if receipt_dir is not None:
                receipt_file = _write_receipt_safely(
                    root,
                    receipt_dir,
                    _safe_connector_filename(connector_id),
                    receipt,
                )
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
    "ConnectorBladeIncompleteError",
    "ConnectorBladeIntegrityError",
    "FORBIDDEN_MUTATION_ACTIONS",
    "STATUS_FAILED",
    "STATUS_HUMAN_REVIEW_REQUIRED",
    "STATUS_NOT_APPLICABLE",
    "STATUS_PASSED",
    "VERIFICATION_SOURCE_AUTOMATED",
    "VERIFICATION_SOURCE_MANUAL",
    "VERIFICATION_SOURCE_UNVERIFIED",
    "build_connector_blade_runner",
    "compute_connector_plan_sha256",
    "guard_evidence_output_path",
    "load_connector_plan",
    "load_manual_approval",
    "prepare_private_connector_session",
    "run_connector_blade_fixture",
    "validate_connector_blade_proof",
    "validate_connector_plan",
    "validate_manual_approval",
    "verify_data_connectors_ui",
]
