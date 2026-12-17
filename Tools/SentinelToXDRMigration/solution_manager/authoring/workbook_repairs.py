"""Explicit, hash-bound repairs of source-bound legacy workbook candidates."""
from __future__ import annotations

import json

from solution_manager.migration._workbook_core import workbook
from solution_manager.authoring.native_workbooks import _canonical_payload_sha256
from solution_manager.authoring.workbook_publication import _receipt_path, source_evidence
from solution_manager.authoring.workbook_updates import _read_external, _reverse
from solution_manager.migration.workbooks import (
    _document, _guid, _load_json, _path, _root, _sha, _write,
    convert_workbooks, selected_workbook_files, validate_workbooks,
)


def _layout(document):
    layout = {}

    def visit(value, path=()):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in ("items", "parameters") and isinstance(child, list):
                    layout[path + (key,)] = [
                        {field: item[field] for field in ("id", "name", "type") if field in item}
                        if isinstance(item, dict) else item for item in child
                    ]
                visit(child, path + (key,))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                visit(child, path + (index,))

    visit({key: value for key, value in document.items()
           if key not in ("contentProvenance", "xdrMetadata")})
    return layout


def _proposal(solution, content, config_path):
    root = _root(solution)
    path = _path(root, content)
    if path not in selected_workbook_files(root):
        raise ValueError("Repair requires an explicitly selected XDR workbook.")
    raw = path.read_bytes()
    original = _document(path)
    provenance = original.get("contentProvenance")
    if (not isinstance(provenance, dict) or "format" in provenance
            or "origin" in provenance or "authoredReview" in provenance
            or not isinstance(provenance.get("source"), dict)
            or not isinstance(provenance.get("conversion"), dict)):
        raise ValueError("Repair requires a source-bound legacy converted workbook, not public/native/edited content.")
    config_raw, config = _read_external(config_path)
    preview = convert_workbooks(root, config=config, plan_only=True)
    proposed_raw = preview["proposedDocuments"].get(content)
    if proposed_raw is None:
        raise ValueError("No deterministic source workbook maps to the repair selection.")
    proposed = _load_json(proposed_raw)
    expected_source = proposed["contentProvenance"]["source"]
    if any(provenance["source"].get(key) != expected_source[key] for key in ("path", "sha256")):
        raise ValueError("Legacy source binding is missing or stale; repair cannot rebind sources.")
    metadata = original.get("xdrMetadata", {})
    if (metadata.get("contentId") != proposed["xdrMetadata"]["contentId"]
            or _guid(metadata.get("instanceId")) is None):
        raise ValueError("Repair cannot change canonical content identity or infer a missing instance identity.")
    result = next(row for row in preview["results"] if row["outputRelativePath"] == content)
    blockers = [row["message"] for row in result["issues"] if row["code"] != "output-conflict"]
    unchanged = _canonical_payload_sha256(original) == _canonical_payload_sha256(proposed)
    if (_layout(original) != _layout(proposed)
            or {q["path"] for q in workbook.query_surfaces(original)}
            != {q["path"] for q in workbook.query_surfaces(proposed)}):
        blockers.append("Repair cannot discard or reorder panels, parameters or query surfaces.")
    validation = validate_workbooks(root, _documents=[(path, proposed)])
    blockers.extend(error for row in validation["results"] for error in row["errors"])
    changes = _reverse(original, proposed)
    plan = {
        "format": "legacy-workbook-repair-v1", "content": content,
        "inputSha256": _sha(raw), "configSha256": _sha(config_raw),
        "source": expected_source, "outputSha256": _sha(proposed_raw.encode("utf-8")),
        "payloadUnchanged": unchanged,
        "changes": changes,
        "payloadDecisions": [
            {"path": change["path"], "decision": None}
            for change in changes if change["path"][0] not in ("contentProvenance", "xdrMetadata")
        ],
        "blockers": sorted(set(blockers)),
        "actor": "", "reference": "", "decision": None,
    }
    return root, path, raw, original, config_raw, proposed_raw.encode("utf-8"), plan


def plan_workbook_repair(solution, content, config_path):
    return _proposal(solution, content, config_path)[-1]


def apply_workbook_repair(solution, content, config_path, review):
    root, path, raw, original, config_raw, proposed_raw, plan = _proposal(
        solution, content, config_path)
    if not isinstance(review, dict) or set(review) != set(plan):
        raise ValueError("Repair review requires exactly the current plan fields.")
    if review["decision"] != "accept" or any(
        not isinstance(review[key], str) or not review[key].strip()
        for key in ("actor", "reference")
    ):
        raise ValueError("Repair requires explicit actor/reference/accept authorization.")
    if any(review[key] != plan[key] for key in plan
           if key not in ("actor", "reference", "decision", "payloadDecisions")):
        raise ValueError("Repair inputs/proposal changed; obtain a fresh hash-bound review.")
    expected_decisions = [{**row, "decision": "accept"} for row in plan["payloadDecisions"]]
    if review["payloadDecisions"] != expected_decisions:
        raise ValueError("Every exact payload delta requires a separate accept decision.")
    if plan["blockers"]:
        raise ValueError("Repair is blocked: " + "; ".join(plan["blockers"]))
    source_artifacts = source_evidence(root, original)
    source = plan["source"]
    if source["path"] not in source_artifacts:
        raise ValueError("Exact historical source bytes must be available before repair.")
    # This receipt is deliberately not a public authoring or managed-output receipt.
    receipt_path = _receipt_path(root, {"legacyWorkbookRepair": review})
    receipt = {
        "format": plan["format"], "review": review,
        "inputArtifact": raw.decode("utf-8"), "sourceArtifacts": source_artifacts,
        "configArtifact": config_raw.decode("utf-8"),
        "outputArtifact": proposed_raw.decode("utf-8"),
    }
    receipt_raw = (json.dumps(receipt, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    if receipt_path.exists():
        if receipt_path.read_bytes() != receipt_raw:
            raise ValueError("Existing repair evidence differs; refusing to replace it.")
    else:
        _write(receipt_path, receipt_raw, None)
    if plan_workbook_repair(root, content, config_path) != plan:
        raise ValueError("Repair inputs changed before commit; obtain a fresh review.")
    _write(path, proposed_raw, raw)
    return {"path": content, "sha256": _sha(proposed_raw),
            "localReceipt": str(receipt_path), "runtimeQualified": False,
            "nextStep": "Run normal conversion and explicit publication review; packaging gates remain required."}
