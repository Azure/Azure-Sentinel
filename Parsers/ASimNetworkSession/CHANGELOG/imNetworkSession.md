# Changelog for imNetworkSession.yaml

## Version 0.6.10

- (2026-12-03) Honor exact workspace watchlist keys and forward raw-event cutoffs without converting built-in identities. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Keep built-in caller contexts and source names separate from workspace functions.
- Set the declared schema version to `1.0.0`.
- Use the earliest valid CutoffTimeUtc; missing or malformed values retain full-exclusion precedence.
- Keep normalized/native parser calls and existing query filters unchanged.

## Version 0.6.9

- (2026-10-26) Add the CrowdStrike Falcon Data Replicator Network Session filtering parser - [PR #15438](https://github.com/Azure/Azure-Sentinel/pull/15438)
- Forward the standard Network Session filters and pack parameter and honor the source-specific disabled-parser setting.

## Version 0.6.8

- (2026-09-29) Add Zscaler Private Access (ZPA) Network Session data to NetworkSession schema - [PR #15184](https://github.com/Azure/Azure-Sentinel/pull/15184)

## Version 0.6.7

- (2026-09-22) Add AWS GuardDuty filtering parser to the Network Session unifying parser - [PR #14769](https://github.com/Azure/Azure-Sentinel/pull/14769)

## Version 0.6.6

- (2026-09-02) Added Gigamon V-Series Application Metadata Intelligence parser.

## Version 0.6.4

- (2026-06-26) Add Cisco FTD parser to NetworkSession schema - [PR #14569](https://github.com/Azure/Azure-Sentinel/pull/14569)

## Version 0.6.3

- (2026-03-30) Add Check Point - Smart Defense parser to NetworkSession schema - [PR #13950](https://github.com/Azure/Azure-Sentinel/pull/13950)

## Version 0.6.2

- (2024-06-04) ASimNetworkSessionMicrosoftWindowsEventFirewall.yaml-43 - [PR #10581](https://github.com/Azure/Azure-Sentinel/pull/10581)

## Version 0.6

- (2022-02-21) renaming disable flag Dns Auth Web Nw - [PR #4222](https://github.com/Azure/Azure-Sentinel/pull/4222)

## Version 0.4

- (2022-02-03) Adding PaloAlto Parser - [PR #4016](https://github.com/Azure/Azure-Sentinel/pull/4016)

## Version 0.3

- (2021-12-15) passing correct value to disabled parameter - [PR #3722](https://github.com/Azure/Azure-Sentinel/pull/3722)

## Version 0.2

- (2021-09-12) Dev/normalization/network v2 reboot - [PR #3000](https://github.com/Azure/Azure-Sentinel/pull/3000)
