# Google Kubernetes Engine connector setup

## Required resources

A GKE cluster with the [required log categories enabled](https://cloud.google.com/kubernetes-engine/docs/concepts/about-logs), a Pub/Sub topic and pull subscription, and the [commercial workload identity setup](../GCPInitialAuthenticationSetup/readme.md).

## Configuration steps

1. Copy [GoogleKubernetesEngineLogSetup.tf](GoogleKubernetesEngineLogSetup.tf) to its own directory in Google Cloud Shell.
2. Run `export GOOGLE_PROJECT=PROJECT_ID` with the target GCP project ID. Leave `organization-id` empty for project logs or supply the organization ID to include child projects.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup). Enter the outputs when [adding the GKE collector](https://learn.microsoft.com/en-us/azure/sentinel/connect-google-cloud-platform#set-up-the-gcp-pubsub-connector-in-microsoft-sentinel).

## Troubleshooting

- **400 `invalid_rapt`:** [Refresh authentication or supply a temporary token](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Follow the [state and import checks](../../../README.md#http-409-resource-already-exists). If import is appropriate, use the matching address and ID:

| Resource | Terraform address | Import ID |
| --- | --- | --- |
| Subscription | `google_pubsub_subscription.sentinel-subscription` | `projects/PROJECT_ID/subscriptions/sentinel-subscription-GCPGKElogs` |
| Project sink | `google_logging_project_sink.sentinel-sink[0]` | `projects/PROJECT_ID/sinks/GCPGKE-logs-sentinel-sink` |
| Organization sink | `google_logging_organization_sink.sentinel-organization-sink[0]` | `organizations/ORG_ID/sinks/GCPGKE-logs-organization-sentinel-sink` |
