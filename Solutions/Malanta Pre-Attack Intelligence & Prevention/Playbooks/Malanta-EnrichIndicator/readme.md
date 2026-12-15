# Malanta - Look up a domain or IP

Looks one domain or IP address up in Malanta on demand, without an incident. It runs the same live Malanta API lookups as Malanta-EnrichIncident:
- verdict, classes and source-provided attribution;
- clusters with their members, and which other members your DNS, web, network and Defender for Endpoint data shows contact with;
- for domains: Malanta's latest DNS records, WHOIS registration, latest certificate, flagged co-hosted domains and malicious code repositories.

The result is written to `MalantaPlaybookAudit_CL` (one `enrich` row, no incident). Read it with `MalantaEnrichment("<indicator>")`, or as a graph with `MalantaClusterEdges("<domain>")`, or on the workbook's **Look up** tab. The playbook comments on nothing and changes nothing outside the workspace. The record carries the `TlpLevel` parameter (default `AMBER`) as `tlp`, and the Look up tab shows it with the result and in **Result as JSON**. The audit fields are the same as for Malanta-EnrichIncident (see its readme).

## Starting a lookup
- **From the workbook:** Malanta Pre-Attack Intelligence & Prevention -> **Look up** tab: type the domain or IP in **Indicator** and press **Look up**. Alternatively, select a row on the **Matches** tab and press **Look up the selected indicator**. Refresh after about a minute.
- **From anything else:** run the playbook's `manual` trigger through Azure Resource Manager with the body `{"indicator": "example.com"}`. An optional `"type"` of `"domain"` or `"ip"` overrides detection (digits and dots, or a colon, mean an IP address).
- **The trigger's callback URL** (shown in the Logic App designer) also starts the playbook, without Azure sign-in: treat it as a secret and don't share it.
- **Run history:** the Malanta API key never appears in it, but the lookup results the playbook copies into its comment, variables and audit rows do. They are Malanta intelligence (TLP:AMBER): give access to the playbook's run history as you would to the incidents.

## Permissions
- **Users who press Look up** need permission to run the playbook's trigger (`Microsoft.Logic/workflows/triggers/run/action`), for example **Logic App Contributor** on this playbook. Without it, the button shows an authorization error.
- **The playbook's managed identity** gets Log Analytics Reader (workspace), Key Vault Secrets User (vault) and Monitoring Metrics Publisher (audit data collection rule) from the template. It has no Microsoft Sentinel role: it doesn't read or change incidents.

## Prerequisites
- An Azure Key Vault in the playbook's resource group, using the Azure RBAC permission model, with the Malanta API key as a secret (default name `malanta-api-key`).
- The Microsoft Sentinel workspace in the same resource group.

## Settings
`IncludeInfrastructure` (true), `IncludeCodeRepos` (true), `MaxClusterMembers` (5), `SightingDays` (14; 0 turns the search off).
