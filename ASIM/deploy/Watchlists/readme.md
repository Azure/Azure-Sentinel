# ASIM Watchlists

Use this page to ASIM Watchlists.

The Advanced Sentinel Information Mode (ASIM) enables you to use and create source-agnostic content, simplifying your analysis of the data in your Advanced Sentinel workspace.

Included watchlists:
* __Source Type:__ Use this watchlist to configure source machines identifying a source type. This watchlist is currenlty used by the Infoblox ASIM parser.
* __Parser Exclusion:__ Use this watchlist to exclude built-in source specific parsers from source agnostic parsers, without editing parsers.
  
For more information, see:

- [Normalization and the Advanced Security Information Model (ASIM)](https://aka.ms/AboutASIM)
<br>
 
| Watchlist | Deploy |
|--------------|--------|
| Source Types | [![Deploy Source Types Watchlist](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FASIM%2Fdeploy%2FWatchlists%2FASimSourceType.json) [![Deploy Source Types Watchlist](https://aka.ms/deploytoazuregovernbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FASIM%2Fdeploy%2FWatchlists%2FASimSourceType.json)|
| Parser Exclusion | [![Deploy Parser Exclusion Watchlist](https://aka.ms/deploytoazurebutton)](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FASIM%2Fdeploy%2FWatchlists%2FASimDisabledParsers.json) [![Deploy Parser Exclusion Watchlist](https://aka.ms/deploytoazuregovernbutton)](https://portal.azure.us/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FAzure%2FAzure-Sentinel%2Fmaster%2FASIM%2Fdeploy%2FWatchlists%2FASimDisabledParsers.json) |

## Raw-event cutoffs

Query-time source parsers mapped by ingestion-time `QueryTimeParsers` metadata support an optional `cutofftime: datetime = datetime(null)` argument. Their updated unifying parsers read `CutoffTimeUtc` from the `ASimDisabledParsers` watchlist and forward it only to the matching raw source parser. Existing positional arguments, filtering parameters, and `pack` behavior are unchanged.

To target built-in functions, use the exact `BuiltInUnifiedParserName` and `BuiltInSourceSpecificParserName` from the ingestion-time mapping, prefixed with `Exclude`, for the watchlist fields. `CallerContext` is the watchlist search key. These identities target only the built-in functions; they are not converted to workspace function names. For example:

| CallerContext | SourceSpecificParser | CutoffTimeUtc |
|---|---|---|
| `Exclude_ASim_Authentication` | `Exclude_ASim_Authentication_AWSCloudTrail` | `2026-12-01T18:00:00Z` |
| `Exclude_Im_Authentication` | `Exclude_Im_Authentication_AWSCloudTrail` | `2026-12-01T18:00:00Z` |

The non-filtering and filtering paths have separate rows. Built-in-targeted rows must not disable or cut off workspace-deployed functions. Workspace templates retain their own exact exclusion keys and caller contexts; a valid cutoff on a mapped workspace source-specific row is also supported with those keys. For example, `ExcludeimAuthentication` with `ExcludevimAuthenticationAWSCloudTrail` targets the workspace filtering parser, independently of the built-in rows above. `Any` caller-context rows still require an exact matching source key; built-in source keys do not become workspace source keys. AWS EC2 action-family built-in rows use the nested `Exclude_ASim_AuditEvent_AWSCloudTrail` or `Exclude_Im_AuditEvent_AWSCloudTrail` context and the exact leaf parser identity, not an exclusion of the CloudTrail parent. Workspace EC2 rows use their workspace identities without translation.

The cutoff is applied on raw `TimeGenerated`, before source parsing or normalization:

- Events strictly before the cutoff remain eligible, including historical queries and events in a waiting period before a future cutoff.
- Events at or after the cutoff are excluded. Existing query-range and other filters still apply independently.
- Normalized-table/native parser calls do not receive the cutoff, so their entire requested time range remains eligible.
- Multiple valid matching cutoffs use the earliest timestamp. A separate applicable full-exclusion row always takes precedence.
- Missing, empty, or malformed cutoff values retain full-exclusion behavior rather than re-enabling a parser. `Any` source exclusions and whole-unifier exclusions remain full exclusions even if a timestamp is present.

Only mapped raw source-specific parsers interpret the cutoff. Unmapped parsers retain their existing exclusion behavior. Do not substitute `ingestion_time()`, `_TimeReceived`, or automatic watchlist timestamps for `CutoffTimeUtc`. This is a single-boundary transition, not a history of ingestion periods or continuous deduplication.

Deploy the updated workspace source and unifying YAMLs together before using workspace cutoff rows. Built-in cutoff rows require the corresponding updated service functions; deploying workspace templates does not update or redirect built-in functions. These examples do not establish that the service's built-in functions have been updated. Existing deployed functions and the legacy `ASIM_GetDisabledParsers` helper must not be assumed to support cutoffs.

