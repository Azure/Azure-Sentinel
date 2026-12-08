# GCP Pub/Sub Audit Logs connector setup for Azure Government

## Required resources

Cloud Audit Logs in the source scope, a dedicated Pub/Sub topic and pull subscription, and the [Azure Government workload identity setup](../GCPInitialAuthenticationSetupGov/readme.md).

## Configuration steps

1. Copy [GCPAuditLogsSetup.tf](GCPAuditLogsSetup.tf) into its own Google Cloud Shell directory. Run `export GOOGLE_PROJECT=PROJECT_ID` with the Pub/Sub project ID.
2. Leave `organization-id` empty for project logs or supply it to include the organization's children. Both sinks select the five [supported export categories](../../../README.md#topic-and-sink-scope). Pin `topic-name` to the existing topic if upgrading in place.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup) and configure the GCP Pub/Sub Audit Logs connector in the Azure Government Sentinel workspace.

## Troubleshooting

- **400 `invalid_rapt`:** Use the [shared authentication steps](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** See the [Audit Logs import commands](../../../README.md#http-409-resource-already-exists) for the subscription and project sink. For organization mode, use `google_logging_organization_sink.sentinel-organization-sink[0]` with `organizations/ORG_ID/sinks/audit-logs-organization-sentinel-sink`.
