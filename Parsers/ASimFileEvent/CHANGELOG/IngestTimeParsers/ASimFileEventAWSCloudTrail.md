# Changelog for ASimFileEventAWSCloudTrail.yaml

## Version 1.1.1

- (2026-12-11) Align declared and emitted FileEvent schema versions with the query-time parsers at version 1.0.0 - [PR #15951](https://github.com/Azure/Azure-Sentinel/pull/15951)

## Version 1.1.0

- (2026-12-03) Declare publisher-provided `QueryTimeParsers` mappings using exact built-in unified and source-specific parser identities. - [PR #15875](https://github.com/Azure/Azure-Sentinel/pull/15875)
- Map only the non-filtering path. The filtering source declares `_vim_FileEvent_AWSCloudTrail`, but the unified parser lists `_Im_FileEvent_AWSCloudTrail`; its identity remains unresolved.

## Version 1.0.0

- (2026-11-23) Set the ingestion-time parser version to 1.0.0 and standardize its display name; parser queries and normalization behavior are unchanged. - [PR #15727](https://github.com/Azure/Azure-Sentinel/pull/15727)
- Rename the display name to `AWSCloudTrail FileEvent ASIM parser`.
- Align Change.Date with Parser.LastUpdated to satisfy static metadata validation.

## Version 0.1.2

- (2026-11-11) Make the delete-marker subtype condition null-safe for empty ResponseElements and missing markers - [PR #15448](https://github.com/Azure/Azure-Sentinel/pull/15448)
- Convert the marker to a string before comparison so absent values compare as false.

## Version 0.1.1

- (2026-11-11) Add the AWS CloudTrail ingestion-time FileEvent parser and preserve EventSubType parity with the query-time parser - [PR #15448](https://github.com/Azure/Azure-Sentinel/pull/15448)
- Calculate upload, download, check-in, and delete-marker subtypes in one assignment without referencing a previously assigned EventSubType.
