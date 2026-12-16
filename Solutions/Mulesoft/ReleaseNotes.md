| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                              |
|-------------|--------------------------------|---------------------------------------------------|
| 3.2.3       | 11-12-2026                    | Promoted the MuleSoft CloudHub Application Logs Push CCF **Data Connector** to General Availability (GA). Added descriptions for log and alert table timestamps; polling configurations are unchanged. |
| 3.2.2       | 23-11-2026                    | Added CloudHub 1.0/2.0 selection with shared Connected App OAuth2 credentials and one MulesoftCloudhubAlerts_CL destination, distinguished by CloudHubVersion; preserved parser access to historical 2.0 data, removed Basic for new CCF connections and corrected ARM workspace resolution. Simplified the CCF configuration UI, documented snapshots and migration, and changed Alerts polling to every 24 hours with a 48-hour connectivity window to reduce repeated collection without claiming ingestion deduplication. |
| 3.2.1       | 17-08-2026                    | Promoted MuleSoft CloudHub Alerts CCF connector from Public Preview to GA. |
| 3.2.0       | 02-07-2026                    | Fixed Data Connectors Count issue on UI. |
| 3.1.0       | 17-06-2026                    | Added MuleSoft CloudHub `Alerts` CCF Connector & `Logs` CCF Push Connector for real-time log streaming via Log4j HTTP appender.<br> Updated Definition file by removing empty instructions. |
| 3.0.2       | 09-09-2024                    | Updated the python runtime version to 3.11         |
| 3.0.1       | 13-06-2024                    | Updated **Data Connector** instructions to notify Cloudhub Application support.     |
