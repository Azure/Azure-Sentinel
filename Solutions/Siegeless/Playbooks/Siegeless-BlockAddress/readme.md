# Siegeless - Block an address

Run this playbook from a Microsoft Sentinel incident. It adds the incident's public IPv4 addresses, each as a single address (`/32`), to a Microsoft Entra Conditional Access named location that you use to block sign-ins, then adds a comment to the incident that says what it did with each address.

It never adds:

- a private, reserved or other special-purpose address (the IANA special-purpose blocks that are not globally reachable, such as `10.0.0.0/8`, `100.64.0.0/10`, `169.254.0.0/16`, `192.168.0.0/16`, the documentation ranges, multicast and `240.0.0.0/4`);
- an address inside a named location marked as trusted, or inside a range listed in the `ProtectedRanges` parameter (your offices, VPN and proxy egress);
- an address that is not IPv4 (IPv6 addresses are reported and left alone);
- more new addresses than `MaxNewAddresses` (25 by default) in one run, or more than the 2000 ranges a named location holds.

It refuses to change anything if the named location in `NamedLocationId` is not an IP location, is marked as trusted, or if it cannot read all of the tenant's named locations in one page. It keeps every range already in the location: Microsoft Graph replaces the whole list on each update, so the playbook sends the existing ranges with the new ones, and its runs never overlap.

A person runs it from the incident; the solution does not attach it to an automation rule. To undo it, remove the added addresses from the named location in the Microsoft Entra admin center.

## Before you deploy

1. In the Microsoft Entra admin center, create an IP named location for blocked addresses. Do not mark it as trusted. It needs at least one range to start with; use one you want blocked.
2. Create a Conditional Access policy that blocks access from that location. Adding an address to the location blocks nothing until a policy uses it. Exclude your emergency (break-glass) accounts from the policy.
3. Copy the named location's ID (it is in the location's URL, or `Get-MgIdentityConditionalAccessNamedLocation` lists it).

## Deploy

1. Deploy the playbook from the Siegeless solution in the Content hub, or with this template. Fill in `NamedLocationId`, and list your own public ranges in `ProtectedRanges`, separated by commas.
2. Give the playbook's managed identity its permissions with `Grant-SiegelessPlaybookPermissions.ps1` (in the Playbooks folder), as a Global Administrator or Privileged Role Administrator:

   ```powershell
   ./Grant-SiegelessPlaybookPermissions.ps1 -SubscriptionId <subscription> -ResourceGroupName <playbook resource group> -PlaybookName Siegeless-BlockAddress -WorkspaceResourceGroupName <Sentinel resource group>
   ```

   The script assigns exactly these, and prints each change:

   | Permission | Why |
   |---|---|
   | Microsoft Graph `Policy.Read.All` (application) | Reads the named locations, to find the trusted ranges and the location's current ranges. |
   | Microsoft Graph `Policy.ReadWrite.ConditionalAccess` (application) | Updates the named location. |
   | Microsoft Sentinel Responder on the workspace's resource group | Adds the comment to the incident. |

## What it calls

| Step | Call |
|---|---|
| Read the incident's IP entities | Microsoft Sentinel connector, `Entities - Get IPs` |
| Read the named location | `GET https://graph.microsoft.com/v1.0/identity/conditionalAccess/namedLocations/{NamedLocationId}` |
| Read all named locations | `GET https://graph.microsoft.com/v1.0/identity/conditionalAccess/namedLocations?$top=200` |
| Update the named location | `PATCH https://graph.microsoft.com/v1.0/identity/conditionalAccess/namedLocations/{NamedLocationId}` |
| Comment on the incident | Microsoft Sentinel connector, `Add comment to incident` |

Every Microsoft Graph call signs in with the playbook's own managed identity; the playbook holds no secret.

## How it is tested

The decision (which addresses to add and whether to update the location) is one scope, `Decide`, that makes no calls. Its guard test runs that scope, unchanged, in a Logic App fed with fixed cases in place of the incident and Microsoft Graph (`guard-tests.json`): private, reserved, not IPv4, trusted, protected, repeated and existing addresses, a trusted or countries target, more named locations than one page, the run limit, a location holding 1999 ranges, and a malformed protected range.
