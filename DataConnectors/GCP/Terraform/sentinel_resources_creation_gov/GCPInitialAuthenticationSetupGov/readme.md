# Workload identity setup for Azure Government Microsoft Sentinel

## Required resources

A GCP project, the Azure Government Microsoft Entra tenant ID for your Sentinel workspace, and permission to configure Google Cloud IAM. This script uses the Azure Government identity settings and configures the workload identity pool, provider, service account, and Pub/Sub permissions. It does not create a topic or subscription.

## Configuration steps

1. Copy [GCPInitialAuthenticationSetupGov.tf](GCPInitialAuthenticationSetupGov.tf) into its own Google Cloud Shell directory. Run `export GOOGLE_PROJECT=PROJECT_ID` with the GCP authentication project ID.
2. Set `tenant-id` to the Azure Government Microsoft Entra tenant ID. Set `workload-identity-pool-id-exists` to `yes` only if the expected pool already exists and should be referenced rather than created. The script still configures the provider and service account.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup) and save the project number, provider ID, and service account email. If the complete Gov authentication setup is already in use, verify and reuse it instead of running this script from a new state.

## Troubleshooting

- **400 `invalid_rapt`:** Use the [shared authentication steps](../../../README.md#http-400-invalid_grant-with-invalid_rapt). This authenticates the Terraform operator, not the Azure Government Sentinel connector.
- **409 resource already exists:** Follow the [state and import checks](../../../README.md#http-409-resource-already-exists). For example, import an existing service account into `google_service_account.sentinel-service-account` using `projects/PROJECT_ID/serviceAccounts/sentinel-service-account@PROJECT_ID.iam.gserviceaccount.com`. Check the exact import format for other IAM resources and review the resulting IAM changes before applying.
