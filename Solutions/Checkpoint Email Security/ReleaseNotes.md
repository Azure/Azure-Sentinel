| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History** |
|-------------|--------------------------------|--------------------|
| 3.0.3       | 01-12-2026                     | Corrected API key guidance in the **Data Connector** page and README: audit logs require an Infinity Portal service API key (not Logs as a Service); security events and exceptions use an Email & Collaboration service key. |
| 3.0.2       | 08-10-2026                     | Fixed CheckPointEmailSecurityEvents pagination by sending the scroll ID under requestData, reduced duplicate exception data with daily polling and deduplicating parsers, set API request timeouts to 30 seconds for connectivity-check compatibility, and added DCR dependencies on all custom tables to prevent first-deployment races. |
| 3.0.1       | 21-07-2026                     | Promote CCF Data Connector to GA. |
| 3.0.0       | 08-07-2026                     | Initial release. Added **Data Connector** for Check Point Email Security (via Codeless Connector Framework) ingesting Security Events, Anti-Phishing Exceptions, Spam Exceptions, and Audit Logs data streams. |
