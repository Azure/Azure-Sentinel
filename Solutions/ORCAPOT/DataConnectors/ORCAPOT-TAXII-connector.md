# ORCAPOT — Microsoft Sentinel TAXII 2.1 data connector

Microsoft Sentinel ingests ORCAPOT indicators through its **built-in "Threat
Intelligence - TAXII"** data connector. There is **no custom ingestion code** —
ORCAPOT runs a standards-compliant TAXII 2.1 server and Sentinel polls it
directly. Indicators arrive as STIX 2.1 `indicator` objects (IPv4 observables)
in the `ThreatIntelligenceIndicator` table.

## What you get

- The IPs ORCAPOT's deception traps caught hitting **your** organisation (the
  firm is derived from your API token — there is no tenant id in any URL).
- A rolling window of indicators, refreshed on your chosen polling cadence.

## Prerequisites

- Microsoft Sentinel enabled on a Log Analytics workspace.
- **Microsoft Sentinel Contributor** role on the workspace.
- An **ORCAPOT API token** (UUID) from your ORCAPOT panel.

## Connection details

| Field | Value |
|---|---|
| API Root URL | `https://orcapot.com/taxii2/api/` |
| Collection ID | `all` (or `clone` / `embedded` / `marketplace`, or a UUID from the collections list) |
| Username | *(leave empty)* |
| Password | your ORCAPOT API token |
| Friendly name | `ORCAPOT Threat Intel (TAXII)` |
| Polling frequency | `OnceAnHour` (recommended) |

> **Auth note:** the ORCAPOT TAXII server accepts `Authorization: Basic base64(":<token>")`.
> Sentinel's TAXII connector builds Basic auth from the Username/Password fields,
> so an **empty username** and the **token as the password** produce exactly that
> header. (It also accepts `Bearer <token>`, but the Sentinel UI only offers
> Basic, so use the empty-username form.)

## Option A — deploy the connector with ARM (scripted)

Deploy `ORCAPOT_TAXII_DataConnector.json`:

```bash
az deployment group create \
  --resource-group <rg-of-your-workspace> \
  --template-file ORCAPOT_TAXII_DataConnector.json \
  --parameters workspaceName=<your-workspace> \
               collectionId=all \
               apiToken=<your-orcapot-token>
```

Parameters: `workspaceName`, `collectionId` (default `all`), `apiToken`
(securestring), `friendlyName`, `pollingFrequency` (`OnceAMinute` |
`OnceAnHour` | `OnceADay`), `lookbackPeriod` (RFC 3339).

## Option B — add it in the portal (manual)

1. In **Microsoft Sentinel**, open **Threat intelligence** → **Add** →
   **Threat Intelligence - TAXII** (or **Configuration → Data connectors →
   Threat intelligence - TAXII → Open connector page**).
2. Fill in:
   - **Friendly name:** `ORCAPOT Threat Intel (TAXII)`
   - **API root URL:** `https://orcapot.com/taxii2/api/`
   - **Collection ID:** `all`
   - **Username:** *(empty)*
   - **Password:** your ORCAPOT API token
   - **Polling frequency:** `Once an hour`
3. Click **Add**.

## Verify

After the first poll, confirm indicators arrived:

```kusto
ThreatIntelligenceIndicator
| where TimeGenerated > ago(1d)
| where isnotempty(NetworkSourceIP) or isnotempty(NetworkIP)
| summarize count() by SourceSystem
```

ORCAPOT indicators are IPv4 observables; use them with the bundled analytics
rule (`AnalyticsRules/ORCAPOT-AIbot-match.yaml`) and enrichment playbook
(`Playbooks/ORCAPOT-Enrich-IP/`).

## Notes

- **Read-only:** every ORCAPOT TAXII collection is `can_write=false`; Sentinel
  only reads.
- **Collections:** `all` is every trap type; narrow to `clone`, `embedded` or
  `marketplace` if you only want one.
- **Filtering:** the server supports `added_after`, `limit` and `match[...]`
  TAXII filters; Sentinel manages paging automatically via the `next` cursor.
