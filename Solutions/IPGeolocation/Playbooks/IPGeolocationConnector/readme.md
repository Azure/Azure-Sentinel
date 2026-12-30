# IPGeolocation.io custom connector

## Summary

Deploys the IPGeolocation.io Logic Apps custom connector that the IPGeolocation.io playbooks use. Deploy it once per resource group, before the playbooks.

## Prerequisites

1. An IPGeolocation.io API key. Sign up at https://app.ipgeolocation.io.

## Quick Deployment

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FIPGeolocation%2FPlaybooks%2FIPGeolocationConnector%2Fazuredeploy.json)

Deploy into the resource group of the Log Analytics workspace that Microsoft Sentinel uses.

## Parameters

| Parameter | Default | Description |
|---|---|---|
| CustomConnectorName | `IPGeolocationConnector` | Name of the custom connector. |

## Post-deployment

1. None.

## Usage and Triggering

The custom connector has no trigger and does nothing on its own. It gives the IPGeolocation.io playbooks these actions, which you can also use in your own Logic Apps:

| Action | What it returns |
|---|---|
| Get IP geolocation | Location, network (ASN), company and time zone of one IP address, plus security data and the abuse contact when requested |
| Get IP geolocation in bulk | The same for a list of IP addresses (paid plans) |
| Get IP threat score with VPN and proxy detection | Threat score and VPN, proxy, residential proxy, Tor, relay, bot and known attacker flags of one IP address |
| Get IP threat score with VPN and proxy detection in bulk | The same for a list of IP addresses (paid plans) |
| Get ASN details by number or IP address | Details of an autonomous system |
| Get IP abuse contact | The abuse contact of an IP address |

The API key is not stored in the connector. Each playbook asks for it when you deploy it and keeps it in its own API connection.

## Screenshots

The connector's 'Get IP geolocation in bulk' action in a test run of the incident playbook (step 'Look up IP addresses'): the IP addresses sent, the additional data requested, and status 200.

![Connector action in a playbook run](./images/IPGeolocationConnector-Action.png)

## Troubleshooting

- **A playbook deployment fails because the connector is missing.** Deploy this template first, in the same resource group, and keep the same connector name (CustomConnectorName, default IPGeolocationConnector) in the playbook templates.
- **An action returns 401.** The API key in the playbook's API connection is wrong or was rotated. Open the playbook's API connection and enter the current key.
- **A bulk action returns an error on the free plan.** Bulk lookups need a paid plan.
