# Elliot-Triage

Sends every new Microsoft Sentinel incident to Elliot, Vision's AI analyst, for a triage verdict, labels the incident with the verdict and the infrastructure class behind it, and writes a dated assessment comment with an entity table and a link to the incident in Elliot.

## Quick Deployment

Set `SentinelWorkspaceName` to your workspace (in this playbook's resource group) and the template also grants the playbook's managed identity Microsoft Sentinel Responder on the workspace and creates the two automation rules that run the playbook: when an incident is created and when alerts are added to it.

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FElliot%20by%20Vision%2FPlaybooks%2FElliot-Triage%2Fazuredeploy.json)
[![Deploy to Azure Gov](https://aka.ms/deploytoazuregovbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FElliot%20by%20Vision%2FPlaybooks%2FElliot-Triage%2Fazuredeploy.json)

## Prerequisites

1. A Vision API key (https://www.vision.security). The key is stored as a secure workflow parameter; every call that carries it has secure inputs and outputs, so it never appears in run history.
2. A Microsoft Sentinel workspace and permission to assign roles on it (Owner or User Access Administrator) for the post-deployment steps.

## Post-deployment

1. Make sure Microsoft Sentinel may run playbooks in this resource group: Microsoft Sentinel > Settings > Playbook permissions (the Azure Security Insights service principal receives Microsoft Sentinel Automation Contributor; you can also assign that role on the resource group's Access control (IAM)). Do this before deploying with `SentinelWorkspaceName` set and allow about 5 minutes for it to apply: until then the automation rules fail with "Missing required permissions for Microsoft Sentinel on the playbook resource".
2. Without `SentinelWorkspaceName` (or with `GrantSentinelResponder` false): grant the playbook's system-assigned managed identity the **Microsoft Sentinel Responder** role on the workspace, under the workspace's Access control (IAM), not the Logic App's; and create the automation rules yourself: **When incident is created**, action **Run playbook**, this playbook, plus a second rule on **When incident is updated** (alerts added).
3. Open a new incident: the labels (for example `Vision: C2 (Sliver)`, `Vision: True positive (high)`) and the Elliot comment appear within about a minute. In the Defender portal the comment is under Activities; in the Azure portal under Activity log.

## What the playbook writes

- Labels: one verdict label `Vision: <True positive | False positive | Needs review> (<low | moderate | high>)` and up to two infrastructure class labels with the real name: `Vision: C2 (Sliver)`, `Vision: Exploit attempts (<CVE or product>)`, `Vision: Noisy scanner (<scanner>)`, `Vision: Scanner`, `Vision: Tor exit`, `Vision: Anonymizer (<vendor>)`, `Vision: Residential proxy (<provider>)`, `Vision: Datacenter proxy (<vendor>)`, `Vision: Halo (<owner>)`, `Vision: High-risk (<owner>)`, `Vision: High-risk domain`, `Vision: Approved exception`. When nothing can be assessed: `Vision: Nothing to assess`; when Elliot cannot be reached: `Vision: Elliot unavailable`, or the earlier verdict label kept with `stale` added.
- Identity data is reduced before the triage request (masking has limits, see the install guide): identity entities (Account, Mailbox, MailMessage, SubmissionMail) are sent without names, UPNs, e-mail addresses or directory ids and carry a stable reference instead; the owner is reduced to "assigned", comment authors to "analyst" / "automation"; every identity value the incident knows is masked wherever it appears in the request, as written, in lower case and in upper case (a value with quotes, backslashes or line breaks included). The masking works inside the text values of the request only: each value that contains an identity is decoded, the identity replaced and the value encoded again, so field names, numbers, booleans and the structure of the request are never changed. Limits: up to 150 identities per incident, values of 4 or more characters; plain numbers are left alone.
- Alerts added to an incident re-run the playbook only when something material changed since the last assessment (a new alert type or a known type at a new severity, entity kind, host, account, mailbox, public IP or domain, or a last assessment over 24 hours old); otherwise the run ends at once and the last assessment stands. A manual run always re-assesses. The playbook keeps what it assessed in a hidden marker inside its comment. The run's tracked properties `retriageDecision` and `retriageReason` record each decision.
- One comment per assessment (incident created, material change, manual Run playbook), each a dated assessment that stays on the incident: the verdict and confidence, Elliot's explanation, a table with one row per public IP or domain entity (entity, class, risk, owner, role and observation dates), the local outcome and the next step, and **Open in Elliot** (the incident in Elliot, by its Microsoft Sentinel incident id). Re-assessments see the earlier assessments, so the comments form a timeline. The playbook never closes an incident and never changes severity unless `ChangeSeverity` is set to true.
- When Elliot cannot assess an incident, the playbook says so: a **Not assessed** comment gives the reason (for example `HTTP 401`, a wrong API key) and the earlier verdict if there is one. If only Elliot failed and the lookups worked, the assessment comment is written without a verdict and carries the reason. Alerts added while the problem lasts do not repeat the Not assessed comment within 24 hours.
- Process command lines over 200 characters are sent to Elliot once each; every process entity shows the start of its command line and points to the full text. On an incident with many different long command lines each one is shortened (140,000 characters are shared between them).
- Eight incidents are assessed at a time per workspace; a larger burst queues (up to 100 waiting) and is worked through at that rate.

## Parameters

| Parameter | Default | Notes |
|---|---|---|
| `PlaybookName` | `Elliot-Triage` | the comment author reads "playbook - Elliot-Triage" |
| `VisionApiKey` | - | securestring |
| `VisionBaseUrl` | `https://api.visionheight.com` | |
| `SentinelWorkspaceName` | empty | when set (workspace in this resource group), the Responder role is granted and the two automation rules are created |
| `GrantSentinelResponder` | `true` | set `false` if the role is already granted |
| `ElliotTriage` | `true` | `false` keeps the incident text inside the tenant: only IP and domain lookups are made, no verdict |
| `AddTags` | `true` | |
| `ChangeSeverity` | `false` | observation mode by default |
| `MaxEntities` | `10` | IP entities and domain entities assessed per run (1-50) |
| `ElliotUrlBase` | `https://elliot.visionheight.com/?detection_id=` | base of the Open in Elliot link |
| `PortalPreference` | `both` | which portal the evidence links point to |
| `InitialState` | `Enabled` | deploy Disabled when roles are granted after deployment, then enable |

## Screenshots

![Designer](./images/designer.png)
![Comment in the Defender portal](./images/comment-defender.png)
