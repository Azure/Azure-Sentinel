| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                                                 |
|-------------|--------------------------------|--------------------------------------------------------------------|
| 3.2.1       | 29-12-2026                     | Fixed Box CCF Add connection template validation by referencing the inner workspace parameter correctly, including for workspace names containing hyphens. |
| 3.2.0       | 10-12-2026                     | Added multi-enterprise support to the Box CCF Data Connector with independent connections and Enterprise ID attribution for new connections; existing connections continue collecting unchanged. The connection pane submits client credentials directly and uses the Add connection button label. |
| 3.1.9       | 07-12-2026                     | Fixed **CCF Data Connector** Enterprise ID parameterization during OAuth2 authentication and aligned the DCR session_id type with the BoxEventsV2_CL destination table schema. |
| 3.1.8       | 02-12-2026                     | Updated **Analytic Rule** Box - Abnormal user activity so it compares each user's last hour with their own hourly baseline over the previous 14 days. |
| 3.1.7       | 19-10-2026                     | Updated rule to compare the new user's email domain with the corporate domain from SrcUserUpn, normalizing both to lowercase. |
| 3.1.6       | 11-08-2026                     | Added top-level action_by ingestion and exposed recorded_at through the parser. |
| 3.1.5       | 09-07-2026                     | Updated **Parser** and **CCF Data Connector** DCR. |
| 3.1.4       | 13-04-2026                     | Deprecate Box Events (using Azure Function) |
| 3.1.3       | 24-03-2026                     | Rename to Box Events (via Codeless Connector Framework) |
| 3.1.2       | 29-10-2025                     | Updated KQL queries in Workbook to use EventEndTime instead of TimeGenerated for time-based filtering |
| 3.1.1       | 10-02-2025                     | Advancing CCP **Data Connector** from Public preview to Global Availability.|
| 3.1.0       | 06-12-2024                     | Added new CCP **Data Connector** and modified **Parser**.           |
| 3.0.1       | 18-08-2023                     | Added text 'using Azure Functions' in **Data Connector** page.      |
| 3.0.0       | 19-07-2023                     | Manual deployment instructions updated for **Data Connector**.		|
