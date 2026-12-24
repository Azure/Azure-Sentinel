# Elliot by Vision for Microsoft Sentinel

Vision is the ground-truth layer for agentic security: live intelligence on the infrastructure behind every IP, domain and certificate, and **Pulse Signal**, which flags attack infrastructure before conventional indicators exist. This solution brings **Elliot**, Vision's AI analyst, into Microsoft Sentinel: every new incident gets a triage verdict, the infrastructure class behind it and a dated assessment comment, and the Vision feeds you connect through the Vision Feeds data connector are matched against your network sessions, DNS resolutions and sign-ins.

## What is in the solution

| Content | Name | What it does |
|---|---|---|
| Data connector | Vision Feeds | Imports the Vision feeds you choose into `ThreatIntelIndicators` with your Vision API key: each feed is read in full when you add it and then once a day. Feeds are added and deleted one at a time from the connector page. Codeless, hosted by Microsoft Sentinel; nothing to deploy. |
| Playbook | `Elliot-Triage` | On incident creation (and on a manual run, or when alerts are added and something material changed): sends the incident to Elliot for a **triage verdict** (True positive / False positive / Needs review, confidence, explanation), looks up every public IP and domain entity, writes the labels `Vision: <verdict> (<confidence>)` and up to two class labels (`Vision: C2 (Sliver)`, `Vision: Anonymizer (NordVPN)`, `Vision: Halo (Cloudflare)`, ...), and one dated comment with the entity table and the **Open in Elliot** link. Never closes an incident; never changes severity unless enabled. Identity values are stripped or masked before sending (limits apply; see the install guide). |
| Playbook | `Elliot-Ask` | On a comment that mentions `@Elliot`: sends the question and the earlier comments to Elliot and writes the answer back as a comment, in the Azure portal and in the Defender portal. Only writes comments. Known identity values are masked before sending and put back in the answer. |
| Watchlist | `VisionFeeds` (Vision Feeds) | Which Vision feeds raise alerts: one row per feed by its exact name, `Detect` true or false. Pulse Signal, C2 and High Risk Domains alert by default; the other managed feeds are context only. Edited in Microsoft Sentinel; read by the rules on every run. When it is empty, the three default feeds alert. |
| Watchlist | `VisionInfrastructureContext` | The customer's own classification of addresses and ranges (corporate egress, partner, CDN, VPN concentrator, public resolver) with approval and expiry columns; read by the enrichment and the hunting queries. |
| Analytic rule | Vision - network contact with flagged infrastructure (ASIM Network Session) | Hourly match of ASIM network sessions against the indicators of the feeds marked Detect; High for allowed outbound contact, Low for blocked, Medium otherwise. |
| Analytic rule | Vision - DNS resolution of flagged domain (ASIM DNS) | Hourly match of ASIM DNS queries against the domain indicators of the feeds marked Detect; the alert carries client, count and answers. |
| Analytic rule | Vision - sign-in from flagged infrastructure (Entra ID) | Hourly match of interactive and non-interactive sign-ins; High on success, Medium on failure. |
| Hunting query | Location incidents with relay context, for analyst review | Review candidates where the only signal is relay context (commercial VPN, residential proxy, iCloud relay). |
| Hunting query | Sign-ins from infrastructure in the context watchlist | Tuning aid for the context watchlist (exact IP and IPv4 CIDR, both sign-in tables). |
| Hunting query | Retrospective match of newly imported indicators | 30-day query: sessions that touched an indicator before it was imported into this workspace. |
| Workbook | Elliot by Vision | Today, Intelligence, Hunt, Outcomes, Health. |

## How it works

