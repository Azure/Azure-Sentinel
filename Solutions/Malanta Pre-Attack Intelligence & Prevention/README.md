# Malanta Pre-Attack Intelligence & Prevention for Microsoft Sentinel

Before a campaign launches, operators acquire or compromise resources, configure hosting, stage capabilities and connect delivery infrastructure. That preparation is a defensive opportunity: MITRE ATT&CK Resource Development (TA0042). This is where pre-attack prevention belongs: a security layer that continuously discovers and correlates evidence of adversary preparation, then turns validated findings into blocking through the controls you already run.

This solution brings that layer into Microsoft Sentinel:

- **Know.** Malanta's Indicators of Pre-Attack, correlated into infrastructure clusters, arrive in Microsoft Sentinel threat intelligence through the built-in Threat Intelligence - TAXII connector, where analysts manage them in the Intel explorer like any other feed.
- **Detect.** Analytics rules match them against your DNS, web and network sessions, Microsoft Defender for Endpoint connections and email; with Malanta's IP indicator feed (planned), also Microsoft Entra ID sign-ins and connections from those addresses. Every alert carries its pre-attack origin (Resource Development or Reconnaissance) and the tactic of the contact, and alerts for one Malanta cluster become one incident.
- **Act.** Playbooks add live Malanta context to each incident, and recommend, or with analyst approval create, Microsoft Defender for Endpoint indicators that audit or block the infrastructure (Audit by default).
- **Measure.** The workbook shows matches, clusters, feed health and outcomes: Mean Time to Preempt (Malanta's first observation of an IoPA to its Defender for Endpoint block, an indicator with action Block), lead time to the first contact in your logs, and the preventive actions taken; a rule flags IoPA contacts still unblocked after 24 hours.

Terms used throughout:

- **IoPA** (Indicator of Pre-Attack): infrastructure Malanta observed while an adversary was preparing it, before any attack is known. The feed, rules and workbook label these indicators `IOPA`.
- **IOC**: known malicious infrastructure.
- **Infrastructure clusters**: groups of indicators Malanta links as one adversary infrastructure. A cluster is an infrastructure grouping, **not** a threat actor.
- **Actor labels** (`apt:<name>`): attribution Malanta provides on individual indicators. It is shown with its source and is never inferred from cluster membership.

## What the solution contains

| Content | Name | Purpose |
|---|---|---|
| Feed | Malanta's TAXII 2.1 feed, read by Microsoft Sentinel's built-in **Threat Intelligence - TAXII** data connector (from Microsoft's Threat Intelligence (NEW) solution, installed with this one; the setup form adds Malanta's server to it) | Brings Malanta's indicators into Microsoft Sentinel's threat intelligence (`ThreatIntelIndicators`), with their links to Malanta's infrastructure clusters (`ThreatIntelObjects`). |
| Parsers | `MalantaIndicators`, `MalantaClusters`, `MalantaClusterMembership`, `MalantaClusterEdges`, `MalantaEnrichment`, `MalantaMatches`, `MalantaResponseDecision`, `MalantaMTTP` | Latest version of each indicator with lifecycle, freshness and classification; clusters; indicator-to-cluster edges; the domain-to-cluster links around one domain, for graphs; the latest enrichment of an entity; contacts with Malanta domains in your logs; the response policy; Mean Time to Preempt per IoPA the response playbook blocked. |
| Analytics rules | DNS query, network or web session (both directions), Defender for Endpoint connection (both directions), sign-in from a flagged IP, email with a flagged domain (link, sender or recipient), several domains of one Malanta cluster contacted, IoPA contact not blocked within 24 hours (MTTP), feed health | Match active Malanta indicators against your telemetry, with MITRE ATT&CK set per alert; alerts for the same Malanta cluster are grouped into one incident; alert if the feed stops arriving. |
| Hunting queries | Cluster expansion, actor labels, retrospective matches, newly observed infrastructure, several domains of one cluster, lead time | Investigation and proactive hunting. |
| Workbook | Malanta Pre-Attack Intelligence & Prevention | Overview; matches (contacts with Malanta domains found directly in your logs, plus Malanta alerts and incidents); look up (any domain or IP, with a button); clusters (a domain - cluster - domain graph you can navigate); operations (feed health, volume against your daily cap, playbook activity and failures); outcomes (precision, actionable match rate, preventive actions, lead time). |
| Watchlist | `MalantaAllowlist` | Exceptions honored by every rule and by the response playbook. |
| Playbooks | Malanta-EnrichIncident, Malanta-EnrichIndicator, Malanta-PreventiveResponse-MDE | Incident enrichment; on-demand lookup of any domain or IP (the workbook's Look up button); preventive Microsoft Defender for Endpoint indicators (recommend by default, dry-run by default). |

## How data flows

```
Malanta TAXII 2.1 feed (published daily, around 23:00 UTC)
   |  Threat Intelligence - TAXII connector: polls on its schedule (see "Known limitations": re-reads)
   v
Microsoft Sentinel threat intelligence (the Intel explorer's database)
   +-> ThreatIntelIndicators   indicators; every new version, plus the database's re-copy every 7-10 days
   +-> ThreatIntelObjects      Malanta's identity, and the "indicates" relationships from indicators to clusters
          |
          v
Parsers -> analytics rules -> incidents -> automation rules -> playbooks -> Malanta data API / Defender for Endpoint
```

Microsoft Sentinel doesn't store STIX intrusion-sets, so Malanta's clusters arrive only as the relationships that point to them: the solution knows each cluster by its id (labeled "Malanta cluster <first block of the id>"), and the enrichment playbook adds its type and members.

The solution recognizes Malanta's rows by Malanta's STIX identity (`created_by_ref` = `identity--8c3c7b63-3f48-4a4a-8f11-2f3f7de9b0a1`), so it works whatever name you give the TAXII connector, and the same indicator from two sources counts once.

### Field mapping (indicators)

| Malanta STIX | `ThreatIntelIndicators` | Meaning |
|---|---|---|
| `id` | `Data.id`; `Id` = base64(<connector name>) + `---` + id | Stable Malanta indicator id |
| `created_by_ref` | `Data.created_by_ref` | Malanta's identity: how the solution finds Malanta's rows |
| `pattern` | `Pattern`, `ObservableKey`, `ObservableValue` | The observable (domains today) |
| `created` | `Created` | First observed by Malanta |
| `modified` | `Modified` | Last observed by Malanta (moves on every observation) |
| `valid_from` | `ValidFrom` | Last classified |
| `valid_until` | `ValidUntil` | Withdrawn by Malanta (inactive) when in the past |
| `labels` | `Tags` (lowercase), `Data.labels` (original case) | IOPA/IOC, `apt:` actor labels, sources |
| `confidence` | `Confidence` | Malanta malicious score x 100 (not an attribution confidence) |
| `object_marking_refs` | `AdditionalFields.TLPLevel` | TLP (AMBER today) |

## Prerequisites

- A Microsoft Sentinel workspace, and a Malanta API key (from your Malanta account team). The same key covers the TAXII feed and the Malanta data API that the playbooks use.
- Microsoft Sentinel's **Threat Intelligence (NEW)** solution from Content hub, for the **Threat Intelligence - TAXII** data connector (installed with this solution's dependencies).
- Telemetry for the rules you enable (each rule installs even if its tables are empty):
  - ASIM DNS, network session or web session sources (DNS query; network or web session; several domains of one cluster)
  - Microsoft Defender XDR with device events (Defender for Endpoint connection) or email events (email)
  - Microsoft Entra ID sign-in logs (sign-in from a flagged IP; it fires only once Malanta's planned IP indicator feed is connected)
- For the playbooks: an Azure Key Vault (Azure RBAC permission model) holding the API key, in the same resource group as the playbooks and the workspace.
- For the preventive response playbook: Microsoft Defender for Endpoint Plan 2 or Microsoft Defender for Business, with **Custom network indicators** turned on (Defender portal -> **Settings** -> **Endpoints** -> **Advanced features**) and network protection in block mode on devices. Without them, domain and IP indicators are created but not enforced.

## Install and connect

In Microsoft Sentinel, open **Content hub** and install **Malanta Pre-Attack Intelligence & Prevention** with **Install with dependencies**, which also adds Microsoft's **Threat Intelligence (NEW)** solution (it shows the TAXII connector under Data connectors). Then either:

- **Use the setup template** (one form: the API key once, the TAXII connector, the playbooks, the analytics rules, the automation rules and the saved workbook). See `Setup/readme.md` and its **Deploy to Azure** button. Choose the workspace's resource group. Afterwards, only the response playbook's Defender for Endpoint permission is left: an Application Administrator, Cloud Application Administrator or Privileged Role Administrator (Microsoft Entra roles; a Global Administrator also can) runs one command, shown in the deployment outputs.
- **Or set it up by hand:**

1. Open **Data connectors** -> **Threat Intelligence - TAXII** -> **Open connector page**, and add a TAXII server:
   - **Friendly name**: `Malanta` (any name works; it becomes the indicators' source in the Intel explorer)
   - **API root URL**: `https://app.malanta.ai/feeds/taxii2/default/`
   - **Collection ID**: `pre-attack-indicators`
   - **Username**: any value, for example `malanta`; **Password**: your Malanta API key
   - **Import indicators**: how far back the first poll reaches (see "First load and the 14-day window")
   - **Polling frequency**: once a day (Malanta publishes once a day, so a daily poll still picks up every publication, at most a day later than hourly; see "Known limitations": re-reads)
2. Select **Add**. Microsoft Sentinel checks the credentials, and the first poll starts within minutes.
3. Enable the analytics rules you need from **Analytics** -> **Rule templates** (filter "Malanta"), including the feed health rule.
4. Optionally create the playbooks from **Automation** -> **Playbook templates** (filter "Malanta"; each playbook's readme lists what it needs) and attach them with automation rules.

### Validate

Run each query on its own:

```kusto
ThreatIntelIndicators
| where tostring(Data.created_by_ref) == "identity--8c3c7b63-3f48-4a4a-8f11-2f3f7de9b0a1"
| summarize Indicators = dcount(tostring(Data.id)), Last = max(TimeGenerated) by LastUpdateMethod
```

```kusto
MalantaClusterMembership() | summarize Links = count(), Clusters = dcount(ClusterId)
```

```kusto
MalantaIndicators() | summarize count() by Classification, Freshness, Active
```

The workbook's **Operations** tab shows when the connector last read the feed, indicator rows per day (delivered, re-copied, deleted), and billable volume.

## First load and the 14-day window

Microsoft Sentinel scheduled analytics rules look back at most 14 days. The threat intelligence database re-copies every indicator it holds every 7 to 10 days, so an active Malanta indicator stays matchable for as long as it's in the database.

The TAXII connector's **Import indicators** option sets how far back the first poll reaches (Malanta stamps each indicator with the time it was last observed). A longer reach loads more of Malanta's history at once:

| Import indicators | What it loads first | First-day volume (estimate) |
|---|---|---|
| At most one day old | The latest daily publication | about 0.2 GB |
| At most one week old | Indicators observed in the last week | a few times the daily volume |
| At most one month old | Indicators observed in the last month | more again; check the workspace daily cap |
| All available | The whole feed, including withdrawn indicators | about 6 GB: make sure the workspace daily cap allows it |

Hunting queries and the workbook aren't limited to 14 days. They use the parsers' 180-day lookback, as far as your workspace retention allows.

## Analyst workflow

1. A rule matches telemetry against an active Malanta indicator and raises an incident. Severity follows freshness: High for an IoPA Malanta observed in the last 30 days, Low for stale ones.
2. **Malanta-EnrichIncident** comments with the verdict, score band, classes, first and last observed times and actor labels; the clusters with their type and members, and which other members your own logs show contact with; and, for domains, Malanta's latest DNS records, WHOIS registration, latest certificate, flagged co-hosted domains and malicious code repositories.
3. **Malanta-PreventiveResponse-MDE** recommends, or (with approval) creates, a Defender for Endpoint indicator, with action `Audit` by default and a 30-day expiry.

## Enriching any domain or IP

The quickest way is the workbook: **Malanta Pre-Attack Intelligence & Prevention** -> **Look up** tab -> type the domain or IP -> **Look up** (the **Malanta-EnrichIndicator** playbook must be deployed, and you need permission to run it; see its readme). Refresh after about a minute; the tab shows the result and the cluster graph. To take the result elsewhere, copy it from **Result as JSON** (the whole stored record, TLP level first) or use the table's Export to Excel button. Both carry the TLP level, and anything copied stays under it.

Without that playbook, the enrichment playbook can be run on an incident that holds the domain:

1. In Microsoft Sentinel (Azure portal), open **Hunting** -> **Logs** and run `print Domain = "example.com"` (your domain).
2. Select the row -> **Add bookmark** -> **Map entities**: entity **DNS**, identifier **DomainName**, column **Domain** -> **Create**.
3. **Hunting** -> **Bookmarks** -> select the bookmark -> **Incident actions** -> **Create new incident**.
4. Open the incident -> **Run playbook** -> **Malanta-EnrichIncident**. The comment appears within a minute or two.

Afterwards, `MalantaEnrichment("example.com")` returns the latest enrichment of that entity as columns, in Logs or Advanced hunting:

| Column | Meaning |
|---|---|
| `EnrichedAt`, `IncidentNumber` | When, and for which incident, the playbook enriched it |
| `Tlp` | The playbook's TLP level (`TlpLevel` parameter, default `AMBER`) |
| `Verdict`, `ScoreBand`, `Classes` | Malanta verdict, score band and classes |
| `Clusters` | The entity's Malanta clusters: type, class, confidence, member count, actor names |
| `ClusterMembersSeenInYourLogs` | Other members of those clusters that appear in your DNS, web, network and Defender for Endpoint data in the last 14 days: member, hosts, sources, last date |
| `ClusterMembersSearch` | `ok` (searched; empty means none seen), `failed`, or `not run` (no other members, or the search is turned off) |
| `DnsRecords`, `RegisteredAt`, `Certificate` | Malanta's latest DNS records, WHOIS registration date, latest certificate (subject, issuer, expiry, SHA-256 and SHA-1 fingerprints, Malanta certificate id) |
| `CohostedDomainsFlagged`, `MaliciousCodeRepos` | Co-hosted domains Malanta flags; code repositories with a malicious Malanta verdict |
| `Details` | The whole stored record (`Detail` in `MalantaPlaybookAudit_CL`), for export or custom queries |

Playbooks started on a single entity (the "entity" trigger) are not used: the Microsoft Defender portal doesn't support running them.

`MalantaMatches(7d)` returns the contacts with active Malanta domains found directly in your DNS, web, Defender for Endpoint and email data over the period, whether or not a rule is enabled (the same query as the workbook's Matches tab).

### A domain's clusters as a graph in Advanced hunting

`MalantaClusterEdges("example.com")` returns one row per domain-to-cluster link for the clusters of that domain: from the relationships Malanta delivers (all members in the workspace), and from the enrichment playbook (the clusters it looked up and the members it listed, so it also works for domains whose cluster links aren't in the workspace). In Advanced hunting, run it, select **Visualize as graph**, and in the builder add two nodes, **Domain** (identifier column `Domain`) and **Cluster** (identifier column `Cluster`), and an edge from Domain to Cluster. `Cluster` is a readable unique label: the cluster type (when the enrichment knows it) and the first block of the cluster id.

## Semantics

- **Freshness** is measured on Malanta's last observation:
  - `fresh`: 30 days or less
  - `aging`: up to the expiry window (default 180 days)
  - `stale`: beyond the expiry window

  Rules alert on stale indicators at Low severity; set `excludeStale = true` in a rule to suppress them.
- **Withdrawn** (`valid_until` in the past): Malanta no longer considers the infrastructure active. Withdrawn indicators never alert and are never acted on. Withdrawal isn't revocation.
- **UNKNOWN** from the Malanta data API means "not flagged by Malanta", never benign.
- **TLP**: Malanta intelligence is TLP:AMBER. Playbook comments start with a TLP banner, and Defender for Endpoint indicators carry the level in their description. The response playbook never acts on TLP:RED. The playbooks' run history holds the lookup results too (never the API key): give access to it as you would to the incidents.
- **What leaves your tenant**: the enrichment playbooks send Malanta only domains and public IP addresses; private and other non-public addresses, single-label names and (unless `IncludeHostNames` is on) your machines' host names are never sent.

## MITRE ATT&CK

Malanta's feed carries no ATT&CK data of its own; the solution maps each alert from what Malanta observed and what the event shows:

- Every alert carries the **pre-attack origin**: Resource Development (Acquire or Compromise Infrastructure, T1583/T1584) or, for inbound activity, Reconnaissance (Active Scanning T1595, Phishing for Information T1598).
- It also carries the **tactic of the event itself** where there is one: Initial Access for inbound email (T1566) and sign-ins (T1078), Lateral Movement for links in internal email (T1534), Command and Control (T1071) when an IOC is contacted.
- **Direction** (inbound, outbound, internal) and, for email, the match (link, sender domain, recipient domain) choose the techniques. The **class** changes urgency, not the pre-attack origin: IOC adds Stage Capabilities (T1608) and Command and Control on contact.

| Rule and direction | IOPA | IOC adds |
|---|---|---|
| DNS query, or connection to Malanta (outbound) | Resource Development T1583, T1584 | T1608; Command and Control T1071 |
| Connection from a Malanta IP (inbound) | Reconnaissance T1595; T1583, T1584 | |
| Email received with a Malanta link or from a Malanta domain | Reconnaissance T1598; T1583, T1584 (T1608 for links); Initial Access T1566 | |
| Link in internal email | T1608; Lateral Movement T1534 | |
| Link in outbound email | Compromise Accounts T1586 (Low severity: often a user forwarding a report) | |
| Email sent to a Malanta domain | T1598; T1583, T1584; T1566 (High severity) | |
| Sign-in from a Malanta IP | Initial Access T1078; T1583, T1584 | |

Each rule template lists every tactic and technique its alerts can carry, so the MITRE ATT&CK page shows the rule's full coverage; each alert carries only the ones that apply to it.

## Configuration

- **Rules**: thresholds are `let` statements at the top of each query (telemetry window, `excludeStale`, `ingestionDelay`). The matching rules match events by when they reached the workspace, so an event logged up to `ingestionDelay` (default 1 hour) late is still matched, once.
- **Allowlist**: add domains or IPs to the `MalantaAllowlist` watchlist, with an optional `ExpiresOn` date.
- **Incident grouping**: the matching rules group alerts for domains of the same Malanta cluster into one incident for a day (custom detail `ClusterKey`; a domain without a cluster groups by itself). Change it in each rule's incident settings.
- **Retention**: rows older than the workspace retention disappear from hunting and the workbook. Keep `ThreatIntelIndicators` and `ThreatIntelObjects` for at least as long as you want to hunt back (180 days matches the parsers' default).

## Permissions

| Component | Needs |
|---|---|
| Threat Intelligence - TAXII connector | Microsoft Sentinel Contributor on the workspace (to add the TAXII server) |
| Playbooks (managed identity) | Microsoft Sentinel Responder (resource group; not Malanta-EnrichIndicator), Log Analytics Reader (workspace), Key Vault Secrets User (vault), Monitoring Metrics Publisher (audit data collection rule). All assigned by the playbook templates. |
| Preventive response | Defender for Endpoint `Ti.ReadWrite.All` application permission, granted with `Grant-MdePermission.ps1` |
| Automation rules running playbooks | Microsoft Sentinel's Playbook permissions on the playbooks' resource group: Microsoft Sentinel Automation Contributor for Microsoft Sentinel's service principal (Azure Security Insights), plus Logic App Contributor and Website Contributor for Microsoft's UnifiedActions service principal, which runs playbooks from the Defender portal. The setup form grants both; without the second, the Defender portal marks the playbooks **Missing permissions**. |

## Rotating the API key

To replace your Malanta API key (on a schedule, or if it may have leaked), update the two places that hold it: Microsoft Sentinel's TAXII connector, which uses it to read the feed, and the Key Vault secret that the playbooks use to call the Malanta data API. Then ask Malanta to revoke the old key.

**With the setup form** (both places at once): run it again (`Setup/readme.md`) with the new key, the same resource group and Key Vault choice as before, and **Add the Malanta TAXII server** ticked. Clear the other parts (analytics rules, workbook, playbooks, automation rules) so they aren't reset. Choose **Import indicators: At most one day old**: saving the TAXII server entry again re-reads that window.

**By hand:**
1. **TAXII connector**: in **Data connectors** -> **Threat Intelligence - TAXII** -> **Open connector page**, delete the Malanta TAXII server and add it again with the same settings and the new key as the password, with **Import indicators** set to **At most one day old**. The indicators already in threat intelligence stay, so nothing needs reloading.
2. **Playbooks**: in the Key Vault (`kv-malanta-<unique>`, or your own), open **Secrets** -> `malanta-api-key` -> **New Version** and paste the new key. The playbooks read the latest version on every run; nothing else changes.

## Cost

Cost depends on how often Malanta observes infrastructure, because every new observation is a new indicator version.

Measured row sizes:
- indicator: about 1.19 KB
- relationship: about 0.40 KB

| Component | Volume |
|---|---|
| New versions each day | (indicator versions per day) x 1.19 KB: typically about 0.2 GB, up to about 1 GB on days with many re-observations. Plan for 0.2-1 GB per day and check the workbook's Operations tab. |
| Threat intelligence database re-copy | Every indicator the database holds, every 7-10 days: about 2 GB per round with the whole active feed loaded (estimate) |
| First load | See "First load and the 14-day window" |
| Re-reads by the TAXII connector (see "Known limitations") | Every poll may store again everything added since the connector's start date: about 40 MB per poll for a one-day window in testing, growing as the window grows: about 1 GB a day at hourly polling. Poll once a day and keep the start date recent. |
| Playbook audit table | negligible |
| Playbooks | Azure Logic Apps (Consumption) actions and Key Vault secret reads, billed per run |

Threat intelligence rows are billed like other analytics data in the workspace.

## Troubleshooting

| Symptom | Check |
|---|---|
| Feed health incident "No Malanta page read" | The Malanta TAXII server entry exists in **Threat Intelligence - TAXII**, with the API root, collection and API key above; the workspace daily cap isn't reached. |
| "The TAXII connector reads the feed, but no new Malanta indicators arrive" | Malanta published nothing new for three days; contact Malanta support. |
| No alerts although indicators exist | `MalantaIndicators()` returns active indicators; confirm telemetry exists for the rule. |
| Playbook comment says "lookup did not return a verdict (HTTP 4xx)" | 422: not a registrable domain. 403: the API key in Key Vault is wrong or expired. |

## Known limitations

- **Re-reads by Microsoft Sentinel's TAXII connector.** In testing against Malanta's feed (November 26, 2026), the Threat Intelligence - TAXII connector read the feed completely on every poll but didn't move its start date forward: each poll stored again everything added since the start date it was configured with. Detection isn't affected: the solution counts each indicator once. Ingestion volume is: it grows with each poll and with each daily publication until the start date is renewed. Until this is resolved:
  - set **Polling frequency** to **once a day**;
  - watch the workbook's **Operations** tab (indicator rows per day) and keep a workspace daily cap;
  - when the volume grows, remove the Malanta TAXII server entry and add it again with **Import indicators** set to **At most one day old**: that renews the start date (the threat intelligence database keeps what it already has).
- **Clusters as ids.** Microsoft Sentinel doesn't store STIX intrusion-sets. Malanta's clusters arrive only through the relationships that point to them, and the Intel explorer lists such a relationship with the raw `intrusion-set--...` id and no object type. The solution labels clusters by id; the enrichment playbook and the workbook's **Look up** tab add each cluster's type and members.
- **Edits in the Intel explorer.** Malanta indicators can be edited and tagged there like any other feed's, but the portal requires an expiry date to save an edit, and an edited indicator stops matching on that date.
- **Daily publication.** Malanta publishes the feed once a day. A poll that is reading the feed while Malanta republishes it (around 23:00 UTC) can miss rows, which then arrive the next time Malanta observes that infrastructure.
- **Cluster links and their indicators arrive separately.** Malanta delivers a cluster link when the cluster changes and an indicator when Malanta observes it again, so a new workspace can hold links whose indicators it hasn't received yet (and the other way round). Until both are present, such a match is grouped into an incident by its indicator rather than its cluster, and doesn't count toward "several domains of one cluster". The enrichment playbooks read each indicator's clusters from the Malanta data API, so their comments are complete either way, and the workbook's **Clusters** tab shows the clusters (and the members listed) of every domain they looked up.
- **Observable types.** The feed carries domains today. The analytics rules also match IP indicators (planned as a separate Malanta feed). The parsers recognize URL and file-hash indicators, but no rule matches them.
- **Lead time and MTTP.** Malanta's first-observed times start on July 7, 2026, so lead time and Mean Time to Preempt are understated for infrastructure observed before then.
- **Not included yet:** organization-targeted Platform threats and exposures (a later release).

## Removing the solution

1. In **Threat Intelligence - TAXII**, delete the Malanta TAXII server entry.
2. In **Automation**, delete the "Malanta - ..." automation rules; in **Analytics**, the Malanta rules.
3. Remove the Defender for Endpoint indicators the response playbook created: add `Malanta-RollbackBlock` to their incidents, or delete them in the Defender portal (**Settings** -> **Endpoints** -> **Indicators**).
4. Delete the three playbooks, their `azuresentinel-Malanta-*` connections, `dcr-malanta-playbook-audit`, the saved workbook, and the role assignments the setup made on the resource group. A Key Vault the setup created (`kv-malanta-<unique>`) stays soft-deleted for 90 days after deletion (purge protection).
5. In **Content hub**, uninstall Malanta Pre-Attack Intelligence & Prevention.

## Support

Malanta, Partner tier support: support@malanta.ai.
