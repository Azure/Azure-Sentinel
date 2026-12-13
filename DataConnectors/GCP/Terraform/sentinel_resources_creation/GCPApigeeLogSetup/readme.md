# Apigee connector setup

## Required resources

An Apigee source that produces Cloud Logging records, a Pub/Sub topic and pull subscription, and the [commercial workload identity setup](../GCPInitialAuthenticationSetup/readme.md).

## Configuration steps

1. Copy [GCPApigeeLogSetup.tf](GCPApigeeLogSetup.tf) to its own directory in Google Cloud Shell.
2. Set `project-id` to the target GCP project. Leave `organization-id` empty for project logs or supply the organization ID to include child projects.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup). Use the subscription and identity outputs in Sentinel's Apigee connector.

## Troubleshooting

- **400 `invalid_rapt`:** [Refresh authentication or supply a temporary token](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Follow the [state and import checks](../../../README.md#http-409-resource-already-exists). If import is appropriate, use the matching address and ID:

| Resource | Terraform address | Import ID |
| --- | --- | --- |
| Subscription | `google_pubsub_subscription.sentinel-subscription` | `projects/PROJECT_ID/subscriptions/sentinel-subscription-GcpApigeelogs` |
| Project sink | `google_logging_project_sink.sentinel-sink[0]` | `projects/PROJECT_ID/sinks/GcpApigee-logs-sentinel-sink` |
| Organization sink | `google_logging_organization_sink.sentinel-organization-sink[0]` | `organizations/ORG_ID/sinks/GcpApigee-logs-organization-sentinel-sink` |
