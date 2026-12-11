---
name: sentinel-xdr-rule-converter
description: Convert Microsoft Sentinel analytic rules into Defender XDR Custom Detection YAML or author standalone native XDR Custom Detections under the solution's XDR Detections folder.
---

# Convert or Author XDR Detection YAML

Run the CLI from the repository root:

```powershell
python -m sentinel_xdr_migration.cli <command>
```

If the package is not installed, first run:

```powershell
python -m pip install -e Tools\SentinelToXDRMigration
```

## Provenance modes: Sentinel-derived vs. Native XDR Custom Detections

`Solutions/<Solution>/XDR Detections/*.yaml` supports two first-class authoring modes evaluated per file:

1. **Sentinel-derived detections (batch-migrated from `Analytic Rules/*.yaml`)**:
   - Populated by `sentinel-xdr-migration convert`.
   - Must include both `contentProvenance.source` (including `id`, `path`, `version`, and `querySha256`) and `contentProvenance.conversion`, plus `requiredWorkloads` and `requiredDataConnectors`.
   - Enforces `MIG-V01` (source Analytic Rule lookup and `querySha256` drift check) and AR↔CD parity checks.
2. **Native / directly authored XDR Custom Detections (standalone)**:
   - Authored directly under `Solutions/<Solution>/XDR Detections/*.yaml` and registered in `Solutions/<Solution>/Data/Solution_*.json` under `"XDR Detections"` without a source Sentinel `Analytic Rules/` YAML.
   - Use `properties.id: xdr-<uuid>` with a newly generated lowercase/canonical GUID (matching `^xdr-[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$`).
   - Omit `contentProvenance.source` (and `querySha256`) and `contentProvenance.conversion` (`source` and `conversion` must be provided together only for Sentinel-derived detections).
   - Only `contentProvenance.requiredWorkloads` and `contentProvenance.requiredDataConnectors` are required (with `dependencyReviewRequired: false` allowed once dependencies are reviewed and populated).
   - Per-file validation skips `MIG-V01` and AR↔CD parity and runs target structural validation, KQL validation (without Sentinel workspace parser aliases), runtime validation (when live), dependency validation, and V3.1 packaging checks.

## Offline ISV `authoring` route (`arm-ttk`)

Partners and authors creating or updating native XDR Custom Detections without live tenant, MCP, or Graph credentials can use the explicit offline ISV `authoring` workflow profile:

```powershell
sentinel-xdr-migration workflow-init --solution "<solution-path>" --workflow-profile authoring
sentinel-xdr-migration validate --solution "<solution-path>"
sentinel-xdr-migration package-v3-1 --solution "<solution-path>" --version-bump none
```

This offline `authoring` route runs target structural and KQL validation, V3.1 packaging (`createSolutionV3_1.ps1`), and `arm-ttk` template validation without requiring live tenant, MCP, or Graph authentication.

## Inputs

- The path to one solution folder under `Solutions/`.
- Optional table, function, and column mappings (for Sentinel-derived rule conversion).

## Workflow

1. Run `sentinel-xdr-migration doctor`.
2. If `firstRun` is true, run
   `sentinel-xdr-migration setup --non-interactive`. Continue offline when
   authentication is unavailable.
3. Run:

   ```powershell
   sentinel-xdr-migration inspect --solution "<solution-path>"
   ```

4. Review the analytic-rule count and source paths.
5. If deterministic rewrites are needed, create
   `Solutions/<solution>/Logs/sentinel-xdr-migration/<run-id>/migration-config.yaml`.
6. Run:

   ```powershell
   sentinel-xdr-migration convert --solution "<solution-path>"
   ```

7. Do not overwrite conflicting generated files without explicit approval.
   For maintenance, finalize approved source edits and patch versions before
   freezing a full-inventory run. Complete deterministic conversion before
   collecting review decisions against the emitted `reviewScope`; a source
   version/metadata edit changes `sourceDocumentSha256` even with unchanged KQL.
   Do not hand-edit hashes or apply a second version bump after review.
   An approved workbook-maintenance run preserves selected public workbooks
   without reconverting them during this detection conversion.
8. Report:
   - converted count;
   - needs-review count;
   - conflicts;
   - every warning and error;
   - the generated
     `Solutions/<solution>/Logs/sentinel-xdr-migration/<run-id>/transformation-report.html`
     path.

## Best-effort entity mapping

Do not stop a batch or ask for a per-rule decision solely because a Sentinel
entity identifier has no exact Defender XDR mapping. Select the best supported
mapping from the source identifiers and columns actually emitted by the query,
preserve the original value as an alert `customDetails` output-column binding,
and mark the assumption for human review in conversion provenance. For example,
an available `Host.FullName` may be provisionally mapped to the supported
`hosts.nameColumn`; keep the original output column in custom details and
explicitly state that this is an assumption, not proven host identity or parity.
Prefer a directly supported matching identifier when present; never invent a
projected column, unsupported Graph field, or data transformation.

Best-effort entity review is nonblocking for conversion, structural validation,
and read-only runtime query/schema tests, so large batches can continue without
per-rule pauses. It remains visibly pending and hash-bound to the source and
converted query. It is not an acceptance or review decision and does not clear
other findings. Missing/projected-away values, conflicting bindings, custom
detail limits, malformed content, or other technical/KQL failures retain their
normal errors and gates. Do not package or deploy content with unresolved
review flags; query execution and preserved custom details do not prove entity
correlation or alert parity.

The converter must not modify `Package/mainTemplate.json`, and must not modify `Analytic Rules` except to bump the top-level patch `version` when an already-tracked Analytic Rule has been modified and `--overwrite` is used.
Generated detections must remain disabled.
`XDR Detections` must contain detection YAML only.

New detections receive an independent top-level `version` (defaulting to the solution's release version in `[3.1.0, 4.0.0)` or `3.1.0`); source
Sentinel versions are preserved in `contentProvenance.source.version`.
The XDR release must be a `major.minor.patch` string in `[3.1.0, 4.0.0)`.
When reconverting with `--overwrite`, unmodified detections preserve their existing `version`, while modified Analytic Rules and modified Custom Detections automatically bump their patch version (`X.Y.Z` -> `X.Y.(Z+1)`). Invalid versions or mismatched source identities
are conflicts and must not be silently reset. Older YAML without its own version
fails validation/packaging; after reviewing manual edits and obtaining overwrite
approval, reconvert with `--overwrite` to initialize `3.1.0`, or explicitly author
the independent XDR version. Do not change schema/API versions to satisfy the XDR release bounds.
