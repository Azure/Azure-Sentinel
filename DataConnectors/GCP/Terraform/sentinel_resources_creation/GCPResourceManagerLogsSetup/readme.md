# Resource Manager connector setup

## Required resources

A GCP organization with Resource Manager or Organization Policy audit logs, permission to configure an organization sink, a Pub/Sub topic and pull subscription in the destination project, and the [commercial workload identity setup](../GCPInitialAuthenticationSetup/readme.md).

## Configuration steps

1. Copy [GCPResourceManagerLogSetup.tf](GCPResourceManagerLogSetup.tf) to its own directory in Google Cloud Shell.
2. Set `project-id` to the Pub/Sub destination project and `organization-id` to the source organization. This script creates an organization sink that includes child resources; it has no project sink option.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup). Use the outputs in Sentinel's Resource Manager connector.

## Troubleshooting

- **400 `invalid_rapt`:** [Refresh authentication or supply a temporary token](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Follow the [state and import checks](../../../README.md#http-409-resource-already-exists). The organization sink address has no `[0]` index:

| Resource | Terraform address | Import ID |
| --- | --- | --- |
| Subscription | `google_pubsub_subscription.sentinel-subscription` | `projects/PROJECT_ID/subscriptions/sentinel-subscription-gcp-rm-auditlogs` |
| Organization sink | `google_logging_organization_sink.sentinel-organization-sink` | `organizations/ORG_ID/sinks/gcp-rm-audit-logs-organization-sentinel-sink` |
