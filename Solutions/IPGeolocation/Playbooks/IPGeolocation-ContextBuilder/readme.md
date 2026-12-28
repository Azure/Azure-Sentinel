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

## Post-deployment

1. The template creates the IPGeolocationContext_CL table, a data collection endpoint and rule, and gives the playbook's managed identity Log Analytics Reader on the workspace and Monitoring Metrics Publisher on the data collection rule. Role assignments can take a few minutes to apply, so the first runs might fail.
2. Check the playbook's run history after 30 minutes, then query the table: IPGeolocation_Context() | take 10

## Screenshots

Screenshots are added after the end-to-end test in a Microsoft Sentinel workspace.
