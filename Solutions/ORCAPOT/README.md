# ORCAPOT — Microsoft Sentinel solution

Brings ORCAPOT trap-derived threat intelligence into Microsoft Sentinel. ORCAPOT
runs deception traps that catch automated AI agents, scanners and attackers; this
solution ingests what the traps see, matches it against your network traffic, and
enriches IP entities on demand.

## What's inside

| Component | File | Purpose |
|---|---|---|
| **TAXII data connector** | `DataConnectors/ORCAPOT_TAXII_ConnectorUiConfig.json` (Content Hub connector item) · `ORCAPOT_TAXII_DataConnector.json` (ARM deploy helper) · `ORCAPOT-TAXII-connector.md` (docs) | Ingests ORCAPOT STIX 2.1 indicators via Sentinel's **built-in** Threat Intelligence - TAXII connector. No custom ingestion code. |
| **Analytics rule** | `AnalyticsRules/ORCAPOT-AIbot-match.yaml` | Scheduled rule: raises an incident when a network source IP matches an ingested ORCAPOT indicator. |
| **Enrichment playbook** | `Playbooks/ORCAPOT-Enrich-IP/azuredeploy.json` + `README.md` | Logic App: enriches an IP entity (verdict, score, AI-bot / Tor / VPN / datacenter, ASN, country, per-tenant trap hits) and comments on the incident. |
| **Solution data file** | `Data/Solution_ORCAPOT.json` | Lists the components the packaging tool assembles into a Content Hub solution. |
| **Solution metadata** | `SolutionMetadata.json` | Publisher / offer / support fields for the Content Hub listing. |
| **Package (generated)** | `Package/` | Tool-generated `mainTemplate.json` + `createUiDefinition.json`; never hand-edited — see `Package/README.md`. |

## How it fits together

```
ORCAPOT TAXII 2.1  ──(native TAXII connector)──▶  ThreatIntelligenceIndicator
                                                         │
                                CommonSecurityLog  ──────┤  (analytics rule match)
                                                         ▼
                                                   Sentinel incident
                                                         │
                                  IP entity  ──(enrichment playbook)──▶ ORCAPOT /api/v1(/public)/ip/{ip}
                                                         ▼
                                              incident comment (verdict, score, context)
```

## Prerequisites

- Microsoft Sentinel on a Log Analytics workspace.
- An **ORCAPOT API token** (UUID) from your ORCAPOT panel — required for the
  TAXII connector (your per-organisation indicators) and for per-tenant
  enrichment. The enrichment playbook also works token-free against the public
  endpoint.

## Install order

1. **Data connector** — follow `DataConnectors/ORCAPOT-TAXII-connector.md`
   (ARM or portal). Wait for the first poll to populate `ThreatIntelligenceIndicator`.
2. **Analytics rule** — import `AnalyticsRules/ORCAPOT-AIbot-match.yaml`
   (Sentinel → Analytics → Import, or via the Content Hub solution package).
3. **Playbook** — deploy `Playbooks/ORCAPOT-Enrich-IP/azuredeploy.json`, grant
   its managed identity the **Microsoft Sentinel Responder** role, and attach it
   to an automation rule or run it on-demand.

## Publishing to Content Hub — community contribution route

This solution targets the **community** route: contribute it to the
[`Azure-Sentinel`](https://github.com/Azure/Azure-Sentinel) GitHub repository so
Microsoft packages it into the Sentinel **Content Hub**. This route does **not**
require a Marketplace / Partner Center publisher account — it needs a GitHub
account and the Microsoft CLA.

Owner steps:

1. Fork `Azure-Sentinel` and copy this folder to `Solutions/ORCAPOT/`.
2. Add the brand logo as `Logos/orcapot.svg` (referenced by `Data/Solution_ORCAPOT.json`).
3. Set `BasePath` in `Data/Solution_ORCAPOT.json` to the absolute path of
   `Solutions/ORCAPOT` on your build machine.
4. Run the repo's solution packaging tool (see `Package/README.md`) to generate
   `Package/mainTemplate.json` + `createUiDefinition.json`.
5. Open a Pull Request; sign the Microsoft CLA when the bot prompts; address
   validation feedback. On merge it appears in Content Hub for all customers.

Flagged items to re-confirm at contribution time:

- **DataConnector ARM `apiVersion`** (`2023-02-01-preview` in
  `ORCAPOT_TAXII_DataConnector.json`) — confirm against the current
  `Microsoft.SecurityInsights` API version the repo expects.
- **`SourceSystem` discriminator** — the analytics rule and the connector's
  graph/connectivity queries assume ORCAPOT indicators are distinguishable in
  `ThreatIntelligenceIndicator`. After the first poll, verify the real
  `SourceSystem` value (it follows the connector's friendly name,
  `ORCAPOT Threat Intel (TAXII)`) and scope both the rule and the connector
  queries to it.
- **Analytics rule `CommonSecurityLog` dependency** — the rule matches against
  `CommonSecurityLog`; it fires only where that table is populated (CEF / syslog
  sources). Adjust `requiredDataConnectors` / the joined table to match the
  customer's environment if needed.
- **`SolutionMetadata.json`** — `publisherId`, `offerId` and `firstPublishDate`
  are placeholders; confirm them before submission.

Endpoint contracts: see [`../../API-CONTRACT.md`](../../API-CONTRACT.md). The
TAXII connector and analytics rule use shipped, **live** endpoints (§3) and work
today; the enrichment playbook uses the enrichment endpoints (§4), which are
**pending deployment** on the ORCAPOT side.
