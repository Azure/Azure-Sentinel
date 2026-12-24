# StealthMail Anomalous Authentication - Microsoft Sentinel Solution

StealthMail is a service that lets companies keep their internal and external business email inside their own perimeter in a secure mode. It keeps business email and access to it under control, lets security officers and email owners cancel access to sent email or restrict its further distribution, and protects employees from the main range of email-borne attacks. Customers deploy StealthMail in their own Microsoft Azure infrastructure.

The StealthMail Anomalous Authentication solution sends security events triggered by suspicious user sign-in activity in StealthMail to Microsoft Sentinel, and provides an ASIM-normalised view of those events, four scheduled detections, three hunting queries, an interactive workbook, and a Microsoft Teams notification playbook, so that the SOC can handle StealthMail anomalies through standard Microsoft Sentinel workflows.

## What's inside

| Artefact | Count | Notes |
| ------------------------------------ | ----- | --------------------------------------------------------------------------------------------------------------------- |
| Data Connector (CCF Push, Logs Ingestion API) | 1 | Connector id `StealthMailAnomalousAuthCCFDefinition`. Stream `Custom-StealthMailAnomalousAuth_CL`, custom table `StealthMailAnomalousAuth_CL`, 21 fields covering 4 anomaly classes. The table, Data Collection Rule, Data Collection Endpoint and Microsoft Entra application are created by the **Deploy push connector resources** button on the connector page. |
| Scheduled Analytic Rules | 4 | StealthMail - After hours work (Low), StealthMail - Multi new devices registration (Medium), StealthMail - Login outside work zone (High), StealthMail - Password brute force (High). MITRE-mapped. |
| Hunting Queries | 3 | StealthMail - Impossible travel, StealthMail - Account takeover sequence, StealthMail - Brute force followed by suspicious access. |
| ASIM Parsers (Authentication 0.1.3) | 2 | `vimAuthenticationStealthMail` (filtering) and `ASimAuthenticationStealthMail` (non-filtering), plus an `imAuthentication` union extension that registers the StealthMail source. |
| Workbook | 1 | 17 panels across Overview, Off-Hours, New Devices, Geo Anomaly, Brute Force. Includes a User Risk Leaderboard, Multi-Vector Correlation, and a World Map. |
| Playbook | 1 | Logic App that posts incident details into a Microsoft Teams channel via webhook. |

## Prerequisites

1. A Log Analytics workspace with Microsoft Sentinel enabled.
2. Microsoft's base ASIM Authentication package (`FullDeploymentAuthentication.json` from the `Parsers/ASimAuthentication/ARM` folder of the Azure-Sentinel repository) deployed in the workspace **before** this Solution is installed. On a clean workspace without it, `imAuthentication()` fails with the semantic error SEM0529. If the Microsoft package is installed or updated after this Solution, re-apply `Parsers/imAuthentication_extension.json`, because the Microsoft package overwrites the union extension.
3. A deployed StealthMail instance in the customer's Microsoft Azure subscription, with admin access to configure the outgoing Microsoft Sentinel integration.
4. Installer permissions for the connector: permission to create an app registration in Microsoft Entra ID, and Owner or User Access Administrator on the resource group to assign the **Monitoring Metrics Publisher** role on the Data Collection Rule.
5. For the Teams playbook: a Microsoft Teams channel with an incoming-webhook workflow already created. The webhook URL is configured as a deployment parameter.

## Installation

This solution is published as a partner Microsoft Sentinel Solution to the **Microsoft Sentinel Content Hub**. To install:

1. In the Azure portal, open Microsoft Sentinel -> your workspace -> **Content management** -> **Content hub**.
2. Search for **StealthMail Anomalous Authentication** and click **Install**.
3. Deploy the connector resources. Do this from Microsoft Sentinel in the **Azure portal**; from the Microsoft Defender portal, creation of the Microsoft Entra identity may fail.
 - Open **Configuration -> Data connectors -> StealthMail Anomalous Authentication -> Open connector page**.
 - Click **Deploy push connector resources**. This creates the custom table, the Data Collection Rule, the Data Collection Endpoint and a Microsoft Entra application with a client secret, and grants that application the Monitoring Metrics Publisher role on the Data Collection Rule.
 - Copy the values shown on the page: **Tenant ID (Directory ID)**, **Entra Application ID**, **Entra Application Secret**, **Data Collection Endpoint URI**, **Data Collection Rule Immutable ID** and **Stream name**, and enter them in the StealthMail admin console.
 - The connector status changes to **Connected** when events arrive (events received within the last 7 days).
4. Configure the content under **Content management -> Content hub -> StealthMail Anomalous Authentication -> Manage**:
 - Enable the four Analytic Rule templates (review default lookback windows and severities).
 - Enable the three Hunting Query templates if your SOC uses proactive hunting.
 - Open the **StealthMail Anomalous Auth Monitor** workbook to verify ingestion and visualise anomalies.
 - Deploy the Teams Playbook and pass the webhook URL of your existing Teams channel as a parameter.
 - Create an Automation Rule that runs the Playbook on incidents from any of the four StealthMail analytic rules.

## Validation

After installation, you can validate end-to-end ingestion with the following queries.

```kql
// 1) Raw events arriving at the custom table
StealthMailAnomalousAuth_CL
| where TimeGenerated > ago(1h)
| count
```

```kql
// 2) ASIM-normalised events via the StealthMail vim parser
vimAuthenticationStealthMail()
| where TimeGenerated > ago(1h)
| count
```

```kql
// 3) StealthMail events visible through the ASIM Authentication union
imAuthentication()
| where TimeGenerated > ago(1h)
| where EventVendor == "StealthMail"
| count
```

If query (3) fails with SEM0529, the Microsoft base ASIM Authentication package is missing (see Prerequisites). If query (3) returns zero while (1) and (2) return matches, the `imAuthentication` union extension is not in effect; re-apply `Parsers/imAuthentication_extension.json`.

## Detections

| Rule | Severity | Lookback | Schedule | Trigger |
| --------------------------------- | -------- | -------- | --------- | ---------------------------------------------------------------------------------------------------------------- |
| StealthMail - After hours work | Low | 48 h | every 1 h | >= 3 off-hours logins (`IsWeekend` OR `DeviationMinutes >= 180`) on >= 2 distinct calendar days, per user. |
| StealthMail - Multi new devices registration | Medium | 24 h | every 30 min | >= 2 distinct `NewDeviceLogin` events for the same user within the window. |
| StealthMail - Login outside work zone | High | 1 h | every 15 min | A `GeoAnomalyLogin` event where `LoginCountry != AssignedCountry` OR `LoginCity != AssignedCity`. |
| StealthMail - Password brute force | High | 5 h | every 15 min | A `MultiFailLogin` event with `PassedAttempts >= 9`. |

All four rules emit `Account` (UserId), `Host` (DeviceId), and where relevant `IP` (IpAddress) entities, plus alert-detail overrides describing the anomaly in plain language for the SOC analyst.

## Support

This is a partner-published Microsoft Sentinel Solution. For support contact **support@stealthmail.com** or open a ticket at https://support.stealthmail.com/.
