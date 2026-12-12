# Changelog for vimAlertEventCrowdStrikeFalcon.yaml

## Version 0.1.5

- (2026-12-09) Replace the premature raw-field attack-technique filter with an early normalized AttackTechniques filter, supporting combined technique names and IDs and removing the duplicate later filter. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)

## Version 0.1.4

- (2026-12-01) Add optional cutofftime filtering on raw TimeGenerated before parsing; preserve existing arguments and output. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)

## Version 0.1.3

- (2026-11-06) Align query-time and ingestion-time parser output for data parity - [PR #15265]()

## Version 0.1.2

- (2026-11-06) Align query-time and ingestion-time parser output for data parity - [PR #15569](https://github.com/Azure/Azure-Sentinel/pull/15569)
- Set the normalization schema version and emitted EventSchemaVersion to 1.0.0.
- Derive EventUid from EventOriginalUid instead of the workspace-specific _ItemId.

## Version 0.1.1

- (2026-10-05) Normalize the ASIM schema version to 0.1.0 - [PR #15265](https://github.com/Azure/Azure-Sentinel/pull/15265)

## Version 0.1.0

- (2026-06-19) CrowdStrike Falcon - AlertEvent ASIM Parser - [PR #14488](https://github.com/Azure/Azure-Sentinel/pull/14488)
