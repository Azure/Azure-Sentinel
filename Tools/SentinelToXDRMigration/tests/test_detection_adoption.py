import hashlib
import json

import pytest
import yaml

from solution_manager.authoring import detection_adoption as adoption
from solution_manager.core.artifacts import conversion_scope, using_run
from solution_manager.core.workflow import (
    complete_workflow_stage, initialize_workflow, start_workflow_stage,
)
from solution_manager.migration.converter import convert_solution, validate_solution
from test_converter import RULE


@pytest.fixture
def adoption_case(tmp_path):
    root = tmp_path / "Sample"
    (root / "Analytic Rules").mkdir(parents=True)
    (root / "Data").mkdir()
    (root / "Analytic Rules/SampleRule.yaml").write_text(RULE, encoding="utf-8")
    (root / "Data/Solution_Sample.json").write_text(json.dumps({
        "Version": "3.3.0", "Analytic Rules": ["Analytic Rules/SampleRule.yaml"],
        "XDR Detections": ["XDR Detections/SampleRule.yaml"],
    }))
    initialized = initialize_workflow(root, workflow_profile="authoring", version_bump="none")
    with using_run(root, initialized["runId"]):
        convert_solution(root)
        target = root / "XDR Detections/SampleRule.yaml"
        target.write_bytes(target.read_bytes() + b"\n")
        assert convert_solution(root)["conflicts"] == 1
        yield root


def accepted(plan):
    return {**plan, "actor": "reviewer", "reference": "review-123", "decision": "accept"}


def start_conversion(root):
    start_workflow_stage(root, "discovery")
    complete_workflow_stage(root, "discovery", status="passed")
    start_workflow_stage(root, "conversion")


def test_adoption_retains_bytes_archives_old_evidence_and_passes_ordinary_offline_gates(adoption_case):
    root = adoption_case
    before = {path.relative_to(root).as_posix(): path.read_bytes()
              for path in root.rglob("*") if path.is_file()}
    plan = adoption.plan_detection_adoption(root)
    assert before == {path.relative_to(root).as_posix(): path.read_bytes()
                      for path in root.rglob("*") if path.is_file()}
    assert adoption.review_detection_adoption(root, accepted(plan))["valid"]
    start_conversion(root)
    result = adoption.apply_detection_adoption(root, accepted(plan))
    for path in (*root.joinpath("Analytic Rules").glob("*.yaml"), *root.joinpath("XDR Detections").glob("*.yaml")):
        assert path.read_bytes() == before[path.relative_to(root).as_posix()]
    receipt = json.loads((root / result["adoptionReceipt"]).read_bytes())
    old_manifest = next(raw for name, raw in before.items() if name.endswith("/manifest.json"))
    assert receipt["historicalEvidence"]["manifest.json"]["artifact"].encode() == old_manifest
    assert receipt["artifacts"]["XDR Detections/SampleRule.yaml"].encode() == before["XDR Detections/SampleRule.yaml"]
    assert result["newlyConverted"] == 0 and result["retained"] == 1
    assert result["runtimeQualified"] is False
    complete_workflow_stage(root, "conversion", status="passed", artifacts=result["workflowArtifacts"])
    assert validate_solution(root)["invalid"] == 0
    start_workflow_stage(root, "validation")
    state = complete_workflow_stage(root, "validation", status="passed", artifacts={
        "runtimeStatus": "not-run", "validationMode": "offline-authoring",
    })
    assert state["status"] == "passed"
    (root / result["adoptionReceipt"]).unlink()
    with pytest.raises((OSError, ValueError)):
        conversion_scope(root)


@pytest.mark.parametrize("mutation", ["approval", "target", "source", "selection", "extra", "scope"])
def test_adoption_rejects_unapproved_or_stale_inventory_without_replacing_evidence(adoption_case, mutation):
    root = adoption_case
    plan = adoption.plan_detection_adoption(root)
    review = accepted(plan)
    start_conversion(root)
    if mutation == "approval":
        review["decision"] = None
    elif mutation == "target":
        target = root / "XDR Detections/SampleRule.yaml"
        target.write_bytes(target.read_bytes() + b"\n")
    elif mutation == "source":
        source = root / "Analytic Rules/SampleRule.yaml"
        source.write_text(RULE.replace("representative", "changed"))
    elif mutation == "selection":
        data = root / "Data/Solution_Sample.json"
        value = json.loads(data.read_bytes())
        value["XDR Detections"] = []
        data.write_text(json.dumps(value))
    elif mutation == "extra":
        (root / "XDR Detections/Unexpected.yaml").write_bytes(
            (root / "XDR Detections/SampleRule.yaml").read_bytes())
    else:
        target = root / "XDR Detections/SampleRule.yaml"
        value = yaml.safe_load(target.read_bytes())
        value["properties"]["queryCondition"]["queryText"] += "\n// changed query"
        target.write_text(yaml.safe_dump(value))
    manifest = next((root / "Logs").rglob("manifest.json"))
    original = manifest.read_bytes()
    with pytest.raises(ValueError):
        adoption.apply_detection_adoption(root, review)
    assert manifest.read_bytes() == original
    assert not list((root / "Logs").rglob("detection-adoptions"))


def test_adoption_receipt_and_manifest_cannot_be_substituted_after_apply(adoption_case):
    root = adoption_case
    plan = adoption.plan_detection_adoption(root)
    start_conversion(root)
    result = adoption.apply_detection_adoption(root, accepted(plan))
    manifest = next((root / "Logs").rglob("manifest.json"))
    receipt_path = root / result["adoptionReceipt"]
    original = receipt_path.read_bytes()
    receipt_path.write_bytes(original + b"\n")
    with pytest.raises(ValueError, match="receipt changed"):
        conversion_scope(root)
    receipt_path.write_bytes(original)
    document = json.loads(manifest.read_bytes())
    document["results"] = []
    manifest.write_text(json.dumps(document))
    with pytest.raises(ValueError, match="complete inventory"):
        conversion_scope(root)


def test_adoption_rejects_stale_disabled_status_and_source_query_binding(adoption_case):
    root = adoption_case
    target = root / "XDR Detections/SampleRule.yaml"
    document = yaml.safe_load(target.read_bytes())
    document["properties"]["status"] = "enabled"
    target.write_text(yaml.safe_dump(document))
    with pytest.raises(ValueError):
        adoption.plan_detection_adoption(root)
    document["properties"]["status"] = "disabled"
    document["contentProvenance"]["source"]["querySha256"] = hashlib.sha256(b"wrong query").hexdigest()
    target.write_text(yaml.safe_dump(document))
    with pytest.raises(ValueError):
        adoption.plan_detection_adoption(root)
