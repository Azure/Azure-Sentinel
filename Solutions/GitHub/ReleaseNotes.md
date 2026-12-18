| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                                                       |
|-------------|--------------------------------|--------------------------------------------------------------------------|
| 3.5.5       | 30-11-2026                     | Fixed **GitHubAuditData Parser** to fall back to the original TimeGenerated when the source creation timestamp is missing or cannot be converted, across polling, V2, and V3 audit logs. |
| 3.5.4       | 28-10-2026                     | Migrated 13 **Analytic Rules** to Microsoft Defender XDR **Custom Detections** and packaged V3.1 solution. |
| 3.5.3       | 15-10-2026                     | Added CCF rate-limit and Azure Storage migration guidance, clarified the Azure Government Blob streaming limitation in both audit connectors, and updated Azure Storage setup guidance. Documented Webhooks V1's Azure Government limitation and migration to V2; added automatic Azure Government authentication selection, deployment guidance, and an updated Function package for GitHub Webhooks V2, with connector metadata version 1.0.2. |
| 3.5.2       | 15-09-2026                     | Added new audit fields in the CCF and Azure Storage connectors while preserving existing output column names and types, providing shared documentation for the schema of V2 and V3 tables. Enabled system-assigned identity on new and existing Event Grid topics while preserving existing principals, tags, and attached user-assigned identities; Added Create/Use existing sender-permission choices. |
| 3.5.1       | 13-08-2026                     | Added source storage subscription and resource group details to the Azure Storage data connector request for authorization validation. |
| 3.5.0       | 30-07-2026                     | Promoted the GitHub Azure Storage Audit Logs data connector to GA, add multi-stream support, and updated its generated configuration with advanced Event Grid filters. |
| 3.4.0       | 25-06-2026                     | Added all api.request fields and created V3 table for AzStorage connector         |
| 3.3.1       | 17-06-2026                     | Added SAS related instruction.          |
| 3.3.0       | 04-06-2026                     | Introducing a new Azure Storage CCF GitHub Audit Log Connector for Public Preview.          |
| 3.2.1       | 04-05-2026                     | Migrated Parsers and Workbooks to `githubscanaudit` CLv1 & CLv2 union alias.          |
| 3.2.0       | 24-04-2026                     | Added **GitHub Webhook V2** data connector (CLv2/Logs Ingestion API) public preview. |
| 3.1.4       | 19-03-2026                     | Fix NRT 2FA rule for new parser format. |
| 3.1.3       | 29-01-2026                     | Promoted GitHub Enterprise Cloud Audit Log CCF connector from Public Preview to GA. |
| 3.1.2       | 24-11-2025                     | Added clarity to Github Enterprise Audit CCF connector definition to use API URL. |
| 3.1.1       | 13-11-2025                     | Fixed URL handling for GitHub Enterprise Audit CCF connector.|
| 3.1.0       | 05-11-2025                     | Updated Github Enterprise Audit CCF connector to use full URL instead of enterprise name. |
| 3.0.9       | 05-09-2025                     | Enhancements to user guidance for connecting GitHub Enterprise audit logs connector                      |
| 3.0.8       | 26-08-2025                     | Removed deprecated tag from webhook connector.                      |
| 3.0.7       | 19-06-2025                     | Introducing a new CCF-based GitHub Enterprise Audit connector to replace the CLV1 connector                      |
| 3.0.6       | 26-04-2024                     | Repackaged for fix on parser in maintemplate to have old parsername and parentid.                    |
| 3.0.5       | 18-04-2024                     | Repackaged to fix parser issue.                                                  |
| 3.0.4       | 04-04-2024                     | Updated Entity Mappings in **Analytic Rules**.                                                 |
| 3.0.3       | 31-01-2024                     | Updated the solution to fix **Analytic Rules** deployment issue.              |
| 3.0.2       | 06-11-2023                     | Updated the **Workbook** name to resolve the issue of multiple keywords.  |
| 3.0.1       | 22-08-2023                     | Modified **GitHubWorkbook** to add new features (a.Filtering by organizations, b.Filtering by repository topics).  |
| 3.0.0       | 17-07-2023                     | **Data Connectors** description updated & Code Enhancements added for **Workbooks**. |