# Qualification Flow Guide (Live Non-Production Lab Qualification)

This guide explains how to run the end-to-end **Qualification Flow** for Microsoft Sentinel and Defender XDR solution pull requests using the Solution Manager toolkit (`Tools/SentinelToXDRMigration`).

For the formal machine-readable check definitions, see:
- [Qualification Checklist Specification (`qualification-checks.md`)](qualification/qualification-checks.md)
- [Validation Checklist Specification (`validation-checks.md`)](qualification/validation-checks.md)
- [Migration Overlay Checklist (`migration-checks.md`)](qualification/migration-checks.md)
- [Canonical Agent Workflow (`end-to-end-migration.md`)](../agent-workflows/end-to-end-migration.md)

---

## No-Code / Chat-Based Experience (LLM Agent Orchestration)

**You do not need to write code or run CLI commands manually to qualify a solution.** The entire end-to-end Qualification experience is designed to be run conversationally in chat using LLM agents (GitHub Copilot CLI, VS Code Copilot Chat, or Claude Code) through the **`XDR Solution Manager`** agent (`.github/agents/xdr-solution-manager.agent.md`) and specialist skills (`sentinel-xdr-end-to-end-orchestrator`, `sentinel-solution-optional-testing`, `sentinel-xdr-alert-parity-validator`):

- **How it works:** Tell the agent which solution you want to qualify in your non-production lab. The agent inspects your `Solutions/<SolutionName>/.env` target, prompts you with structured approval dialogs before any read or write gate (`TK-G02`, `TK-G03`), executes live Log Analytics and Advanced Hunting KQL queries, deploys disabled rules/workbooks, generates and ingests shared `mock.json` telemetry via DCR, runs controlled alert parity (automatically restoring rules to `enabled: false`), runs Playwright workbook UI checks, and produces the sanitized `Evidence/qualification-report.html` and `Evidence/qualification-evidence.json` bundle.
- **Example Chat Prompts:**
  - *"Run full live Qualification on `Solutions/<SolutionName>` using the configured lab in `.env`."*
  - *"Qualify `Solutions/<SolutionName>`: deploy disabled rules, ingest mock data, run alert parity, and generate the HTML qualification report."*
  - *"Resume Qualification for `Solutions/<SolutionName>` from the Mock Ingestion stage."*

For operators who want to inspect or run the underlying deterministic CLI commands directly, see Section 4 below.

---

## 1. Purpose and Execution Boundary

The **Qualification Flow** extends the offline [Validation Flow](validation-flow-readme.md) with live, real-provider verification in an approved **non-production** Microsoft Sentinel and Defender XDR lab environment:

```text
Discovery -> Conversion -> Validation -> Packaging -> Deployment -> Mock Ingestion -> Alert Parity -> Portal/UI QA -> Report
```

| Attribute | Contract |
| :--- | :--- |
| **Workflow Profile** | `qualification` (explicit opt-in required; never inferred from `.env`) |
| **Evaluation Mode** | `--mode full` (or `--mode qualification`) |
| **Prerequisite (`QUAL-00`)** | Upstream Validation checklist rollup must be `Validated` or `Partially Validated` |
| **Real Providers (`E2E-G01`)** | Mandatory real Azure ARM, Log Analytics, Microsoft Graph Advanced Hunting/Custom Detection, Logs Ingestion API, and Playwright/portal evidence. Dry-run or simulated fallbacks are rejected. |
| **Rollup Outcomes** | `Qualified` (all applicable Validation + Qualification checks `PASS`, zero waivers/exclusions) or `Conditionally Qualified` (`QUAL-00` and all safety gates pass; $\ge 1$ valid author exception or `Partially Validated` upstream) |
| **PR Labels** | `Qualification` (plus `Migration` when migrating Sentinel content to `XDR Detections/` or `XDR Workbooks/`) |

---

## 2. Prerequisites & Lab Setup

