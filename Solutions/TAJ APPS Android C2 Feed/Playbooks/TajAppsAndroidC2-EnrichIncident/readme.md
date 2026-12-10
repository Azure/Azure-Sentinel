# Enrich incident with the TAJ APPS Android C2 Feed

## Summary

When a Microsoft Sentinel incident is created, this playbook looks up every IP address, domain and
URL entity of the incident (up to 15) in the TAJ APPS Android C2 Feed with
`GET https://feed.tajapps.com/v1/indicator/{value}` and adds one comment to the incident:

- for each match: the C2 (defanged), whether it is **live** or **historical** (historical C2s are for
  hunting, not blocking), the malware family, confidence, first seen, valid until, the sample SHA-256
  and how many samples share the C2, the TLP marking and, once released, the ThreatFox IOC id;
- when nothing matches: that none of the incident's entities is in the feed.

It adds the tag **TajApps Android C2** when a live C2 is found (parameter `AddIncidentTag`).

**Optional Defender for Endpoint step (off by default).** With `EnableDefenderStep = true`, live
feed C2s of the incident with at least `DefenderMinConfidence` (default 80) are added to Microsoft
Defender for Endpoint as custom indicators with the action `DefenderAction` (default **Audit**, or
**Block**), the feed's expiry date and the title `TajApps Android C2: <sample SHA-256>`. Domains and
URLs qualify from the minimum confidence; IP addresses only at confidence 100, because an IP
indicator has no port and covers the whole server. Historical and revoked C2s are never sent. If you
use the TAJ APPS Defender integration on app.tajapps.com, leave this step off: the platform already
keeps your Defender indicators in sync and removes revoked ones within one hour.

![The playbook in the Logic Apps designer (deployed in a test workspace, 2026-12-09)](./images/designer-light.png)

## Prerequisites

1. A subscription to the **Android Malware C2 Threat Intelligence Feed** (Microsoft Marketplace, free
   trial available) and a feed API key created at
   [app.tajapps.com/dashboard/c2feed](https://app.tajapps.com/dashboard/c2feed). The key starts with `tcf_`.
2. An Azure Key Vault with the Azure RBAC permission model, holding the key as a secret (default name
   `TajAppsAndroidC2FeedApiKey`). Paste the key itself, without `Bearer`, in the portal (Key Vault >
   Secrets > Generate/Import). Never put the key in a template parameter.
3. Optional Defender step only: Microsoft Defender for Endpoint with **Network Protection in block
   mode** and the advanced feature **Custom network indicators** turned on.

## Deployment

1. Select **Deploy to Azure** in [the playbooks overview](../README.md), or install the playbook
   template from the solution in Content hub.
2. Fill in `KeyVaultName` (and `KeyVaultSecretName` if you chose another name). Leave
   `FeedApiBaseUrl` at `https://feed.tajapps.com`.

## Post-deployment

1. **Key Vault**: on the vault, Access control (IAM) > Add role assignment > **Key Vault Secrets
   User** > Managed identity > Logic app > this playbook.
2. **Microsoft Sentinel**: on the workspace's resource group, give the same managed identity
   **Microsoft Sentinel Responder** (comments and tags).
3. **Automation rule**: Microsoft Sentinel > Automation > Create > Automation rule, trigger *When
   incident is created*, condition *Analytic rule name contains "TAJ APPS Android C2 Feed"*, action
   *Run playbook*. The Microsoft Sentinel service account needs **Microsoft Sentinel Automation
   Contributor** on the playbook's resource group. You can also run the playbook by hand on any incident.
4. **Optional Defender step**: give the managed identity the application permission
   `Ti.ReadWrite.All` of the WindowsDefenderATP API (an administrator runs this once in PowerShell):

   ```powershell
   Connect-MgGraph -Scopes "AppRoleAssignment.ReadWrite.All","Application.Read.All"
   $mi  = Get-MgServicePrincipal -Filter "displayName eq 'TajAppsAndroidC2-EnrichIncident'"
   $mde = Get-MgServicePrincipal -Filter "appId eq 'fc780465-2017-40d4-a0c5-307022471b92'"
   $role = $mde.AppRoles | Where-Object { $_.Value -eq "Ti.ReadWrite.All" }
   New-MgServicePrincipalAppRoleAssignment -ServicePrincipalId $mi.Id -PrincipalId $mi.Id -ResourceId $mde.Id -AppRoleId $role.Id
   ```

   Then set `EnableDefenderStep` to `true` (edit the Logic App parameters or redeploy).

## Notes

- C2 values in comments are defanged. The raw value is used only in the lookup request.
- The API key is read at run time; the Key Vault and HTTP actions hide their inputs and outputs in run history.
- Support: support@tajapps.com, [tajapps.com/feed](https://tajapps.com/feed/).
