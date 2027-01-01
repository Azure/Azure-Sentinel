# Upwind Sentinel Connector

Microsoft Sentinel data connector that ingests data from **six Upwind API endpoints** — inventory/catalog assets (all categories), vulnerability findings, threat detections, threat events, threat stories, and configuration (posture) findings — from the [Upwind](https://upwind.io) cloud security platform into six custom Log Analytics tables, using an Azure Function and the [Azure Monitor Ingestion API](https://learn.microsoft.com/azure/azure-monitor/logs/logs-ingestion-api-overview) (DCE/DCR).

## What it does

- Timer-triggered Azure Function (Python 3.11) that runs on a configurable CRON schedule (default: top of every hour)
- Authenticates to Upwind via OAuth2 `client_credentials` flow
- Fetches all six datasets on every run, **independently** — if one Upwind endpoint fails or isn't entitled for your org, the others still complete
- Ships each dataset to its own DCR stream / custom table via the Azure Monitor Ingestion API

| Dataset | Upwind endpoint | Sync style | Destination table |
|---|---|---|---|
| Inventory / catalog assets (all categories) | `POST /v2/organizations/{orgId}/inventory/catalog/assets/search` | Time-windowed by last update | `UpwindCatalogAssets_CL` |
| Vulnerability findings | `GET /v1/organizations/{orgId}/vulnerability-findings` | Time-windowed by first seen | `UpwindVulnerabilityFindings_CL` |
| Threat detections | `GET /v1/organizations/{orgId}/threat-detections` | Time-windowed | `UpwindThreatDetections_CL` |
| Threat events | `GET /v1/organizations/{orgId}/threat-events` | Time-windowed | `UpwindThreatEvents_CL` |
| Threat stories | `POST /v2/organizations/{orgId}/threats/stories/search` | Time-windowed | `UpwindThreatStories_CL` |
| Configuration (posture) findings | `POST /v2/organizations/{orgId}/configurations/findings/search` | Time-windowed, failing findings only | `UpwindConfigurationFindings_CL` |

Every dataset is time-windowed: each run pulls what was updated, seen, or first seen since the previous scheduled run, plus a 5-minute overlap. The window is derived from `UpwindCatalogSchedule` (the longest gap between runs plus 5 minutes, so 65 minutes for the hourly default), and the overlap just produces harmless duplicate rows. Because inventory assets are pulled by last update, the table holds a change history: query the current state of each asset with `UpwindCatalogAssets_CL | summarize arg_max(TimeGenerated, *) by AssetId`. Assets that don't change are re-ingested by a full catalog sync every 24 hours (app setting `UPWIND_FULL_SYNC_INTERVAL_HOURS`, `0` turns it off), which also gives a fresh install its initial inventory. The full sync only uses the time left after the other datasets, so in a large organization it spans several runs; its position is saved in the Function App's storage account (container `upwind-catalog-loader`) and each run resumes where the last one stopped. Pages are uploaded as they are fetched, so if a run hits the Upwind API rate limit or its time budget, everything fetched before that point is kept. The Upwind inventory API allows 600 catalog requests per minute per organization, shared by every API key in the org; the connector paces itself to 300 requests per minute by default (app setting `UPWIND_MAX_REQUESTS_PER_MINUTE`, `0` disables pacing) and, when rate limited, keeps retrying until the run's time budget (`UPWIND_RUN_TIME_BUDGET_SECONDS`, default 480) runs out. Each dataset gets at most an even share of the time left, so one unusually large dataset can't starve the others. Catalog and configuration findings requests fetch larger pages than the other datasets (`UPWIND_CATALOG_PAGE_SIZE`, default 200, and `UPWIND_CONFIG_FINDINGS_PAGE_SIZE`, default 1000, the maximum each endpoint accepts), so large organizations need far fewer requests; the other datasets use `UPWIND_PAGE_SIZE` (default 100). Configuration findings are restricted to those with status `fail`: a rule that passes is re-evaluated on every sweep and so matches the window again on every run, which in a large organization is the great majority of the dataset while carrying nothing to alert on. They are selected by `first_seen_time`, the time the finding's status last changed, so a failing finding is sent when it starts failing rather than after every rescan; findings that were already failing before an install or upgrade aren't sent until their status changes. A consequence worth knowing: because rows in a Log Analytics custom table can't be updated, a finding that is fixed -- moving from `fail` to `pass` -- is simply never sent again. Nothing in `UpwindConfigurationFindings_CL` marks it as resolved, so treat the latest row per finding as the last known failing state rather than the current one, and age rows out by `TimeGenerated` when building alerts.

> **Note:** `title` and `type` are reserved/invalid column names for Log Analytics custom tables, so the four affected datasets (threat detections, threat events, threat stories, configuration findings) rename them to `title_text` and `event_type` before upload.

## Folder structure

```
UpwindCatalogLoader/
├── SolutionMetadata.json
├── ReleaseNotes.md
├── Data/
│   └── Solution_UpwindCatalogLoader.json
├── Package/
│   ├── 1.0.0.zip                    <- Sentinel content hub package
│   ├── createUiDefinition.json
│   ├── mainTemplate.json
│   └── testParameters.json
└── Data Connectors/
    ├── azuredeploy_UpwindCatalogLoader_API_FunctionApp.json  <- ARM deploy template
    ├── azuredeploy_UpwindLogsLoader_API_FunctionApp.json     <- Identical copy for older installs (see below)
    ├── UpwindCatalogLoader_API_FunctionApp.json              <- Connector definition
    ├── UpwindLogsLoader.zip         <- Self-contained Function App package
    ├── host.json
    ├── proxies.json
    ├── requirements.txt
    └── UpwindLogsLoader/
        ├── __init__.py                              <- fetches + uploads all 6 datasets
        ├── config.py
        ├── function.json
        ├── upwind_client.py                          <- shared auth/retry/pagination
        ├── upwind_catalog_client.py                  <- inventory/catalog assets
        ├── upwind_vulnerability_client.py             <- vulnerability findings
        ├── upwind_threat_detections_client.py
        ├── upwind_threat_events_client.py
        ├── upwind_threat_stories_client.py
        └── upwind_configuration_findings_client.py
```

## Deployment

Click the button below to deploy all required Azure resources (DCE, 6 custom tables, DCR with 6 streams, role assignment, storage, App Insights, Function App) in one step:

[![Deploy To Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FUpwind%2FData%2520Connectors%2Fazuredeploy_UpwindCatalogLoader_API_FunctionApp.json)

> **Older installs:** solution versions before 3.0.3 shipped an "Upwind Logs Loader" connector whose Deploy button goes through `https://aka.ms/sentinel-Upwind-azuredeploy` to `azuredeploy_UpwindLogsLoader_API_FunctionApp.json`. Updating the solution doesn't remove that connector, so the file is kept as an identical copy of `azuredeploy_UpwindCatalogLoader_API_FunctionApp.json`. Keep the two files in sync.

### Parameters

| Parameter | Description |
|---|---|
| `WorkspaceName` | Name of your Log Analytics / Sentinel workspace |
| `WorkspaceResourceGroup` | *(optional)* Resource group containing that workspace. Defaults to the resource group you're deploying into. Set this if your workspace lives in a **different** resource group than the one you want these new resources (Function App, storage, DCE/DCR) created in — this template supports that split. Requires write permission on both resource groups. |
| `UpwindOrgId` | Upwind Organization ID (Settings → Organization) |
| `UpwindClientId` | Upwind API Client ID (Settings → API Keys) |
| `UpwindClientSecret` | Upwind API Client Secret |
| `AppInsightsWorkspaceResourceID` | Full Resource ID of the Log Analytics workspace |
| `UpwindCatalogSchedule` | CRON schedule for the function trigger (default: `0 0 * * * *`). Each run looks back over the longest gap between scheduled runs plus 5 minutes (65 minutes for the hourly default). |

## Table schemas

### `UpwindCatalogAssets_CL` — inventory / catalog assets (all categories)

| Column | Type | API field |
|---|---|---|
| `TimeGenerated` | datetime | Ingestion time |
| `AssetId` | string | `id` |
| `Category` | string | `category` |
| `SubCategory` | string | `sub_category` |
| `CloudProvider` | string | `cloud_provider` |
| `CloudAccountId` | string | `cloud_account_id` |
| `ResourceType` | string | `resource_type` |
| `CloudResourceId` | string | `cloud_resource_id` |
| `Region` | string | `region` |
| `AssetName` | string | `name` |
| `ProtectedBy` | string | `protected_by` |
| `Status` | string | `status` |
| `Tags` | dynamic | `tags` |
| `NetworkRisk` | dynamic | `network_risk` |
| `DetectionRisk` | dynamic | `detection_risk` |
| `VulnerabilityRisk` | dynamic | `vulnerability_risk` |
| `HighPrivilegeRisk` | dynamic | `high_privilege_risk` |
| `Technologies` | dynamic | `technologies` |
| `PublicIpAddresses` | dynamic | `public_ip_addresses` |
| `PrivateIpAddresses` | dynamic | `private_ip_addresses` |
| `SensitiveDataAtRest` | dynamic | `sensitive_data_at_rest` |
| `SensitiveDataInTransit` | dynamic | `sensitive_data_in_transit` |

### `UpwindVulnerabilityFindings_CL`

| Column | Type | API field |
|---|---|---|
| `TimeGenerated` | datetime | Ingestion time |
| `id` | string | `id` |
| `cve_id` | string | `resource.cve_id` (or `vulnerability.nvd_cve_id`) |
| `severity` | string | `vulnerability.nvd_cvss_v3_severity` |
| `status` | string | `status`; `OPEN` when unset, since the API only returns active findings |
| `first_seen_time` | datetime | `first_seen_time` |
| `last_scan_time` | datetime | `last_scan_time` |
| `resource` | dynamic | `resource` |
| `package` | dynamic | `package` |
| `fix` | dynamic | `fixed_in_version` of the `OFFICIAL_FIX` entry in `remediation` |
| `fix_available` | string | `true` when `remediation` has an official fix, else `false` |
| `exploitable` | string | `vulnerability.exploitable` (`true`/`false`) |
| `internet_exposure` | string | `resource.internet_exposure`, as JSON |
| `source` | string | `source` |
| `image_name` | string | `image.name` |
| `remediation` | dynamic | `remediation` |

> **Known limitation — no closure signal.** Every row in this table is an open finding. The connector reads only the active findings search, so `status` is always `OPEN`. When a finding is fixed it simply stops being returned, and since rows in a Log Analytics custom table can't be updated, the rows already ingested for it stay exactly as they were. Nothing here marks a finding as resolved, so treat the latest row per `id` as the last known open state and age rows out by `TimeGenerated` when building alerts. The Upwind API does expose resolved findings, but on a separate endpoint with its own document shape, so ingesting them is a distinct dataset rather than a field on this one; it is not part of this release.

### `UpwindThreatDetections_CL`

| Column | Type | API field |
|---|---|---|
| `TimeGenerated` | datetime | Ingestion time |
| `id` | string | `id` |
| `title_text` | string | `title` (renamed — reserved column name) |
| `description` | string | `description` |
| `category` | string | `category` |
| `event_type` | string | `type` (renamed — reserved column name) |
| `severity` | string | `severity` |
| `status` | string | `status` |
| `first_seen_time` | datetime | `first_seen_time` |
| `last_seen_time` | datetime | `last_seen_time` |
| `occurrence_count` | long | `occurrence_count` |
| `resource` | dynamic | `resource` |
| `mitre_attacks` | dynamic | `mitre_attacks` |
| `triggers` | dynamic | `triggers` |

### `UpwindThreatEvents_CL`

| Column | Type | API field |
|---|---|---|
| `TimeGenerated` | datetime | Ingestion time |
| `id` | string | `id` |
| `title_text` | string | `title` (renamed — reserved column name) |
| `category` | string | `category` |
| `event_type` | string | `type` (renamed — reserved column name) |
| `severity` | string | `severity` |
| `status` | string | `status` |
| `first_seen_time` | datetime | `first_seen_time` |
| `last_seen_time` | datetime | `last_seen_time` |
| `resource` | dynamic | `resource` |
| `raw` | dynamic | `raw` |

### `UpwindThreatStories_CL`

| Column | Type | API field |
|---|---|---|
| `TimeGenerated` | datetime | Ingestion time |
| `id` | string | `id` |
| `title_text` | string | `title` (renamed — reserved column name) |
| `status` | string | `status` |
| `severity` | string | `severity` |
| `create_time` | datetime | `create_time` |
| `update_time` | datetime | `update_time` |
| `primary_resource` | dynamic | `primary_resource` |
| `summary` | string | `summary` |
| `detection_ids` | dynamic | `detection_ids` |
| `event_ids` | dynamic | `event_ids` |
| `risk_factors` | dynamic | `risk_factors` |

### `UpwindConfigurationFindings_CL`

| Column | Type | API field |
|---|---|---|
| `TimeGenerated` | datetime | Ingestion time |
| `id` | string | `id` |
| `title_text` | string | `title` (renamed — reserved column name) |
| `status` | string | `status` |
| `severity` | string | `severity` |
| `first_seen_time` | datetime | `first_seen_time` |
| `evaluation_time` | datetime | `evaluation_time` |
| `framework` | dynamic | `framework` |
| `rule` | dynamic | `rule` |
| `resource` | dynamic | `resource` |
| `risk_categories` | dynamic | `risk_categories` |

## Sample KQL queries

```kql
// All assets, most recent first
UpwindCatalogAssets_CL
| sort by TimeGenerated desc

// Assets with critical vulnerabilities
UpwindCatalogAssets_CL
| extend vulnCritical = toint(VulnerabilityRisk.critical_count)
| where vulnCritical > 0
| project AssetName, ResourceType, CloudProvider, Region, vulnCritical
| sort by vulnCritical desc

// Assets with elevated privileges
UpwindCatalogAssets_CL
| where tobool(HighPrivilegeRisk.has_elevated_privilege) == true
| project AssetName, ResourceType, CloudProvider, Region, CloudAccountId

// Asset count by cloud provider
UpwindCatalogAssets_CL
| where TimeGenerated > ago(24h)
| summarize count() by CloudProvider

// Open critical/high vulnerabilities with an available fix
UpwindVulnerabilityFindings_CL
| where status =~ "open" and severity in~ ("critical", "high") and fix_available == "true"
| project cve_id, severity, image_name, resource, fix
| sort by severity asc

// Threat detections in the last 24h by severity
UpwindThreatDetections_CL
| where TimeGenerated > ago(24h)
| summarize count() by severity

// Threat stories still open, most recently updated first
UpwindThreatStories_CL
| where status != "closed"
| sort by update_time desc
| project id, title_text, severity, status, update_time

// Failing configuration findings by framework
UpwindConfigurationFindings_CL
| where status == "fail"
| mv-expand framework
| summarize count() by tostring(framework.name)
```
