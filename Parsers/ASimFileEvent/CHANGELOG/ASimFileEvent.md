# Changelog for ASimFileEvent.yaml

## Version 0.1.8

- (2026-12-03) Honor exact workspace watchlist keys and forward raw-event cutoffs without converting built-in identities. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Keep built-in caller contexts and source names separate from workspace functions.
- Set the declared schema version to `1.0.0`.
- Use the earliest valid CutoffTimeUtc; missing or malformed values retain full-exclusion precedence.
- Keep normalized/native parser calls and existing query filters unchanged.

## Version 0.1.7

- (2026-10-30) Add Salesforce Real-Time Event Monitoring FileEvent parser. - [PR #15514](https://github.com/Azure/Azure-Sentinel/pull/15514)

## Version 0.1.6

- (2026-10-26) Add the CrowdStrike Falcon Data Replicator FileEvent parser with disable-watchlist and optional field-packing support. - [PR #15436](https://github.com/Azure/Azure-Sentinel/pull/15436)

## Version 0.1.5

- (2026-10-08) Corrected the schema-level parser disable watchlist key - [PR #15291](https://github.com/Azure/Azure-Sentinel/pull/15291)

## Version 0.1.4

- (2026-02-04) [ASIM] FileEvent - AWSCloudTrail (New Parser) [PR #13569](https://github.com/Azure/Azure-Sentinel/pull/13569)
- Add ASimFileEventAWSCloudTrail parser

## Version 0.1.3

- (2024-06-05) ASimFileEventMicrosoftWindowsEvents.yaml-28 - [PR #10594](https://github.com/Azure/Azure-Sentinel/pull/10594)

## Version 0.1.2

- (2024-01-08) Google Workspace File Parsers - [PR #9646](https://github.com/Azure/Azure-Sentinel/pull/9646)

## Version 0.1.1

- (2023-11-21) Apply Filters for File Parsers - [PR #9275](https://github.com/Azure/Azure-Sentinel/pull/9275)

## Version 0.1.0

- (2023-09-22) ASIM File Event schema parser with its sample and test data for SentinelOne - [PR #8667](https://github.com/Azure/Azure-Sentinel/pull/8667)
