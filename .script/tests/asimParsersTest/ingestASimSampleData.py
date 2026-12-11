# ingestASimSampleData.py
#
# This script ingests ASIM parser sample data into a Log Analytics workspace for testing.
#
# It expects the Azure-Sentinel repo to be checked out locally and works as follows:
#   1. Detects modified ASIM query-time parser YAML files, excluding IngestTimeParsers,
#      using the pinned PR data context in CI or upstream/master locally.
#   2. Reads each parser YAML from the local repo to extract schema, vendor, and product info.
#   3. Retains matching legacy sample CSVs, using source-specific files for target collisions.
#   4. For custom log tables: checks source-schema compatibility before reuse or ingestion,
#      creates absent tables and a Data Collection Rule (DCR), then ingests data.
#   5. For built-in tables: creates a DCR (handling GUID column mismatches) and ingests data.
#
# Usage: python ingestASimSampleData.py <pr_number>

import importlib.util
import sys
import os

# Get the directory of this script
script_dir = os.path.dirname(os.path.abspath(__file__))

# Remove the script's directory from sys.path to avoid importing local malicious modules
if script_dir in sys.path:
    sys.path.remove(script_dir)

spec = importlib.util.spec_from_file_location(
    'asim_parser_file_utils', os.path.join(script_dir, 'asim_parser_file_utils.py')
)
parser_file_utils = importlib.util.module_from_spec(spec)
spec.loader.exec_module(parser_file_utils)
extract_schema_name = parser_file_utils.extract_schema_name
is_empty_parser = parser_file_utils.is_empty_parser
is_union_parser = parser_file_utils.is_union_parser
filter_query_time_parser_files = parser_file_utils.filter_query_time_parser_files
resolve_sample_data_path = parser_file_utils.resolve_sample_data_path

spec = importlib.util.spec_from_file_location(
    'asim_fixture_preparation',
    os.path.join(script_dir, 'ingestTimeParser', 'asim_fixture_preparation.py')
)
fixture_preparation = importlib.util.module_from_spec(spec)
fixture_import_path = sys.path[:]
try:
    spec.loader.exec_module(fixture_preparation)
finally:
    sys.path[:] = fixture_import_path

import requests
import yaml
import re
import subprocess
import csv
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from azure.monitor.ingestion import LogsIngestionClient
from azure.identity import DefaultAzureCredential
from azure.core.exceptions import HttpResponseError
import time

TIME_GENERATED_SAFETY_DELAY = timedelta(minutes=5)
MAX_TIME_GENERATED_SPAN = timedelta(hours=36)
CUSTOM_LOG_TABLE_RE = re.compile(
    r"^[A-Za-z][A-Za-z0-9_]{0,60}_CL$"
)


def validate_table_name(table_name):
    if not isinstance(table_name, str):
        raise ValueError("Sample data Type must be a string")
    normalized = table_name.strip()
    if normalized != table_name:
        raise ValueError("Sample data Type must not contain surrounding whitespace")
    if normalized in lia_supported_builtin_table:
        return normalized
    if CUSTOM_LOG_TABLE_RE.fullmatch(normalized):
        return normalized
    raise ValueError(
        "Sample data Type must be an allowlisted built-in table or match "
        "^[A-Za-z][A-Za-z0-9_]{0,60}_CL$"
    )


def _response_payload(response):
    try:
        payload = response.json()
    except (AttributeError, ValueError):
        try:
            payload = json.loads(response.text)
        except (AttributeError, json.JSONDecodeError, TypeError):
            return {}
    return payload if isinstance(payload, dict) else {}


def log_arm_response(operation, resource_name, response):
    payload = _response_payload(response)
    error = payload.get("error")
    error_code = error.get("code") if isinstance(error, dict) else None
    suffix = f", Azure code: {error_code}" if error_code else ""
    print(
        f"{operation} for {resource_name}: "
        f"HTTP {response.status_code}{suffix}"
    )

def get_modified_files(current_directory):
    modified_files = parser_file_utils.get_query_time_modified_files()
    if modified_files is not None:
        return modified_files
    # Add upstream remote if not already present
    git_remote_command = "git remote"
    remote_result = subprocess.run(git_remote_command, shell=True, text=True, capture_output=True, check=True)
    if 'upstream' not in remote_result.stdout.split():
        git_add_upstream_command = f"git remote add upstream '{SentinelRepoUrl}'"
        subprocess.run(git_add_upstream_command, shell=True, text=True, capture_output=True, check=True)
    # Fetch from upstream
    git_fetch_upstream_command = "git fetch upstream"
    subprocess.run(git_fetch_upstream_command, shell=True, text=True, capture_output=True, check=True)
    cmd = f"git diff --name-only upstream/master {current_directory}/../../../Parsers/"
    try:
        return subprocess.check_output(cmd, shell=True).decode().split("\n")
    except subprocess.CalledProcessError as e:
        print(f"::error::Error occurred while executing the command: {e}")
        return []

