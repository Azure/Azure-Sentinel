# ORCAPOT - Enrich IP (Sentinel playbook)

A Microsoft Sentinel playbook (Logic App) that enriches an **IP entity** with
ORCAPOT trap intelligence and posts the result back to the incident as a comment.

## What it does

1. Triggers on a Microsoft Sentinel **IP entity** (run on-demand from an entity,
   or via an automation rule).
2. Calls ORCAPOT enrichment:
   - no token → `GET {BaseUrl}/api/v1/public/ip/{ip}` (global, aggregate-safe),
   - with a token → `GET {BaseUrl}/api/v1/ip/{ip}` + `X-API-Token` (adds
     per-tenant trap hits, ATT&CK techniques).
3. Maps the verdict to a suggested severity (`malicious`→High, `suspicious`→Medium,
   `clean`→Informational, `unknown`→None).
4. Adds an incident comment with verdict, score, AI-bot flags, network
   classification, ASN/country and (with a token) per-tenant context.

## Deploy

```bash
az deployment group create \
  --resource-group <rg> \
  --template-file azuredeploy.json \
  --parameters PlaybookName=ORCAPOT-Enrich-IP \
               ApiToken=<optional-orcapot-token>
```

Parameters: `PlaybookName`, `OrcapotBaseUrl` (default `https://orcapot.com`),
`ApiToken` (securestring, optional).

## Post-deployment

1. The playbook uses a **system-assigned managed identity**. Grant it the
   **Microsoft Sentinel Responder** role on the workspace/resource group so it
   can read the entity and write the incident comment.
2. Attach it to an **automation rule** (e.g. on incident creation where an IP
   entity is present) or run it on-demand from the IP entity side pane.

## Notes

- The enrichment endpoints (`/api/v1/public/ip/{ip}` and `/api/v1/ip/{ip}`) are
  defined in [`../../../API-CONTRACT.md`](../../../API-CONTRACT.md) §4 and are
  pending deployment on the ORCAPOT side; the TAXII data connector and analytics
  rule work independently of them.
- The single HTTP action sends `X-API-Token` in every call; when the token
  parameter is empty the header is empty and the public endpoint ignores it, so
  no per-tenant data is requested without a token.
