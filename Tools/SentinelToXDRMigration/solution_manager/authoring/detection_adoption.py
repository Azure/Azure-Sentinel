"""Approval-bound evidence for unchanged, reviewed source-derived detections.

Adoption is not reconversion, runtime validation or an authorization to deploy.
"""
from __future__ import annotations

import json
import subprocess

import yaml

from solution_manager.authoring.workbook_publication import digest
from solution_manager.core.artifacts import artifact_path
from solution_manager.migration.converter import (
    solution_paths, validate_document, xdr_detection_files, yaml_files,
)
from solution_manager.migration.workbooks import _load_json, _path, _root, _sha, _solution_data, _write
from solution_manager.packaging.packaging import package_input_file_hashes

MODE = "reviewed-existing-detections-v1"


def _snapshot(solution):
    from solution_manager.core.workflow import _load
    from solution_manager.migration import workbook_workflow

    root = _root(solution)
    state_path, state = _load(root)
    if (state["context"].get("workflowProfile") != "authoring"
            or state["context"].get("profileSelectionConfirmed") is not True
            or state.get("authoring")):
        raise ValueError("Detection adoption requires an explicit, non-YOLO Authoring run.")
    inputs = package_input_file_hashes(root)
    _, analytic, output = solution_paths(root)
    sources = yaml_files(analytic)
    if not sources:
        raise ValueError("Detection adoption requires a nonempty complete source-rule inventory.")
    data = _solution_data(root)
    source_selection = data.get("Analytic Rules")
    target_selection = data.get("XDR Detections")
    expected_sources = [path.relative_to(root).as_posix() for path in sources]
    expected_targets = ["XDR Detections/" + path.relative_to(analytic).as_posix() for path in sources]
    for selected, expected in ((source_selection, expected_sources), (target_selection, expected_targets)):
        if not isinstance(selected, list) or sorted(selected) != sorted(expected):
            raise ValueError("Adoption requires exact, complete source and detection selections without duplicates.")
    if {path.relative_to(root).as_posix() for path in xdr_detection_files(output)} != set(expected_targets):
        raise ValueError("Adoption cannot omit extra, native or unselected detections.")
    rows, artifacts, source_ids, target_ids = [], {}, set(), set()
    for source_relative, target_relative in zip(expected_sources, expected_targets):
        source_raw = _path(root, source_relative).read_bytes()
        target_raw = _path(root, target_relative).read_bytes()
        source = yaml.safe_load(source_raw.decode("utf-8-sig"))
        target = yaml.safe_load(target_raw.decode("utf-8-sig"))
        if not isinstance(source, dict) or not isinstance(target, dict):
            raise ValueError("Adoption source and target YAML must be objects.")
        errors = validate_document(target)
        if errors:
            raise ValueError(target_relative + ": " + "; ".join(errors))
        provenance = target.get("contentProvenance") or {}
        conversion = provenance.get("conversion") or {}
        historical_source = provenance.get("source") or {}
        scope = conversion.get("reviewScope") or {}
        source_query = source.get("query")
        query = target["properties"]["queryCondition"]["queryText"]
        if not isinstance(source_query, str) or not source_query.strip():
            raise ValueError("Adoption requires an actual nonempty source query.")
        source_id = source.get("id")
        target_id = target["properties"]["id"]
        if (not isinstance(source_id, str) or source_id.casefold() in source_ids
                or target_id.casefold() in target_ids):
            raise ValueError("Adoption requires unambiguous unique source and target identities.")
        source_ids.add(source_id.casefold())
        target_ids.add(target_id.casefold())
        source_hash = _sha(yaml.safe_dump(source, sort_keys=True, allow_unicode=True).encode("utf-8"))
        if (historical_source.get("path") != source_relative
                or historical_source.get("id") != source_id
                or historical_source.get("version") != source.get("version")
                or historical_source.get("querySha256") != _sha(source_query.encode("utf-8"))
                or scope.get("sourceDocumentSha256") != source_hash
                or scope.get("targetQuerySha256") != _sha(query.encode("utf-8"))
                or target_id != "xdr-" + source_id
                or target["properties"].get("status") != "disabled"
                or conversion.get("status") != "converted"
                or conversion.get("reviewRequired") is not False
                or conversion.get("errors") not in ([], None)
                or provenance.get("dependencyReviewRequired") is not False
                or target.get("requiredDataConnectors") != source.get("requiredDataConnectors")):
            raise ValueError(target_relative + ": current source/provenance, disabled status and resolved reviews required.")
        rows.append({
            "sourceRelativePath": source_relative, "outputRelativePath": target_relative,
            "sourceId": source_id, "targetId": target_id,
            "sourceSha256": _sha(source_raw), "outputSha256": _sha(target_raw),
            "sourceQuerySha256": _sha(source_query.encode("utf-8")),
            "targetQuerySha256": _sha(query.encode("utf-8")),
            "version": target["version"], "displayName": target["properties"]["displayName"],
        })
        artifacts[source_relative] = source_raw.decode("utf-8")
        artifacts[target_relative] = target_raw.decode("utf-8")
    workbook_artifacts = {}
    if workbook_workflow.enabled(state):
        workbook_workflow.verify_inventory(root, state)
        workbook_artifacts = workbook_workflow.bind_conversion(root, state)
        from solution_manager.authoring.workbook_publication import publication_errors
        from solution_manager.migration.workbooks import _document, selected_workbook_files
        for path in selected_workbook_files(root):
            errors = publication_errors(root, _document(path))
            if errors:
                raise ValueError("Current workbook authoring evidence required: " + "; ".join(errors))
    if package_input_file_hashes(root) != inputs:
        raise ValueError("Adoption inputs changed during inspection.")
    plan = {
        "format": MODE, "runId": state["runId"], "inputs": inputs,
        "inventory": rows, "workbookArtifacts": workbook_artifacts,
        "newlyConverted": 0, "retained": len(rows),
        "actor": "", "reference": "", "decision": None,
    }
    return root, state_path, state, plan, artifacts


