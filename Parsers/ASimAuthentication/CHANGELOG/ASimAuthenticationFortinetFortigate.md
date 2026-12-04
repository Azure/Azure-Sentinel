# Changelog for ASimAuthenticationFortinetFortigate.yaml

## Version 0.1.3

- (2026-12-01) Add optional cutofftime filtering on raw TimeGenerated before parsing; preserve existing arguments and output. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Set the declared and emitted schema versions to `1.0.0`.

## Version 0.1.2

- (2026-10-28) Set EventVendor and EventProduct explicitly to Fortinet and FortiGate - [PR #15475](https://github.com/Azure/Azure-Sentinel/pull/15475)

## Version 0.1.1

- (2026-06-23) Extended the parser to normalize FortiGate admin authentication events sent in the `event:system` CEF format. Login and logout events are now routed by `DeviceAction` (`login`/`logout`), and the parser matches the `Activity` values `event:system failed` and `event:system success` in addition to the existing `system event login`/`system event logout`.

## Version 0.1.0

- (2026-03-10) Initial parser for Fortinet - Fortigate logs in CommonSecurityLog - [PR #13786](https://github.com/Azure/Azure-Sentinel/pull/13786)
