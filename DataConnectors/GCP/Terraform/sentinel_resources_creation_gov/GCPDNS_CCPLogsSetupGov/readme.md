# Cloud DNS connector setup for Azure Government

## Required resources

Cloud DNS audit or [DNS query logs](https://cloud.google.com/dns/docs/monitoring) in Cloud Logging, a Pub/Sub topic and pull subscription, and the [Azure Government workload identity setup](../GCPInitialAuthenticationSetupGov/readme.md).

## Configuration steps

1. Copy [GCPDNSLogSetup.tf](GCPDNSLogSetup.tf) from this Gov directory into its own Google Cloud Shell directory.
2. Replace the `project_id` placeholder in `data "google_project" "project"`. Leave `organization-id` empty for project logs or set it to include child projects.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup) and use the outputs in the Cloud DNS connector in your Azure Government Sentinel workspace.

## Troubleshooting

- **400 `invalid_rapt`:** Use the [shared authentication steps](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Use the [state and import checks](../../../README.md#http-409-resource-already-exists) and the [Cloud DNS import addresses and IDs](../../sentinel_resources_creation/GCPDNS_CCPLogsSetup/readme.md#troubleshooting), substituting your deployed project or organization ID.
