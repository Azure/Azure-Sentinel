# Changelog for ASimWebSessionFortinetFortiGate.yaml

## Version 1.1.1

- (2026-12-11) Align declared and emitted WebSession schema versions with the query-time parsers at version 1.0.0 - [PR #15951](https://github.com/Azure/Azure-Sentinel/pull/15951)

## Version 1.1.0

- (2026-12-03) Declare publisher-provided `QueryTimeParsers` mappings using exact built-in unified and source-specific parser identities. - [PR #15875](https://github.com/Azure/Azure-Sentinel/pull/15875)

## Version 1.0.0

- (2026-11-23) Set the ingestion-time parser version to 1.0.0 and standardize its display name; parser queries and normalization behavior are unchanged. - [PR #15727](https://github.com/Azure/Azure-Sentinel/pull/15727)
- Rename the display name to `CommonSecurityLog Fortinet FortiGate WebSession ASIM parser`.
- Align Change.Date with Parser.LastUpdated to satisfy static metadata validation.
