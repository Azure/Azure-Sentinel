# Infoblox-IQ-for-TD-Insight-Status-Change

* [Summary](#Summary)
* [Status mapping](#Status-mapping)
* [When the status change cannot be applied](#Cannot-apply)
* [Prerequisites](#Prerequisites)
* [Deployment instructions](#Deployment-instructions)
* [Post-Deployment instructions](#Post-Deployment-instructions)
* [Limitations and known issues](#Limitations)

## Summary<a name="Summary"></a>

This playbook performs a **one-way status synchronization from Microsoft Sentinel to Infoblox IQ for Threat Defense**. When an analyst changes the status of an incident created from an Infoblox IQ for Threat Defense insight, the playbook:

1. Reads the insight ID(s) from the incident. The ID comes from the `InfobloxInsightID` entry in the alert **custom details**, which the Infoblox analytic rules always populate. Any `InfobloxInsightID:<id>` tags added by the **Infoblox-IQ-for-TD-Get-Insight-Details-API** playbook are read too and merged in, but they are not required.
2. Maps the Microsoft Sentinel status and classification to an Infoblox insight status (see [Status mapping](#Status-mapping)).
3. Resolves your Infoblox customer ID and reads the **current** status of each insight from Infoblox, so an insight that already has the target status is skipped.
4. Calls `PUT /api/v2/insights/status` once per insight, with an analyst comment that is stored in the insight's audit trail in Infoblox.
5. **On success**, calls `GET /api/v2/insights/{insight_id}` and ingests the latest insight into the custom ```InfobloxInsight``` table using the **Log Ingestion API**, so a new record carrying the new status appears in Microsoft Sentinel and in the **Infoblox SOC Insight Workbook**.
6. Adds the outcome (updated, already in sync, not synchronized or failed) as a comment on the incident.

The playbook can be run **manually** from an incident or **automatically** from an automation rule. Both use the same Microsoft Sentinel incident trigger.

## Status mapping<a name="Status-mapping"></a>

| Microsoft Sentinel status | Classification | Infoblox IQ for TD status |
|---|---|---|
| New | any | Needs Review |
| Active | any | In Progress |
| Closed | True positive | Resolved |
| Closed | Benign positive | Accepted Risk |
| Closed | False positive | False Positive |
| Closed | Undetermined | *No equivalent. See [When the status change cannot be applied](#Cannot-apply).* |

To change the mapping, edit the **Initialize_Status_Map** action in the Logic App designer. For an open incident, the key is the Microsoft Sentinel status (`New` or `Active`). For a closed incident, the key is `Closed` followed by the classification with no spaces, for example `ClosedTruePositive`.

## When the status change cannot be applied<a name="Cannot-apply"></a>

Infoblox accepts a change from any insight status to any other, so the only status the playbook cannot synchronize is one with no Infoblox equivalent:

| Situation | What the playbook does |
|---|---|
| The incident is **Closed with classification Undetermined**. Infoblox has no matching status. | Nothing is sent to Infoblox. A comment is added to the incident. The incident status is left as the analyst set it. |

If Infoblox rejects an update (for example an invalid API key or a service error), the playbook adds a comment containing Infoblox's error message and the run is marked **Failed**. The incident status is never changed by the playbook.

If the summary comment cannot be added to the incident (typically `Forbidden`, because the playbook's managed identity lacks the **Microsoft Sentinel Responder** role; see [Post-Deployment instructions](#Post-Deployment-instructions)), the run is also marked **Failed**. The Infoblox status change itself has already been applied by then.

If an incident carries several insight IDs, each insight is handled independently.

## Prerequisites<a name="Prerequisites"></a>

1. A valid Infoblox IQ for Threat Defense API Key with permission to update insight status.
2. An existing Log Analytics Workspace where the ```InfobloxInsight``` table will be created or updated.
3. Incidents must be created by one of the Infoblox IQ for Threat Defense analytic rules (API source or CDC source), which store the insight ID in the alert custom details. Deploying **Infoblox-IQ-for-TD-Get-Insight-Details-API** is not required for this playbook to find the insight.

## Deployment instructions<a name="Deployment-instructions"></a>

1. To deploy the Playbook, click the Deploy to Azure button. This will launch the ARM Template deployment wizard.
2. Fill in the required parameters:
    * Playbook Name: Enter the playbook name here
    * Infoblox API Key: Enter a valid Infoblox IQ for Threat Defense API key
    * Infoblox Base Url: Base URL of your Infoblox instance. Default is `https://csp.infoblox.com`
    * Workspace Name: Name of the Log Analytics workspace where the ```InfobloxInsight``` table will be created or updated

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FInfoblox%2FPlaybooks%2FInfoblox%20IQ%20for%20TD%20Insight%20Status%20Change%2Fazuredeploy.json) [![Deploy to Azure Gov](https://aka.ms/deploytoazuregovbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FInfoblox%2FPlaybooks%2FInfoblox%20IQ%20for%20TD%20Insight%20Status%20Change%2Fazuredeploy.json)

## Post-Deployment instructions<a name="Post-Deployment-instructions"></a>

### a. No manual authorization needed for log ingestion

This playbook uses **Managed Identity** for authentication with the Log Ingestion API. The deployment automatically:

1. Creates a Data Collection Endpoint (DCE) and Data Collection Rule (DCR)
2. Creates or updates the custom ```InfobloxInsight``` table in the Log Analytics Workspace
3. Assigns the Logic App's Managed Identity the 'Monitoring Metrics Publisher' role on the DCR

### b. Assign a role to comment on incidents

1. Go to **Log Analytics Workspace** → *select your workspace* → **Access Control** → **Add**
2. **Add role assignment**
3. Assignment type: Job function roles → add **Microsoft Sentinel Responder**
4. Members: select **Managed identity**, then add this Logic App
5. **Review + assign**

### c. Configure playbook permissions (required to run this playbook from an automation rule)

1. Go to **Microsoft Sentinel** → *select your workspace* → **Settings**
2. Select the **Settings** tab → **Playbook permissions** → **Configure permissions**
3. Select the resource group containing this playbook
4. Click **Apply**

### d. Run the playbook automatically (automation rule)

1. Go to **Microsoft Sentinel** → *select your workspace* → **Automation** → **Create** → **Automation rule**
2. Trigger: **When incident is updated**
3. Conditions (both are required):
    * **Title** **Contains** `Infoblox - IQ for TD Insight` (both Infoblox analytic rules produce incidents with this title prefix). You can use **Analytic rule name** instead to pick the specific rules.
    * **Status** **Changed**

   The **Status Changed** condition matters. Without it the rule also runs on unrelated updates such as a tag added by Get-Insight-Details, a new comment, or an owner change. The playbook would then compare Infoblox against an incident that has not changed status.
4. Actions: **Run playbook** → select this playbook
5. Save

Closing an incident with a classification changes the status, so the **Status Changed** condition also covers it. Changing only the classification of an already closed incident does not change its status and does not run the rule. Run the playbook manually in that case.

Bulk closing incidents from the incident queue fires the rule once per incident, so each matching insight is updated.

### e. Run the playbook manually on an incident

1. Go to **Microsoft Sentinel** → *select your workspace* → **Incidents**
2. Select an Infoblox incident and set its **Status** (and **Classification**, if closing)
3. In the right pane, click **Actions** → **Run playbook**
4. Click **Run** beside this playbook

Always change the status **before** running the playbook, because it reads the incident's current status and classification at run time.

## Limitations and known issues<a name="Limitations"></a>

1. **One-way only.** Status changes made in the Infoblox portal are not reflected in Microsoft Sentinel. The playbook only reads Infoblox's status to skip an update when Infoblox already reports the target status.
2. **Re-running does not add duplicates.** If Infoblox already reports the target status, nothing is sent or ingested.
3. **Incident grouping.** Both Infoblox analytic rules group alerts into one incident per insight, by matching on the `InfobloxInsightID` custom detail within a 7-day lookback. Closed incidents are not reopened, so a new alert for the same insight after an analyst has closed the incident, or after the 7-day window, creates a new incident. Each incident updates the insight independently. If you deployed the rules before grouping was added, redeploy or update them to get this behavior.
4. **The ingested record carries `InsightDetail = true`.** This is the same flag the Get-Insight-Details playbook sets. It keeps the **Infoblox - IQ for TD Detected Insights - API Source** analytic rule from raising a new incident for the status-change record.
5. **Analyst text is sent to Infoblox.** The comment stored in the insight's audit trail contains the incident number and title, the Sentinel status and classification, and the analyst's classification comment.
6. **Run history.** The inputs of the Infoblox calls are hidden in the run history because they contain the API key. The outputs of the customer ID lookup and the insight lookups are hidden too. The Infoblox error message for a rejected update is shown in the incident comment.
