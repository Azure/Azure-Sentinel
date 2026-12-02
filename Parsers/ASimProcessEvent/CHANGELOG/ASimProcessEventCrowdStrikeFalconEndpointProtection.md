# Changelog for ASimProcessEventCrowdStrikeFalconEndpointProtection.yaml

## Version 0.1.2

- (2026-12-01) Add optional cutofftime filtering on raw TimeGenerated before parsing; preserve existing arguments and output. - [PR #15854](https://github.com/Azure/Azure-Sentinel/pull/15854)

## Version 0.1.1

- (2026-10-29) Replaced the all-column source snapshot with unconditional explicit pack() of unnormalized columns in AdditionalFields immediately before the final projection.
- Preserves the original Falcon TargetProcessId and nests source AdditionalFields under SourceAdditionalFields.

## Version 0.1.0

- (2026-10-21) Added CrowdStrike Falcon Endpoint Protection normalization from CrowdStrike_Process_Events_CL to ProcessEvent 1.0.0 - [PR #15391](https://github.com/Azure/Azure-Sentinel/pull/15391)
- Supports process rollups, synthetic observations, process end events, and termination requests without event correlation or row expansion.
- Maps native OS process IDs only when attributable; always preserves Falcon correlation IDs and unmapped source fields in AdditionalFields.
