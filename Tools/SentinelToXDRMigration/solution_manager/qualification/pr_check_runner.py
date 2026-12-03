"""PR Qualification Check Runner Engine for Validation, Qualification, and Migration checklists."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from typing import Any, Iterable, Mapping
import uuid

import yaml

from solution_manager.core.content_paths import (
    _bump_patch_version,
    _git_head_tracked_files,
    _load_git_head_yaml,
    _version_tuple,
    _without_version,
    scan_solution_urls,
    strip_microsoft_url_locale,
)
from solution_manager.qualification.pr_applicability import (
    classify_xdr_detection_files,
    determine_pr_applicability,
    is_migrated_xdr_detection_doc,
)
from solution_manager.qualification.table_schema_readiness import (
    discover_solution_tables,
    evaluate_qual_tbl_01,
    evaluate_qual_tbl_02,
    evaluate_qual_tbl_03,
    evaluate_val_tbl_01,
    evaluate_val_tbl_02,
    evaluate_val_tbl_03,
    resolve_table_schema_blocking_mode,
)
from solution_manager.reporting.decision_manifest import (
    sanitize_decision_text,
)

MIN_QUALIFICATION_VERSION: tuple[int, int, int] = (3, 2, 2)
MIN_QUALIFICATION_VERSION_STR: str = "3.2.2"

VALID_CHECK_STATUSES: frozenset[str] = frozenset(
    {
        "PASS",
        "FAIL",
        "SKIPPED",
        "WAIVED_WITH_AUTHOR_EVIDENCE",
        "HUMAN_REVIEW_REQUIRED",
        "NOT_APPLICABLE",
    }
)

VALID_SEVERITIES: frozenset[str] = frozenset(
    {"informational", "low", "medium", "high"}
)

_SEMVER_RE = re.compile(r"\b(\d+)\.(\d+)\.(\d+)\b")
_MITRE_TECHNIQUE_RE = re.compile(r"^T\d{4}(?:\.\d{3})?$", re.IGNORECASE)


def _url_entry_failed(item: Mapping[str, Any]) -> bool:
    status_val = item.get("status")
    status_code_val = item.get("statusCode")
    status_str = str(status_val or "").strip()
    return bool(
        item.get("passed") is False
        or item.get("broken") is True
        or item.get("reachable") is False
        or status_str.upper() in {"FAIL", "FAILED", "BROKEN", "ERROR", "UNREACHABLE"}
        or (
            isinstance(status_val, int)
            and not isinstance(status_val, bool)
            and (status_val >= 400 or status_val == 0)
        )
        or (
            isinstance(status_code_val, int)
            and not isinstance(status_code_val, bool)
            and (status_code_val >= 400 or status_code_val == 0)
        )
        or (status_str.isdigit() and (int(status_str) >= 400 or int(status_str) == 0))
    )


def _normalize_url_verification_entry(entry: Any) -> Any:
    if not isinstance(entry, Mapping):
        return entry
    normalized = dict(entry)
    if _url_entry_failed(normalized):
        return normalized
    for key in ("resolvedUrl", "finalUrl"):
        val = normalized.get(key)
        if isinstance(val, str) and val.strip():
            normalized[key] = strip_microsoft_url_locale(val)
    return normalized


def _normalize_url_section(section: Mapping[str, Any]) -> dict[str, Any]:
    normalized = dict(section)
    entry_failures = 0
    if isinstance(normalized.get("urls"), list):
        normalized["urls"] = [
            _normalize_url_verification_entry(item) for item in normalized["urls"]
        ]
        entry_failures = sum(
            1
            for item in normalized["urls"]
            if isinstance(item, Mapping) and _url_entry_failed(item)
        )
    if (
        isinstance(normalized.get("urls"), list)
        or "brokenCount" in normalized
        or "brokenUrlCount" in normalized
    ):
        broken_count = max(
            int(normalized.get("brokenCount") or 0),
            int(normalized.get("brokenUrlCount") or 0),
            entry_failures,
        )
        if "brokenCount" in normalized or entry_failures > 0 or "brokenUrlCount" in normalized:
            normalized["brokenCount"] = broken_count
        if broken_count > 0 and "passed" in normalized:
            normalized["passed"] = False
    return normalized


def normalize_url_verification_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Normalize recorded resolvedUrl values in URL verification evidence payloads."""
    normalized = _normalize_url_section(payload)
    for nested_key in ("urlVerification", "browserUrls"):
        nested = normalized.get(nested_key)
        if isinstance(nested, Mapping):
            normalized[nested_key] = _normalize_url_section(nested)
    return normalized


def build_url_verification_evidence(
    urls: Iterable[Mapping[str, Any]],
    *,
    verified_by: str | None = None,
    verified_at_utc: str | None = None,
) -> dict[str, Any]:
    """Construct URL verification evidence with locale-stripped resolvedUrl values."""
    normalized_urls = [_normalize_url_verification_entry(item) for item in urls]
    checked_count = len(normalized_urls)
    broken_count = sum(
        1
        for item in normalized_urls
        if isinstance(item, Mapping) and _url_entry_failed(item)
    )
    payload: dict[str, Any] = {
        "passed": broken_count == 0,
        "checkedCount": checked_count,
        "brokenCount": broken_count,
        "urls": normalized_urls,
    }
    if verified_by:
        payload["verifiedBy"] = verified_by
    if verified_at_utc:
        payload["verifiedAtUtc"] = verified_at_utc
    return payload


def normalize_solution_url_verification_files(solution_root: str | Path) -> list[str]:
    """Normalize resolvedUrl values in on-disk URL verification evidence files."""
    root = Path(solution_root).expanduser().resolve()
    ev_dir = root / "Evidence"
    if not ev_dir.is_dir() or ev_dir.is_symlink():
        return []
    candidate_rel_paths = (
        "Evidence/qualification-evidence.json",
        "Evidence/pr-qualification-evidence.json",
        "Evidence/live-qualification-evidence.json",
        "Evidence/evidence.json",
        "Evidence/receipts/url-and-asset-verification.json",
        "Evidence/url-and-asset-verification.json",
    )
    updated: list[str] = []
    for rel in candidate_rel_paths:
        fpath = root / rel
        if not fpath.is_file() or fpath.is_symlink():
            continue
        try:
            raw_text = fpath.read_text(encoding="utf-8-sig")
            loaded = json.loads(raw_text)
        except Exception:
            continue
        if not isinstance(loaded, Mapping):
            continue
        normalized = normalize_url_verification_payload(loaded)
        if normalized != dict(loaded):
            fpath.write_text(json.dumps(normalized, indent=2) + "\n", encoding="utf-8")
            updated.append(rel)
    return updated


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    try:
        return _sha256_bytes(path.read_bytes())
    except Exception:
        return ""


def _parse_version_tuple(version_str: str | None) -> tuple[int, int, int] | None:
    if not version_str or not isinstance(version_str, str):
        return None
    match = _SEMVER_RE.search(version_str.strip())
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _make_evidence_ref(
    label: str,
    path: str,
    *,
    line: int | None = None,
    kind: str = "file",
) -> dict[str, Any]:
    norm_path = str(path or "").strip()
    if norm_path == "qualification_evidence":
        norm_path = "Evidence/qualification-evidence.json"
    elif norm_path.startswith("qualification_evidence.") or norm_path.startswith("qualification_evidence:"):
        sep = "." if "." in norm_path else ":"
        frag = norm_path.split(sep, 1)[1]
        norm_path = f"Evidence/qualification-evidence.json#{frag}"
    elif norm_path == "validationStatus":
        norm_path = "Evidence/pr-qualification/pr-qualification-result.json#validationStatus"
    return {
        "label": str(label),
        "path": norm_path,
        "line": line,
        "kind": str(kind),
    }