def convert_schema_csv_to_json(csv_file):
    """Reads a schema CSV file with 'ColumnName' and 'ColumnType' headers and returns a list of
    column definitions (name/type dicts) suitable for table creation APIs. Reserved columns are
    excluded and 'bool' types are mapped to 'boolean'."""
    data = []
    try:
        with open(csv_file, 'r',encoding='utf-8-sig') as file:
            reader = csv.DictReader(file)
            for row in reader:
                if 'ColumnName' not in row or 'ColumnType' not in row:
                    raise KeyError(f"Required columns 'ColumnName' and/or 'ColumnType' not found in schema CSV '{csv_file}'. Available columns: {list(row.keys())}")
                if row['ColumnName'] in reserved_columns:
                    continue
                elif row['ColumnType'] == "bool":
                    data.append({        
                    'name': row['ColumnName'],
                    'type': "boolean",
                    })
                else:
                    data.append({        
                    'name': row['ColumnName'],
                    'type': row['ColumnType'],
                    })
    except FileNotFoundError:
        print(f"::error::Schema CSV file not found: {csv_file}")
        raise
    except KeyError:
        raise
    except Exception as e:
        print(f"::error::Failed to parse schema CSV file '{csv_file}': {e}")
        raise

    if not data:
        raise ValueError(f"No schema columns found in CSV file '{csv_file}'")
    print(f"Schema data for {csv_file}: {data}")
    return data

def infer_schema_from_data(data_result, datetime_keys):
    """Infers a schema (list of name/type dicts) from sample data rows when no Schema CSV exists.
    Inspects the first data row's values to determine column types. Reserved columns are excluded."""
    if not data_result:
        raise ValueError("Cannot infer schema from empty data")
    first_row = data_result[0]
    schema = []
    for key, value in first_row.items():
        if key in reserved_columns:
            continue
        if key == 'TimeGenerated' or key in datetime_keys:
            col_type = "datetime"
        elif isinstance(value, bool):
            col_type = "boolean"
        elif isinstance(value, int):
            col_type = "int"
        elif isinstance(value, float):
            col_type = "real"
        else:
            col_type = "string"
        schema.append({'name': key, 'type': col_type})
    # Ensure TimeGenerated is always present in the schema
    if not any(col['name'] == 'TimeGenerated' for col in schema):
        schema.append({'name': 'TimeGenerated', 'type': 'datetime'})
    return schema

def convert_data_csv_to_json(csv_file):
    """Reads a sample data CSV file and returns its rows as a list of dicts with auto-typed values,
    the table name extracted from the 'Type' column, and a list of column names that had timestamp
    suffixes ('[UTC]' or '[Local Time]') stripped from their keys."""
    def convert_value(value):
        # Try to convert the value to an integer, then to a float, and keep it as a string if those fail
        try:
            # Try integer conversion
            return int(value)
        except ValueError:
            try:
                # Try float conversion
                return float(value)
            except ValueError:
                # Return the value as-is (string) if it's not numeric
                return value

    data = []
    table_names = set()
    datetime_keys = set()
    try:
        with open(csv_file, 'r', encoding='utf-8-sig') as file:
            reader = csv.DictReader(file)
            for row in reader:
                if 'Type' not in row:
                    raise KeyError(f"'Type' column not found in CSV file '{csv_file}'. Available columns: {list(row.keys())}")
                table_names.add(validate_table_name(row['Type']))
                # Convert each value in the row to its appropriate type
                processed_row = {key: convert_value(value) for key, value in row.items()}
                data.append(processed_row)
            
            for item in data:
                for key in list(item.keys()):
                    # If the key matches '[UTC]' or '[Local Time]', rename it
                    if key.endswith(('[UTC]', '[Local Time]')):
                        substring = key.split(" [")[0]
                        item[substring] = item.pop(key)
                        datetime_keys.add(substring)
    except FileNotFoundError:
        print(f"::error::Data CSV file not found: {csv_file}")
        raise
    except KeyError:
        raise
    except Exception as e:
        print(f"::error::Failed to parse data CSV file '{csv_file}': {e}")
        raise

    if not data:
        raise ValueError(f"No data rows found in CSV file '{csv_file}'")
    if not table_names:
        raise ValueError(f"Could not determine table name from CSV file '{csv_file}'")
    if len(table_names) != 1:
        raise ValueError(
            f"Sample data CSV '{csv_file}' must contain exactly one Type; "
            f"found {sorted(table_names)!r}"
        )

    return data, next(iter(table_names)), list(datetime_keys)

