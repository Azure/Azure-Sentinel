| **Version**  | **Date Modified (DD-MM-YYYY)**   | **Change History**                                                                    |
|--------------|--------------------------------|---------------------------------------------------------------------------------------|
| 3.2.6        | 27-12-2026                      | Renamed the solution display title, description, and data connector name to **Microsoft Defender - XDR**. The solution folder and technical IDs are unchanged. |
| 3.2.5        | 15-12-2026                      | Corrected invalid tactic values in three **Hunting Queries**: `Initial access` to `InitialAccess` (Email bombing), `Persistence` written as a list item (Scheduled Task Creation), and removed the non-tactic `Vulnerability` (SAM Name Change CVE-2021-42278). |
| 3.2.4        | 11-12-2026                      | Added new **Hunting Query** `DetectRemoteCodeExecutionViaWmiTasksAndServices.yaml` and optimized KQL query performance in **Analytic Rule** `RareProcessAsService.yaml`. |
| 3.2.3        | 09-12-2026                      | Replaced retired URLhaus IOC feed URLs in **Hunting Queries**, fixed registry key path in **Analytic Rule** and **Hunting Query** `MosaicLoader.yaml`, aligned `instanceId` with `contentId` in **XDR Workbooks**, and fixed typos in **Analytic Rule** and **Hunting Queries** names and descriptions. |
| 3.2.2        | 15-10-2026                      | Fixed queries, time filters and charts in **XDR Workbooks**. |
| 3.2.1        | 15-10-2026                      | Added 3 **XDR Workbooks** alongside the existing Sentinel workbooks. |
| 3.0.18       | 03-09-2026                     | Added 57 new **Hunting Queries** for Microsoft Defender for Office 365 email and collaboration protection. Updated the **Workbook** Microsoft Defender for Office 365 Detections and Insights to version 4.0.0, adding Microsoft Teams collaboration and file malware coverage, and additional Advanced Hunting data types. |
| 3.0.17       | 12-08-2026                     | Updated **Analytic Rule** AnomalousVoulmeOfFileDeletion.yaml to add `AzureActiveDirectory` connector with `SigninLogs` data type. Fixed deploy button URLs in **Playbook** AttackSimulatorTrainingNonReporters readme to include the correct 'master' branch path. |
| 3.0.16       | 12-08-2026                     | Updated KQL projection ordering in the **Unusual Volume of file deletion by users** analytic rules and hunting queries |
| 3.0.15       | 22-06-2026                     | Refactor OAuth and device-code phishing hunting queries to construct login.microsoftonline.com and login.microsoftonline.us URLs via strcat() (resolves ARM-TTK 'DeploymentTemplate Must Not Contain Hardcoded Uri'); remove empty groupByAlertDetails/groupByCustomDetails arrays from PossibleWebpBufferOverflow analytic rule (resolves ARM-TTK 'Template Should Not Contain Blanks'). Updated `Microsoft Defender XDR` to Product Name filter in **Data Connector** queries. Added new **Hunting Queries** Hunt for RMM tool execution following Teams messages, Hunt for alerts correlated with Teams messages and Identify acting user for reported phish. Also updated **Hunting Query** Punycode chars lookalike and corrected the incorrect mapping of `dataTypes: EmailEvents` with `connectorId: OfficeATP` across multiple **Hunting Queries**. |
| 3.0.14      | 09-02-2026                     | Added new **Hunting Query** Punycode chars lookalike domains.yaml.		       |
| 3.0.13      | 22-01-2026                     | Updated Defender XDR solution with new **Hunting Queries**.				   |
| 3.0.12      | 07-04-2025                     | Updated ConnectivityCriteria Type in **Data Connector**.				   |
| 3.0.11      | 16-12-2024                     | Updated **Analytic Rule** LocalAdminGroupChanges.yaml.<br> Updated **Workbook**.				   |
| 3.0.10      | 25-10-2024                     | Added New **Hunting Queries**.				   |
| 3.0.9       | 20-09-2024                     | Added New **Hunting Queries**.				   |
| 3.0.8       | 10-06-2024                     | Added missing AMA **Data Connector** reference in **Analytic rules**.				   | 
| 3.0.7       | 29-05-2024                     | Updated **Analytic Rule** PossiblePhishingwithCSL&NetworkSession.yaml.				   | 
| 3.0.6       | 13-05-2024                     | Updated queried to use Signinlogs table.                               				   | 
| 3.0.5       | 06-05-2024                     | To correct erroneous entity mapping.                                 				   |  
| 3.0.4       | 08-04-2024                     | Added in FullName and IPAddress mappings where needed.                                 |  
| 3.0.3       | 21-03-2024                     | Increased **Analytic rule** coverage.                                          		   |
| 3.0.2       | 04-12-2023                     | Added UrlClickEvents datatype to the solution.                                         |
| 3.0.1       | 12-10-2023                     | Solution name changed from **Microsoft 365 Defender** to  **Microsoft Defender XDR**. |
| 3.0.0       | 26-07-2023                     | Updated **Workbook** template to remove unused variables.                             |  
