# Cloudflare CCF connector

The Cloudflare connector ingests [Cloudflare Logpush](https://developers.cloudflare.com/logs/logpush/)
data from Azure Blob Storage into Microsoft Sentinel. It uses the Codeless
Connector Framework (CCF) with a Blob collector, a data collection rule (DCR),
and Event Grid notifications.

Data is written to two tables:

| Table | Contents |
|---|---|
| `CloudflareAuditLogs_CL` | [Audit Logs v2](https://developers.cloudflare.com/logs/logpush/logpush-job/datasets/account/audit_logs_v2/) and [legacy Audit Logs](https://developers.cloudflare.com/logs/logpush/logpush-job/datasets/account/audit_logs/) events. |
| `CloudflareV2_CL` | All other Cloudflare Logpush datasets, such as HTTP requests, Firewall events, and Zero Trust logs. |

## Upgrading from version 3.0.x

Starting with version 3.3.0, audit events are written only to
`CloudflareAuditLogs_CL`. They are no longer written to `CloudflareV2_CL`.

- Update queries, analytics rules, and workbooks that read audit events from
  `CloudflareV2_CL` to use `CloudflareAuditLogs_CL`.
- Audit events ingested before the upgrade remain in `CloudflareV2_CL`. They are
  not moved.
- `CloudflareV2_CL` keeps its legacy audit columns for schema compatibility.
  They stay empty for newly ingested data.
- In `CloudflareAuditLogs_CL`, legacy Audit Logs fields are mapped to the Audit
  Logs v2 names: `ID` to `AuditLogID`, `ActorIP` to `ActorIPAddress`, and `When`
  to `ActionTimestamp`. Legacy Boolean `ActionResult` values are converted to
  `success` or `failure`.

## Prerequisites

- A Microsoft Sentinel workspace, and permission to install solutions and create
  data connectors in it.
- An Azure storage account with a private blob container for Cloudflare Logpush.
  See [Create a storage account](https://learn.microsoft.com/azure/storage/common/storage-account-create)
  and [Create a container](https://learn.microsoft.com/azure/storage/blobs/blob-containers-portal).
- Permission to create role assignments on the storage account, its container,
  and its queues. The connector grants the collector and Event Grid the access
  described in [Storage permissions](#storage-permissions).
- A Cloudflare account with Logpush jobs that write gzip-compressed JSON (NDJSON)
  to the container. See [Configure the Azure destination](https://developers.cloudflare.com/logs/logpush/logpush-job/enable-destinations/azure/).

## Configure Cloudflare Logpush

- Create one Logpush job per dataset. Jobs for the same Cloudflare account can
  write to the same container and use the same collector.
- For audit jobs, select all fields. Several audit fields, such as the actor
  email, ID, and IP address, are not selected by default.
- Audit jobs must include `AuditLogID` (Audit Logs v2) or `ID` (legacy Audit
  Logs). The DCR uses these fields to route records to `CloudflareAuditLogs_CL`.
  Records without them are written to `CloudflareV2_CL`.
- Include `ActionTimestamp` (Audit Logs v2) or `When` (legacy Audit Logs) so that
  `TimeGenerated` reflects the event time. All Logpush timestamp formats are
  supported.

Cloudflare's permission to write to the container is separate from Microsoft
Sentinel's permission to read from it. See
[Logpush permissions](https://developers.cloudflare.com/logs/logpush/permissions/).

## Multiple Cloudflare accounts

Add one collector for each Cloudflare account and storage container in the
workspace.

- Each collector has its own connector, notification queue, dead-letter queue,
  DCR, data collection endpoint, and Event Grid subscription.
- Every ingested record includes `CloudflareAccountId` and
  `CloudflareAccountName`, taken from the collector configuration rather than
  from the log data.
- Changing only the account label of a collector does not create a new collector.
- Do not configure more than one collector to read the same blobs. Records are
  not deduplicated across collectors.
- The optional table name setting changes only the destination of non-audit
  events. Default queries, the parser, and the workbook use `CloudflareV2_CL`,
  so query a custom table explicitly.

## Storage permissions

| Principal | Role | Scope |
|---|---|---|
| Collector (Microsoft first-party application) | Storage Blob Data Reader | Selected container |
| Collector (Microsoft first-party application) | Storage Queue Data Contributor | Collector queues |
| Event Grid system topic (managed identity) | Storage Queue Data Message Sender | Storage account |

- The collector uses the Microsoft first-party application
  `7ae5462d-d9d1-42f6-93ca-198d7b0ca997`. Use the connector's consent flow, which
  resolves the application's object ID in your tenant. Do not use the
  application ID or an object ID from another tenant.
- The option to use an existing role assignment applies only to the Event Grid
  sender role. It does not replace the collector's permissions.

## Event Grid requirements

- Event Grid system topics are created per storage account and shared by all
  collectors on that account.
- If a system topic already exists for the storage account, provide its name
  when adding the collector, and verify that its source is the selected storage
  account.
- Event Grid delivers blob-created notifications to the collector queue using
  the system topic's managed identity.

## Interpreting the data

- `CloudflareV2_CL` combines fields from many datasets. A field is populated only
  when the source dataset includes it, and a field name shared by several
  datasets can have dataset-specific meaning. Column descriptions explain these
  differences.
- In `CloudflareV2_CL`, `TimeGenerated` is the ingestion time, not the event time.
  `NELType` contains the source `Type` field.
- In `CloudflareAuditLogs_CL`, `TimeGenerated` is the time of the audited action.
  It falls back to the ingestion time if the source timestamp is missing or
  cannot be parsed. `ActionTimestamp` keeps the source value.
- Azure Monitor replaces `TimeGenerated` values more than two days before
  ingestion with the ingestion time. For delayed audit deliveries, use
  `ActionTimestamp` for the event time and `ingestion_time()` to check delivery
  freshness.
- Timestamp fields stored as strings use the job's Logpush timestamp format.
  Duration units vary by field, for example `ClientTcpRtt` is in nanoseconds,
  `ClientTCPRTTMs` in milliseconds, and `WorkerCPUTime` in microseconds.

## Troubleshooting

- **No data in either table:**
  - Check that the Logpush jobs are enabled and writing files to the container.
  - Check the collector's queue and dead-letter queue for notifications and
    failed messages.
  - Verify the role assignments in [Storage permissions](#storage-permissions)
    in your tenant.
- **Audit events in `CloudflareV2_CL` instead of `CloudflareAuditLogs_CL`:** the
  Logpush job does not include `AuditLogID` (Audit Logs v2) or `ID` (legacy
  Audit Logs).
- **Audit events missing actor details:** the Logpush job uses the default field
  selection. Select all fields for audit jobs.
- **Audit `TimeGenerated` equals the ingestion time:** the job does not include
  `ActionTimestamp` or `When`, or the event was delivered more than two days
  after it occurred.
- **Duplicate records:** more than one collector reads the same container, or a
  Logpush job writes the same data to more than one container used by
  collectors.
- **Connection fails with a permission error:** complete the connector's consent
  flow, and confirm that you can create role assignments on the storage account.

## Removing a collector

Deleting a connector does not remove its supporting resources, such as its
queues, DCR, data collection endpoint, Event Grid subscription, and role
assignments. Remove them separately. Do not remove shared tables or the Event
Grid system topic while other collectors use them.

## Sample data

[New-CloudflareReferenceData.ps1](Samples/New-CloudflareReferenceData.ps1)
generates offline sample files for testing non-audit ingestion. It creates two
gzip-compressed NDJSON files with records from `http_requests`, `gateway_http`,
`firewall_events`, and `sinkhole_http_logs`, using documentation IP ranges and
example domains. It does not access Azure.

```powershell
pwsh -NoProfile -File "Solutions/Cloudflare CCF/Samples/New-CloudflareReferenceData.ps1" `
  -OutputDirectory "<output-directory>" -RunId "<run-id>"
```

## Field description attribution

Field descriptions are adapted from
[Cloudflare's Logpush dataset documentation](https://developers.cloudflare.com/logs/logpush/logpush-job/datasets/),
by Cloudflare and its documentation contributors, under
[Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/).
Changes include shorter descriptions, reconciliation of field names shared across
datasets, and explanations of the connector-derived fields.