def parse_sample_datetime(value):
    if isinstance(value, datetime):
        parsed_value = value
    else:
        normalized_value = str(value).strip()
        if not normalized_value:
            raise ValueError("TimeGenerated cannot be empty")
        normalized_value = re.sub(r'^0(?=\d{2}/\d{2}/\d{4})', '', normalized_value)

        try:
            parsed_value = datetime.fromisoformat(normalized_value.replace('Z', '+00:00'))
        except ValueError:
            supported_formats = (
                "%m/%d/%Y, %I:%M:%S.%f %p",
                "%m/%d/%Y, %I:%M:%S %p",
                "%m/%d/%Y %I:%M:%S.%f %p",
                "%m/%d/%Y %I:%M:%S %p",
                "%d/%m/%Y, %H:%M:%S.%f",
                "%d/%m/%Y, %H:%M:%S",
                "%d/%m/%Y",
                "%d-%m-%Y %H:%M",
                "%d-%m-%y %H:%M",
            )
            for timestamp_format in supported_formats:
                try:
                    parsed_value = datetime.strptime(normalized_value, timestamp_format)
                    break
                except ValueError:
                    continue
            else:
                raise ValueError(f"Unsupported TimeGenerated value: {value}")

    if parsed_value.tzinfo is None:
        return parsed_value.replace(tzinfo=timezone.utc)
    return parsed_value.astimezone(timezone.utc)

def rebase_time_generated(data_result, now=None):
    """Moves sample timestamps into Azure Monitor's ingestion window while preserving their order."""
    if not data_result or not any('TimeGenerated' in row for row in data_result):
        return data_result

    rows_with_timestamps = []
    rows_without_timestamps = []
    for row in data_result:
        if 'TimeGenerated' not in row:
            raise KeyError("TimeGenerated column is missing from a sample row")
        if not str(row['TimeGenerated']).strip():
            rows_without_timestamps.append(row)
            continue
        parsed_timestamp = parse_sample_datetime(row['TimeGenerated'])
        rows_with_timestamps.append((row, parsed_timestamp))

    if not rows_with_timestamps:
        return data_result

    current_time = now or datetime.now(timezone.utc)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=timezone.utc)
    else:
        current_time = current_time.astimezone(timezone.utc)

    earliest_sample_time = min(timestamp for _, timestamp in rows_with_timestamps)
    latest_sample_time = max(timestamp for _, timestamp in rows_with_timestamps)
    sample_span = latest_sample_time - earliest_sample_time
    compress_sample_span = sample_span > MAX_TIME_GENERATED_SPAN
    sample_span_microseconds = sample_span // timedelta(microseconds=1)
    max_span_microseconds = MAX_TIME_GENERATED_SPAN // timedelta(microseconds=1)

    latest_rebased_time = current_time - TIME_GENERATED_SAFETY_DELAY
    for row, timestamp in rows_with_timestamps:
        distance_from_latest = latest_sample_time - timestamp
        distance_microseconds = distance_from_latest // timedelta(microseconds=1)
        if compress_sample_span:
            distance_microseconds = (
                distance_microseconds * max_span_microseconds // sample_span_microseconds
            )
        rebased_timestamp = latest_rebased_time - timedelta(microseconds=distance_microseconds)
        row['TimeGenerated'] = rebased_timestamp.isoformat().replace('+00:00', 'Z')
    for row in rows_without_timestamps:
        row['TimeGenerated'] = latest_rebased_time.isoformat().replace('+00:00', 'Z')

    print(f"Rebased {len(data_result)} TimeGenerated values to preserve sample time distribution")
    return data_result

def check_for_custom_table(table_name):
    table_name = validate_table_name(table_name)
    if table_name in lia_supported_builtin_table:
        log_ingestion_supported=True
        table_type="builtin"
    if table_name not in lia_supported_builtin_table:
        if table_name.endswith('_CL') or table_name.endswith('_cl'):
            log_ingestion_supported=True
            table_type="custom_log"           
        else:
            log_ingestion_supported=False
            table_type="unknown"
    return log_ingestion_supported,table_type

