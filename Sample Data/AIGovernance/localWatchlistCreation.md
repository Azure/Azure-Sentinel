# Extending the AI Governance Catalogue

This README describes how to extend the AI Governance Workbook with organisation-specific AI services, products, tools and agents.

The workbook uses public catalogues as a baseline. Local Sentinel Watchlists allow an organisation to add internal products, record local governance decisions, and override public catalogue entries without changing the workbook queries.

Source article: [AI Governance Workbook Part 3: Extending the Catalogue](https://www.linkedin.com/pulse/ai-governance-workbook-part-3-extending-catalogue-jon-shectman-gzofe/)

## Overview

Use this process when:

- an AI service or product is missing from the public catalogue
- an organisation has an approved or prohibited use decision that differs from the public default
- a locally developed AI tool needs to be identified
- an AI agent needs to be governed separately from the underlying AI service
- AI Deep Search finds a candidate that should be added to the standard governance reports

The workbook supports two optional local Watchlists:

| Watchlist alias | Purpose |
|---|---|
| `AIGovernance` | Governs AI products and services generally |
| `AIAgentGovernance` | Governs AI agents, tools, local model hosts and the actions they can perform |

## Important terminology

In this workbook, `Sanctioned=TRUE` means approved or allowed by the organisation's governance policy.

If your organisation uses “sanctioned” to mean prohibited, rename the column and the related labels to avoid ambiguity.

A Watchlist item is one row in the uploaded CSV. You do not upload each row separately. Upload the complete CSV as one Sentinel Watchlist.

## How catalogue and policy data work together

The public catalogue describes the identity of a product or service. The local Watchlist records the organisation's policy decision.

Local entries are merged with the public catalogue. When a local entry matches the same catalogue identity, the local entry takes priority.

Rows marked `Sanctioned=TRUE` are selected automatically in the workbook's sanctioned AI selector. Local entries are labelled `[Local]` so users can see where the policy value came from.

Use a stable `PolicyKey` to represent the policy identity of a product or service:

- reuse the public `PolicyKey` when the product already exists in the public catalogue
- create a stable local `PolicyKey` when no public identity exists
- do not create a second local identity for a product that already has a public identity

## Add a local AI service or product

### 1. Prepare the CSV

Create a CSV file with a header row and one row per AI product, service or tool.

A simple web-service entry looks like this:

```csv
SearchKey,Key,PolicyKey,Provider,Product,Domain,Category,Sanctioned,RiskType,SourceURL,ProcessName,ProcessProductName,ProcessPublisher
openai-chatgpt,openai-chatgpt,openai-chatgpt,OpenAI,ChatGPT,chatgpt.com,AI assistant,TRUE,General AI assistant,https://chatgpt.com,,,
```

A desktop or process-based tool can leave `Domain` empty and populate the process fields instead:

```csv
SearchKey,Key,PolicyKey,Provider,Product,Domain,Category,Sanctioned,RiskType,SourceURL,ProcessName,ProcessProductName,ProcessPublisher
example-agent,example-agent,example-agent,Example Provider,Example Agent,,AI agent,FALSE,Unreviewed AI agent,https://example.com,example-agent.exe,Example Agent,Example Provider
```

The most important fields are:

| Field | Purpose |
|---|---|
| `SearchKey` | Sentinel Watchlist search key and row identity |
| `Key` | Fallback identity when `PolicyKey` is empty |
| `PolicyKey` | Stable policy identity used for matching and selection |
| `Provider` | Product or service provider |
| `Product` | Product or service name |
| `Domain` | Domain used by network telemetry |
| `Category` | Local classification, such as AI assistant or AI agent |
| `Sanctioned` | Whether the organisation approves the item |
| `RiskType` | Local risk description or classification |
| `SourceURL` | URL used to verify the product or service |
| Process fields | Executable and publisher values used by process telemetry |

### 2. Upload the Watchlist

In the Microsoft Defender portal:

1. Open **Microsoft Sentinel > Configuration > Watchlist**.
2. Select **+ New**.
3. Enter a name and description.
4. Set the alias to `AIGovernance`.
5. Select **Local file** as the source.
6. Upload the CSV file.
7. Select `SearchKey` as the search key column.
8. Review the configuration and select **Create**.
9. Wait until the Watchlist status shows **Succeeded** before testing the workbook.

The upload can take several minutes to become available in queries. The alias is important because the workbook uses it to retrieve the local policy data.

### 3. Validate the Watchlist

Check the alias:

```kusto
_GetWatchlistAlias
```

Check the contents:

```kusto
_GetWatchlist('AIGovernance')
```

Then open the workbook and confirm that:

- the local entry appears in the relevant selector
- the item is labelled `[Local]`
- the `Sanctioned` value is reflected in the sanctioned selector
- the product matches the available domain or process telemetry

## How local matching works

The workbook applies the following logic to local entries:

1. Read the latest Watchlist row for each `SearchKey`.
2. Use an explicit `PolicyKey` when one is supplied.
3. Fall back to `Key` when `PolicyKey` is empty.
4. Match against the domain, process, provider or product information available in telemetry.
5. Give local catalogue entries priority over public catalogue entries.
6. Apply the local sanctioned decision to the resulting policy identity.

For local governance, add services that are approved by the organisation or services that are unique to the organisation. Do not duplicate public entries unless the local row is intended to override the public value.

## AI Agent Governance

`AIAgentGovernance` follows the same installation, matching and override model as `AIGovernance`, but it has a narrower purpose.

- `AIGovernance` governs the AI product or service.
- `AIAgentGovernance` governs the agent and the actions it can perform.
- The two Watchlists should be reviewed separately, even when the product and agent come from the same provider.

Approval in `AIGovernance` does not automatically approve an agent. An organisation may allow an AI service while requiring a separate review before an agent can execute actions, access business data or call external tools.

Use the same core identity fields, including `SearchKey`, `PolicyKey`, `Provider`, `Product` and `Sanctioned`. Add agent-specific matching fields where the available telemetry supports them.

The agent Watchlist uses this alias:

```text
AIAgentGovernance
```

An agent can appear in both Watchlists when the underlying service and the agent require separate governance decisions. Keep a stable `PolicyKey` for the agent rather than treating it as the same identity as the underlying service.

## Finding additional services and agents with Deep Search

The catalogue will not contain every new AI service on the day it appears. Use AI Deep Search as a discovery step, not as the final governance decision.

A useful discovery process should identify:

- the official product and provider name
- the primary website and domains
- whether the product is a web service, desktop application, extension or agent
- the product category
- known executable names or publisher information
- the source URL used to verify the entry
- whether the product already exists in the public catalogue

Example searches include:

- `AI coding agents used by developers`
- `enterprise browser agents`
- `desktop AI assistants with Windows executables`
- `AI services with browser extensions`
- `new generative AI productivity tools`

Always verify a candidate against an authoritative product or provider page before adding it. Search results can identify a product, but they should not determine whether the product is sanctioned.

## Add a Deep Search discovery to governance

Use this process when a candidate found by Deep Search should be covered by the standard governance reports:

1. Identify the candidate service or agent.
2. Verify it against the provider's official documentation.
3. Search the public catalogue for an existing identity.
4. Reuse the existing `PolicyKey` when a match exists.
5. Create a new stable identity when no match exists.
6. Add the item to the local `AIGovernance` or `AIAgentGovernance` CSV.
7. Set `Sanctioned` to `TRUE` or `FALSE` according to local policy.
8. Include the domain or process fields that match the available telemetry.
9. Upload the revised CSV to Sentinel.
10. Validate the result in the workbook and record the source URL.

## Reference files

The following files provide useful starting points:

- [Microsoft AI domains sample](https://github.com/Azure/Azure-Sentinel/blob/master/Sample%20Data/AIGovernance/ai_domains.csv)
- [Microsoft AI agents sample](https://github.com/Azure/Azure-Sentinel/blob/master/Sample%20Data/AIGovernance/ai_agent_watchlist.csv)
- [AI Governance Workbook](https://raw.githubusercontent.com/Azure/Azure-Sentinel/refs/heads/master/Workbooks/AIGovernance.json)
- [Example local service Watchlist](https://raw.githubusercontent.com/clivewatson/KQLpublic/refs/heads/master/KQL/Workbooks/AI%20Governance/AIGovernance_PolicyKey%28demo%29.csv)
- [Example local agent Watchlist](https://raw.githubusercontent.com/clivewatson/KQLpublic/refs/heads/master/KQL/Workbooks/AI%20Governance/ai_agent_governance_watchlist%28demo%29.csv)

## Troubleshooting checklist

If a local item does not appear in the workbook:

1. Confirm that the Watchlist alias is exactly `AIGovernance` or `AIAgentGovernance`.
2. Confirm that the Watchlist status is **Succeeded**.
3. Confirm that `SearchKey` is configured as the search key column.
4. Run `_GetWatchlistAlias` and `_GetWatchlist()` to confirm that Sentinel can read the Watchlist.
5. Check that `PolicyKey` is stable and matches the public identity where appropriate.
6. Check that the domain, process name or publisher matches the telemetry in the environment.
7. Confirm that the workbook time range includes the activity being tested.
8. Check that the relevant Defender telemetry is available and retained.

## Governance reminder

Catalogue discovery and governance approval are separate activities. A product can be recognised by the workbook without being approved for use. Use the local Watchlists to record the organisation's decision, and keep the source URL and rationale with the entry wherever possible.
