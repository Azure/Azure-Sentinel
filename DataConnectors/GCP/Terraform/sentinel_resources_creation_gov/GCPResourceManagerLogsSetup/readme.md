# Resource Manager connector setup for Azure Government

## Required resources

A GCP organization with Resource Manager or Organization Policy audit logs, permission to configure an organization sink, a Pub/Sub topic and pull subscription in the destination project, and the [Azure Government workload identity setup](../GCPInitialAuthenticationSetupGov/readme.md).

## Configuration steps

1. Copy [GCPResourceManagerLogSetup.tf](GCPResourceManagerLogSetup.tf) into its own Google Cloud Shell directory.
2. Set `project-id` to the Pub/Sub destination project and `organization-id` to the source organization. This script includes the source organization's children and has no project sink option.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup) and use the outputs in the Resource Manager connector in your Azure Government Sentinel workspace.

## Troubleshooting

- **400 `invalid_rapt`:** Use the [shared authentication steps](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Follow the [state and import checks](../../../README.md#http-409-resource-already-exists) and the [Resource Manager import addresses and IDs](../../sentinel_resources_creation/GCPResourceManagerLogsSetup/readme.md#troubleshooting). The organization sink address has no `[0]` index.