1. **Non-Production Lab Environment:**
   - Dedicated test Microsoft Entra tenant with **Microsoft Defender XDR** ([Set up your Microsoft Defender XDR trial in a lab environment](https://learn.microsoft.com/defender-xdr/setup-m365deval))
   - Non-production **Microsoft Sentinel** Log Analytics workspace onboarded to Defender XDR ([Microsoft Sentinel 31-day free trial](https://learn.microsoft.com/azure/sentinel/billing#free-trial))
2. **Required Identity & Permissions (`TK-G03`, `TK-G04`):**
   - **Azure CLI (`az login`):** Authenticated to the target tenant and subscription with permissions to read/deploy Sentinel resources, DCRs/DCEs, and custom tables in the target resource group.
   - **Microsoft Graph Delegated Scopes:** `ThreatHunting.Read.All` (Advanced Hunting query execution) and `CustomDetection.ReadWrite.All` (deploying disabled Custom Detections and controlled alert parity).
   - *Tip:* If Graph scopes are missing on your lab app registration, use `Tools/SentinelToXDRMigration/solution_manager/qualification/templates/grant-graph-hunting-scopes.arm.json` after explicit approval.
3. **Solution-Local `.env` Configuration:**
   Copy `Tools/SentinelToXDRMigration/.env.example` to `Solutions/<SolutionName>/.env` (Git-ignored) and set the two literal identifiers:
   ```dotenv
   AZURE_TENANT_ID=<non-prod-tenant-guid>
   SENTINEL_WORKSPACE_RESOURCE_ID=/subscriptions/<sub-guid>/resourceGroups/<rg>/providers/Microsoft.OperationalInsights/workspaces/<workspace-name>
   ```

---

## 3. Non-Waivable Safety Gates

The following safety gates **cannot be waived** (`WAIVED_WITH_AUTHOR_EVIDENCE` is rejected):

| Gate ID | Requirement |
| :--- | :--- |
| **`QUAL-00`** | Upstream Validation checklist rollup is `Validated` or `Partially Validated`. |
| **`E2E-G01`** | Real Azure, KQL, and browser providers were used; zero dry-run or simulated fallbacks. |
| **`TK-G02`** | Locked non-production target (`qualification-target.json`) matches authenticated tenant, subscription, and workspace across all steps. |
| **`TK-G03` / `TK-G04`** | Explicit exact-scope authorization and verified effective RBAC/Graph permissions before any read or write. |
| **`TK-G06`** | Approved browser scope for workbook UI checks; `Save`, `Edit`, and destructive portal actions are prohibited. |
| **`TK-G07`** | Privacy and sanitization enforced; no customer PII, credentials, or session tokens exported to `Evidence/`. |
| **`TK-Q11`** | Controlled alert parity restores all Sentinel Analytic Rules and XDR Custom Detections to **disabled** state upon completion or abort. |

---

## 4. Step-by-Step Qualification Flow

### Step 1 — Preflight Target Check & Workflow Initialization (`TK-G02`)

Verify your local `.env` and lock the non-production target into a new `qualification` run:

```powershell
# Inspect configured target without modifying state
sentinel-xdr-migration doctor --solution "Solutions/<SolutionName>"

# Initialize Qualification run and lock qualification-target.json
sentinel-xdr-migration workflow-init `
  --solution "Solutions/<SolutionName>" `
  --workflow-profile qualification `
  --confirm-configured-target `
  --version-bump none `
  --target-version 3.2.2
```

This verifies `az account show` against `AZURE_TENANT_ID` and the derived subscription, resolves the workspace `customerId` via a single exact `az resource show`, and writes `Solutions/<SolutionName>/Logs/sentinel-xdr-migration/<run-id>/qualification-target.json`.

### Step 2 — Advance Deployment-Scope Planning & Consent (`TK-G03`)

Generate the deterministic local scope plan and record advance planning consent before running discovery/validation:

```powershell
sentinel-xdr-migration plan-deployment `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>"

sentinel-xdr-migration review-deployment-plan `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>" `
  --expected-plan-sha256 "<planSha256>" `
  --actor "<reviewer-alias>" `
  --approve-component sentinelAlertRules `
  --approve-component xdrCustomDetections `
  --approve-component mockTelemetryIngestion `
  --approve-component fallbackDcr `
  --max-additional-custom-detections <count>
```

> **Note:** Advance planning consent bounds the run's scope; each live write batch (deployment, DCR provisioning, ingestion, alert parity) still requires immediate exact-scope confirmation before execution.

### Step 3 — Discovery, Conversion & Live Runtime KQL Validation (`QUAL-RUNTIME-01`, `TK-Q01`)

Run `inspect` and `convert`, then execute **both** the original Sentinel KQL queries (against Log Analytics) and converted Defender XDR queries (against Microsoft Graph Advanced Hunting):

```powershell
# 1. Inspect and convert
sentinel-xdr-migration inspect --solution "Solutions/<SolutionName>" --run-id "<run-id>"
sentinel-xdr-migration convert --solution "Solutions/<SolutionName>" --run-id "<run-id>"

# 2. Plan and approve read-only runtime query execution
sentinel-xdr-migration plan-runtime-query-consent `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>"

sentinel-xdr-migration review-runtime-query-consent `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>" `
  --approve-family sentinelWorkspaceQueryFamily `
  --approve-family defenderXdrQueryFamily

# 3. Execute live KQL validation against Log Analytics SDK and Graph Advanced Hunting
sentinel-xdr-migration validate-sentinel-sdk `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>"

sentinel-xdr-migration validate-advanced-hunting `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>"
```

- Every query execution is bound to its exact `querySha256` and returns live output schema evidence (`runtime-validation.sentinel.json` and `runtime-validation.graph.json`), verifying all `alertTemplate.customDetails` and entity column bindings (`TK-V04`, `TK-V05`, `TK-Q01`).

### Step 4 — V3.1 Packaging & Official Local Validation (`VAL-CI-01`, `VAL-PKG-01`)

Package the solution with V3.1 and generate the bound `build-and-validate-report.md` receipt:

```powershell
sentinel-xdr-migration package-v3-1 `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>" `
  --version-bump none `
  --target-version 3.2.2

pwsh .script/local-validation/build-and-validate.ps1 `
  -SolutionName "<SolutionName>" `
  -ContentRoot "." `
  -SkipPackaging `
  -PackageReportPath "Solutions/<SolutionName>/Logs/sentinel-xdr-migration/<run-id>/packaging.v3_1.json" `
  -VersionBump none `
  -ValidationSkip ""
```

### Step 5 — Disabled Lab Deployment & Readback (`E2E-Q01`, `E2E-Q02`, `TK-Q02`, `TK-Q07`)

Run deployment preflight, deploy all Sentinel Analytic Rules and Defender XDR Custom Detections **in disabled state**, and verify live readback:

```powershell
# 1. Run deployment & DCR permission preflight
sentinel-xdr-migration preflight-deployment `
  --solution "Solutions/<SolutionName>" `
  --auth-method azure-cli `
  --run-id "<run-id>"

# 2. Deploy disabled Sentinel ARs and Graph XDR CDs with readback verification
sentinel-xdr-migration deploy `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>"

# 3. Verify full V3.1 ARM template deployment acceptance in Incremental mode
sentinel-xdr-migration plan-arm-template-acceptance-batch `
  --member "Solutions/<SolutionName>::<run-id>" `
  --validation-receipt "Solutions/<SolutionName>/Logs/sentinel-xdr-migration/<run-id>/build-and-validate-report.md" `
  --shared-decisions "Solutions/<SolutionName>/Logs/sentinel-xdr-migration/<run-id>/shared-decisions.json"

sentinel-xdr-migration deploy-arm-template-acceptance-batch `
  --member "Solutions/<SolutionName>::<run-id>" `
  --validation-receipt "Solutions/<SolutionName>/Logs/sentinel-xdr-migration/<run-id>/build-and-validate-report.md" `
  --shared-decisions "Solutions/<SolutionName>/Logs/sentinel-xdr-migration/<run-id>/shared-decisions.json" `
  --expected-batch-plan-sha256 "<batchPlanSha256>" `
  --actor "<approver>" `
  --confirm-exact-scope-write "I approve the exact enumerated ARM template deployment acceptance batch"
```

#### Live Custom Table Schema Qualification (`QUAL-TBL-01..03`)

When the solution defines authored custom-log `Microsoft.OperationalInsights/workspaces/tables` resources, Qualification automatically executes `collect_live_table_schema_readiness_evidence` during live verification and enforces three blocking live checks in addition to `VAL-TBL-01..03`:
- **`QUAL-TBL-01` (Live ARM table readback):** Reads back `GET https://management.azure.com{workspaceResourceId}/tables/{tableName}?api-version=2025-02-01` (with `2022-10-01` fallback), verifies `workspaceResourceId` matches the locked qualification target, and confirms `properties.schema.description` and 100% of expected custom columns and descriptions match the authored definitions.
- **`QUAL-TBL-02` (Graph beta Advanced Hunting schema exposure):** Calls `GET https://graph.microsoft.com/beta/security/getHuntingSchemaTables(workspaceId=<unquoted-workspace-guid>)` (and `getHuntingSchema`), follows `@odata.nextLink` pagination to completion, verifies `workspaceId` matches the locked target workspace GUID, and confirms the custom table and all expected custom columns and descriptions are exposed.
- **`QUAL-TBL-03` (Graph beta workspace-scoped Advanced Hunting query):** Calls `GET https://graph.microsoft.com/beta/security/getRunHuntingQuery(query='<escaped-kql>',timespan='P1D',workspaceId=<unquoted-workspace-guid>)` targeting the custom table (`{TableName} | getschema | project ColumnName, DataType`), verifies `workspaceId` and custom-table query binding, and confirms 100% of expected custom columns are returned.
- **Strict failure/block rules:** An HTTP 200 status alone, missing verification fields, wrong-workspace evidence (`target_workspace_mismatch`), simulated/dry-run receipts (`simulated_receipt_rejected`), incomplete `@odata.nextLink` pagination (`incomplete_hunting_schema_pagination`), or authorization/provider failures (`endpoint_or_auth_error`) never qualify as `PASS`.

### Step 6 — Shared Mock Telemetry Ingestion & Row Parity (`QUAL-MOCK-01`, `TK-Q05`, `TK-Q08`)

1. Each AR/CD pair uses **one shared `mock.json` fixture** containing a unique scenario marker and expected match keys (plus separate benign control records).
2. Ingest the shared `mock.json` payload **once** per table/scenario through a compatible solution DCR or an isolated `Custom-*` DCR contract:
   ```powershell
   azure-monitor-logs-ingestion run `
     --contract "<scenario-folder>/ingestion-contract.yaml" `
     --workspace "<locked-workspace-arm-id>" `
     --payload "<scenario-folder>/mock.json" `
     --report "Solutions/<SolutionName>/Logs/sentinel-xdr-migration/<run-id>/ingestion-report.json"
   ```
3. Verify that both the exact Sentinel query and the exact Advanced Hunting query observe the ingested scenario marker and return identical matching row keys before enabling rules for alert parity.

### Step 7 — Controlled Alert Parity (`E2E-Q03`, `TK-Q09`, `TK-Q10`, `TK-Q11`)

Run controlled alert parity across the deployed AR/CD pairs using the already-ingested shared telemetry:

```powershell
# Start controlled parity batch (verifies rules are disabled, then enables pairs for the test window)
sentinel-xdr-migration start-alert-parity-batch `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>"

# Capture and compare Sentinel and Defender XDR alerts, then restore all rules to disabled
sentinel-xdr-migration complete-alert-parity `
  --solution "Solutions/<SolutionName>" `
  --run-id "<run-id>"
```

- Compares alert counts, match keys, severity, MITRE tactics/techniques, entity bindings, custom details, and zero-alert benign controls (`TK-Q09`, `TK-Q10`).
- **Safety Finalizer (`TK-Q11`):** If any error occurs, run `sentinel-xdr-migration abort-alert-parity --solution "Solutions/<SolutionName>" --run-id "<run-id>"` to guarantee all ARs and CDs are returned to `enabled: false`.

### Step 8 — Workbook Live Query & Portal UI Qualification (`E2E-Q04`..`E2E-Q06`, `TK-Q06`)

When the solution includes Workbooks (`Workbooks/` or `XDR Workbooks/`):

Use the [Sentinel workbook browser skill](../../../.github/skills/validate-sentinel-workbook-browser/SKILL.md)
and [Defender-portal testing walkthrough](workbook-browser-testing.md).
Prefer `security.microsoft.com` for Microsoft Sentinel; select current DOM
controls rather than reuse Azure-only selectors. Require separate browser
approval and positive verification of the locked tenant/workspace and
installed workbook identity. An unsupported Defender visualization may use
**Open in Azure** only with separate approval and separately reported
coverage. Native Sentinel testing requires no invented conversion or AR/CD pair.

The commands below summarize the existing lifecycle; inspect `--help` and
supply the complete reviewed plan/configuration and real-provider inputs.
Not every source/workflow is eligible for every command. Standalone MCP
observations do not automatically become accepted toolkit evidence.

```powershell
# 1. Execute the supported, reviewed query fixture family against the locked target.
#    Its coverage is not automatically every workbook panel or live injected-data proof.
sentinel-xdr-migration workbook-query-plan --solution "Solutions/<SolutionName>" --run-id "<run-id>"
sentinel-xdr-migration workbook-query-review --solution "Solutions/<SolutionName>" --run-id "<run-id>"
sentinel-xdr-migration workbook-query-execute --solution "Solutions/<SolutionName>" --run-id "<run-id>"

# 2. Run Playwright browser UI verification (7 interaction kinds: pickers, dependent refresh,
#    filters, drill-down, reload, layout, conditional visibility).
#    Screenshots are separate, optional, approved local evidence, disabled by default.
sentinel-xdr-migration workbook-ui-plan --solution "Solutions/<SolutionName>" --run-id "<run-id>"
sentinel-xdr-migration workbook-ui-review --solution "Solutions/<SolutionName>" --run-id "<run-id>"
sentinel-xdr-migration workbook-ui-execute --solution "Solutions/<SolutionName>" --run-id "<run-id>"
```

### Step 9 — Generate Qualification Reports & Sanitized `Evidence/` (`E2E-V04`, `TK-G07`)

Evaluate the complete Validation + Qualification + Migration checklists and generate the sanitized PR evidence package:

```powershell
# Evaluate all checklists (Validation + Qualification + Migration)
sentinel-xdr-migration pr-qualify `
  --solution "Solutions/<SolutionName>" `
  --mode full `
  --is-migration `
  --output-dir "Solutions/<SolutionName>/Evidence"

# Generate workflow solution report and curated local PR evidence snapshot
sentinel-xdr-migration solution-report --solution "Solutions/<SolutionName>" --run-id "<run-id>"
sentinel-xdr-migration export-evidence --solution "Solutions/<SolutionName>" --run-id "<run-id>"
```

---

## 5. Generated Artifacts and Rollup Outcomes

Committed evidence under `Solutions/<SolutionName>/Evidence/` includes:
- `Evidence/qualification-report.html` — Reviewer-facing HTML qualification report with check statuses, observed metrics, and links to receipts/screenshots.
- `Evidence/qualification-summary.md` — Markdown rollup summary for the PR body.
- `Evidence/qualification-evidence.json` — Machine-readable check outcomes and SHA-256 bindings.
- `Evidence/receipts/*.json` & `Evidence/screenshots/*.png` — Sanitized verification receipts and portal screenshots (with tenant/subscription GUIDs redacted per `TK-G07`).

| Rollup Outcome | Criteria |
| :--- | :--- |
| **`Qualified`** | `QUAL-00` passes with `Validated`; all applicable checks in `qualification-checks.md` (and live `migration-checks.md` checks if active) are `PASS`, with zero waivers or excluded inventory. |
| **`Conditionally Qualified`** | `QUAL-00` and all non-waivable safety gates (`E2E-G01`, `TK-G02`..`TK-G07`, `TK-Q11`) pass; all other applicable checks pass or are `WAIVED_WITH_AUTHOR_EVIDENCE` (with `--waivers-file`), or upstream Validation is `Partially Validated`. |

---

## 6. Per-Check Manual Review Substitution & Troubleshooting (`QUAL-TBL-01..03`)

### Per-Check Manual Review Substitution

When current, inspectable `qualification-evidence.json` proves `PASS` for `VAL-TBL-01..03` and `QUAL-TBL-01..03` against the locked non-production target, `pr-qualify` populates `manualReviewSubstitution` metadata in the check results and evidence report (`SUBSTITUTABLE_MANUAL_CHECK_MAP`):
- **`QUAL-DC-01` sub-criterion satisfied:** Custom-log table and column schema description persistence and Defender XDR Advanced Hunting schema/query exposure.
- **`QUAL-TEXT-01` sub-criterion satisfied:** Custom-log table and column description presence, meaningfulness, and live exposure (human review of connector prose, branding, and workbook charts remains required).
- **`E2E-Q01` sub-criterion satisfied:** Custom-log table ARM readback and Advanced Hunting workspace-scoped queryability after deployment.

This is a **per-check sub-criterion substitution**, not a blanket waiver of human review or required PR approvals.

### Troubleshooting `QUAL-TBL-01..03` Failures and Blocks

| Check | Reason Code | Cause & Remediation |
| :--- | :--- | :--- |
| `QUAL-TBL-01..03` | `static_table_validation_failed` | One or more of `VAL-TBL-01..03` failed. Fix missing/placeholder descriptions in source table JSON and re-run `package-v3-1` before running live Qualification. |
| `QUAL-TBL-01..03` | `simulated_receipt_rejected` | Evidence was marked `simulated` or `dryRun`. Re-run Qualification against a real Azure/Defender XDR non-production lab (`E2E-G01`). |
| `QUAL-TBL-01..03` | `target_workspace_mismatch` | Evidence receipt `workspaceId` or `workspaceResourceId` does not match `qualification-target.json` (or was missing when a target workspace is locked). Re-collect live evidence against the locked target workspace. |
| `QUAL-TBL-01..03` | `endpoint_or_auth_error` | Azure CLI or Microsoft Graph token lacked permissions (`ThreatHunting.Read.All` for Graph beta endpoints; Reader/Log Analytics Contributor on the workspace for ARM table readback). Verify `az account show` and Graph scopes, then re-run. |
| `QUAL-TBL-02` | `incomplete_hunting_schema_pagination` | `getHuntingSchemaTables(workspaceId=...)` returned `@odata.nextLink` / `hasUnfetchedPages: true`. Ensure all pages are fetched before evaluating schema exposure. |
| `QUAL-TBL-02` | `table_absent_from_hunting_schema` / `missing_or_mismatched_hunting_schema_descriptions` | Custom table has not yet propagated to Defender XDR Advanced Hunting schema or descriptions differ from authored JSON. Wait for workspace schema sync after ARM deployment and re-run. |
| `QUAL-TBL-03` | `query_does_not_target_custom_table` / `missing_expected_custom_columns_in_query_schema` | The probe query did not reference the custom table or returned incomplete columns. Use `{TableName} | getschema | project ColumnName, DataType` with unquoted `workspaceId=<guid>`. |

