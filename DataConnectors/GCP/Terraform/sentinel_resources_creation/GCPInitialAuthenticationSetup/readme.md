# Workload identity setup for commercial Microsoft Sentinel

## Required resources

A GCP project, the Microsoft Entra tenant ID for the Sentinel workspace, and permission to configure Google Cloud IAM. This script configures the workload identity pool, provider, service account, and Pub/Sub permissions; it does not create a topic or subscription.

## Configuration steps

1. Use [GCPInitialAuthenticationSetup.tf](GCPInitialAuthenticationSetup.tf) and follow the [authentication setup commands](../../../README.md#step-1-authentication-setup).
2. At the `terraform apply` prompts, enter the Sentinel workspace's Microsoft Entra tenant ID and indicate whether the workload identity pool already exists. The script still configures the provider and service account when reusing a pool.
3. Save the project number, provider ID, and service account email. If the complete authentication setup is already in use, verify and reuse it instead of running this script from a new state.

## Troubleshooting

- **400 `invalid_rapt`:** [Refresh authentication or supply a temporary token](../../../README.md#http-400-invalid_grant-with-invalid_rapt). This authenticates the Terraform operator, not the Sentinel connector.
- **409 resource already exists:** Follow the [state and import checks](../../../README.md#http-409-resource-already-exists). For example, import an existing service account into `google_service_account.sentinel-service-account` using `projects/PROJECT_ID/serviceAccounts/sentinel-service-account@PROJECT_ID.iam.gserviceaccount.com`. For an existing pool or provider, check the exact address and import format for its resource type before adopting it. Review IAM changes before applying.
