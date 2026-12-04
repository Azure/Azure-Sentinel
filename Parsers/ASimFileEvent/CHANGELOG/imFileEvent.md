# Changelog for imFileEvent.yaml

## Version 0.2.5

- (2026-12-03) Honor exact workspace watchlist keys and forward raw-event cutoffs without converting built-in identities. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Keep built-in caller contexts and source names separate from workspace functions.
- Set the declared schema version to `1.0.0`.
- Use the earliest valid CutoffTimeUtc; missing or malformed values retain full-exclusion precedence.
- Keep normalized/native parser calls and existing query filters unchanged.

## Version 0.2.4

- (2026-10-30) Add Salesforce Real-Time Event Monitoring FileEvent parser. - [PR #15514](https://github.com/Azure/Azure-Sentinel/pull/15514)

## Version 0.2.3

- (2026-10-26) Add the CrowdStrike Falcon Data Replicator filtering parser with standard FileEvent parameters, disable-watchlist support, and optional field packing. - [PR #15436](https://github.com/Azure/Azure-Sentinel/pull/15436)

## Version 0.2.2

- (2026-02-04) [ASIM] FileEvent - AWSCloudTrail (New Parser) [PR #13569](https://github.com/Azure/Azure-Sentinel/pull/13569)
- Fix Exclude statement in some parsers in the disabled statement
- Add vimFileEventAWSCloudTrail parser

## Version 0.2.1

- (2024-06-05) ASimFileEventMicrosoftWindowsEvents.yaml-28 - [PR #10594](https://github.com/Azure/Azure-Sentinel/pull/10594)

## Version 0.1.4

- (2024-01-08) Google Workspace File Parsers - [PR #9646](https://github.com/Azure/Azure-Sentinel/pull/9646)

## Version 0.1.3

- (2023-11-21) Apply Filters for File Parsers - [PR #9275](https://github.com/Azure/Azure-Sentinel/pull/9275)

## Version 0.1.1

- (2022-12-27) Asim/update file parsers - [PR #6979](https://github.com/Azure/Azure-Sentinel/pull/6979)

## Version 0.1

- (2021-08-03) File Event, schema, parsers and detections - [PR #2775](https://github.com/Azure/Azure-Sentinel/pull/2775)
