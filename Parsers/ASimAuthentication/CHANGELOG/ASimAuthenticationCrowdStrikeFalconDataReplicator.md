# Changelog for ASimAuthenticationCrowdStrikeFalconDataReplicator.yaml

## Version 0.1.1

- (2026-12-01) Add optional cutofftime filtering on raw TimeGenerated before parsing; preserve existing arguments and output. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)

## Version 0.1.0

- (2026-10-23) Initial CrowdStrike Falcon Data Replicator Authentication parser for CrowdStrike_Auth_Events_CL. - [PR #15415](https://github.com/Azure/Azure-Sentinel/pull/15415)
- Normalize supported logon, failed logon, and logoff events, including versioned event-name fallbacks.
- Map available identity, device, address, protocol, and session fields, including columns empty in the initial source sample.
- Preserve all original columns with pack=true without decoding undocumented flags or status codes.
- Use Falcon Data Replicator consistently in product metadata, parser names, and built-in aliases.
