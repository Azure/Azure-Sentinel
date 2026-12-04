# Changelog for imUserManagement.yaml

## Version 0.1.8

- (2026-12-03) Honor exact workspace watchlist keys and forward raw-event cutoffs without converting built-in identities. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Keep built-in caller contexts and source names separate from workspace functions.
- Set the declared schema version to `1.0.0`.
- Use the earliest valid CutoffTimeUtc; missing or malformed values retain full-exclusion precedence.
- Keep normalized/native parser calls and existing query filters unchanged.

## Version 0.1.7

- (2026-10-30) Add Salesforce Real-Time Event Monitoring UserManagement parser. - [PR #15514](https://github.com/Azure/Azure-Sentinel/pull/15514)

## Version 0.1.6

- (2026-10-26) Add the CrowdStrike Falcon Data Replicator User Management filtering parser with all standard filter parameters, disabled-parser watchlist support, and optional packing. - [PR #15439](https://github.com/Azure/Azure-Sentinel/pull/15439)

## Version 0.1.5

- (2026-10-05) Normalize the ASIM schema version to 0.1.0 - [PR #15265](https://github.com/Azure/Azure-Sentinel/pull/15265)

## Version 0.1.4

- (2026-09-14) Add the Alibaba Cloud ActionTrail User Management filtering parser. - [PR #15120](https://github.com/Azure/Azure-Sentinel/pull/15120)

## Version 0.1.3

- (2024-07-30) Security Event and Windows Event User management - [PR #10549](https://github.com/Azure/Azure-Sentinel/pull/10549)

## Version 0.1.2

- (2024-03-08) Updating UserManagement Parsers - [PR #10099](https://github.com/Azure/Azure-Sentinel/pull/10099)

## Version 0.1.1

- (2024-02-15) Usermanagement ARM template generation - [PR #9959](https://github.com/Azure/Azure-Sentinel/pull/9959)

## Version 0.1.0

- (2023-09-03) Fix-Filtering - [PR #8622](https://github.com/Azure/Azure-Sentinel/pull/8622)
