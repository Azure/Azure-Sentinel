# Changelog for ASimAuthenticationOktaV2.yaml

## Version 0.4.3

- (2026-12-01) Add optional cutofftime filtering on raw TimeGenerated before parsing; preserve existing arguments and output. - [PR #15874](https://github.com/Azure/Azure-Sentinel/pull/15874)
- Set the declared and emitted schema versions to `1.0.0`.

## Version 0.4.2

- (2026-11-10) Align the emitted EventSchemaVersion with Authentication schema version 0.1.4 - [PR #15651](https://github.com/Azure/Azure-Sentinel/pull/15651)

## Version 0.4.1

- (2026-08-20) Fixed `TargetUsername` and `TargetUserIdType`, which read the raw `OktaV2_CL` columns instead of the values assigned by sibling clauses of the same `extend`. This also corrects `TargetUsernameType` and the `User` alias - [PR #14957](https://github.com/Azure/Azure-Sentinel/pull/14957)
- (2026-08-20) Fixed `SrcDeviceType`, whose `lookup` was shadowed by the existing `OktaV2_CL` column of the same name, leaving the mapping unapplied. The mapping is now performed inline - [PR #14957](https://github.com/Azure/Azure-Sentinel/pull/14957)

## Version 0.4.0

- (2026-01-12) [ASIM] Make changes to Authentication ASIM OktaSSO and OktaV2 parser - [PR #13401](https://github.com/Azure/Azure-Sentinel/pull/13401)

## Version 0.3.1

- (2024-07-30) SPLITED PARSER FOR OKTA AND OKTAV2 - [PR #10499](https://github.com/Azure/Azure-Sentinel/pull/10499)

## Version 0.2.3

- (2024-04-18) Authentication parser filter update - [PR #10243](https://github.com/Azure/Azure-Sentinel/pull/10243)

## Version 0.2.1

- (2023-10-09) Commit to "Gigamon-Connector" - [PR #9122](https://github.com/Azure/Azure-Sentinel/pull/9122)
- (2023-07-24) Fix-Authentication-Parsers - [PR #8615](https://github.com/Azure/Azure-Sentinel/pull/8615)

## Version 0.2.2

- (2023-09-11) Okta connector - [PR #8982](https://github.com/Azure/Azure-Sentinel/pull/8982)

## Version 0.2

- (2022-12-11) asim/remove-fields-cl - [PR #6869](https://github.com/Azure/Azure-Sentinel/pull/6869)

## Version 0.1.0

- (2021-06-24) First commit - take 2 - [PR #2553](https://github.com/Azure/Azure-Sentinel/pull/2553)
