# Changelog for ASimAuthenticationOktaV2.yaml

## Version 1.1.1

- (2026-12-07) Align declared and emitted schema versions to `1.0.0` to match the query-time parser. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)

## Version 1.1.0

- (2026-12-03) Declare publisher-provided `QueryTimeParsers` mappings using exact built-in unified and source-specific parser identities. - [PR #15875](https://github.com/Azure/Azure-Sentinel/pull/15875)

## Version 1.0.0

- (2026-11-23) Set the ingestion-time parser version to 1.0.0 and standardize its display name; parser queries and normalization behavior are unchanged. - [PR #15727](https://github.com/Azure/Azure-Sentinel/pull/15727)
- Rename the display name to `OktaV2_CL Authentication ASIM parser`.
- Align Change.Date with Parser.LastUpdated to satisfy static metadata validation.

## Version 0.4.1

- (2026-10-13) Correct the ingestion-time ParserName and set the emitted Authentication schema version to 0.1.4 - [PR #15320](https://github.com/Azure/Azure-Sentinel/pull/15320)
- (2026-09-03) Add the ingestion-time Okta V2 Authentication parser targeting ASimAuthenticationEventLogs - [PR #15034](https://github.com/Azure/Azure-Sentinel/pull/15034)