def create_table(schema,table):
     table = validate_table_name(table)
     request_object = {
    "properties": {
        "schema": {
        "name": table,
        "columns": json.loads(schema)
        },
        "retentionInDays": 30,
        "totalRetentionInDays": 30
    }
    }
     method="PUT"
     url=f"https://management.azure.com/subscriptions/{subscriptionId}/resourceGroups/{resourceGroupName}/providers/Microsoft.OperationalInsights/workspaces/{workspaceName}/tables/{table}?api-version=2022-10-01"
     return request_object , url , method

def prepare_custom_table_data(sample_data_dir, repo_root, table, rows, datetime_keys):
    table = validate_table_name(table)
    schema_path = Path(sample_data_dir) / f"{table}_Schema.csv"
    if schema_path.is_file():
        schema = convert_schema_csv_to_json(schema_path)
    else:
        schema_path = (
            Path(repo_root) / ".script" / "tests" / "KqlvalidationsTests"
            / "CustomTables" / f"{table}.json"
        )
        if schema_path.is_file():
            fixture_data = fixture_preparation.fixture_data
            schema = fixture_data.load_table_schema_json(schema_path)
            rows = fixture_data.canonicalize_row_column_names(schema, rows)
            schema = fixture_data._adapt_schema_to_rows(schema, rows)
            return schema, fixture_preparation.convert_rows_to_schema(rows, schema)
        print(f"No declared schema for {table}; inferring schema from sample data")
        schema = infer_schema_from_data(rows, datetime_keys)
    return schema, convert_data_type(schema, rows)


def validate_source_schema(table, expected_columns, actual_columns):
    normalize_type = fixture_preparation.fixture_data._normalize_schema_type

    def column_types(columns, label):
        if not isinstance(columns, list) or not columns:
            raise RuntimeError(f"Source schema preflight for {table}: {label} has no columns")
        result = {}
        for column in columns:
            if (
                not isinstance(column, dict)
                or not isinstance(column.get("name"), str)
                or not column["name"]
                or not isinstance(column.get("type"), str)
                or not column["type"].strip()
                or column["name"] in result
            ):
                raise RuntimeError(
                    f"Source schema preflight for {table}: invalid or duplicate {label} column"
                )
            result[column["name"]] = normalize_type(column["type"])
        return result

    expected = column_types(expected_columns, "fixture/source")
    actual = column_types(actual_columns, "destination")
    missing = []
    incompatible = []
    for name, column_type in expected.items():
        if name not in actual:
            missing.append(f"{name} ({column_type})")
        elif actual[name] != column_type:
            incompatible.append(
                f"{name} (expected {column_type}, actual {actual[name]})"
            )
    problems = []
    if missing:
        problems.append("missing columns: " + ", ".join(missing))
    if incompatible:
        problems.append("incompatible columns: " + ", ".join(incompatible))
    if problems:
        raise RuntimeError(
            f"Source schema preflight failed for {table}: "
            + "; ".join(problems)
            + ". Existing tables are not repaired automatically; use a separately "
            "approved isolated workspace with the required source schema."
        )


def ensure_custom_table(schema, table):
    request_body, url, method = create_table(json.dumps(schema), table)
    response = hit_api(url, {}, "GET")
    log_arm_response("Source schema preflight", table, response)
    if response.status_code == 404:
        response = hit_api(url, request_body, method)
        log_arm_response("Table creation", table, response)
        if response.status_code not in (200, 201, 202):
            raise RuntimeError(
                f"Table creation failed for {table} (HTTP {response.status_code})"
            )
        get_table_status(table)
        response = hit_api(url, {}, "GET")
    if response.status_code != 200:
        raise RuntimeError(
            f"Source schema preflight failed for {table} "
            f"(HTTP {response.status_code}); no ingestion will be attempted"
        )
    properties = _response_payload(response).get("properties")
    table_schema = properties.get("schema") if isinstance(properties, dict) else None
    if not isinstance(table_schema, dict):
        raise RuntimeError(f"Source schema preflight for {table}: invalid table schema")
    columns = table_schema.get("columns", [])
    standard_columns = table_schema.get("standardColumns", [])
    if not isinstance(columns, list) or not isinstance(standard_columns, list):
        raise RuntimeError(f"Source schema preflight for {table}: invalid table columns")
    validate_source_schema(table, schema, columns + standard_columns)
    print(f"Source schema preflight passed for {table}; destination columns are compatible")


