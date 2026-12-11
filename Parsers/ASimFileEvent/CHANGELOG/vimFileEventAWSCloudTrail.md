# Changelog for vimFileEventAWSCloudTrail.yaml

## Version 0.1.2

- (2026-12-11) Enforce unsupported hash and device-hostname filters even when the source-path filter is empty and align declared and emitted FileEvent schema versions with version 1.0.0 - [PR #15951](https://github.com/Azure/Azure-Sentinel/pull/15951)
- Correct EquivalentBuiltInParser to _Im_FileEvent_AWSCloudTrail to match the FileEvent union and the built-in naming convention.
- Return an empty dictionary for AdditionalFields when pack is false.

## Version 0.1.1
- (2026-10-28) Align emitted EventSchemaVersion with Normalization.Version 0.2.2 - [PR #15477](https://github.com/Azure/Azure-Sentinel/pull/15477)

## Version 0.1.0
- (2026-02-04) [ASIM] FileEvent - AWSCloudTrail (New Parser) [PR #13569](https://github.com/Azure/Azure-Sentinel/pull/13569)
- Create parser for AWSCloudTrail
- Support the following EventSources: s3.amazonaws.com