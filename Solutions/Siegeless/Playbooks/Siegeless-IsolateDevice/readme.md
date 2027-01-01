# Siegeless - Isolate a device

Run this playbook from a Microsoft Sentinel incident. For each host in the incident it finds the device in Microsoft Defender for Endpoint (by its Defender device ID when the incident carries one, otherwise by its name), asks Defender for Endpoint to isolate it from the network, then adds a comment to the incident that says what it did for each device.

It first decides, without changing anything, which devices to isolate, and then acts on those devices only. It does not isolate:

- a device listed in the `ProtectedDevices` parameter, by full name, short name or Defender device ID (spaces and capitals in the list do not matter). List your domain controllers, jump boxes and other devices that must stay reachable;
- a server, unless `AllowServers` is true. Anything that is not Windows 10, Windows 11 or macOS counts as a server: Windows Server, Linux, or a device whose platform Defender does not report;
- a host whose name matches no device in Defender for Endpoint, or more than one;
- a host whose lookup failed, or that has neither a name nor a device ID;
- more than `MaxDevices` devices in one run (5 by default; at most 25);
- the same device twice (it is isolated once).

`IsolationType` is `Full` (the default) or `Selective`. A person runs the playbook from the incident; the solution does not attach it to an automation rule. To undo, release the device from isolation in Microsoft Defender. A device that already has an isolation request in progress is refused by Defender for Endpoint itself, and the comment says so.

## How it is tested

The decision reads only one input action: the lookups of the incident's hosts. `guard-tests.json` holds fixed cases for it (workstations, protected devices, servers with and without `AllowServers`, Linux and unknown platforms, unknown and shared names, failed lookups, hosts without a name, repeats and the run limit); the guard test runs the playbook's own decision steps, unchanged, in a throwaway Logic App that calls nothing, and compares what it decided with each case.

## Deploy

1. Deploy the playbook from the Siegeless solution in the Content hub, or with this template. Fill in `ProtectedDevices`, and set `AllowServers` only if the playbook may isolate servers.
2. Give the playbook's managed identity its permissions with `Grant-SiegelessPlaybookPermissions.ps1` (in the Playbooks folder), as a Global Administrator or Privileged Role Administrator:

   ```powershell
   ./Grant-SiegelessPlaybookPermissions.ps1 -SubscriptionId <subscription> -ResourceGroupName <playbook resource group> -PlaybookName Siegeless-IsolateDevice -WorkspaceResourceGroupName <Sentinel resource group>
   ```

   It grants the Microsoft Defender for Endpoint (WindowsDefenderATP) application permissions `Machine.Read.All` and `Machine.Isolate`, and the Microsoft Sentinel Responder role on the workspace's resource group.

## What it calls

| Step | Call |
|---|---|
| Hosts in the incident | Microsoft Sentinel connector, Entities - Get Hosts |
| Device lookup | `GET https://api.security.microsoft.com/api/machines?$filter=computerDnsName eq '{name}'` (or `id eq '{device ID}'`) |
| Isolate | `POST https://api.security.microsoft.com/api/machines/{id}/isolate` with a comment naming the incident |
| Comment | Microsoft Sentinel connector, Add comment to incident |

Every call signs in with the playbook's own managed identity; the template holds no secret.
