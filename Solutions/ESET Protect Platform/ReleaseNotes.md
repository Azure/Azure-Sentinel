| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                                                         |
|-------------|--------------------------------|----------------------------------------------------------------------------|
| 3.3.2       | 10-12-2026                     | Promoted the ESET Connect CCF **Data Connector** to General Availability (GA). Clarified the CloudOfficeTenantUuid custom-table description, documented legacy Function App table schemas, and fixed its table names to IntegrationTable_CL and IntegrationTableIncidents_CL; CCF polling configuration is unchanged. |
| 3.3.1       | 20-11-2026                     | Corrected RestApiPoller delta-token property names and placement for incremental detection and incident ingestion. Transferred solution publisher and support ownership to Microsoft; the CCF connector is in public preview. |
| 3.3.0       | 02-07-2026                     | Created a new CCF Connector for all the products of ESET Protect Platform and updated the **Parser** to normalize data from both the legacy Azure Functions connector (IntegrationTable_CL) and the new CCF connector (IntegrationTableV2_CL)  |
| 3.1.1       | 25-04-2025                     | Add the location parameter to ARM template and update the email address.   |
| 3.1.0       | 06-02-2025                     | Updated **Data Connector** FunctionApp code to work with old param and new |
| 3.0.0       | 04-11-2024                     | Initial Solution Release                                                   |
