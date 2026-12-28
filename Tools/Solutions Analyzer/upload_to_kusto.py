#!/usr/bin/env python3
"""
Upload CSV files to Azure Data Explorer (Kusto) cluster.

Solution Analyzer refreshes use verified staging tables and preserve live schemas.
Custom CSV uploads drop and recreate non-analyzer tables.

Can upload:
- Any CSV files specified on the command line
- Solution Analyzer CSV files from the public Azure-Sentinel GitHub repository (--solution-analyzer flag)

Usage:
    # Upload specific CSV files
    python upload_to_kusto.py --cluster <url> --database <db> file1.csv file2.csv
    
    # Upload Solution Analyzer data from GitHub
    python upload_to_kusto.py --cluster <url> --database <db> --solution-analyzer
    
Example:
    python upload_to_kusto.py -c "https://mycluster.westus.kusto.windows.net" -d "MyDb" data.csv
    python upload_to_kusto.py -c "https://mycluster.westus.kusto.windows.net" -d "MyDb" --solution-analyzer

Prerequisites:
    pip install azure-kusto-data azure-kusto-ingest azure-identity pandas requests
"""

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Tuple

try:
    from azure.kusto.data import KustoClient, KustoConnectionStringBuilder, DataFormat
    from azure.kusto.data.exceptions import KustoServiceError
    from azure.kusto.ingest import (
        QueuedIngestClient,
        IngestionProperties,
    )
except ImportError as e:
    print(f"Error: Missing required package: {e}")
    print("Install required packages with: pip install azure-kusto-data azure-kusto-ingest azure-identity")
    sys.exit(1)

try:
    import requests
except ImportError:
    print("Warning: 'requests' package not installed. --solution-analyzer feature will not work.")
    print("Install with: pip install requests")
    requests = None


# Default GitHub raw URL base for Solution Analyzer CSVs
DEFAULT_GITHUB_RAW_BASE = "https://raw.githubusercontent.com/Azure/Azure-Sentinel/solution_analyzer_output/Tools/Solutions%20Analyzer"

# Solution Analyzer CSV files and their default Kusto table names
SOLUTION_ANALYZER_FILES: List[Tuple[str, str]] = [
    ("tables_reference.csv", "solution_analyzer_table_reference_lookup"),
    ("connectors.csv", "solution_analyzer_connectors_lookup"),
    ("tables.csv", "solution_analyzer_tables_lookup"),
    ("solutions.csv", "solution_analyzer_solutions_lookup"),
    ("content_items.csv", "solution_analyzer_content_items_lookup"),
    ("solutions_connectors_tables_mapping_simplified.csv", "solution_analyzer_mapping"),
    ("solutions_connectors_tables_mapping.csv", "solution_analyzer_full_mapping"),
    ("content_tables_mapping.csv", "solution_analyzer_content_tables_mapping"),
    ("content_dependencies.csv", "solution_analyzer_content_dependencies"),
    ("artifact_doc_links.csv", "solution_analyzer_artifact_doc_links"),
    ("playbook_connectors.csv", "solution_analyzer_playbook_connectors"),
    ("parsers.csv", "solution_analyzer_parsers_lookup"),
    ("asim_parsers.csv", "solution_analyzer_asim_parsers_lookup"),
    ("solution_dependencies.csv", "solution_analyzer_solution_dependencies"),
    ("table_schemas.csv", "solution_analyzer_table_schemas"),
]

ITEMS = "content_items.csv"
EDGES = "content_dependencies.csv"
CONTENT_HEADERS = {
    ITEMS: (
        "content_id content_name content_type content_description content_file content_readme_file "
        "content_github_url content_severity content_status content_kind content_tactics content_techniques "
        "content_required_connectors content_query_status content_event_vendor content_event_product "
        "content_filter_fields associated_connectors associated_solutions content_source metadata_source_kind "
        "metadata_author metadata_support_tier metadata_categories not_in_solution_json solution_name "
        "solution_folder solution_github_url is_published content_version content_instance_id content_schema_version "
        "resource_type api_version deployment_scope query_surface content_query_count content_relative_path "
        "provenance_kind source_content_id source_content_type source_content_path repository_state "
        "manifest_selection_state package_state package_content_version catalog_state catalog_evidence "
        "legacy_workbook_metadata alternative_content_sources content_description_source"
    ).split(),
    EDGES: (
        "solution_name solution_folder solution_github_url content_type content_id content_name content_file "
        "dependency_type dependency_id dependency_parent dependency_data_types dependency_evidence "
        "dependency_required source_location is_published"
    ).split(),
}


