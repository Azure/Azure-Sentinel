# Changelog for vimAuthenticationSalesforceSC.yaml

## Version 0.2.3

- (2026-12-09) Fix username_has_any prefilter alignment (coalesce UserEmail/UserName + DelegatedUserName), change targetappname_has_any to has_any, fix blank LoginStatus RequestStatus fallback, map legacy user_name_s to UserName, and fix DvcOsLookup collision and parse_user_agent Other fallback - [PR #15925](https://github.com/Azure/Azure-Sentinel/pull/15925)


## Version 0.2.2

- (2026-11-10) Align the emitted EventSchemaVersion with Authentication schema version 1.0.0 - [PR #15651](https://github.com/Azure/Azure-Sentinel/pull/15651)

## Version 0.2.1

- (2026-09-15) Update the normalization schema version to 1.0.0 and map EventUid from RequestId - [PR #15135](https://github.com/Azure/Azure-Sentinel/pull/15135)

## Version 0.2.0

- (2026-05-06) Add support for updated connector via SalesforceServiceCloudV2_CL table - [PR #14215](https://github.com/Azure/Azure-Sentinel/pull/14215)
- (2026-05-06) Add support for updated connector via SalesforceServiceCloudV3_CL table - [PR #14215](https://github.com/Azure/Azure-Sentinel/pull/14215)

## Version 0.1.1

- (2024-03-25) Authentication parsers update - [PR #10129](https://github.com/Azure/Azure-Sentinel/pull/10129)

## Version 0.1.0

- (2023-12-08) Salesforce-asim-authentication parser - [PR #6167](https://github.com/Azure/Azure-Sentinel/pull/6167)
