# Changelog for vimAuthenticationCrowdStrikeFalconDataReplicator.yaml

## Version 0.1.1

- (2026-12-11) Apply inclusive starttime and endtime filters to raw TimeGenerated before parsing instead of the calculated EventStartTime - [PR #15960](https://github.com/Azure/Azure-Sentinel/pull/15960)
- Preserve payload timestamp normalization and optional original-source packing.

## Version 0.1.0

- (2026-10-23) Initial CrowdStrike Falcon Data Replicator Authentication filtering parser for CrowdStrike_Auth_Events_CL. - [PR #15415](https://github.com/Azure/Azure-Sentinel/pull/15415)
- Support time, source IPv4 prefix or exact IP, source hostname, username, event type, result, and result-detail filtering.
- Return no events for a nonempty target application filter because the source has no target application name.
- Preserve the parameterless parser mappings and optional original-source packing.
- Use Falcon Data Replicator consistently in product metadata, parser names, and built-in aliases.