def inspect_csv(path: Path, *, allow_empty=False) -> dict:
    """Validate every logical record before submitting any part of a snapshot."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        columns = next(reader, [])
        if (not columns or len(set(columns)) != len(columns)
                or any(not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", col) for col in columns)):
            raise ValueError(f"{path.name}: invalid or duplicate column")
        if path.name in CONTENT_HEADERS and columns != CONTENT_HEADERS[path.name]:
            raise ValueError(f"{path.name}: unexpected ordered header")
        rows = 0
        for rows, row in enumerate(reader, 1):
            if len(row) != len(columns) or not any(row) or any("\0" in field for field in row):
                raise ValueError(f"{path.name}: invalid record {rows} (line {reader.line_num})")
        if not rows and not allow_empty:
            raise ValueError(f"{path.name}: no data rows")

        stream.seek(0)
        samples = []
        for index, row in enumerate(csv.reader(stream, strict=True)):
            if index and index in (1, rows // 2 + 1, rows):
                fields = [(col, value) for col, value in zip(columns, row)
                          if value and len(value) <= 180 and "\r" not in value and "\n" not in value]
                if not fields:
                    raise ValueError(f"{path.name}: no usable sample fields at record {index}")
                samples.append(dict(fields[:4] + fields[-2:]))
    return {"path": path, "columns": columns, "rows": rows, "samples": samples,
            "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def inspect_snapshot(directory: Path) -> dict:
    pairs = dict(SOLUTION_ANALYZER_FILES)
    if (len(SOLUTION_ANALYZER_FILES) != 15 or len(pairs) != 15 or len(set(pairs.values())) != 15
            or pairs.get(ITEMS) != "solution_analyzer_content_items_lookup"
            or pairs.get(EDGES) != "solution_analyzer_content_dependencies"):
        raise ValueError("Expected 15 unique analyzer file/table pairs")
    files = {table: inspect_csv(directory / name) for name, table in pairs.items()}
    owner_fields = CONTENT_HEADERS[EDGES][:7] + ["is_published"]

    def owners(name):
        with (directory / name).open(encoding="utf-8-sig", newline="") as stream:
            for row in csv.DictReader(stream, strict=True):
                yield tuple(row[field] for field in owner_fields)

    items = set(owners(ITEMS))
    if any(owner not in items for owner in owners(EDGES)):
        raise ValueError("content_dependencies.csv: edge without a matching content item")
    return files


def column_defs(columns):
    return ", ".join(f"['{name}']:string" for name in columns)


def mapping_command(table, columns, suffix="csv_mapping"):
    mapping = [{"Column": name, "DataType": "string", "Properties": {"Ordinal": str(i)}}
               for i, name in enumerate(columns)]
    return (f".create table {table} ingestion csv mapping '{table}_{suffix}' "
            f"'{json.dumps(mapping, separators=(',', ':'))}'")


def migration_plan(files, schemas):
    """Compile additive DDL. A null schema denotes independently confirmed table absence."""
    pairs = dict(SOLUTION_ANALYZER_FILES)
    if set(schemas) != set(files) or set(files) != set(pairs.values()):
        raise ValueError("Require explicit inventory for all 15 targets")
    commands = []
    for name, table in pairs.items():
        columns = files[table]["columns"]
        if name in CONTENT_HEADERS and columns != CONTENT_HEADERS[name]:
            raise ValueError(f"{name}: unexpected ordered header")
        expected = [[col, "string"] for col in columns]
        if schemas[table] == expected:
            continue
        if name == ITEMS and schemas[table] == expected[:29]:
            commands.append(f".alter-merge table {table} ({column_defs(columns[29:])})")
            commands.append(mapping_command(table, columns, "csv_v2"))
        elif name == EDGES and schemas[table] is None:
            commands.append(f".create table {table} ({column_defs(columns)})")
            commands.append(mapping_command(table, columns))
        else:
            raise ValueError(f"{table}: unsupported schema drift")
    return commands


def result_rows(response):
    if response.get_exceptions() or len(response.primary_results) != 1:
        raise RuntimeError("Incomplete ADX response")
    result = response.primary_results[0]
    names = [col.column_name for col in result.columns]
    return [dict(zip(names, row)) for row in result]


def check_schema(client, database, table, columns):
    schema = result_rows(client.execute_query(database, f"{table} | getschema"))
    if [(row["ColumnName"], row["ColumnType"]) for row in schema] != [(c, "string") for c in columns]:
        raise RuntimeError(f"{table}: incompatible schema; no automatic migration")


def live_contract(client, database, table, columns):
    check_schema(client, database, table, columns)
    details, = result_rows(client.execute_mgmt(database, f".show table {table} details"))
    mappings = result_rows(client.execute_mgmt(database, f".show table {table} ingestion mappings"))
    keys = ("Folder", "DocString", "RetentionPolicy", "CachingPolicy", "ShardingPolicy",
            "MergePolicy", "StreamingIngestionPolicy", "IngestionBatchingPolicy", "RowOrderPolicy")
    metadata = {key: details[key] for key in keys}
    metadata["TableId"] = str(details.get("TableId") or details.get("TableID") or "")
    if not metadata["TableId"]:
        raise RuntimeError(f"{table}: missing physical table ID")
    return (metadata,
            sorted(json.dumps(row, sort_keys=True, default=str) for row in mappings))


def contract_digest(cluster, database, files, before):
    """Bind a release to the exact ordered headers, policies and mappings, not changing row counts."""
    contracts = {table: [info["columns"], before[table][0]] for table, info in files.items()}
    payload = json.dumps([cluster, database, contracts], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def verify_csv_mapping(contract, name, columns):
    mappings = [json.loads(raw) for raw in contract[1]]
    matches = [row for row in mappings if row["Name"] == name and row["Kind"].lower() == "csv"]
    if len(matches) != 1:
        raise RuntimeError(f"{name}: expected one CSV mapping")
    entries = matches[0]["Mapping"]
    if isinstance(entries, str):
        entries = json.loads(entries)
    if len(entries) != len(columns):
        raise RuntimeError(f"{name}: mapping width mismatch")
    for index, (entry, column) in enumerate(zip(entries, columns)):
        props = entry.get("Properties") or entry
        if (entry.get("Column", entry.get("Name")) != column
                or str(props.get("Ordinal")) != str(index)
                or entry.get("DataType") != "string"
                or props.get("ConstValue") is not None or props.get("Transform")):
            raise RuntimeError(f"{name}: mapping mismatch at ordinal {index}")
    return matches[0]


def verify_content_mappings(before):
    targets = dict(SOLUTION_ANALYZER_FILES)
    for name, suffix in ((ITEMS, "csv_v2"), (EDGES, "csv_mapping")):
        table = targets[name]
        verify_csv_mapping(before[table][0], f"{table}_{suffix}", CONTENT_HEADERS[name])


def row_count(client, database, table):
    row, = result_rows(client.execute_query(database, f"{table} | count"))
    return int(row["Count"])


def preflight(client, database, files):
    return {table: (live_contract(client, database, table, info["columns"]),
                    row_count(client, database, table)) for table, info in files.items()}


def _migration_inventory(client, cluster, database, files):
    # The SDK has no public endpoint accessor. Fail closed on a cached client or an SDK layout change.
    if (not re.fullmatch(r"https://[a-z0-9.-]+", cluster)
            or getattr(client, "_mgmt_endpoint", None) != cluster + "/v1/rest/mgmt"
            or getattr(client, "_query_endpoint", None) != cluster + "/v2/rest/query"):
        raise RuntimeError("Cannot verify injected operator client endpoints")
    location, = result_rows(client.execute_query(
        database, "print Endpoint=current_cluster_endpoint(), Db=current_database()"))
    if cluster != "https://" + location["Endpoint"].lower() or database != location["Db"]:
        raise RuntimeError("Injected operator client is not on the reviewed cluster/database")
    targets = dict(SOLUTION_ANALYZER_FILES)
    if set(files) != set(targets.values()) or len(files) != 15:
        raise ValueError("Migration requires the exact analyzer target set")
    for name, table in targets.items():
        info = files[table]
        if info["path"].name != name or hashlib.sha256(info["path"].read_bytes()).hexdigest() != info["sha256"]:
            raise RuntimeError(f"{name}: snapshot changed after validation")
    names = ", ".join(f"'{table}'" for table in sorted(files))
    rows = result_rows(client.execute_mgmt(
        database, f".show tables | where TableName in ({names}) | project TableName"))
    present = {row["TableName"] for row in rows}
    if len(present) != len(rows) or present not in (set(files), set(files) - {targets[EDGES]}):
        raise RuntimeError("Incomplete or unexpected analyzer table inventory")
    schemas, before = {}, {}
    for table, info in files.items():
        if table not in present:
            schemas[table] = None
            continue
        columns = info["columns"]
        if table == targets[ITEMS]:
            actual = result_rows(client.execute_query(database, f"{table} | getschema"))
            if len(actual) == 29:
                columns = columns[:29]
        before[table] = (live_contract(client, database, table, columns), row_count(client, database, table))
        schemas[table] = [[col, "string"] for col in columns]
    extents = result_rows(client.execute_mgmt(
        database, f".show tables ({', '.join(sorted(present))}) extents | project TableName, ExtentId, RowCount"))
    shards = sorted((r["TableName"], str(r["ExtentId"]), int(r["RowCount"])) for r in extents)
    for table, (_, count) in before.items():
        if sum(rows for name, _, rows in shards if name == table) != count:
            raise RuntimeError(f"{table}: extent inventory does not reconcile with row count")
    return schemas, before, shards


def inspect_migration(client, cluster, database, files):
    """Read through the operator's client; bind the proposal to this exact baseline and snapshot."""
    schemas, before, shards = _migration_inventory(client, cluster, database, files)
    commands = migration_plan(files, schemas)
    if len(commands) != 4:
        raise RuntimeError("Not the initial 29-column/absent-table state; reconcile rather than replay")
    items = dict(SOLUTION_ANALYZER_FILES)[ITEMS]
    if any(json.loads(raw)["Name"] == f"{items}_csv_v2" for raw in before[items][0][1]):
        raise RuntimeError("Versioned mapping already exists; reconcile before migration")
    blobs = {table: info["sha256"] for table, info in files.items()}
    payload = json.dumps([cluster, database, schemas, before, shards, blobs, commands],
                         sort_keys=True, separators=(",", ":"))
    return {"plan_sha256": hashlib.sha256(payload.encode()).hexdigest(),
            "commands": commands, "before": before, "shards": shards}


