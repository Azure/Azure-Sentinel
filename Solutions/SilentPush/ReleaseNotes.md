| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History** |
| ---|---|---|
| 3.2.0 | 01-12-2026 | Feeds data connector now supports multiple feeds: add each feed export from the connector page (one poller per feed, all writing to SLP_Feeds_CL). Data source is now required. |
| 3.1.3 | 23-11-2026 | Fixed the data connector error "total retention 30 is smaller than the retention 90" (the table now uses the workspace retention). Fixed "Create playbook" errors for the Full playbooks. SLP_Feeds_CL numeric, boolean and date columns now use proper types. |
| 3.1.2 | 10-11-2026 | Feeds data connector now polls once every 24 hours. Fixed the Marketplace install error about an empty location. Export playbooks no longer use a fixed export: choose the export_category and file_name in the Export action before enabling. |
| 3.1.1 | 04-11-2026 | Added custom connector "deploy it first" link. Fixed errors when creating the Full playbooks from templates. |
| 3.1.0 | 16-09-2026 | Added SilentPush Feeds Data Connector (Codeless/CCP) to ingest Silent Push threat-intel feed exports into SLP_Feeds_CL. |
| 3.0.0 | 20-08-2026 | Initial solution release. |