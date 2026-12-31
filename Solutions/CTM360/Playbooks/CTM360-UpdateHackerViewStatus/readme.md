# CTM360 - Update HackerView issue status

Copies the status of a Microsoft Sentinel incident to the HackerView issues behind it (Light Scan and DeepScan), and adds the answer of HackerView as a comment.

| Microsoft Sentinel incident | HackerView status |
|---|---|
| Active | `investigating` |
| Closed, True Positive | `fixed` |
| Closed, Benign Positive | `acceptable_risk` |
| Closed, False Positive | `false_positive` |
| New, or closed as Undetermined | Nothing is sent |

Change the *HackerView_status* step of the playbook if your team uses other statuses. Close a true positive only once the issue is fixed.

Run the playbook by hand, not from an automation rule with the trigger **When incident is updated**: its own comment would start it again. Started in that way, it sends nothing and says so once on the incident.

If CTM360 refuses a request or does not answer, the run shows **Failed** in the run history of the playbook.

## Before you start

1. Get a CTM360 HackerView API key.
2. Turn on the analytic rule **HackerView - Security Issue on an Internet-Facing Asset** or **HackerView - High or Critical DeepScan Finding** of CTM360 solution 3.2.2 or later. If you created the rule from an earlier version, update it: the playbook reads the CTM360 ID from the custom details of the alert.

## Deploy

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FCTM360%2FPlaybooks%2FCTM360-UpdateHackerViewStatus%2Fazuredeploy.json)
[![Deploy to Azure Gov](https://raw.githubusercontent.com/Azure/azure-quickstart-templates/master/1-CONTRIBUTION-GUIDE/images/deploytoazuregov.svg?sanitize=true)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FCTM360%2FPlaybooks%2FCTM360-UpdateHackerViewStatus%2Fazuredeploy.json)

| Parameter | Description |
|---|---|
| **PlaybookName** | Name of the playbook. Default: `CTM360-UpdateHackerViewStatus` |
| **CTM360_API_Key** | Your CTM360 HackerView API key |

If you create the playbook from **Playbook templates**, the last page of the wizard shows the key in plain text, so do not share your screen there.

If you connect several CTM360 accounts, deploy the playbook once for each account, with its own name and key.

## After you deploy

1. Give the managed identity of the playbook the **Microsoft Sentinel Responder** role on the resource group of the workspace.
2. In Microsoft Sentinel, open **Settings** > **Playbook permissions** and give Microsoft Sentinel access to the resource group of the playbook.
3. Give each person who runs the playbook by hand the **Microsoft Sentinel Responder** role on the resource group of the workspace, and the **Microsoft Sentinel Playbook Operator** role on the resource group of the playbook.
4. Open an incident and choose **Actions** > **Run playbook**.
