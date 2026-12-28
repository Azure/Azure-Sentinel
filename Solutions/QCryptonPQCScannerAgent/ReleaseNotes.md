| **Version** | **Date Modified (DD-MM-YYYY)** | **Change History**                                                                 |
|-------------|--------------------------------|------------------------------------------------------------------------------------|
| 3.0.3       | 24-12-2026                     | CNSA 2.0 Level 5 upgrade: all hybrid PQ key exchange references updated from X25519MLKEM768 (ML-KEM-768) to SecP384r1MLKEM1024 (ML-KEM-1024) across analytic rules, UI definition, and ARM template. |
| 3.0.2       | 22-12-2026                     | Added Azure Government cloud endpoint guidance. Synchronized solution version to 3.0.2. Updated author support email. Set TemplateSpec to false for 3.x.x packaging. |
| 3.0.1       | 14-12-2026                     | Version bump and repackaging. Updated solution manifest component paths to match repository folder names. Bumped data connector, analytic rule, and solution component versions to 3.0.1. Corrected analytic rules count from 6 to 15 in solution description. |
| 3.0.0       | 04-11-2026                     | Initial release of the QCrypton PQC Scanner Agent solution. Includes: 1 **Data Connector** (Codeless Connector Framework — RestApiPoller, polling QCrypton API for internal network scan findings); 15 scheduled **Analytic Rules** (6 core rules for network appliance quantum-vulnerable certificate, internal endpoint weak TLS, new quantum-vulnerable appliance detection, PQC-ready appliance confirmation, high-risk internal endpoint, appliance certificate expiring with classical algorithm; plus 9 vendor-specific rules for Palo Alto, Cisco, and Fortinet appliance firmware, inspection coverage, and VPN/IPSec configuration); 1 **Workbook** (Internal Network PQ Readiness dashboard with vendor breakdown, trend analysis, and certificate expiry tracking); 1 **Playbook** (Teams notification on Sentinel incidents). |

> **Cryptographic-claims notice** — This solution is a *detection and assessment* tool. It scans
> network appliances and internal endpoints for cryptographic posture and reports findings into
> Microsoft Sentinel. References to algorithm names (ML-KEM, ML-DSA, X25519MLKEM768, etc.)
> describe what the scanner *detects and classifies*, not cryptographic operations performed by
> the solution itself. This solution does not implement, bundle, or certify any cryptographic
> module. Any CMVP/FIPS certification claims apply to the underlying QCrypton product modules
> and should be verified independently with the vendor at <https://www.qcrypton.com/compliance>.
