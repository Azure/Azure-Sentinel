# IsMalicious Enrich Incident Domains, URLs and File Hashes

Companion of `IsMalicious-EnrichIncidentIPs`, built from the same template: when a Microsoft Sentinel incident is
created, the playbook reads its domain (DNS), URL and file hash entities, looks each one up with the IsMalicious
reputation API (`GET https://api.ismalicious.com/check`) and adds one comment to the incident with the verdict, risk
score, confidence, blocklist hits, freshness, reasons, contradictions and a report link for each indicator. Lookups
that fail or return an invalid answer are listed as `unknown` with the HTTP status; on a 401 the row also names
the credential parameters to check and gives the API's explanation of the refusal. No blocking action is taken.

## Prerequisites

- An IsMalicious account. Each indicator looked up consumes one API request; `MaxIndicatorsPerIncident` (1 to 50,
  default 10) caps the lookups per incident.
- The `X-API-KEY` value shown under API credentials on the IsMalicious account page, Base64(`apiKey:apiSecret`), in
  the secure `IsMaliciousCredential` parameter. Or the API key alone in `IsMaliciousCredential` with its secret in the
  secure `IsMaliciousApiSecret` parameter, and the playbook builds the Base64 itself. Leave `IsMaliciousApiSecret`
  empty when `IsMaliciousCredential` holds the `X-API-KEY` value. The API key alone, without its secret, is refused.

## Deployment

Deploy from **Automation > Playbook templates** after installing the isMalicious solution. The workflow is created
**Disabled** (`WorkflowState`).

## Post-deployment

1. Assign the playbook's managed identity the **Microsoft Sentinel Responder** role on the workspace.
2. Grant the Microsoft Sentinel service account **Microsoft Sentinel Automation Contributor** on the playbook's
   resource group.
3. Enable the workflow, run it on a test incident, check the comment, then attach it to an automation rule.

A verdict of `unknown` or a level of `inconclusive` means too little evidence: it is never a safety verdict.
