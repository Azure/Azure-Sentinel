# CTM360 - Request takedown

Requests a CTM360 takedown for the CyberBlindspot incidents behind a Microsoft Sentinel incident, and adds the answer of CyberBlindspot as a comment. A takedown can use credits of your CTM360 subscription.

**A takedown can use credits of your CTM360 subscription.** Run this playbook by hand, not from an automation rule. If an automation rule with the trigger **When incident is updated** starts it, it sends nothing and says so once on the incident. A Microsoft Sentinel incident that groups several alerts requests one takedown for each CyberBlindspot incident in it.

CyberBlindspot only accepts incidents whose status is *Member Feedback*. For any other status the comment shows its refusal. A request that fails is not sent again automatically: check the incident in CyberBlindspot before you run the playbook a second time. If CTM360 refuses a request or does not answer, the run also shows **Failed** in the run history of the playbook.

A finding of the rule **CyberBlindSpot - Domain Imitating Your Brand** is a detection and has no CyberBlindspot incident yet. The playbook sends nothing for it. Open the link of the alert in CyberBlindspot and submit it there.

## Before you start

1. Get a CTM360 CyberBlindspot API key.
2. Turn on the analytic rules **CyberBlindSpot - Phishing, Brand Abuse or Data Leak** and **CyberBlindSpot - Incident Waiting for Your Answer** of CTM360 solution 3.2.2 or later. If you created a rule from an earlier version, update it: the playbook reads the CTM360 ID from the custom details of the alert.

## Deploy

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FCTM360%2FPlaybooks%2FCTM360-RequestTakedown%2Fazuredeploy.json)
[![Deploy to Azure Gov](https://raw.githubusercontent.com/Azure/azure-quickstart-templates/master/1-CONTRIBUTION-GUIDE/images/deploytoazuregov.svg?sanitize=true)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FCTM360%2FPlaybooks%2FCTM360-RequestTakedown%2Fazuredeploy.json)

| Parameter | Description |
|---|---|
| **PlaybookName** | Name of the playbook. Default: `CTM360-RequestTakedown` |
| **CTM360_API_Key** | Your CTM360 CyberBlindspot API key |

If you create the playbook from **Playbook templates**, the last page of the wizard shows the key in plain text, so do not share your screen there.

If you connect several CTM360 accounts, deploy the playbook once for each account, with its own name and key.

## After you deploy

1. Give the managed identity of the playbook the **Microsoft Sentinel Responder** role on the resource group of the workspace.
2. In Microsoft Sentinel, open **Settings** > **Playbook permissions** and give Microsoft Sentinel access to the resource group of the playbook.
3. Give each person who runs the playbook by hand the **Microsoft Sentinel Responder** role on the resource group of the workspace, and the **Microsoft Sentinel Playbook Operator** role on the resource group of the playbook.
4. Open an incident and choose **Actions** > **Run playbook**.