def get_table_status(table):
    table = validate_table_name(table)
    while True:
        table_name=table
        url=f"https://management.azure.com/subscriptions/{subscriptionId}/resourceGroups/{resourceGroupName}/providers/Microsoft.OperationalInsights/workspaces/{workspaceName}/tables/{table_name}?api-version=2022-10-01"
        method="GET"
        time.sleep(3)
        response = hit_api(url,"",method)
        if response.status_code == 200:
            print(f"Custom Table {table_name} is created successfully")
            break
    return response.status_code  

def get_schema_for_builtin(query_table):
    query_table = validate_table_name(query_table)
    # Obtain the access token
    credential = DefaultAzureCredential()
    token = credential.get_token('https://api.loganalytics.io/.default').token
    # Set the API endpoint
    url = f'https://api.loganalytics.io/v1/workspaces/{workspace_id}/query'
    # Create the payload
    payload = json.dumps({
        'query': query_table+'|getschema'
    })
    # Set the headers
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json'
    }
    # Make the request
    query_response = requests.post(url, headers=headers, data=payload)
    schema=[]
    for each in json.loads(query_response.text).get('tables')[0].get('rows'):
        if each[0] in reserved_columns:
            continue
        elif each[0] in guid_columns:
            continue
        elif each[3] == "bool":
            schema.append({        
            'name': each[0],
            'type': "boolean",
            })
        else:
            schema.append({        
            'name': each[0],
            'type': each[3],
            })
    return schema


def create_dcr(schema,table,table_type):
    table = validate_table_name(table)
    #suffic_num = str(random.randint(100,999))
    dcrname=table+"_DCR"+str(prnumber)
    request_object={ 
            "location": "eastus2euap", 			
            "properties": {
                "streamDeclarations": {
                    "Custom-dcringest"+str(prnumber): {
                        "columns": json.loads(schema)
                    }
                },				
			"dataCollectionEndpointId": f"/subscriptions/{subscriptionId}/resourceGroups/{resourceGroupName}/providers/Microsoft.Insights/dataCollectionEndpoints/{dataCollectionEndpointname}",			
              "dataSources": {}, 
              "destinations": { 
                "logAnalytics": [ 
                  { 
                    "workspaceResourceId": f"/subscriptions/{subscriptionId}/resourceGroups/{resourceGroupName}/providers/Microsoft.OperationalInsights/workspaces/{workspaceName}",
                    "workspaceId": workspace_id,
                    "name": "DataCollectionEvent"+str(prnumber)
                  } 
                ] 
              }, 
              "dataFlows": [ 
                    {
                        "streams": [
                            "Custom-dcringest"+str(prnumber)
                        ],
                        "destinations": [
                            "DataCollectionEvent"+str(prnumber)
                        ],
                        "transformKql": "source",
                        "outputStream": f"{table_type}-{table}"
                    } 
                        ] 
                }
        }
    method="PUT"
    url=f"https://management.azure.com/subscriptions/{subscriptionId}/resourceGroups/{resourceGroupName}/providers/Microsoft.Insights/dataCollectionRules/{dcrname}?api-version=2022-06-01"
    return request_object , url , method ,"Custom-dcringest"+str(prnumber)

def delete_dcr(url, table):
    response = hit_api(url, {}, "DELETE")
    log_arm_response("DCR cleanup", table, response)
    if response.status_code not in (200, 202, 204, 404):
        raise RuntimeError(
            f"DCR cleanup failed for {table} "
            f"(HTTP {response.status_code})"
        )

def get_access_token():
    credential = DefaultAzureCredential()
    token = credential.get_token('https://management.azure.com/')
    return token.token

def hit_api(url,request,method):
    access_token = get_access_token()
    headers = {
    "Authorization": f"Bearer {access_token}",
    "Content-Type": "application/json"
    }
    try:
        if method == "GET":
            response = requests.request(method, url, headers=headers)
        else:
            response = requests.request(method, url, headers=headers, json=request)
    except Exception as e:
        print(f"Upload failed: {e}")       
    return response

