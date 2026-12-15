# Google Cloud connectors for Microsoft Sentinel

These Terraform scripts configure the Google Cloud resources used by Microsoft Sentinel.

More information on the connector and configuration instructions can be found on the Azure Sentinel data connector page in the Azure portal.

## Step 1: Authentication Setup

Use [`GCPInitialAuthenticationSetup.tf`](Terraform/sentinel_resources_creation/GCPInitialAuthenticationSetup/GCPInitialAuthenticationSetup.tf) for commercial Microsoft Sentinel or [`GCPInitialAuthenticationSetupGov.tf`](Terraform/sentinel_resources_creation_gov/GCPInitialAuthenticationSetupGov/GCPInitialAuthenticationSetupGov.tf) for Microsoft Sentinel in Azure Government. The script:

1. Creates a workload identity pool if you indicate that it doesn't already exist. The pool ID is the Microsoft Entra tenant ID without hyphens.
2. Creates a workload identity provider with Sentinel's application settings.
3. Creates a service account with permissions to read from the Pub/Sub subscription.

To set up authentication using [Microsoft Learn's Terraform steps](https://learn.microsoft.com/en-us/azure/sentinel/connect-google-cloud-platform?tabs=terraform%2Cterraformgke%2Cauditlogs#set-up-gcp-authentication):

1. Open [Google Cloud Shell](https://cloud.google.com/shell/) and select your authentication project. Replace `PROJECT_ID` with your GCP project ID and authorize Cloud Shell if prompted.

   ```bash
   gcloud config set project PROJECT_ID
   ```

2. Create a separate directory and paste the contents of the selected authentication script into `initauth.tf` using the Cloud Shell editor.

   ```bash
   mkdir sentinel-auth && cd sentinel-auth && touch initauth.tf
   ```

3. Run `terraform init`. After it succeeds, run `terraform apply`.

   ```bash
   terraform init
   terraform apply
   ```

4. Enter your Microsoft Entra tenant ID and answer `yes` or `no` when asked whether the workload identity pool already exists. Review the proposed changes, then enter `yes` to confirm. Save the Terraform outputs for the Sentinel connector configuration.

If the full authentication setup already exists, verify and reuse it rather than running the script from a new state. For troubleshooting, see the [commercial authentication guide](Terraform/sentinel_resources_creation/GCPInitialAuthenticationSetup/readme.md) or the [Azure Government authentication guide](Terraform/sentinel_resources_creation_gov/GCPInitialAuthenticationSetupGov/readme.md).

## Step 2: Pub/Sub setup

Each log setup script configures a Cloud Logging sink, a topic, and one or more pull subscriptions. It routes logs that Google Cloud already generates; it does not enable the source service's logging.

### Choose a setup guide

Choose the guide for the Google Cloud connector you want to configure. Use the column for the Azure cloud hosting your Sentinel workspace.

| Setup | Commercial | Azure Government |
| --- | --- | --- |
| Apigee | [Guide](Terraform/sentinel_resources_creation/GCPApigeeLogSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPApigeeLogSetup/readme.md) |
| Audit Logs | [Guide](Terraform/sentinel_resources_creation/GCPAuditLogsSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPAuditLogsSetup/readme.md) |
| Cloud CDN | [Guide](Terraform/sentinel_resources_creation/GCPCDNLogsSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPCDNLogsSetup/readme.md) |
| Cloud IDS | [Guide](Terraform/sentinel_resources_creation/GCPCloudIDSLogSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPCloudIDSLogSetup/readme.md) |
| Cloud NAT | [Guide](Terraform/sentinel_resources_creation/GCPCloudNATLogsSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPCloudNATLogsSetup/readme.md) |
| Cloud Run | [Guide](Terraform/sentinel_resources_creation/GCPCloudRunLogsSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPCloudRunLogsSetup/readme.md) |
| Cloud SQL | [Guide](Terraform/sentinel_resources_creation/GCPCloudSQLLogsSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPCloudSQLLogsSetup/readme.md) |
| Compute Engine | [Guide](Terraform/sentinel_resources_creation/GCPComputeEngineLogsSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPComputeEngineLogsSetup/readme.md) |
| Cloud DNS | [Guide](Terraform/sentinel_resources_creation/GCPDNS_CCPLogsSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPDNS_CCPLogsSetupGov/readme.md) |
| VPC Firewall | [Guide](Terraform/sentinel_resources_creation/GCPFirewallLogsSetup/readme.md) | No script in this directory |
| IAM | [Guide](Terraform/sentinel_resources_creation/GCPIAMCCPLogsSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPIAMCCPLogsSetup/readme.md) |
| Resource Manager | [Guide](Terraform/sentinel_resources_creation/GCPResourceManagerLogsSetup/readme.md) | [Guide](Terraform/sentinel_resources_creation_gov/GCPResourceManagerLogsSetup/readme.md) |
| VPC Flow Logs | [Guide](Terraform/sentinel_resources_creation/GCPVPCFlowLogsSetup/readme.md) | No script in this directory |
| Google Kubernetes Engine | [Guide](Terraform/sentinel_resources_creation/GoogleKubernetesEngineLogsSetup/readme.md) | No script in this directory |

### Run a setup

1. In [Google Cloud Shell](https://cloud.google.com/shell/), copy the selected `.tf` file into its **own directory**. Set the script's project inputs using its setup guide. Do not combine the `.tf` files or reuse one script's Terraform state for another connector.
2. Initialize Terraform:

   ```bash
   terraform init
   ```

3. For project-level collection, run:

   ```bash
   terraform apply
   ```

   For organization-level collection, run this instead, replacing `ORGANIZATION_ID` with the numeric GCP organization ID:

   ```bash
   terraform apply -var="organization-id=ORGANIZATION_ID"
   ```

   All log setup scripts listed above accept `organization-id`. **Resource Manager requires it** and has no project sink option. Set any project inputs described in the connector's guide. The organization sink routes matching logs from the organization and its child resources to the connector's topic. Each script creates its own subscription or subscriptions; Cloud NAT creates two on one topic.

4. Review the proposed changes before entering `yes`. If switching an existing setup to organization scope, check for removal of the project sink. Use the Terraform outputs together with the authentication outputs from Step 1 to configure the data connector in the Azure portal.

For multiple connectors in one GCP project, use each connector's own subscription. The repeated Terraform label `sentinel-subscription` is not the GCP subscription name. Separate state does not isolate project-wide IAM: several scripts declare an authoritative `roles/pubsub.publisher` binding containing just their own sink writer. Review the plan with the IAM owner and do not apply a binding that would remove another sink's publishing access.

### Topic and sink scope

- Audit Logs defaults to `sentinel-auditlogs-topic`. An existing deployment can explicitly retain `sentinel-topic` without removing that topic from the script's management. Other topic names must already exist. IAM and VPC Firewall default to `sentineliam-topic` and `sentinel-firewalllogs-topic`.
- In the Audit Logs script, leave `organization-id` empty for a project sink or set it for an organization sink that includes child resources. Both sink types select Admin Activity, Data Access, System Event, Policy Denied, and Access Transparency logs. Keep the Audit topic dedicated: the sink filter does not restrict other publishers.
- Cloud NAT selects [`compute.googleapis.com/nat_flows` on `nat_gateway`](https://cloud.google.com/nat/docs/monitoring#viewing_logs), including generated translation and allocation-error records, alongside the existing v1 Compute router audit branch. It retains two subscriptions on one topic for the traffic and audit collectors; this change does not expand the audit DCR to beta/alpha router methods.
- VPC Flow Logs selects both [documented producer/resource pairs](https://cloud.google.com/vpc/docs/access-flow-logs): `compute.googleapis.com/vpc_flows` on `gce_subnetwork`, and `networkmanagement.googleapis.com/vpc_flows` on `vpc_flow_logs_config`. Enable the required source configuration and avoid overlapping flow-log configurations when duplicate observations are not wanted.
- The IAM setup scripts select the four [Cloud Audit Log IDs](https://cloud.google.com/logging/docs/audit/understanding-audit-logs): Admin Activity, Data Access, System Event, and Policy Denied, without a `protoPayload.serviceName` restriction. This includes audit records emitted by services other than IAM and records without that field. Access Transparency remains outside this four-ID allowlist. The collector/table configuration is unchanged, so broader export does not guarantee that all service-specific payload fields are mapped by the IAM parser. Enable the applicable Data Access logging; [IAM Credentials Data Access](https://cloud.google.com/iam/docs/audit-logging/audit-logging-iamcreds) is configured through IAM or all-services settings, not independently. Collection can overlap the general Audit Logs connector when both are deployed.
- The Firewall setup selects the exact [`compute.googleapis.com/firewall`](https://cloud.google.com/firewall/docs/vpc-log-format) ID on `gce_subnetwork`, plus `networksecurity.googleapis.com/firewall_threat` and `networksecurity.googleapis.com/firewall_url_filter` on `networksecurity.googleapis.com/FirewallEndpoint`. Each log ID must match its resource branch; similarly named custom logs are not selected. Source logging still must be enabled. This broadens the exported payloads only: the existing Firewall parser/table is unchanged and endpoint-specific threat/URL fields require separate mapping validation.
- GKE selects only the [log families handled by its current DCR](https://cloud.google.com/kubernetes-engine/docs/how-to/view-logs): Kubernetes/GKE management Admin Activity and Data Access audit, cluster-autoscaler visibility, API server, scheduler, controller manager, HPA decisions, and container `stdout`/`stderr`. Kubernetes API audit requires `k8s.io` on `k8s_cluster`; GKE management audit uses `container.googleapis.com`. Container output requires `k8s_container`, and control-plane component logs require `k8s_control_plane_component`. Kubernetes Events, System Event audit and other system log IDs are not selected because the existing explicit DCR has no routes for them; adding those families requires a corresponding DCR/schema change.
- Source filtering is the selection boundary for the direct Microsoft-stream connectors; do not rely on their parsing transforms to remove unrelated logs. Keep topics dedicated as well as subscriptions.
- For an upgrade, pin `topic-name` to the topic already used by the deployment before reviewing the plan. Changing a subscription's topic requires replacement, and the replacement does not inherit its backlog. Stage and verify a new subscription before retiring the old one. Sink filter changes affect new exports, not previously published records.

### Local sink-filter regression checks

From the repository root, run:

```powershell
python -m unittest discover -s "DataConnectors\GCP\tests" -p "test_sink_filters.py" -v
```

These offline cases exercise project and organization filters, including the NAT/IAM Government copies, using representative log IDs, resources and audit service names. They cover NAT traffic/errors and existing router audit, both VPC Flow producers, the four audit IDs with IAM/other/missing service names, exact VPC Firewall and FirewallEndpoint log/resource pairs, and supported GKE families versus non-GKE output. The small test evaluator supports only the Logging expression syntax used by these scripts; it is not Google's filter validator. Also run `terraform init -backend=false` and `terraform validate` in an isolated copy of each changed setup directory. Neither check proves Google API acceptance or end-to-end ingestion; those require a separately approved lab validation.

### Troubleshooting

#### HTTP 400: `invalid_grant` with `invalid_rapt`

If Terraform reports `oauth2: cannot fetch token: 400 Bad Request` with `invalid_rapt`, refresh your credentials according to your organization's [Google Cloud reauthentication requirements](https://cloud.google.com/docs/authentication/reauthentication). For local Application Default Credentials, run `gcloud auth application-default login`.

If `gcloud` is signed in with the account you intend to use for Terraform, the provider can use its short-lived access token directly. This does not bypass reauthentication requirements. Disable shell tracing before running these commands.

**Option 1: Supply a token for one command (recommended).**

```bash
( token=$(gcloud auth print-access-token) && GOOGLE_OAUTH_ACCESS_TOKEN="$token" terraform plan )
```

**Option 2: Export the token for several commands.**

```bash
unset GOOGLE_OAUTH_ACCESS_TOKEN
GOOGLE_OAUTH_ACCESS_TOKEN=$(gcloud auth print-access-token) &&
  export GOOGLE_OAUTH_ACCESS_TOKEN
```

Continue only if the export succeeds. Refresh the token if it expires (typically within an hour) and run `unset GOOGLE_OAUTH_ACCESS_TOKEN` when finished.

#### HTTP 409: Resource already exists

If a subscription or sink already exists, use [`terraform import`](https://developer.hashicorp.com/terraform/cli/commands/import) rather than deleting it. Run the commands from the correct Terraform directory and state. If another state already manages the resource, use that state instead of importing it again.

For Audit Logs with a project sink, replace `your-gcp-project-id` and run only the imports you need. If you need the token workaround, use Option 2 before running these commands.

```bash
PROJECT_ID='your-gcp-project-id'
export GOOGLE_PROJECT="$PROJECT_ID"

terraform import google_pubsub_subscription.sentinel-subscription \
  "projects/$PROJECT_ID/subscriptions/sentinel-subscription-auditlogs"

terraform import 'google_logging_project_sink.sentinel-sink[0]' \
  "projects/$PROJECT_ID/sinks/audit-logs-sentinel-sink"

terraform plan
```

For another connector or an organization sink, use the Terraform address and import ID in its setup guide. Use the same inputs for import and plan, and review the plan for unexpected changes before applying.
