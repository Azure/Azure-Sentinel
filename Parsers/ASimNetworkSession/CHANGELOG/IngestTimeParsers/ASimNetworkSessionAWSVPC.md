# Changelog for ASimNetworkSessionAWSVPC.yaml

## Version 1.1.1

- (2026-12-07) Align declared and emitted schema versions to `1.0.0` to match the query-time parser. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)

## Version 1.1.0

- (2026-12-03) Declare publisher-provided `QueryTimeParsers` mappings using exact built-in unified and source-specific parser identities. - [PR #15875](https://github.com/Azure/Azure-Sentinel/pull/15875)

## Version 1.0.0

- (2026-11-23) Set the ingestion-time parser version to 1.0.0 and standardize its display name; parser queries and normalization behavior are unchanged. - [PR #15727](https://github.com/Azure/Azure-Sentinel/pull/15727)
- Rename the display name to `AWSVPCFlow NetworkSession ASIM parser`.
- Align Change.Date with Parser.LastUpdated to satisfy static metadata validation.

## Version 0.3.1

- (2026-11-10) Map AWS service endpoints to the valid ASIM application type Service - [PR #15651](https://github.com/Azure/Azure-Sentinel/pull/15651)

## Version 0.3.0

- (2026-10-02) Expand the ingestion-time AWS VPC parser version from 0.3 to 0.3.0 - [PR #15246](https://github.com/Azure/Azure-Sentinel/pull/15246)
