# CTM360 - Enrich incident

Shows on a Microsoft Sentinel incident where CTM360 stands with it. The playbook changes nothing in CTM360.

- **CyberBlindspot incidents:** one comment with the status, the severity, the course of action, the five latest steps with their time in UTC, and a link. The status *Member Feedback* is shown as *Waiting for you*.
- **Other CTM360 findings,** such as HackerView issues and imitated domains: a link in the same comment.
- **Incident tasks:** one task for each different next step in the CTM360 alerts. A second run does not add a task whose title is already there. If you delete a task, the next run adds it again.

Each run adds a new comment with the current state. The comment shows up to 10 CyberBlindspot incidents and 20 other findings.

## Before you start

1. Get a CTM360 API key.
2. Turn on the analytic rules of CTM360 solution 3.2.2 or later. If you created a rule from an earlier version, update it: the playbook reads the CTM360 ID and the next step from the alert.

## Deploy

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FCTM360%2FPlaybooks%2FCTM360-EnrichIncident%2Fazuredeploy.json)
[![Deploy to Azure Gov](https://raw.githubusercontent.com/Azure/azure-quickstart-templates/master/1-CONTRIBUTION-GUIDE/images/deploytoazuregov.svg?sanitize=true)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FCTM360%2FPlaybooks%2FCTM360-EnrichIncident%2Fazuredeploy.json)

| Parameter | Description |
|---|---|
| **PlaybookName** | Name of the playbook. Default: `CTM360-EnrichIncident` |
| **CTM360_API_Key** | Your CTM360 API key |

If you create the playbook from **Playbook templates**, the last page of the wizard shows the key in plain text, so do not share your screen there.

If you connect several CTM360 accounts, deploy the playbook once for each account, with its own name and key.

## After you deploy

1. Give the managed identity of the playbook the **Microsoft Sentinel Responder** role on the resource group of the workspace.
2. In Microsoft Sentinel, open **Settings** > **Playbook permissions** and give Microsoft Sentinel access to the resource group of the playbook.
3. Give each person who runs the playbook by hand the **Microsoft Sentinel Responder** role on the resource group of the workspace, and the **Microsoft Sentinel Playbook Operator** role on the resource group of the playbook.
4. Open an incident and choose **Actions** > **Run playbook**. To run it for each new incident, create an automation rule with the trigger **When incident is created**. The playbook does nothing when a rule with the trigger **When incident is updated** starts it, because its own comment would start it again.