def apply_migration(client, cluster, database, files, approval, journal_path):
    """Operator-only entry point. No authentication, transport construction or weekly invocation."""
    required = ("user_authorized", "dashboard_compatible", "exclusive_window",
                "backup_verified", "absence_confirmed")
    if (approval.get("cluster") != cluster or approval.get("database") != database
            or not all(approval.get(key) is True for key in required)
            or not isinstance(approval.get("backup_reference"), str) or not approval["backup_reference"].strip()
            or not re.fullmatch("[0-9a-f]{64}", str(approval.get("plan_sha256", "")))):
        raise ValueError("Exact operator approval and verified recovery prerequisites required")
    backup_time = datetime.strptime(approval.get("backup_utc", ""), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    if backup_time > datetime.now(timezone.utc):
        raise ValueError("Invalid backup timestamp")
    targets = dict(SOLUTION_ANALYZER_FILES)
    items, edges = targets[ITEMS], targets[EDGES]
    proposal = inspect_migration(client, cluster, database, files)
    if approval["plan_sha256"] != proposal["plan_sha256"]:
        raise RuntimeError("Reviewed plan no longer matches target state or CSV hashes")
    current = proposal["before"]
    with Path(journal_path).open("x", encoding="utf-8") as journal:
        def record(step, outcome):
            journal.write(json.dumps({"plan_sha256": proposal["plan_sha256"], "step": step,
                                      "outcome": outcome}) + "\n")
            journal.flush()
            os.fsync(journal.fileno())

        for step, command in enumerate(proposal["commands"], 1):
            if step == 1:
                if inspect_migration(client, cluster, database, files)["plan_sha256"] != proposal["plan_sha256"]:
                    raise RuntimeError("Baseline drift before migration")
            elif _migration_inventory(client, cluster, database, files) != (schemas, current, proposal["shards"]):
                raise RuntimeError(f"Target drift before step {step}")
            record(step, "in_flight")
            response = client.execute_mgmt(database, command)
            if response.get_exceptions():
                raise RuntimeError(f"Uncertain migration step {step}; reconcile before continuing")
            schemas, after, shards = _migration_inventory(client, cluster, database, files)
            if shards != proposal["shards"]:
                raise RuntimeError("Physical data changed during additive migration")
            if schemas[items] != [[col, "string"] for col in CONTENT_HEADERS[ITEMS]]:
                raise RuntimeError("Content schema readback failed")
            if (edges in after) != (step >= 3):
                raise RuntimeError("Unexpected dependency table state")
            for table, (contract, count) in after.items():
                if step == 3 and table == edges:
                    if count or contract[1]:
                        raise RuntimeError("New table is not empty or has unexpected mappings")
                    continue
                previous, previous_count = current[table]
                mappings = list(contract[1])
                if (step == 2 and table == items) or (step == 4 and table == edges):
                    suffix = "csv_v2" if table == items else "csv_mapping"
                    added = verify_csv_mapping(contract, f"{table}_{suffix}", files[table]["columns"])
                    mappings.remove(json.dumps(added, sort_keys=True))
                if previous != (contract[0], mappings) or count != previous_count:
                    raise RuntimeError(f"{table}: unexpected metadata, mapping or row-count change")
            current = after
            record(step, "verified")
        verify_content_mappings(current)
        return contract_digest(cluster, database, files, current)


def verify_data(client, database, table, info):
    if row_count(client, database, table) != info["rows"]:
        raise RuntimeError(f"{table}: row count mismatch")
    check_schema(client, database, table, info["columns"])
    for sample in info["samples"]:
        predicates = " and ".join(f"['{col}'] == {json.dumps(value, ensure_ascii=False)}"
                                  for col, value in sample.items())
        if not row_count(client, database, f"{table} | where {predicates}"):
            raise RuntimeError(f"{table}: missing representative record")


def refresh_snapshot(client, ingest, database, files, before, record=print):
    """Stage and verify the whole snapshot. Never retry uncertain writes."""
    run = uuid.uuid4().hex
    stages = {table: f"sa_refresh_{run}_{i:02d}" for i, table in enumerate(files)}
    state = {"run": run, "stages": {}, "verified": [], "in_flight": None}
    for table, info in files.items():
        stage = stages[table]
        state["stages"][table] = stage
        record(state)
        for command in (f".create table {stage} ({column_defs(info['columns'])})",
                        mapping_command(stage, info["columns"])):
            if client.execute_mgmt(database, command).get_exceptions():
                raise RuntimeError(f"{stage}: incomplete stage creation")
        props = IngestionProperties(database=database, table=stage, data_format=DataFormat.CSV,
                                    ingestion_mapping_reference=f"{stage}_csv_mapping",
                                    ignore_first_record=True, flush_immediately=True)
        if hashlib.sha256(info["path"].read_bytes()).hexdigest() != info["sha256"]:
            raise RuntimeError(f"{table}: input changed after validation")
        ingest.ingest_from_file(str(info["path"]), ingestion_properties=props)

    deadline = time.monotonic() + 720
    pending = set(stages)
    while pending:
        for table in list(pending):
            count = row_count(client, database, stages[table])
            if count > files[table]["rows"]:
                raise RuntimeError(f"{table}: excess staged rows")
            if count == files[table]["rows"]:
                pending.remove(table)
        if pending:
            if time.monotonic() >= deadline:
                raise TimeoutError(f"Staging incomplete: {sorted(pending)}")
            time.sleep(5)
    for table, stage in stages.items():
        verify_data(client, database, stage, files[table])
    names = ", ".join(f"'{name}'" for name in stages.values())
    if result_rows(client.execute_mgmt(database, f".show ingestion failures | where Table in ({names})")):
        raise RuntimeError("Staged ingestion failures; retaining stages")
    if preflight(client, database, files) != before:
        raise RuntimeError("Target drift while staging; retaining stages")

    for table, stage in stages.items():
        state["in_flight"] = table
        record(state)
        response = client.execute_mgmt(database, f".set-or-replace {table} <| {stage}")
        if response.get_exceptions():
            raise RuntimeError(f"{table}: uncertain replacement")
        verify_data(client, database, table, files[table])
        state["verified"].append(table)
        state["in_flight"] = None
        record(state)
    for table, info in files.items():
        if live_contract(client, database, table, info["columns"]) != before[table][0]:
            raise RuntimeError(f"{table}: contract changed; retaining stages")

    for stage in stages.values():
        if client.execute_mgmt(database, f".drop table {stage} ifexists").get_exceptions():
            raise RuntimeError(f"{stage}: incomplete cleanup")
    if result_rows(client.execute_mgmt(database, f".show tables | where TableName in ({names})")):
        raise RuntimeError("Stage cleanup incomplete")
    state["stages"] = {}
    record(state)


def get_azure_cli_token(resource: str = "https://kusto.kusto.windows.net") -> str:
    """Get access token from Azure CLI with longer timeout."""
    # Find az executable
    az_path = shutil.which("az")
    if not az_path:
        # Try common Windows locations
        for path in [
            r"C:\Program Files\Microsoft SDKs\Azure\CLI2\wbin\az.cmd",
            r"C:\Program Files (x86)\Microsoft SDKs\Azure\CLI2\wbin\az.cmd",
        ]:
            if Path(path).exists():
                az_path = path
                break
    
    if not az_path:
        raise RuntimeError("Azure CLI not found. Please install it or add it to PATH.")
    
    cmd = [az_path, "account", "get-access-token", "--resource", resource, "--output", "json"]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, shell=True)
        if result.returncode != 0:
            raise RuntimeError(f"Azure CLI error: {result.stderr}")
        token_info = json.loads(result.stdout)
        return token_info["accessToken"]
    except subprocess.TimeoutExpired:
        raise RuntimeError("Azure CLI timed out getting token. Check your VPN connection.")
    except json.JSONDecodeError as e:
        raise RuntimeError("Failed to parse Azure CLI token response") from e
    except Exception as e:
        raise RuntimeError(f"Failed to get Azure CLI token: {e}")