**Triage.** The playbook sends the incident context (title, alert names and descriptions, entity values, custom details, our earlier assessments and the analysts' comments) to Elliot; identity values are masked first. Elliot's verdict and the infrastructure classes of the entities are shown side by side: a benign relay entity never clears an incident that also contains C2 evidence, and a False positive verdict against risky infrastructure is shown as a conflict.

**Re-assessment.** When alerts are added to an incident, the playbook re-assesses it only if something material changed since Elliot's last assessment: a new alert type or a known type at a new severity, a new entity kind, a new host, account or mailbox, a new public IP address or a new domain, or a last assessment over 24 hours old. Otherwise the run ends without a lookup, an Elliot call or a new comment, and Elliot's last assessment stands. A manual run always re-assesses. The playbook remembers what it assessed in a hidden marker inside its own comment, so there is nothing to configure or store elsewhere. With the Health view's diagnostics on, the workbook shows how many re-assessments ran and why, and how many were skipped.

**When Elliot cannot assess an incident.** The playbook writes a **Not assessed** comment with the reason (for example `HTTP 401`, a wrong API key) and keeps the earlier verdict label, marked `stale`. It is tried again when an added alert brings something new, or when you run the playbook on the incident.

**Ask Elliot.** Write `@Elliot` and a question as a comment on an incident Elliot has assessed (`@Elliot why this verdict?`, `@Elliot give me a KQL query for this address`). The `Elliot-Ask` playbook adds the answer as a comment, usually within half a minute. Follow-up questions work, because the earlier comments are sent along. When Elliot cannot answer, the comment says why.

**Detection text.** Alerts are listed newest first, and repeats of the same alert are shown once with a count and their newest and oldest times, so new alerts are not lost when an incident has many.

**Feeds.** Vision publishes its feeds on a TAXII 2.1 server, one collection per feed. The **Vision Feeds** data connector reads the feeds you add with your Vision API key, each as its own connection, in full when you add it and then once a day, and writes the indicators to `ThreatIntelIndicators` (`SourceSystem` Vision). Indicators that leave a feed arrive revoked. The Microsoft Sentinel **Threat Intelligence - TAXII** connector also works (API root `https://api.visionheight.com/taxii2/root/`, one connector per feed, your Vision account e-mail and API key). The rules recognise a feed by the STIX identity it carries (`created_by_ref`, derived from the feed name), whichever connector brought it, and alert only on the feeds marked `Detect` in the `VisionFeeds` watchlist; a feed you connect but do not mark is context (used by the hunts and the workbook) without alerts. `Detect` applies to this solution's rules only: other rules that read `ThreatIntelIndicators` can match any connected feed, context feeds included. In Microsoft's Threat Intelligence solution these are the IP rules for DeviceNetworkEvents, Duo Security and Workday; if you use them, add `| where SourceSystem != 'Vision'` to their indicator query, or connect only the feeds you want them to match.

**Detection.** The three rules run hourly over a contiguous 60-minute ingestion window (rows ingested between 75 and 15 minutes before the run, looked up to 3 hours back by event time so late-arriving rows are not lost), deduplicate alerts by the set of source events, create one alert per match and group incidents by the flagged entity.

## Install

**Before you start.**
- **Know your workspace.** Every step below happens in **one** Microsoft Sentinel workspace: the one whose logs you want matched. Note its name and resource group. If you have several workspaces, check at every step that this is the workspace you are in.
- **Defender portal (security.microsoft.com).** It shows the primary workspace by default. Where several are connected, a workspace selector appears at the top of the Microsoft Sentinel pages.
- **Azure portal (portal.azure.com).** Microsoft Sentinel opens with a list of workspaces: open yours. The selected workspace is shown under the page title.
- **Which portal for which step.** Every step can be done in either portal; both paths are given.

| Step | What | Defender portal | Azure portal |
|---|---|---|---|
| 0 | Install **Elliot by Vision** from Content Hub. It lists Microsoft's Threat Intelligence solution as a dependency (in the Defender portal it is not ticked): you need it only for the Threat Intelligence - TAXII connector, not for Vision Feeds. | Microsoft Sentinel > Content management > **Content hub** | Microsoft Sentinel > your workspace > Content management > **Content hub** |
| 1 | **Add the feeds.** Open the **Vision Feeds** connector, select **Add feeds**, pick the feeds (Pulse Signal and C2 are the place to start; the page lists every feed), paste your Vision API key and click Connect. Each feed gets its own row in the connector's table: add more later with **Add feeds**, stop one with **Delete** in its row's menu (it is deleted at once, without a confirmation), and change the key by adding the same feeds again with the new key. Indicators appear within about 15 minutes. High Risk Domains and Halo carry millions of indicators and are read in full every day: check the ingestion cost first. | Microsoft Sentinel > Configuration > **Data connectors** > Vision Feeds > Open connector page | Microsoft Sentinel > your workspace > Configuration > **Data connectors** > Vision Feeds > Open connector page |
| 2 | **Allow playbooks** in the resource group where the playbook will live (use the workspace's resource group). Allow about 5 minutes before step 3: until the permission applies, Create playbook fails with "Missing required permissions for Microsoft Sentinel on the playbook resource". | Microsoft Sentinel > Configuration > **Automation** > **Configure permissions** > tick the resource group > Apply. Or, in the Azure portal: open the resource group > Access control (IAM) > Add role assignment > **Microsoft Sentinel Automation Contributor** > assign it to the **Azure Security Insights** app | Microsoft Sentinel > your workspace > Configuration > **Settings** > Settings tab > **Playbook permissions** > Configure permissions > tick the resource group > Apply |
| 3 | **Create the triage playbook.** Open the **Elliot by Vision - Incident Triage** template (it creates the playbook `Elliot-Triage`), click Create playbook, choose the **workspace's resource group**, paste the Vision API key and enter the **workspace name** in `SentinelWorkspaceName`. The template then grants the playbook's managed identity the **Microsoft Sentinel Responder** role on the workspace (you need Owner or User Access Administrator there) and creates the two automation rules that run it (incident created; incident updated with alerts added). | Microsoft Sentinel > Configuration > **Automation** > **Playbook templates** > Elliot by Vision - Incident Triage > Create playbook | Microsoft Sentinel > your workspace > Configuration > **Automation** > **Playbook templates** > Elliot by Vision - Incident Triage > Create playbook |
| 3b | **Create the question playbook** (optional). Same steps with the **Elliot by Vision - Ask Elliot** template (it creates `Elliot-Ask`): same resource group, API key and workspace name. It creates one automation rule (incident updated with a comment added). Each question counts as one Elliot triage in your Vision account's monthly limit. | Microsoft Sentinel > Configuration > **Automation** > **Playbook templates** > Elliot by Vision - Ask Elliot > Create playbook | Microsoft Sentinel > your workspace > Configuration > **Automation** > **Playbook templates** > Elliot by Vision - Ask Elliot > Create playbook |
| 4 | **Enable detection** once indicators have arrived: open each of the three **Vision -** rule templates and create the rule. To change which feeds alert, edit the `VisionFeeds` watchlist (Configuration > Watchlist). | Microsoft Sentinel > Configuration > **Analytics** > Rule templates | Microsoft Sentinel > your workspace > Configuration > **Analytics** > Rule templates |

**If the feeds do not connect.** The connector page does not always say why. In the Azure portal, open the workspace's resource group > **Deployments** and look at the deployment whose name starts with `DataConnector-VisionFeedsCCF`: `401` means the API key was not accepted (paste it again without spaces).

If the playbook must live in a different resource group from the workspace, leave `SentinelWorkspaceName` empty in step 3. Then:
- Grant the playbook's managed identity **Microsoft Sentinel Responder** on the **workspace**: the workspace's Access control (IAM), not the Logic App's.
- Create the two automation rules yourself: Automation > Create > Automation rule. One on incident created, one on incident updated with alerts added, each with the action Run playbook Elliot-Triage.

## Upgrading

Updating the solution in Content Hub updates its templates, not a playbook you already created from them. To move an existing **Elliot-Triage** to the new version:

1. Microsoft Sentinel > Content hub > **Elliot by Vision** > **Update** (Azure portal or Defender portal).
2. Microsoft Sentinel > Configuration > **Automation** > **Playbook templates** > Elliot by Vision - Incident Triage > **Create playbook**, with the **same playbook name and resource group** as before, the Vision API key and the same parameter values. The deployment replaces the playbook in place and keeps its managed identity, its connection and the two automation rules.
3. If the deployment reports **RoleAssignmentExists**, the playbook was still updated: the Microsoft Sentinel Responder role was granted earlier under another name. Nothing else is needed; to avoid the message next time, set `GrantSentinelResponder` to `false`.

**Elliot-Ask** is new in 3.2.3: create it as in step 3b, after Elliot-Triage is on 2.13.0. Elliot recognises the accounts of an incident in a question only if the incident was assessed by 2.13.0 or later; for an older one, run Elliot-Triage on it once.

Check the version in the Logic App's **Tags** (`hidden-SentinelTemplateVersion`).

**Vision Feeds connected before 3.2.3** keep running after the update and appear in the connector's table as rows without a feed name. Delete those rows and add the same feeds again with **Add feeds**; until you do, a feed you add again is read twice. The data connector, rules, hunting queries, watchlists and workbook come from the solution itself; rules you created from a template show **Update** in Analytics > Rule templates when their template changed.

## Requirements

- A Vision account and API key (the playbook and the Vision Feeds connector call `https://api.visionheight.com`).
- A Microsoft Sentinel workspace, in the Defender portal or in the Azure portal.
- For the network and DNS rules: the ASIM parsers (`_Im_NetworkSession`, `_Im_Dns`) and a source feeding them. For the sign-in rule: Entra ID sign-in logs. A rule whose source tables are absent stays disabled and is reported by the install.
- Workbook Health view: WorkflowRuntime diagnostics on the Elliot-Triage Logic App (optional).

## Privacy

- The API key is stored only as a secure Logic Apps parameter and in the Vision Feeds connector configuration (Azure never shows it again); every playbook action that carries it has secure inputs and outputs.
- Elliot triage sends incident context to Vision over TLS: title, alert names and descriptions, entity values, custom details, comments. Names, user principal names, e-mail addresses and directory ids of identity entities are removed and a stable reference replaces each identity; every known identity value is masked wherever it appears in the request, as written, in lower case and in upper case (a value with quotes, backslashes or line breaks included). The masking works inside the text values of the request only: each value that contains an identity is decoded, the identity replaced and the value encoded again, so field names, numbers, booleans and the structure of the request are never changed. Limits: up to 150 identities per incident, values of 4 or more characters; plain numbers are left alone. The incident's links in the Microsoft Sentinel and Defender portals, and each alert's portal link, are sent so Elliot can link back to the detection; they open only for users signed in to your tenant. Elliot-Ask sends the incident id, the question and up to 20 earlier comments, masked in the same way (the incident's accounts, mailboxes and mail messages, its owner and the comment authors); a name that is not an entity of the incident is sent as written. Set `ElliotTriage` to `false` to keep incident content inside the tenant (IP and domain lookups only, no verdict).
- Elliot never closes an incident and never changes severity unless `ChangeSeverity` is enabled.

## Which portal?

Microsoft Sentinel runs underneath both portals. In the Defender portal the labels are in the incident header and the comment in the **Activities** tab; in the Azure portal the comment is in the Activity log. The Defender portal does not show a new comment by itself: select **Refresh** in the Activities tab to see Elliot's answer. The Defender portal scores incidents with its own model and merges incidents by its own logic; the re-assess automation rule keeps the assessment current when alerts are added. Running a playbook on an alert or an entity by hand is not supported in the Defender portal; incident-level runs are.

## Support

support@vision.security, https://www.vision.security/
