# Kusto Uploader

**Script:** `upload_to_kusto.py`

## Overview

Uploads CSV files to Azure Data Explorer (Kusto) clusters. Analyzer imports require compatible existing targets and stage the entire snapshot before replacing data. **Custom CSV mode drops and recreates tables** and refuses analyzer target names.

Two modes of operation:
- **Custom CSV Upload**: Upload any CSV file(s) specified on the command line
- **Solution Analyzer Integration**: Download and upload Solution Analyzer CSVs directly from the public Azure-Sentinel GitHub repository

The script automatically detects CSV schema (column names) and creates tables with matching structure. All columns are created as `string` type.

## Prerequisites

- Python 3.10 or higher for the current dependencies
- **Azure CLI** with an existing session for live Azure CLI authentication only
- Required Python packages:

```bash
pip install azure-kusto-data azure-kusto-ingest azure-identity requests
```

The `requests` package is only required for GitHub downloads. The offline tests use the SDK's ingestion properties and an in-memory ADX fixture; they do not authenticate, download, or change any service.

From `Tools/Solutions Analyzer`, run:

```bash
python -B -m unittest test_upload_to_kusto
```

To validate a real snapshot without network access, extract the 15 files below from one output commit into `snapshot`, then run:

```bash
python -B upload_to_kusto.py -c https://offline.test -d test --solution-analyzer --source-dir snapshot --dry-run
```

## Running the Script

From the `Tools/Solutions Analyzer` directory:

```bash
# Upload specific CSV files
python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase data.csv

# Upload multiple CSV files with a table name prefix
python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase --prefix mydata file1.csv file2.csv

# Upload Solution Analyzer data from GitHub
python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase --solution-analyzer

# Upload Solution Analyzer data from a specific output branch raw URL
python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase --solution-analyzer --raw-base-url https://raw.githubusercontent.com/<org>/<repo>/<branch>/Tools/Solutions%20Analyzer

# Upload Solution Analyzer data from a local folder
python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase --solution-analyzer --source-dir ./

# Use managed identity authentication (recommended for Azure Function)
python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase --solution-analyzer --auth-mode managed-identity

# Dry run to see what would be uploaded
python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase --dry-run data.csv
```

## Command Line Options

| Option | Default | Description |
|--------|---------|-------------|
| `-c`, `--cluster` | *(required)* | Kusto cluster URL (e.g., `https://mycluster.region.kusto.windows.net`) |
| `-d`, `--database` | *(required)* | Kusto database name |
| `csv_files` | | One or more CSV files to upload (positional arguments) |
| `--solution-analyzer` | `False` | Download and upload Solution Analyzer CSVs from the public Azure-Sentinel GitHub repo |
| `--raw-base-url` | `https://raw.githubusercontent.com/Azure/Azure-Sentinel/solution_analyzer_output/Tools/Solutions%20Analyzer` | GitHub raw analyzer directory. Branches resolve once to a commit before downloading; a full commit SHA can be supplied directly. |
| `--source-dir` | *(none)* | Source directory for Solution Analyzer CSVs (local folder instead of GitHub download). Requires `--solution-analyzer`. |
| `--prefix` | *(empty)* | Prefix for generated table names (custom CSV mode only) |
| `--auth-mode` | `azure-cli` | Kusto authentication mode: `azure-cli` or `managed-identity` |
| `--managed-identity-client-id` | *(none)* | User-assigned managed identity client ID (used with `--auth-mode managed-identity`) |
| `--dry-run` | `False` | Validate analyzer inputs without ADX access. Use `--source-dir` to avoid network access. |
| `--schema-plan` | *(none)* | Local analyzer dry run only. Read a reviewed JSON inventory and print proposed additive commands; never executes them. |

> **Note:** You must provide either CSV files or the `--solution-analyzer` flag, but not both.

## Table Naming

### Custom CSV Mode

Table names are derived from the CSV filename:
- Non-alphanumeric characters are replaced with underscores
- Consecutive and leading/trailing underscores are removed
- Names are lowercased

Examples:
- `my-data-file.csv` → `my_data_file`
- With `--prefix myproject`: `my-data-file.csv` → `myproject_my_data_file`

### Solution Analyzer Mode

When using `--solution-analyzer`, files are downloaded from the Azure-Sentinel GitHub repository and uploaded with predefined table names:

| Source File | Kusto Table |
|-------------|-------------|
| `tables_reference.csv` | `solution_analyzer_table_reference_lookup` |
| `connectors.csv` | `solution_analyzer_connectors_lookup` |
| `tables.csv` | `solution_analyzer_tables_lookup` |
| `solutions.csv` | `solution_analyzer_solutions_lookup` |
| `content_items.csv` | `solution_analyzer_content_items_lookup` |
| `solutions_connectors_tables_mapping_simplified.csv` | `solution_analyzer_mapping` |
| `solutions_connectors_tables_mapping.csv` | `solution_analyzer_full_mapping` |
| `content_tables_mapping.csv` | `solution_analyzer_content_tables_mapping` |
| `content_dependencies.csv` | `solution_analyzer_content_dependencies` |
| `artifact_doc_links.csv` | `solution_analyzer_artifact_doc_links` |
| `playbook_connectors.csv` | `solution_analyzer_playbook_connectors` |
| `parsers.csv` | `solution_analyzer_parsers_lookup` |
| `asim_parsers.csv` | `solution_analyzer_asim_parsers_lookup` |
| `solution_dependencies.csv` | `solution_analyzer_solution_dependencies` |
| `table_schemas.csv` | `solution_analyzer_table_schemas` |

### One-time migration and recovery

