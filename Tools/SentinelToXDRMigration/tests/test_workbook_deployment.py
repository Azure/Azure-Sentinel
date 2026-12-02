from __future__ import annotations

import json
import tempfile
import unittest
import unittest.mock as mock
from pathlib import Path

from sentinel_xdr_migration.workbook_deployment import (
    WORKBOOK_DEPLOYMENT_ENDPOINT,
    WorkbookDeploymentApprovalError,
    _validate_workbook_deployment_token,
    _verify_workbook_readback,
    approve_workbook_deployment,
    deploy_workbooks,
    graph_workbook_payload,
    revoke_workbook_deployment_approval,
    xdr_workbook_files,
)
from sentinel_xdr_migration.workbook_playwright import (
    extract_dom_workbook_errors,
    verify_deployed_workbooks_playwright,
)
from solution_manager.cli import main as cli_main
from solution_manager.migration.catalog import (
    SECURITY_ALERT_COMPAT_ALIAS_EXPRESSIONS,
    SECURITY_ALERT_DIRECT_COLUMN_MAP,
    convert_security_alert_incident_query,
)

TARGET = {
    "tenantId": "11111111-2222-4333-8444-555555555555",
    "subscriptionId": "22222222-3333-4444-8555-666666666666",
    "workspaceResourceId": (
        "/subscriptions/22222222-3333-4444-8555-666666666666/"
        "resourceGroups/rg/providers/Microsoft.OperationalInsights/workspaces/ws"
    ),
    "workspaceCustomerId": "33333333-4444-4555-8666-777777777777",
}

CONTENT_ID = "d4cd6cd5-32ca-5b45-a169-d2df36ac2a4e"
INSTANCE_ID = "9220a213-5c34-5e86-91f3-53dcd1c1f07c"


def workbook_document(
    *,
    content_id: str = CONTENT_ID,
    instance_id: str = INSTANCE_ID,
    display_name: str = "Atlassian Jira Audit",
    conversion_status: str = "converted",
    review_required: bool = False,
) -> dict:
    return {
        "version": "Notebook/1.0",
        "items": [
            {
                "type": 3,
                "content": {
                    "version": "KqlItem/1.0",
                    "query": "JiraAudit_CL | summarize count()",
                    "queryType": 0,
                    "resourceType": "microsoft.security/workbooks",
                },
            }
        ],
        "isLocked": False,
        "fallbackResourceIds": ["defender/workbooks"],
        "xdrMetadata": {
            "contentId": content_id,
            "instanceId": instance_id,
            "version": "3.2.2",
            "schemaVersion": "1.0.0",
            "displayName": display_name,
        },
        "contentProvenance": {
            "source": {
                "platform": "Microsoft Sentinel",
                "kind": "Workbook",
                "path": "Workbooks/AtlassianJiraAudit.json",
                "sha256": "abc123",
            },
            "conversion": {
                "tool": "sentinel-to-xdr-migration",
                "version": "0.1.0",
                "status": conversion_status,
                "reviewRequired": review_required,
                "queries": [],
            },
            "requiredWorkloads": [
                {"workload": "sentinel", "dataTypes": ["JiraAudit_CL"]}
            ],
            "requiredDataConnectors": [
                {
                    "connectorId": "JiraAuditConnector",
                    "dataTypes": ["JiraAudit_CL"],
                }
            ],
            "requiredWorkspaceFunctions": [],
        },
    }


