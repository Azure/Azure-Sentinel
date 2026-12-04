# Changelog for imWebSession.yaml

## Version 0.6.8

- (2026-12-03) Honor exact workspace watchlist keys and forward raw-event cutoffs without converting built-in identities. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Keep built-in caller contexts and source names separate from workspace functions.
- Set the declared schema version to `1.0.0`.
- Use the earliest valid CutoffTimeUtc; missing or malformed values retain full-exclusion precedence.
- Keep normalized/native parser calls and existing query filters unchanged.

## Version 0.6.7

- (2026-10-26) Add filtering parser for Salesforce Real-Time Event Monitoring page view events - [PR #15437](https://github.com/Azure/Azure-Sentinel/pull/15437)

## Version 0.6.6

- (2026-09-30) Add parser for Cloudflare One logs. - [PR #14982](https://github.com/Azure/Azure-Sentinel/pull/14982)

## Version 0.6.5

- (2026-06-11) Add parser for AWS Web Application Firewall (WAF) logs. - [PR #14496](https://github.com/Azure/Azure-Sentinel/pull/14496)

## Version 0.6.4

- (2026-06-05) Add filtering parser for Salesforce Service Cloud web session and API request logs

## Version 0.6.3

- (2026-03-24) Add parser for Cisco Umbrella proxy logs - [PR #13893](https://github.com/Azure/Azure-Sentinel/pull/13893)

## Version 0.6.2

- (2024-05-21) ASimWebSessionBarracudaWAF.yaml-57 - [PR #10505](https://github.com/Azure/Azure-Sentinel/pull/10505)

## Version 0.6.1

- (2023-02-21) add-filtered-websession-paloaltocef - [PR #7307](https://github.com/Azure/Azure-Sentinel/pull/7307)

## Version 0.6

- (2022-03-20) Parser version incerement - [PR #4450](https://github.com/Azure/Azure-Sentinel/pull/4450)

## Version 0.5

- (2022-02-20) renaming disable flag Dns Auth Web Nw - [PR #4222](https://github.com/Azure/Azure-Sentinel/pull/4222)

## Version 0.4

- (2022-02-13) Asim/fix filter for panos and empty updates - [PR #4156](https://github.com/Azure/Azure-Sentinel/pull/4156)

## Version 0.3

- (2022-01-13) Asim/fix web parsers - [PR #3911](https://github.com/Azure/Azure-Sentinel/pull/3911)

## Version 0.2

- (2022-01-10) Adding tags necessary for SF - [PR #3876](https://github.com/Azure/Azure-Sentinel/pull/3876)

## Version 0.1

- (2021-12-01) Dev/normalization/web-frame-only - [PR #3625](https://github.com/Azure/Azure-Sentinel/pull/3625)
