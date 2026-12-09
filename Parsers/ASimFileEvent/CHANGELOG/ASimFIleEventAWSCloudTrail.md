# Changelog for ASimFileEventAWSCloudTrail.yaml

## Version 0.1.2

- (2026-12-09) Return an empty property bag for AdditionalFields when pack is disabled. - [PR #15922](https://github.com/Azure/Azure-Sentinel/pull/15922)
- Align Normalization.Version and emitted EventSchemaVersion with schema version 1.0.0.

## Version 0.1.1
- (2026-10-28) Align emitted EventSchemaVersion with Normalization.Version 0.2.2 - [PR #15477](https://github.com/Azure/Azure-Sentinel/pull/15477)

## Version 0.1.0
- (2026-02-04) [ASIM] FileEvent - AWSCloudTrail (New Parser) [PR #13569](https://github.com/Azure/Azure-Sentinel/pull/13569)
- Create parser for AWSCloudTrail
- Support the following EventSources: s3.amazonaws.com