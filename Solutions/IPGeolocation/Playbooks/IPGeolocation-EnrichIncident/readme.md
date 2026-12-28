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

## Post-deployment

1. The template gives the playbook's managed identity the Microsoft Sentinel Responder role on the workspace, so it can comment on and tag incidents.
2. The template also creates the automation rule 'IPGeolocation.io - Enrich new incidents', switched off. Turn it on in Microsoft Sentinel automation to enrich every new incident, or add conditions to it first (for example only some analytics rules).

## Screenshots

Screenshots are added after the end-to-end test in a Microsoft Sentinel workspace.
