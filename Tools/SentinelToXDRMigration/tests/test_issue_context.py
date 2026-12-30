from __future__ import annotations

import json
from pathlib import Path

from solution_manager.cli import main
from solution_manager.reporting.issue_context import (
    collect_issue_context,
    resolve_local_logs_directory,
    sanitize_text,
    scan_public_markdown,
)


def test_sanitize_text_redacts_pii_and_secrets_while_preserving_public_paths(tmp_path: Path) -> None:
    repo_root = tmp_path / "Azure-Sentinel"
    raw = (
        f"User alice@contoso.com ran in {repo_root}\\Solutions\\CiscoDuo\\XDR Detections\\RuleA.yaml "
        "from C:\\Users\\alice\\work\\secret.env and /Users/alice/.azure/config "
        "with tenant 11111111-2222-3333-4444-555555555555 "
        "workspace /subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/resourceGroups/rg-lab/providers/Microsoft.OperationalInsights/workspaces/ws1 "
        "Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3OCJ9.abcdefghijklmno "
        "api_key=supersecretvalue123 "
        "https://portal.corp.microsoft.com/internal "
        "run 20261213T101500Z-0123456789abcdef0123456789abcdef "
        "at solution_manager/migration/parser_bindings.py:142"
    )

    cleaned, counts = sanitize_text(raw, repo_root=repo_root)

    assert "alice@contoso.com" not in cleaned
    assert "C:\\Users\\alice" not in cleaned
    assert "/Users/alice" not in cleaned
    assert "11111111-2222-3333-4444-555555555555" not in cleaned
    assert "/subscriptions/" not in cleaned
    assert "eyJhbGciOiJIUzI1NiJ9" not in cleaned
    assert "supersecretvalue123" not in cleaned
    assert "corp.microsoft.com" not in cleaned
    assert "20261213T101500Z-0123456789abcdef0123456789abcdef" not in cleaned

    # Public repo-relative paths and code frames stay intact
    assert "Solutions\\CiscoDuo\\XDR Detections\\RuleA.yaml" in cleaned
    assert "solution_manager/migration/parser_bindings.py:142" in cleaned
    assert counts["email"] == 1
    assert counts["guid"] == 1
    assert counts["armResourceId"] == 1
    assert counts["jwt"] == 1
    assert counts["secretAssignment"] == 1
    assert counts["internalUrl"] == 1
    assert counts["runId"] == 1


def test_scan_public_markdown_flags_residual_leaks_and_passes_clean_body() -> None:
    dirty = "Contact bob@microsoft.com with tenant 11111111-2222-3333-4444-555555555555"
    dirty_result = scan_public_markdown(dirty)
    assert dirty_result["safe"] is False
    assert dirty_result["findings"] == {"email": 1, "guid": 1}
    assert dirty_result["totalFindings"] == 2

    clean = (
        "## Summary\n"
        "Validation blocked on `Solutions/CiscoDuo/XDR Detections/RuleA.yaml`.\n"
        "Code frame: `solution_manager/migration/parser_bindings.py:142`.\n"
        "Tenant: `<redacted-guid>`, Run: `<redacted-run-id>`.\n"
    )
    clean_result = scan_public_markdown(clean)
    assert clean_result["safe"] is True
    assert clean_result["findings"] == {}
    assert clean_result["totalFindings"] == 0


