# TAJ APPS Android C2 Feed playbooks

| Playbook | Trigger | What it does | Deploy |
|---|---|---|---|
| [Enrich incident with the TAJ APPS Android C2 Feed](TajAppsAndroidC2-EnrichIncident/readme.md) | Microsoft Sentinel incident | Looks up every IP address, domain, URL and file hash entity of the incident in the feed and adds a comment with each match (defanged indicator, type: C2, delivery site or payload, live or historical, family, confidence, first seen, valid until, sample SHA-256, TLP, brands and countries) and the campaign chain (delivery site, payload, C2s, sister sites); tags the incident when a live indicator is found; optional Microsoft Defender for Endpoint step for C2s and delivery sites, off by default | [![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FTAJ%2520APPS%2520Android%2520C2%2520Feed%2FPlaybooks%2FTajAppsAndroidC2-EnrichIncident%2Fazuredeploy.json) |

The playbook reads your feed API key from Azure Key Vault with its managed identity. It only reads
from the feed; the optional Defender step writes only to your own Defender for Endpoint tenant.
