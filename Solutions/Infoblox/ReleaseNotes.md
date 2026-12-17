| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                          |
|-------------|--------------------------------|---------------------------------------------|
| 3.1.3       | 17-12-2026                     | Secured the Dossier lookup endpoint with Microsoft Entra authentication, added input validation and KQL string escaping, fixed the playbook table schema names by changing them from dynamic to static, and added descriptions to the custom table schemas for all tables. |
| 3.1.2       |   01-09-2026                   | Migrated Dossier data ingestion in InfobloxCloudDataConnector to the Log Ingestion API (DCE/DCR) and updated the Data Connector UI page. |
| 3.1.1       | 26-08-2026                     | Protected Infoblox API keys using secure workflow parameters and secured HTTP action inputs and outputs. |
| 3.1.0       |   17-07-2026                   | Updated playbooks, parsers, workbooks and analytic rule from SOC insight v1 to Infoblox for IQ for Threat Defense (SOC insight v2). |
| 3.0.2       |   19-06-2025                   | Added flags for Asset, Indicator, Event and Comment in InfobloxSOCGetInsightDetails playbook. Updated Workbook, Parser and Analytic rule.<br> Migrated checkpoint from file share to azure tables.           |
| 3.0.1       |   07-11-2024                   | Bug fix in Infoblox_Workbook **Workbook**   |
| 3.0.0       |   15-07-2024                   | Initial Solution Release                    |
