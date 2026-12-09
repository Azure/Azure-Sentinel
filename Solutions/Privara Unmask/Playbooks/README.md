# Privara Unmask playbooks

| Playbook | Trigger | What it does | Deploy |
|---|---|---|---|
| [Enrich incident with Privara Unmask](PrivaraUnmask-EnrichIncident/readme.md) | Microsoft Sentinel incident | Looks up every SHA-256 on the incident in your Privara Unmask account and adds the analysis (outcome, family, defanged C2 servers with liveness, link) as a comment; optional tag | [![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FPrivaraUnmask%2FPlaybooks%2FPrivaraUnmask-EnrichIncident%2Fazuredeploy.json) |
| [Import Privara Unmask C2 to Threat Intelligence](PrivaraUnmask-ImportC2ToThreatIntelligence/readme.md) | Every hour | Uploads the C2 servers (and sample hashes) of your finished analyses to Microsoft Sentinel threat intelligence as STIX 2.1 indicators | [![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FPrivaraUnmask%2FPlaybooks%2FPrivaraUnmask-ImportC2ToThreatIntelligence%2Fazuredeploy.json) |

Both playbooks read your Unmask API key (read scope) from Azure Key Vault with their managed
identity and only read from Privara Unmask: they never submit samples, so they never cause a charge.
Each readme lists the roles to assign after deployment.
