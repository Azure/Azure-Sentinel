# Malanta setup template

One form that configures Malanta for Microsoft Sentinel. Run it right after installing **Malanta** from Microsoft Sentinel Content hub: **Install with dependencies** also adds Microsoft's **Threat Intelligence (NEW)** solution, which shows the TAXII connector under Data connectors. Every field has a default except the workspace (picked from a list) and the API key.

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FMalanta%2520Pre-Attack%2520Intelligence%2520%2526%2520Prevention%2FSetup%2Fazuredeploy.json/createUIDefinitionUri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FMalanta%2520Pre-Attack%2520Intelligence%2520%2526%2520Prevention%2FSetup%2FcreateUiDefinition.json)

Choose the **resource group of your Microsoft Sentinel workspace**: the Key Vault and the playbooks are created there.

## What it does

| Part | What is created or changed |
|---|---|
| API key | Stored once, as a Key Vault secret (`malanta-api-key`) in a new vault (`kv-malanta-<unique>`, Azure RBAC, soft delete, purge protection) or in an existing vault of the resource group |
| Feed | Malanta's TAXII server added to Microsoft Sentinel's **Threat Intelligence - TAXII** connector: API root `https://app.malanta.ai/feeds/taxii2/default/`, collection `pre-attack-indicators`, the API key as the password, the polling frequency you choose (once a day recommended, see below), and how far back the first poll reaches |
| Playbooks | Malanta-EnrichIncident, Malanta-EnrichIndicator and Malanta-PreventiveResponse-MDE (Recommend and dry run by default), each with its managed identity and role assignments |
| Analytics rules | The solution's rules, created from their templates and enabled. The feed health rule starts 3 hours after the deployment, so it doesn't report a missing feed before the connector's first poll |
| Workbook | Malanta Pre-Attack Intelligence & Prevention, saved to the workspace's workbooks (My workbooks) |
| Automation rules | Run Malanta-EnrichIncident and the response playbook on new Malanta incidents, and the response playbook when an analyst adds the `Malanta-ApproveBlock` or `Malanta-RollbackBlock` tag |
| Playbook permission | What the Defender portal's **Playbook permissions** grant, on the resource group: Microsoft Sentinel Automation Contributor for Microsoft Sentinel's service principal (**Azure Security Insights**), so automation rules can run the playbooks; and Logic App Contributor and Website Contributor for **UnifiedActions**, the Microsoft app that runs playbooks from the Defender portal (without it, the portal marks the playbooks **Missing permissions**). The form finds both service principals in Microsoft Entra ID for you (keep **Select existing** and leave their unused password boxes empty). If Azure Security Insights is no longer selected, the form asks for its object ID instead; if UnifiedActions isn't found, its part is skipped (see "After deployment") |

Every part can be turned off in the form. Automation rules are created only when the analytics rules are, and when Microsoft Sentinel has, or is given, permission to run playbooks in the resource group.

## Before you deploy: polling and volume

The form's **Polling frequency** defaults to **Once a day**; keep it. In our testing, Microsoft Sentinel's TAXII connector re-read everything since its start date on every poll of Malanta's feed instead of moving forward (see the solution README, "Known limitations"). Polling once a day keeps that to one re-read a day. Malanta publishes once a day, so a daily poll still picks up every publication, at most a day later than an hourly poll would.

## Permissions

- **Owner** of the resource group, or **Contributor** plus **User Access Administrator**: the template creates role assignments.
- **Microsoft Sentinel Contributor** on the workspace (included in Owner).
- **Read access to service principals in Microsoft Entra ID**, so the form can find Microsoft Sentinel's and UnifiedActions: member users have it by default.

## After deployment

- **Preventive response playbook:** it also needs the Defender for Endpoint `Ti.ReadWrite.All` permission, a Microsoft Entra app role assignment that a deployment from the portal can't make. An Application Administrator, Cloud Application Administrator or Privileged Role Administrator (Microsoft Entra roles; a Global Administrator also can) runs, once, in Cloud Shell (PowerShell):

  ```powershell
  Invoke-WebRequest -OutFile Grant-MdePermission.ps1 -Uri "https://raw.githubusercontent.com/Azure/Azure-Sentinel/master/Solutions/Malanta%20Pre-Attack%20Intelligence%20%26%20Prevention/Playbooks/Malanta-PreventiveResponse-MDE/Grant-MdePermission.ps1"
  ./Grant-MdePermission.ps1 -ResourceGroupName <resource group>
  ```

  The deployment outputs repeat these commands with your resource group. `-WhatIf` shows what the script would do.
- **"Missing permissions" on the playbooks** (Defender portal, Microsoft Sentinel, Configuration, Automation, Playbooks): the setup didn't grant UnifiedActions its part (the `defenderPortalPermission` output says why). In the Defender portal, **Settings** -> **Microsoft Sentinel** -> **Playbook permissions** -> **Configure** (or select the badge) grants it.
- **Turn dry run off** in the response playbook only after reviewing its comments for a while (README, "Analyst workflow").
- **First data** arrives within minutes of the deployment. The workbook's **Operations** tab shows when the TAXII connector last read the feed.

## If the deployment fails

- **The form asks for the "Object ID of Azure Security Insights"**: the service principal section no longer shows Azure Security Insights with **Select existing** (the selection was changed, or your account can't read it). Run `az ad sp show --id 98785600-1bb7-4fb9-b9fa-19afe2c8a360 --query id -o tsv` in Cloud Shell (the `>_` button at the top of the portal) and paste the result. Or ask an admin to allow Microsoft Sentinel to run playbooks in this resource group (Microsoft Defender portal, **Settings** -> **Microsoft Sentinel** -> **Playbook permissions**), then clear **Grant Microsoft Sentinel permission** and tick **Microsoft Sentinel already has permission to run playbooks here**.
- **"Missing required permissions for Microsoft Sentinel on the playbook resource"**: Microsoft Sentinel doesn't have permission to run playbooks in this resource group, so the automation rules couldn't be created (everything else was). Grant it as above and deploy again.
- **`RoleAssignmentExists`**: Microsoft Sentinel or UnifiedActions already has its role in this resource group, granted outside this template (for example by the Defender portal's Playbook permissions). The form reads the resource group's role assignments and skips roles that are already there, so this happens only when your account can't read them. Deploy again with **Grant** cleared and **already has permission** ticked.

## Re-running

Running the template again updates what it created (same names), and leaves roles that already exist as they are. What a re-run resets, so clear those parts on the form unless you want them reset:

- **Add the Malanta TAXII server:** saves the server entry again with a new start date, and Microsoft Sentinel re-reads its whole import window, which adds a second, billable copy of those indicators (the parsers keep only the newest, so results don't change). Changing the name renames the existing entry.
- **Create the Malanta analytics rules:** re-creates the rules from their templates, enabled, which undoes changes you made to them (queries, thresholds, a rule you turned off). It also delays the feed health rule's next run by 3 hours.
- **Save the workbook:** replaces the saved workbook, including your edits to it.
- **Playbooks:** replaces the three playbooks, including changes made in the Logic App designer (their parameters come from the form).
- **Create a Key Vault:** applies the vault's settings again (for example public network access).

The vault it creates has purge protection, so after a resource group is deleted its vault stays soft-deleted for 90 days under the same name. When re-creating a resource group with the same name, enter a different **Key Vault name** in the form, or recover the deleted vault and choose it as an existing vault.
