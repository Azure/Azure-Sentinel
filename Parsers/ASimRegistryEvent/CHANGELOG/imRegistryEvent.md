# Changelog for imRegistryEvent.yaml

## Version 0.1.6

- (2026-12-03) Honor exact workspace watchlist keys and forward raw-event cutoffs without converting built-in identities. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Keep built-in caller contexts and source names separate from workspace functions.
- Use the earliest valid CutoffTimeUtc; missing or malformed values retain full-exclusion precedence.
- Keep normalized/native parser calls and existing query filters unchanged.

## Version 0.1.5

- (2026-09-01) Add CrowdStrike Falcon Data Replicator to Registry Event schema - [PR #15024](https://github.com/Azure/Azure-Sentinel/pull/15024)

## Version 0.1.4

- (2024-05-30) ASimRegistryEventMicrosoftWindowsEvent.yaml-53 - [PR #10554](https://github.com/Azure/Azure-Sentinel/pull/10554)

## Version 0.1.2

- (2023-10-12) Applying Filters for Registry Parsers - [PR #9187](https://github.com/Azure/Azure-Sentinel/pull/9187)

## Version 0.1.1

- (2023-06-04) Asim/fix web custom template - [PR #8194](https://github.com/Azure/Azure-Sentinel/pull/8194)

## Version 0.1.0

- (2022-12-09) asim/kustoking/fix-registryevent-microsoftwindows-events - [PR #6801](https://github.com/Azure/Azure-Sentinel/pull/6801)

## Version 0.1

- (2021-06-30) Normalization package for registry events - [PR #2598](https://github.com/Azure/Azure-Sentinel/pull/2598)