def plan_detection_adoption(solution):
    return _snapshot(solution)[3]


def _check_review(plan, review):
    if not isinstance(review, dict) or set(review) != set(plan):
        raise ValueError("Detection adoption review requires exactly the current plan fields.")
    if review["decision"] != "accept" or any(
        not isinstance(review[key], str) or not review[key].strip() for key in ("actor", "reference")
    ):
        raise ValueError("Detection adoption requires explicit actor/reference/accept authorization.")
    if any(review[key] != plan[key] for key in plan if key not in ("actor", "reference", "decision")):
        raise ValueError("Detection adoption inputs changed; obtain a fresh hash-bound review.")


def review_detection_adoption(solution, review):
    plan = plan_detection_adoption(solution)
    _check_review(plan, review)
    return {"valid": True, "runId": plan["runId"], "retained": plan["retained"],
            "newlyConverted": 0, "runtimeQualified": False}


def _private_path(root, relative):
    if not relative.startswith("Logs/"):
        raise ValueError("Detection adoption evidence must remain under ignored Logs.")
    path = _path(root, relative)
    probe = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True)
    if probe.returncode == 0:
        tracked = subprocess.run(["git", "-C", str(root), "ls-files", "--", str(path)],
                                 capture_output=True, text=True, check=True)
        ignored = subprocess.run(["git", "-C", str(root), "check-ignore", "--quiet", str(path)],
                                 capture_output=True)
        if tracked.stdout.strip() or ignored.returncode:
            raise ValueError("Detection adoption evidence must be untracked and gitignored.")
    return path


