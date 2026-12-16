# Cloud NAT connector setup

## Required resources

[Cloud NAT logging](https://cloud.google.com/nat/docs/monitoring) for NAT traffic records, router audit logs, a Pub/Sub topic with two pull subscriptions, and the [commercial workload identity setup](../GCPInitialAuthenticationSetup/readme.md).

## Configuration steps

1. Copy [GCPCloudNATLogsSetup.tf](GCPCloudNATLogsSetup.tf) to its own directory in Google Cloud Shell.
2. Set `project-id` to the target GCP project. Leave `organization-id` empty for project logs or supply the organization ID to include child projects.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup). In Sentinel, enter the base subscription from `GCP_subscription_name`. Keep the companion subscription with the `_audit` suffix; the connector uses it for router audit records.

## Troubleshooting

- **400 `invalid_rapt`:** [Refresh authentication or supply a temporary token](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Follow the [state and import checks](../../../README.md#http-409-resource-already-exists). If import is appropriate, use the matching address and ID:

| Resource | Terraform address | Import ID |
| --- | --- | --- |
| Traffic subscription | `google_pubsub_subscription.sentinel-subscription_natlogs` | `projects/PROJECT_ID/subscriptions/sentinel-subscription_natlogs` |
| Audit subscription | `google_pubsub_subscription.sentinel-subscription_natlogs_audit` | `projects/PROJECT_ID/subscriptions/sentinel-subscription_natlogs_audit` |
| Project sink | `google_logging_project_sink.sentinel_sink[0]` | `projects/PROJECT_ID/sinks/nat-logs-sentinel-sink` |
| Organization sink | `google_logging_organization_sink.sentinel_organization_sink[0]` | `organizations/ORG_ID/sinks/nat-logs-organization-sentinel-sink` |
