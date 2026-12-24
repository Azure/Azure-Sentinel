from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from subprocess import CompletedProcess
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_TOOLKIT_DIR = _TESTS_DIR.parent
for _path_entry in (str(_TESTS_DIR), str(_TOOLKIT_DIR)):
    if _path_entry not in sys.path:
        sys.path.insert(0, _path_entry)

_ORIG_PATH_SYMLINK_TO = Path.symlink_to


def _symlink_to_with_unprivileged_windows_skip(
    self: Path,
    target: str | os.PathLike[str],
    target_is_directory: bool = False,
) -> None:
    try:
        _ORIG_PATH_SYMLINK_TO(self, target, target_is_directory=target_is_directory)
    except OSError as exc:
        caller = sys._getframe(1).f_code.co_filename.replace("\\", "/")
        if getattr(exc, "winerror", None) == 1314 and caller.endswith(
            "/test_defender_workbooks_packaging.py"
        ):
            raise unittest.SkipTest(f"symlink creation is unavailable: {exc}") from exc
        raise


Path.symlink_to = _symlink_to_with_unprivileged_windows_skip  # type: ignore[method-assign]

from sentinel_xdr_migration import cli as cli_module
from sentinel_xdr_migration.packaging import (
    PackagingError,
    V31_TOOLKIT_PATHS,
    _verify_package_selection,
    _xdr_references,
    _validate_solution_package_inputs,
    package_input_file_hashes,
    package_input_identity,
    package_solution_v3_1,
    validate_v31_target_version,
)
from sentinel_xdr_migration.workflow import (
    complete_workflow_stage,
    initialize_workflow,
    start_workflow_stage,
)


class PackagingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.repository = Path(self.temp.name)
        self.solution = self.repository / "Solutions" / "Sample"
        data = self.solution / "Data"
        detections = self.solution / "XDR Detections"
        package = self.solution / "Package"
        data.mkdir(parents=True)
        detections.mkdir()
        package.mkdir()
        source_root = Path(__file__).resolve().parents[3]
        for relative in V31_TOOLKIT_PATHS:
            source = source_root / relative
            destination = self.repository / relative
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
        (detections / "Detection.yaml").write_text("kind: CustomDetection\n", encoding="utf-8")
        (data / "Solution_Sample.json").write_text(
            json.dumps({
                "Name": "Sample",
                "Version": "3.2.3",
                "XDR Detections": ["XDR Detections/Detection.yaml"],
            }),
            encoding="utf-8",
        )
        for name in (
            "mainTemplate.json",
            "createUiDefinition.json",
            "testParameters.json",
        ):
            (package / name).write_text("{}", encoding="utf-8")
        parameters = {
            "DeployCustomDetection": {"type": "bool", "defaultValue": False},
        }
        (package / "mainTemplate.json").write_text(json.dumps({"parameters": parameters}))
        (package / "testParameters.json").write_text(json.dumps(parameters))
        (package / "createUiDefinition.json").write_text(json.dumps({
            "parameters": {
                "outputs": {"DeployCustomDetection": "[steps('contentSelection').DeployCustomDetection]"},
                "steps": [{"name": "contentSelection", "elements": [{
                    "name": "DeployCustomDetection", "type": "Microsoft.Common.CheckBox",
                    "defaultValue": False,
                }]}],
            },
        }))
        with zipfile.ZipFile(package / "3.2.3.zip", "w") as archive:
            archive.writestr(
                "mainTemplate.json",
                (package / "mainTemplate.json").read_bytes(),
            )
            archive.writestr(
                "createUiDefinition.json",
                (package / "createUiDefinition.json").read_bytes(),
            )

    def _touch_package_outputs(self, solution: Path | None = None) -> None:
        root = solution or self.solution
        package = root / "Package"
        for artifact in package.iterdir():
            if artifact.is_file():
                current_ns = artifact.stat().st_mtime_ns
                fresh_ns = max(time.time_ns() + 1_000_000, current_ns + 1_000_000)
                os.utime(artifact, ns=(fresh_ns, fresh_ns))

    def _fresh_run(
        self,
        run: mock.Mock,
        stdout: str = "=======Starting Package Creation using V3.1 tool=========",
        stderr: str = "",
        returncode: int = 0,
        solution: Path | None = None,
    ) -> None:
        completed = CompletedProcess(
            args=[],
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
        )

        def _side_effect(command, *args, **kwargs):
            target = solution
            if target is None and isinstance(command, list) and "-SolutionDataFolderPath" in command:
                data_idx = command.index("-SolutionDataFolderPath") + 1
                target = Path(command[data_idx]).parent
            self._touch_package_outputs(target)
            return completed

        run.side_effect = _side_effect

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_xdr_reference_array_is_explicit_and_empty_never_scans_folder(self) -> None:
        self.assertEqual([], _xdr_references(
            self.solution, {"XDR Detections": []},
        ))
        with self.assertRaisesRegex(ValueError, "missing an explicit XDR Detections array"):
            _xdr_references(self.solution, {"Name": "Sample"})
        with self.assertRaisesRegex(ValueError, "duplicate XDR Detection"):
            _xdr_references(
                self.solution,
                {"XDR Detections": [
                    "XDR Detections/Detection.yaml",
                    "XDR Detections/Detection.yaml",
                ]},
            )
        with self.assertRaisesRegex(ValueError, "must be under XDR Detections"):
            _xdr_references(
                self.solution,
                {"XDR Detections": ["XDR Detections/../Analytic Rules/Rule.yaml"]},
            )

    def test_v3_1_refuses_to_omit_an_applied_selection_plan(self) -> None:
        with mock.patch(
            "sentinel_xdr_migration.packaging_selection.verify_applied_package_selection",
            return_value={
                "plan": {"planSha256": "a" * 64},
                "receipt": {},
            },
        ), mock.patch("sentinel_xdr_migration.packaging.subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "must be passed explicitly"):
                package_solution_v3_1(
                    self.solution,
                    version_bump="none",
                    workflow_run_id="selected-run",
                )
        run.assert_not_called()

    def test_v31_target_version_boundaries_and_conflicting_bump(self) -> None:
        for version in ("3.2.2", "3.2.3", "3.999.999"):
            with self.subTest(version=version):
                self.assertEqual(version, validate_v31_target_version(version))
        for version in (
            "3.0.999",
            "3.1.999",
            "3.2.0",
            "3.2.1",
            "4.0.0",
            "4.1.0",
            "3.1",
            "3.1.0.1",
            "3.1.0-preview",
            "03.1.0",
            "3.01.0",
            "3.1.00",
            "",
        ):
            with self.subTest(version=version):
                with self.assertRaisesRegex(ValueError, "target version"):
                    validate_v31_target_version(version)
        with self.assertRaisesRegex(ValueError, "cannot be combined"):
            package_solution_v3_1(
                self.solution,
                version_bump="patch",
                target_version="3.2.2",
            )

    def test_below_floor_effective_release_rejects_before_reports_or_subprocess(self) -> None:
        data = self.solution / "Data/Solution_Sample.json"
        document = json.loads(data.read_text())
        document["Version"] = "3.2.0"
        data.write_text(json.dumps(document))
        before = {str(path): path.read_bytes() for path in self.solution.rglob("*") if path.is_file()}
        with mock.patch("sentinel_xdr_migration.packaging.subprocess.run") as run:
            for bump in ("none", "patch"):
                with self.subTest(bump=bump), self.assertRaisesRegex(ValueError, ">= 3.2.2"):
                    package_solution_v3_1(self.solution, version_bump=bump)
            run.assert_not_called()
        self.assertEqual(before, {
            str(path): path.read_bytes() for path in self.solution.rglob("*") if path.is_file()
        })

    def test_v31_target_version_is_forwarded_to_official_packager(self) -> None:
        with mock.patch(
            "sentinel_xdr_migration.packaging.subprocess.run",
            return_value=CompletedProcess(
                args=[], returncode=1, stdout="synthetic stop", stderr="",
            ),
        ) as run:
            with self.assertRaisesRegex(RuntimeError, "failed with exit code"):
                package_solution_v3_1(
                    self.solution,
                    version_bump="none",
                    target_version="3.2.2",
                )
        command = run.call_args.args[0]
        self.assertIn("-TargetVersion", command)
        self.assertEqual("3.2.2", command[command.index("-TargetVersion") + 1])

    def test_template_and_zip_match_partial_selection_exclusions(self) -> None:
        data_path = self.solution / "Data" / "Solution_Sample.json"
        data = json.loads(data_path.read_text(encoding="utf-8"))
        data["XDR Detections"] = [
            "XDR Detections/Detection.yaml",
            "XDR Detections/Detection2.yaml",
        ]
        included_source = "11111111-1111-1111-1111-111111111111"
        second_included_source = "22222222-2222-2222-2222-222222222222"
        excluded_source = "33333333-3333-3333-3333-333333333333"
        data_path.write_text(json.dumps(data), encoding="utf-8")
        plan = {
            "planSha256": "a" * 64,
            "summary": {
                "outcome": "partial",
                "coveragePolicy": "strictly-greater-than-50-percent-of-original-sentinel-rules",
                "originalSourceRuleCount": 3,
                "originalSourceRuleIds": [included_source, second_included_source, excluded_source],
                "validatedMigratedSourceRuleCount": 2,
                "validatedMigratedSourceRuleIds": [included_source, second_included_source],
                "coverageNumerator": 2,
                "coverageDenominator": 3,
                "partialPublicationAllowed": True,
            },
            "selection": {
                "analyticRules": [],
                "xdrDetections": [
                    "XDR Detections/Detection.yaml",
                    "XDR Detections/Detection2.yaml",
                ],
            },
            "analyticRules": [],
            "xdrDetections": [
                {
                    "id": "xdr-included",
                    "sourceId": included_source,
                    "path": "XDR Detections/Detection.yaml",
                    "included": True,
                },
                {
                    "id": f"xdr-{second_included_source}",
                    "sourceId": second_included_source,
                    "path": "XDR Detections/Detection2.yaml",
                    "included": True,
                },
                {
                    "id": "xdr-excluded",
                    "sourceId": excluded_source,
                    "path": "XDR Detections/Failed.yaml",
                    "included": False,
                },
            ],
        }
        packaged_id = f"xdr-{included_source}"
        second_packaged_id = f"xdr-{second_included_source}"
        (self.solution / "XDR Detections" / "Detection2.yaml").write_text(
            "kind: CustomDetection\n", encoding="utf-8",
        )
        template = {
            "parameters": {"DeployCustomDetection": {"defaultValue": False}},
            "resources": [
                {
                    "type": "Microsoft.Resources/deployments",
                    "name": "xdr-install-included",
                    "properties": {
                        "template": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {
                                        "id": f"[if(true(), '{packaged_id}', '{packaged_id}')]",
                                    },
                                },
                            },
                        },
                    },
                },
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/contentTemplates",
                    "dependsOn": ["[resourceId('Microsoft.Resources/deployments', 'xdr-install-included')]"],
                    "properties": {
                        "contentKind": "CustomDetection",
                        "contentId": packaged_id,
                        "mainTemplate": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {"id": f"[if(true(), '{packaged_id}', '{packaged_id}')]"},
                                },
                            },
                        },
                    },
                },
                {
                    "type": "Microsoft.Resources/deployments",
                    "name": "xdr-install-included-2",
                    "properties": {
                        "template": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {"id": second_packaged_id},
                                },
                            },
                        },
                    },
                },
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/contentTemplates",
                    "dependsOn": ["[resourceId('Microsoft.Resources/deployments', 'xdr-install-included-2')]"],
                    "properties": {
                        "contentKind": "CustomDetection",
                        "contentId": second_packaged_id,
                        "mainTemplate": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {"id": second_packaged_id},
                                },
                            },
                        },
                    },
                },
            ],
        }
        template_path = self.solution / "Package" / "mainTemplate.json"
        template_path.write_text(json.dumps(template), encoding="utf-8")
        zip_path = self.solution / "Package" / "selection.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("mainTemplate.json", json.dumps(template))

        result = _verify_package_selection(
            self.solution, plan, template, zip_path,
        )

        self.assertEqual(2, result["xdrDetectionIncluded"])
        self.assertTrue(result["mainTemplateVerified"])
        self.assertTrue(result["zipVerified"])
        with zipfile.ZipFile(zip_path, "a") as archive:
            archive.writestr(
                "Solutions/Sample/XDR Detections/Failed.yaml",
                f"properties:\n  id: {excluded_source}\n",
            )
        with self.assertRaisesRegex(RuntimeError, "includes explicitly excluded content"):
            _verify_package_selection(self.solution, plan, template, zip_path)
        reference_only_zip = self.solution / "Package" / "selection-reference.zip"
        with zipfile.ZipFile(reference_only_zip, "w") as archive:
            archive.writestr("mainTemplate.json", json.dumps(template))
            archive.writestr("metadata/stale.yaml", f"excluded: xdr-{excluded_source}\n")
        with self.assertRaisesRegex(RuntimeError, "contains a reference to explicitly excluded content"):
            _verify_package_selection(self.solution, plan, template, reference_only_zip)

    def test_selection_verification_counts_exact_arm_resources_not_id_substrings(self) -> None:
        included_source = "11111111-1111-1111-1111-111111111111"
        second_included_source = "22222222-2222-2222-2222-222222222222"
        excluded_source = "33333333-3333-3333-3333-333333333333"
        data_path = self.solution / "Data" / "Solution_Sample.json"
        data = json.loads(data_path.read_text(encoding="utf-8"))
        data["Analytic Rules"] = [
            "Analytic Rules/Included.yaml",
            "Analytic Rules/Included2.yaml",
        ]
        data["XDR Detections"] = [
            "XDR Detections/Included.yaml",
            "XDR Detections/Included2.yaml",
        ]
        data_path.write_text(json.dumps(data), encoding="utf-8")
        (self.solution / "Analytic Rules").mkdir()
        (self.solution / "Analytic Rules" / "Included.yaml").write_text(
            f"id: {included_source}\n", encoding="utf-8",
        )
        (self.solution / "Analytic Rules" / "Included2.yaml").write_text(
            f"id: {second_included_source}\n", encoding="utf-8",
        )
        (self.solution / "XDR Detections" / "Included.yaml").write_text(
            "kind: CustomDetection\n", encoding="utf-8",
        )
        (self.solution / "XDR Detections" / "Included2.yaml").write_text(
            "kind: CustomDetection\n", encoding="utf-8",
        )
        plan = {
            "planSha256": "c" * 64,
            "summary": {
                "outcome": "partial",
                "coveragePolicy": "strictly-greater-than-50-percent-of-original-sentinel-rules",
                "originalSourceRuleCount": 3,
                "originalSourceRuleIds": [included_source, second_included_source, excluded_source],
                "validatedMigratedSourceRuleCount": 2,
                "validatedMigratedSourceRuleIds": [included_source, second_included_source],
                "coverageNumerator": 2,
                "coverageDenominator": 3,
                "partialPublicationAllowed": True,
            },
            "selection": {
                "analyticRules": ["Analytic Rules/Included.yaml", "Analytic Rules/Included2.yaml"],
                "xdrDetections": ["XDR Detections/Included.yaml", "XDR Detections/Included2.yaml"],
            },
            "analyticRules": [
                {"id": included_source, "path": "Analytic Rules/Included.yaml", "included": True},
                {"id": second_included_source, "path": "Analytic Rules/Included2.yaml", "included": True},
                {"id": excluded_source, "path": "Analytic Rules/Excluded.yaml", "included": False},
            ],
            "xdrDetections": [
                {
                    "id": f"xdr-{included_source}",
                    "sourceId": included_source,
                    "path": "XDR Detections/Included.yaml",
                    "included": True,
                },
                {
                    "id": f"xdr-{second_included_source}",
                    "sourceId": second_included_source,
                    "path": "XDR Detections/Included2.yaml",
                    "included": True,
                },
                {
                    "id": f"xdr-{excluded_source}",
                    "sourceId": excluded_source,
                    "path": "XDR Detections/Excluded.yaml",
                    "included": False,
                },
            ],
        }
        packaged_id = f"xdr-{included_source}"
        second_packaged_id = f"xdr-{second_included_source}"
        template = {
            "variables": {
                "analyticRuleObject1": {
                    "_analyticRulecontentId1": included_source,
                },
            },
            "resources": [
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/contentTemplates",
                    "properties": {
                        "contentKind": "AnalyticsRule",
                        "contentId": "[variables('analyticRuleObject1')._analyticRulecontentId1]",
                        "mainTemplate": {
                            "variables": {},
                            "resources": [
                                {
                                    "type": "Microsoft.SecurityInsights/AlertRuleTemplates",
                                    "name": "[variables('analyticRuleObject1')._analyticRulecontentId1]",
                                },
                            ],
                        },
                    },
                },
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/contentTemplates",
                    "properties": {
                        "contentKind": "AnalyticsRule",
                        "contentId": second_included_source,
                        "mainTemplate": {
                            "resources": [
                                {
                                    "type": "Microsoft.SecurityInsights/AlertRuleTemplates",
                                    "name": second_included_source,
                                },
                            ],
                        },
                    },
                },
                {
                    "type": "Microsoft.Resources/deployments",
                    "name": "xdr-install-included",
                    "properties": {
                        "template": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {"id": f"['{packaged_id}']"},
                                },
                            },
                        },
                    },
                },
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/contentTemplates",
                    "dependsOn": ["[resourceId('Microsoft.Resources/deployments', 'xdr-install-included')]"],
                    "properties": {
                        "contentKind": "CustomDetection",
                        "contentId": packaged_id,
                        "mainTemplate": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {"id": f"[if(true(), '{packaged_id}', '{packaged_id}')]"},
                                },
                            },
                        },
                    },
                },
                {
                    "type": "Microsoft.Resources/deployments",
                    "name": "xdr-install-included-2",
                    "properties": {
                        "template": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {"id": second_packaged_id},
                                },
                            },
                        },
                    },
                },
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/contentTemplates",
                    "dependsOn": ["[resourceId('Microsoft.Resources/deployments', 'xdr-install-included-2')]"],
                    "properties": {
                        "contentKind": "CustomDetection",
                        "contentId": second_packaged_id,
                        "mainTemplate": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {"id": second_packaged_id},
                                },
                            },
                        },
                    },
                },
            ],
        }
        zip_path = self.solution / "Package" / "exact-resources.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("mainTemplate.json", json.dumps(template))

        result = _verify_package_selection(self.solution, plan, template, zip_path)
        self.assertEqual(2, result["analyticRuleIncluded"])
        self.assertEqual(2, result["xdrDetectionIncluded"])

        phantom = json.loads(json.dumps(template))
        phantom["resources"] = [
            {"type": "Microsoft.Resources/deployments", "properties": {"description": included_source}}
        ]
        with self.assertRaisesRegex(RuntimeError, "Analytic Rule resources"):
            _verify_package_selection(self.solution, plan, phantom, zip_path)

        orphan_wrapper = {
            "resources": [{
                "type": "Microsoft.OperationalInsights/workspaces/providers/contentTemplates",
                "properties": {
                    "contentKind": "AnalyticsRule",
                    "contentId": included_source,
                    "mainTemplate": {"resources": []},
                },
            }],
        }
        with self.assertRaisesRegex(RuntimeError, "content templates"):
            _verify_package_selection(self.solution, plan, orphan_wrapper, zip_path)

        duplicate = json.loads(json.dumps(template))
        duplicate["resources"].append(duplicate["resources"][0])
        with self.assertRaisesRegex(RuntimeError, "exactly 1 matching Analytic Rule"):
            _verify_package_selection(self.solution, plan, duplicate, zip_path)

    def test_verify_package_selection_matches_dynamic_custom_detection_depends_on_expressions(self) -> None:
        source_id = "11111111-1111-1111-1111-111111111111"
        packaged_id = f"xdr-{source_id}"
        data_path = self.solution / "Data" / "Solution_Sample.json"
        data = json.loads(data_path.read_text(encoding="utf-8"))
        data["Analytic Rules"] = []
        data["XDR Detections"] = ["XDR Detections/Rule.yaml"]
        data_path.write_text(json.dumps(data), encoding="utf-8")
        (self.solution / "XDR Detections" / "Rule.yaml").write_text(
            "kind: CustomDetection\n", encoding="utf-8",
        )
        dynamic_name = (
            f"[concat('Sample-CD-', uniqueString(parameters('workspace'), "
            f"parameters('workspaceId'), 'Sample', '{packaged_id}'))]"
        )
        dynamic_depends_on = (
            f"[resourceId('Microsoft.Resources/deployments', {dynamic_name[1:-1]})]"
        )
        plan = {
            "planSha256": "d" * 64,
            "summary": {
                "outcome": "full",
                "originalSourceRuleCount": 1,
                "originalSourceRuleIds": [source_id],
                "validatedMigratedSourceRuleCount": 1,
                "validatedMigratedSourceRuleIds": [source_id],
            },
            "selection": {
                "analyticRules": [],
                "xdrDetections": ["XDR Detections/Rule.yaml"],
            },
            "analyticRules": [],
            "xdrDetections": [{
                "id": packaged_id,
                "sourceId": source_id,
                "path": "XDR Detections/Rule.yaml",
                "included": True,
            }],
        }
        template = {
            "resources": [
                {
                    "type": "Microsoft.Resources/deployments",
                    "name": dynamic_name,
                    "properties": {
                        "template": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {
                                        "id": (
                                            f"[if(empty(parameters('workspaceId')), '{packaged_id}', "
                                            f"concat('{packaged_id}', '_', parameters('workspaceId')))]"
                                        ),
                                        "workspaceId": "[if(empty(parameters('workspaceId')), json('null'), parameters('workspaceId'))]",
                                    },
                                },
                            },
                        },
                    },
                },
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/contentTemplates",
                    "dependsOn": [
                        dynamic_depends_on,
                        "[extensionResourceId(resourceId('Microsoft.OperationalInsights/workspaces', parameters('workspace')), 'Microsoft.SecurityInsights/contentPackages', variables('_solutionId'))]",
                    ],
                    "properties": {
                        "contentKind": "CustomDetection",
                        "contentId": packaged_id,
                        "mainTemplate": {
                            "resources": {
                                "detectionRule": {
                                    "type": "Microsoft.Security/detectionRules",
                                    "properties": {"id": f"[if(true(), '{packaged_id}', '{packaged_id}')]"},
                                },
                            },
                        },
                    },
                },
            ],
        }
        zip_path = self.solution / "Package" / "dynamic-cd-depends-on.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("mainTemplate.json", json.dumps(template))

        result = _verify_package_selection(self.solution, plan, template, zip_path)
        self.assertEqual(0, result["analyticRuleIncluded"])
        self.assertEqual(1, result["xdrDetectionIncluded"])

        mismatched = json.loads(json.dumps(template))
        mismatched["resources"][1]["dependsOn"] = [
            "[resourceId('Microsoft.Resources/deployments', concat('Sample-CD-', uniqueString('other')))]"
        ]
        with self.assertRaisesRegex(RuntimeError, r"found 1 installation\(s\), 0 registration\(s\)"):
            _verify_package_selection(self.solution, plan, mismatched, zip_path)

        missing_dep = json.loads(json.dumps(template))
        missing_dep["resources"][1]["dependsOn"] = []
        with self.assertRaisesRegex(RuntimeError, r"found 1 installation\(s\), 0 registration\(s\)"):
            _verify_package_selection(self.solution, plan, missing_dep, zip_path)

    def test_empty_xdr_partial_selection_is_blocked_by_coverage_policy(self) -> None:
        data_path = self.solution / "Data" / "Solution_Sample.json"
        data = json.loads(data_path.read_text(encoding="utf-8"))
        data["XDR Detections"] = []
        data_path.write_text(json.dumps(data), encoding="utf-8")
        source_id = "11111111-1111-1111-1111-111111111111"
        plan = {
            "planSha256": "b" * 64,
            "summary": {"outcome": "partial"},
            "selection": {"analyticRules": [], "xdrDetections": []},
            "analyticRules": [],
            "xdrDetections": [{
                "id": "xdr-excluded",
                "sourceId": source_id,
                "path": "XDR Detections/Detection.yaml",
                "included": False,
            }],
        }
        template = {"resources": []}
        zip_path = self.solution / "Package" / "empty-selection.zip"
        with zipfile.ZipFile(zip_path, "w") as archive:
            archive.writestr("mainTemplate.json", json.dumps(template))

        with self.assertRaisesRegex(ValueError, "strict over-50%"):
            _verify_package_selection(self.solution, plan, template, zip_path)

    @mock.patch(
        "sentinel_xdr_migration.packaging.subprocess.run",
    )
    @mock.patch(
        "sentinel_xdr_migration.packaging.shutil.which",
        return_value=r"C:\Program Files\PowerShell\7\pwsh.exe",
    )
    def test_runs_v3_1_and_returns_workflow_evidence(
        self,
        which: mock.Mock,
        run: mock.Mock,
    ) -> None:
        self._fresh_run(run)
        result = package_solution_v3_1(self.solution, version_bump="none")

        self.assertEqual("V3.1", result["packager"])
        self.assertEqual(1, result["xdrDetectionCount"])
        self.assertEqual("V3.1", result["workflowArtifacts"]["packager"])
        self.assertTrue(Path(result["packageReport"]).is_file())
        self.assertEqual("packaging.v3_1.json", Path(result["packageReport"]).name)
        report = json.loads(Path(result["packageReport"]).read_text(encoding="utf-8"))
        self.assertEqual("none", report["requestedVersionBump"])
        self.assertEqual("none", report["effectiveVersionBump"])
        self.assertEqual(
            report["packageInputs"]["before"]["sha256"],
            report["packageInputs"]["after"]["sha256"],
        )
        self.assertEqual(
            report["packageInputs"]["before"]["fileCount"],
            report["packageInputs"]["after"]["fileCount"],
        )
        self.assertEqual(
            package_input_identity(self.solution)["sha256"],
            report["packageInputs"]["after"]["sha256"],
        )
        self.assertEqual(
            package_input_file_hashes(self.solution),
            report["packageInputs"]["after"]["files"],
        )
        self.assertEqual(
            {"mainTemplate", "createUiDefinition", "testParameters", "zip"},
            set(report["packageArtifactHashes"]),
        )
        command = run.call_args.args[0]
        self.assertIn("createSolutionV3_1.ps1", command[3])
        self.assertNotIn("-ToolkitRootPath", command)
        self.assertEqual("none", command[-1])
        self.assertFalse(any("E5" in value or "Registration" in value for value in command))
        self.assertEqual({"DeployCustomDetection": False}, result["deploymentParameters"])
        self.assertEqual("unverified", result["customDetectionRegistrationSupport"])
        self.assertEqual(str(self.repository), result["toolkitRoot"])
        self.assertEqual(str(self.repository / V31_TOOLKIT_PATHS[0]), result["packagerScript"])
        self.assertEqual(self.repository, run.call_args.kwargs["cwd"])
        which.assert_called_once_with("pwsh")

    @mock.patch(
        "sentinel_xdr_migration.packaging.subprocess.run",
    )
    @mock.patch(
        "sentinel_xdr_migration.packaging.shutil.which",
        return_value=r"C:\Program Files\PowerShell\7\pwsh.exe",
    )
    def test_partial_selection_outcome_is_persisted_in_workflow_artifacts(
        self,
        _which: mock.Mock,
        _run: mock.Mock,
    ) -> None:
        self._fresh_run(_run)
        selection_plan = {
            "planSha256": "d" * 64,
            "summary": {"outcome": "partial"},
        }
        applied_selection = {
            "plan": selection_plan,
            "planPath": "Reports/Selection/package-selection-plan.json",
            "receiptPath": "Reports/Selection/package-selection-applied.json",
        }
        with (
            mock.patch(
                "sentinel_xdr_migration.packaging_selection.verify_applied_package_selection",
                return_value=applied_selection,
            ),
            mock.patch(
                "sentinel_xdr_migration.packaging._verify_package_selection",
                return_value={"status": "verified"},
            ),
        ):
            result = package_solution_v3_1(
                self.solution,
                version_bump="none",
                workflow_run_id="synthetic-package-run",
                selection_plan=selection_plan,
            )

        expected = "partial-package-validated"
        self.assertEqual(expected, result["selectionOutcome"])
        self.assertEqual(
            expected,
            result["workflowArtifacts"]["selectionOutcome"],
        )
        report = json.loads(Path(result["packageReport"]).read_text(encoding="utf-8"))
        self.assertEqual(expected, report["workflowArtifacts"]["selectionOutcome"])

    @mock.patch(
        "sentinel_xdr_migration.packaging.subprocess.run",
    )
    @mock.patch(
        "sentinel_xdr_migration.packaging.shutil.which",
        return_value=r"C:\Program Files\PowerShell\7\pwsh.exe",
    )
    def test_cross_root_uses_toolkit_and_keeps_outputs_in_solution(
        self,
        which: mock.Mock,
        run: mock.Mock,
    ) -> None:
        self._fresh_run(run)
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as target_directory:
            target_root = Path(target_directory)
            target_solution = target_root / "Solutions" / "Sample"
            target_solution.parent.mkdir()
            shutil.copytree(self.solution, target_solution)
            self.assertFalse((target_root / "Tools").exists())

            result = package_solution_v3_1(
                target_solution,
                version_bump="none",
                toolkit_root=self.repository,
            )

            command = run.call_args.args[0]
            self.assertIn(str(self.repository / V31_TOOLKIT_PATHS[0]), command)
            self.assertEqual(str(self.repository), command[command.index("-ToolkitRootPath") + 1])
            self.assertEqual(self.repository, Path(result["toolkitRoot"]))
            self.assertEqual(target_solution, Path(result["solution"]))
            self.assertTrue(Path(result["packageReport"]).is_relative_to(target_solution))
            self.assertTrue(Path(result["packageReport"]).is_file())
            for key in ("mainTemplate", "createUiDefinition", "testParameters", "zip"):
                self.assertTrue(Path(result[key]).is_relative_to(target_solution))
            self.assertFalse((target_root / "Tools").exists())
            self.assertEqual(target_root, run.call_args.kwargs["cwd"])
            report = json.loads(Path(result["packageReport"]).read_text(encoding="utf-8"))
            self.assertEqual(str(self.repository), report["toolkitRoot"])
            which.assert_called_once_with("pwsh")

    @unittest.skipUnless(
        shutil.which("pwsh") and shutil.which("git"),
        "PowerShell 7 and git are required",
    )
    def test_cli_runs_real_packager_for_same_and_cross_worktree_roots(self) -> None:
        source_root = Path(__file__).resolve().parents[3]
        with tempfile.TemporaryDirectory(dir=Path.cwd()) as scratch:
            scratch_root = Path(scratch)
            module_root = scratch_root / "modules"
            module_dir = module_root / "ArmTtk"
            module_dir.mkdir(parents=True)
            (module_dir / "ArmTtk.psm1").write_text(
                "function Test-AzTemplate { param([string]$TemplatePath) @() }; "
                "Export-ModuleMember -Function Test-AzTemplate\n",
                encoding="utf-8",
            )
            module_path = str(module_root) + os.pathsep + os.environ.get("PSModulePath", "")
            with mock.patch.dict(os.environ, {"PSModulePath": module_path}):
                for mode in ("same-root", "cross-root"):
                    target_root = scratch_root / mode / "target"
                    target_root.mkdir(parents=True)
                    solution = target_root / "Solutions" / "Sample"
                    data = solution / "Data"
                    data.mkdir(parents=True)
                    (solution / "Package").mkdir()
                    (data / "Solution_Sample.json").write_text(json.dumps({
                        "Name": "Sample",
                        "Author": "Packaging Smoke Test - test@example.invalid",
                        "Version": "3.2.2",
                        "Metadata": "SolutionMetadata.json",
                        "Description": "Synthetic V3.1 packaging smoke test.",
                        "XDR Detections": [],
                    }), encoding="utf-8")
                    (solution / "SolutionMetadata.json").write_text(json.dumps({
                        "name": "Sample",
                        "version": "3.2.2",
                        "trackingId": "pid-cross-worktree-smoke-test",
                        "support": {
                            "name": "Synthetic Test",
                            "email": "test@example.invalid",
                            "tier": "Community",
                        },
                        "categories": {"domains": [], "verticals": []},
                    }), encoding="utf-8")
                    subprocess.run(
                        ["git", "init", "--quiet", str(target_root)],
                        check=True,
                    )

                    if mode == "same-root":
                        toolkit = target_root
                        for relative in V31_TOOLKIT_PATHS:
                            destination = toolkit / relative
                            destination.parent.mkdir(parents=True, exist_ok=True)
                            shutil.copy2(source_root / relative, destination)
                        toolkit_arg = None
                    else:
                        toolkit = source_root
                        toolkit_arg = toolkit
                        self.assertFalse((target_root / "Tools").exists())

                    initialized = initialize_workflow(
                        solution,
                        workflow_profile="authoring",
                        version_bump="none",
                    )
                    for stage in ("discovery", "conversion", "validation"):
                        start_workflow_stage(solution, stage)
                        if stage == "validation":
                            complete_workflow_stage(
                                solution,
                                stage,
                                status="passed",
                                message="Synthetic package smoke; runtime validation not run.",
                                artifacts={"runtimeStatus": "environment-blocked"},
                            )
                        else:
                            complete_workflow_stage(solution, stage, status="passed")

                    args = [
                        "package-v3-1",
                        "--solution", str(solution),
                        "--run-id", initialized["runId"],
                        "--version-bump", "none",
                    ]
                    if toolkit_arg is not None:
                        args.extend(["--toolkit-root", str(toolkit_arg)])
                    with (
                        contextlib.redirect_stdout(io.StringIO()),
                        contextlib.redirect_stderr(io.StringIO()),
                    ):
                        self.assertEqual(0, cli_module.main(args))

                    reports = list(solution.rglob("packaging.v3_1.json"))
                    self.assertEqual(1, len(reports))
                    report = json.loads(reports[0].read_text(encoding="utf-8"))
                    self.assertEqual(str(toolkit.resolve()), report["toolkitRoot"])
                    self.assertEqual(
                        str((toolkit / V31_TOOLKIT_PATHS[0]).resolve()),
                        report["packagerScript"],
                    )
                    for name in (
                        "mainTemplate", "createUiDefinition", "testParameters", "zip",
                    ):
                        artifact = Path(report[name])
                        if not artifact.is_absolute():
                            artifact = solution / artifact
                        self.assertTrue(artifact.is_relative_to(solution), str(artifact))
                        self.assertTrue(artifact.is_file(), str(artifact))
                    if mode == "cross-root":
                        self.assertFalse((target_root / "Tools").exists())
                    cli_module.configure_logging(None)

    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    def test_rejects_incomplete_toolkit_before_invoking_packager(
        self,
        which: mock.Mock,
        run: mock.Mock,
    ) -> None:
        data_file = self.solution / "Data" / "Solution_Sample.json"
        before = json.loads(data_file.read_text(encoding="utf-8"))["Version"]

        with self.assertRaisesRegex(ValueError, "toolkit root is incomplete"):
            package_solution_v3_1(
                self.solution,
                version_bump="minor",
                toolkit_root=self.solution,
            )

        self.assertEqual(before, json.loads(data_file.read_text(encoding="utf-8"))["Version"])
        run.assert_not_called()
        which.assert_not_called()

    def test_input_identity_excludes_generated_outputs_and_tracks_content(self) -> None:
        before = package_input_identity(self.solution)["sha256"]
        (self.solution / "Logs").mkdir()
        (self.solution / "Logs" / "runtime.json").write_text("{}", encoding="utf-8")
        (self.solution / "Package" / "stale.zip").write_text("old", encoding="utf-8")
        self.assertEqual(before, package_input_identity(self.solution)["sha256"])

        detection = self.solution / "XDR Detections" / "Detection.yaml"
        detection.write_text("kind: CustomDetection\nname: changed\n", encoding="utf-8")
        self.assertNotEqual(before, package_input_identity(self.solution)["sha256"])

    def test_rejects_missing_xdr_reference_before_packaging(self) -> None:
        data = self.solution / "Data" / "Solution_Sample.json"
        document = json.loads(data.read_text(encoding="utf-8"))
        document["XDR Detections"] = ["XDR Detections/Missing.yaml"]
        data.write_text(json.dumps(document), encoding="utf-8")

        with self.assertRaisesRegex(ValueError, "does not exist"):
            package_solution_v3_1(self.solution, version_bump="none")

    def test_rejects_logs_as_detection_content(self) -> None:
        data = self.solution / "Data" / "Solution_Sample.json"
        document = json.loads(data.read_text())
        document["XDR Detections"] = ["Logs/sentinel-xdr-migration/config.yaml"]
        data.write_text(json.dumps(document))
        with self.assertRaisesRegex(ValueError, "never include Logs"):
            package_solution_v3_1(self.solution, version_bump="none")

    def test_rejects_evidence_in_any_content_array(self) -> None:
        data = self.solution / "Data" / "Solution_Sample.json"
        document = json.loads(data.read_text())
        document["Playbooks"] = ["Evidence/run/evidence.json"]
        data.write_text(json.dumps(document))
        with self.assertRaisesRegex(ValueError, "Evidence"):
            package_solution_v3_1(self.solution, version_bump="none")

    def test_rejects_local_env_in_any_content_array(self) -> None:
        data = self.solution / "Data" / "Solution_Sample.json"
        document = json.loads(data.read_text())
        document["Playbooks"] = [".env"]
        data.write_text(json.dumps(document))
        with self.assertRaisesRegex(ValueError, "local .env configuration"):
            package_solution_v3_1(self.solution, version_bump="none")

    def test_rejects_unsafe_general_content_paths_before_powershell(self) -> None:
        data_file = self.solution / "Data" / "Solution_Sample.json"
        outside = self.repository / "harmless-synthetic.json"
        outside.write_text('{"fixture":"PATH_TRAVERSAL_FIXTURE_ONLY"}', encoding="utf-8")
        references = (
            "../harmless-synthetic.json",
            r"..\harmless-synthetic.json",
            r"Workbooks\..\..\harmless-synthetic.json",
            "/var/harmless-synthetic.json",
            r"C:\synthetic\harmless-synthetic.json",
            r"\\synthetic-host\share\harmless-synthetic.json",
            "https://example.invalid/synthetic.json",
            "file:///synthetic.json",
        )
        with (
            mock.patch("sentinel_xdr_migration.packaging.subprocess.run") as run,
            mock.patch("sentinel_xdr_migration.packaging.shutil.which") as which,
        ):
            for reference in references:
                with self.subTest(reference=reference):
                    document = json.loads(data_file.read_text(encoding="utf-8"))
                    document["Workbooks"] = [reference]
                    data_file.write_text(json.dumps(document), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        package_solution_v3_1(self.solution, version_bump="none")
            run.assert_not_called()
            which.assert_not_called()

        with zipfile.ZipFile(self.solution / "Package" / "3.2.3.zip") as archive:
            self.assertNotIn(
                b"PATH_TRAVERSAL_FIXTURE_ONLY",
                b"".join(archive.read(name) for name in archive.namelist()),
            )

    def test_rejects_path_like_solution_name_and_metadata_before_powershell(self) -> None:
        data_file = self.solution / "Data" / "Solution_Sample.json"
        original = json.loads(data_file.read_text(encoding="utf-8"))
        outside = self.repository / "harmless-synthetic.json"
        outside.write_text('{"fixture":"METADATA_FIXTURE_ONLY"}', encoding="utf-8")
        with (
            mock.patch("sentinel_xdr_migration.packaging.subprocess.run") as run,
            mock.patch("sentinel_xdr_migration.packaging.shutil.which") as which,
        ):
            for field, values in (
                ("Name", ("../Sample", r"..\Sample", "/Sample", r"C:\Sample", "https://x.invalid/Sample")),
                ("Metadata", ("../harmless-synthetic.json", r"..\harmless-synthetic.json",
                              "/var/harmless-synthetic.json", r"C:\synthetic\metadata.json",
                              r"\\synthetic-host\share\metadata.json",
                              "https://example.invalid/metadata.json")),
            ):
                for value in values:
                    with self.subTest(field=field, value=value):
                        document = dict(original)
                        document[field] = value
                        data_file.write_text(json.dumps(document), encoding="utf-8")
                        with self.assertRaises(ValueError):
                            package_solution_v3_1(self.solution, version_bump="none")
            run.assert_not_called()
            which.assert_not_called()

        with zipfile.ZipFile(self.solution / "Package" / "3.2.3.zip") as archive:
            self.assertNotIn(
                b"METADATA_FIXTURE_ONLY",
                b"".join(archive.read(name) for name in archive.namelist()),
            )

    def test_accepts_contained_family_and_repository_relative_paths(self) -> None:
        workbooks = self.solution / "Workbooks"
        workbooks.mkdir()
        (workbooks / "Workbook With Spaces.json").write_text(
            '{"fixture":"contained"}', encoding="utf-8",
        )
        metadata = self.solution / "SolutionMetadata.json"
        metadata.write_text('{"name":"Sample"}', encoding="utf-8")
        references = (
            "Workbooks/Workbook With Spaces.json",
            "Solutions/Sample/Workbooks/Workbook With Spaces.json",
            r"Solutions\Sample\Workbooks\Workbook With Spaces.json",
        )
        for reference in references:
            with self.subTest(reference=reference):
                _validate_solution_package_inputs(self.solution, {
                    "Name": "Sample",
                    "Metadata": "Solutions/Sample/SolutionMetadata.json",
                    "Workbooks": [reference],
                    "DependentDomainSolutionIds": ["synthetic-id"],
                })

    def test_rejects_symlink_content_escape(self) -> None:
        workbooks = self.solution / "Workbooks"
        workbooks.mkdir()
        outside = self.repository / "harmless-synthetic.json"
        outside.write_text('{"fixture":"SYMLINK_FIXTURE_ONLY"}', encoding="utf-8")
        link = workbooks / "outside.json"
        try:
            link.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"symlink creation is unavailable: {exc}")
        with self.assertRaisesRegex(ValueError, "symlink|escapes its root"):
            _validate_solution_package_inputs(self.solution, {
                "Name": "Sample",
                "Workbooks": ["Workbooks/outside.json"],
            })

    def test_rejects_symlink_solution_data_file_before_reading(self) -> None:
        data_file = self.solution / "Data" / "Solution_Sample.json"
        outside = self.repository / "harmless-synthetic.json"
        outside.write_text('{"fixture":"DATA_SYMLINK_FIXTURE_ONLY"}', encoding="utf-8")
        data_file.unlink()
        try:
            data_file.symlink_to(outside)
        except OSError as exc:
            self.skipTest(f"symlink creation is unavailable: {exc}")
        with (
            mock.patch("sentinel_xdr_migration.packaging.subprocess.run") as run,
            mock.patch("sentinel_xdr_migration.packaging.shutil.which") as which,
        ):
            with self.assertRaisesRegex(ValueError, "escapes its root|symlink"):
                package_solution_v3_1(self.solution, version_bump="none")
        run.assert_not_called()
        which.assert_not_called()

    def test_validates_json_encoded_and_malformed_content_arrays(self) -> None:
        connectors = self.solution / "Data Connectors"
        connectors.mkdir()
        (connectors / "definition[1].json").write_text(
            '{"fixture":"CONTAINED_CONNECTOR_ONLY"}', encoding="utf-8",
        )
        allowed = {
            "Name": "Sample",
            "Data Connectors": json.dumps([
                "Data Connectors/definition[1].json",
            ]),
        }
        _validate_solution_package_inputs(self.solution, allowed)
        self.assertEqual(
            ["Data Connectors/definition[1].json"],
            allowed["Data Connectors"],
        )
        _validate_solution_package_inputs(self.solution, {
            "Name": "Sample",
            "Data Connectors": json.dumps([
                "Solutions/Sample/Data Connectors/definition[1].json",
            ]),
        })

        outside = self.repository / "harmless-synthetic.json"
        outside.write_text('{"fixture":"ENCODED_ESCAPE_FIXTURE_ONLY"}', encoding="utf-8")
        data_file = self.solution / "Data" / "Solution_Sample.json"
        original = json.loads(data_file.read_text(encoding="utf-8"))
        invalid_values = (
            "../../harmless-synthetic.json",
            r"..\harmless-synthetic.json",
            "/var/harmless-synthetic.json",
            r"C:\synthetic\harmless-synthetic.json",
            r"\\synthetic-host\share\harmless-synthetic.json",
            "https://example.invalid/synthetic.json",
        )
        with (
            mock.patch("sentinel_xdr_migration.packaging.subprocess.run") as run,
            mock.patch("sentinel_xdr_migration.packaging.shutil.which") as which,
        ):
            for value in invalid_values:
                with self.subTest(value=value):
                    document = dict(original)
                    document["Data Connectors"] = json.dumps([value])
                    data_file.write_text(json.dumps(document), encoding="utf-8")
                    with self.assertRaises(ValueError):
                        package_solution_v3_1(self.solution, version_bump="none")
            for malformed in (
                "{not-json",
                json.dumps("not-an-array"),
                json.dumps(["Data Connectors/definition[1].json", 7]),
            ):
                with self.subTest(malformed=malformed):
                    document = dict(original)
                    document["Data Connectors"] = malformed
                    data_file.write_text(json.dumps(document), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "JSON-encoded content array"):
                        package_solution_v3_1(self.solution, version_bump="none")
            document = dict(original)
            document["Data Connectors"] = ["Data Connectors/definition[1].json", 7]
            data_file.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "invalid local path reference"):
                package_solution_v3_1(self.solution, version_bump="none")
            run.assert_not_called()
            which.assert_not_called()

        with zipfile.ZipFile(self.solution / "Package" / "3.2.3.zip") as archive:
            self.assertNotIn(
                b"ENCODED_ESCAPE_FIXTURE_ONLY",
                b"".join(archive.read(name) for name in archive.namelist()),
            )

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_powershell_ccp_reader_validates_encoded_arrays_and_literal_paths(self) -> None:
        common = Path(__file__).resolve().parents[3] / (
            "Tools/Create-Azure-Sentinel-Solution/common/commonFunctions.ps1"
        )
        ccp_script = common.with_name("get-ccp-details.ps1")
        connectors = self.solution / "Data Connectors"
        connectors.mkdir()
        exact_file = connectors / "definition[1].json"
        exact_file.write_text(
            '{"fixture":"CONTAINED_CONNECTOR_ONLY"}', encoding="utf-8",
        )
        (connectors / "definition1.json").write_text(
            '{"fixture":"WILDCARD_WRONG_TARGET"}', encoding="utf-8",
        )
        outside = self.repository / "harmless-synthetic.json"
        outside.write_text('{"fixture":"ENCODED_ESCAPE_FIXTURE_ONLY"}', encoding="utf-8")
        common_literal = str(common).replace("'", "''")
        ccp_literal = str(ccp_script).replace("'", "''")
        exact_literal = str(exact_file).replace("'", "''")
        solutions_literal = str(self.solution.parent).replace("'", "''")

        direct_reader = subprocess.run(
            [
                "pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                f". '{common_literal}'; "
                f"$result = ReadFileContent -filePath '{exact_literal}'; "
                "if ($result.fixture -cne 'CONTAINED_CONNECTOR_ONLY') { throw 'wildcard read mismatch' }; "
                "Write-Output 'DIRECT_READ_OK'",
            ],
            check=False, capture_output=True, text=True,
        )
        self.assertEqual(0, direct_reader.returncode, direct_reader.stderr)
        self.assertIn("DIRECT_READ_OK", direct_reader.stdout)

        def invoke_ccp(encoded: str) -> subprocess.CompletedProcess[str]:
            escaped = encoded.replace("'", "''")
            command = (
                f". '{common_literal}'; . '{ccp_literal}'; "
                f"$data = [pscustomobject]@{{ 'Data Connectors' = '{escaped}' }}; "
                f"$null = Get-CCP-Dict -dataFileMetadata $data "
                f"-baseFolderPath '{solutions_literal}' -solutionName 'Sample' "
                "-DCFolderName 'Data Connectors'; Write-Output 'CCP_READ_OK'"
            )
            return subprocess.run(
                ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
                check=False, capture_output=True, text=True,
            )

        for reference in (
            "Data Connectors/definition[1].json",
            "Solutions/Sample/Data Connectors/definition[1].json",
        ):
            with self.subTest(reference=reference):
                valid = invoke_ccp(json.dumps([reference]))
                self.assertEqual(0, valid.returncode, valid.stderr)
                self.assertIn("CCP_READ_OK", valid.stdout)

        for invalid in (
            json.dumps(["../../harmless-synthetic.json"]),
            json.dumps([r"..\harmless-synthetic.json"]),
            "{malformed-json",
            json.dumps("not-an-array"),
            json.dumps(["Data Connectors/definition[1].json", 7]),
        ):
            with self.subTest(invalid=invalid):
                denied = invoke_ccp(invalid)
                self.assertNotEqual(0, denied.returncode)
                self.assertNotIn(
                    "ENCODED_ESCAPE_FIXTURE_ONLY",
                    denied.stdout + denied.stderr,
                )
        native_mixed = (
            f". '{common_literal}'; . '{ccp_literal}'; "
            "$data = [pscustomobject]@{ 'Data Connectors' = @('Data Connectors/definition[1].json', 7) }; "
            f"Get-CCP-Dict -dataFileMetadata $data -baseFolderPath '{solutions_literal}' "
            "-solutionName 'Sample' -DCFolderName 'Data Connectors'"
        )
        denied_mixed = subprocess.run(
            ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", native_mixed],
            check=False, capture_output=True, text=True,
        )
        self.assertNotEqual(0, denied_mixed.returncode)
        self.assertNotIn(
            "ENCODED_ESCAPE_FIXTURE_ONLY",
            denied_mixed.stdout + denied_mixed.stderr,
        )

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_powershell_contained_reader_rejects_escape_and_accepts_approved_forms(self) -> None:
        common = Path(__file__).resolve().parents[3] / (
            "Tools/Create-Azure-Sentinel-Solution/common/commonFunctions.ps1"
        )
        root = self.solution
        (root / "Workbooks").mkdir()
        allowed = root / "Workbooks" / "Workbook With Spaces.json"
        allowed.write_text('{"fixture":"contained"}', encoding="utf-8")
        outside = self.repository / "harmless-synthetic.json"
        outside.write_text('{"fixture":"POWERSHELL_OUTSIDE_FIXTURE_ONLY"}', encoding="utf-8")
        common_literal = str(common).replace("'", "''")
        root_literal = str(root).replace("'", "''")
        outside_literal = str(outside).replace("'", "''")
        deny = subprocess.run(
            [
                "pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                f". '{common_literal}'; "
                f"$result = Resolve-SolutionContentPath -SolutionRoot '{root_literal}' "
                f"-SolutionName 'Sample' -ContentPath '../{outside.name}' -RequireFile; "
                "Get-Content -LiteralPath $result.FullPath -Raw",
            ],
            check=False, capture_output=True, text=True,
        )
        self.assertNotEqual(0, deny.returncode)
        self.assertNotIn("POWERSHELL_OUTSIDE_FIXTURE_ONLY", deny.stdout + deny.stderr)
        invalid_name = subprocess.run(
            [
                "pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                f". '{common_literal}'; "
                "Assert-SolutionName -SolutionName '../Sample' -SelectedSolutionName 'Sample'; "
                f"Get-Content -LiteralPath '{outside_literal}' -Raw",
            ],
            check=False, capture_output=True, text=True,
        )
        self.assertNotEqual(0, invalid_name.returncode)
        self.assertNotIn("POWERSHELL_OUTSIDE_FIXTURE_ONLY", invalid_name.stdout + invalid_name.stderr)
        symlink = root / "Workbooks" / "outside.json"
        try:
            symlink.symlink_to(outside)
        except OSError:
            symlink = None
        if symlink is not None:
            symlink_result = subprocess.run(
                [
                    "pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                    f". '{common_literal}'; "
                    f"$result = Resolve-SolutionContentPath -SolutionRoot '{root_literal}' "
                    "-SolutionName 'Sample' -ContentPath 'Workbooks/outside.json' -RequireFile; "
                    "Get-Content -LiteralPath $result.FullPath -Raw",
                ],
                check=False, capture_output=True, text=True,
            )
            self.assertNotEqual(0, symlink_result.returncode)
            self.assertNotIn(
                "POWERSHELL_OUTSIDE_FIXTURE_ONLY",
                symlink_result.stdout + symlink_result.stderr,
            )
            scan_result = subprocess.run(
                [
                    "pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                    f". '{common_literal}'; "
                    f"Assert-NoSolutionContentSymlinks -SolutionRoot '{root_literal}'",
                ],
                check=False, capture_output=True, text=True,
            )
            self.assertNotEqual(0, scan_result.returncode)
            self.assertIn("symlink", scan_result.stderr.lower())

        references = (
            "Workbooks/Workbook With Spaces.json",
            "Solutions/Sample/Workbooks/Workbook With Spaces.json",
            r"Solutions\Sample\Workbooks\Workbook With Spaces.json",
        )
        for reference in references:
            escaped_reference = reference.replace("'", "''")
            with self.subTest(reference=reference):
                allowed_result = subprocess.run(
                    [
                        "pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                        f". '{common_literal}'; "
                        f"$result = Resolve-SolutionContentPath -SolutionRoot '{root_literal}' "
                        f"-SolutionName 'Sample' -ContentPath '{escaped_reference}' -RequireFile; "
                        "Get-Content -LiteralPath $result.FullPath -Raw",
                    ],
                    check=False, capture_output=True, text=True,
                )
                self.assertEqual(0, allowed_result.returncode, allowed_result.stderr)
                self.assertIn('"fixture":"contained"', allowed_result.stdout)

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_rejects_evidence_in_marketplace_zip(self, run, which) -> None:
        self._fresh_run(run, stdout="Starting Package Creation using V3.1 tool")
        with zipfile.ZipFile(self.solution / "Package" / "3.2.3.zip", "a") as archive:
            archive.writestr("eViDeNcE/run/evidence.json", "{}")
        with self.assertRaisesRegex(RuntimeError, "Evidence"):
            package_solution_v3_1(self.solution, version_bump="none")

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_rejects_runtime_logs_in_marketplace_zip(self, run, which) -> None:
        self._fresh_run(run, stdout="Starting Package Creation using V3.1 tool")
        with zipfile.ZipFile(self.solution / "Package" / "3.2.3.zip", "a") as archive:
            archive.writestr("Logs/sentinel-xdr-migration/workflow-state.json", "{}")
        with self.assertRaisesRegex(RuntimeError, "must not contain Logs"):
            package_solution_v3_1(self.solution, version_bump="none")

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_rejects_local_env_in_marketplace_zip(self, run, which) -> None:
        self._fresh_run(run, stdout="Starting Package Creation using V3.1 tool")
        with zipfile.ZipFile(self.solution / "Package" / "3.2.3.zip", "a") as archive:
            archive.writestr("configuration/.env", "PRIVATE_ENV_SENTINEL")
        with self.assertRaisesRegex(RuntimeError, "must not contain local .env"):
            package_solution_v3_1(self.solution, version_bump="none")

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_old_entry_point_output_is_not_relabelled(self, run, which) -> None:
        run.return_value = CompletedProcess(
            [], 0, "Starting Package Creation using V4 tool", ""
        )
        with self.assertRaisesRegex(RuntimeError, "did not confirm the V3.1"):
            package_solution_v3_1(self.solution, version_bump="none")

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_attribution_warning_is_visible_and_persisted(self, run, which) -> None:
        warning = "WARNING: CUSTOMER USAGE ATTRIBUTION: No attribution marker."
        self._fresh_run(run, stdout=f"Starting Package Creation using V3.1 tool\n{warning}")
        with mock.patch("sys.stderr") as stderr:
            result = package_solution_v3_1(self.solution, version_bump="none")
        self.assertEqual([warning], result["warnings"])
        self.assertTrue(stderr.write.called)
        self.assertEqual(
            [warning], json.loads(Path(result["packageReport"]).read_text())["warnings"]
        )

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_failure_does_not_accept_old_artifacts(self, run, which) -> None:
        run.return_value = CompletedProcess([], 1, "", "Invalid trackingId")
        with self.assertRaisesRegex(RuntimeError, "Invalid trackingId"):
            package_solution_v3_1(self.solution, version_bump="none")

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_attribution_source_is_reported_separately_from_warnings(self, run, which) -> None:
        source = (
            "CUSTOMER USAGE ATTRIBUTION SOURCE: publisherId=test; offerId=sentinel; "
            "planId=plan; templateURL=https://catalogartifact.azureedge.net/publicartifacts/test.json; "
            "trackingId=pid-test-partnercenter; updated metadata=SolutionMetadata.json"
        )
        self._fresh_run(run, stdout=f"Starting Package Creation using V3.1 tool\n{source}")
        with mock.patch("sys.stderr") as stderr:
            result = package_solution_v3_1(self.solution, version_bump="none")
        self.assertEqual([], result["warnings"])
        self.assertEqual([source], result["attributionSources"])
        self.assertTrue(stderr.write.called)
        self.assertEqual(
            [source], json.loads(Path(result["packageReport"]).read_text())["attributionSources"]
        )

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_tactic_projection_is_information_and_registration_remains_warning(self, run, which) -> None:
        warnings = [
            "WARNING: V3.1 CONTENT SELECTION: live provider registration support remains unverified.",
        ]
        projection = {
            "detectionId": "11111111-2222-3333-4444-555555555555",
            "authoredTactics": ["Execution", "Persistence"],
            "packagedTactics": ["Execution"],
            "omittedTactics": ["Persistence"],
        }
        information = (
            "INFORMATION: V3.1 TACTIC SELECTION: Custom Detection "
            "'11111111-2222-3333-4444-555555555555' packages 'Execution'; omitted tactics: Persistence."
        )
        self._fresh_run(
            run,
            stdout=(
                "Starting Package Creation using V3.1 tool\n"
                + "\n".join(warnings)
                + "\n"
                + information
                + "\nV3.1 TACTIC PROJECTION: "
                + json.dumps(projection)
            ),
        )
        with mock.patch("sys.stderr") as stderr:
            result = package_solution_v3_1(self.solution, version_bump="none")
        self.assertTrue(stderr.write.called)
        self.assertEqual(warnings, result["warnings"])
        self.assertEqual([information], result["informational"])
        self.assertEqual([projection], result["tacticProjection"])
        saved = json.loads(Path(result["packageReport"]).read_text())
        self.assertEqual(warnings, saved["warnings"])
        self.assertEqual([information], saved["informational"])
        self.assertEqual([projection], saved["tacticProjection"])

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_rejects_swallowed_powershell_errors_on_zero_exit_code(self, run, which) -> None:
        swallowed_outputs = (
            ("Write-Error: Failed to process dataConnector", ""),
            ("Starting Package Creation using V3.1 tool\nException: NullReferenceException", ""),
            ("Starting Package Creation using V3.1 tool\nFailed to process connector definition", ""),
            ("Starting Package Creation using V3.1 tool", "Cannot bind argument to parameter 'Path'"),
            (
                "Starting Package Creation using V3.1 tool\n"
                "Error occurred while identifying relation for C:\\connector.json",
                "",
            ),
            (
                "Starting Package Creation using V3.1 tool\n"
                "Failed to create or update 'auth' parameter. Error Notice: invalid auth",
                "",
            ),
        )
        for stdout, stderr in swallowed_outputs:
            with self.subTest(stdout=stdout, stderr=stderr):
                self._fresh_run(
                    run,
                    stdout=f"Starting Package Creation using V3.1 tool\n{stdout}",
                    stderr=stderr,
                )
                with self.assertRaisesRegex(PackagingError, "swallowed PowerShell error"):
                    package_solution_v3_1(self.solution, version_bump="none")

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_rejects_stale_untouched_package_artifacts_and_zip_byte_mismatch(
        self,
        run,
        which,
    ) -> None:
        run.return_value = CompletedProcess(
            [], 0, "Starting Package Creation using V3.1 tool", ""
        )
        with self.assertRaisesRegex(PackagingError, "stale artifact"):
            package_solution_v3_1(self.solution, version_bump="none")

        with zipfile.ZipFile(self.solution / "Package" / "3.2.3.zip", "w") as archive:
            archive.writestr("mainTemplate.json", '{"parameters":{}}')
            archive.writestr(
                "createUiDefinition.json",
                (self.solution / "Package" / "createUiDefinition.json").read_bytes(),
            )
        self._fresh_run(run, stdout="Starting Package Creation using V3.1 tool")
        with self.assertRaisesRegex(PackagingError, "does not match Package/mainTemplate.json"):
            package_solution_v3_1(self.solution, version_bump="none")

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_rejects_missing_deploy_parser_parameter_when_referenced_or_in_inventory(
        self,
        run,
        which,
    ) -> None:
        package = self.solution / "Package"
        template_with_dangling_ref = {
            "parameters": {
                "DeployCustomDetection": {"type": "bool", "defaultValue": False},
            },
            "resources": [
                {
                    "type": "Microsoft.OperationalInsights/workspaces/savedSearches",
                    "condition": "[parameters('DeployParser')]",
                    "name": "SampleParser",
                }
            ],
        }
        (package / "mainTemplate.json").write_text(
            json.dumps(template_with_dangling_ref),
            encoding="utf-8",
        )
        with zipfile.ZipFile(package / "3.2.3.zip", "w") as archive:
            archive.writestr("mainTemplate.json", (package / "mainTemplate.json").read_bytes())
            archive.writestr(
                "createUiDefinition.json",
                (package / "createUiDefinition.json").read_bytes(),
            )
        self._fresh_run(run, stdout="Starting Package Creation using V3.1 tool")
        with self.assertRaisesRegex(PackagingError, "DeployParser"):
            package_solution_v3_1(self.solution, version_bump="none")

        parsers_dir = self.solution / "Parsers"
        parsers_dir.mkdir(exist_ok=True)
        (parsers_dir / "SampleParser.yaml").write_text("FunctionName: SampleParser\n", encoding="utf-8")
        data_path = self.solution / "Data" / "Solution_Sample.json"
        solution_data = json.loads(data_path.read_text(encoding="utf-8"))
        solution_data["Parsers"] = ["Parsers/SampleParser.yaml"]
        data_path.write_text(json.dumps(solution_data), encoding="utf-8")
        template_without_deploy_parser = {
            "parameters": {
                "DeployCustomDetection": {"type": "bool", "defaultValue": False},
            },
            "resources": [
                {
                    "type": "Microsoft.OperationalInsights/workspaces/savedSearches",
                    "name": "SampleParser",
                }
            ],
        }
        (package / "mainTemplate.json").write_text(
            json.dumps(template_without_deploy_parser),
            encoding="utf-8",
        )
        with zipfile.ZipFile(package / "3.2.3.zip", "w") as archive:
            archive.writestr("mainTemplate.json", (package / "mainTemplate.json").read_bytes())
            archive.writestr(
                "createUiDefinition.json",
                (package / "createUiDefinition.json").read_bytes(),
            )
        self._fresh_run(run, stdout="Starting Package Creation using V3.1 tool")
        with self.assertRaisesRegex(PackagingError, "DeployParser"):
            package_solution_v3_1(self.solution, version_bump="none")

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_rejects_incomplete_ccf_connector_package_missing_definitions_or_dcr_config(
        self,
        run,
        which,
    ) -> None:
        connectors_dir = self.solution / "Data Connectors" / "SampleCCF"
        connectors_dir.mkdir(parents=True, exist_ok=True)
        (connectors_dir / "connectorDefinition.json").write_text(
            json.dumps({
                "type": "Microsoft.OperationalInsights/workspaces/providers/dataConnectorDefinitions",
                "name": "SampleCCFConnector",
                "properties": {"connectorUiConfig": {"id": "SampleCCFConnector"}},
            }),
            encoding="utf-8",
        )
        (connectors_dir / "poller.json").write_text(
            json.dumps({
                "type": "Microsoft.OperationalInsights/workspaces/providers/dataConnectors",
                "kind": "RestApiPoller",
                "properties": {
                    "connectorDefinitionName": "SampleCCFConnector",
                    "dcrConfig": {"streamName": "Custom-Sample_CL"},
                },
            }),
            encoding="utf-8",
        )
        data_path = self.solution / "Data" / "Solution_Sample.json"
        solution_data = json.loads(data_path.read_text(encoding="utf-8"))
        solution_data["Data Connectors"] = [
            "Data Connectors/SampleCCF/connectorDefinition.json",
            "Data Connectors/SampleCCF/poller.json",
        ]
        data_path.write_text(json.dumps(solution_data), encoding="utf-8")

        package = self.solution / "Package"
        self._fresh_run(run, stdout="Starting Package Creation using V3.1 tool")
        with self.assertRaisesRegex(PackagingError, "dataConnectorDefinitions"):
            package_solution_v3_1(self.solution, version_bump="none")

        template_missing_dcr = {
            "parameters": {
                "DeployCustomDetection": {"type": "bool", "defaultValue": False},
            },
            "resources": [
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/dataConnectorDefinitions",
                    "name": "SampleCCFConnector",
                },
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/dataConnectors",
                    "kind": "RestApiPoller",
                    "properties": {"connectorDefinitionName": "SampleCCFConnector"},
                },
            ],
        }
        (package / "mainTemplate.json").write_text(
            json.dumps(template_missing_dcr),
            encoding="utf-8",
        )
        with zipfile.ZipFile(package / "3.2.3.zip", "w") as archive:
            archive.writestr("mainTemplate.json", (package / "mainTemplate.json").read_bytes())
            archive.writestr(
                "createUiDefinition.json",
                (package / "createUiDefinition.json").read_bytes(),
            )
        self._fresh_run(run, stdout="Starting Package Creation using V3.1 tool")
        with self.assertRaisesRegex(PackagingError, "dcrConfig"):
            package_solution_v3_1(self.solution, version_bump="none")

    @mock.patch("sentinel_xdr_migration.packaging.shutil.which", return_value="pwsh")
    @mock.patch("sentinel_xdr_migration.packaging.subprocess.run")
    def test_allows_dcr_based_function_and_legacy_apipolling_connectors_without_ccf_definitions(
        self,
        run,
        which,
    ) -> None:
        connectors_dir = self.solution / "Data Connectors"
        connectors_dir.mkdir(parents=True, exist_ok=True)
        (connectors_dir / "FunctionConnector.json").write_text(
            json.dumps({
                "id": "SampleFunctionConnector",
                "title": "Sample Function Connector",
                "instructionSteps": [],
            }),
            encoding="utf-8",
        )
        (connectors_dir / "DCR.json").write_text(
            json.dumps({
                "type": "Microsoft.Insights/dataCollectionRules",
                "name": "SampleDCR",
            }),
            encoding="utf-8",
        )
        (connectors_dir / "LegacyApiPolling.json").write_text(
            json.dumps({
                "kind": "APIPolling",
                "properties": {"pollingConfig": {}},
            }),
            encoding="utf-8",
        )
        data_path = self.solution / "Data" / "Solution_Sample.json"
        solution_data = json.loads(data_path.read_text(encoding="utf-8"))
        solution_data["Data Connectors"] = [
            "Data Connectors/FunctionConnector.json",
            "Data Connectors/DCR.json",
            "Data Connectors/LegacyApiPolling.json",
        ]
        data_path.write_text(json.dumps(solution_data), encoding="utf-8")

        self._fresh_run(run, stdout="Starting Package Creation using V3.1 tool")
        result = package_solution_v3_1(self.solution, version_bump="none")
        self.assertEqual("V3.1", result["packager"])


if __name__ == "__main__":
    unittest.main()