1. Verify the complete source snapshot and any shared consumers first. Review positional references, `project *`, joins and mapping consumers. Pause competing writers and coordinate readers: replacement is per table, **not** atomic across tables. Obtain approved, restorable prior data and a schema, mappings, policies, metadata and row-count inventory before cutover. Stages contain **new**, not backup, data.
2. Supply a JSON object with exactly the 15 table names above. Values are ordered arrays of `[columnName, "string"]` pairs; only the dependency table may be `null`, and only after confirmed absence. Missing inventory, denied reads or partial results are not evidence of absence.

   ```bash
   python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase --solution-analyzer --source-dir snapshot --dry-run --schema-plan inventory.json
   ```

3. The preview accepts only the 29-column legacy content prefix or the exact 51-column schema, the absent or exact 15-column dependency table, and 13 unchanged schemas. Review the proposed `.alter-merge` (append 22 strings), new versioned content CSV mapping and new table and mapping separately. Preserve the original mapping. Check for name conflicts, verify all ordinal mappings, and obtain explicit approval through the owning deployment process. A schema-only rerun does not detect missing mappings. Never replay a partial rollout blindly.
4. Read back column order, types, mapping definitions, policies, existing counts and consumer behavior before enabling refresh. A managed dashboard must use its approved publisher, not the standalone CLI. Reject incomplete or mixed runs even if counts match.
5. If staging fails, do not touch live data. After an uncertain or partial replacement, stop readers/writers, reconcile the in-flight table and verified list against live evidence, and retain stages. Restore affected data through the approved recovery path using the verified backup in current column order (pad legacy rows with empty strings); leave additive schema and existing mappings intact. Recheck counts, samples, policies, mappings and consumers before resuming. Clean up only exact run stages after verification.

### Supervised operator interface

Only the owning deployment process supplies its approved, noninteractive native ADX client. Use the exact HTTPS cluster URL (no trailing slash), database and immutable snapshot files. No CLI option or weekly path invokes the migration.

- `files = inspect_snapshot(directory)` takes a `Path` to the verified commit's CSV blobs. `inspect_migration(client, cluster, database, files)` returns a private proposal including `commands` and `plan_sha256`. It requires the complete initial state, binds the plan to the target, input hashes, schemas, physical IDs, extent IDs, counts, policies and mappings, and refuses mixed releases. The configured SDK endpoints and server identity must agree.
- After separate review, `apply_migration(client, cluster, database, files, approval, journal_path)` requires the same `cluster`, `database`, `plan_sha256`, a dated `backup_reference` and `backup_utc` (`YYYY-MM-DDTHH:MM:SSZ`), and explicit true assertions `user_authorized`, `dashboard_compatible`, `exclusive_window`, `backup_verified`, `absence_confirmed`. Those assertions record real approvals, not grants. Do not generate approval from the plan or from service permissions.
- Use a new private journal path. The operator checks the initial digest and records each of the four individual operations before dispatch and after readback. Any failure, evidence drift (including automatic extent merging), partial result or uncertain outcome stops the sequence. Reconcile the actual state against the backup and journal; there is no automatic resume or rollback.
- The return value is a `contract_sha256` for the fully migrated targets, excluding row counts. Compare it with independent post-migration `preflight`, `verify_content_mappings` and `contract_digest` readback and verify consumers before releasing weekly data refresh. Subsequent contract changes require renewed review.

## Authentication

The script supports two authentication modes:

- **`azure-cli`** (default): Uses Azure CLI token (`az account get-access-token`)
- **`managed-identity`**: Uses Azure Managed Identity (recommended for Azure Function)

### Azure CLI mode

Make sure you are logged in:

```bash
az login
az account show  # Verify your account
```

The token is obtained by running `az account get-access-token` with a 60-second timeout. If the Azure CLI is not found on the PATH, the script checks common Windows installation locations.

### Managed identity mode

When running in Azure (Function App, VM, etc.), use:

```bash
python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase --solution-analyzer --auth-mode managed-identity
```

For user-assigned managed identity:

```bash
python upload_to_kusto.py -c https://mycluster.kusto.windows.net -d MyDatabase --solution-analyzer --auth-mode managed-identity --managed-identity-client-id <client-id>
```

## Upload Process

In analyzer mode the script validates all files, strict record widths, nonempty data, unique headers, exact content headers and dependency owners. It compares ordered string schemas against ADX and captures policies and mappings. It queues header-skipping CSV ingestion into unique stages, waits up to 12 minutes for row counts, checks schemas, representative values and ingestion failures, then rechecks targets. Only then does it replace data, verify counts and samples, compare contracts and remove stages. A failure returns a nonzero exit code. Queue acceptance is not success.

For each **custom** CSV file, the script:

1. Reads CSV headers to determine the schema
2. Drops the existing table if it exists
3. Creates a new table with all `string` columns matching the CSV headers
4. Creates a CSV ingestion mapping for the table
5. Uploads the data using Kusto queued ingestion

> **Note:** Queued ingestion may take a few minutes to complete after the script finishes. You can check ingestion status with `.show ingestion failures` in Kusto.

## Example KQL Queries

After uploading Solution Analyzer data, try these queries:

```kql
// Find all connectors for a solution
solution_analyzer_mapping
| where solution_name == "Microsoft 365"
| distinct connector_id, connector_title

// Get connectors by collection method
solution_analyzer_connectors_lookup
| where collection_method == "AMA"
| project connector_id, connector_title

// Find tables and their categories
solution_analyzer_table_reference_lookup
| where isnotempty(category)
| project table_name, category, basic_logs_eligible

// Content items by type
solution_analyzer_content_items_lookup
| summarize count() by content_type
| order by count_ desc
```
