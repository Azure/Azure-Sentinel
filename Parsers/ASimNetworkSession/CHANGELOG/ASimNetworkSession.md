# Changelog for ASimNetworkSession.yaml

## Version 0.7.11

- (2026-12-16) Preserve upstream provider routing and cutoff handling while registering the Cato Cloud source parser. - [PR #15671](https://github.com/Azure/Azure-Sentinel/pull/15671)

## Version 0.7.10

- (2026-12-01) Pass ASIM disable settings to the Cato source parser. - [PR #15671](https://github.com/Azure/Azure-Sentinel/pull/15671)

## Version 0.7.9

- (2026-11-30) Add Cato Cloud Network Session parser to the source-agnostic parser - [PR #15671](https://github.com/Azure/Azure-Sentinel/pull/15671)
- (2026-12-03) Honor exact workspace watchlist keys and forward raw-event cutoffs without converting built-in identities. - [PR #15979](https://github.com/Azure/Azure-Sentinel/pull/15979)
- Set the declared schema version to `1.0.0`.

## Version 0.7.8

- (2026-11-26) Forward the `pack` parameter to the Gigamon V-Series Network Session parser - [PR #15704](https://github.com/Azure/Azure-Sentinel/pull/15704)

## Version 0.7.7

- (2026-10-26) Add the CrowdStrike Falcon Data Replicator Network Session parser - [PR #15438](https://github.com/Azure/Azure-Sentinel/pull/15438)
- Forward the pack parameter and honor the source-specific disabled-parser setting.

## Version 0.7.6

- (2026-09-29) Add Zscaler Private Access (ZPA) Network Session data to NetworkSession schema - [PR #15184](https://github.com/Azure/Azure-Sentinel/pull/15184)

## Version 0.7.5

- (2026-09-22) Add AWS GuardDuty parser to the Network Session unifying parser - [PR #14769](https://github.com/Azure/Azure-Sentinel/pull/14769)

## Version 0.7.4

- (2026-09-02) Added Gigamon V-Series Application Metadata Intelligence parser.

## Version 0.7.3

- (2026-06-26) Add Cisco FTD parser to NetworkSession schema - [PR #14569](https://github.com/Azure/Azure-Sentinel/pull/14569)

## Version 0.7.2

- (2026-03-30) Add Check Point - Smart Defense parser to NetworkSession schema - [PR #13950](https://github.com/Azure/Azure-Sentinel/pull/13950)
- (2024-06-04) ASimNetworkSessionMicrosoftWindowsEventFirewall.yaml-43 - [PR #10581](https://github.com/Azure/Azure-Sentinel/pull/10581)

## Version 0.7.1

- (2024-08-21) M2: ASIM Parsers, connector optimizations/enhancements - [PR #10994](https://github.com/Azure/Azure-Sentinel/pull/10994)

## Version 0.7

- (2024-01-26) Added SonicWall ASIM Network Session parser - [PR #9592](https://github.com/Azure/Azure-Sentinel/pull/9592)

## Version 0.6

- (2023-01-17) Update Union parser to include Sysmon 3 Windows - [PR #7110](https://github.com/Azure/Azure-Sentinel/pull/7110)

## Version 0.5

- (2022-02-21) renaming disable flag Dns Auth Web Nw - [PR #4222](https://github.com/Azure/Azure-Sentinel/pull/4222)

## Version 0.3

- (2022-02-03) Adding PaloAlto Parser - [PR #4016](https://github.com/Azure/Azure-Sentinel/pull/4016)

## Version 0.2

- (2021-09-12) Dev/normalization/network v2 reboot - [PR #3000](https://github.com/Azure/Azure-Sentinel/pull/3000)
