# Apigee connector setup for Azure Government

## Required resources

An Apigee source that produces Cloud Logging records, a Pub/Sub topic and pull subscription, and the [Azure Government workload identity setup](../GCPInitialAuthenticationSetupGov/readme.md).

## Configuration steps

1. Copy [GCPApigeeLogSetup.tf](GCPApigeeLogSetup.tf) into its own Google Cloud Shell directory.
2. Set `project-id` to the target GCP project. Leave `organization-id` empty for project logs or set it to include child projects.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup) and use the outputs in the Azure Government Sentinel workspace.

## Troubleshooting

- **400 `invalid_rapt`:** Use the [shared authentication steps](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Use the [state and import checks](../../../README.md#http-409-resource-already-exists) and the [Apigee import addresses and IDs](../../sentinel_resources_creation/GCPApigeeLogSetup/readme.md#troubleshooting). The Gov script uses the same resource identifiers; use your Gov deployment's project, scope, and Terraform state.
