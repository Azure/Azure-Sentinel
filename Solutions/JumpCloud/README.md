# JumpCloud Solution for Microsoft Sentinel

This solution ingests JumpCloud Directory Insights events in OCSF format into Microsoft Sentinel using the Codeless Connector Framework (CCF).

## Contents

| Component | Path | Purpose |
|-----------|------|---------|
| Connector definition | `Data Connectors/JumpCloudDIEvents_ccf/JumpCloud_ConnectorDefinition.json` | Connector page UI |
| Poller config | `Data Connectors/JumpCloudDIEvents_ccf/JumpCloud_PollerConfig.json` | REST API polling (`Accept: application/ocsf+json`) |
| Data collection rule | `Data Connectors/JumpCloudDIEvents_ccf/JumpCloud_DCR.json` | Transform into `JumpCloudEvents_CL` |
| Table schema | `Data Connectors/JumpCloudDIEvents_ccf/JumpCloud_Table.json` | Custom table `JumpCloudEvents_CL` |
| Packaging manifest | `Data/Solution_JumpCloud.json` | Input for the V3 packaging tool |
| Analytic rules | `Analytic Rules/*.yaml` | Admin login without MFA; ingestion stopped |
| Hunting queries | `Hunting Queries/*.yaml` | Admin logons; volume by class/status |
| Logo | `../../Logos/JumpCloud.svg` | Content Hub / Marketplace logo |

## Prerequisites

- Microsoft Sentinel workspace
- JumpCloud Directory Insights Premium
- API key with `directoryinsights.readonly` (or equivalent Data Export) scope

## Local development connector

The working VS Code / extension connector also lives at repo-adjacent `JumpCloud_CCF/`. Keep that folder and this solution folder in sync when changing transform/poller settings.

## Open items before PR / publish

- [x] Set `publisherId` in `SolutionMetadata.json` to Partner Center ID `jumpcloud1796124689671`
- [x] Product / connector name: JumpCloud Directory Insights; publisher string: JumpCloud Inc.; support: support@jumpcloud.com
- [x] Doc links: [SIEM Integration in Directory Insights](https://jumpcloud.com/support/siem-integration-in-directory-insights), [SIEM Integration API](https://docs.jumpcloud.com/api/data-export/0.1.0/index.html)
- [ ] Update `Data/Solution_JumpCloud.json` `BasePath` to your local clone path used by the packaging tool
- [ ] Run V3 packaging tool and commit `Package/` artifacts (`mainTemplate.json`, `createUiDefinition.json`, `3.2.2.zip`)
- [ ] Add sample OCSF payloads under `Sample Data/` as required by Microsoft
- [ ] Email AzureSentinelPartner@microsoft.com for onboarding
- [ ] Optional: workbook + more detections for Content Hub quality score

## Build & validate

From the Azure-Sentinel repo root (PowerShell):

```powershell
pwsh .script/local-validation/build-and-validate.ps1 -SolutionName "JumpCloud"
```

Or follow: https://github.com/Azure/Azure-Sentinel/tree/master/Tools/Create-Azure-Sentinel-Solution/V3

## Publish path

See [PUBLISHING.md](./PUBLISHING.md).
