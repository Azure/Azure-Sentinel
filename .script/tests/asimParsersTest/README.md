# Query-time ASIM fixture ingestion

`ingestASimSampleData.py` is the CI sample-data ingestion entry point. It
selects changed query-time parsers and uses the existing table/DCR ingestion
flow. It is not a local QTP-only validation runner, and it does not deploy
parsers or run schema, data, or filtering assertions.

## Custom source-schema preflight

Before reusing a custom table, the script reads its ARM table schema and
compares it with the fixture/source schema. A compatible existing table is
reused without a table PUT. A missing table follows the existing creation
path, then its actual schema is checked before any DCR creation or upload.

The expected schema is selected in this order:

1. `Sample Data\ASIM\<Table>_Schema.csv`, preserving existing CSV behavior.
2. `.script\tests\KqlvalidationsTests\CustomTables\<Table>.json`, using the
   published fixture helpers for source types and row conversion.
3. Existing sample-row inference when neither declaration exists.

When recreating `OktaV2_CL` through this entry point, retain the repository
schema declaration. Creation sends the complete structured source schema,
including columns not populated by the sparse fixture, rather than a
`RawData`-only schema. The offline creation regression inspects the actual
table PUT body, and the post-creation check rejects an incomplete result.

The check requires every declared source column, even when a sparse fixture
does not populate it. Column names must match exactly for KQL references.
Types are compared after the fixture helper's type-alias normalization
(for example, `bool` and `boolean`); the check does not coerce incompatible
types. Additional destination columns, including platform columns, are
allowed. ARM `columns` and `standardColumns` are both inspected.

Missing/incompatible columns are named in the error. An unreadable or malformed
schema also fails closed. For an incompatible existing table there is no
table update, DCR creation, upload, or DCR cleanup. This is a per-fixture check,
not a transaction over all selected fixtures: earlier successful fixtures may
already have been ingested. Built-in-table ingestion and its GUID handling are
unchanged.

Upload acceptance and timestamp visibility are not schema compatibility or
parser-validation evidence.

## Safe isolated Okta repair plan

`ASimAuthenticationOktaV2` and `vimAuthenticationOktaV2` read the structured
`OktaV2_CL` source. A table containing only `RawData`, `TenantId`,
`TimeGenerated`, `Type`, and `_ResourceId` is incompatible: it lacks
`EventOriginalType`, `OriginalOutcomeResult`, `ActorUsername`, and the other
declared source fields. An accepted upload does not repair this condition.

Use the complete source schema at
`.script\tests\KqlvalidationsTests\CustomTables\OktaV2_CL.json` and the fixture
`Sample Data\ASIM\Okta_Okta_Authentication_OktaV2_CL_IngestedLogs.csv`.
Do not automatically replace or alter an incompatible table, infer who
created it, modify the shared CI canary, or rewrite parser table references.

An existing non-production table can instead receive an explicitly approved
additive repair through `Tools\AzureMonitorLogsIngestion`. Prepare and inspect
a complete custom-table contract using the declared source schema, retaining
any existing columns such as `RawData`. Obtain fresh approval for the exact
target, column additions, payload and temporary resource pair before running
`provision`. Stop on incompatible existing types; do not delete/recreate the
table or change grants to recover. Verify the actual schema, existing
columns, plan and retention before `ingest`, then verify the exact structured
rows and both parser variants. Delete only the newly created, ownership-checked
DCR/DCE pair covered by that approval; the table, added columns and data
persist. Upload acceptance alone does not complete this repair.

For the CI entry point, target selection uses the `ASIM_CANARY_*` environment
variables, not a table-name override. Prepare a separate non-production workspace with
its own DCE and retain the source table name `OktaV2_CL`. The current legacy
DCR builder uses `eastus2euap`; select compatible lab resources rather than
assuming this entry point supports an arbitrary region. This script does not
provision a workspace or DCE.

Before any live write, obtain fresh exact-scope approval identifying:

- The subscription, resource group, workspace ARM/customer IDs, region, DCE
  name and ingestion endpoint; confirm these are not the shared CI canary.
- The complete expected schema, pinned parser/fixture revisions and hashes,
  exact payload/row count, and any timestamp rebasing.
- Whether `OktaV2_CL` is absent or compatible; never approve automatic
  replacement of an incompatible existing table.
- The exact temporary DCR name (`OktaV2_CL_DCR<pr_number>`) and input stream
  (`Custom-dcringest<pr_number>`). Use a non-colliding name/run identifier.
- Cleanup ownership: the script deletes its created DCR in `finally`; the
  source table and ingested rows persist. Workspace/DCE creation or deletion,
  parser deployments, grants and further cleanup require separate exact-scope
  approval. Leave intentionally persistent grants untouched.

Only after that approval, set all six target variables explicitly:

```powershell
$env:ASIM_CANARY_SUBSCRIPTION_ID = "<approved-lab-subscription>"
$env:ASIM_CANARY_RESOURCE_GROUP = "<approved-lab-resource-group>"
$env:ASIM_CANARY_WORKSPACE_NAME = "<approved-isolated-workspace>"
$env:ASIM_CANARY_WORKSPACE_ID = "<approved-isolated-workspace-customer-id>"
$env:ASIM_CANARY_DCE_NAME = "<approved-isolated-dce>"
$env:ASIM_CANARY_INGESTION_ENDPOINT = "<approved-isolated-dce-ingestion-endpoint>"
```

Use the existing pinned data context (`ASIM_PR_DATA_DIR` together with
`ASIM_TRUSTED_BASE_REF`) to select only the approved parser changes; inspect
that diff first, since the ingestion script processes every selected source
fixture. The script's positional argument supplies the PR/run identifier:

```powershell
python .script\tests\asimParsersTest\ingestASimSampleData.py "<approved-pr-or-run-number>"
```

This command writes to Azure; it is not a read-only preflight command.
After approved setup/ingestion, separately validate both Okta parser variants'
schema, data and filtering behavior, recording the actual target and revisions.
Until those checks run, report live repair and parser validation as unperformed.
An unpublished local QTP-only runner needs its own integration decision; it is
not imported or updated by this ingestion change. Ingestion-time runtime
validation is outside this repair.

## Offline regression tests

From the repository root, use a synthetic workspace ID required by the existing
mocked filtering-routing tests. No Azure credentials or live calls are needed:

```powershell
$env:ASIM_CANARY_WORKSPACE_ID = "offline-test-workspace"
python -m unittest discover -s .script\tests\asimParsersTest\tests -p test_asim_parser_template_routing.py
```
