---
name: defender-workbook-authoring
description: Create a Microsoft Defender XDR workbook from scratch with Advanced Hunting, or review migrated workbook panels, connected workspace selectors, dependencies and empty states. Use for native dashboards and mixed Sentinel/Defender workbooks, not detection-only requests.
---

# Author a Defender workbook

Read `Tools\SentinelToXDRMigration\agent-workflows\end-to-end-migration.md`.
Use the repository CLI for conversion, dependency discovery and validation.
Never change tooling or gates to make a workbook pass. A draft is not an
installation, publication decision or permission to access a tenant.

## Choose the entry point

- **New workbook:** establish the audience, question, time range, available
  data and intended output. No Sentinel source is needed. For a draft alone,
  return Notebook JSON and assumptions; do not initialize a migration.
  For solution import, confirm the target solution and source filename first.
- **Migration:** resume the existing workflow and its selected workbooks.
  Record the intended result and scope of each source panel before conversion.
  Let the existing converter produce the candidate. Compare it with that
  inventory, including nested groups, parameters, links and drill-downs.
  Send unresolved query pointers and dependencies to
  `sentinel-xdr-dependency-helper` for the existing `workbook-dependency-plan`
  and `workbook-review` process. Never edit legacy `Workbooks` or use native
  import to bypass conversion review.
- **Existing published content:** use the canonical maintenance or
  `workbook-publication-plan` route, not a fresh native import.

## Design the notebook

Start with a useful summary, then detail. Name each panel, label units and
time window, and distinguish no matching data from missing permissions.
Use bounded, read-only Advanced Hunting queries with explicit projections
or aggregation. Avoid tenant IDs, hard-coded workspace IDs and private data.
Keep a stable name for each item and preserve parameter references.

For a native starter use [daily endpoint events](examples/endpoint-events.json).
It counts events, not devices. For a larger layout see the `Notebook/1.0`
content in [EndpointActivity.bicep](https://github.com/Azure-Sentinel/defender-xdr-cicd-samples/blob/main/Workbooks/EndpointActivity.bicep).
Do not import Bicep as notebook JSON.

Classify **each query**, including parameter queries, by its actual inputs:

| Inputs | Behavior |
| --- | --- |
| Defender only | Use `queryType: "advancedHunting"` and plain KQL. No workspace picker or binding. |
| Sentinel workspace data | Review the source first. The current selector pilot supports direct `AzureActivity` panels only, plus the specific exception below. |
| Both in one query | Review the entire query as workspace-dependent. Split only if the result remains equivalent. |
| Unknown table, function or provider | Report the exact item and missing dependency; do not guess or remove it. |

For mixed notebooks keep independent Defender panels available without
Sentinel. For a workspace-only notebook explain the prerequisite up front.

### Workspace-dependent panels

Check that the target renderer **and** toolchain support the picker and
preserve its binding. This is a renderer example, not a guarantee of native
import or package support. Use `sentinel-xdr-dependency-helper` for the
hash-bound `workspaceScope` decision or native draft command. The only mixed
query exception is the exact reviewed, default-off cloud posture drift panel.
Keep the AzureActivity connector and underlying workload evidence. For a
workspace-only draft use the two items below; for a mixed layout keep the
native starter's query unchanged and add the dependent panel separately.
Place this item before its consumers:

```json
{
  "type": 9,
  "name": "Workspace selector",
  "content": {
    "version": "KqlParameterItem/1.0",
    "parameters": [{
      "version": "KqlParameterItem/1.0", "id": "workspace",
      "name": "Workspace", "type": 5, "isGlobal": true,
      "isRequired": false, "queryType": "connectedWorkspaces", "query": "{}"
    }]
  }
}
```

Use a serialized settings string in the dependent query item's `content`:

```json
{
  "version": "KqlItem/1.0",
  "queryType": "advancedHunting",
  "query": "{\"__advancedHuntingSettings\":true,\"query\":\"AzureActivity | where TimeGenerated > ago(1d) | summarize Events=count()\",\"selectedWorkspaceIds\":[\"{Workspace}\"]}"
}
```

Set `conditionalVisibility` on the dependent item or enclosing group to
`{"parameterName":"Workspace","comparison":"isNotEqualTo","value":""}`.
Use `isEqualTo` with the same empty value for a sibling prompt to select a
workspace. Preserve existing tab and toggle conditions by nesting the group.
Visibility is not access control. Do not silently fall back to another scope.
If a stage rejects the provider, drops the wrapper or loses the connector
dependency, stop that candidate and report the incompatibility. Never strip
the picker or claim that a passing KQL check proves correct routing.

## Native solution handoff

For an approved new local source, save UTF-8 Notebook JSON under
`Workbook Sources/Native/<name>.json` inside the solution, not in the
deployment selection. From the repository root with Python 3.11 or 3.12,
set `$Solution` to the confirmed solution directory and `$Source` to the
solution-relative path (for example `Workbook Sources/Native/endpoint-events.json`).

```powershell
$env:PYTHONPATH = (Resolve-Path 'Tools\SentinelToXDRMigration').Path
python -m sentinel_xdr_migration.cli native-workbook-plan --solution $Solution --source $Source
```

Present the complete plan: hashes, workloads, connectors, each query pointer,
tables and blockers. Stop on blockers. Do not invent decisions or evidence.
After explicit review, follow the toolkit README's `native-workbook-review`
instructions with a complete current plan. Any source change requires a new
plan. Only with approval to write the candidate and update the solution
selection, run `native-workbook-import`, then `native-workbook-validate`.
Keep the source separate from the generated `XDR Workbooks` candidate.

## Return evidence

Report draft path, panel-to-source inventory, unresolved dependencies,
local checks and next approval separately. For migration, return these to
the calling workflow; do not start a second run. Keep qualification and
publishing separate. With exact approval, verify the installed content via
read-back and UI: switch A to B and back, refresh, confirm distinct scoped
results and unchanged native panels. Test zero connected workspaces and
denied access separately. Clearing a picker that defaults to primary is
not a zero-workspace test. Record untested cases explicitly.
