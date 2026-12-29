# Data Connectors

Two data connector tiles. Each can be installed from Content Hub (packaged into
`../Package/mainTemplate.json` via `../Data/Solution_RecordedFuture.json`) or deployed
standalone with a "Deploy to Azure" button.

## `RecordedFuture_LogIngestion/`

Tile: **Recorded Future - Log Ingestion**. Infrastructure for the Logic App importers.

- `RecordedFuture_ConnectorDefinition.json`: the tile. Content Hub.
- `azuredeploy.json`: standalone template. Deploys:
  - the tile
  - data collection endpoint `recorded-future-dce`
  - 5 tables: `RecordedFuturePlaybookAlerts_V2_CL`, `RecordedFutureClassicAlerts_V2_CL`,
    `RecordedFutureThreatMap_V2_CL`, `RecordedFutureThreatMapMalware_V2_CL`, `RecordedFutureSandboxResults_V2_CL`
  - 5 data collection rules `recorded-future-dcr-*`, one per table

## `RecordedFuture_ccf/`

Tile: **Recorded Future (via Codeless Connector Framework)**. Polls the BFI
(`/playbook-alert/export`) every 5 minutes. Content Hub files:

- `RecordedFuture_ConnectorDefinition.json`: the tile.
- `RecordedFuture_PollerConfig.json`: the poller, created once per connection ("Add connection")
  and named `RecordedFuturePBA<hash of the connection name>`.
- `RecordedFuture_DCR.json`: data collection rule `RecordedFutureCCFDCR`, writing to `RecordedFuturePlaybookAlerts_V2_CL`.
- `table_RecordedFuturePlaybookAlerts_V2_CL.json`: the table.

Standalone:

- `azuredeploy.json`: standalone template with the tile, DCR, table, data collection endpoint
  `recorded-future-dce` and the content templates **Add connection** needs (copied from
  `../Package/mainTemplate.json`). Add connections from the tile afterwards.

## Duplication

The tiles exist both as Content Hub sources and inside the standalone templates. If you
change one copy, update the others. Each file has a `_comment` pointing here (under
`metadata` in the `azuredeploy*.json` templates, since ARM rejects unknown root keys).
The package copies in `RecordedFuture_ccf/azuredeploy.json` use the Log Ingestion parameter names
and a 1Password-style `dataCollectionEndpointId2`, so apply those renames when re-copying from `mainTemplate.json`.

| Content | Content Hub source | Standalone ARM |
|---|---|---|
| Log Ingestion tile | `RecordedFuture_LogIngestion/RecordedFuture_ConnectorDefinition.json` and `Package/mainTemplate.json` | `RecordedFuture_LogIngestion/azuredeploy.json` |
| Data collection endpoint `recorded-future-dce` | — | `RecordedFuture_LogIngestion/azuredeploy.json` and `RecordedFuture_ccf/azuredeploy.json` |
| CCF tile | `RecordedFuture_ccf/RecordedFuture_ConnectorDefinition.json` and `Package/mainTemplate.json` | `RecordedFuture_ccf/azuredeploy.json` (twice: top level and inside the `RecordedFutureCCF` content template) |
| CCF poller | `RecordedFuture_ccf/RecordedFuture_PollerConfig.json` | `RecordedFuture_ccf/azuredeploy.json`, via the `RecordedFutureCCFConnections` content template (see the row below) |
| CCF data collection rule | `RecordedFuture_ccf/RecordedFuture_DCR.json` and `Package/mainTemplate.json` | `RecordedFuture_ccf/azuredeploy.json` (twice: top level and inside the `RecordedFutureCCF` content template) |
| `RecordedFuturePlaybookAlerts_V2_CL` table | `RecordedFuture_ccf/table_RecordedFuturePlaybookAlerts_V2_CL.json` and `Package/mainTemplate.json` | `RecordedFuture_ccf/azuredeploy.json` (twice: top level and inside the `RecordedFutureCCF` content template); also `RecordedFuture_LogIngestion/azuredeploy.json` |
| Tile metadata and the `RecordedFutureCCF` and `RecordedFutureCCFConnections` content templates | `Package/mainTemplate.json` (generated) | `RecordedFuture_ccf/azuredeploy.json` |

Both tiles write to `RecordedFuturePlaybookAlerts_V2_CL`, so its columns and the DCR
transform must stay identical in all three places.

## Upgrading

`RecordedFuture_LogIngestion/azuredeploy.json` and `RecordedFuture_ccf/azuredeploy.json` are standalone templates, so
Content Hub doesn't notify about updates to them. When they change (e.g. new columns),
existing customers must redeploy them into the same resource group. See `metadata.releaseNotes`
in the template and `../ReleaseNotes.md`.
