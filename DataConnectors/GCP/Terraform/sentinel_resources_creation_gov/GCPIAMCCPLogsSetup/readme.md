# IAM connector setup for Azure Government

## Required resources

[IAM audit logs](https://cloud.google.com/iam/docs/audit-logging) in Cloud Logging, a Pub/Sub topic and pull subscription, and the [Azure Government workload identity setup](../GCPInitialAuthenticationSetupGov/readme.md).

## Configuration steps

1. Copy [GCPIAMLOGS.tf](GCPIAMLOGS.tf) from this Gov directory into its own Google Cloud Shell directory.
2. Replace the `project_id` placeholder in `data "google_project" "project"`. Leave `organization-id` empty for project logs or set it to include child projects.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup) and use the outputs in the IAM connector in your Azure Government Sentinel workspace.

## Troubleshooting

- **400 `invalid_rapt`:** Use the [shared authentication steps](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Use the [state and import checks](../../../README.md#http-409-resource-already-exists) and the [IAM import addresses and IDs](../../sentinel_resources_creation/GCPIAMCCPLogsSetup/readme.md#troubleshooting). Preserve the case of `sentinel-subscription-IAMlogs`.
