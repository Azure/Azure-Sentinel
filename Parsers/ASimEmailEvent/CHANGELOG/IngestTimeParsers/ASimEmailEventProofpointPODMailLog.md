# Changelog for ASimEmailEventProofpointPODMailLog.yaml

## Version 1.1.0

- (2026-11-24) Declare publisher-provided `QueryTimeParsers` mappings using exact built-in unified and source-specific parser identities. - [PR #15849](https://github.com/Azure/Azure-Sentinel/pull/15849)
- These catalog metadata mappings do not change parser queries, filters, routing, or normalization behavior and do not attest cutoff-aware query-time deployment.

## Version 1.0.0

- (2026-11-23) Set the ingestion-time parser version to 1.0.0 and standardize its display name; parser queries and normalization behavior are unchanged. - [PR #15727](https://github.com/Azure/Azure-Sentinel/pull/15727)
- Rename the display name to `ProofpointPODMailLog_CL EmailEvent ASIM parser`.
- Align Change.Date with Parser.LastUpdated to satisfy static metadata validation.

## Version 0.1.5

- (2026-11-20) Inline the envelope-recipient expression in ParserFilterQuery for where-only raw-retention compilation - [PR #15706](https://github.com/Azure/Azure-Sentinel/pull/15706)
- Preserve missing-recipient handling and row selection; leave ParserQuery unchanged.

## Version 0.1.4

- (2026-11-06) Validate relay IP addresses inline without native IP functions or top-level helpers - [PR #15572](https://github.com/Azure/Azure-Sentinel/pull/15572)
- Keep the transformation source-rooted and preserve valid IPv4, full/compressed IPv6, and IPv4-embedded IPv6 literals in the existing source/destination mappings.
- Reject malformed addresses, CIDR prefixes, zone identifiers, and surrounding whitespace. Validate embedded IPv4 octets before counting them as two IPv6 groups.
- Use the existing transformation-compatible `replace` function for the validation copy; live validation rejected `replace_regex`.
- Validated KQL syntax/semantics and address handling locally; the regression harness is not included in the PR. Live DCR compilation and enablement have not been attempted.

## Version 0.1.3

- (2026-10-30) Normalize missing envelope recipients before filtering and delivery classification - [PR #15463](https://github.com/Azure/Azure-Sentinel/pull/15463)
- Treat an absent `sm["to"]` value as an empty dynamic array for both filtering and delivery classification, while preserving the original `sm` bag in `AdditionalFields`.

## Version 0.1.2

- (2026-10-28) Add the ingestion-time EmailEvent parser and source-table-specific fixture for Proofpoint POD MailLog - [PR #15463](https://github.com/Azure/Azure-Sentinel/pull/15463)
