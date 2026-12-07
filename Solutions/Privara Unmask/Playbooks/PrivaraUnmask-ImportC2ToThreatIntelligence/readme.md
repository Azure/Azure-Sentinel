# Import Privara Unmask C2 to Threat Intelligence

Every hour, imports the command-and-control (C2) servers that Privara Unmask recovered from your
Android malware samples into Microsoft Sentinel threat intelligence, as STIX 2.1 indicators.

![Privara Unmask indicators in Threat intelligence](images/threat-intelligence-light.png)

![Successful hourly runs in the Logic App run history](images/run-history-light.png)


## What it does

1. Finds where the last import ended: the newest `Created` time of the indicators with
   `SourceSystem == "Privara Unmask"` already in the `ThreatIntelIndicators` table, minus five minutes.
   On the first run it starts `LookBackHours` (default 24) before now. A failed run therefore never
   skips a result.
2. Reads your Unmask API key from Azure Key Vault with its managed identity.
3. Pages through `GET /indicators?since=&until=` (45 rows a page, oldest first): one row per C2
   server of a finished analysis.
4. Turns each row into a STIX 2.1 indicator and uploads it with the Microsoft Sentinel
   **Threat Intelligence - Upload STIX Objects** action (the current upload API; the older upload
   indicators API is legacy):
   - `id` and `pattern` are exactly those of the Privara Unmask STIX report, so importing the same C2
     twice updates one indicator instead of creating two.
   - `name` is the defanged C2 (`Privara Unmask C2: hxxp://203.0.113[.]7/gate.php`), `description`
     gives the malware family, liveness, where the C2 was found, the sample's SHA-256 and the analysis
     link.
   - `labels` (shown as Tags): `privara-unmask`, `android-c2`, `liveness-live|unreachable|unknown`
     and the malware family.
   - `confidence` is Privara Unmask's confidence (0 to 100); `valid_until` is `ValidityDays` (default
     90) after the analysis, or `UnreachableValidityDays` (default 30) when the C2 was unreachable at
     the check.
   - `kill_chain_phases`: MITRE ATT&CK command-and-control. `created_by_ref`: a "Privara Unmask (TAJ
     APPS)" identity, uploaded with each batch.
5. When `ImportSampleHashes` is true (default), also imports each sample's SHA-256 as a file
   indicator (valid `SampleValidityDays`, default 365), so the built-in threat intelligence rules for
   file hashes can find the sample on your devices long after the 14 days the analytics rules look back.
6. Fails the run, with the reason, when the Unmask API or the upload fails or rejects objects.

Indicators appear on the **Threat intelligence** page and in `ThreatIntelIndicators` with
`SourceSystem == "Privara Unmask"`, where the built-in **Threat Intelligence** solution rules (for
example "TI map IP entity to Network Session Events") match them against your logs.

The playbook only reads from Privara Unmask: it never submits samples and never causes a charge.

## Prerequisites

- A Privara Unmask account and an Unmask API key with the **read** scope, created at
  <https://app.tajapps.com/dashboard/unmask/api>.
- An Azure Key Vault (Azure RBAC permission model) with the key stored as a secret (default name
  `PrivaraUnmaskApiKey`); store the key itself (`pvu_...`), without `Bearer`.
- The **Threat Intelligence** solution installed from the Content hub.

## Deploy

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FPrivara%2520Unmask%2FPlaybooks%2FPrivaraUnmask-ImportC2ToThreatIntelligence%2Fazuredeploy.json)
[![Deploy to Azure Gov](https://aka.ms/deploytoazuregovbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FPrivara%2520Unmask%2FPlaybooks%2FPrivaraUnmask-ImportC2ToThreatIntelligence%2Fazuredeploy.json)

| Parameter | Description |
|---|---|
| `PlaybookName` | Default `PrivaraUnmask-ImportC2ToThreatIntelligence`. |
| `KeyVaultName`, `KeyVaultSecretName` | Where the Unmask API key is stored. |
| `UnmaskApiBaseUrl` | Default `https://unmask-api.tajapps.com/api/unmask/v1`. |
| `WorkspaceName`, `WorkspaceResourceGroup` | The Microsoft Sentinel workspace to import into. |
| `LookBackHours` | First run only. Default 24, up to 2160 (90 days). |
| `ValidityDays`, `UnreachableValidityDays` | Indicator lifetime after the analysis. Defaults 90 and 30. |
| `ImportSampleHashes`, `SampleValidityDays` | Also import sample SHA-256 indicators. Defaults `true` and 365. |

## After deployment

1. On the **Key Vault**: give the playbook's managed identity **Key Vault Secrets User**. If the vault uses access policies instead of Azure RBAC, add an access policy for the same managed identity with the secret permission **Get**.
2. On the **Log Analytics workspace** itself (Access control (IAM) on the workspace, not on the
   playbook): give the same managed identity **Microsoft Sentinel Contributor** (needed by the Upload
   STIX Objects call) and **Log Analytics Reader** (needed by the import watermark query).
3. Open the playbook and select **Run trigger** > **Recurrence** to check the first import, then look at
   **Threat intelligence** and filter on source **Privara Unmask**.


## Support

TAJ APPS, support@tajapps.com, <https://tajapps.com/unmask/>.
