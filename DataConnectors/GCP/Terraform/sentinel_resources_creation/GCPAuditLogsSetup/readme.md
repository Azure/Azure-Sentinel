# GCP Pub/Sub Audit Logs connector setup

## Required resources

Cloud Audit Logs in the source scope, an Audit-only Pub/Sub topic and pull subscription, and the [commercial workload identity setup](../GCPInitialAuthenticationSetup/readme.md). Check [Google's audit logging settings](https://cloud.google.com/logging/docs/audit) for the categories you expect.

## Configuration steps

1. Copy [GCPAuditLogsSetup.tf](GCPAuditLogsSetup.tf) to its own directory in Google Cloud Shell. Run `export GOOGLE_PROJECT=PROJECT_ID` with the Pub/Sub project ID.
2. Leave `organization-id` empty for project logs or supply it to include the organization's children. The sinks select the five [supported export categories](../../../README.md#topic-and-sink-scope). Keep `topic-name` pinned to the current topic if upgrading in place.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup). Enter the outputs in Sentinel's [GCP Pub/Sub Audit Logs connector](https://learn.microsoft.com/en-us/azure/sentinel/connect-google-cloud-platform#set-up-the-gcp-pubsub-connector-in-microsoft-sentinel).

## Troubleshooting

- **400 `invalid_rapt`:** [Refresh authentication or supply a temporary token](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** See the [Audit Logs import commands](../../../README.md#http-409-resource-already-exists) for `sentinel-subscription-auditlogs` and the project sink. For organization mode, use `google_logging_organization_sink.sentinel-organization-sink[0]` with `organizations/ORG_ID/sinks/audit-logs-organization-sentinel-sink`.
