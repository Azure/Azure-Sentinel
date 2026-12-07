# Google Cloud connectors for Microsoft Sentinel

These Terraform scripts configure the Google Cloud resources used by Microsoft Sentinel.

More information on the connector and configuration instructions can be found on the Azure Sentinel data connector page in the Azure portal.

## Step 1: Authentication Setup

Use [`GCPInitialAuthenticationSetup.tf`](Terraform/sentinel_resources_creation/GCPInitialAuthenticationSetup/GCPInitialAuthenticationSetup.tf) for commercial Microsoft Sentinel or [`GCPInitialAuthenticationSetupGov.tf`](Terraform/sentinel_resources_creation_gov/GCPInitialAuthenticationSetupGov/GCPInitialAuthenticationSetupGov.tf) for Microsoft Sentinel in Azure Government. The script:

1. Creates a workload identity pool if you indicate that it doesn't already exist. The pool ID is the Microsoft Entra tenant ID without hyphens.
2. Creates a workload identity provider with Sentinel's application settings.
3. Creates a service account with permissions to read from the Pub/Sub subscription.

In [Google Cloud Shell](https://cloud.google.com/shell/), run `gcloud config set project PROJECT_ID` for your authentication project and authorize Cloud Shell if prompted. Copy the selected authentication script into its own directory. Use the [commercial authentication guide](Terraform/sentinel_resources_creation/GCPInitialAuthenticationSetup/readme.md) or the [Azure Government authentication guide](Terraform/sentinel_resources_creation_gov/GCPInitialAuthenticationSetupGov/readme.md) to set `GOOGLE_PROJECT` and the script inputs.

In that directory, run `terraform init`, then `terraform plan -out=setup.tfplan`. Review the plan before running `terraform apply setup.tfplan`. Save the values from `terraform output` for the Sentinel connector configuration. If the full authentication setup already exists, verify and reuse it rather than running the script from a new state.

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

1. In [Google Cloud Shell](https://cloud.google.com/shell/), copy the selected `.tf` file into its **own directory**. Set the script's project inputs using its setup guide. To keep Terraform inputs consistent across commands, put variable values in `terraform.tfvars` in that directory (for example, `project-id = "your-gcp-project-id"` if the script declares that variable). Do not combine the `.tf` files or reuse one script's Terraform state for another connector.
2. Initialize Terraform and preview the changes:

   ```bash
   terraform init
   terraform plan -out=setup.tfplan
   ```

3. Apply only after reviewing the plan, then use these outputs together with the authentication outputs from Step 1 to configure the data connector in the Azure portal:

   ```bash
   terraform apply setup.tfplan
   terraform output
   ```

For multiple connectors in one GCP project, use each connector's own subscription. The repeated Terraform label `sentinel-subscription` is not the GCP subscription name. Separate state does not isolate project-wide IAM: several scripts declare an authoritative `roles/pubsub.publisher` binding containing just their own sink writer. Review the plan with the IAM owner and do not apply a binding that would remove another sink's publishing access.

### Topic and sink scope

- Audit Logs defaults to `sentinel-auditlogs-topic`. An existing deployment can explicitly retain `sentinel-topic` without removing that topic from the script's management. Other topic names must already exist. IAM and VPC Firewall default to `sentineliam-topic` and `sentinel-firewalllogs-topic`.
- In the Audit Logs script, leave `organization-id` empty for a project sink or set it for an organization sink that includes child resources. Both sink types select Admin Activity, Data Access, System Event, Policy Denied, and Access Transparency logs. Keep the Audit topic dedicated: the sink filter does not restrict other publishers.
- For an upgrade, pin `topic-name` to the topic already used by the deployment before reviewing the plan. Changing a subscription's topic requires replacement, and the replacement does not inherit its backlog. Stage and verify a new subscription before retiring the old one. Sink filter changes affect new exports, not previously published records.

### Troubleshooting

#### HTTP 400: `invalid_grant` with `invalid_rapt`

An error such as `oauth2: cannot fetch token: 400 Bad Request` with `error_subtype: invalid_rapt` can occur while Terraform reads `data.google_project.project`. It indicates that Google requires fresh authentication for the credentials being used. Follow your organization's [Google Cloud reauthentication requirements](https://cloud.google.com/docs/authentication/reauthentication). If using local Application Default Credentials, refresh them with `gcloud auth application-default login`. If the active `gcloud` session also requires reauthentication, complete it before retrying.

If the active `gcloud` identity is the intended Terraform identity and can obtain a valid token, the Google provider can use that short-lived token directly instead of refreshing its default credentials. This does not bypass reauthentication policy or grant additional permissions. Confirm the active account with `gcloud auth list`. Do not print, log, or persist the token, and disable shell tracing before these commands.

**Option 1: Supply a fresh token for one Terraform command (recommended).**

```bash
( token=$(gcloud auth print-access-token) && GOOGLE_OAUTH_ACCESS_TOKEN="$token" terraform plan )
```

Use the same pattern for `terraform import` or an approved `terraform apply` if needed. If token retrieval fails, Terraform is not run.

**Option 2: Export the token temporarily for several commands.**

```bash
unset GOOGLE_OAUTH_ACCESS_TOKEN
GOOGLE_OAUTH_ACCESS_TOKEN=$(gcloud auth print-access-token) &&
  export GOOGLE_OAUTH_ACCESS_TOKEN
```

Continue only if the command succeeds. Tokens are short-lived (typically up to one hour) and are not automatically refreshed by Terraform in this mode. Obtain a fresh token if it expires and run `unset GOOGLE_OAUTH_ACCESS_TOKEN` when finished.

#### HTTP 409: Resource already exists

An error such as `Error 409: Resource already exists in the project (resource=sentinel-subscription-auditlogs)` or `Sink audit-logs-sentinel-sink already exists` means the configured name is already in use. Do not delete the resource to clear the error. Confirm the GCP project, resource scope, Terraform directory, and state. Check `terraform state list`. If another Terraform state already owns the resource, use that state or coordinate a state migration with its owner; do not import it twice.

If the resource is the one this configuration should own and is not tracked elsewhere, use [`terraform import`](https://developer.hashicorp.com/terraform/cli/commands/import). Import records the existing object in state without changing the cloud object. A later apply can still modify or replace it. Use `terraform import 'ADDRESS' 'IMPORT_ID'` with the values from the specific setup guide (replace `PROJECT_ID` or `ORG_ID`). Import only the sink matching your configured scope, and supply the same inputs for import and plan.

For the Audit Logs project setup, replace `your-gcp-project-id` and import only the resources missing from the intended state:

```bash
PROJECT_ID='your-gcp-project-id'
export GOOGLE_PROJECT="$PROJECT_ID"

terraform import google_pubsub_subscription.sentinel-subscription \
  "projects/$PROJECT_ID/subscriptions/sentinel-subscription-auditlogs"

terraform import 'google_logging_project_sink.sentinel-sink[0]' \
  "projects/$PROJECT_ID/sinks/audit-logs-sentinel-sink"

terraform plan
```

If using the exported token option, run the commands as written. If using the per-command option, supply a fresh token to **each** import and plan. For example:

```bash
( token=$(gcloud auth print-access-token) && GOOGLE_OAUTH_ACCESS_TOKEN="$token" \
  terraform import 'google_logging_project_sink.sentinel-sink[0]' \
  "projects/$PROJECT_ID/sinks/audit-logs-sentinel-sink" )
```

For an organization sink, use its organization-level address and an `organizations/ORGANIZATION_ID/sinks/SINK_NAME` ID rather than the project sink command. Before applying, verify that the plan does not unexpectedly replace a topic or subscription, change sink routing, or remove existing IAM grants.
