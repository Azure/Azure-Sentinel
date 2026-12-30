# IPGeolocation.io incident enrichment

## Summary

Runs when an incident is created. Looks up the incident's IP addresses in IPGeolocation.io and adds a comment with each address's location, network, company, threat score and anonymizer details (VPN and proxy providers, residential proxy, Tor, relay). Adds tags such as 'IPGeolocation: VPN' and 'IPGeolocation: Known attacker', and can raise the incident severity to High for known attackers and high-risk IP addresses.

## Prerequisites

1. An IPGeolocation.io API key on a paid plan: the playbook uses bulk lookups. Each IP address uses 1 API credit, plus 2 for security data and 1 for the abuse contact (4 with both).
2. Deploy the IPGeolocation.io custom connector (IPGeolocationConnector template) in the same resource group first.
3. Deploy into the resource group of the Log Analytics workspace that Microsoft Sentinel uses, with an account that can create role assignments.
4. Before deploying, give Microsoft Sentinel permission to run playbooks in this resource group: in the Defender portal go to Settings > Microsoft Sentinel, select the workspace, open Playbook permissions, select Configure permissions, tick this resource group and select Apply (this gives Microsoft Sentinel's service account the Microsoft Sentinel Automation Contributor role there; it needs Owner or User Access Administrator on the resource group). The template creates an automation rule, and without this permission the deployment fails with 'Missing required permissions for Microsoft Sentinel on the playbook resource'.

## Quick Deployment

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FIPGeolocation%2FPlaybooks%2FIPGeolocation-EnrichIncident%2Fazuredeploy.json)

Deploy into the resource group of the Log Analytics workspace that Microsoft Sentinel uses.

## Parameters

| Parameter | Default | Description |
|---|---|---|
| PlaybookName | `IPGeolocation-EnrichIncident` | Name of the Logic App. |
| WorkspaceName | (required) | Name of the Log Analytics workspace that Microsoft Sentinel uses. It must be in this resource group. |
| CustomConnectorName | `IPGeolocationConnector` | Name of the IPGeolocation.io custom connector, deployed in this resource group from the IPGeolocationConnector template. |
| APIKey | (required) | Your IPGeolocation.io API key, on a paid plan: the playbook uses bulk lookups. |
| IncludeSecurityData | `true` | Add VPN, proxy, residential proxy, Tor, relay, bot and threat score data. Adds 2 API credits per IP address. |
| IncludeAbuseContact | `true` | Add the abuse contact (email) of each IP address. Uses 1 more API credit per IP address. |
| AutomationRuleOrder | `100` | Order of the automation rule that runs this playbook. It is created switched off. |
| MaxIPsPerIncident | `20` | Maximum number of IP addresses to look up per incident. |
| HighRiskThreatScore | `80` | Threat score (0 to 100) at or above which an IP address is tagged as high risk. |
| RaiseSeverityToHigh | `false` | Raise the incident severity to High when an IP address is a known attacker or has a threat score at or above HighRiskThreatScore. |

## Post-deployment

1. The template gives the playbook's managed identity the Microsoft Sentinel Responder role on the workspace, so it can comment on and tag incidents.
2. The template also creates the automation rule 'IPGeolocation.io - Enrich new incidents', switched off. Turn it on in Microsoft Sentinel automation to enrich every new incident, or add conditions to it first (for example only some analytics rules).

## Usage and Triggering

The playbook uses the Microsoft Sentinel incident trigger. It runs in two ways:

- **Automatically:** turn on the automation rule 'IPGeolocation.io - Enrich new incidents' that the template creates. It is created switched off. Add conditions to it first if only some analytics rules should be enriched.
- **By hand:** open an incident, select **Run playbook**, and select IPGeolocation-EnrichIncident.

On each run, the playbook takes the incident's IP entities, removes empty and duplicate addresses, and looks up to MaxIPsPerIncident (20 by default) in one bulk request. An incident without IP entities ends the run without a comment or tags.

## What the Output Looks Like

One comment on the incident, titled 'IPGeolocation.io context for the IP addresses in this incident', with a table that has one row per IP address and these columns:

| Column | Example content |
|---|---|
| IP address | The address |
| Location | City and country |
| Network | AS number and its organization |
| Company | The company behind the address |
| Threat score | 0 (clean) to 100 (high risk) |
| Anonymizer | Tor, VPN with provider names, residential proxy or proxy with providers, relay |
| Other signals | Known attacker, malicious bot type, spam, cloud or hosting provider, corporate gateway |
| Abuse contact | Abuse email addresses |

The playbook also adds tags for what it found: IPGeolocation: Tor, IPGeolocation: VPN, IPGeolocation: Residential proxy, IPGeolocation: Proxy, IPGeolocation: Relay, IPGeolocation: Known attacker, and IPGeolocation: High-risk IP (threat score at or above HighRiskThreatScore, 80 by default). With RaiseSeverityToHigh set to true, it also raises the incident severity to High when an address is a known attacker or high-risk.

## Screenshots

A run on a test incident whose IP entity is a known attacker from the IPGeolocation.io feed. Every step succeeded; RaiseSeverityToHigh was false, so only the tags were updated.

![Playbook run with every step succeeded](./images/IPGeolocation-EnrichIncident-Run.png)

The tags and the comment the run added to that incident.

![Comment and tags added to the incident](./images/IPGeolocation-EnrichIncident-Comment.png)

## Troubleshooting

- **The playbook does not start on new incidents.** Turn on the automation rule 'IPGeolocation.io - Enrich new incidents', and check that its conditions match the incidents. Check that Microsoft Sentinel has playbook permissions on this resource group (see Prerequisites).
- **The deployment fails with 'Missing required permissions for Microsoft Sentinel on the playbook resource'.** Give Microsoft Sentinel playbook permissions on the resource group first, then deploy again.
- **The run fails at 'Look up IP addresses' with 401.** The API key is wrong or was rotated. Open the playbook's IPGeolocation.io API connection and enter the current key.
- **The run fails at 'Look up IP addresses' with 429.** The API usage limit was reached, for example on a paid plan with surcharge usage turned off. Check your plan's usage. Bulk lookups also need a paid plan.
- **The run fails at 'Add comment to incident' or when adding tags with 403.** The playbook's managed identity has no Microsoft Sentinel Responder role on the workspace yet. The template assigns it; a new role assignment can take a few minutes, and the deploying account must be able to create role assignments.
- **The run succeeds but nothing is added.** The incident has no IP entities. Check the analytics rule's entity mapping.
- **To see where a run stopped,** open the Logic App, select **Run history**, and open the run. Each step shows its input, output and error.
