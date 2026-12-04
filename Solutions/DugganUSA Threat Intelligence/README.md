# DugganUSA Threat Intelligence for Microsoft Sentinel

[DugganUSA LLC](https://www.dugganusa.com) licenses threat-intelligence data, published as STIX 2.1
indicators over a TAXII 2.1 server. The collection carries IPv4 addresses, domains, URLs, file
hashes (MD5, SHA-1, SHA-256) and X.509 certificate hashes. Every indicator has a confidence score.
Indicators from third-party sources we redistribute are labeled as such, never as our own
observations, and corrections, including our own mistakes, are published at
[analytics.dugganusa.com/updates](https://analytics.dugganusa.com/updates).

## How ingestion works

Indicators arrive through Microsoft Sentinel's built-in **Threat Intelligence - TAXII** connector,
which polls the DugganUSA TAXII server and writes into the `ThreatIntelIndicators` table. The
solution adds a **DugganUSA Threat Intelligence (via TAXII)** connector page that sets that
connection up, five analytic rules, eight hunting queries and a workbook.

## Setup

1. Register for an API key at
   [analytics.dugganusa.com/stix/register](https://analytics.dugganusa.com/stix/register).
   The key is the password for the TAXII server.
2. In **Data connectors**, open **DugganUSA Threat Intelligence (via TAXII)** and select
   **Open connector page**. Select **Deploy to Azure**, pick the workspace's resource group, type
   the workspace name, paste the key and choose a polling frequency. The key is a secure
   parameter: the portal masks it and deployment history does not return it. Done.
3. Or by hand: install Microsoft's **Threat Intelligence** solution from the Content hub if the
   **Threat Intelligence - TAXII** connector is missing, open it, choose **Add**, and enter:

   | Field | Value |
   |---|---|
   | Friendly name | `DugganUSA` |
   | API root URL | `https://analytics.dugganusa.com/api/v1/taxii/` |
   | Collection ID | `dugganusa-threat-intel` |
   | Username | any value, for example `sentinel` |
   | Password | your DugganUSA API key |

4. Pick a polling frequency that fits your tier (below).

Indicators appear in the **Threat intelligence** page after the first poll. To confirm:

```kusto
ThreatIntelIndicators
| where SourceSystem has "DugganUSA"
| summarize Indicators = dcount(Id), Newest = max(TimeGenerated) by ObservableKey
```

## Tiers and polling

Each page of 100 objects counts as one query against your daily quota. Current tiers and limits
are at [analytics.dugganusa.com/pricing](https://analytics.dugganusa.com/pricing).

- **Free:** rate-limited to 10 feed queries a day, so the first import completes over several
  days. Poll once a day.
- **Paid tiers:** current data and enough daily queries for hourly polling after the first import.

## What ships

| Item | Purpose |
|---|---|
| DugganUSA Threat Intelligence (via TAXII) | Connector page: one-step deployment of the TAXII connection (API key, polling frequency), or the values to enter by hand, plus connection status |
| DugganUSA - IP indicator matched in network sessions (ASIM) | Analytic rule (Scheduled, Medium, hourly): IPv4 indicators against ASIM NetworkSession activity in both directions |
| DugganUSA - domain indicator matched in DNS activity (ASIM) | Analytic rule (Scheduled, Medium, hourly): domain indicators against ASIM Dns activity |
| DugganUSA - working credential used from a DugganUSA IP indicator | Analytic rule (Scheduled, High, hourly): a successful Microsoft Entra ID sign-in (interactive or non-interactive) from an IPv4 or IPv6 indicator |
| DugganUSA - daily digest of failed sign-ins from DugganUSA IP indicators | Analytic rule (Scheduled, Informational, daily): one alert listing indicator IPs that failed to sign in, with attempt counts and targeted accounts |
| DugganUSA - key-shaped secret written to your logs | Analytic rule (Scheduled, High, hourly): a key or token in a recognized format (AWS, GitHub, Slack, Stripe, Anthropic, OpenAI, Google, npm, Azure storage) written to Syslog, AzureActivity, CommonSecurityLog or DeviceProcessEvents |
| DugganUSA - IP indicator seen in network sessions | Hunting query: the same IP match over a longer window |
| DugganUSA - domain indicator resolved in DNS | Hunting query: the same domain match over a longer window |
| DugganUSA - device connected to an IP indicator (Defender for Endpoint) | Hunting query over DeviceNetworkEvents |
| DugganUSA - device reached a domain or URL indicator (Defender for Endpoint) | Hunting query over DeviceNetworkEvents |
| DugganUSA - file or process matched a file-hash indicator (Defender for Endpoint) | Hunting query over DeviceFileEvents and DeviceProcessEvents |
| DugganUSA - email carried an indicator, and who clicked (Defender for Office 365) | Hunting query over EmailEvents, EmailUrlInfo and UrlClickEvents |
| DugganUSA - retro-hunt, which indicators already reached you (last 30 days) | Hunting query: every active IP and domain indicator against the last 30 days of sign-in, endpoint and email logs; run once after connecting, then monthly |
| DugganUSA - key-shaped secrets already in your logs (30-day sweep) | Hunting query: the secret-in-logs detection over 30 days |
| DugganUSA Threat Intelligence | Workbook: active indicators, by type, average confidence, matches in the last 24 hours, indicators received over time, confidence distribution, top matched indicators, a 30-day lookback across the logs the workspace already holds, and an Edge section (blocks and canary hits, shown only when the `DugganUSAEdgeDecisions_CL` table exists) |

The analytic rules ship as templates: enable them from **Analytics > Rule templates**. They and
the hunting queries skip indicators that are expired (`ValidUntil` in the past), inactive or
deleted. All of them identify DugganUSA indicators by the STIX `created_by_ref` of the DugganUSA identity,
or by a TAXII friendly name containing `DugganUSA`. If you chose a different friendly name, the
`created_by_ref` match still applies. Each query returns results only when the workspace
holds the telemetry it reads: the ASIM NetworkSession and Dns parsers, Microsoft Entra ID sign-in
logs, or Microsoft Defender XDR tables. Without it they run and return nothing.

## Confidence

`Confidence` is the score DugganUSA assigns to an indicator. It is there so you can choose an
alerting threshold, not as a guarantee. The queries default to 80; lower it for wider hunting,
raise it for fewer, stronger matches. The workbook has the same dial. No indicator feed is free of false positives.

## Support

Community supported by DugganUSA LLC: butterbot@dugganusa.com,
[www.dugganusa.com](https://www.dugganusa.com).
