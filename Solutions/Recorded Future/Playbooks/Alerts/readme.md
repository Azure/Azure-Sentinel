# Recorded Future Alerts

More information about Recorded Future Intelligence Solution for Microsoft Sentinel can be found in the main [readme](../readme.md).

> [!IMPORTANT]
> ## Microsoft Defender Migration - Breaking Changes (v4.0)
>
> Starting with version 4.0, **direct incident creation via Logic Apps has been removed** from these playbooks. Incidents created via the Azure Sentinel connector do not appear in the unified Microsoft Defender portal.
>
> ### What Changed
> - The `create_incident` parameter is now **removed**
> - Alerts are stored only in custom log tables
> - **No incidents are created directly by these playbooks**
> - We provide Analytic Rules that will handle **incident creation**, see [Incident Creation](../readme.md#incident-creation)

## RecordedFuture-Alert-Importer
Type: **Alerting**\
Included in Recorded Future Intelligence Solution: **Yes**\
Requires **/recordedfuturev2** API keys as described in the [Connector authorization](../readme.md#connector-authorization) section. \
Connectors used: ***recordedfuturev2*** and ***azuremonitorlogs*** see [Connector authorization](../readme.md#connector-authorization) for guidance.

<a href="https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FRecorded%2520Future%2FPlaybooks%2FAlerts%2FRecordedFuture-Alert-Importer%2Fazuredeploy.json" target="_blank">![Deploy to Azure](https://aka.ms/deploytoazurebutton)</a>
<a href="https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FRecorded%2520Future%2FPlaybooks%2FAlerts%2FRecordedFuture-Alert-Importer%2Fazuredeploy.json" target="_blank">![Deploy to Azure Gov](https://aka.ms/deploytoazuregovernbutton)</a>

Retrieves Alerts and stores them in the **RecordedFutureClassicAlerts_V2_CL** custom log in the Log Analytic Workspace. More information on <a href="https://support.recordedfuture.com/hc/en-us/articles/115002151327-Setting-up-Event-Alerts" target="_blank">Alerts</a> (requires Recorded Future login)

> **Note:** The `create_incident` parameter is removed. Use Analytics Rules to create incidents from the `RecordedFutureClassicAlerts_V2_CL` table. See [Incident Creation](../readme.md#incident-creation) for more information.



## RecordedFuture-Playbook-Alert-Importer
Type: **Alerting**\
Included in Recorded Future Intelligence Solution: **Yes**\
Requires **/recordedfuturev2** API keys as described in the [Connector authorization](../readme.md#connector-authorization) section. \
Connectors used: ***recordedfuturev2*** see [Connector authorization](../readme.md#connector-authorization) for guidance.

<a href="https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FRecorded%2520Future%2FPlaybooks%2FAlerts%2FRecordedFuture-Playbook-Alert-Importer%2Fazuredeploy.json" target="_blank">![Deploy to Azure](https://aka.ms/deploytoazurebutton)</a>
<a href="https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FRecorded%2520Future%2FPlaybooks%2FAlerts%2FRecordedFuture-Playbook-Alert-Importer%2Fazuredeploy.json" target="_blank">![Deploy to Azure Gov](https://aka.ms/deploytoazuregovernbutton)</a>

Retrieves Playbook Alerts and stores them in the **RecordedFuturePlaybookAlerts_V2_CL** custom log in the Log Analytic Workspace. More information on <a href="https://support.recordedfuture.com/hc/en-us/articles/13152506878739-Playbook-Alerting-Rules" target="_blank">Playbook Alerts</a> (requires Recorded Future login)

> **Note:** The `create_incident` parameter is removed. Use Analytics Rules to create incidents from the `RecordedFuturePlaybookAlerts_V2_CL` table. See [Incident Creation](../readme.md#incident-creation) for more information.

> **Note:** Instead of using this Logic App, we recommend ingesting Playbook Alerts with the **Recorded Future (via Codeless Connector Framework)** data connector.
> <br/>It is cheaper (no Logic App runs) and polls more often (every 5 minutes instead of every hour).
> <br/>See [Recorded Future (via Codeless Connector Framework)](../readme.md#recorded-future-via-codeless-connector-framework) for more information.

### Limiting Playbook Alert categories
If you want to import only specific Playbook Alert categories, you can edit the `Search Playbook Alerts` step within the Logic App and specify `Categories`:

![Playbook Alert categories within Logic App](./pba_categories.png)

The currently supported Playbook Alert categories are:
- `code_repo_leakage`
- `domain_abuse`
- `identity_novel_exposures`
- `third_party_risk`
- `cyber_vulnerability`
- `dark_web`
- `malicious_sites`
- `socmed_impersonation`