def get_csv_columns_from_file(csv_path: Path) -> List[str]:
    """Read CSV headers from file."""
    with open(csv_path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f)
        return list(reader.fieldnames)


def download_snapshot(raw_base_url, directory):
    """Resolve a GitHub branch once so a moving head cannot mix snapshots."""
    if requests is None:
        raise RuntimeError("GitHub downloads require requests")
    match = re.fullmatch(r"https://raw\.githubusercontent\.com/([^/]+/[^/]+)/(.+?)/Tools/Solutions%20Analyzer",
                         raw_base_url.rstrip("/"))
    if not match:
        raise ValueError("Expected a GitHub raw Solution Analyzer URL")
    repo, ref = match.groups()
    if not re.fullmatch("[0-9a-f]{40}", ref):
        response = requests.get(f"https://api.github.com/repos/{repo}/commits/{ref}", timeout=60)
        response.raise_for_status()
        ref = response.json()["sha"]
        if not re.fullmatch("[0-9a-f]{40}", ref):
            raise ValueError("GitHub did not return a commit SHA")
    print(f"Snapshot commit: {ref}")
    for name, _ in SOLUTION_ANALYZER_FILES:
        url = f"https://raw.githubusercontent.com/{repo}/{ref}/Tools/Solutions%20Analyzer/{name}"
        response = requests.get(url, timeout=60)
        response.raise_for_status()
        (directory / name).write_bytes(response.content)


