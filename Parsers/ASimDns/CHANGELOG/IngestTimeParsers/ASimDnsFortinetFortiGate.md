# Changelog for ASimDnsFortinetFortiGate.yaml

## Version 1.1.1

- (2026-12-07) Align declared and emitted schema versions to `1.0.0` to match the query-time parser. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)

## Version 1.1.0

- (2026-12-03) Declare publisher-provided `QueryTimeParsers` mappings using exact built-in unified and source-specific parser identities. - [PR #15875](https://github.com/Azure/Azure-Sentinel/pull/15875)

## Version 1.0.0

- (2026-11-23) Set the ingestion-time parser version to 1.0.0 and standardize its display name; parser queries and normalization behavior are unchanged. - [PR #15727](https://github.com/Azure/Azure-Sentinel/pull/15727)
- Rename the display name to `CommonSecurityLog Fortinet FortiGate Dns ASIM parser`.
- Align Change.Date with Parser.LastUpdated to satisfy static metadata validation.

## Version 0.1.4

- (2026-11-11) Convert split domain and hostname values to strings to avoid mixed dynamic and string types during DCR compilation. - [PR #15453](https://github.com/Azure/Azure-Sentinel/pull/15453)

## Version 0.1.3

- (2026-11-11) Use a long-typed null fallback in the DNS query type mapping to avoid mixed numeric types during DCR compilation, retaining the final integer conversion. - [PR #15453](https://github.com/Azure/Azure-Sentinel/pull/15453)

## Version 0.1.2

- (2026-10-27) Add the ingestion-time Fortinet FortiGate DNS parser targeting ASimDnsActivityLogs. - [PR #15453](https://github.com/Azure/Azure-Sentinel/pull/15453)
