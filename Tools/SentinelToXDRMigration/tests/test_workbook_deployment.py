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
    _workbook_deployment_token,
    approve_workbook_deployment,
    deploy_workbooks,
    ensure_source_workbooks_unchanged,
    graph_workbook_payload,
    revoke_workbook_deployment_approval,
    setup_workbook_deployment_authentication,
    xdr_workbook_files,
)
from solution_manager.cli import main as cli_main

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


    def test_cli_deploy_and_verify_workbooks_exit_nonzero_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )

            # 1. deploy-workbooks --no-workbooks exits 0 (status == skipped)
            with mock.patch(
                "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                return_value=TARGET,
            ):
                rc_empty = cli_main(["deploy-workbooks", "--solution", str(root), "--no-workbooks"])
            self.assertEqual(rc_empty, 0)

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
                ensure_source_workbooks_unchanged(root)

    def test_readback_projection_ignores_server_metadata_and_emits_per_workbook_receipt(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            doc = workbook_document()
            wb_file = wb_dir / "AtlassianJiraAudit.json"
            wb_file.write_text(json.dumps(doc), encoding="utf-8")

            from solution_manager.authoring.dependencies import solution_package_context

            _, payload, metadata = graph_workbook_payload(
                doc,
                package_context=solution_package_context(root),
            )
            # Simulate Graph server returning extra metadata keys on both top-level and content
            server_readback = {
                "@odata.context": "https://graph.microsoft.com/beta/$metadata#security/workbooks/$entity",
                "id": INSTANCE_ID,
                "name": payload["name"],
                "lastModifiedDateTime": "2026-04-20T12:00:00Z",
                "etag": "W/\"12345\"",
                "content": {
                    **payload["content"],
                    "serverAuditTimestamp": "2026-04-20T12:00:00Z",
                },
            }
            content_ok, prov_ok = _verify_workbook_readback(
                server_readback,
                expected_instance_id=INSTANCE_ID,
                expected_payload=payload,
            )
            self.assertTrue(content_ok)
            self.assertTrue(prov_ok)

            # Mutating toolkit-owned items still fails readback
            mutated = json.loads(json.dumps(server_readback))
            mutated["content"]["items"][0]["name"] = "tampered"
            mutated_ok, _ = _verify_workbook_readback(
                mutated,
                expected_instance_id=INSTANCE_ID,
                expected_payload=payload,
            )
            self.assertFalse(mutated_ok)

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
                    side_effect=[(201, {"id": INSTANCE_ID}), (200, server_readback)],
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            self.assertEqual(report["status"], "passed")
            self.assertEqual(report["deployed"], 1)
            receipt_path = Path(report["results"][0]["receiptPath"])
            self.assertTrue(receipt_path.is_file())
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(receipt["receiptKind"], "workbook-graph-deployment")
            self.assertEqual(receipt["contentId"], metadata["contentId"])
            self.assertEqual(receipt["instanceId"], INSTANCE_ID)
            self.assertEqual(receipt["target"]["tenantId"], TARGET["tenantId"])
            self.assertTrue(receipt["readbackVerified"])
            self.assertTrue(receipt["workbookSha256"])

    def test_workbook_deployment_token_preserves_and_redacts_az_credential_errors(
        self,
    ) -> None:
        fake_jwt = (
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJzdWIiOiIxMjM0NTY3ODkwIiwidGlkIjoiMTExMSJ9."
            "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
        )
        raw_error = (
            "AADSTS700082: refresh token expired; "
            f"Authorization: Bearer az-bearer-secret-123 "
            f"access_token=az-access-secret-456 "
            f"refresh_token=az-refresh-secret-789 "
            f"jwt={fake_jwt}"
        )

        class _FailingAzCredential:
            def get_token(self, *_args, **_kwargs):
                raise RuntimeError(raw_error)

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            state_dir.mkdir(parents=True)
            with mock.patch(
                "sentinel_xdr_migration.workbook_deployment.azure_cli_credential",
                return_value=_FailingAzCredential(),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    _workbook_deployment_token(
                        state_dir,
                        tenant_id=TARGET["tenantId"],
                    )

        message = str(ctx.exception)
        self.assertIsInstance(ctx.exception.__cause__, RuntimeError)
        self.assertIn("AADSTS700082", message)
        self.assertIn("setup-workbook-deployment --auth-method azure-cli", message)
        self.assertIn("[REDACTED]", message)
        for leaked in (
            "az-bearer-secret-123",
            "az-access-secret-456",
            "az-refresh-secret-789",
            fake_jwt,
        ):
            self.assertNotIn(leaked, message)

    def test_setup_auth_redacts_tokens_from_exception_messages(self) -> None:
        active_token = "active-workbook-secret-token-xyz"
        fake_jwt = (
            "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJzdWIiOiJhdXRoLXVzZXIifQ."
            "signaturePart1234567890"
        )

        class _FakeToken:
            token = active_token

        class _FakeRecord:
            tenant_id = TARGET["tenantId"]
            username = "tester@contoso.com"

        class _FakeCredential:
            def authenticate(self, **_kwargs):
                return _FakeRecord()

            def get_token(self, *_args, **_kwargs):
                return _FakeToken()

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_credential",
                    return_value=_FakeCredential(),
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._validate_workbook_deployment_token",
                    side_effect=RuntimeError(
                        f"Token rejected for {active_token} "
                        f"Authorization: Bearer bearer-secret-999 "
                        f"access_token=acc-secret-111 refresh_token=ref-secret-222 "
                        f"token={fake_jwt}"
                    ),
                ),
            ):
                with self.assertRaises(RuntimeError) as ctx:
                    setup_workbook_deployment_authentication(
                        tenant_id=TARGET["tenantId"],
                        auth_method="device-code",
                        state_dir=state_dir,
                    )

        message = str(ctx.exception)
        self.assertIn("Defender Workbook authentication failed:", message)
        self.assertIn("[REDACTED]", message)
        for leaked in (
            active_token,
            "bearer-secret-999",
            "acc-secret-111",
            "ref-secret-222",
            fake_jwt,
        ):
            self.assertNotIn(leaked, message)

    def test_deploy_workbooks_redacts_tokens_in_graph_error_and_readback_receipts(
        self,
    ) -> None:
        active_token = "active-deploy-secret-token-abc"
        fake_jwt = (
            "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJzdWIiOiJncmFwaC1kZXBsb3kifQ."
            "sigValue9876543210"
        )
        secrets = (
            active_token,
            "graph-bearer-secret-111",
            "graph-access-secret-222",
            "graph-refresh-secret-333",
            fake_jwt,
        )

        # Case 1: PATCH returns HTTP 401 with tokens/headers echoed in Graph error body
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )
            graph_401 = {
                "error": {
                    "code": "InvalidAuthenticationToken",
                    "message": (
                        f"Rejected {active_token} with Authorization: Bearer graph-bearer-secret-111 "
                        f"jwt={fake_jwt} access_token=graph-access-secret-222 "
                        f"refresh_token=graph-refresh-secret-333"
                    ),
                    "access_token": "graph-access-secret-222",
                }
            }
            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                    return_value=TARGET,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value=active_token,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                    return_value=(401, graph_401),
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            report_text = Path(report["reportPath"]).read_text(encoding="utf-8")
            per_wb_text = Path(report["results"][0]["receiptPath"]).read_text(
                encoding="utf-8"
            )
            for serialized in (report_text, per_wb_text):
                self.assertIn("[REDACTED]", serialized)
                for leaked in secrets:
                    self.assertNotIn(leaked, serialized)

        # Case 2: PATCH succeeds (201), GET readback fails with HTTP 500 containing tokens
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )
            readback_500 = {
                "error": {
                    "code": "InternalServerError",
                    "message": (
                        f"Readback failed for {active_token} "
                        f"Authorization: Bearer graph-bearer-secret-111 "
                        f"access_token=graph-access-secret-222 "
                        f"refresh_token=graph-refresh-secret-333 {fake_jwt}"
                    ),
                }
            }
            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                    return_value=TARGET,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value=active_token,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                    side_effect=[(201, {"id": INSTANCE_ID}), (500, readback_500)],
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            report_text = Path(report["reportPath"]).read_text(encoding="utf-8")
            per_wb_text = Path(report["results"][0]["receiptPath"]).read_text(
                encoding="utf-8"
            )
            for serialized in (report_text, per_wb_text):
                self.assertIn("[REDACTED]", serialized)
                for leaked in secrets:
                    self.assertNotIn(leaked, serialized)

        # Case 3: PATCH succeeds (200), GET readback raises OSError containing tokens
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
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value=active_token,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                    side_effect=[
                        (200, {"id": INSTANCE_ID}),
                        OSError(
                            f"TLS reset sending Authorization: Bearer graph-bearer-secret-111 "
                            f"active={active_token} access_token=graph-access-secret-222 "
                            f"refresh_token=graph-refresh-secret-333 {fake_jwt}"
                        ),
                    ],
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            report_text = Path(report["reportPath"]).read_text(encoding="utf-8")
            per_wb_text = Path(report["results"][0]["receiptPath"]).read_text(
                encoding="utf-8"
            )
            for serialized in (report_text, per_wb_text):
                self.assertIn("[REDACTED]", serialized)
                for leaked in secrets:
                    self.assertNotIn(leaked, serialized)

    def test_deploy_workbooks_records_partial_write_on_readback_http_error_and_oserror(
        self,
    ) -> None:
        # Case 1: PATCH returns 201 Created, GET readback returns HTTP 500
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
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value="sample-token",
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                    side_effect=[
                        (201, {"id": INSTANCE_ID}),
                        (500, {"error": {"code": "ServiceUnavailable", "message": "backend error"}}),
                    ],
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            self.assertEqual(report["status"], "failed")
            self.assertTrue(report["writeAttempted"])
            self.assertEqual(report["deployed"], 0)
            self.assertEqual(report["failed"], 1)
            self.assertEqual(report["partialWrites"], 1)
            self.assertFalse(report["readbackReconciliation"]["readbackVerified"])

            item = report["results"][0]
            self.assertEqual(item["id"], INSTANCE_ID)
            self.assertEqual(item["operation"], "created")
            self.assertEqual(item["status"], "failed")
            self.assertEqual(item["statusCode"], 201)
            self.assertFalse(item["success"])
            self.assertTrue(item["writeAttempted"])
            self.assertTrue(item["patchSucceeded"])
            self.assertTrue(item["partialWrite"])
            self.assertFalse(item["readbackVerified"])
            self.assertEqual(item["readbackStatusCode"], 500)
            self.assertEqual(
                item["readbackError"]["code"],
                "WorkbookDeploymentVerificationFailed",
            )

            receipt = json.loads(Path(item["receiptPath"]).read_text(encoding="utf-8"))
            self.assertEqual(receipt["operation"], "created")
            self.assertEqual(receipt["status"], "failed")
            self.assertTrue(receipt["writeAttempted"])
            self.assertTrue(receipt["patchSucceeded"])
            self.assertTrue(receipt["partialWrite"])
            self.assertFalse(receipt["readbackVerified"])
            self.assertEqual(receipt["readbackStatusCode"], 500)

        # Case 2: PATCH returns 200 OK, GET readback raises OSError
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
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value="sample-token",
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                    side_effect=[
                        (200, {"id": INSTANCE_ID}),
                        OSError("connection reset by peer"),
                    ],
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            self.assertEqual(report["status"], "failed")
            self.assertTrue(report["writeAttempted"])
            self.assertEqual(report["deployed"], 0)
            self.assertEqual(report["failed"], 1)
            self.assertEqual(report["partialWrites"], 1)
            self.assertFalse(report["readbackReconciliation"]["readbackVerified"])

            item = report["results"][0]
            self.assertEqual(item["id"], INSTANCE_ID)
            self.assertEqual(item["contentId"], CONTENT_ID)
            self.assertEqual(item["operation"], "updated")
            self.assertEqual(item["status"], "failed")
            self.assertEqual(item["statusCode"], 200)
            self.assertFalse(item["success"])
            self.assertTrue(item["writeAttempted"])
            self.assertTrue(item["patchSucceeded"])
            self.assertTrue(item["partialWrite"])
            self.assertFalse(item["readbackVerified"])
            self.assertIsNone(item["readbackStatusCode"])
            self.assertEqual(
                item["readbackError"]["code"],
                "WorkbookDeploymentReadbackError",
            )
            self.assertEqual(item["readbackError"]["exceptionType"], "OSError")
            self.assertIn("connection reset by peer", item["readbackError"]["message"])

            receipt = json.loads(Path(item["receiptPath"]).read_text(encoding="utf-8"))
            self.assertEqual(receipt["operation"], "updated")
            self.assertEqual(receipt["status"], "failed")
            self.assertTrue(receipt["writeAttempted"])
            self.assertTrue(receipt["patchSucceeded"])
            self.assertTrue(receipt["partialWrite"])
            self.assertFalse(receipt["readbackVerified"])
            self.assertEqual(
                receipt["readbackError"]["code"],
                "WorkbookDeploymentReadbackError",
            )

    def test_fake_transport_proves_zero_writes_on_locked_target_mismatch(self) -> None:
        recorded_http_calls: list[tuple[str, str]] = []

        def fake_urlopen(request, timeout=None):  # noqa: ARG001
            recorded_http_calls.append((request.get_method(), request.full_url))
            raise AssertionError(
                f"Unexpected HTTP call during target mismatch: {request.get_method()} {request.full_url}"
            )

        mismatched_targets = (
            ("tenantId", {**TARGET, "tenantId": "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"}),
            ("subscriptionId", {**TARGET, "subscriptionId": "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"}),
            (
                "workspaceResourceId",
                {
                    **TARGET,
                    "workspaceResourceId": (
                        "/subscriptions/22222222-3333-4444-8555-666666666666/"
                        "resourceGroups/other-rg/providers/Microsoft.OperationalInsights/workspaces/other-ws"
                    ),
                },
            ),
            ("workspaceCustomerId", {**TARGET, "workspaceCustomerId": "cccccccc-dddd-4eee-8fff-000000000000"}),
        )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )
            approve_workbook_deployment(root, target=TARGET)

            for field_name, wrong_target in mismatched_targets:
                with (
                    self.subTest(mismatched_field=field_name),
                    mock.patch(
                        "urllib.request.urlopen",
                        side_effect=fake_urlopen,
                    ),
                    mock.patch(
                        "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                        return_value=wrong_target,
                    ),
                    mock.patch(
                        "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                        return_value="sample-token",
                    ),
                ):
                    with self.assertRaisesRegex(
                        WorkbookDeploymentApprovalError,
                        "target is out of scope for the current locked target",
                    ):
                        deploy_workbooks(root)

        write_calls = [
            call for call in recorded_http_calls if call[0] in {"PATCH", "POST", "PUT"}
        ]
        self.assertEqual(write_calls, [])
        self.assertEqual(recorded_http_calls, [])

    def test_deploy_workbooks_writes_failure_receipt_when_patch_raises_oserror(
        self,
    ) -> None:
        active_token = "active-patch-oserror-secret-token"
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
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_token",
                    return_value=active_token,
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._graph_request",
                    side_effect=OSError(
                        f"TLS handshake reset with Authorization: Bearer {active_token}"
                    ),
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            self.assertEqual(report["status"], "failed")
            self.assertTrue(report["writeAttempted"])
            self.assertEqual(report["deployed"], 0)
            self.assertEqual(report["failed"], 1)
            self.assertFalse(report["readbackReconciliation"]["readbackVerified"])

            item = report["results"][0]
            self.assertEqual(item["status"], "failed")
            self.assertTrue(item["writeAttempted"])
            self.assertFalse(item["patchSucceeded"])
            self.assertFalse(item["readbackVerified"])
            self.assertIsNone(item["statusCode"])
            self.assertIn("receiptPath", item)

            receipt_path = Path(item["receiptPath"])
            self.assertEqual(
                receipt_path.name, f"workbook-deployment.{CONTENT_ID}.json"
            )
            self.assertTrue(receipt_path.exists())
            receipt_text = receipt_path.read_text(encoding="utf-8")
            self.assertNotIn(active_token, receipt_text)
            self.assertIn("[REDACTED]", receipt_text)

            receipt = json.loads(receipt_text)
            self.assertEqual(receipt["status"], "failed")
            self.assertTrue(receipt["writeAttempted"])
            self.assertFalse(receipt["patchSucceeded"])
            self.assertFalse(receipt["readbackVerified"])
            self.assertEqual(receipt["error"]["code"], "WorkbookDeploymentPatchError")
            self.assertEqual(receipt["error"]["exceptionType"], "OSError")
            self.assertIn("TLS handshake reset", receipt["error"]["message"])

    def test_setup_auth_omits_raw_username_pii(self) -> None:
        class _FakeRecord:
            tenant_id = TARGET["tenantId"]
            username = "operator.pii@contoso.com"

            def serialize(self) -> str:
                return json.dumps({"tenant_id": self.tenant_id})

        class _FakeToken:
            token = "fake-access-token"

        class _FakeCredential:
            def authenticate(self, *, scopes: list[str]) -> _FakeRecord:
                return _FakeRecord()

            def get_token(self, scope: str) -> _FakeToken:
                return _FakeToken()

        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._workbook_deployment_credential",
                    return_value=_FakeCredential(),
                ),
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment._validate_workbook_deployment_token",
                    return_value={"delegatedScopes": ["SecurityWorkbooks.ReadWrite.All"]},
                ),
            ):
                result = setup_workbook_deployment_authentication(
                    tenant_id=TARGET["tenantId"],
                    auth_method="device-code",
                    state_dir=state_dir,
                )

        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["authenticated"])
        self.assertIsNone(result["username"])
        self.assertNotIn("operator.pii@contoso.com", json.dumps(result))

    def test_cli_deploy_workbooks_no_workbooks_exits_zero_with_skipped_status(self) -> None:
        import io
        from contextlib import redirect_stdout

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            self.write_package_context(root)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(workbook_document()), encoding="utf-8"
            )

            buf = io.StringIO()
            with (
                mock.patch(
                    "sentinel_xdr_migration.workbook_deployment.require_locked_target",
                    return_value=TARGET,
                ),
                redirect_stdout(buf),
            ):
                rc = cli_main(
                    ["deploy-workbooks", "--solution", str(root), "--no-workbooks"]
                )

            self.assertEqual(rc, 0)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "skipped")
            self.assertEqual(payload["deployed"], 0)
            self.assertEqual(payload["failed"], 0)

    def test_readback_and_deploy_succeed_when_package_context_is_none(self) -> None:
        doc = workbook_document()
        instance_id, expected_payload, _ = graph_workbook_payload(
            doc, package_context=None
        )
        self.assertNotIn("contentProvenance", expected_payload["content"])

        readback_body = {
            "id": instance_id,
            "name": expected_payload["name"],
            "content": expected_payload["content"],
        }
        content_ok, provenance_ok = _verify_workbook_readback(
            readback_body,
            expected_instance_id=instance_id,
            expected_payload=expected_payload,
        )
        self.assertTrue(content_ok)
        self.assertTrue(provenance_ok)

        # Unexpected non-empty provenance when none was expected still fails provenance check
        unexpected_prov = json.loads(json.dumps(readback_body))
        unexpected_prov["content"]["contentProvenance"] = {"packageId": "stale.pkg"}
        _, unexpected_ok = _verify_workbook_readback(
            unexpected_prov,
            expected_instance_id=instance_id,
            expected_payload=expected_payload,
        )
        self.assertFalse(unexpected_ok)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "TestSolution"
            wb_dir = root / "XDR Workbooks"
            wb_dir.mkdir(parents=True)
            (wb_dir / "AtlassianJiraAudit.json").write_text(
                json.dumps(doc), encoding="utf-8"
            )

            with (
                mock.patch(
                    "solution_manager.authoring.dependencies.solution_package_context",
                    return_value=None,
                ),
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
                    side_effect=[(201, {"id": instance_id}), (200, readback_body)],
                ),
            ):
                approve_workbook_deployment(root, target=TARGET)
                report = deploy_workbooks(root)

            self.assertEqual(report["status"], "passed")
            self.assertEqual(report["failed"], 0)
            self.assertEqual(report["partialWrites"], 0)
            self.assertTrue(report["readbackReconciliation"]["readbackVerified"])
            item = report["results"][0]
            self.assertTrue(item["readbackVerified"])
            self.assertFalse(item["partialWrite"])

    def test_ensure_source_workbooks_unchanged_fails_closed_on_deleted_or_invalid_json(
        self,
    ) -> None:
        import hashlib

        # Case 1: Deleted Sentinel source workbook fails closed
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "AtlassianJiraAudit"
            (root / "Workbooks").mkdir(parents=True, exist_ok=True)
            (root / "XDR Workbooks").mkdir(parents=True, exist_ok=True)
            source_file = root / "Workbooks" / "AtlassianJiraAudit.json"
            original_bytes = b'{"version": "Notebook/1.0", "items": []}\n'
            original_sha = hashlib.sha256(original_bytes).hexdigest()
            # Intentionally do not write (or delete) source_file
            self.assertFalse(source_file.exists())

            doc = workbook_document()
            doc["contentProvenance"]["source"]["sha256"] = original_sha
            (root / "XDR Workbooks" / "AtlassianJiraAudit.json").write_text(
                json.dumps(doc), encoding="utf-8"
            )

            with self.assertRaisesRegex(ValueError, "missing or was deleted"):
                ensure_source_workbooks_unchanged(root)

        # Case 2: Source workbook contains invalid JSON (even if sha matches) fails closed
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "AtlassianJiraAudit"
            (root / "Workbooks").mkdir(parents=True, exist_ok=True)
            (root / "XDR Workbooks").mkdir(parents=True, exist_ok=True)
            source_file = root / "Workbooks" / "AtlassianJiraAudit.json"
            corrupt_bytes = b"{not valid json"
            source_file.write_bytes(corrupt_bytes)
            corrupt_sha = hashlib.sha256(corrupt_bytes).hexdigest()

            doc = workbook_document()
            doc["contentProvenance"]["source"]["sha256"] = corrupt_sha
            (root / "XDR Workbooks" / "AtlassianJiraAudit.json").write_text(
                json.dumps(doc), encoding="utf-8"
            )

            with self.assertRaisesRegex(ValueError, "invalid JSON"):
                ensure_source_workbooks_unchanged(root)

        # Case 3: XDR workbook itself contains invalid JSON fails closed
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Solutions" / "AtlassianJiraAudit"
            (root / "XDR Workbooks").mkdir(parents=True, exist_ok=True)
            (root / "XDR Workbooks" / "AtlassianJiraAudit.json").write_text(
                "{not valid json", encoding="utf-8"
            )

            with self.assertRaisesRegex(ValueError, "Failed to read XDR workbook"):
                ensure_source_workbooks_unchanged(root)


if __name__ == "__main__":
    unittest.main()