def senddtosentinel(immutable_id,data_result,stream_name,flag_status):
    if flag_status == 0:
        print("::error::DCR is not created for the table. Please create DCR first")
        return False
    print("Waiting for data to be sent to sentinel (This will take atleast 20 seconds)")
    time.sleep(20)
    credential = DefaultAzureCredential()
    client = LogsIngestionClient(endpoint=endpoint_uri, credential=credential, logging_enable=True)
    try:
        client.upload(rule_id=immutable_id, stream_name=stream_name, logs=data_result)
        print(f"Data uploaded successfully to stream '{stream_name}' via DCR '{immutable_id}'")
        return True
    except HttpResponseError as e:
        print(f"::error::Upload failed (HTTP {e.status_code}): {e}")
        return False


def extract_event_vendor_product(parser_query,parser_file):
    match = re.search(r'(ASim\w+)/', parser_file)
    if match:
        schema_name = match.group(1)
    else:
        print(f'EventVendor field not mapped in parser. Please map it in parser query.{parser_file}')

    match = re.search(r'EventVendor\s*=\s*[\'"]([^\'"]+)[\'"]', parser_query)
    if match:
        event_vendor = match.group(1)
    # if equivalent_built_in_parser end with Native, then use 'EventVendor' as 'Microsoft'
    elif equivalent_built_in_parser.endswith('_Native'):
        event_vendor = 'Microsoft'
    else:
        print(f'EventVendor field not mapped in parser. Please map it in parser query.{parser_file}')

    match = re.search(r'EventProduct\s*=\s*[\'"]([^\'"]+)[\'"]', parser_query)
    if match:
        event_product = match.group(1)
    # if equivalent_built_in_parser end with Native, then use 'EventProduct' as SchemaName + 'NativeTable'
    elif equivalent_built_in_parser.endswith('_Native'):
        event_product = 'NativeTable'
    else:
        print(f'Event Product field not mapped in parser. Please map it in parser query.{parser_file}')
    return event_vendor, event_product ,schema_name   

def convert_data_type(schema_result, data_result):
    for data in data_result:
        for schema in schema_result:
            field_name = schema["name"]
            field_type = schema["type"]
            
            if field_name in data:
                value = data[field_name]
                
                # Handle conversion based on schema type
                
                if field_type == "string":
                    # Convert to string
                    data[field_name] = str(value)
                elif field_type == "boolean":
                    # Convert to boolean
                    if isinstance(value, str) and value.lower() in ["true", "false"]:
                        data[field_name] = value.lower() == "true"

    return data_result


#main starting point of script

def require_environment_variable(name):
    value = os.getenv(name)
    if not value:
        print(f"::error::{name} must be set.")
        sys.stdout.flush()
        sys.exit(1)
    return value


workspace_id = require_environment_variable("ASIM_CANARY_WORKSPACE_ID")
workspaceName = require_environment_variable("ASIM_CANARY_WORKSPACE_NAME")
resourceGroupName = require_environment_variable("ASIM_CANARY_RESOURCE_GROUP")
subscriptionId = require_environment_variable("ASIM_CANARY_SUBSCRIPTION_ID")
dataCollectionEndpointname = require_environment_variable("ASIM_CANARY_DCE_NAME")
endpoint_uri = require_environment_variable("ASIM_CANARY_INGESTION_ENDPOINT")

lia_supported_builtin_table = ['ADAssessmentRecommendation','ADSecurityAssessmentRecommendation','AlertEvidence','Anomalies','ASimAuditEventLogs','ASimAuthenticationEventLogs','ASimDhcpEventLogs','ASimDnsActivityLogs','ASimDnsAuditLogs','ASimFileEventLogs','ASimNetworkSessionLogs','ASimProcessEventLogs','ASimRegistryEventLogs','ASimUserManagementActivityLogs','ASimWebSessionLogs','AWSCloudTrail','AWSCloudWatch','AWSGuardDuty','AWSVPCFlow','AWSWAF','AzureAssessmentRecommendation','CommonSecurityLog','CrowdStrikeDetections','DeviceLogonEvents','DeviceProcessEvents','DeviceTvmSecureConfigurationAssessmentKB','DeviceTvmSoftwareVulnerabilitiesKB','EmailEvents','Event','ExchangeAssessmentRecommendation','ExchangeOnlineAssessmentRecommendation','GCPAuditLogs','GoogleCloudSCC','GoogleWorkspaceReports','SalesforceAuditTrail','SalesforceLoginHistory','SCCMAssessmentRecommendation','SCOMAssessmentRecommendation','SecurityEvent','SfBAssessmentRecommendation','SharePointOnlineAssessmentRecommendation','SQLAssessmentRecommendation','StorageInsightsAccountPropertiesDaily','StorageInsightsDailyMetrics','StorageInsightsHourlyMetrics','StorageInsightsMonthlyMetrics','StorageInsightsWeeklyMetrics','Syslog','UCClient','UCClientReadinessStatus','UCClientUpdateStatus','UCDeviceAlert','UCDOAggregatedStatus','UCServiceUpdateStatus','UCUpdateAlert','WindowsEvent','WindowsServerAssessmentRecommendation','NTANetAnalytics', 'AZFWNetworkRule', 'AZFWNatRule', 'AZFWApplicationRule', 'AZFWDnsQuery', 'AZFWIdpsSignature', 'AZFWThreatIntel']
reserved_columns = ["_ResourceId", "_SubscriptionId", "TenantId", "Type", "UniqueId", "Title","_ItemId","verbose_b","verbose","MG","_ResourceId_s"]