def drop_table_if_exists(client: KustoClient, database: str, table_name: str) -> bool:
    """Drop table if it exists."""
    try:
        drop_cmd = f".drop table ['{table_name}'] ifexists"
        client.execute_mgmt(database, drop_cmd)
        return True
    except KustoServiceError as e:
        print(f"  Warning: Could not drop table {table_name}: {e}")
        return False


def create_table_and_mapping(client: KustoClient, database: str, table_name: str, columns: List[str]) -> bool:
    """Create table with schema and CSV mapping."""
    try:
        # Create table with all string columns
        column_defs = ", ".join([f"['{col}']: string" for col in columns])
        create_cmd = f".create table ['{table_name}'] ({column_defs})"
        client.execute_mgmt(database, create_cmd)
        
        # Create CSV mapping
        mapping_name = f"{table_name}_csv_mapping"
        mappings = []
        for idx, col in enumerate(columns):
            mappings.append(f'{{"Name": "{col}", "DataType": "string", "Ordinal": {idx}}}')
        mapping_json = "[" + ", ".join(mappings) + "]"
        mapping_cmd = f".create table ['{table_name}'] ingestion csv mapping '{mapping_name}' '{mapping_json}'"
        client.execute_mgmt(database, mapping_cmd)
        
        return True
    except KustoServiceError as e:
        print(f"  Error creating table/mapping: {e}")
        return False


