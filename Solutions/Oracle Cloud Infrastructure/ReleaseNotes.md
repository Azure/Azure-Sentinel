| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                                                          |
|-------------|--------------------------------|-----------------------------------------------------------------------------|
| 3.2.3       | 15-12-2026                     | Fixed **Data Connector** (CCF) DCR mappings (`SrcIpAddr`, `oci-original-url`) and stopped ingesting `Authorization`, `opc-obo-token`, `Cookie`, and identity credential values. Updated **Parser** (`OCILogs`) and added `OracleCloudInfraConnector` (`OCI_LogsV2_CL`) alongside `OracleCloudInfrastructureLogsConnector` (`OCI_Logs_CL`) across **Analytic Rules**, **Hunting Queries**, **XDR Detections**, and **Workbooks**. |
| 3.2.2       | 22-10-2026                     | Added Defender XDR custom detections and Defender XDR workbook support. |
| 3.0.11       | 21-08-2026                     | Prevent identity credential ingestion. |
| 3.0.10      | 26-05-2026                     | Updated OCI connector UI to include IAM permissions guidance and removed the "Important -" label. |
| 3.0.9       | 10-02-2026                     | Add support for group Cursor                                                |
| 3.0.8       | 05-02-2026                     | fix name in package 3.0.7                                                   |
| 3.0.7       | 26-01-2026                     | Improve Instructions part of the connector with more InfoMessage.           |
| 3.0.6       | 09-12-2025                     | Support Multistream + multi partition.       |
| 3.0.5       | 13-11-2025                     | Updated partition id text box's description with zero-based indexing.       |
| 3.0.4       | 22-09-2025                     | Updated the OCI **CCF Data Connector** instructions to include information about the partition ID limitation.		 							 |
| 3.0.3       | 25-08-2025                     | Moving OCI **CCF Data Connector** to GA		 							 |
| 3.0.2       | 14-07-2025                     | Introduced new **CCF Connector** to the Solution - "OCI-Connector-CCP-Definition".|
| 3.0.1       | 05-10-2023                     | Manual deployment instructions updated for **Data Connector**.               |
| 3.0.0       | 21-08-2023                     | Modified the **Parser** by adding Columnifexists condition to avoid errors. |
