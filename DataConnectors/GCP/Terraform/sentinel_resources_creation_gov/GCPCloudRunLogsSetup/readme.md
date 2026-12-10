# Cloud Run connector setup for Azure Government

## Required resources

Cloud Run service or job logs in Cloud Logging, a Pub/Sub topic and pull subscription, and the [Azure Government workload identity setup](../GCPInitialAuthenticationSetupGov/readme.md).

## Configuration steps

1. Copy [GcpCloudRunLogSetup.tf](GcpCloudRunLogSetup.tf) into its own Google Cloud Shell directory.
2. Set `project-id` to the target GCP project. Leave `organization-id` empty for project logs or set it to include child projects.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup) and use the outputs in the Cloud Run connector in your Azure Government Sentinel workspace.

## Troubleshooting

- **400 `invalid_rapt`:** Use the [shared authentication steps](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Use the [state and import checks](../../../README.md#http-409-resource-already-exists) and the [Cloud Run import addresses and IDs](../../sentinel_resources_creation/GCPCloudRunLogsSetup/readme.md#troubleshooting), substituting your deployed project or organization ID.
