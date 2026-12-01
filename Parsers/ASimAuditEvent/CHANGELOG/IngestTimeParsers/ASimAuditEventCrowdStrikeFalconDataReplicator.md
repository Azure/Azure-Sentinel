# Changelog for ASimAuditEventCrowdStrikeFalconDataReplicator.yaml

## Version 1.1.0

- (2026-11-24) Declare publisher-provided `QueryTimeParsers` mappings using exact built-in unified and source-specific parser identities. - [PR #15849](https://github.com/Azure/Azure-Sentinel/pull/15849)
- These catalog metadata mappings do not change parser queries, filters, routing, or normalization behavior and do not attest cutoff-aware query-time deployment.

## Version 1.0.0

- (2026-11-23) Set the ingestion-time parser version to 1.0.0 and standardize its display name; parser queries and normalization behavior are unchanged. - [PR #15727](https://github.com/Azure/Azure-Sentinel/pull/15727)
- Rename the display name to `CrowdStrike_Audit_Events_CL AuditEvent ASIM parser`.
- Align Change.Date with Parser.LastUpdated to satisfy static metadata validation.

## Version 0.1.1

- (2026-11-06) Reduce ingestion transform size by removing redundant mappings - [PR #15577](https://github.com/Azure/Azure-Sentinel/pull/15577)
- The removed EventType and ObjectType branches returned the existing `Other` fallback.

## Version 0.1.0

- (2026-10-28) Add the ingestion-time CrowdStrike Falcon Data Replicator AuditEvent parser - [PR #15450](https://github.com/Azure/Azure-Sentinel/pull/15450)