class WorkbookDeploymentTests(unittest.TestCase):
    def write_package_context(self, root: Path) -> dict[str, str]:
        (root / "Data").mkdir(parents=True, exist_ok=True)
        (root / "Data" / "Solution_Test.json").write_text(
            json.dumps({"Version": "3.2.2", "Metadata": "SolutionMetadata.json"}),
            encoding="utf-8",
        )
        (root / "SolutionMetadata.json").write_text(
            json.dumps({"publisherId": "testpublisher", "offerId": "test-sentinel"}),
            encoding="utf-8",
        )
        return {
            "packageId": "testpublisher.test-sentinel",
            "packageVersion": "3.2.2",
        }

    def test_workbook_token_validation_enforces_scope_and_tenant(self) -> None:
        base_claims = {
            "tid": TARGET["tenantId"],
            "aud": "https://graph.microsoft.com",
            "scp": "Workbooks.ReadWrite.All Workbooks.Read.All User.Read",
        }
        with mock.patch(
            "sentinel_xdr_migration.graph_readiness._token_claims",
            return_value=base_claims,
        ):
            diagnostics = _validate_workbook_deployment_token(
                "synthetic-token",
                tenant_id=TARGET["tenantId"],
            )
        self.assertEqual(
            "satisfied",
            diagnostics["delegatedScopes"]["status"],
        )

        for invalid_claims, expected_error in (
            ({**base_claims, "tid": "wrong-tenant"}, "tenant"),
            ({**base_claims, "aud": "https://other.example"}, "Microsoft Graph"),
            ({**base_claims, "scp": "Workbooks.Read.All"}, "required delegated"),
        ):
            with self.subTest(claims=invalid_claims), mock.patch(
                "sentinel_xdr_migration.graph_readiness._token_claims",
                return_value=invalid_claims,
            ):
                with self.assertRaisesRegex(RuntimeError, expected_error):
                    _validate_workbook_deployment_token(
                        "synthetic-token",
                        tenant_id=TARGET["tenantId"],
                    )

    def test_graph_workbook_payload_strips_xdr_metadata_and_sets_package_provenance(
        self,
    ) -> None:
        doc = workbook_document()
        package_ctx = {
            "packageId": "testpublisher.test-sentinel",
            "packageVersion": "3.2.2",
        }
        instance_id, payload, metadata = graph_workbook_payload(
            doc, package_context=package_ctx
        )

        self.assertEqual(instance_id, INSTANCE_ID)
        self.assertEqual(metadata["contentId"], CONTENT_ID)
        self.assertEqual(metadata["displayName"], "Atlassian Jira Audit")
        self.assertEqual(set(payload.keys()), {"name", "content"})
        self.assertEqual(payload["name"], "Atlassian Jira Audit")
        self.assertNotIn("id", payload)
        self.assertNotIn("xdrMetadata", payload["content"])
        self.assertEqual(payload["content"]["version"], "Notebook/1.0")
        self.assertEqual(
            payload["content"]["contentProvenance"],
            {
                "packageId": "testpublisher.test-sentinel",
                "packageVersion": "3.2.2",
                "contentId": CONTENT_ID,
                "contentVersion": "3.2.2",
            },
        )
        # Original document is not mutated
        self.assertIn("xdrMetadata", doc)

    def test_graph_workbook_payload_rejects_review_required_or_invalid_metadata(
        self,
    ) -> None:
        with self.assertRaisesRegex(ValueError, "reviewRequired"):
            graph_workbook_payload(
                workbook_document(
                    conversion_status="needsReview", review_required=True
                )
            )
        with self.assertRaisesRegex(ValueError, "xdrMetadata.instanceId must be a valid GUID"):
            graph_workbook_payload(workbook_document(instance_id="not-a-guid"))

    def test_deploy_workbooks_upserts_via_patch_and_verifies_get_readback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            wb_file = wb_dir / "AtlassianJiraAudit.json"
            doc = workbook_document()
            wb_file.write_text(json.dumps(doc, indent=2), encoding="utf-8")

            expected_content = {
                "version": "Notebook/1.0",
                "items": doc["items"],
                "isLocked": False,
                "fallbackResourceIds": ["defender/workbooks"],
                "contentProvenance": {
                    "packageId": "testpublisher.test-sentinel",
                    "packageVersion": "3.2.2",
                    "contentId": CONTENT_ID,
                    "contentVersion": "3.2.2",
                },
            }
            readback_body = {
                "id": INSTANCE_ID,
                "name": "Atlassian Jira Audit",
                "createdByUpn": "user@contoso.com",
                "lastUpdatedByUpn": "user@contoso.com",
                "createdAtDateTime": "2026-04-20T00:00:00Z",
                "updatedAtDateTime": "2026-04-20T00:00:00Z",
                "content": expected_content,
            }

            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                    return_value=TARGET,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value="sample-token",
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                    side_effect=[
                        (201, readback_body),
                        (200, readback_body),
                    ],
                ) as graph_req,
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            self.assertEqual(report["status"], "passed")
            self.assertEqual(report["deployed"], 1)
            self.assertEqual(report["failed"], 0)
            self.assertTrue(report["readbackReconciliation"]["readbackVerified"])
            item = report["results"][0]
            self.assertEqual(item["operation"], "created")
            self.assertEqual(item["statusCode"], 201)
            self.assertTrue(item["readbackVerified"])
            self.assertTrue(item["contentProvenanceVerified"])

            expected_url = f"{WORKBOOK_DEPLOYMENT_ENDPOINT}/{INSTANCE_ID}"
            self.assertEqual(graph_req.call_count, 2)
            self.assertEqual(graph_req.call_args_list[0].args[:3], ("PATCH", expected_url, "sample-token"))
            self.assertEqual(graph_req.call_args_list[1].args[:3], ("GET", expected_url, "sample-token"))
            self.assertTrue(Path(report["reportPath"]).is_file())

    def test_deploy_workbooks_fails_when_readback_mismatches(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            wb_file = wb_dir / "AtlassianJiraAudit.json"
            wb_file.write_text(json.dumps(workbook_document()), encoding="utf-8")

            bad_readback = {
                "id": INSTANCE_ID,
                "name": "Wrong Name",
                "content": {"version": "Notebook/1.0", "items": []},
            }

            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                    return_value=TARGET,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value="sample-token",
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                    side_effect=[
                        (200, bad_readback),
                        (200, bad_readback),
                    ],
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            self.assertEqual(report["status"], "failed")
            self.assertEqual(report["deployed"], 0)
            self.assertEqual(report["failed"], 1)
            self.assertFalse(report["readbackReconciliation"]["readbackVerified"])
            self.assertEqual(
                report["results"][0]["error"]["code"],
                "WorkbookDeploymentVerificationFailed",
            )

    def test_real_repo_xdr_workbook_generates_valid_graph_payload(self) -> None:
        repo_root = Path(__file__).resolve().parents[3]
        jira_workbooks = repo_root / "Solutions" / "AtlassianJiraAudit" / "XDR Workbooks"
        if jira_workbooks.exists():
            files = xdr_workbook_files(jira_workbooks)
            self.assertEqual(len(files), 1)
            doc = json.loads(files[0].read_text(encoding="utf-8"))
            instance_id, payload, metadata = graph_workbook_payload(
                doc,
                package_context={
                    "packageId": "azuresentinel.azure-sentinel-solution-atlassianjiraaudit",
                    "packageVersion": "3.2.2",
                },
            )
            self.assertEqual(instance_id, "9220a213-5c34-5e86-91f3-53dcd1c1f07c")
            self.assertEqual(metadata["contentId"], "4c268806-7fba-5251-98b0-67e130bbcd07")
            self.assertEqual(payload["name"], "AtlassianJiraAudit")
        else:
            syslog_file = (
                repo_root / "Solutions" / "Syslog" / "XDR Workbooks" / "LinuxMachines.json"
            )
            self.assertTrue(syslog_file.is_file())
            doc = json.loads(syslog_file.read_text(encoding="utf-8"))
            instance_id, payload, metadata = graph_workbook_payload(
                doc,
                package_context={
                    "packageId": "azuresentinel.azure-sentinel-solution-syslog",
                    "packageVersion": "3.2.2",
                },
            )
            self.assertEqual(instance_id, "8ff41788-a734-508e-b111-410e16adc89a")
            self.assertEqual(metadata["contentId"], "86af6d5b-c5cd-520c-a27a-e0a19411bf1d")
            self.assertEqual(payload["name"], "LinuxMachines")
        self.assertNotIn("xdrMetadata", payload["content"])
        self.assertEqual(payload["content"]["version"], "Notebook/1.0")
        self.assertEqual(
            payload["content"]["contentProvenance"]["contentId"],
            metadata["contentId"],
        )

    def test_extract_dom_workbook_errors_detects_kql_and_panel_errors(self) -> None:
        errors = extract_dom_workbook_errors(
            [
                "LinuxMachines\nwarning 1\ninfo 1",
                "Events Over Time\n\uea39\nThis query couldn't run. If it uses workspace data, select a workspace.",
                "Events, by time: Query Time\nThis query could not run because some parameters are not set. Please set: Azure Firewalls",
                "Azure Firewalls = <unset>",
                "Azure Security Center Secure Score\nPlease select resources to query.",
                "SyntaxError:Failed to parse query, error: SYN0002: A recognition error occurred. [line:position=1:12]",
                "SemanticalError:Failed to resolve table or column expression named 'JiraAudit'",
            ]
        )
        self.assertEqual(len(errors), 6)
        self.assertIn("Events Over Time: This query couldn't run", errors[0])
        self.assertIn("This query could not run because some parameters are not set", errors[1])
        self.assertIn("Azure Firewalls = <unset>", errors[2])
        self.assertIn("Azure Security Center Secure Score: Please select resources to query.", errors[3])
        self.assertIn("SyntaxError:Failed to parse query", errors[4])
        self.assertIn("SemanticalError:Failed to resolve table", errors[5])

    def test_verify_deployed_workbooks_playwright_updates_evidence_without_saving_pngs(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            wb_file = wb_dir / "LinuxMachines.json"
            wb_file.write_text(json.dumps(workbook_document(display_name="LinuxMachines")), encoding="utf-8")

            # 1. Clean pass updates qualification-evidence.json without PNGs in Evidence/
            pass_res = verify_deployed_workbooks_playwright(
                root,
                target=TARGET,
                playwright_runner=lambda wb, _tgt: {
                    "workbook": wb,
                    "displayName": "LinuxMachines",
                    "instanceId": INSTANCE_ID,
                    "status": "passed",
                    "authenticated": True,
                    "portalUrl": "https://security.microsoft.com/workbooks",
                    "observedTenantId": TARGET["tenantId"],
                    "observedWorkspaceResourceId": TARGET["workspaceResourceId"],
                    "observedWorkbookId": INSTANCE_ID,
                    "observedWorkbookName": "LinuxMachines",
                    "tilesRendered": True,
                    "renderedDataRows": [{"row": 1, "count": 42}],
                    "performedInteractions": [
                        {
                            "id": f"ui-{kind}",
                            "kind": kind,
                            "action": "verify",
                            "selector": f"#wb-{kind}",
                            "assertions": [
                                {"selector": f"#wb-{kind}", "kind": "text", "expected": "42", "actual": "42"}
                            ],
                        }
                        for kind in ("open", "parameters", "tiles", "tabs", "conditional")
                    ],
                    "queryErrors": [],
                    "javascriptErrors": [],
                    "saveEditObserved": False,
                },
            )
            self.assertEqual(pass_res["status"], "passed")
            self.assertTrue(pass_res["playwrightVerified"])
            ev_path = Path(pass_res["qualificationEvidencePath"])
            self.assertTrue(ev_path.is_file())
            ev_doc = json.loads(ev_path.read_text(encoding="utf-8"))
            self.assertTrue(ev_doc["uiTraversal"]["domVerified"])
            self.assertEqual(ev_doc["uiTraversal"]["status"], "passed")
            # Without KQL verification evidence, overall workbookQualification stays incomplete (not falsely passed)
            self.assertEqual(ev_doc["workbookQualification"]["browserStatus"], "passed")
            self.assertEqual(ev_doc["workbookQualification"]["kqlStatus"], "incomplete")
            self.assertEqual(ev_doc["workbookQualification"]["status"], "incomplete")
            self.assertFalse(ev_doc["workbookQualification"]["passed"])
            self.assertEqual(list((root / "Evidence").glob("*.png")), [])

            # 2. Unresolvable panel error marks qualification-evidence.json as failed with exact error
            fail_res = verify_deployed_workbooks_playwright(
                root,
                target=TARGET,
                playwright_runner=lambda wb, _tgt: {
                    "workbook": wb,
                    "displayName": "AtlassianJiraAudit",
                    "instanceId": INSTANCE_ID,
                    "status": "failed",
                    "authenticated": True,
                    "portalUrl": "https://security.microsoft.com/workbooks",
                    "observedTenantId": TARGET["tenantId"],
                    "observedWorkspaceResourceId": TARGET["workspaceResourceId"],
                    "observedWorkbookId": INSTANCE_ID,
                    "tilesRendered": True,
                    "renderedDataRows": [{"row": 1}],
                    "performedInteractions": [
                        {
                            "id": f"ui-{kind}",
                            "kind": kind,
                            "action": "verify",
                            "selector": f"#wb-{kind}",
                            "assertions": [
                                {"selector": f"#wb-{kind}", "kind": "text", "expected": "ok", "actual": "ok"}
                            ],
                        }
                        for kind in ("open", "parameters", "tiles", "tabs", "conditional")
                    ],
                    "queryErrors": [
                        "SemanticalError: union column 'EventCreationTime' type mismatch"
                    ],
                    "javascriptErrors": [],
                    "saveEditObserved": False,
                },
            )
            self.assertEqual(fail_res["status"], "failed")
            self.assertFalse(fail_res["playwrightVerified"])
            self.assertIn("Do not modify Sentinel source workbooks under Workbooks/", fail_res["remediation"])
            ev_doc_fail = json.loads(ev_path.read_text(encoding="utf-8"))
            self.assertFalse(ev_doc_fail["uiTraversal"]["domVerified"])
            self.assertEqual(ev_doc_fail["uiTraversal"]["status"], "failed")
            self.assertFalse(ev_doc_fail["workbookQualification"]["passed"])
            self.assertTrue(
                any(
                    "SemanticalError" in err
                    for err in ev_doc_fail["workbookQualification"]["unresolvableErrors"]
                )
            )

    def test_deploy_workbooks_rejects_missing_stale_revoked_and_out_of_scope_approval(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            wb_a = wb_dir / "WorkbookA.json"
            wb_a.write_text(json.dumps(workbook_document(display_name="Workbook A")), encoding="utf-8")

            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                    return_value=TARGET,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value="sample-token",
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                ) as graph_req,
            ):
                # 1. Locked target alone is NOT approval -> rejects missing approval
                with self.assertRaisesRegex(
                    WorkbookDeploymentApprovalError,
                    "Exact-scope workbook deployment approval is required",
                ):
                    deploy_workbooks(root)
                self.assertEqual(graph_req.call_count, 0)

                # 2. Stale approval (payload digest changed after approval) -> rejected
                approve_workbook_deployment(root, target=TARGET, run_id="run-1")
                wb_a.write_text(
                    json.dumps(workbook_document(display_name="Workbook A Mutated")),
                    encoding="utf-8",
                )
                with self.assertRaisesRegex(WorkbookDeploymentApprovalError, "stale"):
                    deploy_workbooks(root, run_id="run-1")
                self.assertEqual(graph_req.call_count, 0)

                # 3. Run ID mismatch -> rejected
                approve_workbook_deployment(root, target=TARGET, run_id="run-1")
                with self.assertRaisesRegex(WorkbookDeploymentApprovalError, "out of scope for current run"):
                    deploy_workbooks(root, run_id="run-2")
                self.assertEqual(graph_req.call_count, 0)

                # 4. Out-of-scope workbook added after single-workbook approval -> rejected
                second_id = "22222222-5c34-5e86-91f3-53dcd1c1f07c"
                second_cid = "33333333-32ca-5b45-a169-d2df36ac2a4e"
                wb_b = wb_dir / "WorkbookB.json"
                wb_b.write_text(
                    json.dumps(
                        workbook_document(
                            content_id=second_cid,
                            instance_id=second_id,
                            display_name="Workbook B",
                        )
                    ),
                    encoding="utf-8",
                )
                with self.assertRaisesRegex(WorkbookDeploymentApprovalError, "out of scope for the selected workbooks"):
                    deploy_workbooks(root, run_id="run-1")
                self.assertEqual(graph_req.call_count, 0)

                # 5. Revoked approval -> rejected
                approve_workbook_deployment(root, target=TARGET, run_id="run-1")
                revoke_workbook_deployment_approval(root)
                with self.assertRaisesRegex(WorkbookDeploymentApprovalError, "revoked or withdrawn"):
                    deploy_workbooks(root, run_id="run-1")
                self.assertEqual(graph_req.call_count, 0)

                # 6. Per-write approval enforcement: revoking after first workbook write blocks second write
                approve_workbook_deployment(root, target=TARGET, run_id="run-1")
                _, payload_a, _ = graph_workbook_payload(
                    json.loads(wb_a.read_text(encoding="utf-8")),
                    package_context={"packageId": "testpublisher.test-sentinel", "packageVersion": "3.2.2"},
                )
                readback_a = {
                    "id": INSTANCE_ID,
                    "name": payload_a["name"],
                    "content": payload_a["content"],
                }

                def side_effect_revoke_after_first(method, url, token, body=None):
                    if method == "PATCH":
                        return 201, readback_a
                    if method == "GET":
                        revoke_workbook_deployment_approval(root)
                        return 200, readback_a
                    raise AssertionError(f"Unexpected call: {method} {url}")

                graph_req.side_effect = side_effect_revoke_after_first
                with self.assertRaisesRegex(WorkbookDeploymentApprovalError, "revoked or withdrawn"):
                    deploy_workbooks(root, run_id="run-1")
                # Only 2 Graph calls (PATCH + GET for WorkbookA); WorkbookB never wrote!
                self.assertEqual(graph_req.call_count, 2)

    def test_explicit_empty_selection_performs_no_writes_or_verification(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )

            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                    return_value=TARGET,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                ) as graph_req,
            ):
                report = deploy_workbooks(root, workbooks=[])
                self.assertEqual(report["status"], "skipped")
                self.assertEqual(report["reason"], "empty-workbook-selection")
                self.assertEqual(report["workbookCount"], 0)
                self.assertEqual(report["deployed"], 0)
                self.assertEqual(report["results"], [])
                self.assertEqual(graph_req.call_count, 0)

            runner_mock = mock.Mock()
            pw_report = verify_deployed_workbooks_playwright(
                root,
                target=TARGET,
                workbooks=[],
                playwright_runner=runner_mock,
            )
            self.assertEqual(pw_report["status"], "skipped")
            self.assertEqual(pw_report["reason"], "empty-workbook-selection")
            self.assertFalse(pw_report["playwrightVerified"])
            self.assertEqual(pw_report["workbooks"], [])
            self.assertEqual(runner_mock.call_count, 0)

    def test_browser_verification_rejects_unfinished_login_empty_iframe_and_unperformed_interactions(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )

            base_valid = {
                "displayName": "Atlassian Jira Audit",
                "instanceId": INSTANCE_ID,
                "status": "passed",
                "authenticated": True,
                "portalUrl": "https://security.microsoft.com/workbooks",
                "observedTenantId": TARGET["tenantId"],
                "observedWorkspaceResourceId": TARGET["workspaceResourceId"],
                "observedWorkbookId": INSTANCE_ID,
                "tilesRendered": True,
                "renderedDataRows": [{"row": 1, "value": "ok"}],
                "performedInteractions": [
                    {
                        "id": f"ui-{kind}",
                        "kind": kind,
                        "action": "verify",
                        "selector": f"#wb-{kind}",
                        "assertions": [
                            {"selector": f"#wb-{kind}", "kind": "text", "expected": "ok", "actual": "ok"}
                        ],
                    }
                    for kind in ("open", "parameters", "tiles", "tabs", "conditional")
                ],
                "queryErrors": [],
                "javascriptErrors": [],
                "saveEditObserved": False,
            }

            # 1. Unfinished login (authenticated=False or login interstitial or non-portal hostname)
            for invalid_auth in (
                {**base_valid, "authenticated": False},
                {**base_valid, "domSnippets": ["Sign in to your account"]},
                {**base_valid, "portalUrl": "https://login.microsoftonline.com/common/oauth2/v2.0/authorize"},
            ):
                res = verify_deployed_workbooks_playwright(
                    root,
                    target=TARGET,
                    playwright_runner=lambda wb, _tgt, payload=invalid_auth: {**payload, "workbook": wb},
                )
                self.assertEqual(res["status"], "failed")
                self.assertFalse(res["playwrightVerified"])

            # 2. Iframe containing only 'No results found' without emptyDataAssertions -> rejected
            empty_iframe_res = verify_deployed_workbooks_playwright(
                root,
                target=TARGET,
                playwright_runner=lambda wb, _tgt: {
                    **base_valid,
                    "workbook": wb,
                    "renderedDataRows": [],
                    "domSnippets": ["No results found"],
                },
            )
            self.assertEqual(empty_iframe_res["status"], "failed")
            self.assertFalse(empty_iframe_res["playwrightVerified"])
            self.assertTrue(
                any("no results" in r.lower() or "emptydataassertions" in r.lower() for r in empty_iframe_res["reasons"])
            )

            # 3. Expected empty data WITH verified emptyDataAssertions -> accepted
            expected_empty_res = verify_deployed_workbooks_playwright(
                root,
                target=TARGET,
                playwright_runner=lambda wb, _tgt: {
                    **base_valid,
                    "workbook": wb,
                    "renderedDataRows": [],
                    "domSnippets": ["No results found"],
                    "emptyDataAssertions": [
                        {"selector": "#empty-banner", "kind": "count", "expected": 0, "actual": 0}
                    ],
                },
            )
            self.assertEqual(expected_empty_res["status"], "passed")
            self.assertTrue(expected_empty_res["playwrightVerified"])

            # 4. Unperformed interactions or missing/mismatched interaction assertions -> rejected
            for bad_interactions in (
                [],
                [{"id": "param-1", "kind": "parameters", "action": "select", "selector": "#p", "performed": False, "assertions": [{"selector": "#t", "kind": "text", "expected": "a", "actual": "a"}]}],
                [{"id": "param-1", "kind": "parameters", "action": "select", "selector": "#p", "assertions": []}],
                [{"id": "param-1", "kind": "parameters", "action": "select", "selector": "#p", "assertions": [{"selector": "#t", "kind": "text", "expected": "a", "actual": "b"}]}],
            ):
                bad_int_res = verify_deployed_workbooks_playwright(
                    root,
                    target=TARGET,
                    playwright_runner=lambda wb, _tgt, interactions=bad_interactions: {
                        **base_valid,
                        "workbook": wb,
                        "performedInteractions": interactions,
                    },
                )
                self.assertEqual(bad_int_res["status"], "failed")
                self.assertFalse(bad_int_res["playwrightVerified"])

    def test_kql_failure_is_preserved_when_browser_ui_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            ev_dir = root / "Evidence"
            wb_dir.mkdir(parents=True)
            ev_dir.mkdir(parents=True)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )

            ev_path = ev_dir / "qualification-evidence.json"
            kql_error = "SemanticalError: Failed to resolve table or column expression named 'MissingTable_CL'"
            ev_path.write_text(
                json.dumps(
                    {
                        "solution": "TestSolution",
                        "kqlVerification": {
                            "status": "failed",
                            "passed": False,
                            "executedQueryCount": 4,
                            "failedQueryCount": 1,
                            "errors": [kql_error],
                        },
                        "workbookQualification": {
                            "status": "failed",
                            "passed": False,
                            "unresolvableErrors": [kql_error],
                        },
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )

            res = verify_deployed_workbooks_playwright(
                root,
                target=TARGET,
                playwright_runner=lambda wb, _tgt: {
                    "workbook": wb,
                    "displayName": "Atlassian Jira Audit",
                    "instanceId": INSTANCE_ID,
                    "status": "passed",
                    "authenticated": True,
                    "portalUrl": "https://security.microsoft.com/workbooks",
                    "observedTenantId": TARGET["tenantId"],
                    "observedWorkspaceResourceId": TARGET["workspaceResourceId"],
                    "observedWorkbookId": INSTANCE_ID,
                    "tilesRendered": True,
                    "renderedDataRows": [{"row": 1}],
                    "performedInteractions": [
                        {
                            "id": f"ui-{kind}",
                            "kind": kind,
                            "action": "verify",
                            "selector": f"#wb-{kind}",
                            "assertions": [
                                {"selector": f"#wb-{kind}", "kind": "text", "expected": "ok", "actual": "ok"}
                            ],
                        }
                        for kind in ("open", "parameters", "tiles", "tabs", "conditional")
                    ],
                    "queryErrors": [],
                    "javascriptErrors": [],
                    "saveEditObserved": False,
                },
            )
            self.assertEqual(res["status"], "passed")
            self.assertTrue(res["playwrightVerified"])

            updated_ev = json.loads(ev_path.read_text(encoding="utf-8"))
            self.assertEqual(updated_ev["uiTraversal"]["status"], "passed")
            self.assertTrue(updated_ev["uiTraversal"]["domVerified"])
            self.assertEqual(updated_ev["kqlVerification"]["status"], "failed")
            self.assertEqual(updated_ev["workbookQualification"]["kqlStatus"], "failed")
            self.assertEqual(updated_ev["workbookQualification"]["browserStatus"], "passed")
            self.assertEqual(updated_ev["workbookQualification"]["status"], "failed")
            self.assertFalse(updated_ev["workbookQualification"]["passed"])
            self.assertIn(kql_error, updated_ev["workbookQualification"]["unresolvableErrors"])

    def test_readback_rejects_empty_content_absent_provenance_and_mismatched_fields(self) -> None:
        doc = workbook_document()
        _, expected_payload, _ = graph_workbook_payload(
            doc,
            package_context={"packageId": "testpublisher.test-sentinel", "packageVersion": "3.2.2"},
        )
        valid_readback = {
            "id": INSTANCE_ID,
            "name": expected_payload["name"],
            "content": json.loads(json.dumps(expected_payload["content"])),
        }
        content_ok, prov_ok = _verify_workbook_readback(
            valid_readback,
            expected_instance_id=INSTANCE_ID,
            expected_payload=expected_payload,
        )
        self.assertTrue(content_ok)
        self.assertTrue(prov_ok)

        for mutated_readback in (
            # Empty content object
            {"id": INSTANCE_ID, "name": expected_payload["name"], "content": {}},
            # Empty items array
            {
                "id": INSTANCE_ID,
                "name": expected_payload["name"],
                "content": {**expected_payload["content"], "items": []},
            },
            # Absent contentProvenance
            {
                "id": INSTANCE_ID,
                "name": expected_payload["name"],
                "content": {k: v for k, v in expected_payload["content"].items() if k != "contentProvenance"},
            },
            # Empty contentProvenance
            {
                "id": INSTANCE_ID,
                "name": expected_payload["name"],
                "content": {**expected_payload["content"], "contentProvenance": {}},
            },
            # Mismatched provenance contentId
            {
                "id": INSTANCE_ID,
                "name": expected_payload["name"],
                "content": {
                    **expected_payload["content"],
                    "contentProvenance": {
                        **expected_payload["content"]["contentProvenance"],
                        "contentId": "00000000-0000-4000-8000-000000000000",
                    },
                },
            },
            # Mismatched workbook id
            {**valid_readback, "id": "00000000-0000-4000-8000-000000000000"},
            # Mismatched workbook name
            {**valid_readback, "name": "Different Workbook"},
            # Mutated items payload
            {
                "id": INSTANCE_ID,
                "name": expected_payload["name"],
                "content": {
                    **expected_payload["content"],
                    "items": [{"type": 1, "content": {"json": "tampered"}}],
                },
            },
            # Unexpected extra key in content
            {
                "id": INSTANCE_ID,
                "name": expected_payload["name"],
                "content": {
                    **expected_payload["content"],
                    "unexpectedExtraKey": "tampered",
                },
            },
        ):
            bad_content_ok, bad_prov_ok = _verify_workbook_readback(
                mutated_readback,
                expected_instance_id=INSTANCE_ID,
                expected_payload=expected_payload,
            )
            self.assertFalse(bool(bad_content_ok and bad_prov_ok))

    def test_approval_rejects_secret_tokens_and_evidence_redacts_urls_and_tokens(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )

            for secret_ref in (
                "https://portal.azure.com/#access_token=SECRET_TOKEN_VALUE",
                "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9",
                "client_secret=super-secret-value",
                "encoded%20secret",
            ):
                with self.assertRaises(ValueError):
                    approve_workbook_deployment(
                        root,
                        target=TARGET,
                        reference=secret_ref,
                    )

            res = verify_deployed_workbooks_playwright(
                root,
                target=TARGET,
                playwright_runner=lambda wb, _tgt: {
                    "workbook": wb,
                    "displayName": "Atlassian Jira Audit",
                    "instanceId": INSTANCE_ID,
                    "status": "failed",
                    "authenticated": True,
                    "portalUrl": "https://security.microsoft.com/workbooks?access_token=LEAKED_URL_TOKEN",
                    "tilesRendered": False,
                    "queryErrors": [
                        "Request failed for user alice@contoso.com with Bearer eyJ0eXAiOiJKV1Qi and client_secret=LEAKED_CLIENT_SECRET"
                    ],
                    "javascriptErrors": ["token=LEAKED_JS_TOKEN"],
                },
            )
            self.assertEqual(res["status"], "failed")
            ev_text = (root / "Evidence" / "qualification-evidence.json").read_text(encoding="utf-8")
            self.assertNotIn("LEAKED_URL_TOKEN", ev_text)
            self.assertNotIn("LEAKED_CLIENT_SECRET", ev_text)
            self.assertNotIn("LEAKED_JS_TOKEN", ev_text)
            self.assertNotIn("eyJ0eXAiOiJKV1Qi", ev_text)
            self.assertNotIn("alice@contoso.com", ev_text)

    def test_cli_deploy_and_verify_workbooks_exit_nonzero_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )

            # 1. deploy-workbooks --no-workbooks returns nonzero (status == skipped)
            with mock.patch(
                "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                return_value=TARGET,
            ):
                rc_empty = cli_main(["deploy-workbooks", "--solution", str(root), "--no-workbooks"])
            self.assertEqual(rc_empty, 1)

            # 2. deploy-workbooks with failed readback returns nonzero (1)
            bad_readback = {
                "id": INSTANCE_ID,
                "name": "Wrong Name",
                "content": {"version": "Notebook/1.0", "items": []},
            }
            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                    return_value=TARGET,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value="sample-token",
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                    side_effect=[(200, bad_readback), (200, bad_readback)],
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                rc_fail = cli_main(["deploy-workbooks", "--solution", str(root)])
            self.assertEqual(rc_fail, 1)

            # 3. verify-workbooks-playwright returns nonzero (1) when verification fails
            with mock.patch(
                "solution_manager.qualification.workbook_playwright.verify_deployed_workbooks_playwright",
                return_value={"status": "failed", "playwrightVerified": False},
            ):
                rc_pw_fail = cli_main(["verify-workbooks-playwright", "--solution", str(root)])
            self.assertEqual(rc_pw_fail, 1)

    def test_cli_plan_review_revoke_and_deploy_workbooks_flow(self) -> None:
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            doc = workbook_document()
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(doc), encoding="utf-8"
            )
            doc_two = workbook_document(
                content_id="99999999-9999-4999-8999-999999999999",
                instance_id="88888888-8888-4888-8888-888888888888",
                display_name="Second Workbook",
            )
            (wb_dir / "SecondWorkbook.json").write_text(
                json.dumps(doc_two), encoding="utf-8"
            )
            _, expected_payload, _ = graph_workbook_payload(
                doc,
                package_context={
                    "packageId": "testpublisher.test-sentinel",
                    "packageVersion": "3.2.2",
                },
            )
            valid_readback = {
                "id": INSTANCE_ID,
                "name": expected_payload["name"],
                "content": json.loads(json.dumps(expected_payload["content"])),
            }

            with mock.patch(
                "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                return_value=TARGET,
            ):
                # 1. Explicit empty selection via --no-workbooks plans 0 workbooks
                buf_empty = io.StringIO()
                with redirect_stdout(buf_empty):
                    rc_plan_empty = cli_main(
                        ["plan-workbook-deployment", "--solution", str(root), "--no-workbooks"]
                    )
                self.assertEqual(rc_plan_empty, 0)
                empty_plan = json.loads(buf_empty.getvalue())
                self.assertEqual(empty_plan["selectedWorkbooks"], [])
                self.assertEqual(empty_plan["workbooks"], [])

                # 2. Plan scoped to a single workbook via CLI
                buf_plan = io.StringIO()
                with redirect_stdout(buf_plan):
                    rc_plan = cli_main(
                        [
                            "plan-workbook-deployment",
                            "--solution",
                            str(root),
                            "--workbook",
                            "AtlassianJiraAudit",
                        ]
                    )
                self.assertEqual(rc_plan, 0)
                plan_out = json.loads(buf_plan.getvalue())
                scope_sha = plan_out["scopeSha256"]
                self.assertEqual(
                    plan_out["selectedWorkbooks"],
                    ["XDR Workbooks/AtlassianJiraAudit.json"],
                )

                # 3. Stale/mismatched scope hash is rejected by CLI review with nonzero exit code
                rc_stale = cli_main(
                    [
                        "review-workbook-deployment",
                        "--solution",
                        str(root),
                        "--expected-scope-sha256",
                        "deadbeef",
                        "--actor",
                        "tester@contoso.com",
                        "--reference",
                        "CLI-TEST-STALE",
                        "--decision",
                        "approved",
                    ]
                )
                self.assertEqual(rc_stale, 2)

                # 4. Declined decision records unapproved receipt and blocks deploy-workbooks
                buf_declined = io.StringIO()
                with redirect_stdout(buf_declined):
                    rc_declined = cli_main(
                        [
                            "review-workbook-deployment",
                            "--solution",
                            str(root),
                            "--expected-scope-sha256",
                            scope_sha,
                            "--actor",
                            "tester@contoso.com",
                            "--reference",
                            "CLI-TEST-DECLINE",
                            "--decision",
                            "declined",
                        ]
                    )
                self.assertEqual(rc_declined, 0)
                declined_receipt = json.loads(buf_declined.getvalue())
                self.assertFalse(declined_receipt["approved"])
                self.assertEqual(declined_receipt["status"], "rejected")

                with mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request"
                ) as graph_declined:
                    rc_deploy_declined = cli_main(
                        [
                            "deploy-workbooks",
                            "--solution",
                            str(root),
                            "--workbook",
                            "AtlassianJiraAudit",
                        ]
                    )
                self.assertEqual(rc_deploy_declined, 2)
                graph_declined.assert_not_called()

                # 5. Approved CLI review using plan scopeSha256 (inferring saved plan workbook selection)
                buf_approved = io.StringIO()
                with redirect_stdout(buf_approved):
                    rc_approved = cli_main(
                        [
                            "review-workbook-deployment",
                            "--solution",
                            str(root),
                            "--expected-scope-sha256",
                            scope_sha,
                            "--actor",
                            "tester@contoso.com",
                            "--reference",
                            "CLI-TEST-APPROVE",
                            "--decision",
                            "approved",
                        ]
                    )
                self.assertEqual(rc_approved, 0)
                approved_receipt = json.loads(buf_approved.getvalue())
                self.assertTrue(approved_receipt["approved"])
                self.assertEqual(approved_receipt["scopeSha256"], scope_sha)

                # Out-of-scope deploy (omitting --workbook when only 1 of 2 was approved) fails with nonzero exit code
                with mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request"
                ) as graph_oos:
                    rc_deploy_oos = cli_main(["deploy-workbooks", "--solution", str(root)])
                self.assertEqual(rc_deploy_oos, 2)
                graph_oos.assert_not_called()

                # Matching exact-scope CLI deploy succeeds with exit code 0
                with (
                    mock.patch(
                        "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                        return_value="sample-token",
                    ),
                    mock.patch(
                        "sentinel_xdr_migration.workbook_deployment._graph_request",
                        side_effect=[(200, valid_readback), (200, valid_readback)],
                    ) as graph_ok,
                ):
                    rc_deploy_ok = cli_main(
                        [
                            "deploy-workbooks",
                            "--solution",
                            str(root),
                            "--workbook",
                            "AtlassianJiraAudit",
                        ]
                    )
                self.assertEqual(rc_deploy_ok, 0)
                self.assertEqual(graph_ok.call_count, 2)

                # 6. Revoke approval via CLI and confirm subsequent deploy is blocked
                buf_revoke = io.StringIO()
                with redirect_stdout(buf_revoke):
                    rc_revoke = cli_main(
                        [
                            "revoke-workbook-deployment",
                            "--solution",
                            str(root),
                            "--actor",
                            "tester@contoso.com",
                            "--reference",
                            "CLI-TEST-REVOKE",
                        ]
                    )
                self.assertEqual(rc_revoke, 0)
                revoked_receipt = json.loads(buf_revoke.getvalue())
                self.assertTrue(revoked_receipt["revoked"])
                self.assertFalse(revoked_receipt["approved"])

                with mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request"
                ) as graph_revoked:
                    rc_deploy_revoked = cli_main(
                        [
                            "deploy-workbooks",
                            "--solution",
                            str(root),
                            "--workbook",
                            "AtlassianJiraAudit",
                        ]
                    )
                self.assertEqual(rc_deploy_revoked, 2)
                graph_revoked.assert_not_called()

    def test_alert_type_is_not_globally_aliased_to_category(self) -> None:
        self.assertNotIn("AlertType", SECURITY_ALERT_DIRECT_COLUMN_MAP)
        self.assertNotIn("AlertType", SECURITY_ALERT_COMPAT_ALIAS_EXPRESSIONS)
        rewritten, _notes, _renamed = convert_security_alert_incident_query(
            "SecurityAlert | where AlertType == 'VendorSpecificAlertCode' | project AlertName, AlertType"
        )
        self.assertIn("AlertType", rewritten)
        self.assertNotIn("AlertType = Category", rewritten)

    def test_runner_cannot_bypass_required_ui_kinds_and_data_connector_verification_is_read_only(self) -> None:
        import struct
        import zlib
        from solution_manager.qualification.workbook_playwright import (
            PORTAL_HOSTS,
            save_sanitized_evidence_screenshot,
            verify_data_connectors_playwright,
        )

        self.assertIn("security.microsoft.com", PORTAL_HOSTS)
        self.assertIn("portal.azure.com", PORTAL_HOSTS)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            dc_dir = root / "Data Connectors"
            wb_dir.mkdir(parents=True)
            dc_dir.mkdir(parents=True)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )
            (dc_dir / "AtlassianJiraAudit_Connector.json").write_text(
                json.dumps({"id": "AtlassianJiraAudit", "title": "Atlassian Jira Audit"}),
                encoding="utf-8",
            )

            # 1. Partial checkedKinds (omitting parameters/tabs/conditional) must FAIL
            partial_res = verify_deployed_workbooks_playwright(
                root,
                target=TARGET,
                playwright_runner=lambda wb, _tgt: {
                    "workbook": wb,
                    "displayName": "Atlassian Jira Audit",
                    "instanceId": INSTANCE_ID,
                    "status": "passed",
                    "authenticated": True,
                    "portalUrl": "https://security.microsoft.com/workbooks",
                    "observedTenantId": TARGET["tenantId"],
                    "observedWorkspaceResourceId": TARGET["workspaceResourceId"],
                    "observedWorkbookId": INSTANCE_ID,
                    "tilesRendered": True,
                    "renderedDataRows": [{"row": 1}],
                    "checkedKinds": ["open", "tiles"],
                    "performedInteractions": [
                        {
                            "id": f"ui-{kind}",
                            "kind": kind,
                            "action": "verify",
                            "selector": f"#wb-{kind}",
                            "assertions": [
                                {"selector": f"#wb-{kind}", "kind": "text", "expected": "ok", "actual": "ok"}
                            ],
                        }
                        for kind in ("open", "tiles")
                    ],
                    "queryErrors": [],
                    "javascriptErrors": [],
                    "saveEditObserved": False,
                },
            )
            self.assertEqual(partial_res["status"], "failed")
            self.assertFalse(partial_res["playwrightVerified"])
            self.assertEqual(
                set(partial_res["workbooks"][0]["missingKinds"]),
                {"parameters", "tabs", "conditional"},
            )

            # 2. Sanitized PNG screenshot strips tEXt metadata chunks and writes under Evidence/screenshots/
            def _make_png_with_text_chunk(secret_text: bytes) -> bytes:
                def _chunk(ctype: bytes, data: bytes) -> bytes:
                    crc = zlib.crc32(ctype + data) & 0xFFFFFFFF
                    return struct.pack(">I", len(data)) + ctype + data + struct.pack(">I", crc)

                ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
                idat = zlib.compress(b"\x00\xff\x00\x00")
                return (
                    b"\x89PNG\r\n\x1a\n"
                    + _chunk(b"IHDR", ihdr)
                    + _chunk(b"tEXt", b"Author\x00" + secret_text)
                    + _chunk(b"IDAT", idat)
                    + _chunk(b"IEND", b"")
                )

            raw_png = _make_png_with_text_chunk(b"alice@contoso.com-secret-metadata")
            rel_shot = save_sanitized_evidence_screenshot(root, raw_png, slug="workbook-AtlassianJiraAudit")
            self.assertEqual(rel_shot, "Evidence/screenshots/workbook-AtlassianJiraAudit.png")
            saved_bytes = (root / rel_shot).read_bytes()
            self.assertNotIn(b"alice@contoso.com", saved_bytes)
            self.assertNotIn(b"tEXt", saved_bytes)

            # 3. Data Connector UI verification passes when read-only and fails if Connect mutation is observed
            valid_dc_interactions = [
                {
                    "id": f"dc-{kind}",
                    "kind": kind,
                    "action": "inspect",
                    "selector": f"#dc-{kind}",
                    "assertions": [
                        {"selector": f"#dc-{kind}", "kind": "text", "expected": "ok", "actual": "ok"}
                    ],
                }
                for kind in ("open", "metadata", "logo", "instructions", "connectivity")
            ]
            dc_pass = verify_data_connectors_playwright(
                root,
                target=TARGET,
                playwright_runner=lambda dc, _tgt: {
                    "connector": dc,
                    "status": "passed",
                    "authenticated": True,
                    "portalUrl": "https://portal.azure.com/#view/Microsoft_Azure_Security_Insights/DataConnectorsBlade",
                    "logoNaturalWidth": 64,
                    "performedInteractions": valid_dc_interactions,
                    "screenshotBytes": raw_png,
                    "queryErrors": [],
                    "javascriptErrors": [],
                },
            )
            self.assertEqual(dc_pass["status"], "passed")
            self.assertTrue(dc_pass["playwrightVerified"])
            self.assertTrue(dc_pass["readOnlyVerified"])
            self.assertIn("Evidence/screenshots/connector-AtlassianJiraAudit_Connector.png", dc_pass["screenshots"])

            dc_mutated = verify_data_connectors_playwright(
                root,
                target=TARGET,
                playwright_runner=lambda dc, _tgt: {
                    "connector": dc,
                    "status": "passed",
                    "authenticated": True,
                    "portalUrl": "https://portal.azure.com/#view/Microsoft_Azure_Security_Insights/DataConnectorsBlade",
                    "logoNaturalWidth": 64,
                    "connectClicked": True,
                    "performedInteractions": valid_dc_interactions,
                    "queryErrors": [],
                    "javascriptErrors": [],
                },
            )
            self.assertEqual(dc_mutated["status"], "failed")
            self.assertFalse(dc_mutated["playwrightVerified"])
            self.assertFalse(dc_mutated["readOnlyVerified"])

            # 4. Subsequent passing workbook Playwright update must NOT overwrite a failed Data Connector UI check
            from solution_manager.qualification.workbook_playwright import (
                REQUIRED_UI_KINDS,
                _is_benign_portal_console_error,
                live_playwright_data_connector_runner,
                update_qualification_evidence_from_playwright,
                verify_workbook_playwright_rendering,
            )

            def _passing_runner_payload(wb: str) -> dict:
                return {
                    "workbook": wb,
                    "displayName": "Atlassian Jira Audit",
                    "instanceId": INSTANCE_ID,
                    "status": "passed",
                    "authenticated": True,
                    "portalUrl": "https://security.microsoft.com/workbooks",
                    "observedTenantId": TARGET["tenantId"],
                    "observedWorkspaceResourceId": TARGET["workspaceResourceId"],
                    "observedWorkbookId": INSTANCE_ID,
                    "tilesRendered": True,
                    "renderedDataRows": [{"row": 1}],
                    "performedInteractions": [
                        {
                            "id": f"ui-{kind}",
                            "kind": kind,
                            "action": "verify",
                            "selector": f"#wb-{kind}",
                            "assertions": [
                                {
                                    "selector": f"#wb-{kind}",
                                    "kind": "text",
                                    "expected": "ok",
                                    "actual": "ok",
                                }
                            ],
                        }
                        for kind in ("open", "parameters", "tiles", "tabs", "conditional")
                    ],
                    "queryErrors": [],
                    "javascriptErrors": [],
                    "saveEditObserved": False,
                }

            wb_pass_result = verify_workbook_playwright_rendering(
                root,
                workbooks=["XDR Workbooks/AtlassianJiraAudit.json"],
                target=TARGET,
                playwright_runner=lambda wb, _tgt: _passing_runner_payload(wb),
            )
            self.assertEqual(wb_pass_result["status"], "passed")
            wb_item = wb_pass_result["workbooks"][0]
            self.assertTrue(wb_item["domVerified"])
            self.assertEqual(wb_item["proofContract"], "playwright-dom-v1")
            self.assertEqual(wb_item["portalHost"], "security.microsoft.com")
            self.assertTrue(wb_item["workspaceObserved"])
            self.assertEqual(wb_item["verifiedUiKinds"], sorted(REQUIRED_UI_KINDS))

            ev_path = update_qualification_evidence_from_playwright(root, wb_pass_result)
            persisted_ev = json.loads(ev_path.read_text(encoding="utf-8"))
            wb_persisted = persisted_ev["uiTraversal"]["workbookPortalVerification"][0]
            self.assertTrue(wb_persisted["domVerified"])
            self.assertEqual(wb_persisted["proofContract"], "playwright-dom-v1")
            self.assertEqual(wb_persisted["portalHost"], "security.microsoft.com")
            self.assertTrue(wb_persisted["workspaceObserved"])
            self.assertEqual(wb_persisted["verifiedUiKinds"], sorted(REQUIRED_UI_KINDS))
            self.assertFalse(persisted_ev["dataConnectors"]["playwrightVerified"])
            self.assertEqual(persisted_ev["dataConnectors"]["status"], "failed")
            self.assertFalse(persisted_ev["uiTraversal"]["passed"])
            self.assertFalse(persisted_ev["uiTraversal"]["domVerified"])
            self.assertEqual(persisted_ev["uiTraversal"]["status"], "failed")
            self.assertTrue(persisted_ev["uiTraversal"]["errors"])

            # 5. Console error filter must NOT suppress generic failed-to-load-resource or HTTP 400 errors
            self.assertFalse(
                _is_benign_portal_console_error(
                    "Failed to load resource: the server responded with a status of 400 ()"
                )
            )
            self.assertFalse(
                _is_benign_portal_console_error(
                    "Got error from API: Request failed with status code 400"
                )
            )
            self.assertFalse(
                _is_benign_portal_console_error(
                    "Not able to retrieve AlwaysUseUTC from user settings",
                    "https://reactblade.portal.azure.net/workbook.js",
                )
            )
            self.assertFalse(
                _is_benign_portal_console_error(
                    "Not able to retrieve AlwaysUseUTC from user settings",
                    "https://sub.reactblade.portal.azure.net/workbook.js",
                )
            )
            self.assertTrue(
                _is_benign_portal_console_error(
                    "Not able to retrieve AlwaysUseUTC from user settings",
                    "https://res.public.onecdn.static.microsoft/m365shell.js",
                )
            )

            # 5b. Retrying verify_data_connectors_playwright with a passing runner recovers uiTraversal when workbooks already passed
            dc_retry_res = verify_data_connectors_playwright(
                root,
                target=TARGET,
                update_evidence=True,
                playwright_runner=lambda dc_rel, _tgt: {
                    "connector": dc_rel,
                    "status": "passed",
                    "authenticated": True,
                    "portalUrl": "https://portal.azure.com/#blade/Microsoft_Azure_Security_Insights/DataConnectorsBlade",
                    "logoNaturalWidth": 64,
                    "mutationObserved": False,
                    "screenshotBytes": raw_png,
                    "performedInteractions": valid_dc_interactions,
                    "queryErrors": [],
                    "javascriptErrors": [],
                },
            )
            self.assertEqual(dc_retry_res["status"], "passed")
            recovered_ev = json.loads(ev_path.read_text(encoding="utf-8"))
            self.assertEqual(recovered_ev["dataConnectors"]["status"], "passed")
            self.assertTrue(recovered_ev["uiTraversal"]["passed"])
            self.assertTrue(recovered_ev["uiTraversal"]["domVerified"])
            self.assertEqual(recovered_ev["uiTraversal"]["status"], "passed")
            self.assertNotIn("errors", recovered_ev["uiTraversal"])

            # 6. Assertions with expected != actual OR omitting expected/actual must fail even if verified=True is claimed
            tampered_payload = _passing_runner_payload("XDR Workbooks/AtlassianJiraAudit.json")
            tampered_payload["performedInteractions"][1]["assertions"] = [
                {
                    "selector": "[role='combobox']",
                    "kind": "count",
                    "expected": 2,
                    "actual": 0,
                    "verified": True,
                }
            ]
            tampered_res = verify_workbook_playwright_rendering(
                root,
                workbooks=["XDR Workbooks/AtlassianJiraAudit.json"],
                target=TARGET,
                playwright_runner=lambda _wb, _tgt: tampered_payload,
            )
            self.assertEqual(tampered_res["status"], "failed")
            self.assertIn("parameters", tampered_res["workbooks"][0]["missingKinds"])

            missing_expected_payload = _passing_runner_payload("XDR Workbooks/AtlassianJiraAudit.json")
            missing_expected_payload["performedInteractions"][1]["assertions"] = [
                {
                    "selector": "[role='combobox']",
                    "kind": "visible",
                    "verified": True,
                }
            ]
            missing_expected_res = verify_workbook_playwright_rendering(
                root,
                workbooks=["XDR Workbooks/AtlassianJiraAudit.json"],
                target=TARGET,
                playwright_runner=lambda _wb, _tgt: missing_expected_payload,
            )
            self.assertEqual(missing_expected_res["status"], "failed")
            self.assertIn("parameters", missing_expected_res["workbooks"][0]["missingKinds"])

            nonexistent_shot_payload = _passing_runner_payload("XDR Workbooks/AtlassianJiraAudit.json")
            nonexistent_shot_payload["screenshotPath"] = "Evidence/screenshots/does-not-exist.png"
            nonexistent_shot_res = verify_workbook_playwright_rendering(
                root,
                workbooks=["XDR Workbooks/AtlassianJiraAudit.json"],
                target=TARGET,
                playwright_runner=lambda _wb, _tgt: nonexistent_shot_payload,
            )
            self.assertEqual(nonexistent_shot_res["status"], "failed")
            self.assertFalse(nonexistent_shot_res["workbooks"][0]["domVerified"])

            corrupt_bytes_payload = _passing_runner_payload("XDR Workbooks/AtlassianJiraAudit.json")
            corrupt_bytes_payload["screenshotBytes"] = b"not-a-valid-png"
            corrupt_bytes_res = verify_workbook_playwright_rendering(
                root,
                workbooks=["XDR Workbooks/AtlassianJiraAudit.json"],
                target=TARGET,
                playwright_runner=lambda _wb, _tgt: corrupt_bytes_payload,
            )
            self.assertEqual(corrupt_bytes_res["status"], "failed")
            self.assertFalse(corrupt_bytes_res["workbooks"][0]["domVerified"])
            self.assertFalse(corrupt_bytes_res["workbooks"][0]["workspaceObserved"])

            # 7. live_playwright_data_connector_runner rejects paths outside solution root
            self.assertTrue(callable(live_playwright_data_connector_runner))
            with self.assertRaises(ValueError):
                live_playwright_data_connector_runner(
                    "../outside.json",
                    TARGET,
                    solution_root=root,
                )

    def test_blocks_when_sentinel_source_workbook_is_modified(self) -> None:
        import hashlib

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "AtlassianJiraAudit"
            (root / "Workbooks").mkdir(parents=True, exist_ok=True)
            (root / "XDR Workbooks").mkdir(parents=True, exist_ok=True)
            source_file = root / "Workbooks" / "AtlassianJiraAudit.json"
            original_bytes = b'{"version": "Notebook/1.0", "items": []}\n'
            source_file.write_bytes(original_bytes)
            original_sha = hashlib.sha256(original_bytes).hexdigest()

            doc = workbook_document()
            doc["contentProvenance"]["source"]["sha256"] = original_sha
            (root / "XDR Workbooks" / "AtlassianJiraAudit.json").write_text(
                json.dumps(doc), encoding="utf-8"
            )

            # Mutate the Sentinel source workbook
            source_file.write_bytes(b'{"version": "Notebook/1.0", "items": [{"modified": true}]}\n')

            with self.assertRaisesRegex(
                ValueError,
                "Never modify Sentinel source workbooks under Workbooks/",
            ):
                verify_deployed_workbooks_playwright(
                    root,
                    target=TARGET,
                    playwright_runner=lambda wb, _tgt: {"status": "passed", "tilesRendered": True},
                )


if __name__ == "__main__":
    unittest.main()
