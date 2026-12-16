# Enrich incident with Privara Unmask

Adds the Privara Unmask analysis of every SHA-256 file hash on a Microsoft Sentinel incident as an
incident comment, and optionally tags the incident when a command-and-control (C2) server was found.

![Incident comment added by the playbook](images/incident-comment-light.png)

![The playbook in the Logic Apps designer](images/designer-light.png)


## What it does

When an incident is created (or when you run the playbook by hand on an incident), the playbook:

1. Reads the incident's file hash entities and keeps the SHA-256 ones (up to 10 per run).
   An incident without a SHA-256 file hash is left unchanged.
2. Reads your Unmask API key from Azure Key Vault with its managed identity.
3. Looks each hash up in **your** Privara Unmask account with `GET /jobs?sha256=`. The lookup is
   free and never submits anything, so the playbook never causes a charge.
4. Adds one comment per hash:
   - **Analysed**: the outcome (live C2, dead C2, no C2 found), the malware family and its confidence,
     the file and package name, when the analysis finished and on which Android version, a table of
     the recovered C2 servers (defanged) with their liveness check, confidence, where each was found
     and whether abuse.ch already lists it, how many candidates the verifier rejected, and a link to the
     analysis on tajapps.com.
   - **In progress**: says so, with the usual duration, so you can run the playbook again later.
   - **Not analysed yet**: says so, with a link to the dashboard to submit the file.
   - **Lookup failed**: says why (invalid or revoked key, missing read scope, rate limit, other error).
5. When `AddIncidentTag` is true and a C2 was found (live or dead), adds the tag
   `Privara Unmask: C2 found` (configurable) to the incident.

C2 values in the comment are always defanged (`hxxp://203.0.113[.]7/gate.php`).

## Prerequisites

- A Privara Unmask account and an Unmask API key with the **read** scope, created at
  <https://app.tajapps.com/dashboard/unmask/api>. Signup and free trial: <https://tajapps.com/unmask/>.
- An Azure Key Vault that uses the Azure RBAC permission model, with the key stored as a secret
  (default name `PrivaraUnmaskApiKey`). Store the key itself (`pvu_...`), without `Bearer`.
  For example, in Azure Cloud Shell (you are prompted for the value, so it is not saved in your shell history):

  ```shell
  read -rs UNMASK_KEY && az keyvault secret set --vault-name <your-vault> --name PrivaraUnmaskApiKey --value "$UNMASK_KEY" --output none; unset UNMASK_KEY
  ```

## Deploy

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FPrivara%2520Unmask%2FPlaybooks%2FPrivaraUnmask-EnrichIncident%2Fazuredeploy.json)
[![Deploy to Azure Gov](https://aka.ms/deploytoazuregovbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FPrivara%2520Unmask%2FPlaybooks%2FPrivaraUnmask-EnrichIncident%2Fazuredeploy.json)

Or install the **Privara Unmask** solution from the Microsoft Sentinel Content hub and create the
playbook from its template.

| Parameter | Description |
|---|---|
| `PlaybookName` | Name of the Logic App. Default `PrivaraUnmask-EnrichIncident`. |
| `KeyVaultName` | Key Vault that holds the Unmask API key. Required. |
| `KeyVaultSecretName` | Secret name. Default `PrivaraUnmaskApiKey`. |
| `UnmaskApiBaseUrl` | Default `https://unmask-api.tajapps.com/api/unmask/v1`. Change only if support tells you to. |
| `AddIncidentTag` | Tag the incident when a C2 was found. Default `true`. |
| `IncidentTag` | Tag text. Default `Privara Unmask: C2 found`. |

## After deployment

1. **Key Vault**: on the Key Vault, open **Access control (IAM)** > **Add role assignment**, choose
   **Key Vault Secrets User**, then **Managed identity** > **Logic app** > this playbook. If the vault uses access policies instead of Azure RBAC, add an access policy for the same managed identity with the secret permission **Get**.
2. **Microsoft Sentinel**: on the resource group of the Microsoft Sentinel workspace, give the same
   managed identity the **Microsoft Sentinel Responder** role (read entities, add comments and tags).
3. **Automation rule**: in Microsoft Sentinel, **Automation** > **Create** > **Automation rule**,
   trigger **When incident is created**, action **Run playbook** > this playbook. If the playbook is not
   listed, select **Manage playbook permissions** and grant Microsoft Sentinel access to the playbook's
   resource group. To try it first, open an incident that has a SHA-256 file hash entity and select
   **Run playbook**.


The API key never appears in run history: the Key Vault action hides its inputs and outputs, and the
HTTP action hides its inputs.


## Support

TAJ APPS, support@tajapps.com, <https://tajapps.com/unmask/>. API documentation:
<https://tajapps.com/unmask/api/>.
