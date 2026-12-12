# DomainTools API Function App Connector

This Function App Connector is to connect DomainTools API.

### Authentication methods supported by this connector

* Custom Authentication (HMAC)

### Prerequisites For DomainTools Function App Connector

* DomainTools API Username
* DomainTools API Key 
* Visit https://www.domaintools.com/integrations to request a Api key.

## Actions supported by DomainTools Function App Connector

| **Component** | **Description** |
| --------- | -------------- |
| **InvestigateDomain** | Domain (e.g. name.tld) to be investigated or comma-separated list of domains; iris-investigate API. |
| **EnrichDomain** | Domain (e.g. name.tld) to be investigated or comma-separated list of domains; iris-enrich API. |
| **ClassicReverseIP** | List of domains that share the same IP address (Internet host). |
| **DomainProfile** |Basic registrant, server, and registration data for a domain name, plus preview data for other products. |
| **DomainRiskScore** | Provides risk scores and threat predictions based on DomainTools Proximity and Threat Profile algorithms. |
| **DomainSearch** | Searches active and deleted domain names that match a query string. |
| **Evidence** | Provides evidence reasons of the the risk score, such as 'blocklist', 'dns', 'realtime', 'registrant', or 'zerolist'. |
| **HostingHistory** | Provides the registrar, IP and name server history for a domain name. |
| **ParsedWhois** | Parsed results for Whois records for domain names and IP addresses. |
| **PivotByMXIP** | IP address of the mail server to be investigated. |
| **PivotByNameserverIPAddress** | IP address of the name server to be investigated. |
| **PivotByRegistrantName** | Substring search on the Whois registrant field to be investigated. |
| **PivotByRegistrantOrg** | Substring search on the Whois registrant org field to be investigated. |
| **PivotBySSLHash** | SSL certificate SHA-1 hash to be investigated. |
| **PivotMXHost** | Fully-qualified host name of the mail server (mx.domaintools.net) to be investigated. |
| **PivotNameServerHost** |Fully-qualified host name of the name server (ns1.domaintools.net) to be investigated. |
| **PivotSSLEmail** | Email address from the SSL certificate to be investigated. |
| **ReturnDomainsFromSearchHash** | Encoded search from the Iris UI. |
| **ReturnTaggedWithAll** | Comma-separated list of tags. Only returns domains tagged with the full list of tags. |
| **ReturnTaggedWithAny** | Comma-separated list of Iris Investigate tags. Returns domains tagged with any of the tags in a list. |
| **ReverseEmail** | Email address from the most recently available Whois record, DNS SOA record or SSL certificate. |
| **ReverseEmailDomain** | Only the domain portion of a Whois or DNS SOA email address. |
| **ReverseIP** | IPv4 address the registered domain was last known to point to during an active DNS check. |
| **ReverseIPHost-Domains** | List of domains that share the same network host. |
| **ReverseIPWhois** | Provides a list of IP network ranges with Whois records that match a specific query. |
| **ReverseNameServer** | List of domains that share the same primary name server. |
| **ReverseWhois** | Provides a list of domain names with Whois records that match a specific query. |
| **WhoisHistory** | Retrieve historical Whois records of a given domain name. |
| **WhoisLookup** | Whois records for domain names and IP addresses. |



### Deployment Instructions

1. To deploy Custom Connector, click the Deploy to Azure button. This will launch the ARM Template deployment wizard.
2. Fill in the required parameters:
    - DomainTools Username 
    - DomainTools API Key
3. Optional: **SentinelWorkspaceResourceID**, needed only for the DomainTools ASIM DNS playbook. See "Saving Iris Enrich results to Microsoft Sentinel" below.

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FDomainTools%2FPlaybooks%2FCustomConnector%2FDomainTools_FunctionAppConnector%2Fazuredeploy.json) [![Deploy to Azure](https://aka.ms/deploytoazuregovbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FDomainTools%2FPlaybooks%2FCustomConnector%2FDomainTools_FunctionAppConnector%2Fazuredeploy.json)

### Saving Iris Enrich results to Microsoft Sentinel

The DomainTools ASIM DNS playbook calls **EnrichDomain** with `asim: true`. The Function App then writes the Iris Enrich results to the `DomainToolsDomainEnrichment_CL` table, which the `DomainToolsDNSActivity` parser reads. It uses the Azure Monitor **Logs Ingestion API** with the Function App's managed identity. The workspace shared key and the retired HTTP Data Collector API are no longer used.

When **SentinelWorkspaceResourceID** is set (the workspace's Resource ID from Log Analytics workspace > Properties), the deployment creates:
- the `DomainToolsDomainEnrichment_CL` table, with the same column names as before (`Domain_s`, `Risk_Score_d`, ...), so existing queries keep working;
- a data collection endpoint and a data collection rule in the workspace's region;
- a **Monitoring Metrics Publisher** role assignment for the Function App's managed identity on the data collection rule. The user who deploys the template needs permission to assign roles (for example Owner or User Access Administrator);
- the app settings `DCR_ENDPOINT`, `DCR_IMMUTABLE_ID` and `DCR_STREAM_NAME`.

#### Permissions

To deploy the Function App with **SentinelWorkspaceResourceID** set, the deploying user (or service principal) needs:
- **Contributor** on the resource group of the Function App (Function App, storage, Application Insights, data collection endpoint and rule);
- **Contributor** or **Log Analytics Contributor** on the Microsoft Sentinel workspace, to create the `DomainToolsDomainEnrichment_CL` table (the workspace can be in another resource group);
- **Owner** or **User Access Administrator** on the Function App's resource group, to assign the **Monitoring Metrics Publisher** role to the Function App's managed identity. A User Access Administrator assignment can be limited with a condition to this role.

To save results, the Function App's managed identity only needs **Monitoring Metrics Publisher** on the data collection rule; the template assigns it. No workspace key is used.

**Upgrading from an earlier version.** If `DomainToolsDomainEnrichment_CL` was already created by an earlier version of the Function App, it is a classic custom table. Migrate it to a data collection rule-based table before you redeploy, so the existing data stays in the same table:

```
az rest --method post --url "https://management.azure.com/<SentinelWorkspaceResourceID>/tables/DomainToolsDomainEnrichment_CL/migrate?api-version=2021-12-01-preview"
```

Then redeploy the Function App with **SentinelWorkspaceResourceID** set. Until then, EnrichDomain calls with `asim: true` return an error ("Invalid Settings. Configuration is missing."), because the data collection rule settings are missing. Role assignments can take a few minutes to apply after deployment.

### Function App Settings (DomainTools Username, DomainTools API Key) Update Instruction
1. Select the Function App.
2. Click on the Configuration blade under Settings.
3. Select the Application settings tab.
4. Click on the Edit for a setting.
5. Update the Values.
6. Click Ok to save.