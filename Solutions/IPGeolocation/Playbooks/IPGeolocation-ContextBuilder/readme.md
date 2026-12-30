# IPGeolocation.io context builder

## Summary

Runs every 15 minutes, finds new public IP addresses in your Microsoft Entra ID sign-in and audit logs, Office 365 and Azure activity and alert entities, looks them up in IPGeolocation.io in bulk, and writes the location, network, company and security context to the IPGeolocationContext_CL table. Each IP address is looked up again after 7 days. The IPGeolocation_Context function, the new network and company hunting query and the workbook's playbook panels read this table.

## Prerequisites

1. An IPGeolocation.io API key on a paid plan: the playbook uses bulk lookups.
2. Deploy the IPGeolocation.io custom connector (IPGeolocationConnector template) in the same resource group first.
3. Deploy into the resource group of the Log Analytics workspace that Microsoft Sentinel uses.
4. The deploying account must be able to create tables, data collection endpoints and rules, and role assignments (for example Owner, or Contributor plus User Access Administrator).

## Quick Deployment

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FIPGeolocation%2FPlaybooks%2FIPGeolocation-ContextBuilder%2Fazuredeploy.json)

Deploy into the resource group of the Log Analytics workspace that Microsoft Sentinel uses.

## Parameters

| Parameter | Default | Description |
|---|---|---|
| PlaybookName | `IPGeolocation-ContextBuilder` | Name of the Logic App. |
| WorkspaceName | (required) | Name of the Log Analytics workspace that Microsoft Sentinel uses. It must be in this resource group. |
| CustomConnectorName | `IPGeolocationConnector` | Name of the IPGeolocation.io custom connector, deployed in this resource group from the IPGeolocationConnector template. |
| APIKey | (required) | Your IPGeolocation.io API key, on a paid plan: the playbook uses bulk lookups. |
| IncludeSecurityData | `true` | Add VPN, proxy, residential proxy, Tor, relay, bot and threat score data. Each lookup then uses 3 API credits instead of 1. The anonymizer columns of the IPGeolocation_Context function need it. |
| RecurrenceMinutes | `15` | How often the playbook runs, in minutes. |
| LookbackHours | `2` | How far back each run looks for IP addresses, in hours. |
| ReenrichAfterDays | `7` | Days after which an IP address that is still in use is looked up again. Keep it under 14, because the IPGeolocation_Context function reads 14 days of data. |
| DailyIPLimit | `5000` | Maximum number of IP addresses to look up per day (UTC). With security data, each lookup uses 3 API credits. |
| IPsPerRequest | `200` | IP addresses per bulk API request and per Logs Ingestion API call. Keep the default unless ingestion fails because a request is over 1 MB. |
| IncludeNetworkLogs | `false` | Also enrich source IP addresses from CommonSecurityLog (firewalls and other CEF sources). This can use many API credits. |
| DataCollectionEndpointName | `dce-ipgeolocation` | Name of the data collection endpoint to create. |
| DataCollectionRuleName | `dcr-ipgeolocation-ipcontext` | Name of the data collection rule to create. |

## Post-deployment

1. The template creates the IPGeolocationContext_CL table, a data collection endpoint and rule, and gives the playbook's managed identity Log Analytics Reader on the workspace and Monitoring Metrics Publisher on the data collection rule. Role assignments can take a few minutes to apply, so the first runs might fail.
2. Check the playbook's run history after 30 minutes, then query the table: IPGeolocation_Context() | take 10

## Usage and Triggering

The playbook runs on a schedule (Recurrence trigger, every RecurrenceMinutes, 15 by default). The template deploys it switched on. Each run:

1. Collects the public IP addresses seen in the last LookbackHours (2 by default) in Microsoft Entra ID sign-in and audit logs, Office 365 and Azure activity, and alert entities (and CommonSecurityLog when IncludeNetworkLogs is true).
2. Skips private and reserved addresses, addresses looked up in the last ReenrichAfterDays (7 by default), and anything over the DailyIPLimit (5,000 by default).
3. Writes one test record to check that it can write to the table. If that fails, the run stops before any lookup, so no API credits are spent.
4. Looks the addresses up in batches of IPsPerRequest (200 by default) and writes the results. If a batch fails, the remaining batches are skipped and the run is marked failed.

To stop the playbook, disable the Logic App. To change how often it runs or how much it looks up, change the parameters and deploy again.

## What the Output Looks Like

Rows in the IPGeolocationContext_CL table, one per IP address and lookup, with the location, network, company and security data. Query them through the IPGeolocation_Context function:

```kusto
IPGeolocation_Context()
| take 10
```

The workbook's playbook panels show the lookups per day and an estimate of the API credits used. New rows can take a few minutes to appear after a run.

## Screenshots

A row the playbook wrote in a test workspace, read with IPGeolocation_Context() and shown one field per line (| evaluate narrow()).

![Context row read with IPGeolocation_Context](./images/IPGeolocation-ContextBuilder-Result.png)

## Troubleshooting

- **The first runs fail with 'Forbidden' on 'Get IP addresses to enrich'.** The playbook's Log Analytics Reader role is not active yet. New role assignments can take a few minutes; later runs succeed.
- **Runs stop at 'Stop if writing fails'.** The test record could not be written: the data collection endpoint or rule is missing, or the Monitoring Metrics Publisher role on the rule is not active yet. Wait a few minutes after deploying; if it keeps failing, deploy the template again with an account that can create role assignments.
- **A run fails at 'Look up IP addresses' with 401 or 429.** 401: the API key is wrong or was rotated; open the playbook's IPGeolocation.io API connection and enter the current key. 429: the API usage limit was reached, for example with surcharge usage turned off on your paid plan. Bulk lookups also need a paid plan.
- **Runs succeed but the table stays empty.** There were no new public IP addresses in the look-back window, they were all looked up in the last ReenrichAfterDays, or the DailyIPLimit was reached. Open a run and check the output of 'Get IP addresses to enrich'.
- **To see where a run stopped,** open the Logic App, select **Run history**, and open the run. Each step shows its input, output and error.