SentinelRepoUrl = "https://github.com/Azure/Azure-Sentinel"
current_directory = os.path.dirname(os.path.abspath(__file__))
modified_files = get_modified_files(current_directory)

parser_yaml_files = filter_query_time_parser_files(modified_files)
ingested_fixtures = set()

prnumber = sys.argv[1]

for file in parser_yaml_files:
    SchemaName = extract_schema_name(file)
    parser_filename = os.path.basename(file)
    # Check if changed file is a union or empty parser. If Yes, skip the file
    if is_union_parser(parser_filename, SchemaName) or is_empty_parser(parser_filename):
        print(f"Ignoring this {file} because it is a union or empty parser file")
        continue        
    print(f"Starting ingestion for sample data present in {file}")
    repo_root = os.getenv("ASIM_PR_DATA_DIR") or os.path.abspath(
        os.path.join(current_directory, '..', '..', '..')
    )
    asim_parser_path = os.path.join(repo_root, file)
    print(f"Reading Asim Parser file from local path: {asim_parser_path}")
    try:
        with open(asim_parser_path, 'r', encoding='utf-8') as f:
            asim_parser = yaml.safe_load(f.read())
    except Exception as e:
        print(f"::error::An error occurred while trying to read YAML file at {asim_parser_path}: {e}")
        continue
    parser_query = asim_parser.get('ParserQuery', '')
    normalization = asim_parser.get('Normalization', {})
    schema = normalization.get('Schema')
    equivalent_built_in_parser = asim_parser.get('EquivalentBuiltInParser')
    event_vendor, event_product, schema_name = extract_event_vendor_product(parser_query, file)

    sample_data_dir = os.path.join(repo_root, 'Sample Data', 'ASIM')
    sample_data_path = resolve_sample_data_path(
        sample_data_dir, event_vendor, event_product, schema, parser_query
    )
    print(f"Sample data log file reading from local path: {sample_data_path}")
    try:
        with open(sample_data_path, 'rb') as f:
            with open('tempfile.csv', 'wb') as file:
                file.write(f.read())
    except Exception as e:
        print(f"::error::An error occurred while trying to read Sample Data file at {sample_data_path}: {e}")
    data_result,table_name,datetime_keys = convert_data_csv_to_json('tempfile.csv')
    fixture_key = (os.path.normcase(os.path.realpath(sample_data_path)), table_name)
    if fixture_key in ingested_fixtures:
        print(f"Skipping sample fixture already ingested into {table_name}: {sample_data_path}")
        continue
    data_result = rebase_time_generated(data_result)
    print(f"Table Name : {table_name}")
    log_ingestion_supported,table_type=check_for_custom_table(table_name)
    print(f"Log ingestion supported: {log_ingestion_supported}\n Table type: {table_type}")
    if log_ingestion_supported == True and table_type =="custom_log":
        flag=0 #flag value is used to check if DCR is created for the table or not
        schema_result, data_result = prepare_custom_table_data(
            sample_data_dir, repo_root, table_name, data_result, datetime_keys
        )
        ensure_custom_table(schema_result, table_name)
        dcr_created = False
        dcr_url = None
        try:
            #Once table is created now creating DCR
            request_body, url_to_call , method_to_use ,stream_name = create_dcr(json.dumps(schema_result, indent=4),table_name,"Custom")
            response_body=hit_api(url_to_call,request_body,method_to_use)
            log_arm_response("DCR creation", table_name, response_body)
            dcr_created = response_body.status_code in (200, 201, 202)
            if not dcr_created:
                raise RuntimeError(
                    f"DCR creation failed for {table_name} "
                    f"(HTTP {response_body.status_code})"
                )
            dcr_url = url_to_call
            response_payload = _response_payload(response_body)
            immutable_id = response_payload.get(
                'properties', {}
            ).get('immutableId')
            if not immutable_id:
                raise RuntimeError(
                    f"DCR creation response for {table_name} did not include "
                    "properties.immutableId"
                )
            flag=1
            print(f"Ingestion started for {table_name}")
            print(f"{immutable_id},{stream_name},{table_name}")
            if senddtosentinel(immutable_id,data_result,stream_name,flag):
                ingested_fixtures.add(fixture_key)
        finally:
            if dcr_created and dcr_url:
                delete_dcr(dcr_url, table_name)
    elif log_ingestion_supported == True and table_type == "builtin":
        flag=0 #flag value is used to check if DCR is created for the table or not
        #create dcr for ingestion
        guid_columns = []
        schema = get_schema_for_builtin(table_name)
        data_result = convert_data_type(schema, data_result)
        dcr_created = False
        dcr_url = None
        try:
            request_body, url_to_call , method_to_use ,stream_name = create_dcr(json.dumps(schema, indent=4),table_name,"Microsoft")
            response_body=hit_api(url_to_call,request_body,method_to_use)
            log_arm_response("DCR creation", table_name, response_body)
            dcr_created = response_body.status_code in (200, 201, 202)
            if dcr_created:
                dcr_url = url_to_call
            response_payload = _response_payload(response_body)
            error_payload = response_payload.get('error', {})
            error_details = error_payload.get('details', [])
            matching_detail = None
            if isinstance(error_details, list):
                for detail in error_details:
                    if (
                        isinstance(detail, dict)
                        and detail.get('code') == "InvalidTransformOutput"
                    ):
                        matching_detail = detail
                        break
            if (
                response_body.status_code == 400
                and (
                    error_payload.get('code') == "InvalidTransformOutput"
                    or (
                        error_payload.get('code') == "InvalidPayload"
                        and matching_detail is not None
                    )
                )
            ):
                guid_flag=0
                print("*********Checking if failure reason is GUID Type columns and present in schema***********")
                if matching_detail is not None:
                    str_match = matching_detail.get('message', '')
                elif error_details and isinstance(error_details[0], dict):
                    str_match = error_details[0].get('message', '')
                else:
                    str_match = ''
                match = re.findall(r'(\w+\s*\[produced:\s*\'String\',\s*output:\s*\'Guid\'\])', str_match)
                print(f"Mismatched Column and there types : {match}")
                for item in match:
                    if "Guid" not in item:
                        guid_flag=1
                        print(f"Provided column Type other than GUID TYPE is not matching with Output Stream : {item}")
                if guid_flag == 1:
                    print("Please provide Same Type of columns in stream declaration that matches with output stream of DCR")
                    sys.exit(1)
                cleaned_guid_columns = [item.replace(" [produced:'String', output:'Guid']", "") for item in match]
                guid_columns = cleaned_guid_columns
                print("Re trying DCR creation after removing GUID columns")
                schema = get_schema_for_builtin(table_name)
                request_body, url_to_call , method_to_use ,stream_name = create_dcr(json.dumps(schema, indent=4),table_name,"Microsoft")
                response_body=hit_api(url_to_call,request_body,method_to_use)
                log_arm_response("DCR creation retry", table_name, response_body)
                dcr_created = response_body.status_code in (200, 201, 202)
                dcr_url = url_to_call if dcr_created else None
                response_payload = _response_payload(response_body)
            dcr_created = response_body.status_code in (200, 201, 202)
            if not dcr_created:
                raise RuntimeError(
                    f"DCR creation failed for {table_name} "
                    f"(HTTP {response_body.status_code})"
                )
            immutable_id = response_payload.get(
                'properties', {}
            ).get('immutableId')
            if not immutable_id:
                raise RuntimeError(
                    f"DCR creation response for {table_name} did not include "
                    "properties.immutableId"
                )
            flag=1
            print(f"Ingestion started for {table_name}")
            if senddtosentinel(immutable_id,data_result,stream_name,flag):
                ingested_fixtures.add(fixture_key)
        finally:
            if dcr_created and dcr_url:
                delete_dcr(dcr_url, table_name)
    else:
        print(f"Table {table_name} is not supported for log ingestion")
        continue
