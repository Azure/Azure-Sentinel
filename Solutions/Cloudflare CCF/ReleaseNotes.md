| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History** |
|------------|-------------------------------|--------------------|
| 3.3.0       | 15-12-2026                     | Added the CloudflareAuditLogs_CL table for Audit Logs v2 and legacy Audit Logs, with one Blob collector and DCR routing audit events to CloudflareAuditLogs_CL and other events to CloudflareV2_CL. Audit events are no longer written to CloudflareV2_CL; update existing queries, analytics rules, and workbooks to use CloudflareAuditLogs_CL. Legacy ActionResult values are converted to success or failure. Updated the packager to generate both outputs and use typed role assignments for first-party Storage grants. |
| 3.2.0       | 13-11-2026                     | Added isolated per-account Blob collectors with first-party authentication and Event Grid managed identity, account-aware ASIM mappings, and descriptions for all 498 output columns. |
| 3.0.4      | 17-08-2026                    | Added source storage subscription and resource group details to the data connector request for authorization validation. |
| 3.0.3      | 11-05-2026                    | Modified workbook file and fixed workbook metadata to reference Cloudflare parser and CCF connector; added deployment prerequisites note to connector description |
| 3.0.2      | 22-04-2026                    | Fixed DCR transformKql for Type field and corrected invalid field data types |
| 3.0.1      | 08-12-2025                    | Fixed invalid GUIDs, updated analytic rules, aligned URL entity mappings with legacy Cloudflare solution |
| 3.0.0      | 02-10-2025                    | Includes all CCF connector definitions and configurations. |
