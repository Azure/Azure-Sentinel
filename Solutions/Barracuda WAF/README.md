# Barracuda WAF solution for Microsoft Sentinel

This solution collects logs from Barracuda Web Application Firewall hardware and virtual appliances through REST API v3.2 using the Microsoft Sentinel Codeless Connector Framework (CCF). It does not require a log forwarder, agent, or Azure Functions.

Barracuda WAF-as-a-Service (WAAS) is **not supported** by the CCF connector. The CCF connector and the deprecated legacy agent connector are included in this single solution. Microsoft recommends the CCF connector for appliance REST API collection; CEF via AMA remains available through the dependent Common Event Format solution.

## Contents

- One customizable CCF connector with multi-appliance connections.
- Five REST API pollers, one for each log type, using five-minute query windows and offset pagination.
- A data collection rule (DCR), ingestion transformations, and five custom tables.
- Five query alias parsers.
- The deprecated legacy agent connector, retained for migration guidance.
- Generated deployment assets in [Package](./Package), including `mainTemplate.json`, `createUiDefinition.json`, and the versioned solution ZIP.

| Log type | Destination table | Query alias |
|---|---|---|
| Web firewall | `BarracudaWAFWebFirewallLogs_CL` | `BarracudaWAFWebFirewallLogs` |
| Access | `BarracudaWAFAccessLogs_CL` | `BarracudaWAFAccessLogs` |
| Audit | `BarracudaWAFAuditLogs_CL` | `BarracudaWAFAuditLogs` |
| System | `BarracudaWAFSystemLogs_CL` | `BarracudaWAFSystemLogs` |
| Network firewall | `BarracudaWAFNetworkFirewallLogs_CL` | `BarracudaWAFNetworkFirewallLogs` |

## Migrate from legacy collection

The legacy agent connector remains marked **[Deprecated]**. Do not configure new deployments with the retired Log Analytics agent.

1. Connect the appliance using the CCF connector below and verify all required log types.
2. Update queries, alerts, and workbooks that reference `CommonSecurityLog` or `barracuda_CL` to use the appropriate custom tables or query aliases. CCF does not migrate historical data or existing analytics automatically.
3. Disable overlapping legacy collection after verification to avoid duplicate ingestion and additional costs. Do not disable shared forwarding used by other sources.

For deployments that need CEF rather than the appliance REST API, use **CEF via AMA** from the **Common Event Format** solution. That dependency is retained; CCF itself does not require an agent or forwarder.

## Publishing identity

The solution source declares Microsoft publishing with `publisherId` `azuresentinel` and `offerId` `azure-sentinel-solution-barracuda-waf`. This differs from the historical `barracudanetworks.barracuda_web_application_firewall_mss` offer. Changing repository metadata does not transfer Marketplace ownership or automatically upgrade existing installations; publication and any transition from the historical offer require Marketplace coordination.

## Prerequisites

1. A Log Analytics workspace with Microsoft Sentinel enabled and the workspace permissions listed on the connector page.
2. A Barracuda WAF appliance with [REST API v3.2](https://documentation.campus.barracuda.com/wiki/spaces/BWAFv76/pages/2721541) enabled and an account permitted to read all five log types.
3. An HTTPS management endpoint reachable from the CCF service, using a certificate signed by a trusted certificate authority. Self-signed certificates are not supported. Apply appropriate network access controls; do not expose management access broadly.
4. An appliance **Session Expiration Length** of at least 20 minutes under **BASIC > Administration > Web Interface Settings**.

## Connect an appliance

1. Install the solution package into your Microsoft Sentinel workspace.
2. Open **Data connectors**, select **Barracuda Web Application Firewall (WAF) (via Codeless Connector Framework)**, and open the connector page.
3. Select **Add new instance** and enter a unique connection name, the appliance's HTTPS management base URL, username, and password.
4. Use a URL such as `https://waf.example.com:8443`, without a trailing slash, path, query string, or fragment. Do not use a Barracuda SSO portal, WAAS endpoint, or protected application's URL.
5. Select **Connect**. Each appliance appears as five entries in the connection grid. Repeat with a different connection name for each appliance.
6. Generate appliance activity and verify the data-received chart and sample queries.

The connector submits credentials to `/restapi/v3.2/login` and uses the returned session token as the HTTP Basic username with an empty password. Enter credentials only in the connector's secure configuration fields; never put credentials in source files or deployment parameter files.

## Verify ingestion

Run this query to check all five destination tables:

```kusto
union withsource=TableName
    BarracudaWAFWebFirewallLogs_CL,
    BarracudaWAFAccessLogs_CL,
    BarracudaWAFAuditLogs_CL,
    BarracudaWAFSystemLogs_CL,
    BarracudaWAFNetworkFirewallLogs_CL
| where TimeGenerated > ago(1h)
| summarize Events = count(), LastEvent = max(TimeGenerated) by TableName
```

Query aliases are installed with the solution. For example:

```kusto
BarracudaWAFWebFirewallLogs
| top 10 by TimeGenerated desc
```

## Troubleshooting and connection removal

- Check endpoint reachability, certificate trust, credentials, API permissions, and session expiration if connection or ingestion fails.
- A log table receives records only when the appliance produces that log type. Check the corresponding appliance logs before diagnosing an empty table.
- When removing or replacing an appliance connection, delete all five associated log-type entries from the connection grid. Reusing an appliance in multiple connections can cause duplicate ingestion and additional costs.
- The legacy CEF integration writes to `CommonSecurityLog`; this connector writes to the five custom tables above. Existing CEF analytics are not automatically migrated.

## Costs and support

Azure Monitor ingestion and retention charges apply. The supplied table definitions configure 180 days of retention; review the associated costs and your organization's retention policy before deployment.

This connector is in public preview with community-tier support. Report integration issues through [Microsoft Sentinel GitHub issues](https://github.com/Azure/Azure-Sentinel/issues). No live appliance ingestion is implied by local package validation.

## Build and validate

From the repository root, build a subsequent patch release:

```powershell
pwsh .script\local-validation\build-and-validate.ps1 `
  -SolutionName "Barracuda WAF" `
  -VersionBump patch `
  -ReleaseNotes "<Describe the changes in this release>"
```

To validate the existing package without incrementing its version, use the same command with `-SkipPackaging -VersionBump none` and omit `-ReleaseNotes`.

Use the repository packaging entry point rather than editing generated package files. See [ReleaseNotes.md](./ReleaseNotes.md) for the release history.
