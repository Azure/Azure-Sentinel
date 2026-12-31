# CTM360 solution for Microsoft Sentinel

This solution brings the findings of the CTM360 platforms into Microsoft Sentinel: **HackerView** (attack surface), **CyberBlindspot** (brand protection and leaked data) and **DMARC** (email authentication).

**Setup has three steps: install the solution, connect your CTM360 accounts, then create the analytic rules.** Until you create the rules, data arrives but nothing raises an alert.

> **Upgrading from an earlier version?** Read [Upgrade to 3.2.2](#upgrade-to-322) before you install. You must disconnect the existing connectors first.

- [What you get](#what-you-get)
- [Before you start](#before-you-start)
- [Step 1: install the solution](#step-1-install-the-solution)
- [Step 2: connect your CTM360 accounts](#step-2-connect-your-ctm360-accounts)
- [Load older findings (optional)](#load-older-findings-optional)
- [Step 3: create the analytic rules](#step-3-create-the-analytic-rules)
- [Step 4: open the workbook](#step-4-open-the-workbook)
- [Check that data arrives](#check-that-data-arrives)
- [Upgrade to 3.2.2](#upgrade-to-322)
- [Playbooks](#playbooks)
- [Workbook and hunting queries](#workbook-and-hunting-queries)
- [Tables and columns](#tables-and-columns)
- [Good to know](#good-to-know)
- [Troubleshooting](#troubleshooting)
- [Support](#support)

## What you get

| Content | Number | What it does |
|---|---|---|
| Data connectors | 3 | Read 12 CTM360 feeds with the Codeless Connector Framework. You host nothing |
| Parsers | 9 | Give one view of the data of this version and of earlier versions, and one list of all findings |
| Analytic rules | 10 | Raise alerts and incidents, each with the next step |
| Workbook | 1 | Shows what needs your attention today, and all feeds by brand |
| Hunting queries | 3 | Match CTM360 findings with your own logs |
| Playbooks | 5 | Send a comment, close an incident, request a takedown, update an issue, or show the CTM360 status, from Microsoft Sentinel |

| Feed | Data connector | Table | Parser |
|---|---|---|---|
| HackerView LightScan issues | HackerView | `HackerViewLog_AzureV2_CL` | `HackerViewLog` |
| HackerView DeepScan findings | HackerView | `HackerViewDeepScan_CL` | Not needed |
| Incidents | CyberBlindspot | `CBSLog_AzureV2_CL` | `CBSLog` |
| Malware logs | CyberBlindspot | `CBS_MalwareLogs_AzureV2_CL` | `CBS_MalwareLogs` |
| Breached credentials | CyberBlindspot | `CBS_BreachedCredentials_AzureV2_CL` | `CBS_BreachedCredentials` |
| Compromised cards | CyberBlindspot | `CBS_CompromisedCards_AzureV2_CL` | `CBS_CompromisedCards` |
| Domain infringement | CyberBlindspot | `CBS_DomainInfringement_AzureV2_CL` | `CBS_DomainInfringement` |
| Subdomain infringement | CyberBlindspot | `CBS_SubdomainInfringement_AzureV2_CL` | `CBS_SubdomainInfringement` |
| Social media fraud | CyberBlindspot | `CBS_SocialMediaFraud_CL` | Not needed |
| Gambling sites | CyberBlindspot | `CBS_GamblingSites_CL` | Not needed |
| Money mules | CyberBlindspot | `CBS_MoneyMules_CL` | Not needed |
| Email authentication events | DMARC | `CTM360DMARC_CL` | `CTM360DMARC` |

## Before you start

You need:

1. **A CTM360 API key** with access to the platforms you want to connect. Sign in to CTM360 and copy it from [platform.ctm360.com/start/integrations](https://platform.ctm360.com/start/integrations). You only receive the feeds that your subscription includes.
2. **A Log Analytics workspace with Microsoft Sentinel.**
3. **Permissions in Azure:**

| Task | Role |
|---|---|
| Install the solution, create rules, save the workbook | Microsoft Sentinel Contributor on the resource group of the workspace |
| Connect the data connectors (creates tables and data collection rules) | Contributor on the resource group of the workspace |
| Deploy the playbooks | Logic App Contributor on the resource group of the playbooks |
| Load older findings (optional) | Reader and Monitoring Metrics Publisher on the resource group of the workspace |
| Give a playbook access to Microsoft Sentinel | Owner or User Access Administrator on the resource group of the workspace |
| Run a playbook on an incident | Microsoft Sentinel Responder on the resource group of the workspace, and Microsoft Sentinel Playbook Operator on the resource group of the playbook |
| Let Microsoft Sentinel run a playbook (**Playbook permissions**) | Owner on the resource group of the playbook |

Keep the API key secret. Enter it only in the connector page or in the playbook parameters.

### Azure portal or Microsoft Defender portal

The steps in this guide use the menus of the Azure portal. **Microsoft now sends you from there to the [Microsoft Defender portal](https://security.microsoft.com), and closes Microsoft Sentinel in the Azure portal on 31 March 2027.** To stay in the Azure portal, turn off **Settings** > **Defender portal redirection**. Microsoft turns it on again after two weeks. In the Defender portal, the same pages are here:

| Azure portal | Microsoft Defender portal |
|---|---|
| Content hub | **Content management** > **Content hub** |
| Data connectors | **Setup & configuration** > **Data management** > **Data & connectors** > **Connectors** tab. In the connector selector, choose **Classic connectors - Microsoft Sentinel** |
| Analytics | **Investigation & response** > **Detection** > **Analytics** |
| Incidents | **Investigation & response** > **Incidents & alerts** > **Incidents** |
| Logs | **Investigation & response** > **Advanced hunting** |
| Hunting | **Investigation & response** > **Hunts** |
| Workbooks | **Dashboards & reports** > **Workbooks** |
| Automation | **Microsoft Sentinel** > **Configuration** > **Automation** |
| Settings | **Setup & configuration** > **Settings** > **Microsoft Sentinel**, then your workspace |
| Incident > **Actions** > **Run playbook** | Incident > **Run Playbook** |

Microsoft can move these menus. See [Microsoft's list](https://learn.microsoft.com/azure/sentinel/microsoft-sentinel-defender-portal).

## Step 1: install the solution

1. In Microsoft Sentinel, open **Content management** > **Content hub**.
2. Search for `CTM360`, select the solution, then select **Install**.
3. Follow the wizard and wait until the installation finishes.

## Step 2: connect your CTM360 accounts

Do this once for each connector you want: HackerView, CyberBlindspot and DMARC.

1. Open **Configuration** > **Data connectors**, select a connector whose name ends with **(Serverless)**, then select **Open connector page**.
2. Select **Add connection**.
3. Enter a **connection name**, for example `Head office`. Never put the API key in the name.
4. Enter the **CTM360 API key**, then select **Connect**.
5. The list on the page shows one row for each table of the connection. `CBSLog_AzureV2_CL` and `HackerViewLog_AzureV2_CL` have a second row, which receives the changes of findings.

**Several CTM360 accounts.** Repeat steps 2 to 4 with another name and another key. Use a different name for each account: a name that is already in use replaces the existing connection. All accounts write to the same tables, and the `Brand` column tells the findings apart.

**Remove a connection.** In the list, delete every row that carries its name. Data that already arrived stays until its retention ends.

## Load older findings (optional)

The connectors start at the moment you connect them. To see earlier findings too, run the script [`ctm360_backfill.py`](Data%20Connectors/Tools/ctm360_backfill.py) **once, after step 2 and before step 3**. It reads the older findings from CTM360 and sends them through the data collection rules of your connectors, so they get the same columns.

**You need** the connectors connected with version 3.2.2 or later, your CTM360 API key, and two roles on the resource group of the workspace: **Reader** (Contributor and Owner include it) and **Monitoring Metrics Publisher** (no other role includes it, not even Owner).

1. **Get the role.** An Owner or User Access Administrator opens the resource group of the workspace > **Access control (IAM)** > **Add** > **Add role assignment**, selects **Monitoring Metrics Publisher**, then you as the member. If the page has an **Assignment type** tab, select **Active** there, because **Eligible** does not work until you activate it. Then select **Review + assign**. It can take 30 minutes to work.
2. **Copy the workspace ID.** Open your Log Analytics workspace > **Settings** > **Properties** and copy the **Resource ID**.
3. **Get the script.** Open [Azure Cloud Shell](https://learn.microsoft.com/azure/cloud-shell/overview) and select **Bash**. If it asks about storage, choose **No storage account required**. Sign in with the account that has the role. You need this in Cloud Shell too, because its own sign-in cannot send logs:

   ```bash
   az login --use-device-code
   ```

   Then get the script:

   ```bash
   curl -fO "https://raw.githubusercontent.com/Azure/Azure-Sentinel/master/Solutions/CTM360/Data%20Connectors/Tools/ctm360_backfill.py"
   ```

   If CTM360 sent you the script as a file, choose **Manage files** > **Upload** in Cloud Shell instead.

   **On your own computer** you need Python 3.9 or later and the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli). Sign in with `az login`, get the script with the same `curl` command, and use the commands below. On Windows, write `py` instead of `python3`, and `curl.exe` instead of `curl`.

4. **Count first.** This sends nothing. The script asks for the API key and does not show it:

   ```bash
   python3 ctm360_backfill.py --workspace "<Resource ID>" --days 30
   ```

5. **Check the records and MB of each feed.** Microsoft charges for ingestion, and a daily cap on the workspace drops everything above it. To choose feeds, add for example `--feeds cbs-incidents,cbs-malware-logs,hackerview-lightscan`. Incidents can wait for your answer for months: to see them all, load `--feeds cbs-incidents` with `--days 365`, and the other feeds with a second command that leaves out `cbs-incidents`.
6. **Load.** Run the same command again with `--send` at the end. Keep the window open until you see **Total**. Cloud Shell can close without warning after 20 minutes in which you type nothing. For a long period, use your own computer or load one feed at a time.
7. **Check.** After 15 minutes, run the query in [Check that data arrives](#check-that-data-arrives) for the last 24 hours. Each table has at least the number of records in its **SENT** line.
8. **Create the analytic rules** (step 3) one hour after the script ends.
9. **Remove the role** of step 1.

**What to know**

- **Old findings and alerts.** The rules treat a finding as new when it arrives in Microsoft Sentinel. If CTM360 rules are already enabled, the script sends nothing and lists them. In **Analytics** > **Active rules**, select them and choose **Disable**, load the findings, then enable them one hour after the end. New findings that arrive meanwhile raise no alert: check them in the workbook.
- **Leaked Account Signed In Without MFA** looks back 14 days, so for 14 days it also alerts on sign-ins of accounts from the older leaks you loaded.
- **Dates.** `TimeGenerated` is the time the row arrived, so all loaded rows show the day you ran the script. Choose a time range that includes that day in your queries, in the hunting queries, and in the workbook for closed findings and DMARC, and use `EventTime` for the real date. For DMARC the date is inside `Events`.
- **Trend.** In the workbook, older findings that are already closed count as closed on the day you ran the script.
- **Run it once.** A second run sends the same findings again. Findings that the connector already collected also arrive twice. The workbook counts each finding once. In your own queries, keep the latest row, see [Good to know](#good-to-know).
- **After an error,** each **FAIL** line prints the options to continue from the day it stopped. Run the command once for each of these lines. Leave out feeds that have a **SENT** line. The day that failed can arrive twice.
- **Cloud Shell** closes after 20 minutes without activity and deletes the script. Sign in and get the script again after that.
- **Several CTM360 accounts:** run the script once for each API key.

| Connector | Names for `--feeds` |
|---|---|
| HackerView | `hackerview-lightscan`, `hackerview-deepscan` |
| CyberBlindspot | `cbs-incidents`, `cbs-malware-logs`, `cbs-breached-credentials`, `cbs-compromised-cards`, `cbs-domain-infringement`, `cbs-subdomain-infringement`, `cbs-social-media-fraud`, `cbs-gambling-sites`, `cbs-money-mules` |
| DMARC | `dmarc` |

## Step 3: create the analytic rules

The solution installs rule *templates*. A template does not run. Add all rules at once:

[![Deploy to Azure](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FSolutions%2FCTM360%2FData%2520Connectors%2FTools%2Fctm360_rules.json)

1. Select **Deploy to Azure**, then the resource group of your workspace.
2. In **Workspace**, enter the name of your workspace.
3. For **Cyber Blindspot**, **Hacker View** and **Dmarc**, select **Yes** if that connector is connected, else **No**.
4. Select **Review + create**, then **Create**. All rules are enabled.

- **You already have CTM360 rules?** Delete them first, see [Upgrade to 3.2.2](#upgrade-to-322). Else you have two copies of a rule, and two alerts for each finding.
- **"One of the tables does not exist"** means that a connector is not connected, or was connected a few minutes ago. The other rules are created. Wait a few minutes, or select **No** for that connector, then deploy again.
- **You add a connector later?** Deploy again with **Yes** for it. This also sets the rules of the connectors with **Yes**, and *Connector Fails to Collect*, back to their defaults, so note your own changes first.
- **You deleted one of these rules a short time ago?** Azure can refuse to create it again for a while. Deploy again later.
- **You prefer to add rules one by one?** Open **Configuration** > **Analytics** > **Rule templates**, select a rule, then **Create rule** > **Review + create** > **Save**. Leave **Set rule logic** as it is.

| Rule | Raises an alert when | Severity | Runs every |
|---|---|---|---|
| CyberBlindSpot - Phishing, Brand Abuse or Data Leak | CyberBlindspot publishes an incident | As in CyberBlindspot | 5 minutes |
| CyberBlindSpot - Incident Waiting for Your Answer | The status of an earlier incident changes to *Member Feedback*, for example when CTM360 opens a closed incident again | As in CyberBlindspot | 1 hour |
| HackerView - Security Issue on an Internet-Facing Asset | HackerView LightScan reports an issue | As in HackerView | 5 minutes |
| HackerView - High or Critical DeepScan Finding | DeepScan confirms a high or critical vulnerability | High | 5 minutes |
| CyberBlindSpot - Domain Imitating Your Brand | A domain or subdomain that imitates your brand is found | As in CyberBlindspot | 5 minutes |
| CyberBlindSpot - Employee Credentials Stolen | An employee account appears in malware logs or breached credentials | High | 5 minutes |
| CyberBlindSpot - Compromised Payment Card | One of your payment cards is found | As in CyberBlindspot | 5 minutes |
| DMARC - New Email Authentication Issue | An active domain has a new SPF, DKIM or DMARC issue | Medium | 5 minutes |
| CyberBlindSpot - Leaked Account Signed In Without MFA | An account from the malware logs or breached credentials of the last 14 days signs in with one factor only. Needs the Microsoft Entra ID connector with sign-in logs | High | 1 hour |
| CTM360 - Connector Fails to Collect | A CTM360 connector fails for 90 minutes or more, for example because the API key expired. Needs [health monitoring](https://learn.microsoft.com/azure/sentinel/enable-monitoring) | Medium | 3 hours |

- CTM360 severity *Critical* becomes *High*, the highest severity in Microsoft Sentinel.
- Alerts for the same finding within a day join the same Microsoft Sentinel incident. *Employee Credentials Stolen* groups by account, *DMARC* by domain. *Leaked Account Signed In* groups by account and *Connector Fails to Collect* by connector, both for 7 days.
- ***Phishing, Brand Abuse or Data Leak*** covers all types of the incidents feed: phishing, fake apps, fake ads, brand impersonation, job scams, data leaks and more. The title of each alert names the type, for example *CyberBlindspot: Suspicious Mobile App - ...*. The other CyberBlindspot feeds have their own rules. Social media fraud, gambling sites and money mules have no rule: use the workbook.
- Each alert says what to do next, and links to the finding in CTM360. Only DMARC and connector alerts have no link.
- Findings that are already closed, resolved, fixed or inactive raise no alert. A later change of a finding raises no second alert, except when a CyberBlindspot incident starts to wait for your answer.
- To receive fewer alerts from *Phishing, Brand Abuse or Data Leak* or *Security Issue on an Internet-Facing Asset*, change the first line of the rule query, for example to `let MinimumSeverity = 'Medium';`. The workbook still shows all findings.
- Microsoft Sentinel creates at most 150 alerts for each run of a rule. The rules put the highest severity first. After a very large scan, see the rest in the workbook.

### An alert arrived. What now?

| Alert | First step |
|---|---|
| Waiting for you | Read what CTM360 asks, then answer with the [playbooks](#playbooks) or in CyberBlindspot |
| Phishing or imitated domain | Block the URL or domain on your mail and web gateways, then ask CTM360 for a takedown |
| Stolen employee credentials, leaked account signed in | Reset the password, end the sessions of the account, and scan the infected computer |
| Compromised payment card | Block the card and check its recent transactions |
| Exposed service or vulnerability | Check the asset, then patch it or limit access to it |
| DMARC issue | Correct the SPF, DKIM or DMARC record of the domain |
| Connector fails to collect | Open the connector page and check the API key |

A CyberBlindspot incident with the status **Member Feedback** waits for your answer. When there are any, the **Today** tab of the workbook lists them in the table **Waiting for you**. Incidents from before you connected are not there until you load them, see [Load older findings](#load-older-findings-optional). Answer with the [playbooks](#playbooks) or in CyberBlindspot.

**The Microsoft Sentinel incident does not follow the status in CTM360.** The incident and its alert keep the status from the time of the alert.

- Most CyberBlindspot incidents wait for your answer from the start. *Phishing, Brand Abuse or Data Leak* reports them when they are published.
- When an earlier incident changes to *Member Feedback*, *Incident Waiting for Your Answer* raises an alert in a second Microsoft Sentinel incident with the same CTM360 ID, up to about 90 minutes after the change. If a waiting incident changes after 14 days without a change, it alerts again.
- Other status changes, for example to *Closed*, raise no alert. After about 20 minutes they are in the workbook and in the logs.
- To see the current status of one incident, run the playbook *Enrich incident*. It does not run by itself when a status changes.

## Step 4: open the workbook

The solution installs the workbook as a *template*. **My workbooks** stays empty until you save it.

1. Open **Threat management** > **Workbooks** and select the **Templates** tab.
2. Select **CTM360 Overview**, then **Save**. Choose a region, then **Yes**.
3. Select **View saved workbook**. From now on it is under **My workbooks**.

## Check that data arrives

New findings appear within about 20 minutes after CTM360 publishes them. The alert follows 5 to 10 minutes later. **Money mules take about 3 hours,** because CTM360 adds some of them later than their date, so the connector waits for them. CTM360 updates them once a day. **The connectors collect findings from the moment you connect them, not older ones.** To add those, see [Load older findings](#load-older-findings-optional). A feed with no new finding stays empty.

Run this query in **Logs**:

```kusto
union withsource=TableName isfuzzy=true
    HackerViewLog_AzureV2_CL,
    HackerViewDeepScan_CL,
    CBSLog_AzureV2_CL,
    CBS_MalwareLogs_AzureV2_CL,
    CBS_BreachedCredentials_AzureV2_CL,
    CBS_CompromisedCards_AzureV2_CL,
    CBS_DomainInfringement_AzureV2_CL,
    CBS_SubdomainInfringement_AzureV2_CL,
    CBS_SocialMediaFraud_CL,
    CBS_GamblingSites_CL,
    CBS_MoneyMules_CL,
    CTM360DMARC_CL
| summarize Rows = count(), LastReceived = max(TimeGenerated) by TableName
| order by TableName asc
```

The **Data age** tab of the workbook lists all 12 feeds, also those that never sent data, with the time of the last data and what to do. It does not show if a connector fails: for that, use the rule *CTM360 - Connector Fails to Collect*.

## Upgrade to 3.2.2

**Follow this order. The new connectors do not take over the old connections.**

1. **Disconnect** the CTM360 connectors you use today: on each connector page, select **Disconnect** and wait until the status is **Disconnected**. If you changed the retention of the CTM360 tables (Log Analytics workspace > **Settings** > **Tables**), note it now. Connecting can set it back to the default, so check it right after step 4.
2. In **Content hub**, select the CTM360 solution, then **Update**.
3. **Delete the old CTM360 rules before you connect.** The new connectors also collect status changes, and the old rules would raise an alert for each of them. In **Analytics** > **Active rules**, select *CyberBlindSpot - Any Issue Detected* and *HackerView - Any Issue Detected*, then **Delete**. Note your own changes to them first, and the automation rules that use them. You do not need **Review and update**: step 5 adds the new version of both rules, and the update leaves **Alert grouping** off.
4. **Connect again**, as in [step 2](#step-2-connect-your-ctm360-accounts). If **Data connectors** still shows the old list, select **Refresh**.
5. **Add the new rules right after that**, as in [step 3](#step-3-create-the-analytic-rules). Then select them in your automation rules.

**Updated without disconnecting?** The new pages have no **Disconnect** button. Add your connection, then open the **...** menu of each row without a connection name and select **Delete**. Until you do, two connections collect the same findings, and you can receive them twice.

**Records that CTM360 publishes while you are disconnected are not collected.** Do steps 1 to 5 without a break. To add the findings of that time, finish step 5 and wait one hour. Then use the script in [Load older findings](#load-older-findings-optional) with `--since` and `--until` (UTC) instead of `--days`, for example `--since 2026-12-01T08:00 --until 2026-12-01T09:00`. Add `--allow-alerts`: your rules are already enabled, and these findings must raise alerts too. Add `--send` to load them. The script does not load status changes: a finding that was closed in that time keeps its old status in Microsoft Sentinel.

### What changed

- **Several accounts:** each connector now accepts several connections, each with its own API key.
- **New feeds:** HackerView DeepScan, social media fraud, gambling sites, money mules and DMARC.
- **Status changes:** a CyberBlindspot incident or HackerView LightScan issue that changes later, for example is closed, arrives again with its new status.
- **Complete data:** the connectors read every page of results, and HackerView columns that stayed empty (title, asset, IP address, category) are filled.
- **Alerts:** rules use the severity of CTM360, link to the finding, and group updates of the same finding. **Until now every alert was *Informational*. Now it can be up to *High*:** check automation rules that depend on it. Findings that are already closed, fixed or inactive no longer raise an alert.
- **Entities:** a CyberBlindspot subject is a URL entity only if it starts with `http://` or `https://`, and a DNS entity if it is a domain name. Other subjects have neither. The HackerView host entity now comes from the host of the finding, not from the asset name, and IP addresses have no host entity. Check automation that reads these entities.
- **Late data:** rules now also find records that arrive late.
- **Parsers:** the update replaces the CTM360 parsers. If you changed one, save your copy first.
- **New content:** playbooks, a workbook, hunting queries and eight rules.
- **Leaked data:** cards and passwords are stored as CTM360 sends them, in the new columns `CardNumber`, `Cvv` and `Password`. `MaskedPassword` and `CompromiseDetails` also stay as CTM360 sends them.
- **Existing tables and data stay.** Your saved queries continue to run, with two differences. **Status changes add rows** to `CBSLog_AzureV2_CL` and `HackerViewLog_AzureV2_CL`: if your own queries or rules count rows or raise alerts, see **Status changes** in [Good to know](#good-to-know). And Azure Monitor cuts a field at 64 KB. When `CompromiseDetails` of a record is close to that limit, it keeps the first 10 infections, without session cookies, and `clientAtCount` replaces the list `clientAt`.

### If you still use the Azure Functions connectors

The two connectors that you deployed as Azure Functions (tables `CBSLog_Azure_1_CL` and `HackerViewLog_Azure_1_CL`) are **deprecated**. New customers: do not deploy them, use the serverless connectors only. Version 3.2.2 does not change them: they keep running where they are already deployed. They send data with the [HTTP Data Collector API](https://learn.microsoft.com/previous-versions/azure/azure-monitor/logs/data-collector-api), which Microsoft no longer supports since 14 September 2026. Move to the serverless connectors:

1. If you have CTM360 rules, delete them, as in step 3 of the upgrade above.
2. Stop the function app.
3. Connect the serverless connector, as in [step 2](#step-2-connect-your-ctm360-accounts).
4. Add the new rules, as in [step 3](#step-3-create-the-analytic-rules).
5. Check that data arrives, then delete the function app. Findings that CTM360 publishes between steps 2 and 3 are not collected: add them with the script, as described above for the time while you are disconnected.

Do not run both: you would receive every finding twice. The parsers read old and new tables together, so your history stays visible.

## Playbooks

| Playbook | What it does |
|---|---|
| [CTM360-SendComment](Playbooks/CTM360-SendComment/readme.md) | Sends a comment that begins with `#ctm360` to CTM360. **All other comments stay in Microsoft Sentinel** |
| [CTM360-EnrichIncident](Playbooks/CTM360-EnrichIncident/readme.md) | Adds a comment and the next steps as incident tasks. For CyberBlindspot incidents, the comment has the CTM360 status and the latest steps. For other findings, it has the link to the finding. Changes nothing in CTM360 |
| [CTM360-CloseCyberBlindspotIncident](Playbooks/CTM360-CloseCyberBlindspotIncident/readme.md) | Closes the CyberBlindspot incident |
| [CTM360-RequestTakedown](Playbooks/CTM360-RequestTakedown/readme.md) | Requests a takedown. **It can use credits of your CTM360 subscription**, so run it by hand |
| [CTM360-UpdateHackerViewStatus](Playbooks/CTM360-UpdateHackerViewStatus/readme.md) | Copies the status of the Microsoft Sentinel incident to the HackerView issue |

1. Open **Configuration** > **Automation** > **Playbook templates**, select a playbook, then **Create playbook**.
2. Enter your CTM360 API key. **The last page of the wizard shows the key in plain text,** so do not share your screen there. With several CTM360 accounts, create the playbook once for each account.
3. Give the managed identity of the playbook the **Microsoft Sentinel Responder** role on the resource group of the workspace.
4. In **Settings** > **Playbook permissions**, give Microsoft Sentinel access to the resource group of the playbook.
5. Who runs a playbook by hand also needs the **Microsoft Sentinel Playbook Operator** role on the resource group of the playbook.
6. Open an incident, then select **Actions** > **Run playbook**. The answer of CTM360 appears as a comment on the incident. If CTM360 refuses, the run shows *Failed*. *Enrich incident* changes nothing in CTM360. It reports a problem in its comment only.

**Run them automatically.** *Send comment* works from an automation rule for updated incidents, see its page. *Enrich incident* works from a rule for new incidents. When a rule for updated incidents starts another playbook, it sends nothing to CTM360 and only adds a comment that says so.

**Which incidents they work on** (rules of CTM360 solution 3.2.2 or later):

| Playbook | Incidents of the rule |
|---|---|
| Enrich incident | All rules in the table of step 3 that report a finding |
| Send comment | CyberBlindSpot - Phishing, Brand Abuse or Data Leak, CyberBlindSpot - Incident Waiting for Your Answer, HackerView - Security Issue on an Internet-Facing Asset, HackerView - High or Critical DeepScan Finding |
| Close incident, Request takedown | CyberBlindSpot - Phishing, Brand Abuse or Data Leak, CyberBlindSpot - Incident Waiting for Your Answer |
| Update HackerView status | HackerView - Security Issue on an Internet-Facing Asset, HackerView - High or Critical DeepScan Finding |

On an incident of another rule, the playbook says why it sends nothing. **CyberBlindSpot - Domain Imitating Your Brand** reports detections that have no CyberBlindspot incident yet: open the link in the alert and continue there.

**Email or Teams messages.** Microsoft offers playbooks for this in the solution **Microsoft Sentinel SOAR Essentials** (Content hub). Start them with an automation rule on the CTM360 rules.

## Workbook and hunting queries

**Workbook.** Open it as in [step 4](#step-4-open-the-workbook). Start with the **Today** tab: what is urgent, what waits for your answer, what is new or closed, and if a feed sent no data lately. The other tabs are attack surface, credentials, brand, DMARC and data age. **Show** is set to *Open*: choose *All* to add the findings closed in the time range. Open findings of the last year always show, whatever the time range, as long as your tables keep them: see **Retention** in [Good to know](#good-to-know). Leaked data, imitated domains, social media fraud, gambling sites and DeepScan findings show on **Today** for 30 days, because CTM360 does not send their later changes. Money mule accounts are many, so they are only on the **Brand** tab. The workbook shows names of leaked accounts, so check who can open it.

**Hunting queries.** Open **Threat management** > **Hunting** > **Queries** and search for `CTM360`. Choose a time range that goes back to the time of the finding, for example 30 days: the queries see only the findings inside that range.

| Query | Needs also |
|---|---|
| Sign-ins of accounts found in malware logs or breaches | Microsoft Entra ID sign-in logs |
| DNS lookups of domains that imitate your brand | DNS logs that the [ASIM DNS parsers](https://learn.microsoft.com/azure/sentinel/normalization-schema-dns) read |
| Your devices named in malware logs | Microsoft Defender XDR, `DeviceInfo` |

## Tables and columns

Use the parsers in your queries where one exists: they also cover the tables of earlier versions. For DMARC, the parser `CTM360DMARC` gives one row for each event. **`CTM360Findings` gives one row for each finding of all other feeds**, with its newest state, severity, link and next step.

```kusto
// Open HackerView issues, latest state of each
HackerViewLog
| summarize arg_max(TimeGenerated, *) by IssueId
| project TimeGenerated, Severity, Title, AssetName, IpAddress, Status, ExternalLink
```

```kusto
// Everything that waits for your answer, worst first
CTM360Findings
| where IsOpen and WaitingOnYou
| order by SeverityRank asc, FirstSeen asc
| project FirstSeen, Severity, Title, Asset, NextStep, Link
```

```kusto
// Leaked accounts by website
CBS_MalwareLogs
| summarize Accounts = dcount(User) by Website
| top 20 by Accounts
```

```kusto
// DMARC events by domain
CTM360DMARC
| summarize Events = count() by Domain, EventType
```

Columns without a type are text.

**`HackerViewLog_AzureV2_CL`** (HackerView LightScan issues)

`TimeGenerated` (datetime), `IssueId`, `Title`, `Severity`, `Status`, `FirstSeen`, `LastSeen`, `Category`, `Description`, `AssetName`, `AssetType`, `Port` (int), `Protocol`, `IpAddress`, `Technology`, `Cve`, `CvssScore` (real), `Remediation`, `References`, `Tags`, `Priority`, `AssignedTo`, `Notes`, `ExternalLink`, `CreatedAt`, `UpdatedAt`, `RawPayload` (dynamic), `TicketId`, `ProgressStatus`, `Brand`, `Host`, `Domain`, `Confidence`, `Cwe` (dynamic), `Environments` (dynamic), `PotentialAttackType` (dynamic), `PotentialImpact` (dynamic), `EventTime` (datetime), `KnownExploited` (boolean), `IsUpdate` (boolean)

**`HackerViewDeepScan_CL`** (HackerView DeepScan findings)

`TimeGenerated` (datetime), `IssueId`, `TicketId`, `Title`, `IssueType`, `Description`, `Severity`, `Status`, `ProgressStatus`, `AssetName`, `AssetType`, `Host`, `Domain`, `IpAddress`, `Port` (int), `Uri`, `BaseUrl`, `Cpe`, `Cves` (dynamic), `CvssScore` (real), `CvssMetrics`, `EpssScore` (real), `KnownExploited` (boolean), `ExternalLink`, `Brand`, `FirstSeen` (datetime), `LastSeen` (datetime), `EventTime` (datetime)

**`CBSLog_AzureV2_CL`** (Incidents)

`TimeGenerated` (datetime), `IncidentId`, `Subject`, `Severity`, `IncidentType`, `Class`, `Status`, `COA`, `Screenshots` (dynamic), `Remarks`, `ExternalLink`, `FirstSeen`, `LastSeen`, `Brand`, `RawPayload` (dynamic), `EventTime` (datetime), `IsUpdate` (boolean)

**`CBS_MalwareLogs_AzureV2_CL`** (Malware logs)

`TimeGenerated` (datetime), `Id`, `Domain`, `Hostname`, `IncidentType`, `MaskedPassword`, `Password`, `User`, `UserDomain`, `Website`, `Sources` (dynamic), `SourceUri` (dynamic), `Brand`, `Remarks`, `ExternalLink`, `Status`, `StealerFamily` (dynamic), `CompromiseDetails` (dynamic), `DateCompromised`, `ComputerName`, `OperatingSystem`, `MalwarePath`, `UrlPath` (dynamic), `FirstSeen`, `LastSeen`, `RawPayload` (dynamic), `Severity`, `SourceIp`, `EventTime` (datetime)

**`CBS_BreachedCredentials_AzureV2_CL`** (Breached credentials)

`TimeGenerated` (datetime), `Id`, `Domain`, `Email`, `Username`, `Password`, `BreachSource` (dynamic), `IncidentType`, `Remarks`, `ExternalLink`, `Brand`, `Status`, `FirstSeen`, `LastSeen`, `RawPayload` (dynamic), `Severity`, `ExecutiveName`, `EventTime` (datetime)

**`CBS_CompromisedCards_AzureV2_CL`** (Compromised cards)

`TimeGenerated` (datetime), `Id`, `Domain`, `Hostname`, `IncidentType`, `MaskedPassword`, `User`, `UserDomain`, `Website`, `Software`, `Sources` (dynamic), `SourceUri` (dynamic), `Brand`, `Remarks`, `ExternalLink`, `Status`, `FirstSeen`, `LastSeen`, `RawPayload` (dynamic), `Severity`, `MaskedCardNumber`, `CardNumber`, `Cvv`, `ExpiryMonth`, `ExpiryYear`, `EventTime` (datetime)

**`CBS_DomainInfringement_AzureV2_CL`** (Domain infringement)

`TimeGenerated` (datetime), `Id`, `Subject`, `ConfirmationTime` (long), `Remarks`, `ExternalLink`, `Severity`, `IncidentType`, `Risks` (dynamic), `Status`, `IncidentStatus`, `Brand`, `FirstSeen`, `LastSeen`, `RawPayload` (dynamic), `EventTime` (datetime)

**`CBS_SubdomainInfringement_AzureV2_CL`** (Subdomain infringement)

`TimeGenerated` (datetime), `Id`, `Subject`, `Remarks`, `ExternalLink`, `Severity`, `IncidentType`, `Risks` (dynamic), `Status`, `Brand`, `FirstSeen`, `LastSeen`, `RawPayload` (dynamic), `IncidentStatus`, `EventTime` (datetime)

**`CBS_SocialMediaFraud_CL`** (Social media fraud)

`TimeGenerated` (datetime), `Id`, `Platform`, `Subject`, `RiskScore` (real), `Risks` (dynamic), `Severity`, `IncidentType`, `Status`, `IncidentStatus`, `Remarks`, `ExternalLink`, `Brand`, `FirstSeen`, `LastSeen`, `EventTime` (datetime)

**`CBS_GamblingSites_CL`** (Gambling sites)

`TimeGenerated` (datetime), `Id`, `SiteUrl`, `SubmittedUrl`, `LandingUrl`, `PageTitle`, `ResolvingIp`, `Tags` (dynamic), `StatusCode` (int), `UrlStatus`, `ScanStatus`, `Enrichment` (dynamic), `PageExternalLinks` (dynamic), `PageInternalLinks` (dynamic), `Severity`, `IncidentType`, `Status`, `Remarks`, `ExternalLink`, `Brand`, `FirstSeen`, `LastSeen`, `EventTime` (datetime)

**`CBS_MoneyMules_CL`** (Money mules)

`TimeGenerated` (datetime), `Id`, `AccountIdentifier`, `SuspectNames` (dynamic), `SuspectEmails` (dynamic), `SuspectPhones` (dynamic), `SuspectWebsites` (dynamic), `TransferAmount` (real), `TransferCurrency`, `BankAccountHolderName`, `BankName`, `BankAccountCountry`, `Bic`, `Severity`, `IncidentType`, `Status`, `Remarks`, `ExternalLink`, `Brand`, `FirstSeen`, `LastSeen`, `EventTime` (datetime)

**`CTM360DMARC_CL`** (Email authentication events)

`TimeGenerated` (datetime), `Brand`, `MemberId`, `Domain`, `Events` (dynamic)

## Good to know

- **Time columns.** `TimeGenerated` is the time Microsoft Sentinel received the row. `EventTime` is the time of CTM360. In the CyberBlindspot tables and in `HackerViewLog_AzureV2_CL`, `FirstSeen`, `LastSeen` and `DateCompromised` are **text with the day first** (`31-12-2026`). Do not use `todatetime()` on them, because it can swap day and month. Use `EventTime`.
- **Status changes.** When a CyberBlindspot incident or a HackerView LightScan issue changes in CTM360, for example is closed, a new row with the new status arrives after about 20 minutes. It has `IsUpdate` = `true`. The newest row of an ID is its current state. For new findings only, keep the first row of each ID: `| summarize arg_min(TimeGenerated, *) by IncidentId` (or `IssueId`). DeepScan and the other CyberBlindspot feeds do not send changes: their `Status` is the value at the time of collection. The Microsoft Sentinel incident stays open until you close it.
- **One case, two tables.** A social media case can be in `CBSLog_AzureV2_CL` and in `CBS_SocialMediaFraud_CL`, with different IDs and the same `Subject`.
- **Empty columns.** Some columns stay empty because CTM360 does not send the value, for example `ExternalLink`, `Description` and `AssignedTo` of LightScan (the parser `HackerViewLog` fills in the link), and `Severity` of malware logs and breached credentials. `CTM360Findings` fills in a severity for those two. Version 3.2.2 also keeps columns of earlier versions that it never fills, so that saved queries still run: `RawPayload` in 7 tables, and `Protocol`, `Remediation`, `References`, `Priority`, `Notes` and `CreatedAt` in `HackerViewLog_AzureV2_CL`.
- **One finding, several rows.** The same finding can arrive more than once. To count findings, keep the latest row: `| summarize arg_max(TimeGenerated, *) by IncidentId` (or `IssueId`, `Id`).
- **Sensitive data.** The tables and the workbook show full card numbers, security codes (CVV) and clear passwords, and `CompromiseDetails` can hold session cookies. Microsoft Sentinel shows them to everyone who can read the workspace. Card alerts show only the first 6 and last 4 digits, and the ID to find the full number in the table. Give access only to people who need it, for example with [table-level access](https://learn.microsoft.com/azure/azure-monitor/logs/manage-table-access), and check your own rules for card data (PCI DSS).
- **Retention.** An open finding that is older than the retention of its table disappears from the workbook and the parsers. Many workspaces keep data for 30 to 90 days. To follow findings for longer, raise the retention of the CTM360 tables in your Log Analytics workspace > **Settings** > **Tables**. Microsoft charges for this.
- **Cost.** Microsoft charges for ingestion and retention. See your volume with `Usage | where DataType in ('CBSLog_AzureV2_CL', 'HackerViewLog_AzureV2_CL') | summarize MB = sum(Quantity) by DataType`.
- **`#DONT_CORR#` in the rule descriptions** tells the Microsoft Defender portal not to merge these alerts with other incidents. Leave it there.
- **API key change.** Add the connection again with the same name and the new key.

## Troubleshooting

| Problem | What to do |
|---|---|
| **Connect** fails | Check the API key, and that your subscription includes the platform. Check that you have the Contributor role |
| **Connect** fails with `ExpiredAuthenticationToken` | The Azure page was open too long. Reload the page, sign in again if Azure asks, and add the connection again. Your API key is not the problem |
| The connector shows *Connected* but a table is empty | The feed may have no new finding since you connected. Wait for a new finding, then run the query in [Check that data arrives](#check-that-data-arrives) |
| All tables of a connector stopped | The key may have expired or changed. Add the connection again with the same name and a new key |
| A query says that a table does not exist | The connector of that table is not connected |
| No alerts | Check that you created the rules from the templates, and that they are enabled |
| Rule health shows *PartialSuccess* with *entities were dropped* | The finding lacks a value, for example a leaked account with no computer name. The alert and the incident are still created. Nothing to do |
| A playbook says that no CTM360 ID was found | Check that the playbook fits the rule of the incident, see [Playbooks](#playbooks). If it does, delete the rule, add it again as in [step 3](#step-3-create-the-analytic-rules), and use a new incident |
| A playbook cannot add its comment | Give its managed identity the Microsoft Sentinel Responder role |
| A playbook run shows *Failed* | Read its comment on the incident: it says what CTM360 answered, for example that the API key is not valid |
| Every finding appears twice | Two connections use the same CTM360 account, or an old connector still runs |

To see errors of the connectors, turn on [health monitoring](https://learn.microsoft.com/azure/sentinel/monitor-data-connector-health) and run:

```kusto
SentinelHealth
| where SentinelResourceType == 'Data connector' and Status != 'Success'
| order by TimeGenerated desc
```

## Support

Send questions to [monitor@ctm360.com](mailto:monitor@ctm360.com). Include the name of the connector, the time of the problem and the error message. **Never send your API key.**
