# Changelog for ASimProcessEvent.yaml

## Version 0.1.6

- (2026-12-03) Honor exact workspace watchlist keys and forward raw-event cutoffs without converting built-in identities. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Keep built-in caller contexts and source names separate from workspace functions.
- Use the earliest valid CutoffTimeUtc; missing or malformed values retain full-exclusion precedence.
- Keep normalized/native parser calls and existing query filters unchanged.

## Version 0.1.5

- (2026-10-21) Added the CrowdStrike Falcon Endpoint Protection source parser to the ProcessEvent unifying parser - [PR #15391](https://github.com/Azure/Azure-Sentinel/pull/15391)
- Preserves schema-level and source-specific disable-watchlist behavior.

## Version 0.1.4

- (2026-10-08) Corrected the schema-level and Linux Sysmon process creation parser disable watchlist keys - [PR #15291](https://github.com/Azure/Azure-Sentinel/pull/15291)

## Version 0.1.3

- (2026-08-28) Top-level parser consistency fixes - [PR #14763](https://github.com/Azure/Azure-Sentinel/pull/14763)

## Version 0.1.2

- (2024-07-25) ASimProcessCreateMicrosoftSysmon.yaml-48 - [PR #10566](https://github.com/Azure/Azure-Sentinel/pull/10566)

## Version 0.1.1

- (2022-04-26) renaming non filtering parsers to ASim - [PR #4703](https://github.com/Azure/Azure-Sentinel/pull/4703)