def upload_csv_to_kusto(
    mgmt_client: KustoClient,
    ingest_client: QueuedIngestClient,
    database: str,
    csv_path: Path,
    table_name: str
) -> bool:
    """Upload a CSV file to Kusto using queued ingestion."""
    print(f"\nProcessing: {csv_path.name} -> {table_name}")
    
    if not csv_path.exists():
        print(f"  Error: CSV file not found: {csv_path}")
        return False
    
    file_size = csv_path.stat().st_size
    print(f"  File size: {file_size / 1024:.1f} KB")
    
    # Get columns from CSV
    columns = get_csv_columns_from_file(csv_path)
    print(f"  Columns: {len(columns)}")
    
    # Drop existing table and create new one with mapping
    print(f"  Dropping existing table...")
    if not drop_table_if_exists(mgmt_client, database, table_name):
        return False
    
    print(f"  Creating table and mapping...")
    if not create_table_and_mapping(mgmt_client, database, table_name, columns):
        return False
    
    # Ingest the CSV file using queued ingestion
    mapping_name = f"{table_name}_csv_mapping"
    ingestion_props = IngestionProperties(
        database=database,
        table=table_name,
        data_format=DataFormat.CSV,
        ingestion_mapping_reference=mapping_name,
        ignore_first_record=True,
    )
    
    print(f"  Uploading data...")
    try:
        result = ingest_client.ingest_from_file(str(csv_path), ingestion_properties=ingestion_props)
        print(f"  Ingestion queued successfully")
        return True
    except Exception as e:
        print(f"  Error during ingestion: {e}")
        return False


