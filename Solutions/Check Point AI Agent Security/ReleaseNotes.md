| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History** |
|---|---|---|
| 3.2.2       | 06-12-2026                     | Initial release of the **Check Point AI Agent Security** data connector. Sends the risks Check Point identifies on AI agents to the Microsoft-managed `PartnerRiskEvents` shared table through the Azure Monitor Logs Ingestion API; no custom table is created. The data collection rule renames ResourceId, ResourceType and ResourceName to TargetResourceId, TargetResourceType and TargetResourceName. |
