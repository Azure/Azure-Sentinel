# Workload identity setup for commercial Microsoft Sentinel

## Required resources

A GCP project, the Microsoft Entra tenant ID for the Sentinel workspace, and permission to configure Google Cloud IAM. This script configures the workload identity pool, provider, service account, and Pub/Sub permissions; it does not create a topic or subscription.

## Configuration steps

1. Copy [GCPInitialAuthenticationSetup.tf](GCPInitialAuthenticationSetup.tf) to its own directory in Google Cloud Shell. Run `export GOOGLE_PROJECT=PROJECT_ID` with the GCP authentication project ID.
2. Set `tenant-id` to the Sentinel workspace's Microsoft Entra tenant ID. Set `workload-identity-pool-id-exists` to `yes` only if the expected pool already exists and should be referenced rather than created. The script still configures the provider and service account.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup). Save the project number, provider ID, and service account email. If the complete authentication setup is already in use, verify and reuse it instead of running this script from a new state.

## Troubleshooting

- **400 `invalid_rapt`:** [Refresh authentication or supply a temporary token](../../../README.md#http-400-invalid_grant-with-invalid_rapt). This authenticates the Terraform operator, not the Sentinel connector.
- **409 resource already exists:** Follow the [state and import checks](../../../README.md#http-409-resource-already-exists). For example, import an existing service account into `google_service_account.sentinel-service-account` using `projects/PROJECT_ID/serviceAccounts/sentinel-service-account@PROJECT_ID.iam.gserviceaccount.com`. For an existing pool or provider, check the exact address and import format for its resource type before adopting it. Review IAM changes before applying.