def derive_table_name(csv_path: Path, table_prefix: str) -> str:
    """Derive a Kusto table name from a CSV filename."""
    # Remove .csv extension and clean up the name
    base_name = csv_path.stem.lower()
    # Replace non-alphanumeric chars with underscores
    clean_name = ''.join(c if c.isalnum() else '_' for c in base_name)
    # Remove consecutive underscores
    while '__' in clean_name:
        clean_name = clean_name.replace('__', '_')
    # Remove leading/trailing underscores
    clean_name = clean_name.strip('_')
    
    if table_prefix:
        return f"{table_prefix}_{clean_name}"
    return clean_name


def main():
    parser = argparse.ArgumentParser(
        description="Upload CSV files to Azure Data Explorer (Kusto) cluster",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Upload specific CSV files
  python upload_to_kusto.py -c https://cluster.kusto.windows.net -d MyDb data.csv
  
  # Upload multiple CSV files with a table name prefix
  python upload_to_kusto.py -c https://cluster.kusto.windows.net -d MyDb --prefix mydata file1.csv file2.csv
  
  # Upload Solution Analyzer data from GitHub
  python upload_to_kusto.py -c https://cluster.kusto.windows.net -d MyDb --solution-analyzer
  
  # Upload Solution Analyzer data from a local folder
  python upload_to_kusto.py -c https://cluster.kusto.windows.net -d MyDb --solution-analyzer --source-dir ./
  
  # Dry run to see what would be uploaded
  python upload_to_kusto.py -c https://cluster.kusto.windows.net -d MyDb --dry-run data.csv
"""
    )
    parser.add_argument(
        "--cluster", "-c",
        required=True,
        help="Kusto cluster URL (e.g., https://mycluster.region.kusto.windows.net)"
    )
    parser.add_argument(
        "--database", "-d",
        required=True,
        help="Kusto database name"
    )
    parser.add_argument(
        "csv_files",
        nargs="*",
        help="CSV files to upload (each becomes a table)"
    )
    parser.add_argument(
        "--solution-analyzer",
        action="store_true",
        help="Download and upload Solution Analyzer CSVs from the public Azure-Sentinel GitHub repo"
    )
    parser.add_argument(
        "--raw-base-url",
        default=DEFAULT_GITHUB_RAW_BASE,
        help="Raw GitHub base URL for Solution Analyzer CSVs (used when --solution-analyzer and --source-dir is not set)"
    )
    parser.add_argument(
        "--prefix",
        default="",
        help="Prefix for generated table names (for custom CSV files)"
    )
    parser.add_argument(
        "--source-dir",
        default=None,
        help="Source directory for Solution Analyzer CSVs (local folder instead of GitHub download). Requires --solution-analyzer."
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without making changes"
    )
    parser.add_argument(
        "--auth-mode",
        choices=["azure-cli", "managed-identity"],
        default="azure-cli",
        help="Authentication mode for Kusto (default: azure-cli)"
    )
    parser.add_argument(
        "--managed-identity-client-id",
        default=None,
        help="User-assigned managed identity client ID (only for --auth-mode managed-identity)"
    )
    
    parser.add_argument("--schema-plan", type=Path,
                        help="Preview additive DDL from a reviewed JSON inventory (local analyzer dry run only)")
    args = parser.parse_args()
    
    # Validate arguments
    if not args.csv_files and not args.solution_analyzer:
        parser.error("Provide CSV files or use --solution-analyzer flag")
    
    if args.csv_files and args.solution_analyzer:
        parser.error("Cannot specify both CSV files and --solution-analyzer")
    
    if args.source_dir and not args.solution_analyzer:
        parser.error("--source-dir requires --solution-analyzer")
    if args.schema_plan and not (args.dry_run and args.source_dir):
        parser.error("--schema-plan requires --dry-run and --source-dir")
    with tempfile.TemporaryDirectory() as tmp:
        run(args, Path(tmp))


def run(args, directory):
    
    cluster_url = args.cluster
    database = args.database
    
    print(f"Kusto Cluster: {cluster_url}")
    print(f"Database: {database}")
    print()
    
    files_to_upload = []
    if args.solution_analyzer:
        if args.source_dir:
            for filename, _ in SOLUTION_ANALYZER_FILES:
                shutil.copyfile(Path(args.source_dir) / filename, directory / filename)
        else:
            download_snapshot(args.raw_base_url, directory)
        files = inspect_snapshot(directory)
        for table, info in files.items():
            print(f"{info['path'].name} -> {table}: {info['rows']} rows, {len(info['columns'])} columns")
        if args.dry_run:
            if args.schema_plan:
                inventory = json.loads(args.schema_plan.read_text(encoding="utf-8-sig"))
                commands = migration_plan(files, inventory)
                print(f"Review only: {len(commands)} proposed commands; check mappings separately")
                for command in commands:
                    print(command)
            return
    else:
        print(f"Mode: Custom CSV files")
        if args.prefix:
            print(f"Table prefix: {args.prefix}")
        print()
        
        # Process local files
        missing_files = []
        for csv_file in args.csv_files:
            csv_path = Path(csv_file)
            if not csv_path.exists():
                missing_files.append(csv_file)
                continue
            
            table_name = derive_table_name(csv_path, args.prefix)
            if (not re.fullmatch(r"\w+", table_name)
                    or table_name.lower() in dict(SOLUTION_ANALYZER_FILES).values()):
                raise ValueError(f"Invalid or protected custom table: {table_name}")
            files_to_upload.append((csv_path, table_name))
        
        if missing_files:
            print("Error: The following CSV files were not found:")
            for f in missing_files:
                print(f"  - {f}")
            sys.exit(1)
        
        if args.dry_run:
            print("=== DRY RUN MODE ===\n")
            print("Would upload the following files:\n")
            for csv_path, table_name in files_to_upload:
                columns = get_csv_columns_from_file(csv_path)
                file_size = csv_path.stat().st_size
                print(f"  {csv_path.name} ({file_size/1024:.1f} KB) -> {table_name}")
                print(f"    Columns: {len(columns)}")
            print("\nRun without --dry-run to execute.")
            return
    
    if not args.solution_analyzer and not files_to_upload:
        print("Error: No files to upload.")
        sys.exit(1)
    
    # Authenticate
    print(f"Authenticating with mode: {args.auth_mode}...")
    try:
        ingest_url = cluster_url.replace("https://", "https://ingest-")

        if args.auth_mode == "azure-cli":
            token = get_azure_cli_token()

            # Management client for DDL operations
            mgmt_kcsb = KustoConnectionStringBuilder.with_aad_application_token_authentication(
                cluster_url, token
            )
            mgmt_client = KustoClient(mgmt_kcsb)

            # Queued ingest client - derive ingest URL from cluster URL
            ingest_kcsb = KustoConnectionStringBuilder.with_aad_application_token_authentication(
                ingest_url, token
            )
            ingest_client = QueuedIngestClient(ingest_kcsb)
        else:
            if args.managed_identity_client_id:
                mgmt_kcsb = KustoConnectionStringBuilder.with_aad_managed_service_identity_authentication(
                    cluster_url, args.managed_identity_client_id
                )
                ingest_kcsb = KustoConnectionStringBuilder.with_aad_managed_service_identity_authentication(
                    ingest_url, args.managed_identity_client_id
                )
            else:
                mgmt_kcsb = KustoConnectionStringBuilder.with_aad_managed_service_identity_authentication(
                    cluster_url
                )
                ingest_kcsb = KustoConnectionStringBuilder.with_aad_managed_service_identity_authentication(
                    ingest_url
                )

            mgmt_client = KustoClient(mgmt_kcsb)
            ingest_client = QueuedIngestClient(ingest_kcsb)
        
        print("Authentication successful.\n")
    except Exception as e:
        print(f"Error: Failed to authenticate: {e}")
        if args.auth_mode == "azure-cli":
            print("\nMake sure you are logged in with Azure CLI (az login).")
        else:
            print("\nMake sure a managed identity is enabled and has Kusto permissions.")
        sys.exit(1)
    
    if args.solution_analyzer:
        before = preflight(mgmt_client, database, files)
        refresh_snapshot(mgmt_client, ingest_client, database, files, before)
        print(f"Verified {len(files)} analyzer tables")
        return

    success_count = 0
    fail_count = 0
    
    for csv_path, table_name in files_to_upload:
        if upload_csv_to_kusto(mgmt_client, ingest_client, database, csv_path, table_name):
            success_count += 1
        else:
            fail_count += 1
    
    print("\n" + "=" * 50)
    print(f"Upload complete: {success_count} succeeded, {fail_count} failed")
    if success_count > 0:
        print("\nNote: Queued ingestion may take a few minutes to complete.")
        print("You can check ingestion status with: .show ingestion failures")
    if fail_count:
        sys.exit(1)


if __name__ == "__main__":
    main()
