| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                          |
|-------------|--------------------------------|---------------------------------------------|
| 3.0.3       | 02-12-2026                     | Removed the obsolete WEBSITE_NODE_DEFAULT_VERSION app setting from the Premium Function App ARM template. The connector runs on Python 3.11 and all Python runtime settings are unchanged. No change to the Flex template |
| 3.0.2       | 13-08-2026                     | Added whitelist domain feature to Submit-URL-VMRay-Analyzer playbook. Reworked VMRay-Sandbox_Outlook_Attachment playbook to write results to a Log Analytics custom table and create incidents via a scheduled analytics rule, so they surface in both Microsoft Sentinel and Microsoft Defender. Fixed data connector workbook/graph queries to use the ThreatIntelIndicators table instead of the deprecated ThreatIntelligenceIndicator table |
| 3.0.1       | 07-11-2025                     | Fixed Premium ARM template                  |
| 3.0.0       | 23-07-2025                     | Initial Solution Release                    |
