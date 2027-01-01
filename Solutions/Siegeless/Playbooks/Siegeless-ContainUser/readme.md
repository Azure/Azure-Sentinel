# Siegeless - Contain a user

Run this playbook from a Microsoft Sentinel incident. For each account in the incident it revokes the account's sign-in sessions and blocks its sign-in through Microsoft Graph, then adds a comment to the incident that says what it did for each account.

It first decides, without changing anything, which accounts to contain, and then acts on those accounts only. It does not act on:

- an account listed in the `EmergencyAccounts` parameter (your break-glass accounts; spaces and capitals in the list do not matter);
- the last enabled Global Administrator. Each administrator it decides to contain counts as disabled for the rest of the decision, so when an incident names two enabled Global Administrators and no third one is enabled, only the first is contained;
- an account entity without a user principal name;
- an account named earlier in the same incident (it is contained once).

If the list of Global Administrators comes back empty, or does not fit in one page, it changes nothing and says so in the comment. A person runs it from the incident; the solution does not attach it to an automation rule. To undo a containment, enable sign-in for the account again.

## How it is tested

The decision reads only two input actions: the incident's accounts and the list of Global Administrators. `guard-tests.json` holds fixed cases for them (emergency accounts, the last administrator, two and three administrators, missing names, repeats, an empty or paged list); the guard test runs the playbook's own decision steps, unchanged, in a throwaway Logic App that calls nothing, and compares what it decided with each case.

## Deploy

1. Deploy the playbook from the Siegeless solution in the Content hub, or with this template. Fill in `EmergencyAccounts` with your emergency accounts, separated by commas.
2. Give the playbook's managed identity its permissions with `Grant-SiegelessPlaybookPermissions.ps1` (in the Playbooks folder), as a Global Administrator or Privileged Role Administrator:

   ```powershell
   ./Grant-SiegelessPlaybookPermissions.ps1 -SubscriptionId <subscription> -ResourceGroupName <playbook resource group> -WorkspaceResourceGroupName <Sentinel resource group>
   ```

   It grants the Microsoft Graph application permissions `User.Read.All`, `User.RevokeSessions.All`, `User.EnableDisableAccount.All` and `RoleManagement.Read.Directory`, and the Microsoft Sentinel Responder role on the workspace's resource group. Add `-IncludePrivilegedAuthenticationAdministrator` only if the playbook should also contain accounts that hold administrator roles; Microsoft Graph requires that role for them.

## What it calls

| Step | Call |
|---|---|
| Accounts in the incident | Microsoft Sentinel connector, Entities - Get Accounts |
| Global Administrators | `GET /v1.0/directoryRoles(roleTemplateId='62e90394-69f5-4237-9190-012177145e10')/members` |
| Revoke sessions | `POST /v1.0/users/{upn}/revokeSignInSessions` |
| Block sign-in | `PATCH /v1.0/users/{upn}` with `accountEnabled: false` |
| Comment | Microsoft Sentinel connector, Add comment to incident |

Every call signs in with the playbook's own managed identity; the template holds no secret.
