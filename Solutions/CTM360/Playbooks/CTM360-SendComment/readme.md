# CTM360 - Send comment

Sends a comment of a Microsoft Sentinel incident to the CyberBlindspot incidents and HackerView issues (Light Scan and DeepScan) behind it, and adds the answer of CTM360 as a comment. If CTM360 refuses a request or does not answer, the run also shows **Failed** in the run history of the playbook.

**Only a comment that begins with `#ctm360` is sent.** The word itself is removed. Every other comment stays in Microsoft Sentinel.

| You write | CTM360 receives |
|---|---|
| `#ctm360 Please take this site down.` | `Please take this site down.` |
| `Internal: ask #ctm360 tomorrow` | Nothing |

- Each comment is sent once, to every CTM360 ID in the incident. Before it sends anything, the playbook writes a comment with a *Reference* line, by which it knows what it has already handled. Do not delete that comment. To try again after a refusal, write a new comment.
- **Write in English.** CTM360 keeps only the letters A to Z. It removes all other letters, so the playbook does not send a comment that has letters of another script, such as Arabic, or accented letters. It tells you so on the incident.
- HackerView also keeps `. , ! ? ' - ( )`. CyberBlindspot keeps no punctuation marks. The playbook replaces what is not kept with a space, so a link such as `https://a.com` arrives as `https a com`. In CyberBlindspot, `don't` arrives as `dont`.
- **Where CTM360 shows it:** in CyberBlindspot, open the incident and select **Ask An Analyst**. In HackerView, open the details of the issue, then the **Activity** tab.
- A comment of more than 5000 characters is not sent.
- Everyone who can comment on an incident can send text to CTM360 in this way.
- One run handles up to 20 comments, oldest first. The next run handles the rest.
- Microsoft Sentinel allows 100 comments for each incident, and the playbook needs two of them for each run. If there is no room and a comment waits to be sent, it sends nothing, and the run shows **Failed** with the reason in the run history of the playbook.

## Before you start

1. Get a CTM360 API key that may change data.
2. Turn on the analytic rules **CyberBlindSpot - Phishing, Brand Abuse or Data Leak**, **CyberBlindSpot - Incident Waiting for Your Answer**, **HackerView - Security Issue on an Internet-Facing Asset** or **HackerView - High or Critical DeepScan Finding** of CTM360 solution 3.2.2 or later. If you created a rule from an earlier version, update it: the playbook reads the CTM360 ID from the custom details of the alert.

## Deploy

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FCTM360%2FPlaybooks%2FCTM360-SendComment%2Fazuredeploy.json)
[![Deploy to Azure Gov](https://raw.githubusercontent.com/Azure/azure-quickstart-templates/master/1-CONTRIBUTION-GUIDE/images/deploytoazuregov.svg?sanitize=true)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FCTM360%2FPlaybooks%2FCTM360-SendComment%2Fazuredeploy.json)

| Parameter | Description |
|---|---|
| **PlaybookName** | Name of the playbook. Default: `CTM360-SendComment` |
| **CTM360_API_Key** | Your CTM360 API key |

If you create the playbook from **Playbook templates**, the last page of the wizard shows the key in plain text, so do not share your screen there.

If you connect several CTM360 accounts, deploy the playbook once for each account, with its own name and key.

## After you deploy

1. Give the managed identity of the playbook the **Microsoft Sentinel Responder** role on the resource group of the workspace.
2. In Microsoft Sentinel, open **Settings** > **Playbook permissions** and give Microsoft Sentinel access to the resource group of the playbook.
3. Give each person who runs the playbook by hand the **Microsoft Sentinel Responder** role on the resource group of the workspace, and the **Microsoft Sentinel Playbook Operator** role on the resource group of the playbook.

**Run it by hand:** add a comment that begins with `#ctm360` to an incident, then choose **Actions** > **Run playbook**. If there is nothing to send, the playbook explains this once for each incident.

**Run it automatically:**

1. Open **Configuration** > **Automation**, then **Create** > **Automation rule**.
2. Enter a name, for example `Send comments to CTM360`.
3. **Trigger:** **When incident is updated**.
4. **Conditions:** set **Analytic rule name** to **Contains** and select the three rules named above. Then select **+ Add** > **Condition (And)**, and set **Comments** to **Added**.
5. **Actions:** **Run playbook**, then select this playbook. If it is not in the list, select **Manage playbook permissions** and give access to its resource group.
6. Select **Apply**.

In the Defender portal, Microsoft Sentinel can receive several quick changes of an incident as one update, up to 10 minutes later. The playbook then sends all comments that are still waiting. Its own comments start the rule again. Those runs send nothing and write nothing, unless more comments are waiting.
