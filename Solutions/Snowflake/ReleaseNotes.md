| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                                                 |
|-------------|--------------------------------|--------------------------------------------------------------------|
| 3.2.5       | 04-12-2026                     | Added PAT (default), interactive Snowflake OAuth, and Microsoft Entra External OAuth authentication choices to the **CCF Data Connector**, with unattended provisioning and credential-rotation guidance. |
| 3.2.4       | 29-11-2026                     | Corrected the **CCF Data Connector** OAuth redirect URI to the documented `portal.azure.com` host |
| 3.2.3       | 20-11-2026                     | Migrated to Snowflake OAuth |
| 3.2.2       | 21-10-2026                     | Migrated **Analytic Rules** to Microsoft Defender XDR **Custom Detections** (XDR Detections) and the **Workbook** to an XDR Workbook; fixed EventType field in 2 login-failure **Analytic Rules** (LoginEventType). |
| 3.2.0       | 22-09-2026                     | Added V3 Snowflake tables for nested ingestion. |
| 3.1.0       | 04-08-2026                     | Updated **CCF Data Connector** to fix pagination and migrate to V2 tables |
| 3.0.9       | 03-02-2026                     | Updated the **analytic rule** query.|
| 3.0.8       | 22-12-2025                     | Added a 120‑minute ingestion delay for the **Snowflake connector** and updated the parser KQL to surface accurate start/end timestamps.|
| 3.0.7       | 10-12-2025                     | Resolved bug in **CCF Data Connector** related to Output stream for Snowflake tables.    |
| 3.0.6       | 20-11-2025                     | Resolved bug in **CCF Data Connector** related to SQL queries      |
| 3.0.5       | 13-10-2025                     | Updated Parser to support function app table                       |
| 3.0.4       | 23-09-2025                     | Updated parser to extend the normalized fields, and updated Analytic Rules, Workbooks to use CCF connector fields.                              |
| 3.0.3       | 09-09-2025                     | Updated DCR and Poller to prevent redundant data ingestion, improve pagination and handle connection interruptions for **Snowflake CCF connector**|
| 3.0.2       | 20-08-2025                     | Moving Snowflake **CCF Data Connector** to GA.|
| 3.0.1       | 26-05-2025                     | Migrated the **Function app** connector to **CCP** Data Connector and Updated **Parser**|
| 3.0.0       | 31-08-2023                     | Manual deployment instructions updated for **Data Connector** & Convert **Parser** from text to Yaml|           
                                                                                                                 
