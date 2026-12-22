# VPC Flow Logs connector setup

## Required resources

[VPC Flow Logs](https://cloud.google.com/vpc/docs/flow-logs) enabled where needed, a Pub/Sub topic and pull subscription, and the [commercial workload identity setup](../GCPInitialAuthenticationSetup/readme.md). The script's sink selects `compute.googleapis.com/vpc_flows` for `gce_subnetwork`.

## Configuration steps

1. Copy [GCPVPCFlowLogSetup.tf](GCPVPCFlowLogSetup.tf) to its own directory in Google Cloud Shell.
2. Replace the `project_id` placeholder in `data "google_project" "project"`. Leave `organization-id` empty for project logs or supply the organization ID to include child projects.
3. Follow the [Terraform setup steps](../../../README.md#run-a-setup). Enter the outputs when adding the VPC Flow Logs collector in Sentinel.

## Troubleshooting

- **400 `invalid_rapt`:** [Refresh authentication or supply a temporary token](../../../README.md#http-400-invalid_grant-with-invalid_rapt).
- **409 resource already exists:** Follow the [state and import checks](../../../README.md#http-409-resource-already-exists). If import is appropriate, use the matching address and ID:

| Resource | Terraform address | Import ID |
| --- | --- | --- |
| Subscription | `google_pubsub_subscription.sentinel-subscription` | `projects/PROJECT_ID/subscriptions/sentinel-subscription-vpcflowlogs` |
| Project sink | `google_logging_project_sink.sentinel-sink[0]` | `projects/PROJECT_ID/sinks/vpcflow-logs-sentinel-sink` |
| Organization sink | `google_logging_organization_sink.sentinel-organization-sink[0]` | `organizations/ORG_ID/sinks/vpcflow-logs-organization-sentinel-sink` |
