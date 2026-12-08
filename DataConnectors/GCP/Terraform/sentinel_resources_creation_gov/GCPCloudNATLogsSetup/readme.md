# Cloud NAT connector setup for Azure Government

## Required resources

[Cloud NAT logging](https://cloud.google.com/nat/docs/monitoring) for NAT traffic records, router audit logs, a Pub/Sub topic with two pull subscriptions, and the [Azure Government workload identity setup](../GCPInitialAuthenticationSetupGov/readme.md).

## Configuration steps

1. Copy [GCPCloudNATLogsSetup.tf](GCPCloudNATLogsSetup.tf) into its own Google Cloud Shell directory.
2. Set `project-id` to the target GCP project. Leave `organization-id` empty for project logs or set it to include child projects.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup). Enter the base subscription from `GCP_subscription_name` in Sentinel. Keep the separate `_audit` subscription for router audit records.

## Troubleshooting

- **400 `invalid_rapt`:** Use the [shared authentication steps](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Use the [state and import checks](../../../README.md#http-409-resource-already-exists) and the [Cloud NAT import addresses and IDs](../../sentinel_resources_creation/GCPCloudNATLogsSetup/readme.md#troubleshooting). Import the base and `_audit` subscriptions at their own addresses, never as one resource.
