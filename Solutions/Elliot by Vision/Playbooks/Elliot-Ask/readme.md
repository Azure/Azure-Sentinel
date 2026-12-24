# Elliot-Ask

Ask Elliot, Vision's AI analyst, about an incident without leaving it: write `@Elliot` and your question as an incident comment, and the answer appears as a new comment. For example:

- `@Elliot what is the main reason for this verdict?`
- `@Elliot is 203.0.113.10 a residential proxy?`
- `@Elliot give me a KQL query to find other users who signed in from this address`

Elliot answers from its assessment of the incident, Vision's intelligence on the infrastructure involved and the incident's earlier comments, so follow-up questions work.

## Quick Deployment

Set `SentinelWorkspaceName` to your workspace (in this playbook's resource group) and the template also grants the playbook's managed identity Microsoft Sentinel Responder on the workspace and creates the automation rule that runs the playbook when a comment is added to an incident.

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FElliot%20by%20Vision%2FPlaybooks%2FElliot-Ask%2Fazuredeploy.json)
[![Deploy to Azure Gov](https://aka.ms/deploytoazuregovbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FElliot%20by%20Vision%2FPlaybooks%2FElliot-Ask%2Fazuredeploy.json)

## Prerequisites

1. A Vision API key (https://www.vision.security), on an account with Elliot triage enabled. Each question counts as one Elliot triage in the account's monthly limit. The key is stored as a secure workflow parameter; the call that carries it has secure inputs and outputs, so it never appears in run history.
2. The **Elliot-Triage** playbook, version 2.13.0 or later, running in the same workspace with a key of the same account. Elliot answers about incidents it has assessed.
3. A Microsoft Sentinel workspace and permission to assign roles on it (Owner or User Access Administrator) for the post-deployment steps.

## Post-deployment

1. With `SentinelWorkspaceName` set, nothing else is needed. The playbook needs the same **Playbook permissions** on its resource group as Elliot-Triage (Microsoft Sentinel > Settings > Playbook permissions).
2. Without `SentinelWorkspaceName` (or with `GrantSentinelResponder` false): grant the playbook's system-assigned managed identity the **Microsoft Sentinel Responder** role on the workspace, under the workspace's Access control (IAM), not the Logic App's; and create the automation rule yourself: **When incident is updated**, conditions **Comments - Added** and **Updated by - Does not equal - Playbook**, action **Run playbook**, this playbook.
3. On an incident Elliot has assessed, add the comment `@Elliot why this verdict?`. The answer usually appears within half a minute. In the Defender portal comments are under **Activities**: select **Refresh** to see the answer. In the Azure portal they are in the Activity log.

## How it behaves

- Only comments that contain `@Elliot` (in any case, as a word of its own) are sent; other comments end the run at once. Comments written by playbooks are ignored.
- Each question gets one answer. The answer quotes the question, so it is clear what was asked when several people ask at once.
- The question and up to 20 earlier comments are sent, 4,000 characters of each.
- Up to five questions are answered in one run, and five runs work at a time; more are queued.
- When there is no answer, the comment says why: the incident was not assessed yet, Elliot is not enabled for the account or its monthly limit was reached, the API key was rejected, or a temporary problem.
- A question the playbook missed (for example while it was turned off) is answered when you run the playbook on the incident by hand; it looks back 24 hours.
- The playbook only writes comments. It never changes the incident, its labels, severity or status, and Elliot cannot change a verdict from a question.

## What is sent

The incident's id, the question and the earlier comments. Identity values are masked first, as in Elliot-Triage: every known name, user principal name, e-mail address and directory id of the incident's accounts, mailboxes and mail messages, of its owner and of the comment authors is replaced by a reference, as written, in lower case and in upper case. The names are put back only in the answer, inside your workspace. If the incident's entities cannot be read, nothing is sent. Limits: up to 150 identities per incident, values of 4 or more characters; plain numbers are left alone, and a name that is not an entity of the incident is sent as written.

## Parameters

| Parameter | Default | Notes |
|---|---|---|
| `PlaybookName` | `Elliot-Ask` | the comment author reads "playbook - Elliot-Ask" |
| `VisionApiKey` | - | securestring |
| `VisionBaseUrl` | `https://api.visionheight.com` | |
| `SentinelWorkspaceName` | empty | when set (workspace in this resource group), the Responder role is granted and the automation rule is created |
| `GrantSentinelResponder` | `true` | set `false` if the role is already granted |
| `InitialState` | `Enabled` | deploy Disabled when roles are granted after deployment, then enable |
