# Malanta - Enrich incident

Adds Malanta context to a Microsoft Sentinel incident, in one comment per run.

For each domain, URL host and public IP address in the incident (up to `MaxEntities`, default 20, de-duplicated, domains first), the comment shows, from the live Malanta API:
- **Verdict:** verdict and score band, IOPA/IOC classes, first observed, last observed and last classified times, and source-provided attribution (Malanta `apt_names`).
- **Clusters** (up to 3; infrastructure groupings, not actors): type, class, confidence, status, member count, actor names, and the first members with their classes (`MaxClusterMembers`, default 5). IP addresses have clusters too.
- **Seen in your environment:** which other members of those clusters appear in your DNS (ASIM), web and network sessions (ASIM) and Defender for Endpoint network events in the last `SightingDays` days (default 14; 0 turns it off), with the number of hosts and the last date.
- For domains (`IncludeInfrastructure`, on by default):
  - **DNS:** Malanta's latest A, AAAA, CNAME, NS and MX records, with the date last seen.
  - **WHOIS:** registration date, expiry, registrar and name servers. Registrant contacts are never shown.
  - **Certificate:** the latest certificate Malanta observed (subject, issuer, validity, number of SAN names, self-signed, SHA-256 fingerprint), marked if expired. The SHA-256 fingerprint can be searched in public Certificate Transparency logs and in Malanta's API.
  - **Co-hosted domains:** how many domains share the domain's IP addresses, and how many of the first 100 Malanta flags, with examples.
- **Malicious code repositories** (`IncludeCodeRepos`, on by default): public repositories that contain the domain and that Malanta's repository verdict flags as malicious. Repositories that merely mention the domain (for example blocklists) are counted but not listed.

Each section says "n/a (HTTP ...)" when a lookup fails, and the comment ends with the time of the lookup. The same details are written to `MalantaPlaybookAudit_CL` (`Detail`) for the workbook and hunting.
- **Subdomains:** Malanta answers for registrable domains. When a subdomain is rejected, the playbook strips one label at a time (up to four) and labels the result as an apex-level verdict.
- **UNKNOWN** is shown as "not flagged by Malanta", never as benign.
- **Re-runs:** entities already enriched for the incident are skipped (from `MalantaPlaybookAudit_CL`), so re-runs don't repeat comments; a lookup that failed is tried again on the next run.
- **What leaves your tenant:** only domains and public IP addresses. Private, loopback, link-local and carrier-grade NAT addresses and single-label names are never sent to Malanta, and neither are your machines' host names unless you turn on `IncludeHostNames`.
- **Run history:** the Malanta API key never appears in it, but the lookup results the playbook copies into its comment, variables and audit rows do. They are Malanta intelligence (TLP:AMBER): give access to the playbook's run history as you would to the incidents.
- The comment starts with a TLP banner and is capped at 30,000 characters.
- The playbook tags the incident `Malanta-Enriched` and never closes or downgrades an incident.
- **Malanta API calls per domain:** up to 9 read-only calls (reputation, clusters, DNS records, WHOIS, certificates, co-hosted domains, code repositories, and two batch reputation checks), plus up to 4 more reputation lookups when a subdomain is reduced to its registrable domain; about 10-25 seconds per domain.

## Audit record (`MalantaPlaybookAudit_CL`, `Action == "enrich"`)

One row per entity and run. `Result` is the Malanta verdict (or `HTTP <code>` when the lookup failed); `Detail` holds:

| Field | Meaning |
|---|---|
| `lookupName` | The name looked up: the entity itself, or the registrable domain of a host name |
| `status` | HTTP status of the reputation lookup |
| `tlp` | The playbook's `TlpLevel` (for example `AMBER`): the handling level for this record and anything copied from it |
| `scoreBand`, `labels` | Malanta score band and classes (IOPA, IOC) |
| `clusters` | Up to 3 clusters: `id`, `type`, `class`, `confidenceBand`, `members` (count), `actors` (source-provided actor names), `membersShown` (the listed members: `value`, `labels`) |
| `seenMembers` | Other members of those clusters seen in your logs: one `[member, hosts, sources, lastSeen]` entry each (`sources` like `DNS/Defender`, `lastSeen` as yyyy-MM-dd) |
| `seenStatus` | The search behind `seenMembers`: `ok` (ran; an empty list means none seen), `failed` (the query failed), `not run` (no other members, or `SightingDays` is 0) |
| `dnsRecords` | Malanta's latest A, AAAA, CNAME, NS and MX records, as `TYPE value` |
| `registeredAt` | WHOIS registration date |
| `certificate` | Latest certificate: `subject`, `issuer`, `notAfter`, `sha256` and `sha1` fingerprints, and Malanta's `id`. Log Analytics stores the id in lower case while Malanta's `/v1/certificates/{id}` expects upper case, so look certificates up by `sha256` (`/v1/certificates?sha256=`). |
| `cohostedFlagged` | Co-hosted domains Malanta flags (from the first 100), with their classes |
| `maliciousRepos` | Code repositories with a malicious Malanta repository verdict: URL, indicator count, how found |

The `MalantaEnrichment` function returns the latest of these per entity as columns.

## Prerequisites
- An Azure Key Vault in the playbook's resource group, using the Azure RBAC permission model, with the Malanta API key as a secret (default name `malanta-api-key`).
- The Microsoft Sentinel workspace in the same resource group.

## What the deployment creates
- The Logic App with a system-assigned managed identity.
- A Microsoft Sentinel connection that uses that identity.
- The `MalantaPlaybookAudit_CL` table and its data collection rule (shared by all Malanta playbooks).
- Role assignments for the identity:
  - Microsoft Sentinel Responder (resource group)
  - Log Analytics Reader (workspace)
  - Key Vault Secrets User (vault)
  - Monitoring Metrics Publisher (audit data collection rule)

## After deployment
1. In the Microsoft Defender portal, **Settings** -> **Microsoft Sentinel** -> **Playbook permissions**, allow Microsoft Sentinel to run playbooks in this resource group (the setup form does this for you).
2. Create an automation rule that runs the playbook, for example on incidents created by the Malanta analytics rules.
3. Role assignments can take 10-15 minutes to take effect.
