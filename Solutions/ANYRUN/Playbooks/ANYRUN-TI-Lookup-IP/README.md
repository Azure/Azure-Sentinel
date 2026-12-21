# ANY.RUN — TI Lookup IP

<img src="https://raw.githubusercontent.com/Azure/Azure-Sentinel/master/Logos/ANYRUN.svg" width="200"/>

## Summary

When a Microsoft Sentinel incident is created, this playbook:

- Extracts IP address entities from the incident.
- Filters the IPs and looks up only public IPv4 addresses in ANY.RUN Threat Intelligence using the ANY.RUN TI Lookup API.
- Adds a comment to the incident with the reputation, related information, and a link to the detailed report in ANY.RUN.

## Prerequisites

Shared prerequisites (Key Vault secret `ANYRUN-APIKey`, App Registration, API permissions, and role assignments) are described in the [solution README](../../README.md).

Additional requirements for this playbook:

- Microsoft Sentinel incidents must contain IP address entities.
- The playbook uses a Key Vault connection to retrieve the ANY.RUN API key. The secret must be named `ANYRUN-APIKey`.

## Deployment

Click below to deploy Azure Logic App

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FANYRUN%2FPlaybooks%2FANYRUN-TI-Lookup-IP%2Fazuredeploy.json)

Enter the parameters required for deploying the Logic App and click **Review + create**.

![logic_app_deployment](Images/til-ip-001.png)

Description of the required parameters:

| Parameter | Description |
| --- | --- |
| PlaybookName | Logic App name (default `ANYRUN-TI-Lookup-IP`). |
| Azure Tenant ID | Tenant ID for authentication in connections. |
| Azure Client ID | Client ID of the App Registration created for the solution. |
| Lookup Depth | Number of days to look back in ANY.RUN TI (default 180). |

## Post-deployment

### Authorize API connections

After deployment, open the Logic App and authorize the API connections created by the template:

- **Microsoft Sentinel**
- **Key Vault**

Edit each connection, sign in with an account that has the required permissions, and save.

## Playbook steps

1. The playbook is triggered when a Microsoft Sentinel incident is created.
2. It retrieves IP address entities from the incident.
3. It obtains the ANY.RUN API key from Key Vault.
4. For each IP it applies a filter that keeps only public IPv4 addresses.
5. For each filtered IP it sends an HTTP request to the ANY.RUN TI Lookup API.
6. It adds a comment to the incident containing the reputation and a link to the detailed report.

## Logic App configuration (Optional)

You can adjust the **Lookup Depth** parameter in the Logic App designer or during deployment to change how far back the TI search looks.

> Note:
> You can learn more about the capabilities of ANY.RUN TI Lookup by reviewing our [API documentation](https://any.run/api-documentation/).

The main setup and customization of the Logic App is available through the graphical editor (**Development tools** > **Logic app designer**) or the code editor (**Development tools** > **Logic app code view**).
