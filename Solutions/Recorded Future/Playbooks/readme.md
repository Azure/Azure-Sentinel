[<img alt="Recorded Future" src="Enrichment\RecordedFuture-IOC_Enrichment\images\RecordedFuture.png"  />](https://www.recordedfuture.com/)
# Recorded Future Intelligence for Microsoft Sentinel

> [!IMPORTANT]
> ## Log Ingestion API migration (deadline: 2026-09-14)
>
> Six playbooks in this solution used the deprecated Azure Log Analytics Data Collector connector (`azureloganalyticsdatacollector`), which Microsoft is retiring on September 14, 2026. See [Upgrade from previous versions](#upgrade-from-previous-versions) below for full details on the affected playbooks, table renames, and migration path.

> [!IMPORTANT]
> ## Microsoft Defender Unified Portal Migration - Breaking Changes
>
> With Microsoft's transition from the standalone Azure Sentinel Portal to the **unified Microsoft Defender portal**, the following **breaking changes** affect these playbooks:
>
> ### Incident Creation via Logic Apps No Longer Supported
> Incidents created using the Azure Sentinel Logic Apps connector (`/azuresentinel`) **will not appear** in the unified Microsoft Defender incident queue. This affects:
>
> | Playbook | Previous Behavior | New Behavior (v3.2.20) |
> |----------|-------------------|---------------------|
> | **RecordedFuture-Alert-Importer** | Created incidents directly | Writes to `RecordedFutureClassicAlerts_V2_CL` log only |
> | **RecordedFuture-Playbook-Alert-Importer** | Created incidents directly | Writes to `RecordedFuturePlaybookAlerts_V2_CL` log only |
> | **RecordedFuture-Sandbox_StorageAccount** | Created incidents directly | Writes to `RecordedFutureSandboxResults_V2_CL` log only |
> | **RecordedFuture-Sandbox_Outlook_Attachment** | Created incidents directly | Writes to `RecordedFutureSandboxResults_V2_CL` log only |
>
> ## Incident Creation via Analytic Rules
> Instead of relying on incident creation via Logic Apps, we provide templates for Analytic Rules that will create Alerts via Analytic Rules, grouping them by common denominator and then creating incidents. See [Incident Creation](readme.md#incident-creation) for more information.

## Prerequisites

### Solution Dependencies

The **Threat Intelligence** solution from Microsoft Sentinel Content Hub must be installed for indicators to be forwarded to Microsoft Sentinel ThreatIntelligenceIndicator log table. The Threat Intelligence Solution contains both the new **Threat Intelligence Upload Indicators API** and the _deprecated_ **Threat Intelligence Platforms Data Connector**.

![Content Hub](Images/threat_intel_contethub.png)

### Roles and Permissions

Microsoft article that describes roles and permissions in Microsoft Sentinel <a href="https://learn.microsoft.com/en-us/azure/sentinel/roles" target="_blank">Roles and permissions in Microsoft Sentinel</a>

| Resource | Permission |
|-|-|
| Data Connectors infrastructure | <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles#monitoring-contributor" target="_blank">_**Monitoring Contributor**_</a> and <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles#log-analytics-contributor" target="_blank">_**Log Analytics Contributor**_</a> on the **Resource Group** level. |
| Recorded Future Custom Connector | <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles#logic-app-contributor" target="_blank">_**Logic App Contributor**_</a> on the **Resource Group** level. |
| Playbook(s), with `create_role_assignment=true` (default) | Either <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/privileged#owner" target="_blank">_**Owner**_</a>, **or** <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles#logic-app-contributor" target="_blank">_**Logic App Contributor**_</a> + <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles#microsoft-sentinel-contributor" target="_blank">_**Microsoft Sentinel Contributor**_</a> + <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/privileged#role-based-access-control-administrator" target="_blank">_**Role Based Access Control Administrator**_</a> — all on the **Resource Group** level. |
| Playbook(s), with `create_role_assignment=false` | <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles#logic-app-contributor" target="_blank">_**Logic App Contributor**_</a> and <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles#microsoft-sentinel-contributor" target="_blank">_**Microsoft Sentinel Contributor**_</a> on the **Resource Group** level. **Note:** an Azure administrator must then manually assign the <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles/monitor#monitoring-metrics-publisher" target="_blank">_**Monitoring Metrics Publisher**_</a> role on the relevant Data Collection Rule to the playbook's managed identity after deployment. |
| Analytic Rules | <a href="https://learn.microsoft.com/en-us/azure/role-based-access-control/built-in-roles#microsoft-sentinel-contributor" target="_blank">_**Microsoft Sentinel Contributor**_</a> permissions. |

**Note:** the roles above are what the **person deploying** the playbook needs on the resource group in order to create it (and, with `create_role_assignment=true`, to grant the role assignment below). They are not roles granted to the playbook itself. See [Log Ingestion API migration](#log-ingestion-api-migration-deadline-2026-09-14) for what the playbook's own managed identity needs.

<a id="api-key"></a>
### Recorded Future API Key
Recorded Future requires API keys to communicate with our API. To obtain API keys. <a href="https://go.recordedfuture.com/microsoft-azure-sentinel-free-trial?utm_campaign=&utm_source=microsoft&utm_medium=gta" target="_blank">Start a 30-day free trial of Recorded Future for Microsoft Sentinel from here</a> or visit <a href="https://support.recordedfuture.com/hc/en-us/articles/4411077373587-Requesting-API-Tokens" target="_blank">Recorded Future Requesting API Tokens</a> (Require Recorded Future Login) and request API token for ```Recorded Future for Microsoft Sentinel``` or/and ```Recorded Future Sandbox for Microsoft Sentinel```.

The Recorded Future Sandbox integration requires an API key for `Recorded Future Sandbox for Microsoft Sentinel`. **Note**: this is different from the one used in the `Recorded Future for Microsoft Sentinel` integration.

If you use the Enterprise Sandbox, you need to provide an additional key `Enterprise Sandbox API token`.  This can be retrieved from https://sandbox.recordedfuture.com/account. It should be provided to the corresponding logic apps as a logic app parameter `Enterprise Sandbox API token`.

<details>
<summary>Expand to see API request form</summary>
<img src="Images/2023-09-08-12-13-06.png" width="600"  /><br/>

or\

<img src="Images/2023-09-08-12-13-54.png" width="600"  />

</details>

### Data Connectors infrastructure
Prerequisite for playbooks that use the Log Ingestion API (see the [migration callout](#log-ingestion-api-migration-deadline-2026-09-14) above).

Deploys a shared Data Collection Endpoint (DCE), Data Collection Rules (DCRs), Log Analytics tables, and connector definition tile. Deploy this into the same resource group as your Log Analytics Workspace **before** deploying `RecordedFuture-Alert-Importer`, `RecordedFuture-Playbook-Alert-Importer`, `RecordedFuture-ThreatMap-Importer`, `RecordedFuture-ThreatMapMalware-Importer`, `RecordedFuture-Sandbox_StorageAccount`, or `RecordedFuture-Sandbox_Outlook_Attachment`.

<a href="https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FRecorded%20Future%2FData%20Connectors%2FRecordedFuture_LogIngestion%2Fazuredeploy.json" target="_blank">![Deploy to Azure](https://aka.ms/deploytoazurebutton)</a>
<a href="https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FRecorded%20Future%2FData%20Connectors%2FRecordedFuture_LogIngestion%2Fazuredeploy.json" target="_blank">![Deploy to Azure Gov](https://aka.ms/deploytoazuregovernbutton)</a>

### Connectors
The Recorded Future solution uses the following connectors:
- **/recordedfuturev2** - <a href="https://learn.microsoft.com/en-us/connectors/recordedfuturev2/" target="_blank">Microsoft power platform connector</a>.

- **/RecordedFuture-CustomConnector** - [RecordedFuture-CustomConnector](Connectors/RecordedFuture-CustomConnector/readme.md)

- **/recordedfuturesandbo** - <a href="https://learn.microsoft.com/en-us/connectors/recordedfuturesandbo/" target="_blank">Microsoft power platform connector</a>.

- **/azuresentinel** - <a href="https://learn.microsoft.com/en-us/connectors/azuresentinel/" target="_blank">Documentation on Microsoft power platform connectors</a>

- **/azureloganalyticsdatacollector** - <a href="https://learn.microsoft.com/en-us/connectors/azureloganalyticsdatacollector/" target="_blank">Documentation on Microsoft azure log analytics data collector</a>

- **/azuremonitorlogs** - <a href="https://learn.microsoft.com/en-us/connectors/azuremonitorlogs/" target="_blank">Documentation on Microsoft azure monitor logs</a>

- **/microsoftgraphsecurity** - <a href="https://learn.microsoft.com/en-us/connectors/microsoftgraphsecurity/" target="_blank">Documentation on Microsoft power platform connectors</a>. The playbooks using this API is being **_DEPRECATED_** and will transition to new playbooks using **/azuresentinel** API.

## Ingestion and Operational costs
Playbook(Logic apps) may result in additional ingestion or operational costs:

1. <a href="https://learn.microsoft.com/en-us/azure/logic-apps/logic-apps-pricing" target="_blank">Usage metering, billing, and pricing for Azure Logic Apps</a>

1. <a href="https://learn.microsoft.com/en-us/azure/azure-monitor/logs/cost-logs" target="_blank">Azure Monitor Logs cost calculations and options</a>

Recorded Futures risk lists are generated at different cadences as described in this support article <a href="https://support.recordedfuture.com/hc/en-us/articles/115010401968-Risk-List-Download-Recommendations" target="_blank">Risk List Download Recommendations</a> (Require Recorded Future Login). It is possible to adjust cadence to decrease cost of data processing.

# Installation

The recommended way of installing the solution is via Microsoft Sentinel Content Hub, as it will provide templates for Playbooks, Workbooks and Analytic Rules.

It is possible to install specific playbooks as specified in the [Playbooks](#playbooks) section, as there are some playbooks not included in the content pack. This information is specified in their respective READMEs. Installing a specific playbook is a way to get bugfixes for a specific module.

## 1. Content Hub Installation

1. Locate the `Recorded Future Intelligence` in Microsoft Sentinel Content Hub in Microsoft Defender Portal.

![defender_hub](Images/defender_hub.png)
Press **Install**  and continue to configure the solution.

> [!NOTE]
> The Content Hub installation provides templates and you have to create playbooks, workbooks, and analytic rules based on the templates.

![alt text](Images/playbook_templates.png)

When installing playbooks from templates, read the description and look for dependencies that have to be installed.

Example, install a custom connector that is included in the solution together with the playbook. Read the documentation for each playbook in sub folders listed [here](#playbooks)

![](Images/2023-11-20-12-34-15.png)

After pressing the "Create Playbook" specify Subscription, Resource Group and Workspace. This is needed when installing any of the Playbooks.

![](Images/2023-04-18-08-43-42.png)

# Data Connectors
The solution includes the following data connectors:
- **Recorded Future Log Ingestion** - prerequisite for using Log Ingestion API playbooks. See [Data Connectors infrastructure](#data-connectors-infrastructure) above.
- **Recorded Future (via Codeless Connector Framework)** - CCF connector that handles data ingestion end-to-end, see [Recorded Future (via Codeless Connector Framework)](#recorded-future-via-codeless-connector-framework) below.

## Recorded Future (via Codeless Connector Framework)
Data connector for fetching data from Recorded Future.

This replaces data fetching via Logic Apps, and provides cheaper and more reliable data ingestion.

Currently supported data sources:

| Resource        | Destination table                    | Replaces Logic App                        |
|-----------------|--------------------------------------|-------------------------------------------|
| Playbook Alerts | `RecordedFuturePlaybookAlerts_V2_CL` | `RecordedFuture-Playbook-Alert-Importer`  |

How to install:
1. Install the **Recorded Future** solution from Content Hub, or deploy the connector with the buttons below.
2. Open Data connectors > **Recorded Future (via Codeless Connector Framework)** > **Add connection** (requires the **Microsoft Sentinel Contributor** role on the workspace).
3. Enter your API token, choose the data type (e.g. Playbook Alerts) and optional filters.
4. Click **Connect**. The connector polls every 5 minutes and writes to the corresponding table. Only alerts updated after connecting are imported.
5. Disable the old Logic App (e.g. `RecordedFuture-Playbook-Alert-Importer`) to avoid duplicate ingestion.

<a href="https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FRecorded%20Future%2FData%20Connectors%2FRecordedFuture_ccf%2Fazuredeploy.json" target="_blank">![Deploy to Azure](https://aka.ms/deploytoazurebutton)</a>
<a href="https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FRecorded%20Future%2FData%20Connectors%2FRecordedFuture_ccf%2Fazuredeploy.json" target="_blank">![Deploy to Azure Gov](https://aka.ms/deploytoazuregovernbutton)</a>

# Playbooks
Some playbooks are not included in the Content Hub Solution and can be installed from this README. It is stated in the description of each playbook as **'Included in Solution: Yes/No'**. Playbooks not included in the Content Hub installation are provided as previews or examples of how to automate use cases.  

<a id="playbooks"></a>
## Playbooks
Consider your organizational use cases and install the corresponding playbooks to fit your needs. For examples and explanations of the use cases, see the [Key Features](../readme.md#key-features) section.

|Use case| Playbook |
|-|-|
| Prerequisite (Log Ingestion API playbooks) | [Data Connectors infrastructure](#data-connectors-infrastructure) |
|Response| [Enrichment Playbooks](Enrichment/readme.md) |
| Detect | [Indicator Import/Risk List Playbooks](IndicatorImport/readme.md) |
| SOC Efficiency | [Alert Playbooks](Alerts/readme.md) |
| Sandbox | [Sandbox Playbooks](./Sandboxing/readme.md) |
| Threat Hunt  | [Threat Hunt Playbooks](./ThreatHunting/readme.md) |
| Custom connectors | [Custom Connector](./Connectors/RecordedFuture-CustomConnector/readme.md) |
| Deprecated playbooks | [Deprecated Risk List Playbooks](Deprecated/readme.md) |

<a id="connector-authorization"></a>
## Connector Authorization

Each installed logic app uses various connectors that needs to be authorized, each of the connectors needs to be authorized in different ways depending on their type.

Below are guides that a tailored to our recommended authorization flow, depending on organizational rules, the flow might be different. Please consult with your Azure administrator in those cases.

<details>
<summary>Expand to see recordedfuturev2 authorization guide</summary>

<br>

After a logic app has been installed, the **Recorded Future Connector V2** needs to be authorized. This only needs to be done once. If there are any uncertainties expand all nodes in the logic app after installation and look for blocks marked with a warning sign.

1. Go to the specific logic app,  in the left menu click on the section _**Development tools**_
2. Click on **_API connections_**
3. Click on **_RecordedFuture-ConnectorV2_**
4. Click on **_General_** in the left menu on the newly opened section
5. Click on **_Edit API Connection_**
6. Paste the **Recorded Future API Key** and click **_Save_**

![apiconnection](Images/apiconnection.png)

</details>

<details>
<summary>Expand to see azuresentinel managed identity authorization guide</summary>

<br>

The **azuresentinel** connector needs to be authorized for the solution to write to Microsoft Sentinel. There are multiple ways to do this, but our recommendation is using <a href="https://learn.microsoft.com/en-us/entra/identity/managed-identities-azure-resources/overview" target="_blank">**system assigned managed identity**</a>, this requires that the user performing the installation needs to have the role of **Owner (with highest permissions)** or **Role Based Access Control Administrator** on resource group level.

For more detailed information check out this Microsoft <a href="https://learn.microsoft.com/en-us/azure/logic-apps/authenticate-with-managed-identity?tabs=consumption" target="_blank">guide</a>

These steps will be needed for each logic app that uses the **azuresentinel** / **RecordedFuture-MicrosoftSentinelConnection**
1. Go to the specific logic app,  in the left menu click on the section _**Settings**_
2. Click on _**Identity**_
2. Click on the _**System Assinged**_ tab at the top of the page
3. If needed, Toggle the _**Status**_ to _**On**_ then click _**Save**_
![managedidentity1](Images/managedidentity1.png)
4. Click on _**Azure role assignments**_
5. Click on _**Add new role assignment (Preview)**_
6. Set _**Scope**_ to _**Resource Group**_, choose **Subscription**, choose the **Resource Group** in which the logic app is installed on and set the _**Role**_ to _**Microsoft Sentinel Contributor**_
![managedidentity2](Images/managedidentity2.png)
7. Click _**Save**_

</details>

<details>
<summary>Expand to see azureloganalyticsdatacollector and azuremonitorlogs managed identity authorization guide</summary>

<br>

1. Follow the steps outlined in the **azuresentinel** authorization guide
2. Add the role _**Log Analytics Contributor**_ instead of _**Microsoft Sentinel Contributor**_

</details>

# Workbooks

Workbook templates are installed as part of the Solution and and can be saved and configured in Sentinel's Workbook-Template section.
<details>
<summary>Expand image</summary>

![defender workbook](Images/defender_workbook.png)

</details>

The Recorded Future Solutions contains the following Workbooks. Note that workbooks have dependencies on corresponding Playbooks configured and running.
|Use Case|Workbook Name| Playbook dependency|
|-|-|-|
|SOC Efficiency|Alerts Overview|Alert-Importer|
|SOC Efficiency|Playbook Alerts Overview|PlaybookAlert-Importer|
|Detect|Domain Correlation|Indicator Import/Risk List Playbooks/TAXII Import|
|Detect|Hash Correlation|Indicator Import/Risk List Playbooks/TAXII Import|
|Detect|IP Correlation|Indicator Import/Risk List Playbooks/TAXII Import|
|Detect|URL Correlation|Indicator Import/Risk List Playbooks/TAXII Import|
|Threat Hunt|Threat Actor Hunting|Threat Hunt Playbooks|
|Threat Hunt |Malware Threat Hunting|Threat Hunt Playbooks|

# Analytic Rules
Recorded Future Solution includes Threat Hunt Analytic Rule templates. Which can be used in conjunction with Microsoft's out of the box analytic rules. The Analytic Rules can be configured to trigger alerts related to our imported risk lists and threat hunts.

To operationalize  Recorded Future threat intelligence, we recommend deploying Microsoft's out of the box threat TI analytic rules, which Recorded Future is fully compatible with. You can find these rules in your Sentinel instance under `Microsoft Sentinel -> Configuration -> Analytics -> Rule Templates`. Searching for rules that start with "TI Map" will bring up all Microsoft out of the box intelligence rules. You should search for rules that use tables that contain relevant log data and then deploy them. Once deployed, these rules will automatically correlate Recorded Future Threat Intelligence against your internal telemetry.

<details>
<summary>Expand image</summary>

![Defender analytic rules](Images/defender_analytics.png)
</details>

When creating Analytic Rules from templates, modify the provided KQL to match you infrastructure. The KQL query below is an example where the ASIM imNetworkSession table can be exchanged for any table containing outgoing IP traffic in your infrastructure.

```JS
  let ioc_lookBack = 1d;
  // The source table (_Im_NetworkSession) is a ASIM parser table, but can be replaced by any infrastructure table containing ip data.
  // The following workbook: Recorded Future - IP Correlation will help researching available data and selecting tables and columns
  _Im_NetworkSession
  | where isnotempty(DstIpAddr)
  | join kind=inner (
  ThreatIntelIndicators
  // Only look for IOCs
  | where ObservableKey == 'ipv4-addr:value'
  | where isnotempty(ObservableValue)
  // Only look at Recorded Future Threat Hunt Indicators.
  | where Data.description startswith "Recorded Future - Threat Hunt"
  // Only work with the latest indicators
  | where TimeGenerated >= ago(ioc_lookBack)
  | summarize LatestIndicatorTime = arg_max(TimeGenerated, *) by Id
  | where IsActive == true and ValidUntil > now()
  ) on $left.DstIpAddr == $right.ObservableValue
  // select column from the source table to match with Recorded Future ThreatIntelIndicators $left.DstIpAddr
  | mv-expand RecordedFuturePortalLink=parse_json(tostring(parse_json(Tags)))['recordedfutureportallink']
  | project NetworkIP=ObservableValue, Data.description, Type, TimeGenerated, RecordedFuturePortalLink
```

The following Analytic rules are provided in the Solution. All of them requires configuration and adaption to your infrastructure.

|User Case|Analytic Rule|
|-|-|
|Threat Hunt|RecordedFutureThreatHuntingHashAllActors|
|Threat Hunt|RecordedFutureThreatHuntingIPAllActors|
|Threat Hunt|RecordedFutureThreatHuntingDomainAllActors|
|Threat Hunt|RecordedFutureThreatHuntingUrlAllActors|

### Incident creation

Following changes made by Microsoft, removing the possibility to create incidents via Logic Apps, we now provide the following analytic rules. For these to work out of the box, it's important that the `Custom Log Names` in the corresponding Logic Apps are used.

There is a general limitation of ***3*** fields in the alert description. More information is available in Log Analytics Workspace.

|Use Case|Analytic Rule|Custom Log Name|
|-|-|-|
|Alerts|RecordedFutureAlerts|RecordedFutureClassicAlerts_V2_CL|
|Playbook Alerts| RecordedFuturePlaybookAlerts|RecordedFuturePlaybookAlerts_V2_CL|
|Sandbox Outlook Attachment|RecordedFutureSandboxOutlook|RecordedFutureSandboxResults_V2_CL|
|Sandbox Storage Account|RecordedFutureSandboxStorage|RecordedFutureSandboxResults_V2_CL|

These analytic are available under `Microsoft Sentinel -> Configuration -> Analytics -> Rule Templates`.


# Upgrade from previous versions
Information about latest released version number can be found in Recorded Future Intelligence Solution [release notes](../ReleaseNotes.md). There can be delay to the version available inside the content hub and whats in listed here due to publish/rollout time.

### Log Ingestion API migration (deadline: 2026-09-14)
Six playbooks in this solution used the deprecated Azure Log Analytics Data Collector connector (`azureloganalyticsdatacollector`), which Microsoft is retiring on September 14, 2026.

**Notable solution changes:**

The following Playbooks have been updated to use the Log Ingestion API instead, which authenticates via managed identity and routes data through a Data Collection Endpoint (DCE) and Data Collection Rule (DCR) rather than a shared workspace key.

Each affected table has been renamed with a `_V2_CL` suffix (Microsoft doesn't allow us to target an existing "v1" table with DCR/DCE without running migration scripts)

|Playbook Name|Old Table Name|New Table Name
|-|-|-|
`RecordedFuture-Alert-Importer` | `RecordedFuturePortalAlerts_CL`|`RecordedFutureClassicAlerts_V2_CL`
`RecordedFuture-Playbook-Alert-Importer`|`RecordedFuturePlaybookAlerts_CL`|`RecordedFuturePlaybookAlerts_V2_CL`
`RecordedFuture-ThreatMap-Importer`|`RecordedFutureThreatMap_CL`|`RecordedFutureThreatMap_V2_CL`
`RecordedFuture-ThreatMapMalware-Importer`|`RecordedFutureThreatMapMalware_CL`|`RecordedFutureThreatMapMalware_V2_CL`
`RecordedFuture-Sandbox_StorageAccount`|`RecordedFutureSandboxResults_CL`|`RecordedFutureSandboxResults_V2_CL`
`RecordedFuture-Sandbox_Outlook_Attachment`|`RecordedFutureSandboxResults_CL`|`RecordedFutureSandboxResults_V2_CL`
**Migration path:**
1. Deploy the [Data Connectors infrastructure](#data-connectors-infrastructure) (DCE, DCRs, Log Analytics tables, and the connector tile) into the same resource group as your Log Analytics Workspace.
2. Deploy the Recorded Future Custom Connector, if not already deployed — it's shared by the playbooks.
3. Redeploy the affected playbook(s) depending on your use case.
4. Redeploy the corresponding Analytic Rules so they query the new `_V2_CL` tables.
5. _Optional_: If you have other logic apps or processes dependent on the old `_CL` tables, update these references to the new `_V2_CL` tables.

**Note on the first run after deployment:** the very first run may fail with an ingestion authorization error while Azure propagates the new role assignment (can take up to ~30 min). This is expected — see [Troubleshooting](#troubleshooting).

### From version 3.2
Microsoft is unifying their security portals, moving Microsoft Sentinel into the Microsoft Defender portal, this changes how incidents are created. Incidents created by Logic Apps are not visible in the Microsoft Defender portal. With the release of version 3.2.20 we are re-hauling how incidents are created. Now we'll rely on saving logs to _custom logs_ and use _analytic rules_ to create incidents. We provide updated Logic Apps and analytic rules for incident creation.

### From version 2.4
We are deprecating the RecordedFuture-ImportToSentinel and all *-TIProcessor playbooks. Going forward, install the new IndicatorImport playbooks and configure them to download you selection of risk lists. Use the same risk lists being downloaded today, same cadence, and use the same description using the TIProcessor playbooks. Use the same description for threat indicators if you have analytic rules set up for alerting.

Our support will end when Microsoft shut down the underlying API. More information can be found on <a href="https://learn.microsoft.com/en-us/azure/sentinel/understand-threat-intelligence#add-threat-indicators-to-microsoft-sentinel-with-the-threat-intelligence-platforms-data-connector" target="_blank">Microsoft Learn</a> (No end date has communicated from Microsoft at this point November 2023).

### From version 1
If you have a version 1 installation you need to first acquire a V2 APi key from Recorded Future. Install the new all IndicatorImport and enrichment -playbooks. Select a different name than the once already installed and reauthenticate them. Configure the IndicatorImport playbooks to pull your selection of risk lists. After validating that the new playbooks works as expected you can deactivate the V1 versions.

# Troubleshooting

## "The authentication token provided does not have access to ingest data for the data collection rule..."
Seen on the `Send Data` action of `RecordedFuture-Alert-Importer`, `RecordedFuture-Playbook-Alert-Importer`, `RecordedFuture-ThreatMap-Importer`, `RecordedFuture-ThreatMapMalware-Importer`, `RecordedFuture-Sandbox_StorageAccount`, or `RecordedFuture-Sandbox_Outlook_Attachment`, typically right after deploying or redeploying one of these playbooks as part of the [Log Ingestion API migration](#log-ingestion-api-migration-deadline-2026-09-14).

**Cause:** this is expected on the first run. Azure hasn't finished propagating the **Monitoring Metrics Publisher** role assignment (created automatically by `create_role_assignment=true`) to the Log Ingestion API yet — this can take up to ~30 minutes, occasionally longer. The playbook's trigger fires almost immediately after deployment, so the first run frequently loses this race.

**Fix:** wait a while, then either run the playbook manually (Overview → Run Trigger) or wait for its next scheduled recurrence — no configuration change is needed.

If the error persists well beyond 30 minutes, confirm the playbook's managed identity has **Monitoring Metrics Publisher** directly on the relevant `recorded-future-dcr-*` Data Collection Rule (Azure Portal → the DCR → Access control (IAM) → Role assignments, scope "This resource"). **Log Analytics Contributor** is not sufficient for ingestion — see the note in [Connector Authorization](#connector-authorization).

## Query Risk Lists
After successfully running and importing one or more Risk Lists it is possible to query the imported data in your Log Analytics Workspace.

Example queries:
``` sql
//  List 10 rows from ThreatIntelligenceIndicator log imported from Recorded Future
ThreatIntelligenceIndicator
| where Description contains "Recorded Future"
| take 10

// List 10 rows from ThreatIntelligenceIndicator log imported from the
// IP - Actively Communicating C&C Server Risk List
ThreatIntelligenceIndicator
|where Description == "Recorded Future - IP - Actively Communicating C&C Server"
| take 10

//  List 10 rows from ThreatIntelligenceIndicator log imported from Recorded Future
ThreatIntelligenceIndicator
|where Description == "Recorded Future - IP - Actively Communicating C&C Server" and AdditionalInformation contains "Cobalt Strike"
| take 10
```

## "Errors" in RecordedFuture-IOC_Enrichment
If Recorded Future is missing data for a specific entity, when viewed within the Logic App "Previous Run" section, a error might be seen.

<details>
<summary> Example of "phantom error" </summary>

![alt text](Images/ioc_enrichment_error_not.png)
</details>
</br>

If the last box (Add Comment to incident (V3)) is green, then a comment has been created on the incident explaining what has happened.

If `http://` or `https://` is missing from URL entities, we will add `https://` to our URL Enrichment.


### Report issues/errors

When reporting issues or errors to Recorded Future on logic apps. Please include logic app version identifier that can be found in the `<Logic App> -> Development Tools -> Versions` section in the Azure portal.

![alt text](Images/LogicAppVersion.png)

# Known Issues

## Version 3.0
Microsoft Sentinel playbook upgrade experience can result in the following error: ```Cannot read properties of null (reading 'parameters')```
![](Images/2023-09-13-19-16-24.png)

A workaround is to reinstall and overwrite the playbooks from the template in Playbook Template tab and not using the upgrade wizard. Before overwriting an active playbook make note of the risk list downloaded, the description, cadence of downloading.
![](Images/2023-09-13-19-24-54.png)
