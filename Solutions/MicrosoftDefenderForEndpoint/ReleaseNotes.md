| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                          |
|-------------|--------------------------------|---------------------------------------------|
| 3.2.2 | 27-12-2026 | Renamed the solution display title, description, and data connector name to **Microsoft Defender - Endpoint Security**. The solution folder and technical IDs are unchanged. |
| 3.2.1 | 15-10-2026 | Added 1 disabled **Defender XDR Custom Detection** (`AquaBlizzardAVHits.yaml`) alongside the existing Sentinel **Analytic Rule** and updated the solution package to 3.2.1. |
| 3.0.7       | 29-07-2026                     | Updated the AquaBlizzardAVHits **analytic rule** by correcting the HostName entity mapping from 'Name' to 'Host' and splitting the long KQL line for readability, removed redundant legacy extend statements from the MDE_Process-IOCs and MDE_Usage hunting queries. Fixed the Deploy to Azure Gov button URLs across playbook READMEs by changing the badge from deploytoazuregovbutton to deploytoazuregovernbutton. |
| 3.0.6       | 24-09-2025                     | Updated MDE **Playbooks** Instructions to use Microsoft Graph SDK  |
| 3.0.5       | 06-08-2025                     | Updated MDE **Playbooks** with newer logic  |
| 3.0.4       | 07-04-2025                     | Updated ConnectivityCriteria Type in **Data Connector**.				   |
| 3.0.3       | 26-07-2024                     | Updated **Analytical Rule** for missing TTP |
| 3.0.2       | 08-07-2024                     | Corrected UI changes in **Playbook's** metadata  |
| 3.0.1       | 24-11-2023                     | Entities has been mapped for **Playbooks**  |
| 3.0.0       | 17-07-2023                     | Initial Solution Release                    |