def test_collect_issue_context_collects_sanitized_workflow_and_logs(tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    solution_root = repo_root / "Solutions" / "CiscoDuoSecurity"
    run_id = "20261213T101500Z-0123456789abcdef0123456789abcdef"
    run_dir = solution_root / "Logs" / "sentinel-xdr-migration" / run_id
    run_dir.mkdir(parents=True)

    (run_dir / "run.json").write_text(json.dumps({"runId": run_id}), encoding="utf-8")
    (run_dir / "workflow-state.json").write_text(
        json.dumps(
            {
                "runId": run_id,
                "profile": "qualification",
                "stages": {
                    "conversion": {"status": "passed", "message": "Converted 10 rules."},
                    "validation": {
                        "status": "blocked",
                        "message": "Blocked for alice@contoso.com in tenant 11111111-2222-3333-4444-555555555555",
                    },
                },
                "topBlockers": [
                    {
                        "category": "runtime-auth",
                        "stage": "validation",
                        "label": "Missing scope on /subscriptions/aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee/resourceGroups/rg",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "structural-validation.json").write_text(
        json.dumps(
            {
                "valid": 8,
                "invalid": 2,
                "results": [
                    {"status": "passed", "target": "Solutions/CiscoDuoSecurity/XDR Detections/Good.yaml"},
                    {"status": "failed", "target": "Solutions/CiscoDuoSecurity/XDR Detections/Bad.yaml"},
                ],
            }
        ),
        encoding="utf-8",
    )
    (run_dir / "sentinel-xdr-migration.log").write_text(
        "2026-12-13 INFO Starting run\n"
        "2026-12-13 ERROR Failed for C:\\Users\\alice\\repo\\file.yaml with token=mysecret123\n",
        encoding="utf-8",
    )

    result = collect_issue_context(
        solution_root,
        run_id=run_id,
        log_lines=10,
        include_doctor=False,
        repo_root=repo_root,
    )

    assert result["solution"]["name"] == "CiscoDuoSecurity"
    assert result["solution"]["profile"] == "qualification"
    assert result["solution"]["runPresent"] is True
    assert result["workflow"]["stages"]["validation"]["status"] == "blocked"
    assert "alice@contoso.com" not in result["workflow"]["stages"]["validation"]["message"]
    assert "11111111-2222-3333-4444-555555555555" not in result["workflow"]["stages"]["validation"]["message"]
    assert result["workflow"]["blockerCount"] == 1
    assert "/subscriptions/" not in result["workflow"]["topBlockers"][0]["label"]
    assert result["counts"]["structural"] == {"valid": 8, "invalid": 2}
    assert result["affectedPublicFiles"] == ["Solutions/CiscoDuoSecurity/XDR Detections/Bad.yaml"]
    assert len(result["logExcerpt"]) == 2
    assert "C:\\Users\\alice" not in result["logExcerpt"][1]
    assert "mysecret123" not in result["logExcerpt"][1]
    assert "localOnly" not in result
    assert resolve_local_logs_directory(solution_root, run_id=run_id) == str(run_dir)


def test_quoted_json_secrets_github_pats_basic_auth_and_internal_urls() -> None:
    sample = (
        '{"client_secret": "SyntheticSecret123!", "api_key": "KeyValue456"} '
        'password="SyntheticPassword!" token=\'SingleQuotedTok\' '
        "Authorization: Basic dXNlcjpTeW50aGV0aWNQYXNzd29yZA== "
        "ghp_1234567890abcdefghijklmnopqrstuvwxyz "
        "https://wiki.internal/page https://dev.local/api "
        "C:/Users/alice/work/file.txt C:\\\\Users\\\\bob\\\\repo\\\\a.txt "
        "\\\\fileserver\\private\\dump.json"
    )

    assert scan_public_markdown(sample)["safe"] is False
    cleaned, counts = sanitize_text(sample)

    for forbidden in (
        "SyntheticSecret123!",
        "KeyValue456",
        "SyntheticPassword!",
        "SingleQuotedTok",
        "dXNlcjpTeW50aGV0aWNQYXNzd29yZA==",
        "ghp_1234567890abcdefghijklmnopqrstuvwxyz",
        "wiki.internal",
        "dev.local",
        "C:/Users/alice",
        "C:\\\\Users\\\\bob",
        "fileserver",
    ):
        assert forbidden not in cleaned

    assert counts["secretAssignment"] >= 4
    assert counts["githubToken"] == 1
    assert counts["internalUrl"] == 2
    assert counts["windowsUserPath"] == 2
    assert counts["uncPath"] == 1
    assert scan_public_markdown(cleaned)["safe"] is True


def test_extract_public_files_rejects_external_user_paths(tmp_path: Path) -> None:
    repo_root = tmp_path / "repo"
    solution_root = repo_root / "Solutions" / "CiscoDuo"
    run_id = "20261213T101500Z-0123456789abcdef0123456789abcdef"
    run_dir = solution_root / "Logs" / "sentinel-xdr-migration" / run_id
    run_dir.mkdir(parents=True)

    (run_dir / "run.json").write_text(json.dumps({"runId": run_id}), encoding="utf-8")
    (run_dir / "structural-validation.json").write_text(
        json.dumps(
            {
                "results": [
                    {"status": "failed", "target": "/Users/alice/private/Rule1.yaml"},
                    {"status": "failed", "target": "/home/bob/private/Rule2.yaml"},
                    {"status": "failed", "target": "C:/Users/alice/private/Rule3.yaml"},
                    {"status": "failed", "target": "Solutions/CiscoDuo/XDR Detections/PublicRule.yaml"},
                ]
            }
        ),
        encoding="utf-8",
    )

    result = collect_issue_context(
        solution_root,
        run_id=run_id,
        include_doctor=False,
        repo_root=repo_root,
    )
    assert result["affectedPublicFiles"] == ["Solutions/CiscoDuo/XDR Detections/PublicRule.yaml"]


def test_collect_issue_context_survives_missing_run_marker_without_leaking_run_id(
    tmp_path: Path,
) -> None:
    repo_root = tmp_path / "repo"
    solution_root = repo_root / "Solutions" / "BrokenRun"
    run_id = "20261213T101500Z-0123456789abcdef0123456789abcdef"
    run_dir = solution_root / "Logs" / "sentinel-xdr-migration" / run_id
    run_dir.mkdir(parents=True)
    # workflow-state.json without run.json causes list_runs() to raise ValueError
    (run_dir / "workflow-state.json").write_text(json.dumps({"runId": run_id}), encoding="utf-8")

    result = collect_issue_context(solution_root, include_doctor=False, repo_root=repo_root)
    assert result["solution"]["name"] == "BrokenRun"
    assert result["solution"]["runPresent"] is False
    assert run_id not in json.dumps(result)


def test_cli_issue_scan_and_issue_context_exit_codes(tmp_path: Path, capsys) -> None:
    clean_file = tmp_path / "clean.md"
    clean_file.write_text("## Bug\nValidation blocked on Solutions/Foo/XDR Detections/Bar.yaml\n", encoding="utf-8")
    assert main(["issue-scan", "--title", "[xdr-solution-manager] Validation blocked", "--body-file", str(clean_file)]) == 0
    clean_out = json.loads(capsys.readouterr().out)
    assert clean_out["safe"] is True

    # Leak in title must also fail scan
    assert main(["issue-scan", "--title", "Failure for alice@microsoft.com", "--body-file", str(clean_file)]) == 1
    title_out = json.loads(capsys.readouterr().out)
    assert title_out["safe"] is False
    assert title_out["findings"]["email"] == 1

    dirty_file = tmp_path / "dirty.md"
    dirty_file.write_text("Leaked email: user@microsoft.com\n", encoding="utf-8")
    assert main(["issue-scan", "--body-file", str(dirty_file)]) == 1
    dirty_out = json.loads(capsys.readouterr().out)
    assert dirty_out["safe"] is False
    assert dirty_out["findings"]["email"] == 1

    assert main(["issue-context", "--no-doctor"]) == 0
    captured = capsys.readouterr()
    ctx_out = json.loads(captured.out)
    assert ctx_out["schemaVersion"] == "1.0"
    assert ctx_out["solution"]["runPresent"] is False
    assert "localOnly" not in ctx_out


def test_sanitize_and_scan_connection_strings_quoted_secrets_cli_flags_and_kql_literals() -> None:
    samples = [
        "DefaultEndpointsProtocol=https;AccountName=mystorage;AccountKey=abcDEF123456==;EndpointSuffix=core.windows.net",
        "Endpoint=sb://mybus.servicebus.windows.net/;SharedAccessKeyName=Root;SharedAccessKey=xyz987654==",
        "AccountKey=standaloneKeyValue12345",
        'password="correct horse battery staple"',
        '{"password": "synthetic,actualsecret"}',
        "--password SyntheticCredentialValue123456789",
        '{"Authorization": "ApiKey SyntheticCredentialValue123456789"}',
        'DeviceEvents | where DeviceName == "synthetic-prod-db-01"',
    ]
    for raw in samples:
        # Unsanitized text must fail scan
        raw_scan = scan_public_markdown(raw)
        assert raw_scan["safe"] is False, f"Expected scan to reject: {raw}"

        # Sanitized text must remove sensitive values and pass scan
        cleaned, _ = sanitize_text(raw)
        assert "abcDEF123456" not in cleaned
        assert "xyz987654" not in cleaned
        assert "standaloneKeyValue12345" not in cleaned
        assert "battery staple" not in cleaned
        assert "actualsecret" not in cleaned
        assert "SyntheticCredentialValue123456789" not in cleaned
        assert "synthetic-prod-db-01" not in cleaned
        assert scan_public_markdown(cleaned)["safe"] is True, f"Sanitized text failed scan: {cleaned}"

    # Partially redacted quoted secret must still be rejected by scan
    partial = 'password="<redacted-secret> horse battery staple"'
    assert scan_public_markdown(partial)["safe"] is False

    # Redaction summary JSON itself must never false-positive in scan_public_markdown
    summary_json = json.dumps({
        "pemPrivateKey": 1,
        "jwt": 1,
        "azureConnString": 1,
        "authHeader": 1,
        "bearerToken": 1,
        "githubToken": 1,
        "secretAssignment": 1,
        "cliSecretFlag": 1,
        "kqlLiteral": 1,
    })
    assert scan_public_markdown(f"Redactions applied: `{summary_json}`")["safe"] is True


def test_mixed_quotes_duplicate_scan_counts_kql_lists_pem_internal_urls_and_spaced_windows_paths() -> None:
    mixed_quote_samples = [
        'password="o\'reilly123"',
        "secret='say \"hello\" now'",
        '--password "o\'reilly`123"',
        'DeviceProcessEvents | where ProcessCommandLine contains \'cmd /c "whoami"\'',
        'DeviceEvents | where DeviceName in ("prod-db-01", "prod-db-02")',
        'DeviceEvents | where DeviceName in~ ("prod)db", "secret-host") | project TimeGenerated',
        'DeviceEvents | where DeviceName !in~ ("prod-db-01", "prod-db-02")',
        'DeviceEvents | where AccountName has_any ("svc-admin", "svc-backup")',
        "-----BEGIN PRIVATE KEY-----\nMIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgw\n-----END PRIVATE KEY-----",
        "-----BEGIN RSA PRIVATE KEY-----\nMIIEvgIBADANBgkqhkiG9w0BAQEFAASCBKgw",
        "https://mycluster.kusto.windows.net/MyDb",
        "https://kusto.windows.net/MyDb",
        "https://contoso.sharepoint.com/sites/SecOps/Shared%20Documents/report.xlsx",
        "https://contoso.sharepoint.us/sites/SecOps/report.xlsx",
        "https://portal.eng.ms/internal/dashboard",
        r"Failed reading C:\Users\alice\OneDrive - Contoso\Documents\report.json because missing",
    ]
    for raw in mixed_quote_samples:
        assert scan_public_markdown(raw)["safe"] is False, f"Expected scan to reject: {raw}"
        cleaned, _ = sanitize_text(raw)
        assert "reilly" not in cleaned
        assert "whoami" not in cleaned
        assert "prod-db-01" not in cleaned
        assert "prod-db-02" not in cleaned
        assert "secret-host" not in cleaned
        assert "svc-admin" not in cleaned
        assert "MIIEvgIBADAN" not in cleaned
        assert "kusto.windows.net" not in cleaned
        assert "sharepoint.com" not in cleaned
        assert "sharepoint.us" not in cleaned
        assert "portal.eng.ms" not in cleaned
        assert "OneDrive - Contoso" not in cleaned
        assert scan_public_markdown(cleaned)["safe"] is True, f"Sanitized text failed scan: {cleaned}"

    # Verify Windows path with spaces preserves trailing sentence and handles two paths on one line
    two_paths, _ = sanitize_text(
        r"Copied C:\Users\alice\OneDrive - Contoso\a.txt to C:\Users\bob\My Docs\b.txt successfully"
    )
    assert two_paths == "Copied <redacted-local-path> to <redacted-local-path> successfully"

    # Duplicate category rules (quoted + unquoted secretAssignment) must accumulate, not overwrite
    combined = 'password="quoted-secret-1"\napi_key=unquoted-secret-2\n'
    scan_res = scan_public_markdown(combined)
    assert scan_res["safe"] is False
    assert scan_res["findings"]["secretAssignment"] == 2


def test_underscore_prefixed_secret_keys_and_cli_flags() -> None:
    samples = [
        "AZURE_CLIENT_SECRET=SuperSecretValue123!",
        'SENTINEL_API_KEY="SyntheticApiKey456"',
        '{"AZURE_CLIENT_SECRET": "JsonSecretValue789"}',
        '{"SENTINEL_ACCESS_TOKEN": "TokenValue999"}',
        "--azure-client-secret CliSecretValue123",
        '--sentinel_api_key "QuotedCliSecret456"',
    ]
    for raw in samples:
        assert scan_public_markdown(raw)["safe"] is False, f"Expected scan to reject: {raw}"
        cleaned, _ = sanitize_text(raw)
        for leaked in (
            "SuperSecretValue123!",
            "SyntheticApiKey456",
            "JsonSecretValue789",
            "TokenValue999",
            "CliSecretValue123",
            "QuotedCliSecret456",
        ):
            assert leaked not in cleaned
        assert scan_public_markdown(cleaned)["safe"] is True, f"Sanitized text failed scan: {cleaned}"


def test_collect_issue_context_reads_schema_accurate_workflow_profile_and_blockers(
    tmp_path: Path,
) -> None:
    repo_root = tmp_path / "repo"
    solution_root = repo_root / "Solutions" / "SchemaTest"
    run_id = "20261215T101500Z-0123456789abcdef0123456789abcdef"
    run_dir = solution_root / "Logs" / "sentinel-xdr-migration" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps({"runId": run_id}), encoding="utf-8")
    (run_dir / "workflow-state.json").write_text(
        json.dumps(
            {
                "schemaVersion": "1.0.0",
                "solution": "SchemaTest",
                "workflowStatus": "blocked",
                "context": {
                    "workflowProfile": "qualification",
                    "tenantId": "11111111-2222-3333-4444-555555555555",
                },
                "stages": {
                    "discovery": {"status": "passed", "notes": ["Inventory complete"]},
                    "validation": {
                        "status": "blocked",
                        "notes": [
                            "Validation failed for tenant 11111111-2222-3333-4444-555555555555"
                        ],
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    result = collect_issue_context(solution_root, include_doctor=False, repo_root=repo_root)
    assert result["solution"]["profile"] == "qualification"
    assert result["workflow"]["status"] == "blocked"
    assert result["workflow"]["blockerCount"] >= 1
    assert len(result["workflow"]["topBlockers"]) >= 1
    serialized = json.dumps(result)
    assert "11111111-2222-3333-4444-555555555555" not in serialized
    assert scan_public_markdown(serialized)["safe"] is True


def test_collect_issue_context_reads_next_step_recommendation_top_blockers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo_root = tmp_path / "repo"
    solution_root = repo_root / "Solutions" / "LiveBlockerTest"
    run_id = "20261215T102000Z-0123456789abcdef0123456789abcdef"
    run_dir = solution_root / "Logs" / "sentinel-xdr-migration" / run_id
    run_dir.mkdir(parents=True)
    (run_dir / "run.json").write_text(json.dumps({"runId": run_id}), encoding="utf-8")
    (run_dir / "workflow-state.json").write_text(
        json.dumps(
            {
                "schemaVersion": "1.0.0",
                "solution": "LiveBlockerTest",
                "workflowStatus": "inProgress",
                "context": {"workflowProfile": "authoring"},
                "stages": {
                    "discovery": {"status": "passed", "notes": ["Inventory complete"]},
                },
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "solution_manager.core.workflow.workflow_status",
        lambda _root: {
            "nextStepRecommendation": {
                "blockerCount": 4,
                "topBlockers": [
                    {
                        "category": "kql",
                        "stage": "validation",
                        "label": "Missing table for tenant 11111111-2222-3333-4444-555555555555",
                    }
                ],
            }
        },
    )

    result = collect_issue_context(solution_root, include_doctor=False, repo_root=repo_root)
    assert result["solution"]["profile"] == "authoring"
    assert result["workflow"]["blockerCount"] == 4
    assert len(result["workflow"]["topBlockers"]) == 1
    assert result["workflow"]["topBlockers"][0]["category"] == "kql"
    serialized = json.dumps(result)
    assert "11111111-2222-3333-4444-555555555555" not in serialized
    assert scan_public_markdown(serialized)["safe"] is True



