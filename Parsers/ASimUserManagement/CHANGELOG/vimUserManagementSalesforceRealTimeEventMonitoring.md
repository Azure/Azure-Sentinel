# Changelog for vimUserManagementSalesforceRealTimeEventMonitoring.yaml

## Version 0.1.1

- (2026-12-01) Add optional cutofftime filtering on raw TimeGenerated before parsing; preserve existing arguments and output. - [PR #15854](https://github.com/Azure/Azure-Sentinel/pull/15854)

## Version 0.1.0

- (2026-10-30) Initial creation of the Salesforce Real-Time Event Monitoring UserManagement parser. - [PR #15514](https://github.com/Azure/Azure-Sentinel/pull/15514)
- Forward all filtering and control parameters and filter before device normalization and packing.
- Reference the PermissionSetEventStore API and preserve documented login-history, session-level, and related-event identifiers when packing.
- Support RDA tables without `SalesforceDomain` or `Type`: leave domain-derived fields empty when the domain column is absent and use the source table name when `Type` is absent. - [PR #15514](https://github.com/Azure/Azure-Sentinel/pull/15514)
- Normalize assigned and unassigned permission-set or permission-set-group values as `NewPropertyValue` and `PreviousPropertyValue`, and the documented event source as the acting application, without fabricating group membership or target usernames.
- Normalizes PermissionSetEventStore user assignments as UserModified, not group membership. Single impacted-user identifiers map to TargetUserId; bulk events remain one row and do not select an arbitrary target.
