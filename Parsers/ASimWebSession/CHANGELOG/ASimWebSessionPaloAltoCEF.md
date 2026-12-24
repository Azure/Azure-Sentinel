# Changelog for ASimWebSessionPaloAltoCEF.yaml

## Version 0.2.1

- (2026-12-02) Cast DstFQDN (and Dst) to string to prevent union column splits, enforce disabled parameter, include HttpReferrer in projected output, align Url/UsernameType handling with vim parser, and fix broken ASIM reference URL - [PR #15862](https://github.com/Azure/Azure-Sentinel/pull/15862)
- (2026-12-21) Update Normalization.Version and EventSchemaVersion to 1.0.0, resolve DvcHostname via _ASIM_ResolveDvcFQDN, and add sample data - [PR #15862](https://github.com/Azure/Azure-Sentinel/pull/15862)

## Version 0.2.0

- (2026-10-02) Standardized Parser.Version to three components by appending .0 for version consistency - [PR #15246](https://github.com/Azure/Azure-Sentinel/pull/15246)

## Version 0.2

- (2023-03-14) Rubrik Solution Update (#2) - [PR #7352](https://github.com/Azure/Azure-Sentinel/pull/7352)

## Version 0.1

- (2023-02-07) asim/kustoking/add-websession-paloaltonetworks - [PR #7148](https://github.com/Azure/Azure-Sentinel/pull/7148)