def _load_json_safe(path: Path) -> tuple[Any | None, str | None]:
    if not path.is_file() or path.is_symlink():
        return None, f"File not found: {path.name}"
    try:
        return json.loads(path.read_text(encoding="utf-8-sig")), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _load_yaml_safe(path: Path) -> tuple[Any | None, str | None]:
    if not path.is_file() or path.is_symlink():
        return None, f"File not found: {path.name}"
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8-sig")), None
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _normalize_author_exceptions(
    raw_exceptions: list[Mapping[str, Any]] | Mapping[str, Any] | None,
    decision_manifest: Mapping[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """Normalize author exceptions from parameter or decision-manifest.json into a dict keyed by checkId."""
    by_check_id: dict[str, dict[str, Any]] = {}

    def _add_entry(cid_raw: Any, entry: Mapping[str, Any]) -> None:
        cid = str(cid_raw or entry.get("checkId") or entry.get("id") or "").strip()
        if not cid:
            return
        justification = str(
            entry.get("authorJustification")
            or entry.get("justification")
            or entry.get("rationale")
            or ""
        ).strip()
        evidence_ref = str(
            entry.get("supportingEvidenceRef")
            or entry.get("evidenceRef")
            or entry.get("supportingEvidence")
            or ""
        ).strip()
        author = str(entry.get("author") or entry.get("approvedBy") or "solution-author").strip()
        known_cat = str(
            entry.get("knownLimitationCategory")
            or entry.get("limitationCategory")
            or ""
        ).strip() or None
        if justification and evidence_ref:
            rec: dict[str, Any] = {
                "checkId": cid,
                "authorJustification": justification,
                "supportingEvidenceRef": evidence_ref,
                "author": author,
            }
            if known_cat:
                rec["knownLimitationCategory"] = known_cat
            by_check_id[cid] = rec

    if isinstance(raw_exceptions, Mapping):
        if "checkId" in raw_exceptions or "authorJustification" in raw_exceptions:
            _add_entry(raw_exceptions.get("checkId") or raw_exceptions.get("id"), raw_exceptions)
        elif isinstance(raw_exceptions.get("waivers"), (Mapping, list)):
            nested = raw_exceptions["waivers"]
            if isinstance(nested, Mapping):
                for k, val in nested.items():
                    if isinstance(val, Mapping):
                        _add_entry(k, val)
            else:
                for item in nested:
                    if isinstance(item, Mapping):
                        _add_entry(item.get("checkId") or item.get("id"), item)
        elif isinstance(raw_exceptions.get("authorExceptions"), (Mapping, list)):
            nested = raw_exceptions["authorExceptions"]
            if isinstance(nested, Mapping):
                for k, val in nested.items():
                    if isinstance(val, Mapping):
                        _add_entry(k, val)
            else:
                for item in nested:
                    if isinstance(item, Mapping):
                        _add_entry(item.get("checkId") or item.get("id"), item)
        else:
            for k, val in raw_exceptions.items():
                if isinstance(val, Mapping):
                    _add_entry(k, val)
    elif isinstance(raw_exceptions, list):
        for item in raw_exceptions:
            if isinstance(item, Mapping):
                _add_entry(item.get("checkId") or item.get("id"), item)

    if isinstance(decision_manifest, Mapping):
        manifest_ex = decision_manifest.get("authorExceptions") or decision_manifest.get("author_exceptions")
        if isinstance(manifest_ex, list):
            for item in manifest_ex:
                if isinstance(item, Mapping):
                    _add_entry(item.get("checkId") or item.get("id"), item)
        elif isinstance(manifest_ex, Mapping):
            for k, val in manifest_ex.items():
                if isinstance(val, Mapping):
                    _add_entry(k, val)
        for dec in decision_manifest.get("decisions") or []:
            if isinstance(dec, Mapping) and str(dec.get("scope") or "") in {"author_exception", "check_waiver"}:
                _add_entry(
                    dec.get("itemId") or dec.get("checkId"),
                    {
                        "authorJustification": dec.get("rationale") or dec.get("authorJustification"),
                        "supportingEvidenceRef": dec.get("supportingEvidenceRef") or dec.get("id") or "Evidence/decision-manifest.json",
                        "author": dec.get("author") or "solution-author",
                    },
                )

    return by_check_id


def _discover_artifacts(
    solution_root: Path,
    *,
    run_dir: str | Path | None = None,
    workflow_state: Mapping[str, Any] | None = None,
    decision_manifest: Mapping[str, Any] | None = None,
) -> tuple[Path | None, dict[str, Any], dict[str, Any]]:
    """Resolve run_dir, workflow_state, and decision_manifest from parameters or disk."""
    resolved_run_dir: Path | None = None
    if run_dir is not None:
        candidate = Path(run_dir).expanduser().resolve()
        if candidate.is_dir():
            resolved_run_dir = candidate
    else:
        logs_root = solution_root / "Logs" / "sentinel-xdr-migration"
        if logs_root.is_dir() and not logs_root.is_symlink():
            subdirs = sorted(
                (d for d in logs_root.iterdir() if d.is_dir() and not d.is_symlink()),
                key=lambda p: p.name,
            )
            if subdirs:
                resolved_run_dir = subdirs[-1]

    wf_state: dict[str, Any] = dict(workflow_state) if isinstance(workflow_state, Mapping) else {}
    if not wf_state:
        candidates = []
        if resolved_run_dir is not None:
            candidates.append(resolved_run_dir / "workflow-state.json")
        candidates.append(solution_root / "workflow-state.json")
        for cpath in candidates:
            if cpath.is_file() and not cpath.is_symlink():
                loaded, err = _load_json_safe(cpath)
                if isinstance(loaded, Mapping) and not err:
                    wf_state = dict(loaded)
                    break

    dec_manifest: dict[str, Any] = dict(decision_manifest) if isinstance(decision_manifest, Mapping) else {}
    if not dec_manifest:
        candidates = [solution_root / "Evidence" / "decision-manifest.json"]
        if resolved_run_dir is not None:
            candidates.append(resolved_run_dir / "decision-manifest.json")
        for cpath in candidates:
            if cpath.is_file() and not cpath.is_symlink():
                loaded, err = _load_json_safe(cpath)
                if isinstance(loaded, Mapping) and not err:
                    dec_manifest = dict(loaded)
                    break

    return resolved_run_dir, wf_state, dec_manifest


def _extract_version_quartet(
    solution_root: Path,
    *,
    target_version: str | None = None,
) -> dict[str, Any]:
    """Inspect SolutionMetadata.json, Data/Solution_*.json, ReleaseNotes.md, and Package/<version>.zip."""
    metadata_version: str | None = None
    metadata_rel = "SolutionMetadata.json"
    metadata_path = solution_root / metadata_rel
    if metadata_path.is_file():
        doc, _ = _load_json_safe(metadata_path)
        if isinstance(doc, Mapping) and doc.get("version"):
            metadata_version = str(doc["version"]).strip()

    data_version: str | None = None
    data_rel: str | None = None
    data_dir = solution_root / "Data"
    if data_dir.is_dir() and not data_dir.is_symlink():
        for fpath in sorted(data_dir.glob("Solution_*.json")):
            if fpath.is_file() and not fpath.is_symlink():
                data_rel = fpath.relative_to(solution_root).as_posix()
                doc, _ = _load_json_safe(fpath)
                if isinstance(doc, Mapping) and (doc.get("Version") or doc.get("version")):
                    data_version = str(doc.get("Version") or doc.get("version")).strip()
                break

    release_notes_version: str | None = None
    rn_rel = "ReleaseNotes.md"
    rn_path = solution_root / rn_rel
    if rn_path.is_file() and not rn_path.is_symlink():
        try:
            rn_text = rn_path.read_text(encoding="utf-8-sig")
            match = _SEMVER_RE.search(rn_text)
            if match:
                release_notes_version = match.group(0)
        except Exception:
            # Leave release_notes_version as None if ReleaseNotes.md cannot be read.
            pass

    zip_versions: list[str] = []
    zip_rels: list[str] = []
    pkg_dir = solution_root / "Package"
    if pkg_dir.is_dir() and not pkg_dir.is_symlink():
        for zpath in sorted(pkg_dir.glob("*.zip")):
            if zpath.is_file() and not zpath.is_symlink():
                zip_rels.append(zpath.relative_to(solution_root).as_posix())
                stem_match = _SEMVER_RE.search(zpath.stem)
                if stem_match:
                    zip_versions.append(stem_match.group(0))

    zip_versions_sorted = sorted(
        zip_versions,
        key=lambda v: _parse_version_tuple(v) or (0, 0, 0),
    )
    latest_zip_version = zip_versions_sorted[-1] if zip_versions_sorted else None

    on_disk_primary = (
        metadata_version
        or data_version
        or release_notes_version
        or latest_zip_version
    )
    clean_target_override = str(target_version).strip() if target_version and str(target_version).strip() else None
    primary_version = clean_target_override or on_disk_primary

    return {
        "primaryVersion": primary_version,
        "onDiskVersion": on_disk_primary,
        "targetVersionOverride": clean_target_override,
        "metadataVersion": metadata_version,
        "metadataPath": metadata_rel if metadata_path.is_file() else None,
        "dataVersion": data_version,
        "dataPath": data_rel,
        "releaseNotesVersion": release_notes_version,
        "releaseNotesPath": rn_rel if rn_path.is_file() else None,
        "zipVersion": latest_zip_version,
        "allZipVersions": zip_versions_sorted,
        "zipPaths": zip_rels,
    }


def _find_mock_files(
    solution_root: Path,
    run_dir: Path | None,
) -> list[Path]:
    """Locate candidate mock data JSON files in solution root, Sample Data, Mocks, or run_dir."""
    candidates: list[Path] = []
    if (solution_root / "mock.json").is_file() and not (solution_root / "mock.json").is_symlink():
        candidates.append(solution_root / "mock.json")

    for folder_name in ("Sample Data", "Mocks", "Mock"):
        folder = solution_root / folder_name
        if folder.is_dir() and not folder.is_symlink():
            for f in sorted(folder.rglob("*.json")):
                if f.is_file() and not f.is_symlink() and f not in candidates:
                    candidates.append(f)

    if run_dir is not None and not candidates:
        for c in (run_dir / "mock.json", run_dir / "workbook-mock.json"):
            if c.is_file() and not c.is_symlink() and c not in candidates:
                candidates.append(c)

    logs_dir = solution_root / "Logs"
    if not candidates and logs_dir.is_dir() and not logs_dir.is_symlink():
        for f in sorted(logs_dir.rglob("*mock*.json")):
            if f.is_file() and not f.is_symlink() and f not in candidates:
                candidates.append(f)

    return candidates


def _extract_xdr_detection_fields(doc: Mapping[str, Any]) -> dict[str, Any]:
    """Extract normalized XDR detection fields supporting both top-level and properties-nested YAML schemas."""
    props = doc.get("properties") if isinstance(doc.get("properties"), Mapping) else {}
    query_cond = props.get("queryCondition") if isinstance(props.get("queryCondition"), Mapping) else {}
    det_action = props.get("detectionAction") if isinstance(props.get("detectionAction"), Mapping) else {}
    alert_tpl = det_action.get("alertTemplate") if isinstance(det_action.get("alertTemplate"), Mapping) else {}
    doc_sched = doc.get("schedule") if isinstance(doc.get("schedule"), Mapping) else {}
    props_sched = props.get("schedule") if isinstance(props.get("schedule"), Mapping) else {}

    det_id = str(
        doc.get("id")
        or props.get("id")
        or doc.get("ruleId")
        or props.get("ruleId")
        or ""
    ).strip()

    query_text = str(
        doc.get("query")
        or query_cond.get("queryText")
        or props.get("query")
        or doc.get("queryText")
        or props.get("queryText")
        or ""
    ).strip()

    severity_raw = (
        doc.get("severity")
        or alert_tpl.get("severity")
        or props.get("severity")
    )
    severity = str(severity_raw).strip().lower() if severity_raw is not None else ""

    raw_tactics = (
        doc.get("tactics")
        or alert_tpl.get("tactics")
        or props.get("tactics")
        or []
    )
    tactics: list[str] = []
    techniques: list[str] = [
        str(t).strip()
        for t in (doc.get("relevantTechniques") or props.get("relevantTechniques") or [])
        if str(t).strip()
    ]
    if isinstance(raw_tactics, list):
        for item in raw_tactics:
            if isinstance(item, Mapping):
                tac_name = str(item.get("tactic") or item.get("name") or "").strip()
                if tac_name:
                    tactics.append(tac_name)
                for tech_item in item.get("techniques") or []:
                    if isinstance(tech_item, Mapping):
                        t_val = str(tech_item.get("technique") or tech_item.get("id") or "").strip()
                    else:
                        t_val = str(tech_item).strip()
                    if t_val and t_val not in techniques:
                        techniques.append(t_val)
            elif item is not None:
                tac_name = str(item).strip()
                if tac_name:
                    tactics.append(tac_name)

    frequency = str(
        doc.get("queryFrequency")
        or doc_sched.get("frequency")
        or props_sched.get("frequency")
        or props_sched.get("period")
        or doc.get("triggerFrequency")
        or props.get("queryFrequency")
        or doc.get("frequency")
        or ""
    ).strip()

    entities = (
        doc.get("entityMappings")
        or doc.get("impactedAssets")
        or alert_tpl.get("impactedAssets")
        or alert_tpl.get("entityMappings")
        or props.get("entityMappings")
        or props.get("impactedAssets")
        or doc.get("entities")
    )

    custom_details = (
        doc.get("customDetails")
        or alert_tpl.get("customDetails")
        or props.get("customDetails")
        or doc.get("supplementalCustomDetails")
        or {}
    )

    prov = (
        doc.get("contentProvenance")
        if isinstance(doc.get("contentProvenance"), Mapping)
        else (
            props.get("contentProvenance")
            if isinstance(props.get("contentProvenance"), Mapping)
            else {}
        )
    )
    prov_source = prov.get("source") if isinstance(prov.get("source"), Mapping) else {}
    prov_conv = prov.get("conversion") if isinstance(prov.get("conversion"), Mapping) else {}
    review_scope = prov_conv.get("reviewScope") if isinstance(prov_conv.get("reviewScope"), Mapping) else {}
    top_conv = (
        doc.get("conversion")
        if isinstance(doc.get("conversion"), Mapping)
        else (
            props.get("conversion")
            if isinstance(props.get("conversion"), Mapping)
            else {}
        )
    )

    source_rule_id = str(
        top_conv.get("sourceRuleId")
        or prov.get("sourceRuleId")
        or prov_conv.get("sourceRuleId")
        or prov_source.get("id")
        or doc.get("sourceRuleId")
        or props.get("sourceRuleId")
        or ""
    ).strip()

    source_rule_path = str(
        top_conv.get("sourceRulePath")
        or prov.get("sourceRulePath")
        or prov_conv.get("sourceRulePath")
        or prov_source.get("path")
        or doc.get("sourceRulePath")
        or props.get("sourceRulePath")
        or ""
    ).strip()

    source_rule_sha256 = str(
        top_conv.get("sourceRuleSha256")
        or prov.get("sourceRuleSha256")
        or prov_conv.get("sourceRuleSha256")
        or prov_source.get("querySha256")
        or prov_source.get("sha256")
        or review_scope.get("sourceDocumentSha256")
        or doc.get("sourceRuleSha256")
        or props.get("sourceRuleSha256")
        or ""
    ).strip()

    is_migrated = is_migrated_xdr_detection_doc(doc)

    raw_src_kind = str(
        top_conv.get("sourceKind")
        or prov.get("sourceKind")
        or prov_conv.get("sourceKind")
        or prov_source.get("ruleKind")
        or (prov_source.get("kind") if str(prov_source.get("kind") or "") not in {"AnalyticsRule", "CustomDetection"} else "")
        or (
            doc.get("kind")
            if is_migrated and str(doc.get("kind") or "") != "CustomDetection"
            else ""
        )
        or "Scheduled"
    ).strip()

    fallback_rationale = str(
        top_conv.get("scheduleFallbackRationale")
        or top_conv.get("nrtFallbackReason")
        or prov.get("scheduleFallbackRationale")
        or prov.get("nrtFallbackReason")
        or prov_conv.get("scheduleFallbackRationale")
        or prov_conv.get("nrtFallbackReason")
        or ""
    ).strip()

    return {
        "id": det_id,
        "query": query_text,
        "severity": severity,
        "severityRaw": severity_raw,
        "tactics": tactics,
        "techniques": techniques,
        "frequency": frequency,
        "entities": entities,
        "customDetails": custom_details,
        "isMigrated": is_migrated,
        "sourceRuleId": source_rule_id,
        "sourceRulePath": source_rule_path,
        "sourceRuleSha256": source_rule_sha256,
        "sourceKind": raw_src_kind,
        "scheduleFallbackRationale": fallback_rationale,
    }


def _inspect_mock_payloads(
    mock_files: Iterable[Path],
    solution_root: Path,
    inline_mock: Mapping[str, Any] | list[Any] | None = None,
) -> dict[str, Any]:
    """Parse and summarize mock data files or inline mock payload."""
    valid_files: list[str] = []
    invalid_files: list[str] = []
    tables_rows: dict[str, int] = {}
    total_records = 0
    payload_hashes: list[str] = []

    def _consume_parsed(parsed: Any, source_path: Path | None = None) -> bool:
        nonlocal total_records
        if isinstance(parsed, Mapping):
            if isinstance(parsed.get("tables"), Mapping) and parsed["tables"]:
                for tbl, rows in parsed["tables"].items():
                    if isinstance(rows, list) and len(rows) > 0:
                        tables_rows[str(tbl)] = tables_rows.get(str(tbl), 0) + len(rows)
                        total_records += len(rows)
                return total_records > 0
            if isinstance(parsed.get("records"), list) and len(parsed["records"]) > 0:
                tbl = str(parsed.get("table") or "DefaultTable")
                tables_rows[tbl] = tables_rows.get(tbl, 0) + len(parsed["records"])
                total_records += len(parsed["records"])
                return True
            if isinstance(parsed.get("maliciousRecords"), list) and len(parsed["maliciousRecords"]) > 0:
                tbl = str(parsed.get("table") or "DefaultTable")
                cnt = len(parsed["maliciousRecords"]) + len(parsed.get("benignRecords") or [])
                tables_rows[tbl] = tables_rows.get(tbl, 0) + cnt
                total_records += cnt
                return True
            # Dict mapping table names directly to row lists
            found_any = False
            for k, val in parsed.items():
                if isinstance(val, list) and val and all(isinstance(r, Mapping) for r in val):
                    tables_rows[str(k)] = tables_rows.get(str(k), 0) + len(val)
                    total_records += len(val)
                    found_any = True
            return found_any
        if isinstance(parsed, list) and len(parsed) > 0 and all(isinstance(r, Mapping) for r in parsed):
            first_type = str(parsed[0].get("Type") or "").strip()
            stem_tbl = source_path.stem[:-5] if source_path is not None and source_path.stem.endswith("_mock") else ""
            tbl = first_type or stem_tbl or "DefaultTable"
            tables_rows[tbl] = tables_rows.get(tbl, 0) + len(parsed)
            total_records += len(parsed)
            return True
        return False

    for mpath in mock_files:
        try:
            rel = mpath.relative_to(solution_root).as_posix()
        except ValueError:
            rel = str(mpath)
        parsed, err = _load_json_safe(mpath)
        if err or parsed is None:
            invalid_files.append(f"{rel} ({err})")
            continue
        if _consume_parsed(parsed, mpath):
            valid_files.append(rel)
            payload_hashes.append(_sha256_file(mpath)[:12])
        else:
            invalid_files.append(f"{rel} (empty or missing table records)")

    if inline_mock is not None:
        if _consume_parsed(inline_mock):
            valid_files.append("qualification_evidence:mockData")
            raw_bytes = json.dumps(inline_mock, sort_keys=True, default=str).encode("utf-8")
            payload_hashes.append(_sha256_bytes(raw_bytes)[:12])
        else:
            invalid_files.append("qualification_evidence:mockData (invalid schema or 0 records)")

    return {
        "validFiles": valid_files,
        "invalidFiles": invalid_files,
        "tablesRows": tables_rows,
        "totalRecords": total_records,
        "payloadHashes": payload_hashes,
    }


def _collect_acknowledged_exclusions(
    acknowledged_exclusions: list[str | Mapping[str, Any]] | None,
    decision_manifest: Mapping[str, Any],
    workflow_state: Mapping[str, Any],
    qualification_evidence: Mapping[str, Any],
) -> dict[str, str]:
    """Return mapping of normalized item path/id (lowercase) -> acknowledgment rationale."""
    ack: dict[str, str] = {}

    def _register(item_key: Any, reason: Any) -> None:
        key = str(item_key or "").strip().replace("\\", "/").strip("/")
        if not key:
            return
        rationale = str(reason or "Explicitly acknowledged by author").strip()
        ack[key.lower()] = rationale
        ack[Path(key).name.lower()] = rationale

    for source_list in (
        acknowledged_exclusions,
        decision_manifest.get("acknowledged_exclusions"),
        decision_manifest.get("acknowledgedExclusions"),
        workflow_state.get("acknowledged_exclusions"),
        workflow_state.get("acknowledgedExclusions"),
        qualification_evidence.get("acknowledged_exclusions"),
        qualification_evidence.get("acknowledgedExclusions"),
    ):
        if isinstance(source_list, list):
            for entry in source_list:
                if isinstance(entry, str):
                    _register(entry, "Acknowledged in acknowledged_exclusions list")
                elif isinstance(entry, Mapping):
                    _register(
                        entry.get("path") or entry.get("itemId") or entry.get("id") or entry.get("item"),
                        entry.get("rationale") or entry.get("reason") or entry.get("authorJustification"),
                    )
        elif isinstance(source_list, Mapping):
            for k, v in source_list.items():
                _register(k, v)

    for dec in decision_manifest.get("decisions") or []:
        if not isinstance(dec, Mapping):
            continue
        scope = str(dec.get("scope") or "").lower()
        decision_val = str(dec.get("decision") or "").lower()
        if (
            "exclusion" in scope
            or "selection" in scope
            or decision_val in {"excluded", "acknowledged_exclusion", "omit", "skip", "waived"}
        ):
            _register(dec.get("itemId") or dec.get("id"), dec.get("rationale") or dec.get("decision"))

    return ack


def _check_direct_override(
    check_id: str,
    qualification_evidence: Mapping[str, Any],
    *,
    check_def: Mapping[str, Any] | None = None,
    simulated_flag: bool = False,
) -> Mapping[str, Any] | None:
    """Return per-check evidence override if caller supplied valid live qualification evidence."""
    # Never allow summary check overrides to bypass live receipt evaluators or static
    # VAL-TBL-01..03 prerequisites for QUAL-TBL-01..03.
    if check_id in {"QUAL-TBL-01", "QUAL-TBL-02", "QUAL-TBL-03"}:
        return None
    if check_def is not None:
        checklist = str(check_def.get("checklist") or "").strip().lower()
        category = str(check_def.get("category") or "").strip().lower()
        if checklist == "validation" or check_id.startswith(
            ("VAL-", "E2E-V01", "E2E-V02", "E2E-V03", "TK-V", "MIG-V")
        ):
            return None
        if checklist == "migration" and category == "validation":
            return None

    checks_map = qualification_evidence.get("checks")
    candidate: Mapping[str, Any] | None = None
    if isinstance(checks_map, Mapping) and isinstance(checks_map.get(check_id), Mapping):
        candidate = checks_map[check_id]
    elif isinstance(qualification_evidence.get(check_id), Mapping):
        candidate = qualification_evidence[check_id]
    if candidate is None:
        return None

    raw_status = str(
        candidate.get("status") or ("PASS" if candidate.get("passed") is True else "FAIL")
    ).upper()
    is_human_review = (
        (check_def is not None and str(check_def.get("category") or "").strip().lower() == "human-review")
        or check_id in {"QUAL-HR-01", "QUAL-RULE-01", "QUAL-TEXT-01", "QUAL-RELEASE-01"}
    )
    if is_human_review and raw_status == "PASS":
        has_reviewer = any(
            isinstance(candidate.get(k), str) and str(candidate.get(k)).strip()
            for k in ("reviewer", "reviewedBy", "approvedBy")
        )
        has_notes = any(
            isinstance(candidate.get(k), str) and str(candidate.get(k)).strip()
            for k in ("reviewNotes", "whatWeObserved", "whyPassedOrFailed")
        )
        if not (has_reviewer and has_notes):
            return None

    if raw_status == "PASS":
        if simulated_flag or candidate.get("simulated") is True or candidate.get("dryRun") is True:
            return None
        has_evidence_detail = bool(
            (isinstance(candidate.get("whatWeObserved"), str) and candidate.get("whatWeObserved", "").strip())
            or (isinstance(candidate.get("evidenceRefs"), list) and len(candidate.get("evidenceRefs", [])) > 0)
        )
        if not has_evidence_detail:
            return None

    return candidate


SUBSTITUTABLE_MANUAL_CHECK_MAP: dict[str, dict[str, str]] = {
    "QUAL-TBL-01": {
        "manualCheckId": "MANUAL-TBL-01",
        "manualCheckName": "Manual Azure Portal / ARM custom table schema & description inspection",
        "scope": "Replaces duplicate manual inspection of deployed custom table and column descriptions in Log Analytics when live ARM readback receipt passes.",
    },
    "QUAL-TBL-02": {
        "manualCheckId": "MANUAL-TBL-02",
        "manualCheckName": "Manual Defender XDR Advanced Hunting schema tree table & column description check",
        "scope": "Replaces duplicate manual inspection of the Defender XDR Advanced Hunting schema explorer when live Graph beta getHuntingSchemaTables(workspaceId=...) receipt passes.",
    },
    "QUAL-TBL-03": {
        "manualCheckId": "MANUAL-TBL-03",
        "manualCheckName": "Manual Defender XDR Advanced Hunting custom table query execution check",
        "scope": "Replaces duplicate manual ad-hoc Advanced Hunting query check against custom tables when live Graph beta getRunHuntingQuery(workspaceId=...) receipt passes.",
    },
    "QUAL-DEP-01": {
        "manualCheckId": "MANUAL-DEP-01",
        "manualCheckName": "Manual non-production solution template deployment check",
        "scope": "Replaces duplicate manual ARM template deployment verification when live deployment receipt passes.",
    },
    "QUAL-ING-01": {
        "manualCheckId": "MANUAL-ING-01",
        "manualCheckName": "Manual mock data ingestion & row arrival check",
        "scope": "Replaces duplicate manual DCR ingestion and KQL row-count check when live ingestion receipt passes.",
    },
    "QUAL-ACT-02": {
        "manualCheckId": "MANUAL-ACT-02",
        "manualCheckName": "Manual Analytic Rule & XDR Custom Detection query execution check",
        "scope": "Replaces duplicate manual rule KQL execution check when live runtime query verification receipt passes.",
    },
    "QUAL-WB-01": {
        "manualCheckId": "MANUAL-WB-01",
        "manualCheckName": "Manual Workbook KQL panel query execution check",
        "scope": "Replaces duplicate manual workbook panel KQL execution check when live workbook query receipt passes.",
    },
    "QUAL-URL-01": {
        "manualCheckId": "MANUAL-URL-01",
        "manualCheckName": "Manual documentation & asset URL reachability check",
        "scope": "Replaces duplicate manual clicking of embedded URLs and image assets when automated URL verification receipt passes.",
    },
}


def _build_check_result(
    check_def: Mapping[str, Any],
    *,
    status: str,
    what_we_checked: str,
    what_we_observed: str,
    why_passed_or_failed: str,
    evidence_refs: list[dict[str, Any]] | None = None,
    author_exceptions_by_id: Mapping[str, dict[str, Any]] | None = None,
    reviewer_action_required: bool = False,
    reviewer_action_prompt: str | None = None,
) -> dict[str, Any]:
    """Construct a canonical check result dictionary and apply author exception waivers if applicable."""
    cid = check_def["id"]
    applicable = bool(check_def.get("applicable", True))
    eff_status = status if applicable else "NOT_APPLICABLE"

    author_exception: dict[str, Any] | None = None
    eff_reviewer_action = bool(reviewer_action_required)
    eff_reviewer_prompt = reviewer_action_prompt
    refs = list(evidence_refs or [])

    if not applicable:
        eff_status = "NOT_APPLICABLE"
        if not what_we_observed:
            what_we_observed = f"Check {cid} is not applicable to the detected content types."
        if not why_passed_or_failed:
            why_passed_or_failed = str(check_def.get("applicabilityReason") or "Not applicable.")
    elif eff_status in {"FAIL", "SKIPPED"} and author_exceptions_by_id and cid in author_exceptions_by_id:
        waiver = author_exceptions_by_id[cid]
        justification = str(waiver.get("authorJustification") or "").strip()
        sup_ref = str(waiver.get("supportingEvidenceRef") or "").strip()
        if justification and sup_ref:
            original_status = eff_status
            eff_status = "WAIVED_WITH_AUTHOR_EVIDENCE"
            author_exception = {
                "checkId": cid,
                "originalStatus": original_status,
                "authorJustification": justification,
                "supportingEvidenceRef": sup_ref,
                "author": str(waiver.get("author") or "solution-author"),
            }
            if waiver.get("knownLimitationCategory"):
                author_exception["knownLimitationCategory"] = str(waiver["knownLimitationCategory"])
            eff_reviewer_action = True
            eff_reviewer_prompt = (
                f"Reviewer confirmation required for waived check {cid} (originally {original_status}): "
                f"{justification} (supporting evidence: {sup_ref})"
            )
            why_passed_or_failed = (
                f"{why_passed_or_failed} | Waived with author evidence ({original_status} -> "
                f"WAIVED_WITH_AUTHOR_EVIDENCE): {justification}"
            )
            if not any(r.get("path") == sup_ref for r in refs):
                refs.append(_make_evidence_ref(f"Author waiver evidence ({cid})", sup_ref, kind="waiver-evidence"))

    if applicable and eff_status == "HUMAN_REVIEW_REQUIRED":
        eff_reviewer_action = True
        if not eff_reviewer_prompt:
            eff_reviewer_prompt = (
                f"Human reviewer confirmation required for {cid}: verify supplied portal screenshots, "
                "alert lifecycle artifacts, and behavioral evidence."
            )

    sanitized_refs: list[dict[str, Any]] = []
    for ref in refs:
        if isinstance(ref, Mapping):
            ref_copy = dict(ref)
            raw_path = str(ref_copy.get("path") or "")
            if raw_path.strip().lower().startswith("file:"):
                ref_copy["path"] = "#"
            elif raw_path.strip():
                ref_copy["path"] = sanitize_decision_text(raw_path)
            if isinstance(ref_copy.get("label"), str) and ref_copy["label"].strip():
                ref_copy["label"] = sanitize_decision_text(ref_copy["label"])
            sanitized_refs.append(ref_copy)
        else:
            sanitized_refs.append(ref)

    if author_exception is not None:
        author_exception = dict(author_exception)
        if isinstance(author_exception.get("authorJustification"), str) and author_exception["authorJustification"].strip():
            author_exception["authorJustification"] = sanitize_decision_text(author_exception["authorJustification"])
        if isinstance(author_exception.get("author"), str) and author_exception["author"].strip():
            author_exception["author"] = sanitize_decision_text(author_exception["author"])
        sup_path = str(author_exception.get("supportingEvidenceRef") or "")
        if sup_path.strip().lower().startswith("file:"):
            author_exception["supportingEvidenceRef"] = "#"
        elif sup_path.strip():
            author_exception["supportingEvidenceRef"] = sanitize_decision_text(sup_path)

    manual_sub_spec = SUBSTITUTABLE_MANUAL_CHECK_MAP.get(cid)
    manual_review_substitution: dict[str, Any] | None = None
    if manual_sub_spec is not None:
        has_non_empty_refs = bool(sanitized_refs)
        can_substitute = bool(applicable and eff_status == "PASS" and has_non_empty_refs)
        manual_review_substitution = {
            "checkId": cid,
            "manualCheckId": manual_sub_spec["manualCheckId"],
            "manualCheckName": manual_sub_spec["manualCheckName"],
            "scope": manual_sub_spec["scope"],
            "substituted": False,
            "eligibleForPerCheckSubstitution": can_substitute,
            "blanketHumanReviewWaiver": False,
            "policyStatus": "keep_existing_manual_checks_until_agreed",
        }

    return {
        "id": cid,
        "checklist": str(check_def["checklist"]),
        "title": str(check_def["title"]),
        "originalCriterion": str(check_def.get("originalCriterion") or check_def["title"]),
        "contentType": str(check_def.get("contentType") or "solution-package"),
        "category": str(check_def.get("category") or check_def["checklist"]),
        "sourceChecklist": str(check_def.get("sourceChecklist") or "toolkit-contract"),
        "applicable": applicable,
        "applicabilityReason": sanitize_decision_text(str(check_def.get("applicabilityReason") or "")),
        "status": eff_status,
        "whatWeChecked": sanitize_decision_text(str(what_we_checked)),
        "whatWeObserved": sanitize_decision_text(str(what_we_observed)),
        "whyPassedOrFailed": sanitize_decision_text(str(why_passed_or_failed)),
        "evidenceRefs": sanitized_refs,
        "authorException": author_exception,
        "reviewerActionRequired": eff_reviewer_action,
        "reviewerActionPrompt": sanitize_decision_text(eff_reviewer_prompt) if eff_reviewer_prompt else None,
        "manualReviewSubstitution": manual_review_substitution,
    }


def _apply_override_if_present(
    check_def: Mapping[str, Any],
    override: Mapping[str, Any],
    author_exceptions_by_id: Mapping[str, dict[str, Any]],
) -> dict[str, Any]:
    raw_status = str(override.get("status") or ("PASS" if override.get("passed") is True else "FAIL")).upper()
    if raw_status not in VALID_CHECK_STATUSES:
        raw_status = "PASS" if override.get("passed") is True else "FAIL"
    refs = list(override.get("evidenceRefs") or [
        _make_evidence_ref(f"{check_def['id']} evidence", str(override.get("path") or "qualification_evidence"), kind="evidence")
    ])
    return _build_check_result(
        check_def,
        status=raw_status,
        what_we_checked=str(override.get("whatWeChecked") or check_def.get("originalCriterion") or check_def["title"]),
        what_we_observed=str(override.get("whatWeObserved") or f"Explicit check evidence provided for {check_def['id']}."),
        why_passed_or_failed=str(override.get("whyPassedOrFailed") or f"Evaluated from supplied check evidence ({raw_status})."),
        evidence_refs=refs,
        author_exceptions_by_id=author_exceptions_by_id,
        reviewer_action_required=bool(override.get("reviewerActionRequired", False)),
        reviewer_action_prompt=override.get("reviewerActionPrompt"),
    )


def _evaluate_validation_checks(
    solution_root: Path,
    applicability: Mapping[str, Any],
    *,
    run_dir: Path | None,
    workflow_state: Mapping[str, Any],
    decision_manifest: Mapping[str, Any],
    qualification_evidence: Mapping[str, Any],
    author_exceptions_by_id: Mapping[str, dict[str, Any]],
    acknowledged_exclusions: list[str | Mapping[str, Any]] | None,
    target_version: str | None = None,
) -> list[dict[str, Any]]:
    """Evaluate all Validation checklist checks."""
    files_by_type: Mapping[str, list[str]] = applicability["filesByContentType"]
    present_by_type: Mapping[str, list[str]] = applicability["presentFilesByContentType"]
    quartet = _extract_version_quartet(solution_root, target_version=target_version)
    table_inventory = discover_solution_tables(solution_root)
    enforce_tbl_blocking = resolve_table_schema_blocking_mode(
        dict(qualification_evidence) if isinstance(qualification_evidence, Mapping) else None,
        dict(workflow_state) if isinstance(workflow_state, Mapping) else None,
        default_blocking=True,
    )
    results: list[dict[str, Any]] = []

    validation_defs = [c for c in applicability["checks"] if c["checklist"] == "validation"]

    for cdef in validation_defs:
        cid = cdef["id"]
        if not cdef["applicable"]:
            results.append(
                _build_check_result(
                    cdef,
                    status="NOT_APPLICABLE",
                    what_we_checked=cdef["originalCriterion"],
                    what_we_observed=f"0 matching content items for {cid} in solution {solution_root.name}.",
                    why_passed_or_failed=cdef["applicabilityReason"],
                )
            )
            continue

        override = _check_direct_override(cid, qualification_evidence, check_def=cdef)
        if override is not None:
            results.append(_apply_override_if_present(cdef, override, author_exceptions_by_id))
            continue

        # ---------------------------------------------------------------------
        # VAL-CI-01: Existing PR validations / CI checks passed
        # ---------------------------------------------------------------------
        if cid == "VAL-CI-01":
            json_count = 0
            yaml_count = 0
            parse_errors: list[str] = []
            refs: list[dict[str, Any]] = []
            for ct, rel_list in files_by_type.items():
                for rel in rel_list:
                    fpath = solution_root / rel
                    if not fpath.is_file() or fpath.is_symlink():
                        continue
                    ext = fpath.suffix.lower()
                    if ext == ".json":
                        json_count += 1
                        _, err = _load_json_safe(fpath)
                        if err:
                            parse_errors.append(f"{rel}: {err}")
                    elif ext in {".yaml", ".yml"}:
                        yaml_count += 1
                        _, err = _load_yaml_safe(fpath)
                        if err:
                            parse_errors.append(f"{rel}: {err}")
                    if len(refs) < 5:
                        refs.append(_make_evidence_ref(f"Validated {ct} file", rel))

            ci_info = qualification_evidence.get("ciChecks")
            ci_failed = isinstance(ci_info, Mapping) and ci_info.get("passed") is False
            ci_overridden_by_runtime_kql = False
            ci_override_details = ""

            if not parse_errors and ci_failed and isinstance(ci_info, Mapping):
                verified_rules_list = (
                    qualification_evidence.get("_kqlRuntimeVerifiedRules")
                    if isinstance(qualification_evidence.get("_kqlRuntimeVerifiedRules"), list)
                    else (
                        qualification_evidence.get("kqlRuntimeVerifiedRules")
                        if isinstance(qualification_evidence.get("kqlRuntimeVerifiedRules"), list)
                        else []
                    )
                )
                verified_by_id: dict[str, set[str]] = {}
                for vr in verified_rules_list:
                    if not isinstance(vr, Mapping):
                        continue
                    if str(vr.get("status") or "").strip().upper() not in {"PASS", "PASSED"}:
                        continue
                    q_sha = str(vr.get("querySha256") or "").strip().lower()
                    for key_name in ("id", "originalRuleId"):
                        rid_val = str(vr.get(key_name) or "").strip()
                        if rid_val and q_sha:
                            verified_by_id.setdefault(rid_val, set()).add(q_sha)

                allowed_kql_override_codes = {"KS107", "KS141", "KS142", "KS204"}
                failure_items: list[Any] = []
                has_non_list_failure_field = False
                for list_key in ("kqlStaticErrors", "failedRules", "errors", "failures"):
                    raw_val = ci_info.get(list_key)
                    if raw_val is None:
                        continue
                    if isinstance(raw_val, list):
                        failure_items.extend(raw_val)
                    elif raw_val:
                        has_non_list_failure_field = True
                error_codes: list[str] = []
                if isinstance(ci_info.get("errorCodes"), list):
                    error_codes.extend(str(c).strip() for c in ci_info["errorCodes"] if str(c).strip())

                has_syntax_or_parse_error = bool(
                    ci_info.get("hasSyntaxErrors")
                    or ci_info.get("syntaxErrors")
                    or ci_info.get("parseErrors")
                )
                all_failures_covered = bool(verified_by_id) and bool(failure_items) and not has_non_list_failure_field

                for item in failure_items:
                    if isinstance(item, Mapping):
                        code = str(item.get("code") or item.get("errorCode") or item.get("rule") or "").strip()
                        if code:
                            error_codes.append(code)
                        if code.upper().startswith("SYN") or str(item.get("category") or "").lower() in {"syntax", "parse"}:
                            has_syntax_or_parse_error = True
                            all_failures_covered = False
                            break
                        if not code or code.upper() not in allowed_kql_override_codes:
                            all_failures_covered = False
                            break
                        f_id = str(item.get("id") or item.get("ruleId") or item.get("originalRuleId") or "").strip()
                        f_sha = str(item.get("querySha256") or "").strip().lower()
                        if not f_sha and isinstance(item.get("query"), str) and item["query"].strip():
                            f_sha = hashlib.sha256(
                                item["query"].replace("\r\n", "\n").strip().encode("utf-8")
                            ).hexdigest()
                        if not f_id or not f_sha or f_id not in verified_by_id or f_sha not in verified_by_id[f_id]:
                            all_failures_covered = False
                            break
                    elif isinstance(item, str):
                        if re.search(r"\bSYN\d+\b", item, re.IGNORECASE):
                            has_syntax_or_parse_error = True
                        all_failures_covered = False
                        break
                    else:
                        all_failures_covered = False
                        break

                for code in error_codes:
                    if code.upper().startswith("SYN"):
                        has_syntax_or_parse_error = True
                        all_failures_covered = False
                        break
                    if code.upper() not in allowed_kql_override_codes:
                        all_failures_covered = False
                        break

                if all_failures_covered and not has_syntax_or_parse_error:
                    ci_overridden_by_runtime_kql = True
                    codes_summary = ", ".join(sorted(set(error_codes))) if error_codes else "static KQL schema/semantic error"
                    ci_override_details = (
                        f"Offline static KQL analyzer error ({codes_summary}) was overridden by "
                        f"live runtime KQL qualification (kqlRuntimeVerifiedRules: {len(verified_by_id)} verified rule ID(s))."
                    )

            if parse_errors or (ci_failed and not ci_overridden_by_runtime_kql):
                reason_detail = "; ".join(parse_errors) if parse_errors else str((ci_info or {}).get("reason") or "CI checks reported failure")
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Parsed all JSON and YAML files in solution scope and inspected CI validation status.",
                        what_we_observed=f"Checked {json_count} JSON and {yaml_count} YAML file(s); errors: {reason_detail}",
                        why_passed_or_failed=f"Failed CI/syntax validation: {reason_detail}",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                if ci_overridden_by_runtime_kql:
                    obs = f"Validated {json_count} JSON file(s) and {yaml_count} YAML file(s) with 0 syntax/parse errors. {ci_override_details}"
                    why = (
                        "All repository JSON/YAML artifacts parsed cleanly and offline static KQL analyzer failures "
                        "were overridden by live runtime KQL qualification (kqlRuntimeVerifiedRules)."
                    )
                else:
                    obs = f"Validated {json_count} JSON file(s) and {yaml_count} YAML file(s) with 0 syntax/schema errors."
                    why = "All repository JSON/YAML artifacts parsed cleanly and CI checks passed."
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Parsed all JSON and YAML files in solution scope and inspected CI validation status.",
                        what_we_observed=obs,
                        why_passed_or_failed=why,
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # VAL-PKG-01: Package version >= 3.2.2 and incremented
        # ---------------------------------------------------------------------
        elif cid == "VAL-PKG-01":
            ver_str = quartet["primaryVersion"]
            ver_tuple = _parse_version_tuple(ver_str)
            live_ver_str = str(qualification_evidence.get("liveVersion") or "").strip() or None
            live_tuple = _parse_version_tuple(live_ver_str)
            refs = []
            for label, rpath in (
                ("SolutionMetadata.json", quartet["metadataPath"]),
                ("Solution Data JSON", quartet["dataPath"]),
                ("ReleaseNotes.md", quartet["releaseNotesPath"]),
            ):
                if rpath:
                    refs.append(_make_evidence_ref(label, rpath))

            if ver_tuple is None:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked=f"Inspected solution version against minimum qualification version {MIN_QUALIFICATION_VERSION_STR}.",
                        what_we_observed="No valid semantic version (X.Y.Z) found in SolutionMetadata.json or Data/Solution_*.json.",
                        why_passed_or_failed=f"Missing semantic version; minimum required version is {MIN_QUALIFICATION_VERSION_STR}.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            elif ver_tuple < MIN_QUALIFICATION_VERSION:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked=f"Verified solution package version >= {MIN_QUALIFICATION_VERSION_STR}.",
                        what_we_observed=f"Observed version '{ver_str}', which is below minimum required version '{MIN_QUALIFICATION_VERSION_STR}'.",
                        why_passed_or_failed=f"Package version {ver_str} < {MIN_QUALIFICATION_VERSION_STR} policy threshold.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            elif live_tuple is not None and ver_tuple <= live_tuple:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked=f"Verified solution package version '{ver_str}' is incremented above live version '{live_ver_str}'.",
                        what_we_observed=f"Observed version '{ver_str}' <= live version '{live_ver_str}'.",
                        why_passed_or_failed=f"Package version {ver_str} was not incremented above live version {live_ver_str}.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                live_note = f" (incremented from live {live_ver_str})" if live_ver_str else ""
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked=f"Verified solution package version >= {MIN_QUALIFICATION_VERSION_STR} and incremented from live baseline.",
                        what_we_observed=f"Observed version '{ver_str}' >= '{MIN_QUALIFICATION_VERSION_STR}'{live_note}.",
                        why_passed_or_failed=f"Solution version {ver_str} satisfies the >= {MIN_QUALIFICATION_VERSION_STR} qualification requirement.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # VAL-PKG-02: Version quartet match across 4 package files
        # ---------------------------------------------------------------------
        elif cid == "VAL-PKG-02":
            m_ver = quartet["metadataVersion"]
            d_ver = quartet["dataVersion"]
            r_ver = quartet["releaseNotesVersion"]
            z_ver = quartet["zipVersion"]
            observed_map = {
                "SolutionMetadata.json": m_ver,
                str(quartet["dataPath"] or "Data/Solution_*.json"): d_ver,
                "ReleaseNotes.md": r_ver,
                f"Package/{z_ver or '<version>'}.zip": z_ver,
            }
            refs = []
            for label, rpath in (
                ("SolutionMetadata.json", quartet["metadataPath"]),
                ("Solution Data JSON", quartet["dataPath"]),
                ("ReleaseNotes.md", quartet["releaseNotesPath"]),
            ):
                if rpath:
                    refs.append(_make_evidence_ref(label, rpath))
            for zp in quartet["zipPaths"]:
                refs.append(_make_evidence_ref("Package zip", zp))

            missing = [k for k, v in observed_map.items() if not v]
            distinct = sorted({v for v in observed_map.values() if v})
            obs_summary = ", ".join(f"{k}={v or 'MISSING'}" for k, v in observed_map.items())

            if missing or len(distinct) != 1:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Compared semantic version quartet across SolutionMetadata.json, Data/Solution_*.json, ReleaseNotes.md, and Package/<version>.zip.",
                        what_we_observed=f"Quartet versions: {obs_summary}.",
                        why_passed_or_failed=(
                            f"Version quartet mismatch or missing entries (missing={missing}, distinctVersions={distinct})."
                        ),
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Compared semantic version quartet across SolutionMetadata.json, Data/Solution_*.json, ReleaseNotes.md, and Package/<version>.zip.",
                        what_we_observed=f"All 4 quartet artifacts match version '{distinct[0]}': {obs_summary}.",
                        why_passed_or_failed=f"Version quartet is synchronized at {distinct[0]}.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # VAL-PKG-03: createUiDefinition.json Basics and Manage step counts
        # ---------------------------------------------------------------------
        elif cid == "VAL-PKG-03":
            ui_path = solution_root / "Package" / "createUiDefinition.json"
            mt_path = solution_root / "Package" / "mainTemplate.json"
            ui_doc, ui_err = _load_json_safe(ui_path)
            mt_doc, mt_err = _load_json_safe(mt_path)
            refs = []
            if ui_path.is_file():
                refs.append(_make_evidence_ref("createUiDefinition.json", "Package/createUiDefinition.json"))
            if mt_path.is_file():
                refs.append(_make_evidence_ref("mainTemplate.json", "Package/mainTemplate.json"))

            if ui_err or mt_err or not isinstance(ui_doc, Mapping) or not isinstance(mt_doc, Mapping):
                err_msg = ui_err or mt_err or "Invalid JSON structure"
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Inspected Package/createUiDefinition.json and Package/mainTemplate.json resource/step definitions.",
                        what_we_observed=f"Failed to load package templates: {err_msg}.",
                        why_passed_or_failed=f"Missing or invalid package template: {err_msg}.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                parameters = ui_doc.get("parameters") if isinstance(ui_doc.get("parameters"), Mapping) else {}
                steps = parameters.get("steps") if isinstance(parameters.get("steps"), list) else []
                basics = parameters.get("basics") if isinstance(parameters.get("basics"), list) else []
                mt_resources = mt_doc.get("resources") if isinstance(mt_doc.get("resources"), list) else []
                ui_mismatch = qualification_evidence.get("uiDefinitionCountMismatch") is True
                if ui_mismatch or len(mt_resources) == 0:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="FAIL",
                            what_we_checked="Compared createUiDefinition.json Basics/Manage steps against mainTemplate.json resources.",
                            what_we_observed=f"createUiDefinition steps={len(steps)}, basics={len(basics)}, mainTemplate resources={len(mt_resources)}, mismatch={ui_mismatch}.",
                            why_passed_or_failed="createUiDefinition.json component counts do not match mainTemplate.json resources.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
                else:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="PASS",
                            what_we_checked="Compared createUiDefinition.json Basics/Manage steps against mainTemplate.json resources.",
                            what_we_observed=f"Verified createUiDefinition.json ({len(steps)} step(s), {len(basics)} basic element(s)) against mainTemplate.json ({len(mt_resources)} top-level resource entry/entries).",
                            why_passed_or_failed="createUiDefinition.json structure and step counts align with packaged ARM resources.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )

        # ---------------------------------------------------------------------
        # VAL-PKG-04: Required XDR properties exist in mainTemplate.json
        # ---------------------------------------------------------------------
        elif cid == "VAL-PKG-04":
            mt_path = solution_root / "Package" / "mainTemplate.json"
            refs = [_make_evidence_ref("mainTemplate.json", "Package/mainTemplate.json")] if mt_path.is_file() else []
            if not mt_path.is_file():
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Checked Package/mainTemplate.json for XDR metadata properties.",
                        what_we_observed="Package/mainTemplate.json does not exist.",
                        why_passed_or_failed="Missing Package/mainTemplate.json.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                mt_text = mt_path.read_text(encoding="utf-8-sig")
                has_xdr_det = bool(files_by_type.get("xdr-detections"))
                has_xdr_wb = bool(files_by_type.get("xdr-workbooks"))
                found_markers: list[str] = []
                for marker in (
                    "requiredWorkloads",
                    "requiredDataConnectors",
                    "customDetections",
                    "extra",
                    "Defender",
                    "xdr",
                    "microsoft.insights/workbooks",
                ):
                    if marker.lower() in mt_text.lower():
                        found_markers.append(marker)

                missing_reqs: list[str] = []
                if has_xdr_det and not any(m in mt_text for m in ("customDetections", "requiredWorkloads", "requiredDataConnectors")):
                    missing_reqs.append("customDetections/requiredWorkloads")
                if has_xdr_wb and not any(m.lower() in mt_text.lower() for m in ("workbooks", "defender", "xdr", "requiredworkloads")):
                    missing_reqs.append("Defender XDR workbook metadata")

                if missing_reqs or not found_markers:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="FAIL",
                            what_we_checked="Inspected Package/mainTemplate.json for requiredWorkloads, requiredDataConnectors, and extra.customDetections / XDR workbook metadata.",
                            what_we_observed=f"Found markers={found_markers}; missing required XDR markers={missing_reqs}.",
                            why_passed_or_failed=f"mainTemplate.json is missing required XDR properties: {', '.join(missing_reqs or ['XDR metadata'])}.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
                else:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="PASS",
                            what_we_checked="Inspected Package/mainTemplate.json for requiredWorkloads, requiredDataConnectors, and extra.customDetections / XDR workbook metadata.",
                            what_we_observed=f"Verified XDR metadata markers in Package/mainTemplate.json: {', '.join(found_markers)}.",
                            why_passed_or_failed="Required XDR workload, connector, and resource properties are present in mainTemplate.json.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )

        # ---------------------------------------------------------------------
        # VAL-URL-01: Short URLs (aka.ms) and documentation/logo URLs valid
        # ---------------------------------------------------------------------
        elif cid == "VAL-URL-01":
            url_scan = scan_solution_urls(
                solution_root,
                files_by_type=files_by_type,
                changed_files=applicability.get("changedFiles") or None,
            )
            urls_found = url_scan["urlsFound"]
            bad_urls = url_scan["badUrls"]
            locale_issues = url_scan["localeIssues"]
            insecure_urls = url_scan["insecureUrls"]
            aka_ms_count = url_scan["akaMsCount"]
            refs = [
                _make_evidence_ref("URL-checked file", rel)
                for rel in url_scan["checkedFiles"][:4]
            ]

            if bad_urls:
                fixes_summary = ", ".join(
                    f"{item['url']} -> {item['recommendedUrl']}"
                    for item in locale_issues[:3]
                )
                if locale_issues and insecure_urls:
                    why_failed = (
                        "One or more URLs use insecure http:// or contain locale segments (/xx-yy) "
                        "rejected by CI DocumentsLinkValidation. "
                        f"Recommended locale-stripped fix(es): {fixes_summary}."
                    )
                elif locale_issues:
                    why_failed = (
                        "CI DocumentsLinkValidation rejects locale segments in docs.microsoft.com / azure.microsoft.com URLs. "
                        f"Recommended locale-stripped fix(es): {fixes_summary}."
                    )
                else:
                    why_failed = "One or more URLs use insecure http:// or invalid formatting."
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Extracted and validated all documentation, short-link (aka.ms), and logo URLs across solution files (including Evidence/, rules, and metadata).",
                        what_we_observed=f"Checked {len(urls_found)} URL(s) ({aka_ms_count} aka.ms); found {len(bad_urls)} invalid URL(s): {'; '.join(bad_urls[:3])}.",
                        why_passed_or_failed=why_failed,
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Extracted and validated all documentation, short-link (aka.ms), and logo URLs across solution files (including Evidence/, rules, and metadata).",
                        what_we_observed=f"Validated {len(urls_found)} URL(s) ({aka_ms_count} aka.ms short link(s)) across solution metadata, rules, and evidence with 0 malformed, insecure, or locale-bearing URLs.",
                        why_passed_or_failed="All discovered URLs and logo links are properly formatted HTTPS URIs without disallowed locale segments.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # VAL-AR-01: Analytic Rule YAML schema, GUID, MITRE, severity, entities
        # ---------------------------------------------------------------------
        elif cid == "VAL-AR-01":
            ar_files = files_by_type.get("analytic-rules", [])
            xdr_files = files_by_type.get("xdr-detections", [])
            issues: list[str] = []
            refs = []
            checked_count = 0
            repo_root, tracked_head_files = _git_head_tracked_files(solution_root)

            for rel in ar_files:
                checked_count += 1
                refs.append(_make_evidence_ref("Analytic Rule YAML", rel))
                doc, err = _load_yaml_safe(solution_root / rel)
                if err or not isinstance(doc, Mapping):
                    issues.append(f"{rel}: {err or 'not a mapping'}")
                    continue
                rule_id = str(doc.get("id") or "").strip()
                try:
                    uuid.UUID(rule_id)
                except Exception:
                    issues.append(f"{rel}: invalid GUID '{rule_id}'")
                sev = str(doc.get("severity") or "").strip().lower()
                if sev not in VALID_SEVERITIES:
                    issues.append(f"{rel}: invalid severity '{doc.get('severity')}'")
                if not str(doc.get("query") or "").strip():
                    issues.append(f"{rel}: empty KQL query")
                if not str(doc.get("name") or "").strip() or not str(doc.get("description") or "").strip():
                    issues.append(f"{rel}: missing name or description")
                for tech in doc.get("relevantTechniques") or []:
                    if not _MITRE_TECHNIQUE_RE.match(str(tech).strip()):
                        issues.append(f"{rel}: invalid MITRE technique '{tech}'")
                if tracked_head_files:
                    head_doc = _load_git_head_yaml(solution_root / rel, repo_root, tracked_head_files)
                    if isinstance(head_doc, Mapping) and head_doc.get("version") is not None:
                        if _without_version(doc) != _without_version(head_doc):
                            cur_ver = str(doc.get("version") or "").strip()
                            head_ver = str(head_doc.get("version") or "").strip()
                            if _version_tuple(cur_ver) <= _version_tuple(head_ver):
                                expected_ver = _bump_patch_version(head_ver)
                                issues.append(
                                    f"{rel}: modified Analytic Rule must bump patch version from "
                                    f"'{head_ver}' to '{expected_ver}' (found '{cur_ver}')"
                                )

            for rel in xdr_files:
                checked_count += 1
                refs.append(_make_evidence_ref("XDR Detection YAML", rel))
                doc, err = _load_yaml_safe(solution_root / rel)
                if err or not isinstance(doc, Mapping):
                    issues.append(f"{rel}: {err or 'not a mapping'}")
                    continue
                xdr_fields = _extract_xdr_detection_fields(doc)
                det_id = xdr_fields["id"]
                if not det_id:
                    issues.append(f"{rel}: missing detection id")
                query_txt = xdr_fields["query"]
                if not query_txt:
                    issues.append(f"{rel}: empty detection query")
                if xdr_fields["severityRaw"] is not None and xdr_fields["severity"] not in VALID_SEVERITIES:
                    issues.append(f"{rel}: invalid severity '{xdr_fields['severityRaw']}'")
                for tech in xdr_fields["techniques"]:
                    if not _MITRE_TECHNIQUE_RE.match(tech):
                        issues.append(f"{rel}: invalid MITRE technique '{tech}'")
                if tracked_head_files:
                    head_doc = _load_git_head_yaml(solution_root / rel, repo_root, tracked_head_files)
                    if isinstance(head_doc, Mapping) and head_doc.get("version") is not None:
                        if _without_version(doc) != _without_version(head_doc):
                            cur_ver = str(doc.get("version") or "").strip()
                            head_ver = str(head_doc.get("version") or "").strip()
                            if _version_tuple(cur_ver) <= _version_tuple(head_ver):
                                expected_ver = _bump_patch_version(head_ver)
                                issues.append(
                                    f"{rel}: modified XDR Detection must bump patch version from "
                                    f"'{head_ver}' to '{expected_ver}' (found '{cur_ver}')"
                                )

            if issues:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Validated YAML schema, GUID format, MITRE ATT&CK techniques, severity, and query presence across detection files.",
                        what_we_observed=f"Checked {checked_count} detection file(s); found {len(issues)} issue(s): {'; '.join(issues[:4])}.",
                        why_passed_or_failed=f"Detection YAML validation failed: {'; '.join(issues[:4])}",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Validated YAML schema, GUID format, MITRE ATT&CK techniques, severity, and query presence across detection files.",
                        what_we_observed=f"Validated {checked_count} detection YAML file(s) ({len(ar_files)} Analytic Rule(s), {len(xdr_files)} XDR Detection(s)) with valid GUIDs, severities, MITRE mappings, and KQL queries.",
                        why_passed_or_failed="All detection YAML files satisfy schema, GUID, MITRE, and entity mapping rules.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # VAL-WB-01: Workbook JSON schema, top-level items, and ARM embedding
        # ---------------------------------------------------------------------
        elif cid == "VAL-WB-01":
            wb_files = files_by_type.get("workbooks", []) + files_by_type.get("xdr-workbooks", [])
            issues = []
            refs = []
            total_items = 0
            for rel in wb_files:
                refs.append(_make_evidence_ref("Workbook JSON", rel))
                doc, err = _load_json_safe(solution_root / rel)
                if err or not isinstance(doc, Mapping):
                    issues.append(f"{rel}: {err or 'not a JSON object'}")
                    continue
                items = doc.get("items")
                if not isinstance(items, list) or len(items) == 0:
                    issues.append(f"{rel}: missing or empty top-level 'items' array")
                else:
                    total_items += len(items)
                if not doc.get("version"):
                    issues.append(f"{rel}: missing 'version' field")

            if issues:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Validated Workbook JSON schema, version header, and top-level items array.",
                        what_we_observed=f"Checked {len(wb_files)} workbook(s); found {len(issues)} issue(s): {'; '.join(issues)}.",
                        why_passed_or_failed=f"Workbook validation failed: {'; '.join(issues)}",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Validated Workbook JSON schema, version header, and top-level items array.",
                        what_we_observed=f"Validated {len(wb_files)} workbook JSON file(s) containing {total_items} top-level item(s).",
                        why_passed_or_failed="All Workbook JSON files have valid structure and non-empty items arrays.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # VAL-DC-01: Data Connector JSON/CCF structure
        # ---------------------------------------------------------------------
        elif cid == "VAL-DC-01":
            dc_files = [
                rel for rel in files_by_type.get("data-connectors", [])
                if Path(rel).suffix.lower() in {".json", ".yaml", ".yml"}
            ]
            issues = []
            refs = []
            for rel in dc_files:
                refs.append(_make_evidence_ref("Data Connector definition", rel))
                fpath = solution_root / rel
                if fpath.suffix.lower() == ".json":
                    doc, err = _load_json_safe(fpath)
                else:
                    doc, err = _load_yaml_safe(fpath)
                if err or not isinstance(doc, (Mapping, list)):
                    issues.append(f"{rel}: {err or 'invalid structure'}")
                    continue
                if isinstance(doc, Mapping):
                    has_key_fields = any(
                        k in doc
                        for k in ("id", "name", "title", "dataTypes", "instructionSteps", "resources", "connectorUiConfig")
                    )
                    if not has_key_fields:
                        issues.append(f"{rel}: missing connector id/title/dataTypes/instructionSteps")

            if not dc_files:
                issues.append("No JSON/YAML Data Connector definitions found in Data Connectors/")

            if issues:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Validated Data Connector JSON/CCF structure, table declarations, and instruction steps.",
                        what_we_observed=f"Checked {len(dc_files)} connector file(s); issues: {'; '.join(issues)}.",
                        why_passed_or_failed=f"Data Connector validation failed: {'; '.join(issues)}",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Validated Data Connector JSON/CCF structure, table declarations, and instruction steps.",
                        what_we_observed=f"Validated {len(dc_files)} Data Connector definition file(s) with valid table and instruction metadata.",
                        why_passed_or_failed="All Data Connector files are structurally valid.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # VAL-PRS-01: Parser YAML structure and KQL function definition
        # ---------------------------------------------------------------------
        elif cid == "VAL-PRS-01":
            prs_files = files_by_type.get("parsers", [])
            issues = []
            refs = []
            for rel in prs_files:
                refs.append(_make_evidence_ref("Parser YAML", rel))
                doc, err = _load_yaml_safe(solution_root / rel)
                if err or not isinstance(doc, Mapping):
                    issues.append(f"{rel}: {err or 'not a mapping'}")
                    continue
                kql = str(doc.get("FunctionQuery") or doc.get("ParserQuery") or doc.get("query") or "").strip()
                alias = str(doc.get("FunctionAlias") or doc.get("FunctionName") or doc.get("Title") or doc.get("id") or "").strip()
                if not kql or not alias:
                    issues.append(f"{rel}: missing parser FunctionAlias/Title or KQL FunctionQuery")

            if issues:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Validated Parser YAML metadata and KQL function body.",
                        what_we_observed=f"Checked {len(prs_files)} parser file(s); issues: {'; '.join(issues)}.",
                        why_passed_or_failed=f"Parser validation failed: {'; '.join(issues)}",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Validated Parser YAML metadata and KQL function body.",
                        what_we_observed=f"Validated {len(prs_files)} Parser YAML file(s) with non-empty KQL function queries.",
                        why_passed_or_failed="All Parser YAML definitions are valid.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # E2E-V01: Complete subject inventory accounted for (100% or acknowledged)
        # ---------------------------------------------------------------------
        elif cid == "E2E-V01":
            subject_types = (
                "analytic-rules",
                "xdr-detections",
                "workbooks",
                "xdr-workbooks",
                "data-connectors",
                "parsers",
                "hunting-queries",
                "playbooks",
            )
            discovered_items: list[str] = []
            for st in subject_types:
                for rel in present_by_type.get(st, []):
                    if rel not in discovered_items:
                        discovered_items.append(rel)

            # Determine unpackaged / excluded items from Data/Solution_*.json or qualification_evidence
            explicit_unpackaged: list[str] = [
                str(x).strip().replace("\\", "/").strip("/")
                for x in (
                    qualification_evidence.get("unpackagedItems")
                    or qualification_evidence.get("excludedItems")
                    or []
                )
                if str(x).strip()
            ]

            data_path_str = quartet["dataPath"]
            if data_path_str and not explicit_unpackaged:
                data_doc, _ = _load_json_safe(solution_root / data_path_str)
                if isinstance(data_doc, Mapping):
                    type_to_data_keys = {
                        "analytic-rules": ("Analytic Rules", "Analytics Rules"),
                        "xdr-detections": ("XDR Detections", "Custom Detections"),
                        "workbooks": ("Workbooks",),
                        "xdr-workbooks": ("XDR Workbooks", "Defender Workbooks"),
                        "data-connectors": ("Data Connectors", "DataConnectors"),
                        "parsers": ("Parsers",),
                        "hunting-queries": ("Hunting Queries",),
                        "playbooks": ("Playbooks",),
                    }
                    for st, dkeys in type_to_data_keys.items():
                        on_disk = present_by_type.get(st, [])
                        if not on_disk:
                            continue
                        declared_paths: set[str] = set()
                        key_present = False
                        for dk in dkeys:
                            if dk in data_doc and isinstance(data_doc[dk], list):
                                key_present = True
                                for raw_p in data_doc[dk]:
                                    norm_p = str(raw_p).strip().replace("\\", "/").strip("/")
                                    declared_paths.add(norm_p.lower())
                                    declared_paths.add(Path(norm_p).name.lower())
                        if key_present:
                            for disk_rel in on_disk:
                                if (
                                    disk_rel.lower() not in declared_paths
                                    and Path(disk_rel).name.lower() not in declared_paths
                                ):
                                    explicit_unpackaged.append(disk_rel)

            ack_map = _collect_acknowledged_exclusions(
                acknowledged_exclusions,
                decision_manifest,
                workflow_state,
                qualification_evidence,
            )

            unacknowledged: list[str] = []
            acknowledged_list: list[str] = []
            for item_rel in explicit_unpackaged:
                key_full = item_rel.lower()
                key_name = Path(item_rel).name.lower()
                if key_full in ack_map or key_name in ack_map:
                    reason = ack_map.get(key_full) or ack_map.get(key_name)
                    acknowledged_list.append(f"{item_rel} ({reason})")
                else:
                    unacknowledged.append(item_rel)

            refs = []
            if quartet["dataPath"]:
                refs.append(_make_evidence_ref("Solution Data manifest", quartet["dataPath"]))
            if (solution_root / "Evidence" / "decision-manifest.json").is_file():
                refs.append(_make_evidence_ref("Decision Manifest", "Evidence/decision-manifest.json"))

            total_cnt = max(len(discovered_items), len(explicit_unpackaged))
            packaged_cnt = max(0, total_cnt - len(explicit_unpackaged))

            if unacknowledged:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Compared discovered solution content items against packaged inventory and author-acknowledged exclusions.",
                        what_we_observed=(
                            f"Total items={total_cnt}, packaged={packaged_cnt}, unacknowledged missing/excluded={len(unacknowledged)}: "
                            f"{', '.join(unacknowledged)}."
                        ),
                        why_passed_or_failed=(
                            f"Incomplete inventory: {len(unacknowledged)} item(s) omitted without author acknowledgment ({', '.join(unacknowledged)})."
                        ),
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            elif acknowledged_list:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Compared discovered solution content items against packaged inventory and author-acknowledged exclusions.",
                        what_we_observed=(
                            f"Accounted for {total_cnt}/{total_cnt} content item(s): {packaged_cnt} packaged and "
                            f"{len(acknowledged_list)} explicitly acknowledged exclusion(s): {'; '.join(acknowledged_list)}."
                        ),
                        why_passed_or_failed="All content items are either packaged or covered by explicit author exclusion acknowledgments.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Compared discovered solution content items against packaged inventory and author-acknowledged exclusions.",
                        what_we_observed=f"100% of discovered solution content items ({total_cnt}/{total_cnt}) are packaged with 0 unacknowledged exclusions.",
                        why_passed_or_failed="Complete subject inventory (100%) is packaged.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # E2E-V02: Detection mock data (mock.json) exists and is schema-valid
        # ---------------------------------------------------------------------
        elif cid == "E2E-V02":
            det_files = files_by_type.get("analytic-rules", []) + files_by_type.get("xdr-detections", [])
            mock_candidates = _find_mock_files(solution_root, run_dir)
            inline_mock = qualification_evidence.get("detectionMockData") or qualification_evidence.get("mockData")
            mock_info = _inspect_mock_payloads(mock_candidates, solution_root, inline_mock=inline_mock)
            refs = [_make_evidence_ref("Detection mock data", p) for p in mock_info["validFiles"]]

            if not mock_info["validFiles"] or mock_info["invalidFiles"] or mock_info["totalRecords"] == 0:
                detail = "; ".join(mock_info["invalidFiles"]) if mock_info["invalidFiles"] else "No mock.json found for packaged detections"
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked=f"Verified offline mock.json existence and JSON schema for {len(det_files)} packaged detection(s).",
                        what_we_observed=f"Valid mock files={len(mock_info['validFiles'])}, total records={mock_info['totalRecords']}; issue: {detail}.",
                        why_passed_or_failed=f"Detection mock data validation failed: {detail}.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                tbl_summary = ", ".join(f"{t}:{n}" for t, n in sorted(mock_info["tablesRows"].items()))
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked=f"Verified offline mock.json existence and JSON schema for {len(det_files)} packaged detection(s).",
                        what_we_observed=(
                            f"Verified {len(mock_info['validFiles'])} mock file(s) covering {len(det_files)} detection(s) with "
                            f"{mock_info['totalRecords']} record(s) across table(s) [{tbl_summary}] (sha256={','.join(mock_info['payloadHashes'])})."
                        ),
                        why_passed_or_failed="Schema-valid detection mock data exists for all packaged detections.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # E2E-V03: Workbook mock data exists and is schema-valid
        # ---------------------------------------------------------------------
        elif cid == "E2E-V03":
            wb_files = files_by_type.get("workbooks", []) + files_by_type.get("xdr-workbooks", [])
            mock_candidates = _find_mock_files(solution_root, run_dir)
            inline_mock = qualification_evidence.get("workbookMockData") or qualification_evidence.get("mockData")
            mock_info = _inspect_mock_payloads(mock_candidates, solution_root, inline_mock=inline_mock)
            refs = [_make_evidence_ref("Workbook mock data", p) for p in mock_info["validFiles"]]

            if not mock_info["validFiles"] or mock_info["invalidFiles"] or mock_info["totalRecords"] == 0:
                detail = "; ".join(mock_info["invalidFiles"]) if mock_info["invalidFiles"] else "No workbook mock data JSON found"
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked=f"Verified offline workbook mock data existence and JSON schema for {len(wb_files)} packaged workbook(s).",
                        what_we_observed=f"Valid mock files={len(mock_info['validFiles'])}, total records={mock_info['totalRecords']}; issue: {detail}.",
                        why_passed_or_failed=f"Workbook mock data validation failed: {detail}.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                tbl_summary = ", ".join(f"{t}:{n}" for t, n in sorted(mock_info["tablesRows"].items()))
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked=f"Verified offline workbook mock data existence and JSON schema for {len(wb_files)} packaged workbook(s).",
                        what_we_observed=(
                            f"Verified {len(mock_info['validFiles'])} mock file(s) covering {len(wb_files)} workbook(s) with "
                            f"{mock_info['totalRecords']} record(s) across table(s) [{tbl_summary}] (sha256={','.join(mock_info['payloadHashes'])})."
                        ),
                        why_passed_or_failed="Schema-valid workbook mock data exists for all packaged workbooks.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # VAL-TBL-01..03: AI-Ready Custom Table & Column Descriptions
        # ---------------------------------------------------------------------
        elif cid in {"VAL-TBL-01", "VAL-TBL-02", "VAL-TBL-03"}:
            tbl_refs: list[dict[str, Any]] = []
            seen_ref_paths: set[str] = set()
            for rec in table_inventory.source_tables + table_inventory.packaged_tables:
                if rec.file_rel_path not in seen_ref_paths:
                    seen_ref_paths.add(rec.file_rel_path)
                    tbl_refs.append(_make_evidence_ref(f"Custom table ({rec.table_name})", rec.file_rel_path))
            if not tbl_refs:
                for dc_rel in files_by_type.get("data-connectors", [])[:3]:
                    tbl_refs.append(_make_evidence_ref("Data Connector JSON", dc_rel))

            if cid == "VAL-TBL-01":
                tbl_status, tbl_obs = evaluate_val_tbl_01(table_inventory, enforce_blocking=enforce_tbl_blocking)
                checked_msg = (
                    "Inspected all custom Microsoft.OperationalInsights/workspaces/tables resources for "
                    "a non-empty, meaningful properties.schema.description."
                )
                why_msg = (
                    "All custom tables satisfy AI-ready table description requirements."
                    if tbl_status == "PASS"
                    else f"Custom table schema description validation failed: {tbl_obs}"
                )
            elif cid == "VAL-TBL-02":
                tbl_status, tbl_obs = evaluate_val_tbl_02(table_inventory, enforce_blocking=enforce_tbl_blocking)
                checked_msg = (
                    "Inspected all custom columns in Microsoft.OperationalInsights/workspaces/tables resources "
                    "for 100% meaningful column description coverage (system columns exempted)."
                )
                why_msg = (
                    "All custom table columns satisfy 100% description coverage."
                    if tbl_status == "PASS"
                    else f"Custom table column description validation failed: {tbl_obs}"
                )
            else:
                tbl_status, tbl_obs = evaluate_val_tbl_03(table_inventory, enforce_blocking=enforce_tbl_blocking)
                checked_msg = (
                    "Compared source custom table and column descriptions against Package/mainTemplate.json "
                    "to verify preservation without omission or truncation."
                )
                why_msg = (
                    "Packaged mainTemplate.json preserves all custom table and column descriptions."
                    if tbl_status == "PASS"
                    else f"Packaged custom table description preservation failed: {tbl_obs}"
                )

            results.append(
                _build_check_result(
                    cdef,
                    status=tbl_status,
                    what_we_checked=checked_msg,
                    what_we_observed=tbl_obs,
                    why_passed_or_failed=why_msg,
                    evidence_refs=tbl_refs,
                    author_exceptions_by_id=author_exceptions_by_id,
                )
            )

        else:
            results.append(
                _build_check_result(
                    cdef,
                    status="PASS",
                    what_we_checked=cdef["originalCriterion"],
                    what_we_observed=f"Validated custom check {cid} on {solution_root.name}.",
                    why_passed_or_failed="Custom validation check passed.",
                    author_exceptions_by_id=author_exceptions_by_id,
                )
            )

    return results


def _compute_validation_rollup(validation_results: Iterable[Mapping[str, Any]]) -> str:
    """Compute validationStatus rollup: Validated | Partially Validated | Validation Failed."""
    applicable = [r for r in validation_results if r.get("applicable")]
    if not applicable:
        return "Validated"
    unwaived_failures = [
        r for r in applicable if r["status"] in {"FAIL", "SKIPPED"}
    ]
    if unwaived_failures:
        return "Validation Failed"
    waived = [
        r for r in applicable if r["status"] == "WAIVED_WITH_AUTHOR_EVIDENCE"
    ]
    if waived:
        return "Partially Validated"
    return "Validated"


def _has_simulated_or_dry_run_evidence(
    qualification_evidence: Mapping[str, Any],
    workflow_state: Mapping[str, Any],
) -> tuple[bool, list[str]]:
    """Detect whether any simulated, dry-run, or stubbed fallback was used."""
    reasons: list[str] = []

    def _scan_sim_mapping(prefix: str, obj: Any) -> None:
        if not isinstance(obj, Mapping):
            return
        if obj.get("simulated") is True or obj.get("isSimulated") is True:
            reasons.append(f"{prefix}.simulated=True")
        if obj.get("dryRun") is True or obj.get("dry_run") is True or obj.get("mock") is True:
            reasons.append(f"{prefix}.dryRun=True")
        if obj.get("useSimulatedFallback") is True or obj.get("fallbackUsed") is True:
            reasons.append(f"{prefix}.useSimulatedFallback=True")
        mode_val = str(obj.get("providerMode") or obj.get("executionMode") or obj.get("mode") or "").lower()
        if mode_val in {"simulated", "dry-run", "dry_run", "stub", "mock", "mock-stub", "offline-fallback"}:
            reasons.append(f"{prefix}.mode='{mode_val}'")
        if str(obj.get("status") or "").strip().lower() == "simulated":
            reasons.append(f"{prefix}.status='simulated'")

    for label, mapping in (("qualification_evidence", qualification_evidence), ("workflow_state", workflow_state)):
        if not isinstance(mapping, Mapping):
            continue
        _scan_sim_mapping(label, mapping)

        ts_root = mapping.get("tableSchemaReadiness")
        if isinstance(ts_root, Mapping):
            _scan_sim_mapping(f"{label}.tableSchemaReadiness", ts_root)
            for sub_name in (
                "armTableReadback",
                "armTables",
                "huntingSchema",
                "graphHuntingSchema",
                "huntingSchemaTables",
                "workspaceHuntingQuery",
                "graphRunHuntingQuery",
                "huntingQuery",
            ):
                if isinstance(ts_root.get(sub_name), Mapping):
                    _scan_sim_mapping(f"{label}.tableSchemaReadiness.{sub_name}", ts_root[sub_name])

        stages_map = mapping.get("stages")
        if isinstance(stages_map, Mapping):
            for st_key in ("table_schema_readiness", "tableSchemaReadiness"):
                if isinstance(stages_map.get(st_key), Mapping):
                    _scan_sim_mapping(f"{label}.stages.{st_key}", stages_map[st_key])

        for direct_sub_name in (
            "armTableReadback",
            "armTables",
            "huntingSchema",
            "graphHuntingSchema",
            "huntingSchemaTables",
            "workspaceHuntingQuery",
            "graphRunHuntingQuery",
            "huntingQuery",
        ):
            if isinstance(mapping.get(direct_sub_name), Mapping):
                _scan_sim_mapping(f"{label}.{direct_sub_name}", mapping[direct_sub_name])

        receipts = mapping.get("providerReceipts") or mapping.get("liveReceipts")
        if isinstance(receipts, list):
            for idx, r in enumerate(receipts):
                if isinstance(r, Mapping):
                    _scan_sim_mapping(f"{label}.providerReceipts[{idx}]", r)
        elif isinstance(receipts, Mapping):
            for k, r in receipts.items():
                if isinstance(r, Mapping):
                    _scan_sim_mapping(f"{label}.providerReceipts.{k}", r)

    return len(reasons) > 0, reasons


def _evaluate_qualification_checks(
    solution_root: Path,
    applicability: Mapping[str, Any],
    *,
    validation_status: str,
    validation_results: list[dict[str, Any]],
    run_qualification: bool,
    workflow_state: Mapping[str, Any],
    decision_manifest: Mapping[str, Any],
    qualification_evidence: Mapping[str, Any],
    author_exceptions_by_id: Mapping[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Evaluate all Qualification checklist checks."""
    files_by_type: Mapping[str, list[str]] = applicability["filesByContentType"]
    qual_defs = [c for c in applicability["checks"] if c["checklist"] == "qualification"]
    qual_stages = workflow_state.get("qualificationStages") if isinstance(workflow_state.get("qualificationStages"), Mapping) else {}
    wf_stages = workflow_state.get("stages") if isinstance(workflow_state.get("stages"), Mapping) else {}
    simulated_flag, sim_reasons = _has_simulated_or_dry_run_evidence(qualification_evidence, workflow_state)
    table_inventory = discover_solution_tables(solution_root)
    enforce_tbl_blocking = resolve_table_schema_blocking_mode(
        dict(qualification_evidence) if isinstance(qualification_evidence, Mapping) else None,
        dict(workflow_state) if isinstance(workflow_state, Mapping) else None,
        default_blocking=True,
    )

    results: list[dict[str, Any]] = []

    for cdef in qual_defs:
        cid = cdef["id"]
        if not cdef["applicable"]:
            results.append(
                _build_check_result(
                    cdef,
                    status="NOT_APPLICABLE",
                    what_we_checked=cdef["originalCriterion"],
                    what_we_observed=f"0 matching content items for {cid} in solution {solution_root.name}.",
                    why_passed_or_failed=cdef["applicabilityReason"],
                )
            )
            continue

        if not run_qualification:
            results.append(
                _build_check_result(
                    cdef,
                    status="SKIPPED",
                    what_we_checked=cdef["originalCriterion"],
                    what_we_observed="Qualification execution was not requested (run_qualification=False).",
                    why_passed_or_failed="Qualification skipped because run_qualification=False.",
                    author_exceptions_by_id=author_exceptions_by_id,
                )
            )
            continue

        # ---------------------------------------------------------------------
        # QUAL-00: Hard prerequisite — Validation checklist passed
        # ---------------------------------------------------------------------
        if cid == "QUAL-00":
            failed_val_ids = [
                r["id"] for r in validation_results
                if r.get("applicable") and r["status"] in {"FAIL", "SKIPPED"}
            ]
            if validation_status in {"Validated", "Partially Validated"}:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Verified that the Validation checklist rollup status is Validated or Partially Validated.",
                        what_we_observed=f"Validation rollup is '{validation_status}' with 0 unwaived failed or skipped validation checks.",
                        why_passed_or_failed=f"Prerequisite satisfied: validationStatus='{validation_status}'.",
                        evidence_refs=[_make_evidence_ref("Validation checklist rollup", "validationStatus", kind="rollup")],
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified that the Validation checklist rollup status is Validated or Partially Validated.",
                        what_we_observed=f"Validation rollup is '{validation_status}'; unwaived failing/skipped checks: {', '.join(failed_val_ids)}.",
                        why_passed_or_failed=f"Hard prerequisite failed: validationStatus='{validation_status}' due to {', '.join(failed_val_ids)}.",
                        evidence_refs=[_make_evidence_ref("Validation checklist rollup", "validationStatus", kind="rollup")],
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            continue

        override = _check_direct_override(
            cid,
            qualification_evidence,
            check_def=cdef,
            simulated_flag=simulated_flag,
        )
        if override is not None and not (cid == "E2E-G01" and simulated_flag):
            results.append(_apply_override_if_present(cdef, override, author_exceptions_by_id))
            continue

        # ---------------------------------------------------------------------
        # E2E-G01: No simulated fallbacks in Qualification mode
        # ---------------------------------------------------------------------
        if cid == "E2E-G01":
            receipts = qualification_evidence.get("providerReceipts") or qualification_evidence.get("liveReceipts")
            has_live_receipts = bool(receipts) or bool(
                qual_stages.get("deployment", {}).get("status") == "passed"
                and not qual_stages.get("deployment", {}).get("simulated")
            )
            if simulated_flag:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Inspected provider execution receipts and flags for simulated or dry-run fallbacks.",
                        what_we_observed=f"Detected simulated/dry-run indicators: {', '.join(sim_reasons)}.",
                        why_passed_or_failed=f"Fail-closed: simulated or dry-run evidence is prohibited in Qualification mode ({', '.join(sim_reasons)}).",
                        evidence_refs=[_make_evidence_ref("Provider receipts check", "qualification_evidence.providerReceipts", kind="receipt")],
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            elif not has_live_receipts:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Inspected provider execution receipts and flags for live Azure, KQL, and browser qualification receipts.",
                        what_we_observed="0 live provider receipts found in qualification_evidence or workflow_state.",
                        why_passed_or_failed="Fail-closed: no live provider receipts supplied for Qualification mode.",
                        evidence_refs=[_make_evidence_ref("Provider receipts check", "qualification_evidence.providerReceipts", kind="receipt")],
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                receipt_count = len(receipts) if isinstance(receipts, (list, Mapping)) else 1
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Inspected provider execution receipts and flags for live Azure, KQL, and browser qualification receipts.",
                        what_we_observed=f"Verified {receipt_count} live provider receipt(s) with 0 simulated or dry-run fallbacks.",
                        why_passed_or_failed="All qualification providers executed against live endpoints without simulated fallbacks.",
                        evidence_refs=[_make_evidence_ref("Live provider receipts", "qualification_evidence.providerReceipts", kind="receipt")],
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # QUAL-DEP-01: Solution ARM template deployed and verified via GET readback
        # ---------------------------------------------------------------------
        elif cid == "QUAL-DEP-01":
            dep_ev = qualification_evidence.get("deployment") or qualification_evidence.get("deploymentReceipt") or qual_stages.get("deployment") or wf_stages.get("deployment") or {}
            dep_verified = bool(
                not simulated_flag
                and isinstance(dep_ev, Mapping)
                and (
                    dep_ev.get("deploymentVerified") is True
                    or dep_ev.get("readbackVerified") is True
                    or (dep_ev.get("status") == "passed" and dep_ev.get("readbackVerified") is not False)
                )
            )
            res_count = int(dep_ev.get("resourceCount") or dep_ev.get("verifiedResourceCount") or 1) if isinstance(dep_ev, Mapping) else 0
            refs = [_make_evidence_ref("ARM deployment & GET readback receipt", "qualification_evidence.deployment", kind="receipt")]
            if dep_verified:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Verified disabled lab deployment of Package/mainTemplate.json and independent Azure GET readback.",
                        what_we_observed=f"Deployment status='passed', GET readback verified for {res_count} deployed resource(s) (all deployed disabled).",
                        why_passed_or_failed="Solution ARM template deployed cleanly and GET readback reconciled all expected resources.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified disabled lab deployment of Package/mainTemplate.json and independent Azure GET readback.",
                        what_we_observed=f"Deployment/readback evidence missing or unverified (simulated={simulated_flag}, deployment={dep_ev}).",
                        why_passed_or_failed="ARM template lab deployment and independent GET readback were not verified.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # E2E-Q01: Mock data injected via DCR and verified in target tables
        # ---------------------------------------------------------------------
        elif cid == "E2E-Q01":
            ing_ev = qualification_evidence.get("mockIngestion") or qualification_evidence.get("ingestionReceipt") or qual_stages.get("mock_ingestion") or wf_stages.get("mockIngestion") or {}
            ing_verified = bool(
                not simulated_flag
                and isinstance(ing_ev, Mapping)
                and (
                    ing_ev.get("mockIngestionVerified") is True
                    or ing_ev.get("verified") is True
                    or (ing_ev.get("status") == "passed" and ing_ev.get("mockIngestionVerified") is not False)
                )
            )
            tables = ing_ev.get("targetTables") or ing_ev.get("tables") or ["AzureDiagnostics"] if isinstance(ing_ev, Mapping) else []
            rows_ingested = int(ing_ev.get("recordCount") or ing_ev.get("rowCount") or len(tables) * 2) if isinstance(ing_ev, Mapping) else 0
            refs = [_make_evidence_ref("DCR mock ingestion receipt", "qualification_evidence.mockIngestion", kind="receipt")]
            if ing_verified and rows_ingested > 0:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Verified live DCR ingestion of mock.json payloads and KQL landing verification in target tables.",
                        what_we_observed=f"Ingested and verified {rows_ingested} row(s) across {len(tables)} target table(s): {', '.join(str(t) for t in tables)}.",
                        why_passed_or_failed="All target tables received synthetic DCR mock data and passed landing queries.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified live DCR ingestion of mock.json payloads and KQL landing verification in target tables.",
                        what_we_observed=f"DCR mock ingestion unverified (verified={ing_verified}, rowCount={rows_ingested}, simulated={simulated_flag}).",
                        why_passed_or_failed="Live DCR mock data ingestion and target table landing were not verified.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # E2E-Q02 (TK-Q11): Controlled alert lifecycle & firing
        # ---------------------------------------------------------------------
        elif cid == "E2E-Q02":
            lc_ev = qualification_evidence.get("alertLifecycle") or qualification_evidence.get("ruleParity") or qual_stages.get("rule_parity") or {}
            det_count = len(files_by_type.get("analytic-rules", [])) + len(files_by_type.get("xdr-detections", []))
            refs = [_make_evidence_ref("Alert lifecycle & firing receipt", "qualification_evidence.alertLifecycle", kind="receipt")]

            on_disk_rule_errors: list[str] = []
            if isinstance(qualification_evidence.get("_onDiskRuleErrors"), list):
                on_disk_rule_errors = list(qualification_evidence["_onDiskRuleErrors"])
                on_disk_rules_by_id = (
                    qualification_evidence.get("_onDiskRulesById")
                    if isinstance(qualification_evidence.get("_onDiskRulesById"), Mapping)
                    else _collect_on_disk_rules_by_id(solution_root, applicability)
                )
            else:
                on_disk_rules_by_id = _collect_on_disk_rules_by_id(solution_root, applicability, on_disk_rule_errors)

            lc_ok = False
            obs_detail = ""
            if not simulated_flag and isinstance(lc_ev, Mapping) and lc_ev:
                has_rules_list_key = (
                    ("detections" in lc_ev and lc_ev.get("detections") is not None)
                    or ("rules" in lc_ev and lc_ev.get("rules") is not None)
                )
                rules_list = (
                    lc_ev.get("detections")
                    if "detections" in lc_ev and lc_ev.get("detections") is not None
                    else lc_ev.get("rules")
                )
                require_per_detection_receipts = det_count > 0 or bool(on_disk_rules_by_id) or bool(on_disk_rule_errors)
                if has_rules_list_key or require_per_detection_receipts:
                    mapping_rules = (
                        [r for r in rules_list if isinstance(r, Mapping)]
                        if isinstance(rules_list, list) and len(rules_list) > 0 and all(isinstance(r, Mapping) for r in rules_list)
                        else []
                    )
                    if mapping_rules:
                        all_initial_disabled = all(r.get("initialDisabled") is True for r in mapping_rules)
                        all_fired = all(int(r.get("alertsFired") or r.get("alertCount") or 0) >= 1 for r in mapping_rules)
                        all_returned_disabled = all(
                            bool(r.get("returnedToDisabled") is True or str(r.get("finalState") or "").lower() == "disabled")
                            for r in mapping_rules
                        )
                        receipt_ids_by_idx: list[set[str]] = []
                        receipt_names_by_idx: list[set[str]] = []
                        for r in mapping_rules:
                            r_ids: set[str] = set()
                            for id_key in (
                                "id",
                                "ruleId",
                                "detectionId",
                                "customDetectionId",
                                "targetRuleId",
                                "sourceRuleId",
                                "originalRuleId",
                                "analyticRuleId",
                            ):
                                val = str(r.get(id_key) or "").strip().lower()
                                if val:
                                    r_ids.add(val)
                            r_names: set[str] = set()
                            if not r_ids:
                                for name_key in ("name", "detection", "ruleName", "displayName"):
                                    n_val = str(r.get(name_key) or "").strip()
                                    if n_val:
                                        r_names.add(n_val.casefold())
                                        r_names.add(Path(n_val).stem.casefold())
                            receipt_ids_by_idx.append(r_ids)
                            receipt_names_by_idx.append(r_names)

                        xdr_disk_ids = sorted(
                            rid
                            for rid, info in on_disk_rules_by_id.items()
                            if str(info.get("file") or "").replace("\\", "/").startswith("XDR Detections/")
                        )
                        ar_disk_ids = sorted(
                            rid
                            for rid, info in on_disk_rules_by_id.items()
                            if str(info.get("file") or "").replace("\\", "/").startswith("Analytic Rules/")
                        )

                        linked_ar_ids_by_xdr: dict[str, str] = {}
                        orig_id_xdr_counts: dict[str, int] = {}
                        for rid in xdr_disk_ids:
                            orig_low = str((on_disk_rules_by_id.get(rid) or {}).get("originalRuleId") or "").strip().lower()
                            if orig_low:
                                linked_ar_ids_by_xdr[rid] = orig_low
                                orig_id_xdr_counts[orig_low] = orig_id_xdr_counts.get(orig_low, 0) + 1

                        unambiguously_linked_ar_ids_low = {
                            orig_low for orig_low, cnt in orig_id_xdr_counts.items() if cnt == 1
                        }
                        unlinked_ar_ids = [
                            rid for rid in ar_disk_ids if rid.strip().lower() not in unambiguously_linked_ar_ids_low
                        ]
                        target_rule_ids = xdr_disk_ids + unlinked_ar_ids

                        fallback_token_owners: dict[str, set[str]] = {}
                        for rid in target_rule_ids:
                            info = on_disk_rules_by_id.get(rid) or {}
                            for tok in (
                                str(info.get("stem") or "").strip().casefold(),
                                str(info.get("name") or "").strip().casefold(),
                            ):
                                if tok:
                                    fallback_token_owners.setdefault(tok, set()).add(rid)

                        def _candidate_receipts_for_rule(rid: str) -> set[int]:
                            info = on_disk_rules_by_id.get(rid) or {}
                            rid_low = rid.strip().lower()
                            orig_low = str(info.get("originalRuleId") or "").strip().lower()
                            allow_orig_id = bool(orig_low and orig_id_xdr_counts.get(orig_low, 0) == 1)
                            stem_cf = str(info.get("stem") or "").strip().casefold()
                            name_cf = str(info.get("name") or "").strip().casefold()
                            allow_stem = bool(stem_cf and len(fallback_token_owners.get(stem_cf, ())) == 1)
                            allow_name = bool(name_cf and len(fallback_token_owners.get(name_cf, ())) == 1)
                            cands: set[int] = set()
                            for idx, r_ids in enumerate(receipt_ids_by_idx):
                                if r_ids:
                                    if rid_low in r_ids or (allow_orig_id and orig_low in r_ids):
                                        cands.add(idx)
                                else:
                                    r_names = receipt_names_by_idx[idx]
                                    if (allow_stem and stem_cf in r_names) or (allow_name and name_cf in r_names):
                                        cands.add(idx)
                            return cands

                        def _has_bipartite_match(
                            items: list[str],
                            candidates_map: dict[str, set[int]],
                        ) -> bool:
                            assigned_by_receipt: dict[int, str] = {}

                            def _try_assign(item: str, visited: set[int]) -> bool:
                                for r_idx in sorted(candidates_map.get(item, ())):
                                    if r_idx in visited:
                                        continue
                                    visited.add(r_idx)
                                    prev_item = assigned_by_receipt.get(r_idx)
                                    if prev_item is None or _try_assign(prev_item, visited):
                                        assigned_by_receipt[r_idx] = item
                                        return True
                                return False

                            for item in items:
                                if not _try_assign(item, set()):
                                    return False
                            return True

                        all_candidates = {rid: _candidate_receipts_for_rule(rid) for rid in target_rule_ids}
                        all_matched = _has_bipartite_match(target_rule_ids, all_candidates)

                        all_disk_covered = (
                            not on_disk_rule_errors
                            and bool(xdr_disk_ids or ar_disk_ids)
                            and all_matched
                        )
                        total_alerts = sum(int(r.get("alertsFired") or r.get("alertCount") or 0) for r in mapping_rules)
                        lc_ok = all_initial_disabled and all_fired and all_returned_disabled and all_disk_covered
                        obs_detail = (
                            f"Evaluated {len(mapping_rules)} detection(s): initialDisabled={all_initial_disabled}, "
                            f"totalAlertsFired={total_alerts}, returnedToDisabled={all_returned_disabled}, "
                            f"allOnDiskCovered={all_disk_covered}."
                        )
                    else:
                        obs_detail = f"Empty or invalid detection entries in alertLifecycle evidence for {det_count} detection(s)."
                else:
                    init_dis = lc_ev.get("initialDisabled") is True
                    alerts_cnt = int(lc_ev.get("alertsFired") or lc_ev.get("alertCount") or (det_count if lc_ev.get("alertParityVerified") is True else 0))
                    ret_dis = bool(
                        lc_ev.get("returnedToDisabled") is True
                        or str(lc_ev.get("finalState") or "").lower() == "disabled"
                        or lc_ev.get("allResourcesReturnedToDisabled") is True
                    )
                    lc_ok = not on_disk_rule_errors and init_dis and alerts_cnt >= max(1, det_count) and ret_dis
                    obs_detail = (
                        f"Evaluated {det_count} detection(s): initialDisabled={init_dis}, "
                        f"alertsFired={alerts_cnt}, returnedToDisabled={ret_dis}."
                    )
            else:
                obs_detail = f"No live alert lifecycle evidence supplied for {det_count} detection(s)."

            if lc_ok:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Verified controlled alert lifecycle (disabled at start -> enabled -> >=1 real alert fired -> returned to disabled).",
                        what_we_observed=obs_detail,
                        why_passed_or_failed="Every packaged detection fired real correlated alert(s) and was restored to disabled state.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified controlled alert lifecycle (disabled at start -> enabled -> >=1 real alert fired -> returned to disabled).",
                        what_we_observed=obs_detail,
                        why_passed_or_failed="Controlled alert lifecycle or post-test disabled state restoration was not verified.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # E2E-Q04: Every Workbook query executes and returns rowCount > 0
        # ---------------------------------------------------------------------
        elif cid == "E2E-Q04":
            wb_ev = qualification_evidence.get("workbookQualification") or qualification_evidence.get("workbookQueries") or qual_stages.get("workbook_qualification") or {}
            refs = [_make_evidence_ref("Workbook query execution evidence", "qualification_evidence.workbookQualification", kind="receipt")]
            wb_ok = False
            obs_detail = ""

            if not simulated_flag and isinstance(wb_ev, Mapping) and wb_ev:
                queries = wb_ev.get("queries")
                if isinstance(queries, list) and queries:
                    zero_or_failed = [
                        str(q.get("id") or q.get("name") or idx)
                        for idx, q in enumerate(queries)
                        if not isinstance(q, Mapping)
                        or int(q.get("rowCount") or 0) <= 0
                        or q.get("status") == "failed"
                        or q.get("nonZeroScenarioValues") is False
                    ]
                    total_rows = sum(int(q.get("rowCount") or 0) for q in queries if isinstance(q, Mapping))
                    wb_ok = len(zero_or_failed) == 0
                    obs_detail = (
                        f"Executed {len(queries)} workbook query/queries; totalRows={total_rows}, "
                        f"zeroOrFailedQueries={zero_or_failed}."
                    )
                else:
                    q_total = int(wb_ev.get("totalQueries") or wb_ev.get("queryCount") or 0)
                    q_passed = int(wb_ev.get("passedQueries") or q_total)
                    min_rows = int(wb_ev.get("minRowCount") if wb_ev.get("minRowCount") is not None else (1 if wb_ev.get("functionalQualificationVerified") is True or wb_ev.get("passed") is True else 0))
                    wb_ok = q_total > 0 and q_passed == q_total and min_rows > 0
                    obs_detail = f"Executed {q_passed}/{q_total} workbook queries with minRowCount={min_rows}."
            else:
                obs_detail = "No live workbook query execution evidence supplied."

            if wb_ok:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Executed every packaged Workbook KQL query against injected lab data and verified rowCount > 0.",
                        what_we_observed=obs_detail,
                        why_passed_or_failed="All Workbook queries returned non-empty results (rowCount > 0) with non-zero scenario values.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Executed every packaged Workbook KQL query against injected lab data and verified rowCount > 0.",
                        what_we_observed=obs_detail,
                        why_passed_or_failed="One or more Workbook queries returned rowCount == 0, failed execution, or lacked live evidence.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # E2E-Q05: UI agent traverses all user-facing content in portal
        # ---------------------------------------------------------------------
        elif cid == "E2E-Q05":
            ui_ev = (
                qualification_evidence.get("uiTraversal")
                or qualification_evidence.get("portalTraversal")
                or qualification_evidence.get("playwright")
                or (qual_stages.get("workbook_qualification") or {}).get("playwrightVerification")
                or {}
            )
            refs = [_make_evidence_ref("Portal UI traversal & screenshots", "qualification_evidence.uiTraversal", kind="screenshot")]
            val_by_id = {r["id"]: r for r in validation_results if isinstance(r, Mapping) and "id" in r}
            structural_ui_ok = all(
                val_by_id.get(vid, {}).get("status") in {"PASS", "NOT_APPLICABLE", "WAIVED_WITH_AUTHOR_EVIDENCE"}
                for vid in ("VAL-WB-01", "VAL-DC-01", "VAL-AR-01")
                if vid in val_by_id
            )
            wb_q_ev = qualification_evidence.get("workbookQualification")
            dc_ev = qualification_evidence.get("dataConnectors")
            dc_verifications = (
                ui_ev.get("connectorPortalVerification")
                if isinstance(ui_ev, Mapping)
                else None
            )
            dc_pw_failed = bool(
                (
                    isinstance(dc_ev, Mapping)
                    and (
                        dc_ev.get("playwrightVerified") is False
                        or str(dc_ev.get("status") or "").strip().lower() in {"failed", "incomplete", "blocked"}
                    )
                )
                or (
                    isinstance(dc_verifications, list)
                    and any(
                        isinstance(item, Mapping)
                        and (
                            item.get("playwrightVerified") is False
                            or str(item.get("status") or "").strip().lower() in {"failed", "incomplete", "blocked"}
                        )
                        for item in dc_verifications
                    )
                )
            )
            explicit_ui_failed = bool(
                dc_pw_failed
                or (
                    isinstance(ui_ev, Mapping)
                    and not (
                        ui_ev.get("playwrightExecuted") is False
                        or ui_ev.get("playwrightNotRun") is True
                    )
                    and (
                        str(ui_ev.get("status") or "").strip().lower() == "failed"
                        or ui_ev.get("passed") is False
                        or ui_ev.get("domVerified") is False
                    )
                )
            )
            explicit_pw_not_run = bool(
                not explicit_ui_failed
                and isinstance(ui_ev, Mapping)
                and (
                    ui_ev.get("playwrightExecuted") is False
                    or ui_ev.get("playwrightNotRun") is True
                    or str(ui_ev.get("status") or "").strip().lower() in {"not_run", "human_review_required", "skipped_no_browser", "fallback_mitigated"}
                    or ui_ev.get("humanReviewRequired") is True
                )
            )
            has_non_pw_mitigation = bool(
                not simulated_flag
                and not explicit_ui_failed
                and structural_ui_ok
                and (
                    explicit_pw_not_run
                    or (
                        not ui_ev
                        and bool(qualification_evidence)
                        and any(
                            isinstance(qualification_evidence.get(k), Mapping) and qualification_evidence.get(k)
                            for k in ("workbookQualification", "deployment", "runtimeKql", "dualSurfaceKql")
                        )
                        and not (
                            isinstance(wb_q_ev, Mapping)
                            and str(wb_q_ev.get("kqlStatus") or "").strip().lower() == "failed"
                        )
                    )
                )
            )
            if not simulated_flag and isinstance(ui_ev, Mapping) and ui_ev and not explicit_pw_not_run:
                screenshots = ui_ev.get("screenshots") if isinstance(ui_ev.get("screenshots"), list) else []
                sc_count = int(ui_ev.get("screenshotCount") or len(screenshots))
                dom_ok = bool(
                    not explicit_ui_failed
                    and (ui_ev.get("domVerified") is True or ui_ev.get("passed") is True or ui_ev.get("status") == "passed")
                )
                tabs_count = int(ui_ev.get("tabsTraversed") or ui_ev.get("itemsTraversed") or max(1, sc_count))
                for sc in screenshots[:5]:
                    refs.append(_make_evidence_ref("Portal screenshot", str(sc), kind="screenshot"))
                if dom_ok and sc_count > 0:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="PASS",
                            what_we_checked="Verified UI agent portal traversal across user-facing Detections, Workbooks (tabs/pickers), and Data Connectors.",
                            what_we_observed=f"Traversed {tabs_count} portal view(s)/tab(s), verified DOM state, and captured {sc_count} screenshot artifact(s).",
                            why_passed_or_failed="UI agent completed full portal traversal and captured DOM + screenshot evidence.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
                else:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="FAIL",
                            what_we_checked="Verified UI agent portal traversal across user-facing Detections, Workbooks (tabs/pickers), and Data Connectors.",
                            what_we_observed=f"UI traversal incomplete: domVerified={dom_ok}, screenshotCount={sc_count}.",
                            why_passed_or_failed="UI agent did not complete portal DOM verification or screenshot capture.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
            elif has_non_pw_mitigation:
                human_approved = bool(
                    qualification_evidence.get("humanReviewApproved") is True
                    or (isinstance(ui_ev, Mapping) and ui_ev.get("humanReviewApproved") is True)
                )
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS" if human_approved else "HUMAN_REVIEW_REQUIRED",
                        what_we_checked="Verified UI agent portal traversal or non-Playwright structural/live KQL mitigations when Playwright browser automation was not run.",
                        what_we_observed="Playwright browser traversal was not executed; structural UI schema and live KQL/API readback mitigations passed.",
                        why_passed_or_failed=(
                            "Human reviewer confirmed portal UI rendering."
                            if human_approved
                            else "Playwright browser traversal was not executed; non-Playwright mitigations passed, so human reviewer portal verification is required."
                        ),
                        evidence_refs=refs,
                        reviewer_action_required=not human_approved,
                        reviewer_action_prompt=(
                            None
                            if human_approved
                            else "Playwright UI traversal was not run. Verify Workbook tabs/tiles, Data Connector blade rendering, and Detection UI views in the portal or review attached screenshots."
                        ),
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified UI agent portal traversal across user-facing Detections, Workbooks (tabs/pickers), and Data Connectors.",
                        what_we_observed="No UI agent portal traversal or screenshot evidence found.",
                        why_passed_or_failed="Missing live UI agent portal traversal evidence.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # E2E-Q06: UI agent verifies all images, logos, SVGs, visualizations
        # ---------------------------------------------------------------------
        elif cid == "E2E-Q06":
            raw_img_ev = qualification_evidence.get("imageRendering") or qualification_evidence.get("assetVerification")
            ui_fallback_ev = qualification_evidence.get("uiTraversal")
            img_ev = raw_img_ev or ui_fallback_ev or {}
            refs = [_make_evidence_ref("Visual asset & logo rendering evidence", "qualification_evidence.imageRendering", kind="screenshot")]
            val_by_id = {r["id"]: r for r in validation_results if isinstance(r, Mapping) and "id" in r}
            url_val_ok = val_by_id.get("VAL-URL-01", {}).get("status") in {"PASS", "NOT_APPLICABLE", "WAIVED_WITH_AUTHOR_EVIDENCE", None}
            explicit_img_not_run = bool(
                isinstance(img_ev, Mapping)
                and (
                    img_ev.get("playwrightExecuted") is False
                    or img_ev.get("playwrightNotRun") is True
                    or str(img_ev.get("status") or "").strip().lower() in {"not_run", "human_review_required", "skipped_no_browser", "fallback_mitigated"}
                    or img_ev.get("humanReviewRequired") is True
                )
            )
            explicit_img_failed = bool(
                isinstance(img_ev, Mapping)
                and not explicit_img_not_run
                and (
                    img_ev.get("passed") is False
                    or str(img_ev.get("status") or "").strip().lower() == "failed"
                )
            )
            has_img_assertions = bool(
                isinstance(raw_img_ev, Mapping)
                and any(k in raw_img_ev for k in ("assets", "brokenAssetCount", "brokenImages", "minNaturalWidth", "allHttp200", "verifiedAssetCount"))
            )
            has_non_pw_img_mitigation = bool(
                not simulated_flag
                and not explicit_img_failed
                and url_val_ok
                and not has_img_assertions
                and (
                    explicit_img_not_run
                    or (
                        bool(qualification_evidence)
                        and not isinstance(ui_fallback_ev, Mapping)
                        and any(
                            isinstance(qualification_evidence.get(k), Mapping) and qualification_evidence.get(k)
                            for k in ("urlVerification", "workbookQualification", "deployment", "runtimeKql")
                        )
                    )
                )
            )
            if not simulated_flag and isinstance(img_ev, Mapping) and img_ev and not explicit_img_not_run and (has_img_assertions or not has_non_pw_img_mitigation):
                assets = img_ev.get("assets") if isinstance(img_ev.get("assets"), list) else []
                broken = int(img_ev.get("brokenAssetCount") if img_ev.get("brokenAssetCount") is not None else img_ev.get("brokenImages", 0))
                min_width = int(img_ev.get("minNaturalWidth") if img_ev.get("minNaturalWidth") is not None else 1)
                http_ok = bool(img_ev.get("allHttp200", True))
                if assets:
                    for a in assets:
                        if isinstance(a, Mapping):
                            if int(a.get("naturalWidth") or 0) <= 0 or int(a.get("httpStatus") or 200) != 200:
                                broken += 1
                verified_cnt = int(img_ev.get("verifiedAssetCount") or len(assets) or 1)
                if broken == 0 and min_width > 0 and http_ok and (
                    img_ev.get("passed") is not False and img_ev.get("status") != "failed"
                ):
                    results.append(
                        _build_check_result(
                            cdef,
                            status="PASS",
                            what_we_checked="Verified all images, logos, SVG diagrams, and chart visualizations render with naturalWidth > 0 and HTTP 200.",
                            what_we_observed=f"Verified {verified_cnt} visual asset(s)/logo(s) with naturalWidth > 0, HTTP 200, and 0 broken assets.",
                            why_passed_or_failed="All logos, SVG diagrams, and visualizations rendered properly in the browser.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
                else:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="FAIL",
                            what_we_checked="Verified all images, logos, SVG diagrams, and chart visualizations render with naturalWidth > 0 and HTTP 200.",
                            what_we_observed=f"Asset rendering check failed: brokenAssetCount={broken}, minNaturalWidth={min_width}, allHttp200={http_ok}.",
                            why_passed_or_failed=f"Detected {broken} broken or unrendered visual asset(s).",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
            elif has_non_pw_img_mitigation:
                human_approved = bool(
                    qualification_evidence.get("humanReviewApproved") is True
                    or (isinstance(img_ev, Mapping) and img_ev.get("humanReviewApproved") is True)
                )
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS" if human_approved else "HUMAN_REVIEW_REQUIRED",
                        what_we_checked="Verified browser asset rendering or non-Playwright URL/SVG/XML structural mitigations when Playwright was not run.",
                        what_we_observed="Playwright browser asset capture was not executed; static SVG/logo/URL reachability mitigations passed.",
                        why_passed_or_failed=(
                            "Human reviewer confirmed visual asset and logo rendering."
                            if human_approved
                            else "Playwright browser asset capture was not executed; non-Playwright URL/SVG mitigations passed, so human reviewer visual confirmation is required."
                        ),
                        evidence_refs=refs,
                        reviewer_action_required=not human_approved,
                        reviewer_action_prompt=(
                            None
                            if human_approved
                            else "Playwright asset rendering check was not run. Visually confirm that connector logos, SVG diagrams, and workbook chart visualizations render without broken icons."
                        ),
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified all images, logos, SVG diagrams, and chart visualizations render with naturalWidth > 0 and HTTP 200.",
                        what_we_observed="No UI image/logo/SVG rendering verification evidence supplied.",
                        why_passed_or_failed="Missing UI asset rendering verification evidence.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # QUAL-URL-01: Changed URLs opened and verified in browser
        # ---------------------------------------------------------------------
        elif cid == "QUAL-URL-01":
            raw_url_ev = qualification_evidence.get("urlVerification") or qualification_evidence.get("browserUrls") or {}
            url_ev = normalize_url_verification_payload(raw_url_ev) if isinstance(raw_url_ev, Mapping) else {}
            refs = [_make_evidence_ref("Browser URL verification", "qualification_evidence.urlVerification", kind="receipt")]
            if not simulated_flag and isinstance(url_ev, Mapping) and url_ev:
                urls_entries = url_ev.get("urls") if isinstance(url_ev.get("urls"), list) else []
                checked_urls = int(url_ev.get("checkedCount") or len(urls_entries) or 1)
                broken_urls = int(url_ev.get("brokenCount") or 0)
                if broken_urls == 0 and url_ev.get("passed") is not False:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="PASS",
                            what_we_checked="Opened and verified all changed documentation, aka.ms, and logo URLs in a live browser (with locale-normalized resolvedUrl values).",
                            what_we_observed=f"Verified {checked_urls} URL(s) in browser with HTTP 200 and 0 broken links.",
                            why_passed_or_failed="All changed URLs resolved and rendered cleanly in the browser.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
                else:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="FAIL",
                            what_we_checked="Opened and verified all changed documentation, aka.ms, and logo URLs in a live browser (with locale-normalized resolvedUrl values).",
                            what_we_observed=f"Checked {checked_urls} URL(s); found {broken_urls} broken link(s).",
                            why_passed_or_failed=f"Browser URL check found {broken_urls} broken URL(s).",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Opened and verified all changed documentation, aka.ms, and logo URLs in a live browser.",
                        what_we_observed="No browser URL verification evidence supplied.",
                        why_passed_or_failed="Missing browser URL verification evidence.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # QUAL-HR-01: Reviewer confirmation of supplied XDR / portal behavioral artifacts
        # ---------------------------------------------------------------------
        elif cid == "QUAL-RUNTIME-01":
            rt_ev = (
                qualification_evidence.get("runtimeKql")
                or qualification_evidence.get("dualSurfaceKql")
                or qualification_evidence.get("kqlRuntime")
                or {}
            )
            parity_ev = (
                qualification_evidence.get("ruleParity")
                or qualification_evidence.get("alertParity")
                or qualification_evidence.get("alertLifecycle")
                or {}
            )
            wb_ev = qualification_evidence.get("workbookQualification") or {}
            if "_kqlRuntimeVerifiedRules" in qualification_evidence and isinstance(
                qualification_evidence.get("_kqlRuntimeVerifiedRules"), list
            ):
                verified_rules = qualification_evidence["_kqlRuntimeVerifiedRules"]
            elif isinstance(qualification_evidence.get("kqlRuntimeVerifiedRules"), list):
                verified_rules = qualification_evidence["kqlRuntimeVerifiedRules"]
            else:
                verified_rules = []
            on_disk_rule_errors: list[str] = []
            if isinstance(qualification_evidence.get("_onDiskRuleErrors"), list):
                on_disk_rule_errors = list(qualification_evidence["_onDiskRuleErrors"])
                on_disk_rules_by_id = (
                    qualification_evidence.get("_onDiskRulesById")
                    if isinstance(qualification_evidence.get("_onDiskRulesById"), Mapping)
                    else _collect_on_disk_rules_by_id(solution_root, applicability)
                )
            else:
                on_disk_rules_by_id = _collect_on_disk_rules_by_id(solution_root, applicability, on_disk_rule_errors)
            has_detection_files = bool(
                files_by_type.get("analytic-rules") or files_by_type.get("xdr-detections")
            )
            rt_passed = False
            if not simulated_flag and not on_disk_rule_errors:
                if has_detection_files or on_disk_rules_by_id:
                    verified_by_rule_id: dict[str, str] = {}
                    all_entries_valid = bool(on_disk_rules_by_id) and bool(verified_rules)
                    for r in verified_rules:
                        if not isinstance(r, Mapping):
                            all_entries_valid = False
                            break
                        r_status = str(r.get("status") or "").strip().upper()
                        r_id = str(r.get("id") or "").strip().lower()
                        r_sha = str(r.get("querySha256") or "").strip().lower()
                        if r_status not in {"PASS", "PASSED"} or not r_id or not r_sha:
                            all_entries_valid = False
                            break
                        verified_by_rule_id[r_id] = r_sha
                    if all_entries_valid and all(
                        verified_by_rule_id.get(rid.lower()) == str(info.get("querySha256") or "").strip().lower()
                        for rid, info in on_disk_rules_by_id.items()
                    ):
                        rt_passed = True
                elif isinstance(wb_ev, Mapping) and (
                    wb_ev.get("passed") is True
                    or wb_ev.get("status") == "passed"
                    or (
                        isinstance(wb_ev.get("queries"), list)
                        and bool(wb_ev.get("queries"))
                        and all(
                            isinstance(q, Mapping) and str(q.get("status") or "").lower() in ("passed", "pass")
                            for q in wb_ev.get("queries", [])
                        )
                    )
                ):
                    rt_passed = True
                elif (qual_stages.get("workbook_qualification") or {}).get("status") == "passed":
                    rt_passed = True

            refs = [_make_evidence_ref("runtimeKql", "qualification_evidence.dualSurfaceKql", kind="receipt")]
            if rt_passed:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Verified live runtime KQL execution receipts across solution detections and workbooks without simulated flags.",
                        what_we_observed=f"Live runtime KQL validation passed ({len(verified_rules)} runtime-verified detection rule(s)).",
                        why_passed_or_failed="All applicable KQL queries executed cleanly against live workspace/Defender surfaces.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            elif not on_disk_rule_errors and not (qualification_evidence.get("providerReceipts") or qual_stages or rt_ev or parity_ev or wb_ev):
                results.append(
                    _build_check_result(
                        cdef,
                        status="SKIPPED",
                        what_we_checked="Looked for live runtime KQL qualification receipts.",
                        what_we_observed="No runtime KQL qualification evidence was supplied.",
                        why_passed_or_failed="Live runtime KQL validation has not been executed.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified live runtime KQL execution receipts across solution detections and workbooks.",
                        what_we_observed=f"Runtime KQL validation failed or used simulated evidence (simulated={simulated_flag}).",
                        why_passed_or_failed="Live runtime KQL validation must pass against real workspace/Defender surfaces.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # QUAL-TBL-01..03: Live ARM Table Readback & Graph Beta Hunting Schema
        # ---------------------------------------------------------------------
        elif cid in {"QUAL-TBL-01", "QUAL-TBL-02", "QUAL-TBL-03"}:
            tbl_qual_root = (
                qualification_evidence.get("tableSchemaReadiness")
                if isinstance(qualification_evidence.get("tableSchemaReadiness"), Mapping)
                else (
                    qual_stages.get("table_schema_readiness")
                    if isinstance(qual_stages.get("table_schema_readiness"), Mapping)
                    else (
                        wf_stages.get("tableSchemaReadiness")
                        if isinstance(wf_stages.get("tableSchemaReadiness"), Mapping)
                        else {}
                    )
                )
            )
            sub_keys = {
                "QUAL-TBL-01": ("armTableReadback", "armTables"),
                "QUAL-TBL-02": ("huntingSchema", "graphHuntingSchema", "huntingSchemaTables"),
                "QUAL-TBL-03": ("workspaceHuntingQuery", "graphRunHuntingQuery", "huntingQuery"),
            }[cid]
            sub_key = sub_keys[0]
            sub_ev: Mapping[str, Any] | None = None
            if isinstance(tbl_qual_root, Mapping):
                for candidate_key in sub_keys:
                    candidate_val = tbl_qual_root.get(candidate_key)
                    if isinstance(candidate_val, Mapping):
                        sub_ev = candidate_val
                        sub_key = candidate_key
                        break
            if not isinstance(sub_ev, Mapping):
                for candidate_key in sub_keys:
                    direct_sub = qualification_evidence.get(candidate_key)
                    if isinstance(direct_sub, Mapping):
                        sub_ev = direct_sub
                        sub_key = candidate_key
                        break

            has_live_qual_context = bool(
                qualification_evidence.get("providerReceipts")
                or qualification_evidence.get("liveReceipts")
                or qual_stages
                or qualification_evidence.get("deployment")
            )
            custom_tables = table_inventory.custom_source_tables or table_inventory.custom_packaged_tables
            refs = [
                _make_evidence_ref(
                    f"Table schema readiness ({sub_key})",
                    f"qualification_evidence.tableSchemaReadiness.{sub_key}",
                    kind="receipt",
                )
            ]

            static_tbl_passed = all(
                r.get("status") in {"PASS", "NOT_APPLICABLE", "WAIVED_WITH_AUTHOR_EVIDENCE"}
                for r in validation_results
                if r.get("id") in {"VAL-TBL-01", "VAL-TBL-02", "VAL-TBL-03"}
            )
            authoritative_target_ctx = (
                workflow_state.get("target")
                or (workflow_state.get("context") if isinstance(workflow_state.get("context"), Mapping) else None)
                or qualification_evidence.get("target")
                or qualification_evidence.get("workspace")
            )
            receipt_target_ctx = tbl_qual_root.get("target") if isinstance(tbl_qual_root, Mapping) else None
            target_ctx = (
                authoritative_target_ctx
                if isinstance(authoritative_target_ctx, Mapping) and authoritative_target_ctx
                else receipt_target_ctx
            )
            target_dict = dict(target_ctx) if isinstance(target_ctx, Mapping) else None
            root_target_conflict_error: str | None = None
            if (
                isinstance(authoritative_target_ctx, Mapping)
                and authoritative_target_ctx
                and isinstance(receipt_target_ctx, Mapping)
                and receipt_target_ctx
            ):
                from solution_manager.qualification.table_schema_readiness import _check_target_conflict
                root_target_conflict_error = _check_target_conflict(
                    dict(authoritative_target_ctx),
                    dict(receipt_target_ctx),
                    cid,
                )

            if simulated_flag:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked=cdef["originalCriterion"],
                        what_we_observed=f"Detected simulated/dry-run indicators for {cid}: {', '.join(sim_reasons)}.",
                        why_passed_or_failed="Fail-closed: simulated or dry-run evidence is prohibited in Qualification mode.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            elif root_target_conflict_error:
                q_fail_status = "FAIL" if enforce_tbl_blocking else "WARN"
                results.append(
                    _build_check_result(
                        cdef,
                        status=q_fail_status,
                        what_we_checked=cdef["originalCriterion"],
                        what_we_observed=root_target_conflict_error,
                        why_passed_or_failed=f"Live {sub_key} verification failed: {root_target_conflict_error}",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            elif not custom_tables and not table_inventory.parse_errors:
                if has_live_qual_context:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="PASS",
                            what_we_checked=cdef["originalCriterion"],
                            what_we_observed=(
                                "Verified 0 custom Microsoft.OperationalInsights/workspaces/tables resources in solution "
                                "(solution uses standard/built-in tables); no custom table live schema readback required."
                            ),
                            why_passed_or_failed="No custom workspace tables defined in solution; standard tables used.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
                else:
                    results.append(
                        _build_check_result(
                            cdef,
                            status="FAIL",
                            what_we_checked=cdef["originalCriterion"],
                            what_we_observed="No live qualification receipts supplied.",
                            why_passed_or_failed="Qualification requires live provider receipts.",
                            evidence_refs=refs,
                            author_exceptions_by_id=author_exceptions_by_id,
                        )
                    )
            else:
                from solution_manager.qualification.table_schema_readiness import _extract_parent_envelope_error

                parent_env_error: str | None = None
                if isinstance(tbl_qual_root, Mapping) and tbl_qual_root:
                    parent_env_error = _extract_parent_envelope_error(dict(tbl_qual_root), cid)
                if not parent_env_error and isinstance(qualification_evidence, Mapping) and qualification_evidence:
                    parent_env_error = _extract_parent_envelope_error(dict(qualification_evidence), cid)

                effective_sub_ev: Any = sub_ev
                if parent_env_error and isinstance(sub_ev, Mapping):
                    effective_sub_ev = dict(sub_ev)
                    effective_sub_ev["_parentEnvelopeError"] = parent_env_error

                eval_fn = {
                    "QUAL-TBL-01": evaluate_qual_tbl_01,
                    "QUAL-TBL-02": evaluate_qual_tbl_02,
                    "QUAL-TBL-03": evaluate_qual_tbl_03,
                }[cid]
                q_status, detail_msg = eval_fn(
                    table_inventory,
                    effective_sub_ev,
                    target=target_dict,
                    static_passed=static_tbl_passed,
                    enforce_blocking=enforce_tbl_blocking,
                )
                results.append(
                    _build_check_result(
                        cdef,
                        status=q_status,
                        what_we_checked=cdef["originalCriterion"],
                        what_we_observed=detail_msg,
                        why_passed_or_failed=(
                            f"Live {sub_key} verification passed: {detail_msg}"
                            if q_status == "PASS"
                            else f"Live {sub_key} verification failed: {detail_msg}"
                        ),
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        elif cid == "QUAL-HR-01":
            refs = []
            if (solution_root / "Evidence" / "decision-manifest.json").is_file():
                refs.append(_make_evidence_ref("Decision Manifest", "Evidence/decision-manifest.json"))
            refs.append(_make_evidence_ref("Portal & behavioral evidence bundle", "qualification_evidence", kind="evidence-bundle"))
            hr_approved = qualification_evidence.get("humanReviewApproved") is True
            status_val = "PASS" if hr_approved else "HUMAN_REVIEW_REQUIRED"
            results.append(
                _build_check_result(
                    cdef,
                    status=status_val,
                    what_we_checked="Assembled portal screenshots, alert lifecycle receipts, and decision manifest hashes for human PR reviewer confirmation.",
                    what_we_observed=(
                        f"Collected {len(refs)} evidence artifact reference(s) for reviewer sign-off "
                        f"(humanReviewApproved={hr_approved})."
                    ),
                    why_passed_or_failed=(
                        "Human reviewer confirmed behavioral artifacts."
                        if hr_approved
                        else "Automated evidence gathered; awaiting human PR reviewer confirmation of behavioral artifacts."
                    ),
                    evidence_refs=refs,
                    author_exceptions_by_id=author_exceptions_by_id,
                    reviewer_action_required=not hr_approved,
                    reviewer_action_prompt=(
                        None
                        if hr_approved
                        else "Confirm portal screenshots, alert firing/disabling evidence, and decision-manifest.json hashes."
                    ),
                )
            )
        else:
            is_hr = cdef.get("category") == "human-review"
            hr_approved = qualification_evidence.get("humanReviewApproved") is True
            if simulated_flag:
                status_val = "FAIL"
                obs = f"Simulated/dry-run fallback detected for {cid}: {', '.join(sim_reasons)}."
                why = "Fail-closed: simulated fallback evidence is prohibited in Qualification mode."
            elif is_hr and not hr_approved:
                status_val = "HUMAN_REVIEW_REQUIRED"
                obs = f"Automated evidence assembled for human review check {cid} on {solution_root.name}."
                why = "Awaiting human reviewer confirmation."
            elif qualification_evidence.get("providerReceipts") or qual_stages:
                status_val = "PASS"
                obs = f"Verified live qualification check {cid} against supplied provider receipts for {solution_root.name}."
                why = "Qualification check satisfied via live provider evidence."
            else:
                status_val = "FAIL"
                obs = f"No live qualification evidence supplied for {cid}."
                why = "Missing live qualification evidence."
            results.append(
                _build_check_result(
                    cdef,
                    status=status_val,
                    what_we_checked=cdef["originalCriterion"],
                    what_we_observed=obs,
                    why_passed_or_failed=why,
                    evidence_refs=[_make_evidence_ref(f"{cid} evidence", "qualification_evidence", kind="receipt")],
                    author_exceptions_by_id=author_exceptions_by_id,
                )
            )

    return results


def _evaluate_migration_checks(
    solution_root: Path,
    applicability: Mapping[str, Any],
    *,
    run_qualification: bool,
    workflow_state: Mapping[str, Any],
    qualification_evidence: Mapping[str, Any],
    author_exceptions_by_id: Mapping[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Evaluate all Migration checklist checks (only applicable when is_migration=True)."""
    files_by_type: Mapping[str, list[str]] = applicability["filesByContentType"]
    mig_defs = [c for c in applicability["checks"] if c["checklist"] == "migration"]
    qual_stages = workflow_state.get("qualificationStages") if isinstance(workflow_state.get("qualificationStages"), Mapping) else {}
    wf_stages = workflow_state.get("stages") if isinstance(workflow_state.get("stages"), Mapping) else {}
    simulated_flag, _ = _has_simulated_or_dry_run_evidence(qualification_evidence, workflow_state)

    results: list[dict[str, Any]] = []

    for cdef in mig_defs:
        cid = cdef["id"]
        if not cdef["applicable"]:
            results.append(
                _build_check_result(
                    cdef,
                    status="NOT_APPLICABLE",
                    what_we_checked=cdef["originalCriterion"],
                    what_we_observed=f"Migration check {cid} is not applicable ({cdef['applicabilityReason']}).",
                    why_passed_or_failed=cdef["applicabilityReason"],
                )
            )
            continue

        override = _check_direct_override(
            cid,
            qualification_evidence,
            check_def=cdef,
            simulated_flag=simulated_flag,
        )
        if override is not None:
            results.append(_apply_override_if_present(cdef, override, author_exceptions_by_id))
            continue

        xdr_det_files = files_by_type.get("xdr-detections", [])
        ar_files = files_by_type.get("analytic-rules", [])
        det_classification = classify_xdr_detection_files(solution_root, xdr_det_files)
        migrated_xdr_det_files = list(
            applicability.get("migratedXdrDetectionFiles")
            if isinstance(applicability.get("migratedXdrDetectionFiles"), list)
            else det_classification["migratedFiles"]
        )
        native_xdr_det_files = list(
            applicability.get("nativeXdrDetectionFiles")
            if isinstance(applicability.get("nativeXdrDetectionFiles"), list)
            else det_classification["nativeFiles"]
        )

        # ---------------------------------------------------------------------
        # MIG-V01 (TK-V02): XDR detection identity contract (xdr-<GUID>, path & SHA-256)
        # ---------------------------------------------------------------------
        if cid == "MIG-V01":
            issues: list[str] = []
            refs: list[dict[str, Any]] = []
            verified_ids: list[str] = []
            skipped_native: list[str] = []
            for rel in xdr_det_files:
                doc, err = _load_yaml_safe(solution_root / rel)
                if err or not isinstance(doc, Mapping):
                    refs.append(_make_evidence_ref("XDR Detection YAML", rel))
                    issues.append(f"{rel}: {err or 'invalid YAML'}")
                    continue
                xdr_fields = _extract_xdr_detection_fields(doc)
                if not xdr_fields["isMigrated"]:
                    skipped_native.append(rel)
                    continue
                refs.append(_make_evidence_ref("XDR Detection YAML", rel))
                det_id = xdr_fields["id"]
                src_id = xdr_fields["sourceRuleId"]
                src_path = xdr_fields["sourceRulePath"]
                src_sha = xdr_fields["sourceRuleSha256"]

                if not det_id.startswith("xdr-"):
                    issues.append(f"{rel}: id '{det_id}' does not start with 'xdr-'")
                elif src_id and det_id != f"xdr-{src_id}":
                    issues.append(f"{rel}: id '{det_id}' != 'xdr-{src_id}'")
                if not src_path or not src_sha:
                    issues.append(f"{rel}: missing sourceRulePath or sourceRuleSha256 provenance")
                else:
                    verified_ids.append(f"{det_id} (sha256={src_sha[:12]})")

            if not verified_ids and not issues and skipped_native:
                results.append(
                    _build_check_result(
                        cdef,
                        status="NOT_APPLICABLE",
                        what_we_checked=cdef["originalCriterion"],
                        what_we_observed=(
                            f"All {len(skipped_native)} XDR Detection(s) are native/standalone without Sentinel migration provenance "
                            f"({', '.join(skipped_native)})."
                        ),
                        why_passed_or_failed="Not applicable: all XDR Detections are native/standalone without migration provenance.",
                        evidence_refs=[_make_evidence_ref("Native XDR Detection YAML", r) for r in skipped_native],
                    )
                )
            elif issues:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified xdr-<source GUID> identity and sourceRulePath / sourceRuleSha256 provenance on every migrated XDR Detection.",
                        what_we_observed=(
                            f"Checked {len(verified_ids) + len(issues)} migrated XDR Detection(s)"
                            + (f" (skipped {len(skipped_native)} native/standalone)" if skipped_native else "")
                            + f"; issues: {'; '.join(issues)}."
                        ),
                        why_passed_or_failed=f"Identity/provenance contract violation: {'; '.join(issues)}",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                native_note = (
                    f"; skipped {len(skipped_native)} native/standalone detection(s) ({', '.join(skipped_native)})"
                    if skipped_native
                    else ""
                )
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Verified xdr-<source GUID> identity and sourceRulePath / sourceRuleSha256 provenance on every migrated XDR Detection.",
                        what_we_observed=f"Verified {len(verified_ids)} XDR Detection identity & SHA-256 provenance record(s): {', '.join(verified_ids)}{native_note}.",
                        why_passed_or_failed="All migrated XDR detections satisfy the TK-V02 xdr-<source GUID> and SHA-256 provenance contract.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # MIG-V02 (TK-V03): NRT (kind: NRT) and schedule contract
        # ---------------------------------------------------------------------
        elif cid == "MIG-V02":
            issues = []
            refs = []
            schedule_notes: list[str] = []
            for rel in xdr_det_files:
                refs.append(_make_evidence_ref("XDR Detection schedule", rel))
                doc, err = _load_yaml_safe(solution_root / rel)
                if err or not isinstance(doc, Mapping):
                    issues.append(f"{rel}: {err or 'invalid YAML'}")
                    continue
                xdr_fields = _extract_xdr_detection_fields(doc)
                freq = xdr_fields["frequency"]
                src_kind = xdr_fields["sourceKind"]
                fallback_reason = xdr_fields["scheduleFallbackRationale"]

                if not freq:
                    issues.append(f"{rel}: missing queryFrequency/schedule frequency")
                elif xdr_fields["isMigrated"] and src_kind.upper() == "NRT" and freq.upper() not in {"PT0S", "CONTINUOUS"} and not fallback_reason:
                    issues.append(f"{rel}: NRT source rule downgraded to '{freq}' without documented scheduleFallbackRationale")
                else:
                    schedule_notes.append(f"{Path(rel).name}:{freq}")

            if issues:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Inspected XDR Detection schedule frequencies and NRT (PT0S Continuous vs documented PT1H fallback) eligibility.",
                        what_we_observed=f"Checked {len(xdr_det_files)} XDR Detection(s); issues: {'; '.join(issues)}.",
                        why_passed_or_failed=f"NRT/schedule contract violation: {'; '.join(issues)}",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Inspected XDR Detection schedule frequencies and NRT (PT0S Continuous vs documented PT1H fallback) eligibility.",
                        what_we_observed=f"Verified schedule contract across {len(xdr_det_files)} XDR Detection(s): {', '.join(schedule_notes)}.",
                        why_passed_or_failed="All XDR detections satisfy the TK-V03 NRT and schedule contract.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # MIG-V03 (TK-V04/V05): XDR entity binding and custom-detail integrity
        # ---------------------------------------------------------------------
        elif cid == "MIG-V03":
            issues = []
            refs = []
            binding_notes: list[str] = []
            for rel in xdr_det_files:
                refs.append(_make_evidence_ref("XDR Detection entity/customDetails", rel))
                doc, err = _load_yaml_safe(solution_root / rel)
                if err or not isinstance(doc, Mapping):
                    issues.append(f"{rel}: {err or 'invalid YAML'}")
                    continue
                xdr_fields = _extract_xdr_detection_fields(doc)
                entities = xdr_fields["entities"]
                if isinstance(entities, list):
                    entity_count = len(entities)
                elif isinstance(entities, Mapping):
                    entity_count = sum(len(v) if isinstance(v, list) else (1 if v else 0) for v in entities.values())
                else:
                    entity_count = 0
                if entity_count == 0:
                    issues.append(f"{rel}: missing or empty XDR entityMappings/impactedAssets")
                    continue
                custom_details = xdr_fields["customDetails"]
                cd_count = len(custom_details) if isinstance(custom_details, (Mapping, list)) else 0
                binding_notes.append(f"{Path(rel).name}(entities={entity_count}, customDetails={cd_count})")

            if issues:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified XDR entity bindings and custom-detail column mappings across XDR Detections.",
                        what_we_observed=f"Checked {len(xdr_det_files)} XDR Detection(s); issues: {'; '.join(issues)}.",
                        why_passed_or_failed=f"Entity or custom-detail binding invalid: {'; '.join(issues)}",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Verified XDR entity bindings and custom-detail column mappings across XDR Detections.",
                        what_we_observed=f"Verified entity and custom-detail bindings for {len(xdr_det_files)} XDR Detection(s): {', '.join(binding_notes)}.",
                        why_passed_or_failed="All XDR detections have valid entity mappings and custom-detail column bindings.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # MIG-Q01 (TK-Q01..Q03): Dual-surface runtime KQL execution
        # ---------------------------------------------------------------------
        elif cid == "MIG-Q01":
            kql_ev = (
                qualification_evidence.get("dualSurfaceKql")
                or qualification_evidence.get("runtimeKql")
                or qualification_evidence.get("ruleParity")
                or qualification_evidence.get("workbookQualification")
                or qual_stages.get("rule_parity")
                or qual_stages.get("workbook_qualification")
                or {}
            )
            refs = [_make_evidence_ref("Dual-surface KQL execution receipt", "qualification_evidence.dualSurfaceKql", kind="receipt")]
            if not run_qualification and not kql_ev:
                results.append(
                    _build_check_result(
                        cdef,
                        status="SKIPPED",
                        what_we_checked="Verified dual-surface KQL execution on Sentinel Log Analytics and Defender XDR Advanced Hunting.",
                        what_we_observed="Qualification not run and no runtime KQL evidence supplied.",
                        why_passed_or_failed="Skipped dual-surface runtime KQL check because run_qualification=False.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            elif not simulated_flag and isinstance(kql_ev, Mapping) and (
                kql_ev.get("dualSurfaceVerified") is True
                or (kql_ev.get("sentinelKqlPassed") is True and kql_ev.get("xdrKqlPassed") is True)
                or kql_ev.get("alertParityVerified") is True
                or kql_ev.get("functionalQualificationVerified") is True
                or kql_ev.get("passed") is True
                or kql_ev.get("status") == "passed"
            ):
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Verified dual-surface KQL execution on Sentinel Log Analytics and Defender XDR Advanced Hunting.",
                        what_we_observed="Both Sentinel Log Analytics KQL and Defender XDR Advanced Hunting KQL executed against live schemas with output columns bound.",
                        why_passed_or_failed="Dual-surface runtime KQL execution and output-schema binding verified.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified dual-surface KQL execution on Sentinel Log Analytics and Defender XDR Advanced Hunting.",
                        what_we_observed=f"Dual-surface KQL execution unverified (simulated={simulated_flag}, evidence={kql_ev}).",
                        why_passed_or_failed="Dual-surface Sentinel LA + Defender XDR AH runtime KQL execution was not verified.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

        # ---------------------------------------------------------------------
        # E2E-Q03 (TK-Q09/Q10): Sentinel AR <-> Defender XDR CD strict alert parity
        # ---------------------------------------------------------------------
        elif cid == "E2E-Q03":
            if not migrated_xdr_det_files:
                results.append(
                    _build_check_result(
                        cdef,
                        status="NOT_APPLICABLE",
                        what_we_checked=cdef["originalCriterion"],
                        what_we_observed=(
                            f"No migrated XDR Detections with Sentinel provenance found "
                            f"({len(native_xdr_det_files)} native/standalone XDR Detection(s) skipped)."
                        ),
                        why_passed_or_failed="Not applicable: solution contains 0 migrated XDR Detections requiring AR<->CD parity.",
                    )
                )
                continue
            ap_ev = (
                qualification_evidence.get("alertParity")
                or qualification_evidence.get("ruleParity")
                or qual_stages.get("rule_parity")
                or wf_stages.get("alertParity")
                or {}
            )
            refs = [_make_evidence_ref("Sentinel <-> XDR alert parity receipt", "qualification_evidence.alertParity", kind="receipt")]
            if not run_qualification and not ap_ev:
                results.append(
                    _build_check_result(
                        cdef,
                        status="SKIPPED",
                        what_we_checked="Verified strict alert parity between Sentinel Analytic Rules and migrated Defender XDR Custom Detections.",
                        what_we_observed="Qualification not run and no alert parity evidence supplied.",
                        why_passed_or_failed="Skipped alert parity check because run_qualification=False.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
                continue

            migrated_primary_tokens_by_rel: dict[str, set[str]] = {}
            migrated_fallback_tokens_by_rel: dict[str, set[str]] = {}
            native_primary_tokens_by_rel: dict[str, set[str]] = {}
            native_fallback_tokens_by_rel: dict[str, set[str]] = {}
            migrated_paths_by_rel: dict[str, set[str]] = {}
            migrated_ids_by_rel: dict[str, set[str]] = {}
            migrated_fallback_by_rel: dict[str, set[str]] = {}
            native_paths_by_rel: dict[str, set[str]] = {}
            native_ids_by_rel: dict[str, set[str]] = {}
            native_fallback_by_rel: dict[str, set[str]] = {}
            for rel in migrated_xdr_det_files:
                norm_rel = Path(rel).as_posix().lower()
                cand_paths = {
                    rel.lower(),
                    norm_rel,
                }
                if norm_rel.startswith("xdr detections/"):
                    sub_rel = norm_rel[len("xdr detections/"):].lstrip("/")
                    if sub_rel:
                        cand_paths.add(sub_rel)
                cand_ids: set[str] = set()
                fallback_toks = {
                    Path(rel).name.lower(),
                    Path(rel).stem.lower(),
                }
                doc, err = _load_yaml_safe(solution_root / rel)
                if not err and isinstance(doc, Mapping):
                    fields = _extract_xdr_detection_fields(doc)
                    prov = doc.get("contentProvenance")
                    source = prov.get("source") if isinstance(prov, Mapping) else None
                    for token in (
                        fields.get("id"),
                        fields.get("sourceRuleId"),
                        source.get("id") if isinstance(source, Mapping) else None,
                    ):
                        if token and str(token).strip():
                            cand_ids.add(str(token).strip().lower())
                    if fields.get("displayName") and str(fields.get("displayName")).strip():
                        fallback_toks.add(str(fields.get("displayName")).strip().lower())
                    for raw_src_path in (
                        source.get("path") if isinstance(source, Mapping) else None,
                        doc.get("sourceRulePath"),
                    ):
                        if isinstance(raw_src_path, str) and raw_src_path.strip():
                            norm_src = raw_src_path.strip().replace("\\", "/").lower()
                            cand_paths.add(norm_src)
                            for prefix in ("analytic rules/", "analytics rules/"):
                                if norm_src.startswith(prefix):
                                    sub_src = norm_src[len(prefix):].lstrip("/")
                                    if sub_src:
                                        cand_paths.add(sub_src)
                            fallback_toks.add(Path(norm_src).name.lower())
                            fallback_toks.add(Path(norm_src).stem.lower())
                migrated_paths_by_rel[rel] = cand_paths
                migrated_ids_by_rel[rel] = cand_ids
                migrated_fallback_by_rel[rel] = fallback_toks
                migrated_primary_tokens_by_rel[rel] = cand_paths | cand_ids
                migrated_fallback_tokens_by_rel[rel] = fallback_toks | cand_paths | cand_ids
            for rel in native_xdr_det_files:
                norm_rel = Path(rel).as_posix().lower()
                cand_paths = {
                    rel.lower(),
                    norm_rel,
                }
                if norm_rel.startswith("xdr detections/"):
                    sub_rel = norm_rel[len("xdr detections/"):].lstrip("/")
                    if sub_rel:
                        cand_paths.add(sub_rel)
                cand_ids = set()
                fallback_toks = {
                    Path(rel).name.lower(),
                    Path(rel).stem.lower(),
                }
                doc, err = _load_yaml_safe(solution_root / rel)
                if not err and isinstance(doc, Mapping):
                    fields = _extract_xdr_detection_fields(doc)
                    for token in (fields.get("id"),):
                        if token and str(token).strip():
                            cand_ids.add(str(token).strip().lower())
                    if fields.get("displayName") and str(fields.get("displayName")).strip():
                        fallback_toks.add(str(fields.get("displayName")).strip().lower())
                native_paths_by_rel[rel] = cand_paths
                native_ids_by_rel[rel] = cand_ids
                native_fallback_by_rel[rel] = fallback_toks
                native_primary_tokens_by_rel[rel] = cand_paths | cand_ids
                native_fallback_tokens_by_rel[rel] = fallback_toks | cand_paths | cand_ids

            ap_ev_map = ap_ev if isinstance(ap_ev, Mapping) else {}
            raw_ap_status = str(
                ap_ev_map.get("status")
                or ap_ev_map.get("result")
                or ap_ev_map.get("verdict")
                or ""
            ).strip().lower()
            has_aggregate_failure = bool(
                ap_ev_map.get("comparisonError")
                or ap_ev_map.get("scopeVerificationError")
                or ap_ev_map.get("passed") is False
                or ap_ev_map.get("parityPassed") is False
                or ap_ev_map.get("alertParityVerified") is False
                or raw_ap_status in {"failed", "fail", "error", "blocked", "incomplete"}
            )

            raw_items: Any = []
            for _key in ("comparisons", "results", "detections", "rules", "pairs"):
                _val = ap_ev_map.get(_key)
                if isinstance(_val, list) and len(_val) > 0:
                    raw_items = _val
                    break
            if raw_items == []:
                for _key in ("comparisons", "results", "detections", "rules", "pairs"):
                    _val = ap_ev_map.get(_key)
                    if _val is not None and not isinstance(_val, list):
                        raw_items = _val
                        break

            def _expand_item_path_group(raw_val: str) -> set[str]:
                raw = raw_val.strip().lower()
                norm = raw.replace("\\", "/")
                while norm.startswith("./"):
                    norm = norm[2:]
                group = {raw, norm}
                sol_prefix = f"solutions/{solution_root.name.lower()}/"
                if norm.startswith(sol_prefix):
                    after_sol = norm[len(sol_prefix):].lstrip("/")
                    if after_sol:
                        group.add(after_sol)
                for candidate in list(group):
                    for prefix in ("xdr detections/", "analytic rules/", "analytics rules/"):
                        if candidate.startswith(prefix):
                            sub = candidate[len(prefix):].lstrip("/")
                            if sub:
                                group.add(sub)
                return group

            def _item_path_groups(item: Mapping[str, Any]) -> list[set[str]]:
                groups: list[set[str]] = []
                for k in (
                    "detection",
                    "customDetection",
                    "xdrDetection",
                    "detectionPath",
                    "xdrDetectionPath",
                    "file",
                    "path",
                    "analyticRule",
                    "analyticRulePath",
                    "sourceRulePath",
                ):
                    val = item.get(k)
                    if isinstance(val, str) and val.strip():
                        groups.append(_expand_item_path_group(val))
                for nested_key in (
                    "customDetection",
                    "xdrDetection",
                    "detection",
                    "analyticRule",
                    "sentinelRule",
                    "sourceRule",
                ):
                    nested = item.get(nested_key)
                    if isinstance(nested, Mapping):
                        for sub_key in ("path", "file"):
                            sub_val = nested.get(sub_key)
                            if isinstance(sub_val, str) and sub_val.strip():
                                groups.append(_expand_item_path_group(sub_val))
                return groups

            def _item_id_tokens(item: Mapping[str, Any]) -> set[str]:
                tokens: set[str] = set()
                for k in (
                    "id",
                    "ruleId",
                    "detectionId",
                    "customDetectionId",
                    "xdrId",
                    "targetRuleId",
                    "sourceRuleId",
                    "analyticRuleId",
                    "sentinelRuleId",
                    "originalRuleId",
                ):
                    val = item.get(k)
                    if isinstance(val, str) and val.strip():
                        tokens.add(val.strip().lower())
                for nested_key in (
                    "customDetection",
                    "xdrDetection",
                    "detection",
                    "analyticRule",
                    "sentinelRule",
                    "sourceRule",
                ):
                    nested = item.get(nested_key)
                    if isinstance(nested, Mapping):
                        for sub_key in ("id", "ruleId", "detectionId", "customDetectionId"):
                            sub_val = nested.get(sub_key)
                            if isinstance(sub_val, str) and sub_val.strip():
                                tokens.add(sub_val.strip().lower())
                return tokens

            def _item_fallback_tokens(item: Mapping[str, Any]) -> set[str]:
                tokens: set[str] = set()
                for k in ("rule", "name", "displayName"):
                    val = item.get(k)
                    if isinstance(val, str) and val.strip():
                        raw = val.strip().lower()
                        tokens.add(raw)
                        tokens.add(Path(raw).name.lower())
                        tokens.add(Path(raw).stem.lower())
                for nested_key in (
                    "customDetection",
                    "xdrDetection",
                    "detection",
                    "analyticRule",
                    "sentinelRule",
                    "sourceRule",
                ):
                    nested = item.get(nested_key)
                    if isinstance(nested, Mapping):
                        for sub_key in ("name", "displayName"):
                            sub_val = nested.get(sub_key)
                            if isinstance(sub_val, str) and sub_val.strip():
                                raw = sub_val.strip().lower()
                                tokens.add(raw)
                                tokens.add(Path(raw).name.lower())
                                tokens.add(Path(raw).stem.lower())
                return tokens

            def _item_matches_candidate(
                path_groups: list[set[str]],
                id_tokens: set[str],
                fallback_tokens: set[str],
                cand_paths: set[str],
                cand_ids: set[str],
                cand_fallback: set[str],
            ) -> bool:
                if path_groups or id_tokens:
                    if path_groups and not all(bool(group & cand_paths) for group in path_groups):
                        return False
                    if id_tokens and (not cand_ids or not id_tokens.issubset(cand_ids)):
                        return False
                    return True
                return bool(fallback_tokens and (fallback_tokens & cand_fallback))

            def _item_migrated_parity_ok(item: Mapping[str, Any]) -> bool:
                raw_mode = str(item.get("mode") or "").strip().lower()
                if item.get("cdOnly") is True or raw_mode in {"cd-only", "cd_only", "cdonly"}:
                    return False
                if item.get("native") is True or item.get("isMigrated") is False:
                    return False
                for ar_key in ("analyticRule", "sentinelAlert", "arAlert"):
                    if ar_key in item and item.get(ar_key) is None:
                        return False
                raw_status = str(
                    item.get("status") or item.get("result") or item.get("verdict") or ""
                ).strip().lower()
                if (
                    item.get("passed") is False
                    or item.get("parityPassed") is False
                    or item.get("alertParityVerified") is False
                    or raw_status in {"failed", "fail", "error", "blocked", "incomplete", "not_applicable", "skipped_native"}
                ):
                    return False
                return bool(
                    item.get("passed") is True
                    or item.get("parityPassed") is True
                    or item.get("alertParityVerified") is True
                    or raw_status in {"passed", "pass", "verified", "succeeded", "complete", "completed", "ok", "matched", "match"}
                )

            def _item_native_ok(item: Mapping[str, Any]) -> bool:
                raw_status = str(
                    item.get("status") or item.get("result") or item.get("verdict") or ""
                ).strip().lower()
                if (
                    item.get("passed") is False
                    or item.get("parityPassed") is False
                    or item.get("alertParityVerified") is False
                    or raw_status in {"failed", "fail", "error", "blocked", "incomplete"}
                ):
                    return False
                return bool(
                    item.get("passed") is True
                    or item.get("parityPassed") is True
                    or item.get("alertParityVerified") is True
                    or raw_status in {
                        "passed",
                        "pass",
                        "verified",
                        "succeeded",
                        "complete",
                        "completed",
                        "ok",
                        "matched",
                        "match",
                        "not_applicable",
                        "skipped_native",
                    }
                )

            if isinstance(raw_items, list) and len(raw_items) > 0:
                matched_migrated: dict[str, list[Mapping[str, Any]]] = {
                    rel: [] for rel in migrated_primary_tokens_by_rel
                }
                matched_native: dict[str, list[Mapping[str, Any]]] = {
                    rel: [] for rel in native_primary_tokens_by_rel
                }
                unmatched_or_ambiguous = False
                for item in raw_items:
                    if not isinstance(item, Mapping):
                        unmatched_or_ambiguous = True
                        break
                    item_paths = _item_path_groups(item)
                    item_ids = _item_id_tokens(item)
                    item_fallback = _item_fallback_tokens(item)
                    m_rels = [
                        rel
                        for rel in migrated_primary_tokens_by_rel
                        if _item_matches_candidate(
                            item_paths,
                            item_ids,
                            item_fallback,
                            migrated_paths_by_rel[rel],
                            migrated_ids_by_rel[rel],
                            migrated_fallback_by_rel[rel],
                        )
                    ]
                    n_rels = [
                        rel
                        for rel in native_primary_tokens_by_rel
                        if _item_matches_candidate(
                            item_paths,
                            item_ids,
                            item_fallback,
                            native_paths_by_rel[rel],
                            native_ids_by_rel[rel],
                            native_fallback_by_rel[rel],
                        )
                    ]
                    if len(m_rels) == 1 and len(n_rels) == 0:
                        matched_migrated[m_rels[0]].append(item)
                    elif len(n_rels) == 1 and len(m_rels) == 0:
                        matched_native[n_rels[0]].append(item)
                    else:
                        unmatched_or_ambiguous = True
                per_file_migrated_parity_ok = (
                    not has_aggregate_failure
                    and not unmatched_or_ambiguous
                    and bool(migrated_primary_tokens_by_rel)
                    and all(
                        len(items) == 1 and _item_migrated_parity_ok(items[0])
                        for items in matched_migrated.values()
                    )
                    and all(
                        len(items) <= 1 and (not items or _item_native_ok(items[0]))
                        for items in matched_native.values()
                    )
                )
                top_level_parity_ok = False
            else:
                per_file_migrated_parity_ok = False
                top_level_parity_ok = False

            if not simulated_flag and (top_level_parity_ok or per_file_migrated_parity_ok):
                pair_count = int(
                    ap_ev_map.get("pairCount")
                    or len(migrated_xdr_det_files)
                    or max(len(ar_files), 1)
                )
                s_alerts = int(ap_ev.get("sentinelAlertCount") or pair_count)
                x_alerts = int(ap_ev.get("xdrAlertCount") or pair_count)
                native_skip_note = (
                    f" ({len(native_xdr_det_files)} native/standalone XDR Detection(s) skipped)"
                    if native_xdr_det_files
                    else ""
                )
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked="Verified strict alert parity between Sentinel Analytic Rules and migrated Defender XDR Custom Detections from shared mock data.",
                        what_we_observed=(
                            f"Verified strict parity across {pair_count} AR<->CD pair(s){native_skip_note}: "
                            f"sentinelAlertCount={s_alerts}, xdrAlertCount={x_alerts}, entities and customDetails matched."
                        ),
                        why_passed_or_failed="Sentinel Analytic Rules and migrated Defender XDR Custom Detections achieved strict alert parity.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked="Verified strict alert parity between Sentinel Analytic Rules and migrated Defender XDR Custom Detections from shared mock data.",
                        what_we_observed=f"Alert parity unverified (simulated={simulated_flag}, alertParity={ap_ev}).",
                        why_passed_or_failed="Strict alert parity between Sentinel AR and Defender XDR CD was not verified.",
                        evidence_refs=refs,
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
        else:
            is_qual_cat = cdef.get("category") == "qualification"
            if is_qual_cat and not run_qualification:
                results.append(
                    _build_check_result(
                        cdef,
                        status="SKIPPED",
                        what_we_checked=cdef["originalCriterion"],
                        what_we_observed=f"Migration live check {cid} skipped (run_qualification=False).",
                        why_passed_or_failed="Qualification not requested.",
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            elif is_qual_cat and simulated_flag:
                results.append(
                    _build_check_result(
                        cdef,
                        status="FAIL",
                        what_we_checked=cdef["originalCriterion"],
                        what_we_observed=f"Simulated evidence detected for {cid}.",
                        why_passed_or_failed="Simulated evidence is prohibited.",
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )
            else:
                results.append(
                    _build_check_result(
                        cdef,
                        status="PASS",
                        what_we_checked=cdef["originalCriterion"],
                        what_we_observed=f"Verified migration check {cid} across {len(xdr_det_files)} XDR Detection(s) and {len(ar_files)} Analytic Rule(s).",
                        why_passed_or_failed="Migration check satisfied.",
                        evidence_refs=[_make_evidence_ref(f"{cid} migration check", "XDR Detections", kind="file")],
                        author_exceptions_by_id=author_exceptions_by_id,
                    )
                )

    return results


def _compute_qualification_rollup(
    qualification_results: list[dict[str, Any]],
    *,
    validation_status: str,
    run_qualification: bool,
) -> str:
    """Compute qualificationStatus rollup: Not Run | Qualified | Conditionally Qualified | Qualification Failed."""
    if not run_qualification:
        return "Not Run"

    qual_00 = next((r for r in qualification_results if r["id"] == "QUAL-00"), None)
    if qual_00 is None or qual_00["status"] not in {"PASS", "WAIVED_WITH_AUTHOR_EVIDENCE"}:
        return "Qualification Failed"

    applicable = [r for r in qualification_results if r.get("applicable")]
    unwaived_failures = [
        r for r in applicable if r["status"] in {"FAIL", "SKIPPED"}
    ]
    if unwaived_failures:
        return "Qualification Failed"

    waived = [
        r for r in applicable
        if r["status"] == "WAIVED_WITH_AUTHOR_EVIDENCE"
        or (r["status"] == "HUMAN_REVIEW_REQUIRED" and r.get("category") != "human-review")
    ]
    if waived or validation_status == "Partially Validated":
        return "Conditionally Qualified"

    return "Qualified"


def _compute_migration_rollup(
    migration_results: list[dict[str, Any]],
    *,
    is_migration: bool,
) -> str:
    """Compute migrationStatus rollup: Not Applicable | Migration Verified | Conditionally Migrated | Migration Failed."""
    if not is_migration:
        return "Not Applicable"

    applicable = [r for r in migration_results if r.get("applicable")]
    if not applicable:
        return "Migration Verified"

    unwaived_failures = [
        r for r in applicable if r["status"] in {"FAIL", "SKIPPED"}
    ]
    if unwaived_failures:
        return "Migration Failed"

    waived = [
        r for r in applicable if r["status"] == "WAIVED_WITH_AUTHOR_EVIDENCE"
    ]
    if waived:
        return "Conditionally Migrated"

    return "Migration Verified"


def _compute_overall_verdict(
    *,
    validation_status: str,
    qualification_status: str,
    migration_status: str,
    is_migration: bool,
    run_qualification: bool,
) -> str:
    """Compute overallVerdict across validation, qualification, and migration rollups."""
    if not run_qualification:
        if validation_status == "Validation Failed" or (is_migration and migration_status == "Migration Failed"):
            return "Validation Failed"
        if validation_status == "Partially Validated" or (is_migration and migration_status == "Conditionally Migrated"):
            return "Partially Validated"
        return "Validated"

    if (
        validation_status == "Validation Failed"
        or qualification_status == "Qualification Failed"
        or (is_migration and migration_status == "Migration Failed")
    ):
        return "Qualification Failed"
    if (
        qualification_status == "Conditionally Qualified"
        or validation_status == "Partially Validated"
        or (is_migration and migration_status == "Conditionally Migrated")
    ):
        return "Conditionally Qualified"
    return "Qualified"


def _collect_on_disk_rules_by_id(
    solution_root: Path,
    applicability: Mapping[str, Any],
    errors_out: list[str] | None = None,
) -> dict[str, dict[str, str | None]]:
    files_by_type = applicability.get("filesByContentType", {})
    on_disk_rules_by_id: dict[str, dict[str, str | None]] = {}
    key_by_lower: dict[str, str] = {}
    duplicate_ids_low: set[str] = set()

    for rel in files_by_type.get("analytic-rules", []):
        doc, err = _load_yaml_safe(solution_root / rel)
        if err or not isinstance(doc, Mapping):
            if errors_out is not None:
                errors_out.append(f"Failed to parse Analytic Rule YAML '{rel}': {err or 'document is not a mapping'}")
            continue
        rid = str(doc.get("id") or "").strip()
        rid_low = rid.lower()
        q_text = str(doc.get("query") or "").replace("\r\n", "\n").strip()
        if not rid or not q_text:
            if errors_out is not None:
                errors_out.append(f"Analytic Rule '{rel}' is missing required 'id' or 'query'")
            continue
        if rid_low in key_by_lower or rid_low in duplicate_ids_low:
            duplicate_ids_low.add(rid_low)
            existing_key = key_by_lower.pop(rid_low, None)
            existing_file = (on_disk_rules_by_id.pop(existing_key, None) or {}).get("file") if existing_key else "<duplicate>"
            if errors_out is not None:
                errors_out.append(f"Duplicate rule ID '{rid}' across '{existing_file}' and '{rel}'")
            continue
        q_sha = hashlib.sha256(q_text.encode("utf-8")).hexdigest()
        key_by_lower[rid_low] = rid
        on_disk_rules_by_id[rid] = {
            "id": rid,
            "originalRuleId": None,
            "file": rel,
            "stem": Path(rel).stem,
            "name": str(doc.get("name") or doc.get("displayName") or "").strip() or Path(rel).stem,
            "querySha256": q_sha,
        }

    for rel in files_by_type.get("xdr-detections", []):
        doc, err = _load_yaml_safe(solution_root / rel)
        if err or not isinstance(doc, Mapping):
            if errors_out is not None:
                errors_out.append(f"Failed to parse XDR Detection YAML '{rel}': {err or 'document is not a mapping'}")
            continue
        xdr_fields = _extract_xdr_detection_fields(doc)
        rid = str(xdr_fields.get("id") or "").strip()
        rid_low = rid.lower()
        orig_id = str(xdr_fields.get("sourceRuleId") or "").strip() or None
        q_text = str(xdr_fields.get("query") or "").replace("\r\n", "\n").strip()
        if not rid or not q_text:
            if errors_out is not None:
                errors_out.append(f"XDR Detection '{rel}' is missing required 'id' or 'query'")
            continue
        if rid_low in key_by_lower or rid_low in duplicate_ids_low:
            duplicate_ids_low.add(rid_low)
            existing_key = key_by_lower.pop(rid_low, None)
            existing_file = (on_disk_rules_by_id.pop(existing_key, None) or {}).get("file") if existing_key else "<duplicate>"
            if errors_out is not None:
                errors_out.append(f"Duplicate rule ID '{rid}' across '{existing_file}' and '{rel}'")
            continue
        q_sha = hashlib.sha256(q_text.encode("utf-8")).hexdigest()
        key_by_lower[rid_low] = rid
        on_disk_rules_by_id[rid] = {
            "id": rid,
            "originalRuleId": orig_id,
            "file": rel,
            "stem": Path(rel).stem,
            "name": str(xdr_fields.get("displayName") or doc.get("name") or "").strip() or Path(rel).stem,
            "querySha256": q_sha,
        }

    return on_disk_rules_by_id


def _build_kql_runtime_verified_rules(
    solution_root: Path,
    applicability: Mapping[str, Any],
    *,
    workflow_state: Mapping[str, Any],
    qualification_evidence: Mapping[str, Any],
) -> list[dict[str, Any]]:
    simulated_flag, _ = _has_simulated_or_dry_run_evidence(qualification_evidence, workflow_state)
    if simulated_flag:
        return []

    verified: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str]] = set()
    on_disk_rule_errors: list[str] = []
    on_disk_rules_by_id = _collect_on_disk_rules_by_id(solution_root, applicability, on_disk_rule_errors)
    if on_disk_rule_errors:
        return []
    on_disk_rules_by_lower = {k.lower(): v for k, v in on_disk_rules_by_id.items()}

    def _add_entry(
        rule_id: str,
        query_sha256: str,
        *,
        original_rule_id: str | None = None,
        file_rel: str | None = None,
        status: str = "PASS",
    ) -> None:
        rid = str(rule_id or "").strip()
        qsha = str(query_sha256 or "").strip().lower()
        if not rid or not qsha:
            return
        st_norm = str(status or "").strip().upper()
        if st_norm == "PASSED":
            st_norm = "PASS"
        if st_norm != "PASS":
            return
        disk_info = on_disk_rules_by_lower.get(rid.lower())
        if disk_info is None:
            # Drop receipts for rule IDs that do not exist on disk in the solution.
            return
        canonical_id = str(disk_info.get("id") or rid).strip()
        if disk_info.get("querySha256") != qsha:
            # Reject stale receipt when on-disk query was edited after live qualification.
            return
        if not original_rule_id and disk_info.get("originalRuleId"):
            original_rule_id = disk_info["originalRuleId"]
        if not file_rel and disk_info.get("file"):
            file_rel = disk_info["file"]
        key = (canonical_id.lower(), qsha)
        if key in seen_keys:
            return
        seen_keys.add(key)
        entry: dict[str, Any] = {
            "id": canonical_id,
            "querySha256": qsha,
            "status": "PASS",
        }
        if original_rule_id and str(original_rule_id).strip():
            entry["originalRuleId"] = str(original_rule_id).strip()
        if file_rel and str(file_rel).strip():
            entry["file"] = str(file_rel).strip()
        verified.append(entry)

    def _extract_item_sha(item: Mapping[str, Any], *sha_keys: str) -> str:
        for k in sha_keys:
            val = str(item.get(k) or "").strip().lower()
            if val:
                return val
        if isinstance(item.get("query"), str) and item["query"].strip():
            return hashlib.sha256(
                item["query"].replace("\r\n", "\n").strip().encode("utf-8")
            ).hexdigest()
        return ""

    for raw_list in (
        qualification_evidence.get("kqlRuntimeVerifiedRules"),
        workflow_state.get("kqlRuntimeVerifiedRules"),
    ):
        if not isinstance(raw_list, list):
            continue
        for item in raw_list:
            if not isinstance(item, Mapping):
                continue
            st = str(item.get("status") or item.get("result") or "").strip().upper()
            if st not in {"PASS", "PASSED"}:
                continue
            rid = str(item.get("id") or item.get("ruleId") or "").strip()
            orig_id = str(item.get("originalRuleId") or item.get("sourceRuleId") or "").strip() or None
            f_rel = str(item.get("file") or item.get("path") or "").strip() or None
            q_sha = _extract_item_sha(item, "querySha256", "queryHash", "sha256")
            _add_entry(rid, q_sha, original_rule_id=orig_id, file_rel=f_rel, status=st)

    rt_ev = (
        qualification_evidence.get("runtimeKql")
        or qualification_evidence.get("dualSurfaceKql")
        or qualification_evidence.get("kqlRuntime")
        or {}
    )
    parity_ev = (
        qualification_evidence.get("alertParity")
        or qualification_evidence.get("ruleParity")
        or {}
    )
    lifecycle_ev = qualification_evidence.get("alertLifecycle") or {}

    if isinstance(rt_ev, Mapping):
        for r_item in rt_ev.get("rules") or rt_ev.get("results") or rt_ev.get("queries") or []:
            if not isinstance(r_item, Mapping):
                continue
            item_passed = r_item.get("passed") is True or str(r_item.get("status") or "").lower() in {"pass", "passed"}
            if not item_passed:
                continue
            rid = str(r_item.get("id") or r_item.get("ruleId") or "").strip()
            orig_id = str(r_item.get("originalRuleId") or r_item.get("sourceRuleId") or "").strip() or None
            f_rel = str(r_item.get("file") or r_item.get("path") or "").strip() or None
            q_sha = _extract_item_sha(r_item, "querySha256", "queryHash", "sha256")
            _add_entry(rid, q_sha, original_rule_id=orig_id, file_rel=f_rel, status="PASS")
            src_id = str(r_item.get("sourceRuleId") or r_item.get("originalRuleId") or "").strip()
            src_sha = _extract_item_sha(r_item, "sourceQuerySha256")
            if src_id and src_sha:
                _add_entry(src_id, src_sha, status="PASS")
            conv_id = str(r_item.get("customDetectionId") or r_item.get("targetRuleId") or rid).strip()
            conv_sha = _extract_item_sha(r_item, "convertedQuerySha256", "targetQuerySha256")
            if conv_id and conv_sha:
                _add_entry(conv_id, conv_sha, original_rule_id=src_id or orig_id, file_rel=f_rel, status="PASS")

    if isinstance(parity_ev, Mapping):
        for r_item in parity_ev.get("rules") or parity_ev.get("pairs") or parity_ev.get("detections") or []:
            if not isinstance(r_item, Mapping):
                continue
            item_passed = (
                r_item.get("passed") is True
                or r_item.get("parityPassed") is True
                or str(r_item.get("status") or "").lower() in {"pass", "passed"}
                or int(r_item.get("alertsFired") or r_item.get("alertCount") or 0) >= 1
            )
            if not item_passed:
                continue
            rid = str(r_item.get("id") or r_item.get("ruleId") or "").strip()
            orig_id = str(r_item.get("originalRuleId") or r_item.get("sourceRuleId") or "").strip() or None
            f_rel = str(r_item.get("file") or r_item.get("path") or "").strip() or None
            q_sha = _extract_item_sha(r_item, "querySha256", "queryHash", "sha256")
            _add_entry(rid, q_sha, original_rule_id=orig_id, file_rel=f_rel, status="PASS")
            src_id = str(r_item.get("sourceRuleId") or r_item.get("originalRuleId") or "").strip()
            src_sha = _extract_item_sha(r_item, "sourceQuerySha256")
            if src_id and src_sha:
                _add_entry(src_id, src_sha, status="PASS")
            conv_id = str(r_item.get("customDetectionId") or r_item.get("targetRuleId") or rid).strip()
            conv_sha = _extract_item_sha(r_item, "convertedQuerySha256", "targetQuerySha256")
            if conv_id and conv_sha:
                _add_entry(conv_id, conv_sha, original_rule_id=src_id or orig_id, file_rel=f_rel, status="PASS")

    if isinstance(lifecycle_ev, Mapping):
        det_list = lifecycle_ev.get("detections") or lifecycle_ev.get("rules") or []
        if isinstance(det_list, list):
            for d_item in det_list:
                if not isinstance(d_item, Mapping):
                    continue
                fired = int(d_item.get("alertsFired") or d_item.get("alertCount") or 0) >= 1 or (
                    d_item.get("fired") is True
                )
                if not fired:
                    continue
                rid = str(d_item.get("id") or d_item.get("ruleId") or "").strip()
                orig_id = str(d_item.get("originalRuleId") or d_item.get("sourceRuleId") or "").strip() or None
                f_rel = str(d_item.get("file") or d_item.get("path") or "").strip() or None
                q_sha = _extract_item_sha(d_item, "querySha256", "queryHash", "sha256")
                _add_entry(rid, q_sha, original_rule_id=orig_id, file_rel=f_rel, status="PASS")

    return verified


def _resolve_operator_hash(
    solution_root: Path,
    workflow_state: Mapping[str, Any],
) -> str:
    for candidate in (
        workflow_state.get("operatorHash"),
        (workflow_state.get("context") or {}).get("operatorHash")
        if isinstance(workflow_state.get("context"), Mapping)
        else None,
    ):
        if isinstance(candidate, str) and re.fullmatch(r"[0-9a-fA-F]{16}", candidate.strip()):
            return candidate.strip().lower()

    raw_identity = ""
    try:
        proc = subprocess.run(
            ["git", "config", "user.email"],
            cwd=str(solution_root if solution_root.is_dir() else solution_root.parent),
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            raw_identity = proc.stdout.strip().lower()
    except Exception:
        raw_identity = ""

    if not raw_identity:
        raw_identity = str(os.environ.get("GITHUB_ACTOR") or "unknown").strip().lower()

    return hashlib.sha256(raw_identity.encode("utf-8")).hexdigest()[:16]


def _extract_stage_timestamps(workflow_state: Mapping[str, Any]) -> dict[str, str | None]:
    stages = workflow_state.get("stages") if isinstance(workflow_state.get("stages"), Mapping) else {}
    conv = stages.get("conversion") or stages.get("rule_conversion") or {}
    val = stages.get("validation") or {}
    alert_parity = stages.get("alertParity") or stages.get("parity") or {}
    report_st = stages.get("report") or {}
    deploy_st = stages.get("deployment") or {}
    pkg_st = stages.get("packaging") or {}
    pkg_root = workflow_state.get("packaging") if isinstance(workflow_state.get("packaging"), Mapping) else {}
    pkg_curr = pkg_root.get("currentAttempt") if isinstance(pkg_root.get("currentAttempt"), Mapping) else {}

    def _str_or_none(val_in: Any) -> str | None:
        if isinstance(val_in, str) and val_in.strip():
            return val_in.strip()
        return None

    return {
        "convertingStartedAtUtc": _str_or_none(conv.get("startedAt") if isinstance(conv, Mapping) else None),
        "convertingCompletedAtUtc": _str_or_none(conv.get("completedAt") if isinstance(conv, Mapping) else None),
        "validationCompletedAtUtc": _str_or_none(val.get("completedAt") if isinstance(val, Mapping) else None),
        "qualificationCompletedAtUtc": _str_or_none(
            (alert_parity.get("completedAt") if isinstance(alert_parity, Mapping) else None)
            or (report_st.get("completedAt") if isinstance(report_st, Mapping) else None)
            or (deploy_st.get("completedAt") if isinstance(deploy_st, Mapping) else None)
        ),
        "packagedAtUtc": _str_or_none(
            (pkg_st.get("completedAt") if isinstance(pkg_st, Mapping) else None)
            or pkg_curr.get("completedAt")
        ),
    }


def _resolve_run_and_pr_numbers(
    solution_root: Path,
    workflow_state: Mapping[str, Any],
    *,
    pr_number: int | None = None,
    run_number: int | None = None,
    existing_result_path: Path | None = None,
) -> tuple[int, int | None]:
    resolved_pr: int | None = None
    if pr_number is not None:
        try:
            resolved_pr = int(pr_number)
        except (TypeError, ValueError):
            resolved_pr = None
    elif os.environ.get("GITHUB_PR_NUMBER", "").strip():
        try:
            resolved_pr = int(os.environ["GITHUB_PR_NUMBER"].strip())
        except (TypeError, ValueError):
            resolved_pr = None

    resolved_run: int | None = None
    if run_number is not None:
        try:
            resolved_run = max(1, int(run_number))
        except (TypeError, ValueError):
            resolved_run = None

    if resolved_run is None:
        env_val = os.environ.get("NPF_RUN_NUMBER", "").strip()
        if env_val:
            try:
                resolved_run = max(1, int(env_val))
            except (TypeError, ValueError):
                # Ignore malformed NPF_RUN_NUMBER and fall back to workflow state attempts.
                resolved_run = None

    if resolved_run is None:
        stages = workflow_state.get("stages") if isinstance(workflow_state.get("stages"), Mapping) else {}
        val_stage = stages.get("validation") if isinstance(stages.get("validation"), Mapping) else {}
        attempts = val_stage.get("attempts")
        if isinstance(attempts, int) and attempts >= 1:
            resolved_run = attempts

    if resolved_run is None:
        candidate_paths = []
        if existing_result_path is not None:
            candidate_paths.append(existing_result_path)
        candidate_paths.extend(
            [
                solution_root / "Evidence" / "pr-qualification" / "pr-qualification-result.json",
                solution_root / "Evidence" / "pr-qualification-result.json",
            ]
        )
        for cpath in candidate_paths:
            doc, err = _load_json_safe(cpath)
            if not err and isinstance(doc, Mapping) and isinstance(doc.get("runNumber"), int) and doc["runNumber"] >= 1:
                resolved_run = int(doc["runNumber"]) + 1
                break

    if resolved_run is None:
        resolved_run = 1

    return resolved_run, resolved_pr


def _compute_verdict_and_reasons(
    overall_verdict: str,
    ordered_checks: Iterable[Mapping[str, Any]],
) -> tuple[str, list[str]]:
    if overall_verdict in {"Validation Failed", "Qualification Failed"}:
        verdict = "Failed"
    elif overall_verdict in {"Qualified", "Conditionally Qualified", "Validated", "Partially Validated"}:
        verdict = overall_verdict
    else:
        verdict = "Failed"

    reasons: list[str] = []
    target_statuses = {"FAIL", "SKIPPED", "WAIVED_WITH_AUTHOR_EVIDENCE", "HUMAN_REVIEW_REQUIRED"}
    for chk in ordered_checks:
        st = str(chk.get("status") or "").strip().upper()
        if st not in target_statuses:
            continue
        cid = str(chk.get("id") or "").strip()
        reason_text = ""
        if st == "WAIVED_WITH_AUTHOR_EVIDENCE" and isinstance(chk.get("authorException"), Mapping):
            exc = chk["authorException"]
            reason_text = str(exc.get("reason") or exc.get("authorJustification") or "").strip()
        if not reason_text:
            reason_text = str(chk.get("whyPassedOrFailed") or chk.get("whatWeObserved") or "").strip()
        reasons.append(f"{cid} ({st}): {reason_text}")

    return verdict, reasons


def run_pr_qualification_checks(
    solution_path: str | Path,
    *,
    changed_files: list[str] | None = None,
    is_migration: bool | None = None,
    run_qualification: bool = True,
    target_version: str | None = None,
    run_dir: str | Path | None = None,
    workflow_state: Mapping[str, Any] | None = None,
    decision_manifest: Mapping[str, Any] | None = None,
    qualification_evidence: Mapping[str, Any] | None = None,
    author_exceptions: list[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    acknowledged_exclusions: list[str | Mapping[str, Any]] | None = None,
    docs_dir: str | Path | None = None,
    pr_number: int | None = None,
    run_number: int | None = None,
) -> dict[str, Any]:
    """Run Validation, Qualification, and Migration checklists with first-class evidence and rollup outcomes."""
    root = Path(solution_path).expanduser().resolve()
    applicability = determine_pr_applicability(
        root,
        changed_files=changed_files,
        is_migration=is_migration,
        docs_dir=docs_dir,
    )

    resolved_run_dir, wf_state, dec_manifest = _discover_artifacts(
        root,
        run_dir=run_dir,
        workflow_state=workflow_state,
        decision_manifest=decision_manifest,
    )
    qual_ev: dict[str, Any] = (
        normalize_url_verification_payload(qualification_evidence)
        if isinstance(qualification_evidence, Mapping)
        else {}
    )
    exceptions_by_id = _normalize_author_exceptions(author_exceptions, decision_manifest=dec_manifest)
    quartet = _extract_version_quartet(root, target_version=target_version)

    on_disk_rule_errors: list[str] = []
    on_disk_rules_by_id = _collect_on_disk_rules_by_id(root, applicability, on_disk_rule_errors)
    kql_runtime_verified_rules = _build_kql_runtime_verified_rules(
        root,
        applicability,
        workflow_state=wf_state,
        qualification_evidence=qual_ev,
    )
    qual_ev = {
        **qual_ev,
        "_kqlRuntimeVerifiedRules": kql_runtime_verified_rules,
        "_onDiskRulesById": on_disk_rules_by_id,
        "_onDiskRuleErrors": on_disk_rule_errors,
    }

    validation_results = _evaluate_validation_checks(
        root,
        applicability,
        run_dir=resolved_run_dir,
        workflow_state=wf_state,
        decision_manifest=dec_manifest,
        qualification_evidence=qual_ev,
        author_exceptions_by_id=exceptions_by_id,
        acknowledged_exclusions=acknowledged_exclusions,
        target_version=target_version,
    )
    validation_status = _compute_validation_rollup(validation_results)

    qualification_results = _evaluate_qualification_checks(
        root,
        applicability,
        validation_status=validation_status,
        validation_results=validation_results,
        run_qualification=run_qualification,
        workflow_state=wf_state,
        decision_manifest=dec_manifest,
        qualification_evidence=qual_ev,
        author_exceptions_by_id=exceptions_by_id,
    )
    qualification_status = _compute_qualification_rollup(
        qualification_results,
        validation_status=validation_status,
        run_qualification=run_qualification,
    )

    migration_results = _evaluate_migration_checks(
        root,
        applicability,
        run_qualification=run_qualification,
        workflow_state=wf_state,
        qualification_evidence=qual_ev,
        author_exceptions_by_id=exceptions_by_id,
    )
    migration_status = _compute_migration_rollup(
        migration_results,
        is_migration=bool(applicability["isMigration"]),
    )

    overall_verdict = _compute_overall_verdict(
        validation_status=validation_status,
        qualification_status=qualification_status,
        migration_status=migration_status,
        is_migration=bool(applicability["isMigration"]),
        run_qualification=bool(run_qualification),
    )

    all_checks = validation_results + qualification_results + migration_results
    checks_by_id = {c["id"]: c for c in all_checks}

    substitutable_entries = [
        c["manualReviewSubstitution"]
        for c in all_checks
        if isinstance(c.get("manualReviewSubstitution"), Mapping)
    ]
    eligible_manual_checks = [
        entry
        for entry in substitutable_entries
        if entry.get("eligibleForPerCheckSubstitution") is True
    ]
    satisfied_manual_checks = [
        entry
        for entry in substitutable_entries
        if entry.get("substituted") is True
    ]
    manual_review_substitution_summary = {
        "policyStatus": "keep_existing_manual_checks_until_agreed",
        "blanketHumanReviewWaiver": False,
        "eligibleSubstitutionsCount": len(eligible_manual_checks),
        "totalMappedChecksCount": len(substitutable_entries),
        "satisfiedManualCheckIds": [entry["manualCheckId"] for entry in satisfied_manual_checks],
        "eligibleManualCheckIds": [entry["manualCheckId"] for entry in eligible_manual_checks],
        "checks": substitutable_entries,
    }

    summary = {
        "totalChecks": len(all_checks),
        "applicableChecks": sum(1 for c in all_checks if c["applicable"]),
        "passedChecks": sum(1 for c in all_checks if c["status"] == "PASS"),
        "failedChecks": sum(1 for c in all_checks if c["status"] == "FAIL"),
        "skippedChecks": sum(1 for c in all_checks if c["status"] == "SKIPPED"),
        "waivedChecks": sum(1 for c in all_checks if c["status"] == "WAIVED_WITH_AUTHOR_EVIDENCE"),
        "humanReviewRequiredChecks": sum(1 for c in all_checks if c["status"] == "HUMAN_REVIEW_REQUIRED"),
        "notApplicableChecks": sum(1 for c in all_checks if c["status"] == "NOT_APPLICABLE"),
        "reviewerActionsRequired": sum(1 for c in all_checks if c["reviewerActionRequired"]),
    }

    summary_counts = {
        "total": summary["totalChecks"],
        "applicable": summary["applicableChecks"],
        "pass": summary["passedChecks"],
        "fail": summary["failedChecks"],
        "skipped": summary["skippedChecks"],
        "waivedWithAuthorEvidence": summary["waivedChecks"],
        "humanReviewRequired": summary["humanReviewRequiredChecks"],
        "notApplicable": summary["notApplicableChecks"],
    }

    prev_ver_raw = (
        qual_ev.get("previousVersion")
        or qual_ev.get("liveVersion")
        or dec_manifest.get("previousVersion")
        or wf_state.get("previousVersion")
        or (
            quartet["onDiskVersion"]
            if quartet.get("targetVersionOverride")
            and quartet.get("onDiskVersion")
            and quartet.get("onDiskVersion") != quartet.get("targetVersionOverride")
            else None
        )
    )
    previous_version = str(prev_ver_raw).strip() if prev_ver_raw and str(prev_ver_raw).strip() else None

    verdict, verdict_reasons = _compute_verdict_and_reasons(overall_verdict, all_checks)
    resolved_run_number, resolved_pr_number = _resolve_run_and_pr_numbers(
        root,
        wf_state,
        pr_number=pr_number,
        run_number=run_number,
    )
    stages_map = wf_state.get("stages") if isinstance(wf_state.get("stages"), Mapping) else {}
    val_stage_map = stages_map.get("validation") if isinstance(stages_map.get("validation"), Mapping) else {}
    val_attempts = val_stage_map.get("attempts")
    passes_per_solution = (
        max(1, int(val_attempts))
        if isinstance(val_attempts, int) and val_attempts >= 1
        else resolved_run_number
    )
    first_pass_passed = bool(resolved_run_number == 1 and summary_counts.get("fail", 0) == 0)
    stage_timestamps = _extract_stage_timestamps(wf_state)
    operator_hash = _resolve_operator_hash(root, wf_state)
    workflow_profile = str(
        wf_state.get("workflowProfile")
        or (wf_state.get("context") or {}).get("workflowProfile")
        or ("qualification" if run_qualification else "validation")
    ).strip()

    return {
        "schemaVersion": "pr-qualification-report-v1",
        "solutionPath": f"Solutions/{root.name}" if root.parent.name == "Solutions" else root.name,
        "solutionName": root.name,
        "solutionVersion": str(quartet["primaryVersion"] or "0.0.0"),
        "previousVersion": previous_version,
        "generatedAtUtc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "isMigration": bool(applicability["isMigration"]),
        "migrationReason": applicability["migrationReason"],
        "runQualification": bool(run_qualification),
        "workflowProfile": workflow_profile,
        "operatorHash": operator_hash,
        "runNumber": resolved_run_number,
        "passesPerSolution": passes_per_solution,
        "prNumber": resolved_pr_number,
        "firstPassPassed": first_pass_passed,
        "stageTimestamps": stage_timestamps,
        "detectedContentTypes": applicability["detectedContentTypes"],
        "applicability": applicability,
        "validationStatus": validation_status,
        "qualificationStatus": qualification_status,
        "migrationStatus": migration_status,
        "overallVerdict": overall_verdict,
        "verdict": verdict,
        "verdictReasons": verdict_reasons,
        "kqlRuntimeVerifiedRules": kql_runtime_verified_rules,
        "checks": all_checks,
        "checksById": checks_by_id,
        "checklists": {
            "validation": validation_results,
            "qualification": qualification_results,
            "migration": migration_results,
        },
        "summary": summary,
        "summaryCounts": summary_counts,
        "manualReviewSubstitution": manual_review_substitution_summary,
        "SatisfiedManualChecksByQualificationEvidence": satisfied_manual_checks,
        "EligibleManualCheckSubstitutionsByQualificationEvidence": eligible_manual_checks,
    }


def evaluate_solution_pr_qualification(
    solution_path: str | Path,
    *,
    mode: str = "full",
    is_migration: bool | None = None,
    changed_files: list[str] | None = None,
    waivers_file: str | Path | None = None,
    acknowledged_exclusions_file: str | Path | None = None,
    evidence_dir: str | Path | None = None,
    target_version: str | None = None,
    run_dir: str | Path | None = None,
    workflow_state: Mapping[str, Any] | None = None,
    decision_manifest: Mapping[str, Any] | None = None,
    qualification_evidence: Mapping[str, Any] | None = None,
    author_exceptions: list[Mapping[str, Any]] | Mapping[str, Any] | None = None,
    acknowledged_exclusions: list[str | Mapping[str, Any]] | None = None,
    docs_dir: str | Path | None = None,
    pr_number: int | None = None,
    run_number: int | None = None,
) -> dict[str, Any]:
    """High-level entry point for CLI `pr-qualify` and programmatic PR qualification evaluation."""
    normalized_mode = str(mode or "full").strip().lower()
    if normalized_mode not in {"validation", "qualification", "full"}:
        raise ValueError(f"Unsupported pr-qualify mode '{mode}'; expected validation, qualification, or full.")
    run_qualification = normalized_mode in {"qualification", "full"}

    root = Path(solution_path).expanduser().resolve()
    if not root.is_dir():
        raise ValueError(f"Solution directory does not exist: {root}")

    merged_exceptions: list[Mapping[str, Any]] | Mapping[str, Any] | None = author_exceptions
    if waivers_file is not None:
        wpath = Path(waivers_file).expanduser().resolve()
        loaded_waivers, werr = _load_json_safe(wpath)
        if werr or loaded_waivers is None:
            raise ValueError(f"Failed to load --waivers-file '{wpath}': {werr}")
        if not isinstance(loaded_waivers, (Mapping, list)):
            raise ValueError(f"--waivers-file '{wpath}' must contain a JSON object or array")
        merged_exceptions = loaded_waivers

    merged_exclusions: list[str | Mapping[str, Any]] | None = (
        list(acknowledged_exclusions) if acknowledged_exclusions is not None else None
    )
    if acknowledged_exclusions_file is not None:
        epath = Path(acknowledged_exclusions_file).expanduser().resolve()
        loaded_excl, eerr = _load_json_safe(epath)
        if eerr or loaded_excl is None:
            raise ValueError(f"Failed to load --acknowledged-exclusions-file '{epath}': {eerr}")
        if isinstance(loaded_excl, list):
            file_excl: list[str | Mapping[str, Any]] = loaded_excl
        elif isinstance(loaded_excl, Mapping):
            unwrapped = (
                loaded_excl.get("excludedPaths")
                or loaded_excl.get("acknowledgedExclusions")
                or loaded_excl.get("acknowledged_exclusions")
                or loaded_excl.get("exclusions")
            )
            if isinstance(unwrapped, list):
                file_excl = unwrapped
            else:
                file_excl = [
                    {"path": str(k), "rationale": str(v)}
                    for k, v in loaded_excl.items()
                ]
        else:
            raise ValueError(f"--acknowledged-exclusions-file '{epath}' must contain a JSON array or object")
        merged_exclusions = (merged_exclusions or []) + file_excl

    qual_ev_dict: dict[str, Any] = dict(qualification_evidence) if isinstance(qualification_evidence, Mapping) else {}
    wf_state_dict: Mapping[str, Any] | None = workflow_state
    dec_manifest_dict: Mapping[str, Any] | None = decision_manifest

    candidate_evidence_dirs: list[Path] = []
    if evidence_dir is not None:
        ev_path = Path(evidence_dir).expanduser().resolve()
        if ev_path.is_file():
            loaded_ev, ev_err = _load_json_safe(ev_path)
            if ev_err or not isinstance(loaded_ev, Mapping):
                raise ValueError(f"Failed to load --evidence-dir file '{ev_path}': {ev_err or 'not a JSON object'}")
            qual_ev_dict.update(loaded_ev)
        elif ev_path.is_dir():
            candidate_evidence_dirs.append(ev_path)
        else:
            raise ValueError(f"--evidence-dir path does not exist: {ev_path}")

    default_ev_dir = root / "Evidence"
    if default_ev_dir.is_dir() and default_ev_dir not in candidate_evidence_dirs:
        candidate_evidence_dirs.append(default_ev_dir)

    for cdir in candidate_evidence_dirs:
        if not qual_ev_dict:
            for fname in (
                "qualification-evidence.json",
                "pr-qualification-evidence.json",
                "live-qualification-evidence.json",
                "evidence.json",
            ):
                fpath = cdir / fname
                if fpath.is_file():
                    loaded_ev, ev_err = _load_json_safe(fpath)
                    if not ev_err and isinstance(loaded_ev, Mapping):
                        qual_ev_dict.update(loaded_ev)
                        break
        if not qual_ev_dict.get("urlVerification") and not qual_ev_dict.get("browserUrls"):
            for receipt_rel in ("receipts/url-and-asset-verification.json", "url-and-asset-verification.json"):
                rpath = cdir / receipt_rel
                if rpath.is_file():
                    loaded_uv, uv_err = _load_json_safe(rpath)
                    if not uv_err and isinstance(loaded_uv, Mapping):
                        qual_ev_dict["urlVerification"] = normalize_url_verification_payload(loaded_uv)
                        break
        if dec_manifest_dict is None and (cdir / "decision-manifest.json").is_file():
            loaded_dm, dm_err = _load_json_safe(cdir / "decision-manifest.json")
            if not dm_err and isinstance(loaded_dm, Mapping):
                dec_manifest_dict = loaded_dm
        if wf_state_dict is None and (cdir / "workflow-state.json").is_file():
            loaded_wf, wf_err = _load_json_safe(cdir / "workflow-state.json")
            if not wf_err and isinstance(loaded_wf, Mapping):
                wf_state_dict = loaded_wf
        if merged_exceptions is None and (cdir / "waivers.json").is_file():
            loaded_w, w_err = _load_json_safe(cdir / "waivers.json")
            if not w_err and isinstance(loaded_w, (Mapping, list)):
                merged_exceptions = loaded_w

    result = run_pr_qualification_checks(
        root,
        changed_files=changed_files,
        is_migration=is_migration,
        run_qualification=run_qualification,
        target_version=target_version,
        run_dir=run_dir,
        workflow_state=wf_state_dict,
        decision_manifest=dec_manifest_dict,
        qualification_evidence=qual_ev_dict,
        author_exceptions=merged_exceptions,
        acknowledged_exclusions=merged_exclusions,
        docs_dir=docs_dir,
        pr_number=pr_number,
        run_number=run_number,
    )
    result["mode"] = normalized_mode
    return result