def _manifest(root, plan, receipt_reference, receipt_sha):
    rows = [{
        "source": str(_path(root, row["sourceRelativePath"])),
        "output": str(_path(root, row["outputRelativePath"])),
        "sourceRelativePath": row["sourceRelativePath"], "outputRelativePath": row["outputRelativePath"],
        "displayName": row["displayName"], "status": "converted", "retained": True,
        "reviewRequired": False, "reviewReasons": [], "errors": [], "warnings": [],
        "informational": ["Existing reviewed conversion retained unchanged; not a new conversion or runtime qualification."],
    } for row in plan["inventory"]]
    return {
        "solution": str(root), "evidenceMode": MODE,
        "adoptionReceipt": receipt_reference, "adoptionReceiptSha256": receipt_sha,
        "scope": {"kind": "solution", "ruleIds": [], "sourceTotal": len(rows), "selectedTotal": len(rows)},
        "total": len(rows), "converted": len(rows), "newlyConverted": 0, "retained": len(rows),
        "excluded": 0, "needsReview": 0, "reviewRequired": 0, "conflicts": 0,
        "results": rows, "standaloneCustomDetections": [],
    }


def verify_adoption_manifest(solution, manifest):
    root, _, _, plan, artifacts = _snapshot(solution)
    reference = manifest.get("adoptionReceipt")
    if not isinstance(reference, str):
        raise ValueError("Detection adoption manifest requires its current private receipt.")
    raw = _private_path(root, reference).read_bytes()
    if _sha(raw) != manifest.get("adoptionReceiptSha256"):
        raise ValueError("Detection adoption receipt changed.")
    receipt = _load_json(raw)
    _check_review(plan, receipt["review"])
    if receipt["artifacts"] != artifacts or receipt["format"] != MODE:
        raise ValueError("Detection adoption original evidence changed.")
    if manifest != _manifest(root, plan, reference, _sha(raw)):
        raise ValueError("Detection adoption manifest differs from its reviewed complete inventory.")


def apply_detection_adoption(solution, review):
    from solution_manager.core.workflow import _load, _state_writer_lock

    root = _root(solution)
    with _state_writer_lock(root):
        root, state_path, state, plan, artifacts = _snapshot(root)
        _check_review(plan, review)
        if (state["stages"]["discovery"]["status"] != "passed"
                or state["stages"]["conversion"]["status"] != "running"):
            raise ValueError("Pass Discovery and start Conversion before applying detection adoption.")
        manifest_path = artifact_path(root, "manifest.json")
        previous = manifest_path.read_bytes() if manifest_path.exists() else None
        historical = {}
        for name in ("manifest.json", "transformation-report.html"):
            path = artifact_path(root, name)
            if path.is_symlink():
                raise ValueError("Refusing symlink adoption history.")
            if path.is_file():
                raw = path.read_bytes()
                historical[name] = {"sha256": _sha(raw), "artifact": raw.decode("utf-8")}
        receipt = {"format": MODE, "review": review, "artifacts": artifacts, "historicalEvidence": historical}
        receipt_raw = (json.dumps(receipt, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        reference = (state_path.parent / "detection-adoptions" / (digest(review) + ".json")).relative_to(root).as_posix()
        receipt_path = _private_path(root, reference)
        receipt_path.parent.mkdir(parents=True, exist_ok=True)
        if receipt_path.exists():
            if receipt_path.read_bytes() != receipt_raw:
                raise ValueError("Existing adoption receipt differs; refusing to replace historical evidence.")
        else:
            _write(receipt_path, receipt_raw, None)
        if plan_detection_adoption(root) != plan or _load(root)[1] != state:
            raise ValueError("Detection adoption inputs or workflow changed before commit.")
        manifest = _manifest(root, plan, reference, _sha(receipt_raw))
        manifest_raw = (json.dumps(manifest, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
        _write(manifest_path, manifest_raw, previous)
        return {**manifest, "runtimeQualified": False,
                "workflowArtifacts": {
                    "manifest": manifest_path.relative_to(root).as_posix(),
                    "manifestSha256": _sha(manifest_raw), **plan["workbookArtifacts"],
                }}
