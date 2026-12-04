# Changelog for ASimRegistryEvent.yaml

## Version 0.1.6

- (2026-12-03) Honor exact workspace watchlist keys and forward raw-event cutoffs without converting built-in identities. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Keep built-in caller contexts and source names separate from workspace functions.
- Use the earliest valid CutoffTimeUtc; missing or malformed values retain full-exclusion precedence.
- Keep normalized/native parser calls and existing query filters unchanged.

## Version 0.1.5

- (2026-10-08) Corrected the schema-level parser disable watchlist key - [PR #15291](https://github.com/Azure/Azure-Sentinel/pull/15291)

## Version 0.1.4

- (2026-09-01) Add CrowdStrike Falcon Data Replicator to Registry Event schema - [PR #15024](https://github.com/Azure/Azure-Sentinel/pull/15024)

## Version 0.1.3

- (2024-06-12) ASimRegistryEventMicrosoftSysmon.yaml-52 - [PR #10564](https://github.com/Azure/Azure-Sentinel/pull/10564)
- (2024-05-30) ASimRegistryEventMicrosoftWindowsEvent.yaml-53 - [PR #10554](https://github.com/Azure/Azure-Sentinel/pull/10554)

## Version 0.1.2

- (2023-10-12) Applying Filters for Registry Parsers - [PR #9187](https://github.com/Azure/Azure-Sentinel/pull/9187)

## Version 0.1.0

- (2023-10-12) ASIM Registry Event schema parser with its sample and test data for VMware Carbon Black Cloud - [PR #8775](https://github.com/Azure/Azure-Sentinel/pull/8775)
- (2023-09-22) ASIM Registry schema parser with its sample and test data for SentinelOne - [PR #8678](https://github.com/Azure/Azure-Sentinel/pull/8678)
