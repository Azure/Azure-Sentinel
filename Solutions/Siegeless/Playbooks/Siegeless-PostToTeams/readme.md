# Siegeless - Post to Teams

Run this playbook from a Microsoft Sentinel incident. It posts a summary of the incident to one Microsoft Teams channel, then adds a comment to the incident that says whether the post went through.

The message holds the incident's number, title, severity, status, owner, creation time, MITRE ATT&CK tactics, the number of alerts and of entities, and a link to the incident. Every value taken from the incident is escaped for HTML before it is placed in the message, so text an attacker can influence (an alert or incident title) cannot add markup or links to it. Entity names (accounts, hosts, addresses) are not posted: only their number, so the channel does not collect personal data; the link leads to the full incident for those with access to Microsoft Sentinel.

A person runs it from the incident; the solution does not attach it to an automation rule.

## Deploy

1. Deploy the playbook from the Siegeless solution in the Content hub, or with this template. Fill in `TeamsGroupId` (the team's ID) and `TeamsChannelId` (the channel's ID); in Teams, Get link to channel shows both.
2. Authorize the Teams connection: in the Azure portal, open the API connection `teams-<PlaybookName>`, choose Edit API connection, then Authorize, and sign in with an account that is a member of the team. The message is posted by the Flow bot, so the Workflows app must be allowed in your Teams app settings.
3. Give the playbook's managed identity the Microsoft Sentinel Responder role on the workspace's resource group, so that it can comment on the incident, with `Grant-SiegelessPlaybookPermissions.ps1` (in the Playbooks folder):

   ```powershell
   ./Grant-SiegelessPlaybookPermissions.ps1 -SubscriptionId <subscription> -ResourceGroupName <playbook resource group> -PlaybookName Siegeless-PostToTeams -WorkspaceResourceGroupName <Sentinel resource group>
   ```

   It needs no Microsoft Graph permission.

## What it calls

| Step | Call |
|---|---|
| Post the summary | Microsoft Teams connector, Post message in a chat or channel, as the Flow bot, in the channel `TeamsChannelId` of the team `TeamsGroupId` |
| Comment on the incident | Microsoft Sentinel connector, `Add comment to incident`, with the playbook's managed identity |
