# Changelog for vimAlertEventAWSGuardDuty.yaml

## Version 0.1.3

- (2026-12-14) Add optional cutofftime filtering on raw TimeGenerated before parsing while retaining normalized threat-category term matching and existing arguments and output. - [PR #15982](https://github.com/Azure/Azure-Sentinel/pull/15982)

## Version 0.1.2

- (2026-12-11) Use term-based has_any matching for threatcategory_has_any on the normalized ThreatCategory - [PR #15960](https://github.com/Azure/Azure-Sentinel/pull/15960)
- Preserve the empty-array guard and category normalization, including Security Policy Violation.

## Version 0.1.1 - 2026-11-09

- (2026-11-09) Escape the ServiceDetails count property to match the ingestion-time parser - [PR #15597](https://github.com/Azure/Azure-Sentinel/pull/15597)

## Version 0.1.0 - 2026-09-09

- (2026-09-09) Initial creation of the filtering parser - [PR #15079](https://github.com/Azure/Azure-Sentinel/pull/15079)
