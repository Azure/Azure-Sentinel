![DomainTools](images/logo.png)<br>
## DomainTools ASIM DNS Playbook
## Table of Contents

1. [Overview](#overview)
2. [Deploy DomainTools-ASIM-DNS-Playbook](#deployplaybook)
3. [Authentication](#authentication)
4. [Prerequisites](#prerequisites)
5. [Deployment](#deployment)
6. [Post Deployment Steps](#postdeployment)


<a name="overview">

## Overview
This playbook uses the DomainTools Iris Enrich API. It is able to get domain infrastructure information for a domain or set of domains associated with an alert. If your account is provisioned for Iris Enrich, use the Iris Enrich endpoint to return Whois, mailserver, DNS, SSL and related indicators from Iris Enrich for a given domain or set of domains. The enrichment data is saved in the custom table for further analysis.

Visit https://www.domaintools.com/integrations to request a Api key.

When a new Azure Sentinel Incident is created, and this playbook is triggered, it performs these actions:

- It fetches all the DNS entities in the Incident.
- Iterates through the DNS entities and fetches the results from Iris Enrich for each entity.
- All the details from DomainTools Iris Enrich will be saved in the custom table.


![Incident Comments](images/custom_table.png)

<a name="deployplaybook">

## Links to deploy the DomainTools Iris Enrich Domain Playbook

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FDomainTools%2FPlaybooks%2FDomainTools-ASIM-DNS-Playbook%2Fazuredeploy.json) [![Deploy to Azure](https://aka.ms/deploytoazuregovbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FDomainTools%2FPlaybooks%2FDomainTools-ASIM-DNS-Playbook%2Fazuredeploy.json)

<a name="authentication">

## Authentication
Authentication methods this connector supports:
 - [API Key authentication](https://www.domaintools.com/integrations)

<a name="prerequisites">

## Prerequisites
- A DomainTools API Key provisioned for Iris Enrich
- DomainTools Function App should be deployed

<a name="deployment">

### Deployment instructions
- Deploy the playbooks by clicking on "Deploy to Azure" button. This will take you to deploying an ARM Template wizard.
- Fill in the required parameters for deploying the playbook.
  ![deployment](images/deployment.png)
- Click "Review + create". Once the validation is successful, click on "Create".


<a name="postdeployment">

### Post-Deployment instructions
The playbook saves the Iris Enrich results through the DomainTools Function App, which writes them to the `DomainToolsDomainEnrichment_CL` table with the Azure Monitor Logs Ingestion API and its managed identity. No workspace ID or workspace key is needed in the playbook.
- Deploy (or redeploy) the DomainTools Function App with the **SentinelWorkspaceResourceID** parameter set to your Microsoft Sentinel workspace. This creates the table, a data collection rule, and the role the Function App needs to write to it. See the Function App readme.
- If you set "Workspace ID" and "Workspace Key" parameters in an earlier version of this playbook, you can remove them. The Function App ignores them.
- Give the playbook's managed identity the **Microsoft Sentinel Responder** role on the Microsoft Sentinel workspace (Logic App → Identity → Azure role assignments), so it can read the alert's entities.
- Allow Microsoft Sentinel to run playbooks from the playbook's resource group: Microsoft Sentinel → Settings → Settings → **Playbook permissions** → Configure permissions → select the resource group → Apply. Without it, automation rules can't trigger the playbook.
- As a best practice, we have used the Sentinel connection in Logic Apps that use "ManagedSecurityIdentity" permissions. Please refer to [this document](https://techcommunity.microsoft.com/t5/microsoft-sentinel-blog/what-s-new-managed-identity-for-azure-sentinel-logic-apps/ba-p/2068204) and provide permissions to the Logic App accordingly.
#### b. Configurations in Sentinel:
- In Azure Sentinel, analytical rules should be configured to trigger an alert with newly found Domain indicators.
- Configure the automation rules to trigger the playbook.

#### c. Enable the playbook:
- The playbook is deployed **disabled**. Enable it (Logic App → Overview → **Enable**) after the steps above are done and the credentials and permissions are in place, then run a test alert and check the run history and the `DomainToolsDomainEnrichment_CL` table.
