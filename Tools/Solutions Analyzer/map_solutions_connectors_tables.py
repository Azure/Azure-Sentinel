from __future__ import annotations

import csv
import json
import os
import re
import argparse
import subprocess
import sys
import tempfile
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple, Union
from urllib.parse import quote, unquote

from kql_field_usage import analyze_fields, write_fields

try:
    import urllib.request
    import urllib.error
    HAS_URLLIB = True
except ImportError:
    HAS_URLLIB = False

try:
    import json5  # type: ignore
except ImportError:  # pragma: no cover - optional dependency
    json5 = None

GITHUB_REPO_URL = "https://github.com/Azure/Azure-Sentinel/blob/master"
AZURE_MARKETPLACE_API_URL = "https://catalogapi.azure.com/offers"
AZURE_MARKETPLACE_API_VERSION = "2018-08-01-beta"
# Keyword stamped on every Azure Sentinel solution offer. Used by the catalog
# filter-query fallback (mirrors .script/package-automation/catalogAPI.ps1) to
# locate an offer by offerId when the direct legacy-id lookup 404s because the
# solution was republished under a different publisherId.
AZURE_MARKETPLACE_SENTINEL_KEYWORD = "f1de974b-f438-4719-b423-8bf704ba2aef"

# Multi-valued collection_method and ingestion_api precedence orders
# (most preferred → least preferred; used for sorting when a connector has multiple methods/APIs)
COLLECTION_METHOD_PRECEDENCE = (
    "Azure Function (TI Upload API)",
    "Native",
    "Defender",
    "Codeless Connector (CCF Push)",
    "CCF Push",
    "Codeless Connector (CCF)",
    "CCF",
    "Azure Function",
    "Logic App",
    "REST Pull API",
    "AMA",
    "Azure Diagnostics",
    "Syslog",
    "CEF",
    "MMA",
    "CCF (Legacy)",
    "HTTP Data Collector API",
    "Unknown (Custom Log)",
    "Unknown",
)

INGESTION_API_PRECEDENCE = (
    "STIX 2.1 Upload Indicators API",
    "Log Ingestion API",
    "Microsoft Graph tiIndicators API",
    "Sentinel REST createIndicator API",
    "STIX 2.0 Upload Indicators API",
    "HTTP Data Collector API",
)

# Regex patterns for query parsing
PLACEHOLDER_PATTERN = re.compile(r"\{\{\s*([^}]+?)\s*\}\}")
TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_.]+")
ARM_VARIABLE_PATTERN = re.compile(r"\[\s*variables\(\s*['\"]([^'\"]+)['\"]\s*\)\s*\]\s*", re.IGNORECASE)
UNION_KEYWORD_PATTERN = re.compile(r"\bunion\b", re.IGNORECASE)
LET_ASSIGNMENT_PATTERN = re.compile(r"\blet\s+([A-Za-z0-9_]+)\s*=\s*([A-Za-z0-9_.]+)", re.IGNORECASE)
LINE_COMMENT_PATTERN = re.compile(r"(?m)^\s*//.*$")
FIELD_GENERATING_PATTERN = re.compile(
    r'^\s*\|\s*(?:extend|project|project-away|project-keep|project-rename|project-reorder|'
    r'summarize|make-series|mv-expand|mv-apply|evaluate)',
    re.IGNORECASE
)

# Legacy pattern for extracting vendor/product (kept for backwards compatibility)
# Matches patterns like: DeviceVendor == "value", DeviceVendor =~ "value", DeviceVendor = "value"
VENDOR_PRODUCT_PATTERN = re.compile(
    r'\b(DeviceVendor|DeviceProduct|EventVendor|EventProduct)\s*==?~?\s*["\']([^"\']+)["\']',
    re.IGNORECASE
)

# Comprehensive filter fields to extract from queries
# Format: field_name -> canonical_table (the table this field is typically found in)
# None means the table is determined by context or the field applies to multiple tables
FILTER_FIELDS = {
    # CommonSecurityLog fields
    'DeviceVendor': 'CommonSecurityLog',
    'DeviceProduct': 'CommonSecurityLog',
    'DeviceEventClassID': 'CommonSecurityLog',
    # ASIM fields (used in normalized tables)
    'EventVendor': None,  # Multiple tables
    'EventProduct': None,  # Multiple tables
    'EventType': None,  # Multiple ASIM tables
    # AzureDiagnostics / AzureActivity fields
    'ResourceType': 'AzureDiagnostics',
    'Category': 'AzureDiagnostics',
    'Resource': None,  # AzureDiagnostics, AzureMetrics, AzureActivity (identifies specific Azure resource instance)
    'ResourceProvider': None,  # Both AzureDiagnostics and AzureActivity (determined by context)
    # Windows event fields
    'EventID': None,  # WindowsEvent, SecurityEvent, or Event (determined by context)
    'EventLog': 'Event',  # Event table EventLog field (the Windows event log channel, e.g., "MSExchange Management")
    'Source': 'Event',  # Event table Source field (e.g., "Service Control Manager")
    'Provider': 'WindowsEvent',  # WindowsEvent Provider field
    # Syslog fields
    'Facility': 'Syslog',
    'ProcessName': 'Syslog',
    'ProcessID': 'Syslog',
    'SyslogMessage': 'Syslog',
    # AWSCloudTrail fields
    'EventName': 'AWSCloudTrail',
    # Microsoft Defender XDR / M365 Defender fields
    'ActionType': None,  # DeviceEvents, DeviceFileEvents, DeviceProcessEvents, etc.
    # Office 365 / Microsoft 365 fields
    'OperationName': None,  # AuditLogs, AzureActivity, OfficeActivity, SigninLogs
    'OfficeWorkload': 'OfficeActivity',
    'RecordType': 'OfficeActivity',
}

# Fields that can use string operators (has, contains, startswith, etc.)
# All string-based filter fields support these operators
STRING_OPERATOR_FIELDS = set(FILTER_FIELDS.keys()) - {'EventID', 'ProcessID', 'RecordType'}

# ---------------------------------------------------------------------------
# Schema-driven filter field extraction
#
# In addition to the curated FILTER_FIELDS whitelist above, we also recognize
# any documented column of any known table as a candidate filter field. This
# captures selection criteria like `RecordState == "ACTIVE"` (a real
# AwsSecurityHubFindings column) or ASIM normalized fields such as
# `DvcAction =~ "block"`. Three module-level structures support this:
#   * VALID_COLUMN_TO_TABLES : column_name -> set of tables that have it
#   * ASIM_FIELD_NAMES       : flat set of ASIM normalized field names
#   * Loaded once on first call to extract_filter_fields_from_query() from
#     `la_table_schemas.csv` + `asim_fields.csv` (both produced by the
#     companion collect_*.py scripts and committed alongside this script).
# ---------------------------------------------------------------------------
VALID_COLUMN_TO_TABLES: Dict[str, Set[str]] = {}
ASIM_FIELD_NAMES: Set[str] = set()
_VALID_COLUMNS_LOADED: bool = False

# Reserved KQL words / built-ins that must NEVER be treated as a filter field
# (these can appear on the LHS of an operator inside a `where` clause through
# user-defined functions, parens, etc., and would otherwise produce noise).
_KQL_RESERVED_NAMES: Set[str] = {
    'and', 'or', 'not', 'true', 'false', 'null', 'by', 'on', 'asc', 'desc',
    'let', 'where', 'extend', 'project', 'summarize', 'join', 'kind', 'union',
    'print', 'range', 'datatable', 'in', 'has', 'contains', 'startswith',
    'endswith', 'between', 'has_any', 'has_all', 'todatetime', 'tolong',
    'tostring', 'toint', 'toreal', 'iff', 'case', 'isnotempty', 'isempty',
    'isnotnull', 'isnull', 'ago', 'now', 'bin', 'tolower', 'toupper', 'split',
    'strcat', 'extract', 'parse_json', 'parse_url', 'parse_csv', 'if',
}


# Multi-valued field helpers
def _sort_by_precedence(values: Iterable[str], precedence: Tuple[str, ...]) -> List[str]:
    """Sort values by their precedence order (defined in the precedence tuple).
    
    Values appearing in the precedence tuple are sorted by their order in the
    tuple (earlier = higher priority). Values not in the tuple are appended
    after in their original encounter order. Deduplicates and preserves order.
    
    Args:
        values: Iterable of method/API names
        precedence: Precedence tuple (e.g., COLLECTION_METHOD_PRECEDENCE)
    
    Returns:
        Sorted deduplicated list
    """
    seen: Set[str] = set()
    known: List[str] = []
    unknown: List[str] = []
    
    for val in values:
        if val in seen:
            continue
        seen.add(val)
        if val in precedence:
            known.append(val)
        else:
            unknown.append(val)
    
    # Sort known by precedence order
    known.sort(key=lambda x: precedence.index(x))
    return known + unknown


def _join_multi(
    values: List[str],
    reasons: List[str],
    precedence: Tuple[str, ...]
) -> Tuple[str, str]:
    """Join multiple values/reasons into pipe-separated strings sorted by precedence.
    
    Values are sorted by precedence order and joined with '|'. Reasons are
    reordered to match the sorted values.
    
    Args:
        values: List of method/API names
        reasons: List of corresponding reason strings (must match values length)
        precedence: Precedence tuple
    
    Returns:
        Tuple of (joined_values, joined_reasons) with values sorted by precedence
    """
    if not values:
        return "", ""

    # Pad/truncate reasons to match values length so positional alignment is
    # well-defined even when the caller appended a value without a reason.
    padded_reasons = list(reasons) + [""] * max(0, len(values) - len(reasons))
    padded_reasons = padded_reasons[:len(values)]

    # Build value->reason mapping. Last occurrence wins for duplicates so
    # callers that re-set a value with a richer reason don't lose it.
    reason_map: Dict[str, str] = {}
    for v, r in zip(values, padded_reasons):
        if v in reason_map and not r:
            continue
        reason_map[v] = r

    # Sort values by precedence
    sorted_values = _sort_by_precedence(values, precedence)

    # Reorder reasons to match (default to empty for unknown keys)
    sorted_reasons = [reason_map.get(v, "") for v in sorted_values]

    return "|".join(sorted_values), "|".join(sorted_reasons)


def _load_valid_columns() -> None:
    """Populate VALID_COLUMN_TO_TABLES and ASIM_FIELD_NAMES from companion CSVs.

    Reads `la_table_schemas.csv` (Azure Monitor / Defender XDR documented
    columns) and `asim_fields.csv` (ASIM normalized field names). Both files
    are produced by collect_table_info.py and collect_asim_fields.py and
    expected to live next to this script. If either file is missing, the
    schema-driven pass simply has less coverage.
    """
    global _VALID_COLUMNS_LOADED
    if _VALID_COLUMNS_LOADED:
        return
    _VALID_COLUMNS_LOADED = True
    here = Path(__file__).resolve().parent
    la_csv = here / "la_table_schemas.csv"
    if la_csv.exists():
        try:
            with la_csv.open("r", encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    t = (row.get("table_name") or "").strip()
                    c = (row.get("column_name") or "").strip()
                    if t and c:
                        VALID_COLUMN_TO_TABLES.setdefault(c, set()).add(t)
        except OSError:
            pass
    asim_csv = here / "asim_fields.csv"
    if asim_csv.exists():
        try:
            with asim_csv.open("r", encoding="utf-8-sig", newline="") as f:
                for row in csv.DictReader(f):
                    n = (row.get("field_name") or "").strip()
                    if n:
                        ASIM_FIELD_NAMES.add(n)
        except OSError:
            pass


# Strip `let X = ... ;` statements before predicate matching so their RHS
# literals (e.g. `let StatusOk = "OK";`) don't masquerade as where-predicates.
_LET_STMT_PATTERN = re.compile(
    r"\blet\s+[A-Za-z_]\w*\s*=\s*[^;]*;",
    re.DOTALL,
)

# `| extend Name1 = expr, Name2 = expr` : capture LHS names so we can tag any
# subsequent predicate against those names as a *computed* selection criterion.
_EXTEND_BLOCK_PATTERN = re.compile(r"\|\s*extend\b([^|]+)", re.IGNORECASE)
_EXTEND_LHS_PATTERN = re.compile(r"([A-Za-z_]\w*)\s*=")

# Generic predicate pattern: any identifier <op> "literal" or any identifier in (...)
# Excludes the bare single `=` (which is assignment in `let`, not comparison).
_GENERIC_OPS_STR = (
    r"(?:==|=~|!=|!~|has_all|has_any|has_cs|has|contains_cs|contains|"
    r"startswith_cs|startswith|endswith_cs|endswith|matches\s+regex|"
    r"!has|!contains|!startswith|!endswith)"
)
_GENERIC_PRED_STR_PATTERN = re.compile(
    r"\b([A-Za-z_]\w*)\s+(" + _GENERIC_OPS_STR + r")\s+[\(\s]*[\"']([^\"']+)[\"']",
    re.IGNORECASE,
)
_GENERIC_PRED_NUM_PATTERN = re.compile(
    r"\b([A-Za-z_]\w*)\s*(==|!=)\s*(\d+)\b",
)
_GENERIC_PRED_IN_PATTERN = re.compile(
    r"\b([A-Za-z_]\w*)\s+(!?in~?)\s*\(([^)]*)\)",
    re.IGNORECASE,
)

# Sentinel "table" used to record predicates on fields defined via `extend`.
# Surfaces in formatted output as `_Computed.FieldName` so consumers can
# distinguish derived-field selection from raw-column selection.
COMPUTED_FIELD_TABLE = "_Computed"

# Pattern to extract simple equality comparisons: field == "value", field =~ "value", field = "value"
# Also handles negative: field != "value"
# Captures the operator used
FILTER_EQUALITY_PATTERN = re.compile(
    r'\b(' + '|'.join(FILTER_FIELDS.keys()) + r')\s*(!?==?~?)\s*["\']([^"\']+)["\']',
    re.IGNORECASE
)

# Pattern to extract numeric equality comparisons: EventID == 4625, RecordType == 15
# Applies to numeric fields like EventID and RecordType
FILTER_NUMERIC_PATTERN = re.compile(
    r'\b(EventID|RecordType)\s*(!?==?)\s*(\d+)',
    re.IGNORECASE
)

# Pattern to extract 'in' operator with literal list: field in ("val1", "val2", ...)
# Also handles in~, !in, !in~ for case-insensitive and negative matching
FILTER_IN_LITERAL_PATTERN = re.compile(
    r'\b(' + '|'.join(FILTER_FIELDS.keys()) + r')\s+(!?in~?)\s*\(([^)]+)\)',
    re.IGNORECASE
)

# String operators for all string-based filter fields
# Pattern: field has "value", field !has "value", field contains "value", etc.
# Operators: has, has_cs, has_any, has_all, contains, contains_cs, startswith, startswith_cs, 
#            endswith, endswith_cs, matches regex
# Also handles negative operators: !has, !has_cs, !contains, !contains_cs, !startswith, !endswith
FILTER_STRING_OP_PATTERN = re.compile(
    r'\b(' + '|'.join(STRING_OPERATOR_FIELDS) + r')\s+'
    r'(!?(?:has_all|has_any|has_cs|has|contains_cs|contains|startswith_cs|startswith|endswith_cs|endswith|matches\s+regex))\s*'
    r'[\(\s]*["\']([^"\']+)["\']',
    re.IGNORECASE
)

# Pattern for has_all and has_any with multiple values: field has_all ('val1', 'val2', ...)
FILTER_STRING_MULTI_OP_PATTERN = re.compile(
    r'\b(' + '|'.join(STRING_OPERATOR_FIELDS) + r')\s+'
    r'(!?(?:has_all|has_any))\s*\(([^)]+)\)',
    re.IGNORECASE
)

# Folders in the Solutions directory that should be excluded (not actual solutions)
EXCLUDED_SOLUTION_FOLDERS = {
    'images',       # Contains logo images only
    'templates',    # Contains solution templates
    'training',     # Training materials
}

# Per-connector special-case classifications previously hardcoded here now live
# in `solution_analyzer_overrides.csv` as Connector entries:
#   - `content_only`              (bool)  - connector provides content using other connectors' data
#   - `exclude_tables`            (set)   - tables present in sample/JOIN queries that are not ingested
#   - `reported_table_exclusions` (set)   - tables referenced for health/lastDataReceived only
# Consumed via `get_connector_override_bool` / `get_connector_override_set`.

# Precedence rules used to collapse a table's ambiguous set of feeding-connector
# collection methods into a single inferred method that can be back-propagated
# onto the table. Each rule pairs a set of normalized (lowercase) method names
# that may legitimately co-feed the same table with the preferred winner.
# Newer / canonical technology wins. Applied repeatedly until no rule fires.
METHOD_PRECEDENCE_RULES: List[Tuple[Set[str], str]] = [
    ({'ama', 'mma'}, 'AMA'),                 # MMA is being retired in favor of AMA
    ({'ccf', 'ccf (legacy)'}, 'CCF'),        # Modern CCF supersedes legacy CCF
    ({'azure function', 'ccf'}, 'CCF'),      # CCF is the preferred replacement for Azure Function ingestion
]

# Per COLLECTION_METHOD_GUIDANCE.md §4.4: normalize legacy / lowercase labels
# so the dashboard can drop its normalization layer. Keys are lowercased.
COLLECTION_METHOD_NORMALIZE: Dict[str, str] = {
    'native': 'Native',
    'mma': 'AMA',                # MMA is retired and replaced by AMA
    'ccf (legacy)': 'CCF',
}

# Per COLLECTION_METHOD_GUIDANCE.md §4.2: tables whose collection_method should
# be hard-set regardless of connector evidence now live in
# `solution_analyzer_overrides.csv` (rows
# `Table,<TableName>,collection_method,<Value>`), which `collect_table_info.py`
# applies when rebuilding `tables_reference.csv`.

# Tenant-scope diagnostics rule (see COLLECTION_METHOD_GUIDANCE.md §4.x):
# Azure Monitor tables whose category is one of {Entra, Intune, Microsoft
# Graph, Azure Active Directory} -- or whose resource_types are all
# tenant-scope providers -- are delivered through a *tenant* Diagnostic
# Setting (Entra/Intune/Graph), not the ARM connector. They should be
# classified as 'Azure Diagnostics' even when connector evidence (e.g.
# SigninLogs feeding Entra ID connector) would otherwise infer 'Native'.
TENANT_DIAGNOSTICS_CATEGORIES: Set[str] = {
    'Entra',
    'Intune',
    'Microsoft Graph',
    'Azure Active Directory',
}
TENANT_DIAGNOSTICS_RESOURCE_PREFIXES: Tuple[str, ...] = (
    'microsoft.aadiam',
    'microsoft.aad/domainservices',
    'microsoft.azureadgraph',
    'microsoft.intune',
    'microsoft.aadcustomsecurityattributes',
)


def _table_categories(ref: Dict[str, str]) -> Set[str]:
    """Return the set of category tokens for a tables_reference row.

    `category` in tables_reference.csv is a comma-joined multi-value (e.g.
    `"Audit, Azure Resources, Containers"`). Strict equality checks against
    `'Azure Resources'` miss those rows. See COLLECTION_METHOD_GUIDANCE.md §3.
    """
    return {c.strip() for c in (ref.get('category') or '').split(',') if c.strip()}


def _normalize_collection_method(method: str) -> str:
    """Apply COLLECTION_METHOD_NORMALIZE at write time, preserving pipe-multivalues."""
    if not method:
        return method
    parts = [p.strip() for p in method.split('|') if p.strip()]
    normalized = [COLLECTION_METHOD_NORMALIZE.get(p.lower(), p) for p in parts]
    # Deduplicate while preserving order
    seen: Set[str] = set()
    out: List[str] = []
    for p in normalized:
        if p not in seen:
            seen.add(p)
            out.append(p)
    return '|'.join(out)


def _collapse_parenthesized_refinement(method: str) -> str:
    """Collapse pipe-multivalues like ``X (foo)|X`` to the canonical ``X``.

    See COLLECTION_METHOD_GUIDANCE.md §4.5. When one pipe-separated value is a
    parenthesized refinement of another (e.g.
    ``Azure Function (TI Upload API)|Azure Function``), drop the refinement
    and keep the canonical name.
    """
    if not method or '|' not in method:
        return method
    parts = [p.strip() for p in method.split('|') if p.strip()]
    bases: Set[str] = set()
    for p in parts:
        idx = p.find('(')
        if idx > 0:
            base = p[:idx].strip()
            if base:
                bases.add(base)
    if not bases:
        return '|'.join(parts)
    kept: List[str] = []
    seen: Set[str] = set()
    for p in parts:
        idx = p.find('(')
        if idx > 0:
            base = p[:idx].strip()
            if base in bases and base in parts:
                # A refinement of a base that's also present — drop the refinement.
                continue
        if p not in seen:
            seen.add(p)
            kept.append(p)
    return '|'.join(kept) if kept else method


# ===========================================================================
# Table category_primary — a closed reporting taxonomy that mirrors the
# collection_method family. See TABLE_CATEGORIZATION_GUIDANCE.md.
#
# Three columns are emitted alongside the raw `category` doc string:
#   * category_primary     — single normalized value from the closed taxonomy
#   * category_source      — provenance for the winning value (like
#                            collection_method_source)
#   * category_candidates  — every distinct taxonomy value any signal produced
#                            (like collection_method_candidates)
# ===========================================================================

# Closed taxonomy (the only values category_primary may take).
CATEGORY_PRIMARY_VALUES: Tuple[str, ...] = (
    "Defender",
    "ASIM",
    "Endpoint",
    "Syslog/CEF",
    "3rd Party (SaaS)",
    "Cloud",
    "Internal",
    "Unknown",
)

# Combo precedence (R2): when several signals map to different taxonomy values,
# the earliest in this tuple wins. A specific platform / source-of-truth
# (Internal/Defender/ASIM/Endpoint/Syslog) beats the generic Cloud bucket, and
# any concrete signal beats Unknown. Cross-cutting doc tokens (Audit, Security,
# Low value, …) contribute no signal and are therefore absent from the maps
# below.
CATEGORY_PRIMARY_PRECEDENCE: Tuple[str, ...] = (
    "Internal",
    "Defender",
    "ASIM",
    "Endpoint",
    "Syslog/CEF",
    "3rd Party (SaaS)",
    "Cloud",
    "Unknown",
)

# Map raw Azure Monitor / override doc category tokens (lowercased) to the
# closed taxonomy. Tokens absent here are treated as cross-cutting and
# contribute no category signal (e.g. 'audit', 'security', 'low value',
# 'various', 'workloads' that don't denote a source type). 'network' is
# intentionally omitted because it spans both Azure-native diagnostics (Cloud)
# and network appliances (Syslog/CEF); those resolve via stronger signals.
CATEGORY_TOKEN_TO_PRIMARY: Dict[str, str] = {
    # Defender / XDR
    'xdr': 'Defender',
    'mde': 'Defender',
    'defender': 'Defender',
    # ASIM normalized
    'normalized': 'ASIM',
    # Endpoint
    'endpoint': 'Endpoint',
    'windows': 'Endpoint',
    'crowdstrike': 'Endpoint',
    'desktop analytics': 'Endpoint',
    # Syslog/CEF
    'syslog/cef': 'Syslog/CEF',
    # Azure-native / other-cloud platform (all -> Cloud)
    'azure resources': 'Cloud',
    'azure monitor': 'Cloud',
    'azure virtual desktop': 'Cloud',
    'virtual machines': 'Cloud',
    'vminsights': 'Cloud',
    'containers': 'Cloud',
    'entra': 'Cloud',
    'intune': 'Cloud',
    'microsoft graph': 'Cloud',
    'office 365': 'Cloud',
    'aws': 'Cloud',
    'gcp': 'Cloud',
    # Internal
    'internal': 'Internal',
}

# Cross-derive from the already-resolved collection_method when the doc
# `category` yields no signal (O6). Keys are lowercased collection_method
# atoms. Used only as a fallback (weak signal).
COLLECTION_METHOD_TO_CATEGORY: Dict[str, str] = {
    'defender': 'Defender',
    'syslog': 'Syslog/CEF',
    'cef': 'Syslog/CEF',
    'ama': 'Syslog/CEF',
    'mma': 'Syslog/CEF',
    'azure diagnostics': 'Cloud',
    'native': 'Cloud',
    'azure function': '3rd Party (SaaS)',
    'logic app': '3rd Party (SaaS)',
    'rest pull api': '3rd Party (SaaS)',
    'codeless connector (ccf)': '3rd Party (SaaS)',
    'codeless connector (ccf push)': '3rd Party (SaaS)',
    'ccf': '3rd Party (SaaS)',
    'ccf push': '3rd Party (SaaS)',
    'ccf (legacy)': '3rd Party (SaaS)',
    'http data collector api': '3rd Party (SaaS)',
    'custom': '3rd Party (SaaS)',
}

# Solution support tiers that indicate a non-Microsoft (3rd-party) publisher.
# Used for the _CL solution-signal fallback (R3): a custom-log table fed by a
# partner/community solution is 3rd Party (SaaS); one fed only by a Microsoft
# solution leans Cloud.
NON_MICROSOFT_SOLUTION_TIERS: Set[str] = {'partner', 'community', 'developer'}


def _pick_by_category_precedence(primaries: Iterable[str]) -> str:
    """Return the highest-precedence taxonomy value from an iterable."""
    best: Optional[str] = None
    best_rank = len(CATEGORY_PRIMARY_PRECEDENCE) + 1
    for p in primaries:
        try:
            rank = CATEGORY_PRIMARY_PRECEDENCE.index(p)
        except ValueError:
            rank = len(CATEGORY_PRIMARY_PRECEDENCE)
        if rank < best_rank:
            best_rank = rank
            best = p
    return best or 'Unknown'


def resolve_category_primary(
    table_name: str,
    ref: Dict[str, str],
    collection_method: str,
    feeding_connector_ids: Iterable[str],
    connector_vendor_product: Dict[str, Dict[str, Set[str]]],
    connector_solution_lookup: Dict[str, str],
    solution_tier_lookup: Dict[str, str],
) -> Tuple[str, str, str]:
    """Resolve a table's (category_primary, category_source, category_candidates).

    Strong signals (doc category tokens, intrinsic Defender, ASIM) decide when
    present, combining via CATEGORY_PRIMARY_PRECEDENCE (R2). When no strong
    signal exists, weak fallbacks fire (R3/R4/O6): cross-derive from
    collection_method, resource_types -> Cloud, and the _CL vendor/connector/
    solution chain. `category_candidates` lists every distinct taxonomy value
    any signal produced, for transparency (O4). Internal tables are handled by
    the caller after internal-table detection.
    """
    strong: List[Tuple[str, str]] = []  # (primary, source)
    weak: List[Tuple[str, str]] = []

    # --- Strong signals ---------------------------------------------------
    if table_name.startswith('ASim'):
        strong.append(('ASIM', 'asim_table'))
    if (ref.get('source_defender_xdr', '') or '').strip().lower() == 'yes':
        strong.append(('Defender', 'source_defender_xdr'))
    for tok in _table_categories(ref):
        mapped = CATEGORY_TOKEN_TO_PRIMARY.get(tok.lower())
        if mapped:
            strong.append((mapped, f'category={tok}'))

    # --- Weak fallbacks ---------------------------------------------------
    # O6: cross-derive from the resolved collection_method.
    for atom in (collection_method or '').split('|'):
        mapped = COLLECTION_METHOD_TO_CATEGORY.get(atom.strip().lower())
        if mapped:
            weak.append((mapped, f'collection_method={atom.strip()}'))
    # R4: any documented resource_types implies an Azure platform/diagnostic
    # source. tables_reference.csv uses '-' as the empty placeholder.
    rt = (ref.get('resource_types') or '').strip()
    if rt and rt != '-':
        weak.append(('Cloud', 'resource_types'))
    # R3: custom-log tables — use table/connector vendor and the feeding
    # connector's solution publisher tier to place the table.
    if table_name.endswith('_CL'):
        feeding_ids = list(feeding_connector_ids)
        has_vendor = False
        for cid in feeding_ids:
            vp = connector_vendor_product.get(cid) or {}
            if vp.get('vendor') or vp.get('product'):
                has_vendor = True
                break
        if has_vendor:
            weak.append(('3rd Party (SaaS)', 'cl_vendor'))
        else:
            # Inspect the publisher tier of feeding connectors' solutions.
            tiers = {
                (solution_tier_lookup.get(connector_solution_lookup.get(cid, ''), '') or '').strip().lower()
                for cid in feeding_ids
            }
            tiers.discard('')
            if tiers and tiers.issubset(NON_MICROSOFT_SOLUTION_TIERS):
                weak.append(('3rd Party (SaaS)', 'cl_solution_partner'))
            elif tiers & {'microsoft', 'first party'}:
                weak.append(('Cloud', 'cl_solution_microsoft'))
            else:
                # No publisher signal — custom vendor tables are 3rd party by default.
                weak.append(('3rd Party (SaaS)', 'cl_default'))

    all_signals = strong + weak
    pool = strong if strong else weak
    if not pool:
        return 'Unknown', 'default', ''

    winner = _pick_by_category_precedence(p for p, _ in pool)
    sources = sorted({src for p, src in pool if p == winner})
    candidates = sorted({p for p, _ in all_signals}, key=lambda p: CATEGORY_PRIMARY_PRECEDENCE.index(p)
                        if p in CATEGORY_PRIMARY_PRECEDENCE else len(CATEGORY_PRIMARY_PRECEDENCE))
    return winner, ';'.join(sources), ','.join(candidates)


# ASim tables use EventVendor/EventProduct
ASIM_TABLE_PREFIXES = ('asim', '_asim', '_im_')


# Filter-field resolution config (loaded lazily from filter_field_resolution.yaml).
# Maps lowercased field name -> rule dict with normalized keys. Prefix tags are
# materialized to lowercase tuples for quick startswith() checks.
_FILTER_FIELD_RULES: Optional[Dict[str, Dict[str, Any]]] = None


def _load_filter_field_rules() -> Dict[str, Dict[str, Any]]:
    """Load and cache field resolution rules from filter_field_resolution.yaml."""
    global _FILTER_FIELD_RULES
    if _FILTER_FIELD_RULES is not None:
        return _FILTER_FIELD_RULES
    import yaml
    config_path = Path(__file__).parent / "filter_field_resolution.yaml"
    with config_path.open("r", encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    prefix_groups_raw = config.get("prefix_groups", {}) or {}
    prefix_groups: Dict[str, Tuple[str, ...]] = {
        tag: tuple(p.lower() for p in prefixes)
        for tag, prefixes in prefix_groups_raw.items()
    }
    rules: Dict[str, Dict[str, Any]] = {}
    for field_name, rule in (config.get("fields", {}) or {}).items():
        normalized = dict(rule)
        if normalized.get("type") == "prefix":
            tag = normalized.get("prefix_tag")
            normalized["prefixes"] = prefix_groups.get(tag, ()) if isinstance(tag, str) else ()
        if "candidates" in normalized:
            # Pre-compute lowercase set + original-case list for ordered lookup
            normalized["_candidates_lower"] = {c.lower() for c in normalized["candidates"]}
        rules[field_name.lower()] = normalized
    _FILTER_FIELD_RULES = rules
    return rules


def _resolve_filter_field_table(
    field_lower: str,
    tables_lower: Set[str],
    tables_in_query: Optional[Set[str]],
    local_tables: Set[str],
    skip_asim_vendor_product: bool,
) -> Optional[str]:
    """Resolve which Sentinel table a filter field attribution belongs to.

    Returns the target table name (original case where available) or None to skip
    the filter entirely.
    """
    rules = _load_filter_field_rules()
    rule = rules.get(field_lower)
    if not rule:
        return None
    rtype = rule.get("type")

    # Skip-flag short-circuit
    skip_flag = rule.get("skip_flag")
    if skip_flag == "skip_asim_vendor_product" and skip_asim_vendor_product:
        return None

    if rtype == "direct":
        return rule.get("table")

    if rtype == "gated":
        table = rule.get("table")
        if table and table.lower() in tables_lower:
            return table
        return None

    if rtype == "priority":
        for candidate in rule.get("candidates", []):
            if candidate.lower() in tables_lower:
                return candidate
        return None

    if rtype == "any_of":
        candidates_lower = rule.get("_candidates_lower", set())
        # Prefer local-tables match when requested
        if rule.get("prefer_local"):
            for t in local_tables:
                if t.lower() in candidates_lower:
                    return t
        for t in (tables_in_query or set()):
            if t.lower() in candidates_lower:
                return t
        return None

    if rtype == "prefix":
        prefixes: Tuple[str, ...] = rule.get("prefixes", ())
        if not prefixes:
            return None
        for t in (tables_in_query or set()):
            if t.lower().startswith(prefixes):
                return t
        return None

    return None
_log_file = None
_log_start_time = None


def log_print(message: str, end: str = "\n") -> None:
    """
    Print a message to both console and log file with timestamp.
    
    Args:
        message: The message to print
        end: String to append at the end (default: newline)
    """
    global _log_file, _log_start_time
    
    # Calculate elapsed time
    if _log_start_time:
        elapsed = datetime.now() - _log_start_time
        elapsed_str = f"[{elapsed.total_seconds():7.1f}s]"
    else:
        elapsed_str = "[       ]"
    
    # Format the timestamped message
    timestamped_message = f"{elapsed_str} {message}"
    
    # Print to console
    print(timestamped_message, end=end)
    
    # Write to log file if available
    if _log_file:
        _log_file.write(timestamped_message + end)
        _log_file.flush()  # Ensure immediate write


def init_logging(log_path: Path) -> None:
    """
    Initialize logging to a file.
    
    Args:
        log_path: Path to the log file
    """
    global _log_file, _log_start_time
    _log_start_time = datetime.now()
    try:
        _log_file = log_path.open("w", encoding="utf-8")
        log_print(f"Log started at {_log_start_time.strftime('%Y-%m-%d %H:%M:%S')}")
        log_print(f"Log file: {log_path}")
    except Exception as e:
        print(f"Warning: Could not create log file {log_path}: {e}")
        _log_file = None


def close_logging() -> None:
    """Close the log file."""
    global _log_file
    if _log_file:
        log_print(f"Log ended at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
        _log_file.close()
        _log_file = None


# =============================================================================
# File Analysis Caching Infrastructure
# =============================================================================

# Global cache storage
_file_analysis_cache: Dict[str, Dict[str, Any]] = {}
_cache_path: Optional[Path] = None
_force_refresh_types: Set[str] = set()

# Analysis types that can be cached
# Offline types (no network access needed): parsers, solutions, standalone, and
# local ASIM parser inventory. ASIM field collection is network-backed.
# Online types (require network access): marketplace, tables, learn_docs
ANALYSIS_TYPES = {
    "asim": "ASIM parser analysis",
    "parsers": "Non-ASIM parser analysis",
    "solutions": "Solution content analysis",
    "standalone": "Standalone content item analysis",
    "marketplace": "Marketplace availability check",
    "tables": "Table reference info from Microsoft docs",
    "learn_docs": "Microsoft Learn data-connectors-reference anchors",
}

# Analysis types that require network access
ONLINE_ANALYSIS_TYPES = {"marketplace", "tables", "learn_docs"}


def init_cache(cache_dir: Path, force_refresh: str = "") -> None:
    """
    Initialize the file analysis cache.
    
    Args:
        cache_dir: Directory to store cache files
        force_refresh: Comma-separated list of analysis types to force refresh
                       (e.g., "asim,parsers", "all" to refresh everything,
                       or "all-offline" to refresh all except network-dependent types)
    """
    global _file_analysis_cache, _cache_path, _force_refresh_types
    
    cache_dir.mkdir(parents=True, exist_ok=True)
    _cache_path = cache_dir / "file_analysis_cache.json"
    _file_analysis_cache = {}
    _force_refresh_types = set()
    refresh_asim_fields = False
    
    # Parse force-refresh types
    if force_refresh:
        force_refresh_lower = force_refresh.lower()
        if force_refresh_lower == "all":
            _force_refresh_types = set(ANALYSIS_TYPES.keys())
            refresh_asim_fields = True
        elif force_refresh_lower == "all-offline":
            # Refresh all types except those requiring network access
            _force_refresh_types = set(ANALYSIS_TYPES.keys()) - ONLINE_ANALYSIS_TYPES
        else:
            _force_refresh_types = {t.strip().lower() for t in force_refresh.split(",")}
            invalid_types = _force_refresh_types - set(ANALYSIS_TYPES.keys())
            if invalid_types:
                log_print(f"Warning: Unknown analysis types for force-refresh: {invalid_types}")
                log_print(f"  Valid types: {', '.join(ANALYSIS_TYPES.keys())}")
            _force_refresh_types = _force_refresh_types & set(ANALYSIS_TYPES.keys())
            refresh_asim_fields = "asim" in _force_refresh_types
    
    # Load existing cache
    if _cache_path.exists() and not _force_refresh_types:
        try:
            with _cache_path.open("r", encoding="utf-8") as f:
                _file_analysis_cache = json.load(f)
            log_print(f"Loaded analysis cache with {len(_file_analysis_cache)} entries")
        except Exception as e:
            log_print(f"Warning: Could not load cache file: {e}")
            _file_analysis_cache = {}
    elif _force_refresh_types:
        # Load cache but mark specific types for refresh
        if _cache_path.exists():
            try:
                with _cache_path.open("r", encoding="utf-8") as f:
                    _file_analysis_cache = json.load(f)
                # Remove entries for force-refreshed types
                keys_to_remove = []
                for key in _file_analysis_cache:
                    if _file_analysis_cache[key].get("analysis_type") in _force_refresh_types:
                        keys_to_remove.append(key)
                for key in keys_to_remove:
                    del _file_analysis_cache[key]
                log_print(f"Force-refreshing analysis types: {', '.join(_force_refresh_types)}")
                log_print(f"  Removed {len(keys_to_remove)} cached entries, {len(_file_analysis_cache)} remaining")
            except Exception:
                _file_analysis_cache = {}
        else:
            _file_analysis_cache = {}
        
        # If 'tables' is being refreshed, also clear the collect_table_info cache files and re-run collection
        if "tables" in _force_refresh_types:
            _run_collect_table_info(cache_dir)
        
        # ASIM field collection uses Microsoft Learn and is therefore not part of
        # all-offline. Explicit "asim" and "all" refresh both the local parser
        # inventory cache and the generated field metadata.
        if refresh_asim_fields:
            _run_collect_asim_fields(cache_dir)


def _run_subprocess_with_streaming(script_path: Path, args_list: List[str], label: str) -> None:
    """Run a subprocess and stream its output through log_print in real-time.
    
    Args:
        script_path: Path to the Python script to run.
        args_list: Additional command-line arguments for the script.
        label: Human-readable label for log messages (e.g., 'collect_table_info.py').
    """
    process = subprocess.Popen(
        [sys.executable, "-u", str(script_path)] + args_list,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        cwd=str(script_path.parent)
    )

    # Stream all child output line by line so failures remain visible in the
    # mapper log before the forced-refresh run is aborted.
    try:
        if process.stdout is not None:
            for line in process.stdout:
                stripped = line.rstrip('\n\r')
                if stripped:
                    log_print(f"    {stripped}")
        process.wait()
    finally:
        if process.stdout is not None:
            process.stdout.close()

    if process.returncode != 0:
        raise RuntimeError(f"{label} returned non-zero exit code: {process.returncode}")

    log_print(f"  {label} completed successfully")


def _run_collect_asim_fields(cache_dir: Path) -> None:
    """Run collect_asim_fields.py to refresh ASIM schema field data.
    
    This re-runs the collection script with --refresh-cache to get fresh data from docs.
    """
    global _VALID_COLUMNS_LOADED

    script_dir = Path(__file__).parent
    collect_script = script_dir / "collect_asim_fields.py"
    
    if not collect_script.exists():
        raise RuntimeError(f"collect_asim_fields.py not found at {collect_script}")
    
    log_print(f"  Running collect_asim_fields.py to refresh ASIM schema field data...")
    generated_outputs = (
        "asim_entity_fields.csv",
        "asim_logical_types.csv",
        "asim_vendors_products.csv",
        "asim_extraction_failures.csv",
        "asim_fields_summary.md",
        "asim_fields.csv",
    )
    required_outputs = set(generated_outputs) - {"asim_extraction_failures.csv"}

    repo_root = script_dir.parent.parent
    tester_path = repo_root / "ASIM" / "dev" / "ASimTester" / "ASimTester.csv"
    table_schemas_path = script_dir / "table_schemas.csv"

    with tempfile.TemporaryDirectory(prefix=".asim-refresh-", dir=script_dir) as temp_dir:
        staged_dir = Path(temp_dir)
        _run_subprocess_with_streaming(
            collect_script,
            [
                "--refresh-cache",
                "--cache-dir", str(cache_dir),
                "--output", str(staged_dir),
                "--tester-path", str(tester_path),
                "--table-schemas-path", str(table_schemas_path),
            ],
            "collect_asim_fields.py"
        )

        missing_outputs = [
            output_name
            for output_name in sorted(required_outputs)
            if not (staged_dir / output_name).exists()
        ]
        if missing_outputs:
            raise RuntimeError(
                "collect_asim_fields.py completed without required ASIM outputs: "
                + ", ".join(missing_outputs)
            )

        staged_fields = staged_dir / "asim_fields.csv"
        with staged_fields.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            required_columns = {
                "schema", "field_name", "field_class", "physical_type",
                "source", "description",
            }
            missing_columns = required_columns - set(reader.fieldnames or ())
            if missing_columns:
                raise RuntimeError(
                    "collect_asim_fields.py generated an invalid asim_fields.csv; "
                    f"missing columns: {', '.join(sorted(missing_columns))}"
                )
            if next(reader, None) is None:
                raise RuntimeError(
                    "collect_asim_fields.py generated an empty asim_fields.csv"
                )

        # Only publish after the collector succeeds and its primary output is
        # usable. Publish asim_fields.csv last so downstream consumers cannot
        # observe refreshed field metadata before the companion datasets.
        for output_name in generated_outputs:
            staged_output = staged_dir / output_name
            destination = script_dir / output_name
            if staged_output.exists():
                os.replace(staged_output, destination)
            elif output_name != "asim_fields.csv" and destination.exists():
                destination.unlink()

        VALID_COLUMN_TO_TABLES.clear()
        ASIM_FIELD_NAMES.clear()
        _VALID_COLUMNS_LOADED = False


def _run_collect_table_info(cache_dir: Path) -> None:
    """Run collect_table_info.py to refresh table reference data.
    
    This clears the cache files and re-runs the collection script to get fresh data.
    """
    script_dir = Path(__file__).parent
    collect_script = script_dir / "collect_table_info.py"
    
    if not collect_script.exists():
        raise RuntimeError(f"collect_table_info.py not found at {collect_script}")
    
    log_print(f"  Running collect_table_info.py to refresh table reference data...")
    _run_subprocess_with_streaming(
        collect_script,
        ["--refresh-cache", "--cache-dir", str(cache_dir)],
        "collect_table_info.py"
    )


def save_cache() -> None:
    """Save the file analysis cache to disk."""
    global _file_analysis_cache, _cache_path
    
    if _cache_path:
        try:
            with _cache_path.open("w", encoding="utf-8") as f:
                json.dump(_file_analysis_cache, f, indent=2, default=str)
            log_print(f"Saved analysis cache with {len(_file_analysis_cache)} entries")
        except Exception as e:
            log_print(f"Warning: Could not save cache file: {e}")


def get_file_mtime(file_path: Path) -> float:
    """Get file modification time as a timestamp."""
    try:
        return file_path.stat().st_mtime
    except Exception:
        return 0.0


def get_cached_analysis(file_path: Path, analysis_type: str) -> Optional[Dict[str, Any]]:
    """
    Get cached analysis result for a file if it's still valid.
    
    Args:
        file_path: Path to the file
        analysis_type: Type of analysis (e.g., "asim", "parsers", "solutions")
    
    Returns:
        Cached analysis result dict, or None if cache is invalid/missing
    """
    global _file_analysis_cache, _force_refresh_types
    
    # If this type is being force-refreshed, always return None
    if analysis_type in _force_refresh_types:
        return None
    
    cache_key = f"{analysis_type}:{file_path}"
    
    if cache_key not in _file_analysis_cache:
        return None
    
    cached = _file_analysis_cache[cache_key]
    cached_mtime = cached.get("file_mtime", 0)
    current_mtime = get_file_mtime(file_path)
    
    # If file was modified, cache is invalid
    if current_mtime > cached_mtime:
        return None
    
    return cached.get("result")


def set_cached_analysis(file_path: Path, analysis_type: str, result: Dict[str, Any]) -> None:
    """
    Cache analysis result for a file.
    
    Args:
        file_path: Path to the file
        analysis_type: Type of analysis (e.g., "asim", "parsers", "solutions")
        result: Analysis result to cache
    """
    global _file_analysis_cache
    
    cache_key = f"{analysis_type}:{file_path}"
    _file_analysis_cache[cache_key] = {
        "file_path": str(file_path),
        "analysis_type": analysis_type,
        "file_mtime": get_file_mtime(file_path),
        "cached_at": datetime.now().isoformat(),
        "result": result,
    }


def extract_let_block_for_table(query: str, table_name: str) -> Optional[str]:
    """
    Extract the let statement block that directly references a specific table.
    
    For ASIM parsers, filters like Facility and ProcessName are in the let block
    that references Syslog directly, not in subsequent blocks that reference
    the let variable.
    
    Example:
        let SyslogParsed = (
            Syslog
            | where Facility == "authpriv"  <- This is the relevant filter
            | where ProcessName in (...)
        );
        
        SyslogParsed
        | where SyslogMessage startswith "..."  <- This is parsing, not filtering
    
    Args:
        query: The full KQL query string
        table_name: The table name to find (e.g., "Syslog")
    
    Returns:
        The let statement block containing the table, or None if not found
    """
    if not query or not table_name:
        return None
    
    table_lower = table_name.lower()
    
    # Pattern to match let statements: let varname = (...) or let varname = {...}
    # We need to find the one that directly references our table
    let_pattern = re.compile(
        r'let\s+(\w+)\s*=\s*[\(\{]',
        re.IGNORECASE
    )
    
    for match in let_pattern.finditer(query):
        start_pos = match.end() - 1  # Position of opening ( or {
        open_char = query[start_pos]
        close_char = ')' if open_char == '(' else '}'
        
        # Find the matching closing bracket
        depth = 1
        pos = start_pos + 1
        while pos < len(query) and depth > 0:
            if query[pos] == open_char:
                depth += 1
            elif query[pos] == close_char:
                depth -= 1
            pos += 1
        
        if depth == 0:
            # Extract the block content
            block_content = query[start_pos + 1:pos - 1]
            
            # Check if this block directly references our table
            # The table should appear at the beginning of a line or after a newline/whitespace
            # Pattern: start of block or newline, then optional whitespace, then table name
            table_pattern = re.compile(
                r'(?:^|\n)\s*' + re.escape(table_name) + r'\b',
                re.IGNORECASE
            )
            if table_pattern.search(block_content):
                return block_content
    
    return None


def extract_vendor_product_from_query(query: str, table_name: Optional[str] = None) -> Dict[str, Set[str]]:
    """
    Extract DeviceVendor/DeviceProduct or EventVendor/EventProduct values from a KQL query.
    
    Args:
        query: The KQL query string to parse
        table_name: Optional table name to help determine which fields to look for
    
    Returns:
        Dictionary with keys 'vendor' and 'product', each containing a set of found values
    """
    if not query:
        return {'vendor': set(), 'product': set()}
    
    result = {'vendor': set(), 'product': set()}
    
    # Find all matches
    for match in VENDOR_PRODUCT_PATTERN.finditer(query):
        field_name = match.group(1).lower()
        value = match.group(2).strip()
        
        if not value:
            continue
        
        if field_name in ('devicevendor', 'eventvendor'):
            result['vendor'].add(value)
        elif field_name in ('deviceproduct', 'eventproduct'):
            result['product'].add(value)
    
    return result


def extract_filter_fields_from_query(query: str, tables_in_query: Optional[Set[str]] = None, 
                                       skip_asim_vendor_product: bool = False,
                                       limit_to_table_let_block: Optional[str] = None) -> Dict[str, Dict[str, List[Tuple[str, str]]]]:
    """
    Extract filter field values from a KQL query for identifying data sources.
    
    Supports:
    - Equality operators: field == "value", field =~ "value", field = "value"
    - Negative operators: field != "value", field !in (...)
    - In operator with literal list: field in ("val1", "val2")
    - In operator with case-insensitive: field in~ ("val1", "val2")
    - String operators for Syslog: has, has_any, has_all, contains, startswith, endswith
    - Negative string operators: !has, !contains, !startswith, !endswith
    
    Args:
        query: The KQL query string to parse
        tables_in_query: Optional set of table names found in the query (for context)
        skip_asim_vendor_product: If True, skip extraction of EventVendor/EventProduct
                                   (useful for ASIM parsers which SET rather than filter on these)
        limit_to_table_let_block: If provided, only extract from the let statement that
                                   directly references this table (useful for ASIM parsers
                                   where Syslog filters are in one let block and SyslogMessage
                                   parsing patterns are in subsequent union blocks)
    
    Returns:
        Dict mapping table name -> { field_name -> list of (operator, value) tuples }
        Table name is inferred from the field or marked as 'Unknown' if ambiguous
    
    Example output:
        {
            'CommonSecurityLog': {'DeviceVendor': [('==', 'Palo Alto Networks')]},
            'Syslog': {'Facility': [('==', 'authpriv')], 'SyslogMessage': [('has', 'error'), ('contains', 'warning')]},
        }
    """
    if not query:
        return {}
    
    # If limit_to_table_let_block is specified, extract and use only that block
    # This is useful for ASIM parsers where filters like Facility are in the let block
    # that references Syslog directly, not in subsequent parsing blocks
    effective_query = query
    if limit_to_table_let_block:
        let_block = extract_let_block_for_table(query, limit_to_table_let_block)
        if let_block:
            effective_query = let_block
        # If no let block found, continue with full query
    
    result: Dict[str, Dict[str, List[Tuple[str, str]]]] = {}
    tables_lower = {t.lower() for t in (tables_in_query or set())}
    
    # Extract tables that appear in THIS specific query (not from all queries in connector)
    # This helps disambiguate when multiple queries reference different MDE tables
    local_tables: Set[str] = set()
    local_table_pattern = re.compile(r'^\s*(\w+)\s*[\|\n]', re.MULTILINE)
    for match in local_table_pattern.finditer(effective_query):
        potential_table = match.group(1)
        if potential_table.lower() not in ('let', 'union', 'print', 'range', 'datatable', 'where', 'project', 'extend', 'summarize'):
            local_tables.add(potential_table)
    # Also check for union members: union Table1, Table2
    union_pattern = re.compile(r'\bunion\s+([A-Za-z_][A-Za-z0-9_]*(?:\s*,\s*[A-Za-z_][A-Za-z0-9_]*)*)', re.IGNORECASE)
    for match in union_pattern.finditer(effective_query):
        for tbl in match.group(1).split(','):
            tbl = tbl.strip()
            if tbl and tbl.lower() not in ('let', 'union', 'print', 'range', 'datatable'):
                local_tables.add(tbl)
    local_tables_lower = {t.lower() for t in local_tables}
    
    def add_filter_value(field_name: str, operator: str, value: str) -> None:
        """Helper to add a filter value with operator to the result dict."""
        if not value.strip():
            return
        
        value = value.strip()
        
        # Skip workbook parameter placeholders like {DeviceProduct}, {TypeTimeChart}
        if value.startswith('{') and value.endswith('}'):
            return  # This is a workbook parameter, not a literal value
        
        field_lower = field_name.lower()

        # Resolve the target table for this filter field via the YAML-driven rules.
        table_name = _resolve_filter_field_table(
            field_lower=field_lower,
            tables_lower=tables_lower,
            tables_in_query=tables_in_query,
            local_tables=local_tables,
            skip_asim_vendor_product=skip_asim_vendor_product,
        )
        if not table_name:
            return  # Unknown field or no matching table context

        # Normalize field name to proper casing
        field_proper = next((f for f in FILTER_FIELDS if f.lower() == field_lower), field_name)
        
        # Normalize operator (remove spaces, lowercase)
        op_normalized = operator.lower().replace(' ', '')
        
        if table_name not in result:
            result[table_name] = {}
        if field_proper not in result[table_name]:
            result[table_name][field_proper] = []
        
        # Add (operator, value) tuple if not already present
        entry = (op_normalized, value)
        if entry not in result[table_name][field_proper]:
            result[table_name][field_proper].append(entry)
    
    def parse_literal_values(values_str: str) -> List[str]:
        """Parse a comma-separated list of values, extracting quoted strings."""
        values = []
        # Match quoted strings (single or double quotes)
        quote_pattern = re.compile(r'["\']([^"\']*)["\']')
        for match in quote_pattern.finditer(values_str):
            val = match.group(1).strip()
            if val:
                values.append(val)
        return values
    
    def parse_numeric_values(values_str: str) -> List[str]:
        """Parse a comma-separated list of numeric values."""
        values = []
        # Match integers
        num_pattern = re.compile(r'(\d+)')
        for match in num_pattern.finditer(values_str):
            val = match.group(1).strip()
            if val:
                values.append(val)
        return values
    
    def is_in_extend_or_project(q: str, match_start: int) -> bool:
        """Check if a match position is preceded by extend or project on the same line."""
        line_start = q.rfind('\n', 0, match_start) + 1
        preceding_text = q[line_start:match_start].lower()
        # Check if 'extend' or 'project' appears after the last pipe on this line
        last_pipe = preceding_text.rfind('|')
        if last_pipe >= 0:
            after_pipe = preceding_text[last_pipe:]
        else:
            after_pipe = preceding_text
        return 'extend' in after_pipe or 'project' in after_pipe
    
    # Extract equality comparisons: field == "value", field =~ "value", field != "value"
    # But skip if this is an extend/project statement (setting a value, not filtering)
    for match in FILTER_EQUALITY_PATTERN.finditer(effective_query):
        field_name = match.group(1)
        operator = match.group(2)
        value = match.group(3).strip()
        
        # Skip if this is in an extend or project statement
        if is_in_extend_or_project(effective_query, match.start()):
            continue
        
        add_filter_value(field_name, operator, value)
    
    # Extract numeric equality comparisons: EventID == 4625, RecordType == 15
    for match in FILTER_NUMERIC_PATTERN.finditer(effective_query):
        field_name = match.group(1)  # EventID or RecordType
        operator = match.group(2)
        value = match.group(3).strip()
        add_filter_value(field_name, operator, value)
    
    # Extract 'in' operator with literal list: field in ("val1", "val2"), field !in (...)
    for match in FILTER_IN_LITERAL_PATTERN.finditer(effective_query):
        field_name = match.group(1)
        operator = match.group(2)  # 'in' or 'in~'
        values_str = match.group(3)
        
        # Check if this looks like literal values or a table/variable reference
        # Literal values: contain quotes like ("val1", "val2") or ('val1', 'val2')
        # Table/variable: no quotes, just an identifier like (TableName) or (variable)
        if '"' in values_str or "'" in values_str:
            # Parse literal values
            values = parse_literal_values(values_str)
            # Use 'in' as operator with all values comma-separated
            if values:
                add_filter_value(field_name, operator, ','.join(values))
        elif field_name.lower() in ('eventid', 'recordtype'):
            # EventID and RecordType can have numeric in-list: EventID in (4625, 4688), RecordType in (15, 25)
            values = parse_numeric_values(values_str)
            if values:
                add_filter_value(field_name, operator, ','.join(values))
        elif field_name.lower() == 'eventname':
            # EventName can reference a variable: EventName in~ (EventNameList)
            # Try to resolve the variable from let statements in the query
            var_name = values_str.strip()
            if var_name and var_name.isidentifier():
                # Look for let statement: let EventNameList = dynamic([...]);
                let_pattern = re.compile(
                    r'let\s+' + re.escape(var_name) + r'\s*=\s*dynamic\s*\(\s*\[([^\]]+)\]\s*\)',
                    re.IGNORECASE
                )
                let_match = let_pattern.search(effective_query)
                if let_match:
                    # Extract values from dynamic array
                    array_content = let_match.group(1)
                    values = parse_literal_values(array_content)
                    if values:
                        add_filter_value(field_name, operator, ','.join(values))
                else:
                    # Try alternative patterns:
                    # 1. let var = datatable(col:type) ["val1", "val2", ...]
                    datatable_pattern = re.compile(
                        r'let\s+' + re.escape(var_name) + r'\s*=\s*datatable\s*\([^)]*\)\s*\[([^\]]+)\]',
                        re.IGNORECASE | re.DOTALL
                    )
                    datatable_match = datatable_pattern.search(effective_query)
                    if datatable_match:
                        array_content = datatable_match.group(1)
                        values = parse_literal_values(array_content)
                        if values:
                            add_filter_value(field_name, operator, ','.join(values))
        # else: it's a table or variable reference we can't resolve, skip
    
    # Extract string operator patterns: SyslogMessage has "value", !has "value", etc.
    for match in FILTER_STRING_OP_PATTERN.finditer(effective_query):
        field_name = match.group(1)
        operator = match.group(2)
        value = match.group(3).strip()
        
        # Skip if this is in an extend or project statement
        if is_in_extend_or_project(effective_query, match.start()):
            continue
        
        add_filter_value(field_name, operator, value)
    
    # Extract has_all/has_any with multiple values: SyslogMessage has_all ('val1', 'val2', ...)
    for match in FILTER_STRING_MULTI_OP_PATTERN.finditer(effective_query):
        field_name = match.group(1)
        operator = match.group(2)  # 'has_all', 'has_any', '!has_all', '!has_any'
        values_str = match.group(3)
        
        # Skip if this is in an extend or project statement
        if is_in_extend_or_project(effective_query, match.start()):
            continue
        
        # Parse quoted values
        values = parse_literal_values(values_str)
        if values:
            # Use the operator with all values comma-separated
            add_filter_value(field_name, operator, ','.join(values))

    # ------------------------------------------------------------------
    # Generic, schema-driven extraction pass
    #
    # The whitelist passes above only catch predicates on a curated set of
    # ~25 field names. Real selection criteria also use raw table columns
    # (e.g. `RecordState == "ACTIVE"` on AwsSecurityHubFindings) and ASIM
    # normalized fields. This pass complements the whitelist by:
    #   * Stripping `let X = ...;` blocks so their RHS literals don't leak in
    #   * Tracking `extend` LHS names so predicates on derived fields are
    #     recorded under the synthetic table `_Computed`
    #   * Looking up any other identifier in VALID_COLUMN_TO_TABLES (built
    #     from `la_table_schemas.csv` + `asim_fields.csv`) and attributing
    #     it to a referenced table only when ownership is unambiguous
    # ------------------------------------------------------------------
    _load_valid_columns()
    if VALID_COLUMN_TO_TABLES or ASIM_FIELD_NAMES:
        scrubbed = _LET_STMT_PATTERN.sub(" ", effective_query)
        # Collect extend LHS names so predicates on them become _Computed.<name>
        extends_in_query: Set[str] = set()
        for ex_match in _EXTEND_BLOCK_PATTERN.finditer(scrubbed):
            for lhs in _EXTEND_LHS_PATTERN.finditer(ex_match.group(1)):
                extends_in_query.add(lhs.group(1))
        extends_lower = {e.lower(): e for e in extends_in_query}
        # Whitelist fields are handled by the loops above; skip them here
        whitelist_lower = {f.lower() for f in FILTER_FIELDS}
        # Case-insensitive index for column lookups
        col_to_tables_lower: Dict[str, Tuple[str, Set[str]]] = {
            c.lower(): (c, ts) for c, ts in VALID_COLUMN_TO_TABLES.items()
        }
        asim_lower = {f.lower(): f for f in ASIM_FIELD_NAMES}
        # Tables referenced anywhere in this query (case-insensitive)
        ref_tables: Set[str] = set(tables_in_query or set()) | local_tables
        ref_lower = {t.lower(): t for t in ref_tables}

        def attribute_field(field_name: str) -> Optional[Tuple[str, str]]:
            """Resolve (table, canonical_field) for a generic predicate field."""
            f_lower = field_name.lower()
            if f_lower in extends_lower:
                return (COMPUTED_FIELD_TABLE, extends_lower[f_lower])
            info = col_to_tables_lower.get(f_lower)
            if info:
                canonical_field, owning = info
                owners_in_query = [
                    ref_lower[t.lower()]
                    for t in owning
                    if t.lower() in ref_lower
                ]
                if len(owners_in_query) == 1:
                    return (owners_in_query[0], canonical_field)
                if len(owners_in_query) > 1:
                    return None  # ambiguous, skip
            if f_lower in asim_lower:
                for t in ref_tables:
                    if t.lower().startswith(ASIM_TABLE_PREFIXES):
                        return (t, asim_lower[f_lower])
                return None
            return None

        def add_generic(field_name: str, operator: str, value: str, match_pos: int) -> None:
            f_lower = field_name.lower()
            if f_lower in whitelist_lower:
                return  # already handled by the whitelist passes
            if f_lower in _KQL_RESERVED_NAMES:
                return
            if is_in_extend_or_project(scrubbed, match_pos):
                return
            v = (value or '').strip()
            if not v:
                return
            if v.startswith('{') and v.endswith('}'):
                return  # workbook parameter placeholder
            attr = attribute_field(field_name)
            if not attr:
                return
            table_name, canonical_field = attr
            op_normalized = operator.lower().replace(' ', '')
            if table_name not in result:
                result[table_name] = {}
            if canonical_field not in result[table_name]:
                result[table_name][canonical_field] = []
            entry = (op_normalized, v)
            if entry not in result[table_name][canonical_field]:
                result[table_name][canonical_field].append(entry)

        # 1. Generic string/equality predicates
        for m in _GENERIC_PRED_STR_PATTERN.finditer(scrubbed):
            add_generic(m.group(1), m.group(2), m.group(3), m.start())
        # 2. Generic numeric equality (skip whitelist numerics handled above)
        for m in _GENERIC_PRED_NUM_PATTERN.finditer(scrubbed):
            add_generic(m.group(1), m.group(2), m.group(3), m.start())
        # 3. Generic `in (...)` predicates - only when the parens contain literals
        for m in _GENERIC_PRED_IN_PATTERN.finditer(scrubbed):
            field_name = m.group(1)
            operator = m.group(2)
            values_str = m.group(3)
            if '"' in values_str or "'" in values_str:
                vals = parse_literal_values(values_str)
                if vals:
                    add_generic(field_name, operator, ','.join(vals), m.start())
            else:
                # Numeric in-list e.g. `EventClass in (1, 2, 3)`
                nums = parse_numeric_values(values_str)
                if nums:
                    add_generic(field_name, operator, ','.join(nums), m.start())

    return result


def format_filter_fields(filter_data: Dict[str, Dict[str, List[Tuple[str, str]]]]) -> str:
    """
    Format filter field data into a unified string format.
    
    Folds multiple equality operators (==, =~) for the same table.field into a single
    'in' operator with comma-separated values for more compact output.
    
    Args:
        filter_data: Dict from extract_filter_fields_from_query()
                     Structure: {table_name: {field_name: [(operator, value), ...]}}
    
    Returns:
        String in format: table.field operator "value" | table.field in "val1,val2" | ...
        Equality operators are folded: multiple == become 'in', multiple =~ become 'in~'
    
    Example:
        Input with multiple ==: Category == "A", Category == "B", Category == "C"
        Output: AzureDiagnostics.Category in "A,B,C"
    """
    if not filter_data:
        return ""
    
    parts = []
    for table_name in sorted(filter_data.keys()):
        fields = filter_data[table_name]
        for field_name in sorted(fields.keys()):
            entries = fields[field_name]
            
            # Group entries by operator for folding
            # Operators that can be folded: == -> in, =~ -> in~
            equality_values = []      # For == operator
            equality_ci_values = []   # For =~ operator (case-insensitive)
            other_entries = []        # Other operators (has, contains, etc.)
            
            for operator, value in entries:
                op_lower = operator.lower()
                if op_lower == '==' or op_lower == '=':
                    equality_values.append(value)
                elif op_lower == '=~':
                    equality_ci_values.append(value)
                elif op_lower == 'in' and ',' in value:
                    # Already an 'in' with multiple values - merge into equality_values
                    equality_values.extend(value.split(','))
                elif op_lower == 'in~' and ',' in value:
                    # Already an 'in~' with multiple values - merge into equality_ci_values
                    equality_ci_values.extend(value.split(','))
                elif op_lower == 'in':
                    # Single value 'in' - treat as equality
                    equality_values.append(value)
                elif op_lower == 'in~':
                    # Single value 'in~' - treat as case-insensitive equality
                    equality_ci_values.append(value)
                else:
                    other_entries.append((operator, value))
            
            # Deduplicate: if a value exists in both case-sensitive and case-insensitive,
            # keep only the case-insensitive version (it's more permissive)
            equality_ci_set = set(equality_ci_values)
            equality_values = [v for v in equality_values if v not in equality_ci_set]
            
            # Format folded equality values (case-sensitive only, after dedup)
            if equality_values:
                # Deduplicate and sort
                unique_values = sorted(set(equality_values))
                if len(unique_values) == 1:
                    parts.append(f'{table_name}.{field_name} == "{unique_values[0]}"')
                else:
                    parts.append(f'{table_name}.{field_name} in "{",".join(unique_values)}"')
            
            # Format folded case-insensitive equality values
            if equality_ci_values:
                # Deduplicate and sort
                unique_values = sorted(set(equality_ci_values))
                if len(unique_values) == 1:
                    parts.append(f'{table_name}.{field_name} =~ "{unique_values[0]}"')
                else:
                    parts.append(f'{table_name}.{field_name} in~ "{",".join(unique_values)}"')
            
            # Optimize other_entries: for has_all, if one value set is a subset of another,
            # keep only the subset (more general filter)
            # E.g., has_all "A" and has_all "A,B" -> keep only has_all "A"
            optimized_entries = _optimize_string_op_entries(other_entries)
            
            # Format other operators (after optimization)
            for operator, value in sorted(optimized_entries, key=lambda x: (x[0], x[1])):
                parts.append(f'{table_name}.{field_name} {operator} "{value}"')
    
    return ' | '.join(parts)


def _optimize_string_op_entries(entries: List[Tuple[str, str]]) -> List[Tuple[str, str]]:
    """
    Optimize string operator entries by removing redundant filters.
    
    For has_all: if one value set is a subset of another, keep only the subset
                 (the more general filter). E.g., has_all "A" subsumes has_all "A,B"
    For has_any: if one value set is a superset of another, keep only the superset
                 (the more general filter). E.g., has_any "A,B" subsumes has_any "A"
    For has/contains/startswith/endswith: if same value with different case sensitivity,
                 keep case-insensitive (e.g., keep 'has' over 'has_cs' for same value)
    """
    if not entries:
        return entries
    
    # Group by operator type
    has_all_entries = []
    has_any_entries = []
    has_entries = []      # case-insensitive
    has_cs_entries = []   # case-sensitive
    contains_entries = []
    contains_cs_entries = []
    startswith_entries = []
    startswith_cs_entries = []
    endswith_entries = []
    endswith_cs_entries = []
    other = []
    
    for op, val in entries:
        op_lower = op.lower()
        if op_lower == 'has_all':
            has_all_entries.append(val)
        elif op_lower == 'has_any':
            has_any_entries.append(val)
        elif op_lower == 'has':
            has_entries.append(val)
        elif op_lower == 'has_cs':
            has_cs_entries.append(val)
        elif op_lower == 'contains':
            contains_entries.append(val)
        elif op_lower == 'contains_cs':
            contains_cs_entries.append(val)
        elif op_lower == 'startswith':
            startswith_entries.append(val)
        elif op_lower == 'startswith_cs':
            startswith_cs_entries.append(val)
        elif op_lower == 'endswith':
            endswith_entries.append(val)
        elif op_lower == 'endswith_cs':
            endswith_cs_entries.append(val)
        else:
            other.append((op, val))
    
    result = []
    
    # Optimize has_all: keep only minimal subsets
    if has_all_entries:
        # Convert comma-separated values to sets
        value_sets = [set(v.split(',')) for v in has_all_entries]
        # Remove sets that are supersets of other sets
        minimal_sets = []
        for i, s in enumerate(value_sets):
            is_superset = False
            for j, other_s in enumerate(value_sets):
                if i != j and s > other_s:  # s is a proper superset of other_s
                    is_superset = True
                    break
            if not is_superset:
                minimal_sets.append(s)
        # Deduplicate and convert back
        seen = set()
        for s in minimal_sets:
            key = ','.join(sorted(s))
            if key not in seen:
                seen.add(key)
                result.append(('has_all', key))
    
    # Optimize has_any: keep only maximal supersets
    if has_any_entries:
        value_sets = [set(v.split(',')) for v in has_any_entries]
        maximal_sets = []
        for i, s in enumerate(value_sets):
            is_subset = False
            for j, other_s in enumerate(value_sets):
                if i != j and s < other_s:  # s is a proper subset of other_s
                    is_subset = True
                    break
            if not is_subset:
                maximal_sets.append(s)
        seen = set()
        for s in maximal_sets:
            key = ','.join(sorted(s))
            if key not in seen:
                seen.add(key)
                result.append(('has_any', key))
    
    # For has/has_cs: if same value exists in both, keep only case-insensitive
    has_set = set(has_entries)
    has_cs_filtered = [v for v in has_cs_entries if v not in has_set]
    for v in sorted(set(has_entries)):
        result.append(('has', v))
    for v in sorted(set(has_cs_filtered)):
        result.append(('has_cs', v))
    
    # Same for contains
    contains_set = set(contains_entries)
    contains_cs_filtered = [v for v in contains_cs_entries if v not in contains_set]
    for v in sorted(set(contains_entries)):
        result.append(('contains', v))
    for v in sorted(set(contains_cs_filtered)):
        result.append(('contains_cs', v))
    
    # Same for startswith
    startswith_set = set(startswith_entries)
    startswith_cs_filtered = [v for v in startswith_cs_entries if v not in startswith_set]
    for v in sorted(set(startswith_entries)):
        result.append(('startswith', v))
    for v in sorted(set(startswith_cs_filtered)):
        result.append(('startswith_cs', v))
    
    # Same for endswith
    endswith_set = set(endswith_entries)
    endswith_cs_filtered = [v for v in endswith_cs_entries if v not in endswith_set]
    for v in sorted(set(endswith_entries)):
        result.append(('endswith', v))
    for v in sorted(set(endswith_cs_filtered)):
        result.append(('endswith_cs', v))
    
    # Add remaining entries
    result.extend(other)
    
    return result


def get_filter_fields_by_table(queries: List[str], tables_in_queries: Optional[Set[str]] = None,
                                skip_asim_vendor_product: bool = False) -> Dict[str, Dict[str, List[Tuple[str, str]]]]:
    """
    Extract filter fields from multiple queries, aggregating by table.
    
    Args:
        queries: List of KQL query strings
        tables_in_queries: Optional set of all tables referenced in the queries
        skip_asim_vendor_product: If True, skip extraction of EventVendor/EventProduct
    
    Returns:
        Aggregated filter data across all queries
    """
    result: Dict[str, Dict[str, List[Tuple[str, str]]]] = {}
    
    for query in queries:
        filter_data = extract_filter_fields_from_query(query, tables_in_queries, skip_asim_vendor_product)
        for table_name, fields in filter_data.items():
            if table_name not in result:
                result[table_name] = {}
            for field_name, entries in fields.items():
                if field_name not in result[table_name]:
                    result[table_name][field_name] = []
                for entry in entries:
                    if entry not in result[table_name][field_name]:
                        result[table_name][field_name].append(entry)
    
    return result


def extract_all_queries_from_connector(data: Any) -> List[str]:
    """
    Extract all query strings from a connector JSON structure.
    Looks in graphQueries, sampleQueries, dataTypes, and connectivityCriteria(s).

    Handles three connector envelope shapes:
      - Legacy: query-bearing fields are at the top level of the JSON.
      - CCF v3 connectorDefinition: fields live under ``properties.connectorUiConfig``.
      - CCF ARM template: fields live under ``resources[*].properties.connectorUiConfig``.

    Both ``connectivityCriteria`` (CCF v3, singular) and ``connectivityCriterias``
    (legacy, plural) are accepted.

    Args:
        data: The parsed connector JSON data

    Returns:
        List of query strings found in the connector definition
    """
    queries: List[str] = []

    if not isinstance(data, dict):
        return queries

    def _collect_from_container(container: Any) -> None:
        if not isinstance(container, dict):
            return

        # graphQueries - contains baseQuery
        for gq in container.get('graphQueries', []) or []:
            if isinstance(gq, dict):
                base_query = gq.get('baseQuery', '')
                if base_query:
                    queries.append(base_query)

        # sampleQueries - contains query
        for sq in container.get('sampleQueries', []) or []:
            if isinstance(sq, dict):
                query = sq.get('query', '')
                if query:
                    queries.append(query)

        # dataTypes - contains lastDataReceivedQuery or query
        for dt in container.get('dataTypes', []) or []:
            if isinstance(dt, dict):
                query = dt.get('lastDataReceivedQuery', '') or dt.get('query', '')
                if query:
                    queries.append(query)

        # connectivityCriteria (CCF v3 singular) and connectivityCriterias (legacy plural)
        for key in ('connectivityCriteria', 'connectivityCriterias'):
            for cc in container.get(key, []) or []:
                if isinstance(cc, dict):
                    value = cc.get('value', [])
                    if isinstance(value, list):
                        for v in value:
                            if isinstance(v, str) and v.strip():
                                queries.append(v)
                    elif isinstance(value, str) and value.strip():
                        queries.append(value)

    # Top-level (legacy)
    _collect_from_container(data)

    # CCF v3 connectorDefinition: properties.connectorUiConfig
    props = data.get('properties')
    if isinstance(props, dict):
        _collect_from_container(props.get('connectorUiConfig'))

    # CCF ARM template: resources[*].properties.connectorUiConfig
    for resource in data.get('resources', []) or []:
        if isinstance(resource, dict):
            r_props = resource.get('properties')
            if isinstance(r_props, dict):
                _collect_from_container(r_props.get('connectorUiConfig'))

    return queries


def get_connector_vendor_product(data: Any) -> Dict[str, Set[str]]:
    """
    Extract all vendor/product values from a connector's queries.
    
    Args:
        data: The parsed connector JSON data
    
    Returns:
        Dictionary with 'vendor' and 'product' sets containing all found values
    """
    result = {'vendor': set(), 'product': set()}
    
    queries = extract_all_queries_from_connector(data)
    for query in queries:
        vp = extract_vendor_product_from_query(query)
        result['vendor'].update(vp['vendor'])
        result['product'].update(vp['product'])
    
    return result


def get_connector_vendor_product_by_table(data: Any) -> Dict[str, Dict[str, Set[str]]]:
    """
    Extract vendor/product values from a connector's queries, grouped by table name.
    
    Args:
        data: The parsed connector JSON data
    
    Returns:
        Dictionary mapping table names to their vendor/product values.
        Example: {'CommonSecurityLog': {'vendor': {'Cisco'}, 'product': {'ASA'}}}
    """
    result: Dict[str, Dict[str, Set[str]]] = {}
    
    queries = extract_all_queries_from_connector(data)
    
    # Pattern to extract table name from query (first table-like identifier after FROM or at the start)
    # This handles: "TableName | where ...", "TableName\n| where ...", etc.
    table_pattern = re.compile(r'^\s*(\w+)\s*[\|\n]', re.MULTILINE)
    
    for query in queries:
        # Try to extract the table name from the query
        table_match = table_pattern.search(query)
        if table_match:
            table_name = table_match.group(1)
            
            # Skip if it looks like a KQL keyword
            if table_name.lower() in ('let', 'union', 'print', 'range', 'datatable'):
                continue
            
            # Extract vendor/product from this query
            vp = extract_vendor_product_from_query(query)
            
            if vp['vendor'] or vp['product']:
                if table_name not in result:
                    result[table_name] = {'vendor': set(), 'product': set()}
                result[table_name]['vendor'].update(vp['vendor'])
                result[table_name]['product'].update(vp['product'])
    
    return result


def get_connector_filter_fields(data: Any, known_tables: Optional[Set[str]] = None,
                                 parser_filter_map: Optional[Dict[str, str]] = None) -> Dict[str, Dict[str, Set[str]]]:
    """
    Extract all filter fields from a connector's queries.
    
    This is the comprehensive replacement for get_connector_vendor_product,
    extracting not just DeviceVendor/DeviceProduct but also:
    - EventVendor/EventProduct (for ASIM)
    - ResourceType/Category (for AzureDiagnostics)
    - EventID (for WindowsEvent/SecurityEvent)
    
    Args:
        data: The parsed connector JSON data
        known_tables: Optional set of tables the connector is known to use (e.g., from table mappings).
                      This helps when queries use parser functions instead of direct table references.
        parser_filter_map: Optional mapping ``parser_name_lower -> filter_fields_str``. When a connector
                      query's leading identifier is a known parser function (e.g. ``ClarotyEvent``),
                      that parser's filter predicates are merged into the connector's extracted filters
                      against the parser's own tables. Without this, parser-function-only queries
                      yield no predicates and the connector appears unfiltered.
    
    Returns:
        Aggregated filter data: Dict[table_name][field_name] = set of values
    """
    queries = extract_all_queries_from_connector(data)
    
    # First pass: identify all tables in all queries
    all_tables: Set[str] = set()
    table_pattern = re.compile(r'^\s*(\w+)\s*[\|\n]', re.MULTILINE)
    for query in queries:
        table_match = table_pattern.search(query)
        if table_match:
            table_name = table_match.group(1)
            if table_name.lower() not in ('let', 'union', 'print', 'range', 'datatable'):
                all_tables.add(table_name)
    
    # Include known tables from table mappings (helps when queries use parser functions)
    if known_tables:
        all_tables.update(known_tables)
    
    # Second pass: extract filter fields with table context
    result = get_filter_fields_by_table(queries, all_tables)

    # Third pass: when a query's leading token is a known parser function, merge in
    # that parser's own filter predicates. This recovers selection-criteria for
    # connectors whose baseQuery is just a vendor parser call (e.g. "ClarotyEvent").
    if parser_filter_map:
        leading_pattern = re.compile(r'^\s*(\w+)')
        # Pattern matching one predicate from a filter_fields_str: "Table.Field <op> "value""
        predicate_pattern = re.compile(r'^([\w]+)\.([\w]+)\s+(\S+)\s+"([^"]*)"\s*$')
        for query in queries:
            m = leading_pattern.search(query or '')
            if not m:
                continue
            token = m.group(1)
            if token.lower() in ('let', 'union', 'print', 'range', 'datatable'):
                continue
            ff_str = parser_filter_map.get(token.lower())
            if not ff_str:
                continue
            for part in ff_str.split(' | '):
                pm = predicate_pattern.match(part.strip())
                if not pm:
                    continue
                table_name, field_name, operator, value_str = pm.group(1), pm.group(2), pm.group(3), pm.group(4)
                # Each predicate's value field may itself be a comma-separated list
                # (e.g. for `in (...)`); preserve as a single entry to mirror the
                # behaviour of extract_filter_fields_from_query.
                entry = (operator, value_str)
                if table_name not in result:
                    result[table_name] = {}
                if field_name not in result[table_name]:
                    result[table_name][field_name] = []
                if entry not in result[table_name][field_name]:
                    result[table_name][field_name].append(entry)

    return result


def parse_filter_fields_string(filter_fields_str: str) -> Dict[str, Dict[str, Set[str]]]:
    """
    Parse a filter_fields string back into a structured format.
    
    Args:
        filter_fields_str: String in format "Table.Field operator \"value\" | ..."
        
    Returns:
        Structured dict: {table_name: {field_name: set of values}}
        Note: Operators are ignored - only table, field, and values are extracted.
    """
    result: Dict[str, Dict[str, Set[str]]] = {}
    
    if not filter_fields_str:
        return result
    
    # Split by ' | ' separator
    parts = filter_fields_str.split(' | ')
    
    for part in parts:
        part = part.strip()
        if not part:
            continue
        
        # Extract Table.Field from the beginning
        # Pattern: Table.Field operator "value" or Table.Field operator "val1,val2"
        # Find first space which separates Table.Field from operator
        space_idx = part.find(' ')
        if space_idx <= 0:
            continue
        
        table_field = part[:space_idx]
        if '.' not in table_field:
            continue
        
        dot_idx = table_field.find('.')
        table_name = table_field[:dot_idx]
        field_name = table_field[dot_idx + 1:]
        
        if not table_name or not field_name:
            continue
        
        # Normalize table name to lowercase for comparison
        table_name_lower = table_name.lower()
        
        # Extract value(s) from quotes
        # Look for "..." pattern
        quote_pattern = re.compile(r'"([^"]+)"')
        quote_match = quote_pattern.search(part)
        if not quote_match:
            continue
        
        values_str = quote_match.group(1)
        
        # Split comma-separated values
        values = [v.strip() for v in values_str.split(',') if v.strip()]
        
        # Add to result
        if table_name_lower not in result:
            result[table_name_lower] = {}
        if field_name not in result[table_name_lower]:
            result[table_name_lower][field_name] = set()
        result[table_name_lower][field_name].update(values)
    
    return result


# Override mapping: AzureDiagnostics Category values that imply a specific ResourceType.
# This encodes prior knowledge that certain diagnostic log categories are produced only by
# specific Azure resource types, so a Category filter is implicitly a subset of the
# corresponding ResourceType filter.  Used by is_filter_subset() when a connector filters
# on ResourceType but the target (parser/content) only filters on Category.
CATEGORY_TO_RESOURCE_TYPE: Dict[str, str] = {
    # Azure Firewall categories → AZUREFIREWALLS
    "azurefirewallnetworkrule": "AZUREFIREWALLS",
    "azurefirewallapplicationrule": "AZUREFIREWALLS",
    "azurefirewallnatrule": "AZUREFIREWALLS",
    "azurefirewallthreatintel": "AZUREFIREWALLS",
    "azurefirewallidpssignature": "AZUREFIREWALLS",
    "azurefirewalldnsproxy": "AZUREFIREWALLS",
}


def is_filter_subset(connector_filters: Dict[str, Dict[str, Set[str]]], 
                     target_filters: Dict[str, Dict[str, Set[str]]],
                     shared_tables: Set[str]) -> bool:
    """
    Check if connector filters are a subset of target filters for shared tables.
    
    A connector matches a target (parser/content) if for each shared table:
    - All connector filter field values are contained within the target's filter values
    - If the connector filters on a field that the target doesn't filter on, no match
      (the target expects different data than what the connector provides)
    - Special case: if the connector filters on ResourceType for AzureDiagnostics and the
      target filters on Category instead, the CATEGORY_TO_RESOURCE_TYPE override is
      consulted to check whether the target's Category values imply the connector's
      ResourceType (i.e. the target is more restrictive).
    
    Args:
        connector_filters: Parsed filter fields from connector
        target_filters: Parsed filter fields from parser/content item
        shared_tables: Set of table names shared between connector and target (lowercase)
        
    Returns:
        True if connector filters are a subset (or equal) to target filters for shared tables
    """
    if not shared_tables:
        return False
    
    # For each shared table, check if connector filters are subset of target filters
    for table in shared_tables:
        conn_table_filters = connector_filters.get(table, {})
        target_table_filters = target_filters.get(table, {})
        
        # If connector has no filters for this table, that's fine (matches all)
        if not conn_table_filters:
            continue
        
        # Check each field the connector filters on
        for field_name, conn_values in conn_table_filters.items():
            target_values = target_table_filters.get(field_name, set())
            
            # If target doesn't filter on this field, check for cross-field overrides
            # before declaring orthogonal.
            if not target_values:
                # AzureDiagnostics: Category implies ResourceType
                if (table == 'azurediagnostics'
                        and field_name == 'ResourceType'
                        and 'Category' in target_table_filters):
                    # Check if ALL target Category values map to one of the
                    # connector's ResourceType values
                    target_categories = target_table_filters['Category']
                    conn_rt_lower = {v.lower() for v in conn_values}
                    implied = all(
                        CATEGORY_TO_RESOURCE_TYPE.get(cat.lower(), '').lower() in conn_rt_lower
                        for cat in target_categories
                    )
                    if implied:
                        continue  # cross-field match satisfied
                return False
            
            # Connector values must be a subset of target values
            # Case-insensitive comparison for string values
            conn_values_lower = {v.lower() for v in conn_values}
            target_values_lower = {v.lower() for v in target_values}
            
            if not conn_values_lower.issubset(target_values_lower):
                return False
    
    return True


def find_matching_connectors(target_tables: Set[str], 
                              target_filter_fields_str: str,
                              connectors_data: List[Dict[str, Any]],
                              connector_tables_map: Dict[str, List[str]] = None) -> List[Tuple[str, str, str]]:
    """
    Find connectors that match a target (parser/content item) based on shared tables and filters.
    
    A connector matches if:
    1. It shares at least one table with the target
    2. For shared tables, the connector's filter values are a subset of (or equal to) the target's filter values
       (A connector with no filter fields matches any target using the same table)
    
    Args:
        target_tables: Set of table names used by the target (lowercase normalized)
        target_filter_fields_str: Filter fields string from the target
        connectors_data: List of connector dictionaries with 'connector_id', 'filter_fields', etc.
        connector_tables_map: Optional mapping of connector_id -> list of table names
        
    Returns:
        List of (connector_id, connector_title, solution_name) tuples for matching connectors
    """
    matches: List[Tuple[str, str, str]] = []
    
    if not target_tables:
        return matches
    
    if connector_tables_map is None:
        connector_tables_map = {}
    
    # Parse target filters
    target_filters = parse_filter_fields_string(target_filter_fields_str)
    
    # Normalize target tables to lowercase
    target_tables_lower = {t.lower() for t in target_tables}
    
    for connector in connectors_data:
        connector_id = connector.get('connector_id', '')
        connector_title = connector.get('connector_title', '')
        solution_name = connector.get('solution_name', '')

        # Skip content-only connectors (they use data from other connectors, not ingest it).
        # Driven by Connector,<id>,content_only,true in solution_analyzer_overrides.csv.
        if get_connector_override_bool(connector_id, 'content_only'):
            continue
        
        # Parse connector filter fields to find tables
        conn_filter_str = connector.get('filter_fields', '')
        conn_filters = parse_filter_fields_string(conn_filter_str)
        
        # Get connector tables - try multiple sources:
        # 1. From filter_fields (tables are the keys)
        # 2. From event_vendor_product_by_table
        # 3. From connector_tables_map (main mapping data)
        conn_tables = set(conn_filters.keys())
        
        # If connector has no filter fields, check if we can infer tables from event_vendor_product_by_table
        if not conn_tables:
            evp_by_table = connector.get('event_vendor_product_by_table', '')
            if evp_by_table:
                for part in evp_by_table.split(' | '):
                    if ':' in part:
                        table = part.split(':')[0].strip().lower()
                        if table:
                            conn_tables.add(table)
        
        # If still no tables, get from connector_tables_map
        if not conn_tables:
            mapping_tables = connector_tables_map.get(connector_id, [])
            conn_tables = {t.lower() for t in mapping_tables}
        
        if not conn_tables:
            continue
        
        # Exclude tables that are only referenced in JOIN examples (not actual ingested tables).
        # Driven by Connector,<id>,exclude_tables,table1;table2 in solution_analyzer_overrides.csv.
        excluded_tables = get_connector_override_set(connector_id, 'exclude_tables')
        conn_tables = conn_tables - excluded_tables
        
        if not conn_tables:
            continue
        
        # Check for shared tables
        shared_tables = target_tables_lower & conn_tables
        
        if not shared_tables:
            continue
        
        # Check if connector filters are subset of target filters
        # Note: A connector with no filters matches any target (it provides all data from the table)
        if is_filter_subset(conn_filters, target_filters, shared_tables):
            matches.append((connector_id, connector_title, solution_name))
    
    return matches


def associate_connectors_to_items(
    items: List[Dict[str, Any]],
    connectors_data: List[Dict[str, Any]],
    connector_tables_map: Dict[str, List[str]] = None,
    tables_key: str = 'tables',
    filter_fields_key: str = 'filter_fields',
    item_type_name: str = 'items',
    name_key: str = 'parser_name',
    connector_assoc_overrides: List[ConnectorAssociationOverride] = None,
) -> None:
    """
    Associate connectors to items (ASIM parsers or content items) based on shared tables and filters.
    
    Adds 'associated_connectors' and 'associated_solutions' fields to each item.
    
    Args:
        items: List of item dictionaries (ASIM parsers or content items)
        connectors_data: List of connector dictionaries
        connector_tables_map: Optional mapping of connector_id -> list of table names
        tables_key: Key name for tables field in items
        filter_fields_key: Key name for filter fields in items
        item_type_name: Name for progress display (e.g., 'ASIM parsers', 'content items')
        name_key: Key name for item name (for override matching)
        connector_assoc_overrides: List of connector association overrides
    """
    if connector_tables_map is None:
        connector_tables_map = {}
    if connector_assoc_overrides is None:
        connector_assoc_overrides = []
    
    total_items = len(items)
    for idx, item in enumerate(items, 1):
        # Progress heartbeat every 500 items or at start
        if idx == 1 or idx % 500 == 0:
            log_print(f"    Processing {item_type_name}: {idx}/{total_items}...")
        # Get tables for this item
        tables_str = item.get(tables_key, '')
        if isinstance(tables_str, str):
            tables = {t.strip().lower() for t in tables_str.split(',') if t.strip()}
        elif isinstance(tables_str, (list, set)):
            tables = {str(t).lower() for t in tables_str}
        else:
            tables = set()
        
        # Get item name for override matching
        item_name = item.get(name_key, '')
        
        # Check for connector association overrides first
        override_result = apply_connector_association_override(tables, item_name, connector_assoc_overrides)
        if override_result:
            # Apply the override - use the forced connector and solution
            connector_id, solution_name = override_result
            item['associated_connectors'] = connector_id
            item['associated_solutions'] = solution_name if solution_name else ''
            continue
        
        # Get filter fields for this item
        filter_fields_str = item.get(filter_fields_key, '')
        
        # Find matching connectors
        matches = find_matching_connectors(tables, filter_fields_str, connectors_data, connector_tables_map)
        
        # Extract unique connector IDs and solution names
        connector_ids = sorted(set(m[0] for m in matches))
        solution_names = sorted(set(m[2] for m in matches if m[2]))
        
        # Add to item
        item['associated_connectors'] = ', '.join(connector_ids)
        item['associated_solutions'] = ', '.join(solution_names)


# Token validation sets
PARSER_NAME_KEYS = {"functionname", "functionalias"}

# Minimal blocklist - only tokens that could cause specific issues
# Most validation is now done via whitelist (tables_reference.csv) + _CL suffix check
BLOCKED_TOKENS = {
    # Incomplete or invalid _CL patterns
    "_cl",
    "_indicators_cl",
    # Template placeholders
    "{{graphqueriestablename}}",
}

# Known tables from tables_reference.csv - loaded at runtime
KNOWN_TABLES_LOWER: Set[str] = set()
# Mapping from lowercase table name to proper case (as defined in tables_reference.csv)
KNOWN_TABLES_PROPER_CASE: Dict[str, str] = {}


def load_known_tables(script_dir: Path) -> Tuple[Set[str], Dict[str, str]]:
    """
    Load known table names from tables_reference.csv.
    
    Args:
        script_dir: Path to the directory containing tables_reference.csv
    
    Returns:
        Tuple of (set of lowercase table names, dict mapping lowercase to proper case)
    """
    tables_file = script_dir / "tables_reference.csv"
    known_tables: Set[str] = set()
    proper_case_map: Dict[str, str] = {}
    
    if tables_file.exists():
        with open(tables_file, "r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                table_name = row.get("table_name", "").strip()
                if table_name:
                    lower_name = table_name.lower()
                    known_tables.add(lower_name)
                    proper_case_map[lower_name] = table_name
    
    return known_tables, proper_case_map


def normalize_table_case(table_name: str) -> str:
    """
    Normalize a table name to its proper case as defined in tables_reference.csv.
    
    Args:
        table_name: The table name to normalize
        
    Returns:
        The properly-cased table name, or the original if not found in reference
    """
    if not table_name:
        return table_name
    lower_name = table_name.lower()
    return KNOWN_TABLES_PROPER_CASE.get(lower_name, table_name)


PIPE_BLOCK_COMMANDS = {
    "project",
    "project-away",
    "project-keep",
    "project-rename",
    "project-reorder",
    "extend",
    "summarize",
    "sort",
    "order",
    "top",
    "take",
    "limit",
    "parse",
}


def is_valid_table_candidate(
    token: Optional[str],
    *,
    allow_parser_names: bool = False,
    known_parser_names: Optional[Set[str]] = None,
) -> bool:
    """
    Check if a token is a valid table candidate.
    
    Uses tables_reference.csv as the authoritative source for known Azure Monitor tables,
    plus allows custom log tables (ending with _CL), ASIM parser functions, and
    solution-specific parser names.
    
    Args:
        token: The token to validate
        allow_parser_names: If True, also allow names ending with _parser
        known_parser_names: Optional set of known parser names (normalized to lowercase)
                           that should be treated as valid table candidates
    
    Returns:
        True if the token is a valid table candidate, False otherwise
    """
    if not isinstance(token, str):
        return False
    cleaned = token.strip()
    if not cleaned:
        return False
    lowered = cleaned.lower()
    
    # Reject tokens in the minimal blocklist
    if lowered in BLOCKED_TOKENS:
        return False
    
    # Reject numeric values and time spans
    if lowered.isdigit():
        return False
    if re.fullmatch(r"\d+[smhd]", lowered):
        return False
    if cleaned[0].isdigit():
        return False
    
    # Filter out ARM template expressions (e.g., @{if(...), variables('...'), parameters('...'))
    if '@{' in cleaned or '@(' in cleaned:
        return False
    if cleaned.startswith("@") or cleaned.startswith("variables(") or cleaned.startswith("parameters("):
        return False
    
    # Filter out bracket expressions and ARM parameter references
    if cleaned.startswith("[") or "parameters(" in lowered or "variables(" in lowered:
        return False
    
    # Filter out Logic App expressions
    if "triggerbody()" in lowered or "body(" in lowered:
        return False
    
    # Filter names that start with dot
    if cleaned.startswith("."):
        return False
    
    # Filter names that are too short (less than 3 chars)
    if len(cleaned) < 3:
        return False
    
    # Allow custom log tables (ending with _CL)
    if lowered.endswith("_cl"):
        return True
    
    # ASIM parser function names (e.g., ASimAuditEvent, imDns, _Im_Dns, _ASim_NetworkSession)
    # are NOT treated as tables. They are neither _CL tables nor in the Azure Monitor table
    # reference. Real ASIM log tables (e.g., ASimAuditEventLogs, ASimDnsActivityLogs) ARE in
    # the reference and pass the KNOWN_TABLES_LOWER check below.
    
    # Reject names starting with underscore (parser functions like _Im_*, _ASim_*, etc.)
    if lowered.startswith("_"):
        return False
    
    # Reject parser function names unless explicitly allowed
    if lowered.endswith("_parser") and not allow_parser_names:
        return False
    
    # Check if the token is a known parser name (solution-specific parsers)
    if known_parser_names and lowered in known_parser_names:
        return True
    
    # Check if the table is in the known tables reference list
    if KNOWN_TABLES_LOWER and lowered in KNOWN_TABLES_LOWER:
        return True
    
    # If KNOWN_TABLES_LOWER is not loaded yet (e.g., during module import),
    # fall back to allowing names that don't look like obvious variables
    if not KNOWN_TABLES_LOWER:
        # Basic heuristic: reject obvious KQL variable patterns
        # This is only used as fallback when tables_reference.csv hasn't been loaded
        obvious_variable_prefixes = ('filtered', 'aggregated', 'temp', 'tmp', 'my')
        for prefix in obvious_variable_prefixes:
            if lowered.startswith(prefix):
                return False
        return True
    
    # Table not in known tables list - reject it
    return False


def is_true_table_name(value: Optional[str]) -> bool:
    if not isinstance(value, str):
        return False
    stripped = value.strip()
    lowered = stripped.lower()
    # Reject ARM-template expressions captured as literal table names
    # (e.g. "[parameters('PlaybookName')]_CL", "[variables('Sentinel_LogName')]_CL").
    if stripped.startswith("[") or "parameters(" in lowered or "variables(" in lowered:
        return False
    return lowered.endswith("_cl")


def prefers_asim_name(value: Optional[str]) -> bool:
    return isinstance(value, str) and value.strip().lower().startswith("asim")


PLURAL_TABLE_CORRECTIONS = {
    "securityevents": "SecurityEvent",
    "windowsevents": "WindowsEvent",
}


# Connector association override - parsed from main overrides file
# Entity=connector_association, Pattern=table(s), Field=match_type, Value=connector_id|solution_name
class ConnectorAssociationOverride:
    """Represents a rule for overriding connector associations for parsers/content items.
    
    Parsed from the main overrides file with Entity='connector_association':
    - Field specifies match type: 'tables_only', 'tables_include', or 'name_pattern'
    - Pattern is the table names (comma-separated) or regex for name matching
    - Value is 'connector_id|solution_name'
    """
    def __init__(self, match_type: str, pattern: str, value: str):
        self.match_type = match_type.lower().strip()  # 'tables_only', 'tables_include', 'name_pattern'
        self.pattern = pattern.strip()
        
        # Parse connector_id and solution_name from value (format: connector_id|solution_name)
        parts = value.split('|', 1)
        self.connector_id = parts[0].strip() if parts else ''
        self.solution_name = parts[1].strip() if len(parts) > 1 else ''
        
        # For table-based overrides, parse the table list
        if self.match_type in ('tables_only', 'tables_include'):
            self.tables = {t.strip().lower() for t in self.pattern.split(',') if t.strip()}
            self.regex = None
        else:
            # For name_pattern, compile regex
            self.tables = set()
            try:
                self.regex = re.compile(f"^{self.pattern}$", re.IGNORECASE)
            except re.error:
                self.regex = None
    
    def matches(self, item_tables: Set[str], item_name: str = '') -> bool:
        """Check if an item matches this override rule."""
        if self.match_type == 'tables_only':
            return item_tables == self.tables and len(item_tables) > 0
        elif self.match_type == 'tables_include':
            return bool(item_tables & self.tables)
        elif self.match_type == 'name_pattern':
            return self.regex is not None and bool(self.regex.match(item_name))
        return False


def apply_connector_association_override(
    item_tables: Set[str],
    item_name: str,
    overrides: List[ConnectorAssociationOverride]
) -> Optional[Tuple[str, str]]:
    """Check if any connector association override applies to an item.
    
    Args:
        item_tables: Set of table names (lowercase) used by the item
        item_name: Name of the item
        overrides: List of ConnectorAssociationOverride objects
        
    Returns:
        Tuple of (connector_id, solution_name) if an override matches, None otherwise
    """
    for override in overrides:
        if override.matches(item_tables, item_name):
            return (override.connector_id, override.solution_name)
    return None


# Override system types
class Override:
    """Represents a single override rule from the overrides CSV."""
    def __init__(self, entity: str, pattern: str, field: str, value: str):
        self.entity = entity.lower().strip()
        self.pattern = pattern.strip()
        self.field = field.strip()
        self.value = value
        # Compile regex with anchors for full match, case insensitive
        try:
            self.regex = re.compile(f"^{self.pattern}$", re.IGNORECASE)
        except re.error:
            self.regex = None
    
    def matches(self, key: str) -> bool:
        """Check if the key matches this override's pattern."""
        if self.regex is None:
            return False
        return bool(self.regex.match(key))


def load_overrides(overrides_path: Path) -> List[Override]:
    """Load overrides from CSV file.
    
    CSV format: Entity,Pattern,Field,Value
    - Entity: table, connector, solution, or connector_association (case insensitive)
    - Pattern: regex pattern to match against key (full match, case insensitive)
    - Field: the field to override (for connector_association: match type like 'tables_only')
    - Value: the new value (for connector_association: 'connector_id|solution_name')

    The returned list is also stashed in `_LOADED_OVERRIDES` so module-level
    helpers (e.g. `get_connector_override_value`) can consult overrides without
    being threaded the list through every call site.
    """
    overrides: List[Override] = []
    if not overrides_path.exists():
        _set_loaded_overrides(overrides)
        return overrides
    
    try:
        # Use utf-8-sig to handle BOM (Byte Order Mark) from Excel
        with overrides_path.open("r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                entity = row.get("Entity", "").strip()
                pattern = row.get("Pattern", "").strip()
                field = row.get("Field", "").strip()
                value = row.get("Value", "")
                
                # Skip empty rows and connector_association (handled separately)
                if not entity or not pattern or not field:
                    continue
                if entity.lower() == 'connector_association':
                    continue  # Skip - these are handled by load_connector_association_overrides
                
                overrides.append(Override(entity, pattern, field, value))
    except Exception as e:
        print(f"Warning: Could not load overrides from {overrides_path}: {e}")
    
    _set_loaded_overrides(overrides)
    return overrides


# Module-level cache of overrides + derived per-entity-field lookup indexes.
# Populated by `load_overrides`. The lookup indexes are computed lazily from
# `_LOADED_OVERRIDES` on first access via `_get_override_lookup`.
_LOADED_OVERRIDES: List[Override] = []
_OVERRIDE_LOOKUP_CACHE: Dict[Tuple[str, str], Dict[str, str]] = {}


def _set_loaded_overrides(overrides: List[Override]) -> None:
    """Update the module-level overrides cache and invalidate derived indexes."""
    global _LOADED_OVERRIDES
    _LOADED_OVERRIDES = overrides
    _OVERRIDE_LOOKUP_CACHE.clear()


def _get_override_lookup(entity: str, field: str) -> Dict[str, str]:
    """Return a lowercased pattern -> value map for overrides on (entity, field).

    Only literal (non-regex-metachar) patterns are indexed; the helper is
    designed for the simple connector-id -> value mappings that previously lived
    in hardcoded dicts. Patterns that include regex metacharacters are skipped
    here (callers expecting regex behavior should use `apply_overrides_to_row`).
    """
    cache_key = (entity.lower(), field.lower())
    cached = _OVERRIDE_LOOKUP_CACHE.get(cache_key)
    if cached is not None:
        return cached
    result: Dict[str, str] = {}
    metachars = set(".^$*+?{}[]|()\\")
    for ov in _LOADED_OVERRIDES:
        if ov.entity != cache_key[0]:
            continue
        if ov.field.lower() != cache_key[1]:
            continue
        if any(ch in metachars for ch in ov.pattern):
            continue
        result[ov.pattern.lower()] = ov.value
    _OVERRIDE_LOOKUP_CACHE[cache_key] = result
    return result


def get_connector_override_value(connector_id: str, field: str) -> Optional[str]:
    """Look up a single Connector-scoped override value by literal connector_id.

    Returns `None` if no matching override exists. Field name is
    case-insensitive; connector_id matching is case-insensitive against the
    Pattern column.
    """
    if not connector_id:
        return None
    return _get_override_lookup("connector", field).get(connector_id.lower())


def get_connector_override_set(connector_id: str, field: str) -> Set[str]:
    """Look up a Connector-scoped override that encodes a semicolon-separated set.

    Returns a lowercased set, or an empty set if no override matches. Used for
    fields like `exclude_tables` and `reported_table_exclusions`.
    """
    raw = get_connector_override_value(connector_id, field)
    if not raw:
        return set()
    return {item.strip().lower() for item in raw.split(";") if item.strip()}


def get_connector_override_bool(connector_id: str, field: str) -> bool:
    """Look up a Connector-scoped boolean override (case-insensitive `true`/`yes`/`1`)."""
    raw = get_connector_override_value(connector_id, field)
    if not raw:
        return False
    return raw.strip().lower() in {"true", "yes", "1"}


def load_connector_association_overrides(overrides_path: Path) -> List[ConnectorAssociationOverride]:
    """Load connector association overrides from the main overrides CSV file.
    
    These are rows with Entity='connector_association':
    - Pattern: table names (comma-separated) or regex for name matching
    - Field: match type ('tables_only', 'tables_include', 'name_pattern')
    - Value: 'connector_id|solution_name'
    
    Returns:
        List of ConnectorAssociationOverride objects
    """
    overrides: List[ConnectorAssociationOverride] = []
    if not overrides_path.exists():
        return overrides
    
    try:
        with overrides_path.open("r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                entity = row.get("Entity", "").strip()
                pattern = row.get("Pattern", "").strip()
                field = row.get("Field", "").strip()  # This is the match type
                value = row.get("Value", "")
                
                # Only process connector_association entries
                if entity.lower() != 'connector_association':
                    continue
                if not pattern or not field or not value:
                    continue
                
                overrides.append(ConnectorAssociationOverride(field, pattern, value))
    except Exception as e:
        print(f"Warning: Could not load connector association overrides from {overrides_path}: {e}")
    
    return overrides


def load_synthetic_connectors(overrides_path: Path) -> Dict[str, List[Dict[str, str]]]:
    """Load synthetic connector definitions from the main overrides CSV file.
    
    Synthetic connectors are connectors that cannot be auto-discovered from the
    repository (e.g., the SAP connector which uses Docker agents and has no standard
    connector definition files). They are defined via the overrides CSV with
    Entity='synthetic_connector'.
    
    CSV format:
        Entity=synthetic_connector, Pattern=<solution_folder>, Field=<property>, Value=<value>
    
    Required fields per connector:
        - connector_id: Unique connector identifier
        - title: Display title
        - publisher: Publisher name
    
    Optional fields:
        - description: Connector description (Markdown)
        - tables: Semicolon-separated list of table names
        - instruction_steps: JSON-encoded instruction steps
        - permissions: JSON-encoded permissions
    
    Multiple connectors can be defined for the same solution_folder by using
    different connector_id values. Rows are grouped by (solution_folder, connector_id).
    
    Returns:
        Dict mapping solution_folder (case-insensitive key) to list of connector dicts.
        Each connector dict has keys: connector_id, title, publisher, description,
        tables (list of str), instruction_steps, permissions.
    """
    result: Dict[str, List[Dict[str, str]]] = {}
    if not overrides_path.exists():
        return result
    
    # First pass: collect all fields grouped by (solution_folder, connector_id)
    raw: Dict[str, Dict[str, Dict[str, str]]] = {}  # folder -> {connector_id -> {field: value}}
    
    try:
        with overrides_path.open("r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                entity = row.get("Entity", "").strip()
                if entity.lower() != "synthetic_connector":
                    continue
                
                pattern = row.get("Pattern", "").strip()  # solution_folder
                field = row.get("Field", "").strip().lower()
                value = row.get("Value", "")
                
                if not pattern or not field:
                    continue
                
                folder_key = pattern.lower()
                if folder_key not in raw:
                    raw[folder_key] = {}
                
                # If this is the first field for this folder or we see connector_id,
                # use it to group. For simple case (one connector per folder),
                # all fields go into the same dict.
                # For multiple connectors, connector_id must be set before other fields.
                if field == "connector_id":
                    cid = value.strip()
                    if cid not in raw[folder_key]:
                        raw[folder_key][cid] = {"connector_id": cid}
                    else:
                        raw[folder_key][cid]["connector_id"] = cid
                else:
                    # Add to the last connector_id seen, or to a default one
                    if raw[folder_key]:
                        # Add to the last connector entry
                        last_cid = list(raw[folder_key].keys())[-1]
                        raw[folder_key][last_cid][field] = value
                    else:
                        # No connector_id yet - use placeholder
                        raw[folder_key]["_default"] = {field: value}
    except Exception as e:
        print(f"Warning: Could not load synthetic connectors from {overrides_path}: {e}")
        return result
    
    # Second pass: validate and build connector dicts
    for folder_key, connectors in raw.items():
        folder_connectors = []
        for cid, fields in connectors.items():
            connector_id = fields.get("connector_id", cid if cid != "_default" else "")
            title = fields.get("title", "")
            publisher = fields.get("publisher", "")
            
            if not connector_id or not title or not publisher:
                print(f"Warning: Synthetic connector for folder '{folder_key}' missing required fields (connector_id, title, publisher)")
                continue
            
            # Parse tables (semicolon-separated)
            tables_str = fields.get("tables", "")
            tables = [t.strip() for t in tables_str.split(";") if t.strip()] if tables_str else []
            
            folder_connectors.append({
                "connector_id": connector_id,
                "title": title,
                "publisher": publisher,
                "description": fields.get("description", ""),
                "tables": tables,
                "instruction_steps": fields.get("instruction_steps", ""),
                "permissions": fields.get("permissions", ""),
            })
        
        if folder_connectors:
            result[folder_key] = folder_connectors
    
    return result


def apply_overrides_to_row(
    row: Dict[str, str],
    overrides: List[Override],
    entity_type: str,
    key_field: str
) -> Dict[str, str]:
    """Apply matching overrides to a row.
    
    Args:
        row: The data row to modify
        overrides: List of Override objects
        entity_type: 'table', 'connector', or 'solution'
        key_field: The field name to use for pattern matching (e.g., 'table_name', 'connector_id')
    
    Returns:
        Modified row with overrides applied
    """
    key_value = row.get(key_field, "")
    if not key_value:
        return row
    
    for override in overrides:
        if override.entity != entity_type.lower():
            continue
        if override.matches(key_value):
            # Apply the override
            if override.field in row:
                row[override.field] = override.value
    
    return row


def apply_overrides_to_data(
    data: List[Dict[str, str]],
    overrides: List[Override],
    entity_type: str,
    key_field: str
) -> List[Dict[str, str]]:
    """Apply overrides to all rows in a dataset.
    
    Args:
        data: List of data rows
        overrides: List of Override objects
        entity_type: 'table', 'connector', or 'solution'
        key_field: The field name to use for pattern matching
    
    Returns:
        Modified data with overrides applied
    """
    return [apply_overrides_to_row(row, overrides, entity_type, key_field) for row in data]


def apply_plural_table_fix(name: str) -> Tuple[str, Optional[str]]:
    lowered = name.lower()
    corrected = PLURAL_TABLE_CORRECTIONS.get(lowered)
    if corrected and corrected != name:
        return corrected, name
    return name, None


def safe_relative(path: Path, base: Path) -> str:
    try:
        return path.relative_to(base).as_posix()
    except ValueError:
        return path.as_posix()


def read_json(path: Path) -> Optional[Any]:
    """
    Read and parse JSON file with tolerance for common syntax issues.
    Attempts to strip JSON comments and trailing commas before parsing.
    """
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            content = handle.read()
        
        # Try standard JSON first
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            # Attempt to clean common issues
            # 1. Strip line comments (// ...)
            lines = content.splitlines()
            cleaned_lines = []
            for line in lines:
                # Remove // comments but preserve URLs (http://, https://)
                if '//' in line:
                    # Check if it's a comment (not part of a URL)
                    parts = line.split('//')
                    if len(parts) > 1:
                        # Keep the part before // if it doesn't look like a URL
                        before = parts[0]
                        if not before.rstrip().endswith(':'):
                            cleaned_lines.append(before)
                            continue
                cleaned_lines.append(line)
            
            cleaned_content = '\n'.join(cleaned_lines)
            
            # 2. Attempt to fix trailing commas before } or ]
            import re
            cleaned_content = re.sub(r',(\s*[}\]])', r'\1', cleaned_content)
            
            # Try parsing cleaned content
            try:
                return json.loads(cleaned_content)
            except json.JSONDecodeError:
                pass
        
        # Fallback to json5 if available
        if json5 is not None:
            try:
                with path.open("r", encoding="utf-8-sig") as handle:
                    return json5.load(handle)
            except Exception as secondary_error:
                print(f"Failed to read {path}: {secondary_error}")
                return None
        
        # If all attempts failed, report the original error
        with path.open("r", encoding="utf-8-sig") as handle:
            json.load(handle)  # This will raise the original error
            
    except json.JSONDecodeError as primary_error:
        print(f"Failed to read {path}: {primary_error}")
        return None
    except Exception as exc:
        print(f"Failed to read {path}: {exc}")
        return None


def remove_string_literals(text: str) -> str:
    """
    Remove string literals from KQL query text to avoid false positives in table extraction.
    
    Handles:
    - Double-quoted strings: "text here"
    - Single-quoted strings: 'text here'
    - Verbatim strings: @"text here" (backslash is NOT an escape in these)
    - Multi-line strings with escaped quotes
    
    Args:
        text: The KQL query text
        
    Returns:
        Text with string literals replaced by empty placeholders
    """
    if not text:
        return text
    
    result = []
    i = 0
    in_string = False
    string_char = None
    is_verbatim = False  # Track if we're in a @"..." verbatim string
    
    while i < len(text):
        char = text[i]
        
        if not in_string:
            if char in '"\'':
                # Check for multi-char string prefix like @" for verbatim strings
                if i > 0 and text[i-1] == '@':
                    # Remove the @ as well (it was already added)
                    if result and result[-1] == '@':
                        result.pop()
                    is_verbatim = True
                else:
                    is_verbatim = False
                in_string = True
                string_char = char
                result.append(' ')  # Replace string with space to preserve token boundaries
            else:
                result.append(char)
        else:
            # Inside a string
            if not is_verbatim and char == '\\' and i + 1 < len(text):
                # Escape sequence - skip the next character (only for non-verbatim strings)
                i += 1
            elif char == string_char:
                # End of string
                in_string = False
                string_char = None
                is_verbatim = False
            # Don't add any characters from inside the string
        
        i += 1
    
    return ''.join(result)


def remove_datatable_content(text: str) -> str:
    """
    Remove the content inside datatable() declarations to prevent false positive table detection.
    
    datatable() in KQL has column names that look like table names (e.g., "Operation: string"),
    which can be falsely detected as table references.
    
    This function replaces datatable(...)[...] with empty strings to avoid this.
    """
    if not text or 'datatable' not in text.lower():
        return text
    
    # Pattern to match datatable(column definitions)[data array]
    # We need to handle nested parentheses and brackets
    result = []
    i = 0
    text_lower = text.lower()
    
    while i < len(text):
        # Check if we're at the start of "datatable"
        if text_lower[i:i+9] == 'datatable':
            # Find the opening parenthesis
            paren_start = text.find('(', i + 9)
            if paren_start == -1:
                result.append(text[i])
                i += 1
                continue
            
            # Check that there's only whitespace between "datatable" and "("
            between = text[i+9:paren_start].strip()
            if between:
                # There's something between datatable and (, not a datatable declaration
                result.append(text[i])
                i += 1
                continue
            
            # Find matching closing parenthesis (handling nested)
            depth = 1
            pos = paren_start + 1
            while pos < len(text) and depth > 0:
                if text[pos] == '(':
                    depth += 1
                elif text[pos] == ')':
                    depth -= 1
                pos += 1
            
            if depth != 0:
                # Unbalanced parentheses, skip this
                result.append(text[i])
                i += 1
                continue
            
            paren_end = pos - 1
            
            # Look for optional [ ] data array after the parenthesis
            bracket_end = paren_end
            # Skip whitespace and newlines
            skip_pos = paren_end + 1
            while skip_pos < len(text) and text[skip_pos] in ' \t\n\r':
                skip_pos += 1
            
            if skip_pos < len(text) and text[skip_pos] == '[':
                # Find matching closing bracket
                depth = 1
                pos = skip_pos + 1
                while pos < len(text) and depth > 0:
                    if text[pos] == '[':
                        depth += 1
                    elif text[pos] == ']':
                        depth -= 1
                    pos += 1
                if depth == 0:
                    bracket_end = pos - 1
            
            # Skip the entire datatable(...) or datatable(...)[...]
            i = bracket_end + 1
            continue
        
        result.append(text[i])
        i += 1
    
    return ''.join(result)


def remove_line_comments(text: str) -> str:
    if not text:
        return text
    return LINE_COMMENT_PATTERN.sub("", text)


def strip_pipe_command_blocks(text: str) -> str:
    if not text:
        return text
    lines = text.splitlines()
    result: List[str] = []
    skip_block = False
    for line in lines:
        stripped = line.lstrip()
        if skip_block:
            if stripped.startswith("|"):
                skip_block = False
            # Also reset skip_block on statement boundaries:
            # - Lines starting with }; (end of let function body)
            # - Lines starting with }); or ); (end of function call)
            # - Lines that look like standalone table names (potential pipeline heads)
            elif stripped.startswith("};") or stripped.startswith("});") or stripped.startswith(");"):
                skip_block = False
            # Check if line looks like a table name (word followed by nothing or just whitespace)
            # This helps catch pipeline heads like "TableName" on their own line
            elif TOKEN_PATTERN.fullmatch(stripped.rstrip(";")):
                skip_block = False
            # Reset on lines that start with "union" (union statements after pipe blocks)
            elif stripped.lower().startswith("union"):
                skip_block = False
            # Reset on lines that start with "let" (new variable assignments)
            elif stripped.lower().startswith("let "):
                skip_block = False
            else:
                continue
        if stripped.startswith("|"):
            command_parts = stripped[1:].lstrip().split()
            keyword = command_parts[0].lower() if command_parts else ""
            extended_keyword = keyword
            if keyword in {"order", "sort"} and len(command_parts) > 1:
                extended_keyword = f"{keyword} {command_parts[1].lower()}"
            if keyword in PIPE_BLOCK_COMMANDS or extended_keyword in {"order by", "sort by"}:
                # Only skip subsequent lines if this pipe command doesn't end with semicolon
                # A semicolon indicates the statement is complete
                if not stripped.rstrip().endswith(";"):
                    skip_block = True
                continue
        result.append(line)
    return "\n".join(result)


def detect_pipeline_heads(
    text: str,
    *,
    assigned_variables: Set[str],
    allow_parser_tokens: bool,
    known_parser_names: Optional[Set[str]] = None,
) -> Set[str]:
    """
    Detect table names that appear as pipeline heads by analyzing query structure.
    Uses context-aware validation to distinguish tables from field names without whitelisting.
    
    Args:
        text: The query text to analyze
        assigned_variables: Set of variable names assigned via 'let' statements
        allow_parser_tokens: If True, allow names ending with _parser
        known_parser_names: Optional set of known parser names (normalized to lowercase)
    """
    if not text:
        return set()
    tokens: Set[str] = set()
    lines = text.splitlines()
    total = len(lines)
    
    # Pattern for operators that generate fields (subset of FIELD_GENERATING_PATTERN)
    # These specific operators indicate field context where identifiers on subsequent lines
    # are likely field names rather than table names
    pipeline_field_pattern = re.compile(
        r"^\s*\|\s*(project|extend|parse|mv-expand|mv-apply|summarize)\b",
        re.IGNORECASE
    )
    
    # Track if we're inside a multi-line field-generating statement
    in_field_context = False
    
    for idx, line in enumerate(lines):
        stripped = line.strip()
        
        # Any line starting with | resets the field context first
        if stripped.startswith("|"):
            in_field_context = False
            # Then check if this line starts a new field-generating operation
            if pipeline_field_pattern.match(line):
                in_field_context = True
            # But if this line also ends with a statement boundary, reset context
            # This handles cases like "| summarize make_set(x));" where the pipe line
            # ends a let function, so the next lines are in a new context
            if stripped.endswith(");") or stripped.endswith("});") or stripped.endswith("};"):
                in_field_context = False
            continue
        
        # Reset field context on statement boundaries (end of let functions, etc.)
        if stripped.startswith("};") or stripped.startswith("});") or stripped.startswith(");") or stripped == "}":
            in_field_context = False
        # Reset on lines that start with "let" (new variable assignments indicate new statement)
        if stripped.lower().startswith("let "):
            in_field_context = False
        # Reset on lines that start with "union" (union statements)
        if stripped.lower().startswith("union"):
            in_field_context = False
        
        # Skip lines in field context that don't start with |
        if in_field_context:
            continue
        
        # Now check for pipeline head candidates (non-pipe lines)
        if not stripped:
            continue
        
        candidate = stripped.rstrip(";").strip()
        if not candidate:
            continue
        if not TOKEN_PATTERN.fullmatch(candidate):
            continue
        lowered = candidate.lower()
        if lowered in assigned_variables:
            continue
        
        # Check if followed by pipe (pipeline head pattern)
        next_idx = idx + 1
        while next_idx < total and lines[next_idx].strip() == "":
            next_idx += 1
        
        if next_idx < total and lines[next_idx].lstrip().startswith("|"):
            if is_valid_table_candidate(candidate, allow_parser_names=allow_parser_tokens, known_parser_names=known_parser_names):
                tokens.add(candidate)
    
    return tokens


def find_value_by_key(obj: Any, key: str) -> Optional[str]:
    if isinstance(obj, dict):
        for k, value in obj.items():
            if k == key and isinstance(value, str):
                return value
            result = find_value_by_key(value, key)
            if isinstance(result, str):
                return result
    elif isinstance(obj, list):
        for item in obj:
            result = find_value_by_key(item, key)
            if isinstance(result, str):
                return result
    return None


def substitute_placeholders(text: str, root: Any, cache: Dict[str, Optional[str]]) -> str:
    def _replace(match: re.Match[str]) -> str:
        placeholder = match.group(1).strip()
        if placeholder not in cache:
            cache[placeholder] = find_value_by_key(root, placeholder)
        replacement = cache.get(placeholder)
        return replacement.strip() if isinstance(replacement, str) else ""

    return PLACEHOLDER_PATTERN.sub(_replace, text)


def extract_table_token(
    raw_text: Any,
    root: Any,
    cache: Dict[str, Optional[str]],
    *,
    allow_parser_tokens: bool = False,
) -> Optional[str]:
    if not isinstance(raw_text, str):
        return None
    cleaned = raw_text.strip()
    if not cleaned:
        return None
    cleaned = remove_line_comments(cleaned)
    cleaned = substitute_placeholders(cleaned, root, cache)
    for match in TOKEN_PATTERN.finditer(cleaned):
        token = match.group(0)
        if not token:
            continue
        if token.lower() == "variables":
            continue
        resolved_token = resolve_table_token_reference(token, root, cache)
        if resolved_token:
            token = resolved_token
        return token
    return None


def extract_query_table_tokens(
    raw_text: Any,
    root: Any,
    cache: Dict[str, Optional[str]],
    *,
    allow_parser_tokens: bool = False,
    known_parser_names: Optional[Set[str]] = None,
) -> Set[str]:
    """
    Extract table names from a KQL query.
    
    Args:
        raw_text: The query text to analyze
        root: Root object for resolving references
        cache: Cache for resolved references
        allow_parser_tokens: If True, allow names ending with _parser
        known_parser_names: Optional set of known parser names (normalized to lowercase)
    
    Returns:
        Set of table names found in the query
    """
    tokens: Set[str] = set()
    if not isinstance(raw_text, str):
        token = extract_table_token(raw_text, root, cache, allow_parser_tokens=allow_parser_tokens)
        if token:
            tokens.add(token)
        return tokens
    cleaned = raw_text.strip()
    if not cleaned:
        return tokens
    without_comments = remove_line_comments(cleaned)
    without_strings = remove_string_literals(without_comments)  # Remove string literals to avoid false positives
    without_datatable = remove_datatable_content(without_strings)  # Remove datatable() content to avoid false positives
    pruned = strip_pipe_command_blocks(without_datatable)
    substituted = substitute_placeholders(pruned, root, cache)

    assigned_variables: Set[str] = set()
    for match in LET_ASSIGNMENT_PATTERN.finditer(substituted):
        variable_name = match.group(1).strip().lower()
        candidate = match.group(2).strip()
        if candidate and is_valid_table_candidate(candidate, allow_parser_names=allow_parser_tokens, known_parser_names=known_parser_names):
            candidate_lower = candidate.lower()
            if candidate_lower not in assigned_variables:
                tokens.add(candidate)
        if variable_name:
            assigned_variables.add(variable_name)

    # Detect tables in union statements
    # Union can have tables separated by commas or in parentheses
    if UNION_KEYWORD_PATTERN.search(substituted):
        for match in TOKEN_PATTERN.finditer(substituted):
            candidate = match.group(0)
            lowered = candidate.lower()
            # Skip union keywords and boolean values
            if lowered in {"union", "isfuzzy", "true", "false"}:
                continue
            # Skip variable references
            if lowered in assigned_variables:
                continue
            # Accept any valid table candidate (known tables, _CL tables, ASIM views)
            if is_valid_table_candidate(candidate, allow_parser_names=allow_parser_tokens, known_parser_names=known_parser_names):
                tokens.add(candidate)

    pipeline_tokens = detect_pipeline_heads(
        without_strings,
        assigned_variables=assigned_variables,
        allow_parser_tokens=allow_parser_tokens,
        known_parser_names=known_parser_names,
    )
    tokens.update(pipeline_tokens)
    
    # Detect inline pipeline patterns: TableName | where ...
    # This handles cases where table and pipe are on the SAME line (with optional leading whitespace)
    # Use [^\S\n]* instead of \s* to match whitespace but not newlines
    inline_pipe_pattern = re.compile(r'^[^\S\n]*([A-Za-z_][A-Za-z0-9_]*)[^\S\n]*\|', re.MULTILINE)
    for match in inline_pipe_pattern.finditer(without_strings):
        candidate = match.group(1)
        lowered = candidate.lower()
        if lowered not in assigned_variables:
            if is_valid_table_candidate(candidate, allow_parser_names=allow_parser_tokens, known_parser_names=known_parser_names):
                tokens.add(candidate)
    
    # Detect tables in parentheses followed by pipe: (TableName | ...
    # This handles patterns like let x = (AzureDiagnostics | where ...)
    paren_pipe_pattern = re.compile(r'\(\s*([A-Za-z_][A-Za-z0-9_]*)\s*\n?\s*\|', re.MULTILINE)
    for match in paren_pipe_pattern.finditer(without_strings):
        candidate = match.group(1)
        lowered = candidate.lower()
        if lowered not in assigned_variables:
            if is_valid_table_candidate(candidate, allow_parser_names=allow_parser_tokens, known_parser_names=known_parser_names):
                tokens.add(candidate)
    
    # Detect tables in braces followed by pipe: { TableName | ...
    # This handles patterns like let parser = (disabled:bool=false) { CommonSecurityLog | where ...
    brace_pipe_pattern = re.compile(r'\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\n?\s*\|', re.MULTILINE)
    for match in brace_pipe_pattern.finditer(without_strings):
        candidate = match.group(1)
        lowered = candidate.lower()
        if lowered not in assigned_variables:
            if is_valid_table_candidate(candidate, allow_parser_names=allow_parser_tokens, known_parser_names=known_parser_names):
                tokens.add(candidate)
    
    # Detect ASIM view function calls: _Im_Dns(...), _ASim_NetworkSession(...)
    # These are called like functions but reference underlying tables
    asim_view_pattern = re.compile(r'(_Im_[A-Za-z0-9_]+|_ASim_[A-Za-z0-9_]+)\s*\(', re.IGNORECASE)
    for match in asim_view_pattern.finditer(without_strings):
        view_name = match.group(1)
        tokens.add(view_name)
    
    token = extract_table_token(raw_text, root, cache, allow_parser_tokens=allow_parser_tokens)
    if token and is_valid_table_candidate(token, allow_parser_names=allow_parser_tokens, known_parser_names=known_parser_names):
        tokens.add(token)
    return {
        token
        for token in tokens
        if is_valid_table_candidate(token, allow_parser_names=allow_parser_tokens, known_parser_names=known_parser_names)
        or (allow_parser_tokens and isinstance(token, str) and token.lower().endswith("_parser"))
    }


def extract_tables_from_table_json(table_json_path: Path) -> Dict[str, Dict[str, Any]]:
    """
    Extract table names from *_Table.json files.
    
    These files define Log Analytics custom tables and contain the table name
    in the "name" field at the root level or nested under "properties.schema".
    
    Args:
        table_json_path: Path to the *_Table.json file
        
    Returns:
        Dictionary mapping table names to their metadata
    """
    tables: Dict[str, Dict[str, Any]] = {}
    
    data = read_json(table_json_path)
    if data is None:
        return tables
    
    def extract_name(obj: Any) -> Optional[str]:
        if isinstance(obj, dict):
            # Direct "name" field
            name = obj.get("name")
            if isinstance(name, str) and name.strip():
                # Check it looks like a table name (not a DCR or resource name)
                name_clean = name.strip()
                # Trust names in _Table.json files - only filter obvious non-tables
                if name_clean and not name_clean.startswith("[") and not name_clean.startswith("{{"):
                    return name_clean
            # Nested under properties.schema.name
            props = obj.get("properties")
            if isinstance(props, dict):
                schema = props.get("schema")
                if isinstance(schema, dict):
                    schema_name = schema.get("name")
                    if isinstance(schema_name, str) and schema_name.strip():
                        name_clean = schema_name.strip()
                        # Trust names in _Table.json files - only filter obvious non-tables
                        if name_clean and not name_clean.startswith("[") and not name_clean.startswith("{{"):
                            return name_clean
        return None
    
    # Handle both single object and array formats
    if isinstance(data, list):
        for item in data:
            table_name = extract_name(item)
            if table_name:
                tables[table_name] = {
                    "has_mismatch": False,
                    "actual_table": None,
                    "sources": {"table_json_file"},
                }
    else:
        table_name = extract_name(data)
        if table_name:
            tables[table_name] = {
                "has_mismatch": False,
                "actual_table": None,
                "sources": {"table_json_file"},
            }
    
    return tables


def extract_tables_from_dcr_json(dcr_json_path: Path) -> Dict[str, Dict[str, Any]]:
    """
    Extract table names from *_DCR.json files (Data Collection Rule definitions).
    
    DCR files contain table names in ``dataFlows``.
    For each flow, ``outputStream`` is authoritative for destination table names.
    If ``outputStream`` is missing, ``streams`` is used as a fallback.
    Stream values are normalized by stripping ``Microsoft-`` / ``Custom-`` and
    a leading ``Sentinel`` token.
    
    Args:
        dcr_json_path: Path to the *_DCR.json file
        
    Returns:
        Dictionary mapping table names to their metadata
    """
    tables: Dict[str, Dict[str, Any]] = {}
    
    data = read_json(dcr_json_path)
    if data is None:
        return tables
    
    def extract_output_streams(obj: Any) -> Set[str]:
        """Extract destination table names from DCR dataFlows."""
        found_tables: Set[str] = set()
        
        if isinstance(obj, dict):
            # Check dataFlows array
            data_flows = obj.get("dataFlows") or obj.get("properties", {}).get("dataFlows")
            if isinstance(data_flows, list):
                for flow in data_flows:
                    if isinstance(flow, dict):
                        # Prefer outputStream (destination table); fall back to streams.
                        output_streams = []
                        output_stream = flow.get("outputStream")
                        if isinstance(output_stream, str):
                            output_streams.append(output_stream)
                        else:
                            streams = flow.get("streams")
                            if isinstance(streams, list):
                                output_streams.extend(s for s in streams if isinstance(s, str))
                        
                        for output_stream in output_streams:
                            # Normalize stream names to table names
                            table_name = output_stream.strip()
                            if table_name.startswith("Microsoft-"):
                                table_name = table_name[len("Microsoft-"):]
                            elif table_name.startswith("Custom-"):
                                table_name = table_name[len("Custom-"):]
                            if table_name.startswith("Sentinel"):
                                table_name = table_name[len("Sentinel"):]
                            
                            # Skip if it looks like an expression or placeholder
                            if table_name and not table_name.startswith("[") and not table_name.startswith("{{"):
                                # Trust tables from DCR files - don't require them to be in known tables list
                                found_tables.add(table_name)
            
            # Also check nested properties
            props = obj.get("properties")
            if isinstance(props, dict):
                found_tables.update(extract_output_streams(props))
        
        return found_tables
    
    # Handle both single object and array formats
    if isinstance(data, list):
        for item in data:
            for table_name in extract_output_streams(item):
                tables[table_name] = {
                    "has_mismatch": False,
                    "actual_table": None,
                    "sources": {"dcr_json_file"},
                }
    else:
        for table_name in extract_output_streams(data):
            tables[table_name] = {
                "has_mismatch": False,
                "actual_table": None,
                "sources": {"dcr_json_file"},
            }
    
    return tables


def extract_schema_from_dcr_json(dcr_json_path: Path) -> List[Dict[str, str]]:
    """
    Extract table schema information from *_DCR.json files (Data Collection Rule definitions).
    
    DCR files contain:
    - streamDeclarations: stream names mapped to column definitions (name and type)
    - dataFlows: mapping from input streams to output tables, with optional transformKql
    
    This function produces one row per column per output table, including the stream name,
    transform KQL, and source DCR file path.
    
    Args:
        dcr_json_path: Path to the *_DCR.json file
        
    Returns:
        List of dicts with keys: table_name, column_name, column_type, stream_name,
        dcr_file, transform_kql
    """
    schema_rows: List[Dict[str, str]] = []
    
    data = read_json(dcr_json_path)
    if data is None:
        return schema_rows
    
    def process_dcr_object(obj: Any) -> List[Dict[str, str]]:
        """Process a single DCR object and extract schema rows."""
        rows: List[Dict[str, str]] = []
        if not isinstance(obj, dict):
            return rows
        
        # Get streamDeclarations - may be at top level or under properties
        stream_decls = obj.get("streamDeclarations") or obj.get("properties", {}).get("streamDeclarations")
        if not isinstance(stream_decls, dict):
            return rows
        
        # Get dataFlows - may be at top level or under properties
        data_flows = obj.get("dataFlows") or obj.get("properties", {}).get("dataFlows")
        if not isinstance(data_flows, list):
            return rows
        
        # Build mapping: stream_name -> list of (table_name, transform_kql)
        stream_to_outputs: Dict[str, List[Tuple[str, str]]] = {}
        for flow in data_flows:
            if not isinstance(flow, dict):
                continue
            output_stream = flow.get("outputStream", "")
            if not isinstance(output_stream, str) or not output_stream.strip():
                continue
            
            # Strip "Microsoft-" or "Custom-" prefix to get table name
            table_name = output_stream.strip()
            if table_name.startswith("Microsoft-"):
                table_name = table_name[len("Microsoft-"):]
            elif table_name.startswith("Custom-"):
                table_name = table_name[len("Custom-"):]
            
            # Skip expressions/placeholders
            if not table_name or table_name.startswith("[") or table_name.startswith("{{"):
                continue
            
            transform_kql = flow.get("transformKql", "")
            if not isinstance(transform_kql, str):
                transform_kql = ""
            
            streams = flow.get("streams", [])
            if isinstance(streams, list):
                for stream in streams:
                    if isinstance(stream, str) and stream.strip():
                        if stream not in stream_to_outputs:
                            stream_to_outputs[stream] = []
                        stream_to_outputs[stream].append((table_name, transform_kql))
        
        # For each stream declaration, emit columns mapped to output tables
        for stream_name, stream_def in stream_decls.items():
            if not isinstance(stream_def, dict):
                continue
            columns = stream_def.get("columns")
            if not isinstance(columns, list):
                continue
            
            # Find which output tables this stream maps to
            outputs = stream_to_outputs.get(stream_name, [])
            if not outputs:
                # Stream declared but not referenced in dataFlows - skip
                continue
            
            for table_name, transform_kql in outputs:
                # When a non-trivial transformKql is present, the stream columns represent
                # the INPUT schema (vendor's raw data), not the OUTPUT table schema.
                # The transform reshapes the data into the output table format.
                # Only emit columns when there's no transform (columns map 1:1 to output).
                transform_stripped = transform_kql.strip() if transform_kql else ""
                if transform_stripped and transform_stripped != "source":
                    # Transform present - stream columns are input schema, not output table columns.
                    # Still record the DCR relationship but don't emit individual columns.
                    continue
                
                for col in columns:
                    if not isinstance(col, dict):
                        continue
                    col_name = col.get("name", "")
                    col_type = col.get("type", "")
                    if not col_name:
                        continue
                    rows.append({
                        "table_name": table_name,
                        "column_name": col_name,
                        "column_type": col_type,
                        "stream_name": stream_name,
                        "dcr_file": "",  # Will be set by caller
                        "transform_kql": transform_kql,
                    })
        
        return rows
    
    # Handle both single object and array formats
    if isinstance(data, list):
        for item in data:
            schema_rows.extend(process_dcr_object(item))
    else:
        schema_rows.extend(process_dcr_object(data))
    
    return schema_rows


def extract_schema_from_custom_tables_dir(custom_tables_dir: Path) -> Dict[str, List[Dict[str, str]]]:
    """
    Extract table column schemas from .script/tests/KqlvalidationsTests/CustomTables JSON files.
    
    Each JSON file has the format:
        {"name": "TableName", "Properties": [{"Name": "ColName", "Type": "String"}, ...]}
    
    Type values are normalized to lowercase KQL types (string, datetime, dynamic, int, long, 
    real, bool, guid).
    
    Args:
        custom_tables_dir: Path to the CustomTables directory
        
    Returns:
        Dict mapping table_name -> list of column dicts with keys: column_name, column_type
    """
    # Normalize type strings to standard KQL types
    TYPE_MAP = {
        "string": "string",
        "datetime": "datetime",
        "date/time": "datetime",
        "system.datetime": "datetime",
        "timestamp": "datetime",
        "timetamp": "datetime",
        "dynamic": "dynamic",
        "object": "dynamic",
        "system.object": "dynamic",
        "real": "real",
        "double": "real",
        "system.double": "real",
        "int": "int",
        "int32": "int",
        "integer": "int",
        "long": "long",
        "int64": "long",
        "bigint": "long",
        "bool": "bool",
        "boolean": "bool",
        "guid": "guid",
        "sbyte": "int",
        "system.sbyte": "int",
        "system.string": "string",
    }
    
    result: Dict[str, List[Dict[str, str]]] = {}
    
    if not custom_tables_dir.is_dir():
        return result
    
    for json_file in sorted(custom_tables_dir.glob("*.json")):
        try:
            raw = json_file.read_text(encoding="utf-8-sig")
            # Handle trailing commas (some files have them)
            raw = re.sub(r',\s*([}\]])', r'\1', raw)
            data = json.loads(raw)
        except Exception:
            continue
        
        if not isinstance(data, dict):
            continue
        
        # Table name: "name" or "Name"
        table_name = data.get("name") or data.get("Name") or ""
        if not table_name:
            continue
        
        properties = data.get("Properties") or data.get("properties") or []
        if not isinstance(properties, list):
            continue
        
        columns: List[Dict[str, str]] = []
        for prop in properties:
            if not isinstance(prop, dict):
                continue
            col_name = (prop.get("Name") or prop.get("name") or "").strip()
            col_type_raw = (prop.get("Type") or prop.get("type") or "").strip().rstrip(",")
            if not col_name:
                continue
            col_type = TYPE_MAP.get(col_type_raw.lower(), col_type_raw.lower())
            columns.append({"column_name": col_name, "column_type": col_type})
        
        if columns:
            # Add source file name for URL construction
            for col in columns:
                col['source_file'] = json_file.name
            result[table_name] = columns
    
    return result


def extract_schema_from_arm_table_files(solutions_dir: Path) -> Dict[str, List[Dict[str, str]]]:
    """
    Extract table column schemas from ARM table definition JSON files in connector directories.
    
    These files (commonly in CCP/CCF connector folders) have the ARM resource format:
        {"type": "Microsoft.OperationalInsights/workspaces/tables",
         "properties": {"schema": {"name": "TableName", "columns": [...]}}}
    
    Each column has: name, type, and optionally description and isDefaultDisplay.
    
    Type values are normalized to lowercase KQL types.
    
    This source is preferred over CustomTables (.script/tests/KqlvalidationsTests)
    because it's the authoritative definition from the connector, often with descriptions.
    
    Args:
        solutions_dir: Path to the Solutions directory
        
    Returns:
        Dict mapping table_name -> list of column dicts with keys:
        column_name, column_type, description, source_file, source_dir
    """
    # Normalize type strings to standard KQL types
    TYPE_MAP = {
        "string": "string",
        "datetime": "datetime",
        "date/time": "datetime",
        "system.datetime": "datetime",
        "timestamp": "datetime",
        "timetamp": "datetime",
        "dynamic": "dynamic",
        "object": "dynamic",
        "system.object": "dynamic",
        "real": "real",
        "double": "real",
        "system.double": "real",
        "int": "int",
        "int32": "int",
        "integer": "int",
        "long": "long",
        "int64": "long",
        "bigint": "long",
        "bool": "bool",
        "boolean": "bool",
        "guid": "guid",
        "sbyte": "int",
        "system.sbyte": "int",
        "system.string": "string",
    }
    
    result: Dict[str, List[Dict[str, str]]] = {}
    
    if not solutions_dir.is_dir():
        return result
    
    for sol_dir in sorted(solutions_dir.iterdir()):
        dc_dir = sol_dir / "Data Connectors"
        if not dc_dir.is_dir():
            continue
        for json_file in dc_dir.rglob("*.json"):
            try:
                raw = json_file.read_text(encoding="utf-8-sig")
                # Handle trailing commas
                raw = re.sub(r',\s*([}\]])', r'\1', raw)
                data = json.loads(raw)
            except Exception:
                continue
            
            if not isinstance(data, dict):
                continue
            
            # Check if this is an ARM table definition
            res_type = data.get("type", "")
            if res_type != "Microsoft.OperationalInsights/workspaces/tables":
                continue
            
            # Extract schema from properties.schema.columns
            props = data.get("properties", {})
            if not isinstance(props, dict):
                continue
            schema = props.get("schema", {})
            if not isinstance(schema, dict):
                continue
            
            table_name = schema.get("name", "") or data.get("name", "")
            if not table_name:
                continue
            
            raw_columns = schema.get("columns", [])
            if not isinstance(raw_columns, list):
                continue
            
            columns: List[Dict[str, str]] = []
            for col in raw_columns:
                if not isinstance(col, dict):
                    continue
                col_name = (col.get("name") or "").strip()
                col_type_raw = (col.get("type") or "").strip()
                col_desc = (col.get("description") or "").strip()
                if not col_name:
                    continue
                col_type = TYPE_MAP.get(col_type_raw.lower(), col_type_raw.lower())
                columns.append({
                    "column_name": col_name,
                    "column_type": col_type,
                    "description": col_desc,
                    "source_file": json_file.name,
                    "source_dir": str(json_file.parent.relative_to(solutions_dir)),
                })
            
            if columns and table_name not in result:
                result[table_name] = columns
    
    return result


def find_companion_table_files(connector_json_path: Path) -> Tuple[List[Path], List[Path]]:
    """
    Find companion table/DCR JSON files in the same directory as a connector JSON.
    
    These companion files often contain table definitions that aren't embedded
    in the connector definition itself (common with CCP/CCF connectors).
    
    Args:
        connector_json_path: Path to the connector JSON file
        
    Returns:
        Tuple of (table_json_paths, dcr_json_paths)
    """
    parent_dir = connector_json_path.parent
    table_files: List[Path] = []
    dcr_files: List[Path] = []
    
    for file_path in parent_dir.glob("*.json"):
        name_lower = file_path.name.lower()
        if name_lower.endswith("table.json"):
            table_files.append(file_path)
        elif name_lower.endswith("dcr.json"):
            dcr_files.append(file_path)
    
    return table_files, dcr_files


def extract_tables_from_datatypes_fallback(data: Any) -> Dict[str, Dict[str, Any]]:
    """Extract table tokens from connector ``dataTypes`` as a fallback source.

    This resolver expands placeholders (for example ``{{graphQueriesTableName}}``)
    and can use query fields (``lastDataReceivedQuery`` / ``query``) when a
    concrete ``name`` token is not available.
    """
    tables: Dict[str, Dict[str, Any]] = {}
    cache: Dict[str, Optional[str]] = {}

    def _record(tbl_name: Optional[str]) -> None:
        if not isinstance(tbl_name, str):
            return
        cleaned = tbl_name.strip()
        if not cleaned or cleaned.lower() == "let":
            return
        if cleaned not in tables:
            tables[cleaned] = {
                "has_mismatch": False,
                "actual_table": None,
                "sources": {"dataTypes"},
            }

    def _collect_from_container(container: Any) -> None:
        if not isinstance(container, dict):
            return
        for dt in container.get("dataTypes", []) or []:
            if not isinstance(dt, dict):
                continue

            name_token = extract_table_token(
                dt.get("name"),
                data,
                cache,
                allow_parser_tokens=True,
            )
            if name_token:
                _record(name_token)
                continue

            query_field = dt.get("lastDataReceivedQuery") or dt.get("query")
            for token in extract_query_table_tokens(
                query_field,
                data,
                cache,
                allow_parser_tokens=True,
            ):
                _record(token)

            if not name_token:
                query_token = extract_table_token(
                    query_field,
                    data,
                    cache,
                    allow_parser_tokens=True,
                )
                _record(query_token)

    _collect_from_container(data)
    if isinstance(data, dict):
        props = data.get("properties")
        if isinstance(props, dict):
            _collect_from_container(props.get("connectorUiConfig"))
        for resource in data.get("resources", []) or []:
            if isinstance(resource, dict):
                r_props = resource.get("properties")
                if isinstance(r_props, dict):
                    _collect_from_container(r_props.get("connectorUiConfig"))

    return tables


def is_solution_package_template(data: Any) -> bool:
    """
    Return True if an ARM template is a full *solution-package* deployment template
    rather than a standalone data-connector definition.

    Packaged Sentinel solutions emit a single ``contentPackages`` resource
    (``Microsoft.OperationalInsights/workspaces/providers/contentPackages``) that
    describes the whole solution. Such templates also bundle analytic rules,
    hunting queries, playbooks, workbooks, and parsers as ``contentTemplates``.

    These package templates are sometimes committed inside a solution's
    ``Data Connectors`` folder (e.g. ``azuredeploy_*.json``). When that happens
    they must NOT be treated as connector sources: the connectors they embed are
    already discovered from their authoritative ``*_DataConnectorDefinition.json`` /
    ``Connector_*.json`` files. Mining the package template instead produces a
    phantom connector with the wrong title (an embedded legacy resource) and a
    merged/incorrect table list.

    Detection is name-agnostic and keys solely on the presence of a
    ``contentPackages`` resource, which never appears in a genuine standalone
    connector ARM template.

    Args:
        data: Parsed JSON content of the candidate file.

    Returns:
        True if the file is a solution-package template, False otherwise.
    """
    if not isinstance(data, dict):
        return False
    resources = data.get("resources")
    if not isinstance(resources, list):
        return False
    for resource in resources:
        if isinstance(resource, dict):
            resource_type = resource.get("type")
            if isinstance(resource_type, str) and resource_type.lower().endswith("contentpackages"):
                return True
    return False


# CCF config file name patterns (lowercased for matching)
CCF_CONFIG_PATTERNS: List[str] = [
    "pollingconfig",
    "pollerconfig",
    "dataconnectorpoller",
    "datapoller",
    "_poller",
]


def find_ccf_config_file(connector_json_path: Path) -> Optional[Path]:
    """
    Find the CCF configuration file (polling/poller config) in the same directory
    as a connector definition JSON file, or in sibling *_ccp directories.
    
    CCF config files contain the actual polling/push configuration and are typically
    named with patterns like *_PollingConfig.json, *_PollerConfig.json,
    *_DataConnectorPoller.json, dataPoller.json, *_poller*.json, or connectors.json.
    Some connectors store their config in a sibling directory with a _ccp suffix.
    
    Args:
        connector_json_path: Path to the connector JSON file (usually the
            connectorDefinition file)
        
    Returns:
        Path to the CCF config file if found, None otherwise
    """
    parent_dir = connector_json_path.parent
    connector_resolved = connector_json_path.resolve()
    
    # Files to skip when searching for config files
    skip_patterns = [
        "connectordefinition", "definitions.json", "_table.", "_dcr.",
        "function.json", "host.json", "proxies.json",
        "azuredeploy", "maintemplate",
    ]
    
    def _is_skip_file(file_path: Path, name_lower: str) -> bool:
        if any(skip in name_lower for skip in skip_patterns):
            return True
        # Skip the connector JSON file itself to avoid self-referencing
        if file_path.resolve() == connector_resolved:
            return True
        return False
    
    def _search_dir_for_config(search_dir: Path) -> Optional[Path]:
        """Search a directory for CCF config files."""
        for file_path in search_dir.glob("*.json"):
            name_lower = file_path.name.lower()
            if _is_skip_file(file_path, name_lower):
                continue
            # Check named patterns
            if any(pattern in name_lower for pattern in CCF_CONFIG_PATTERNS):
                return file_path
        # Fallback: connectors.json (used by some modern CCF connectors like Bitwarden)
        connectors_json = search_dir / "connectors.json"
        if connectors_json.exists() and connectors_json.resolve() != connector_resolved:
            return connectors_json
        # Fallback: *_dataConnector.json files (Push connectors use this pattern)
        for file_path in search_dir.glob("*.json"):
            name_lower = file_path.name.lower()
            if _is_skip_file(file_path, name_lower):
                continue
            if "dataconnector" in name_lower:
                return file_path
        return None
    
    # First search in the same directory
    result = _search_dir_for_config(parent_dir)
    if result:
        return result
    
    # Search child and sibling directories with _ccp suffix
    # Child dirs (e.g., CortexXDR_ccp/ inside Data Connectors/)
    for child_dir in parent_dir.iterdir():
        if child_dir.is_dir() and child_dir.name.lower().endswith('_ccp'):
            result = _search_dir_for_config(child_dir)
            if result:
                return result
    
    # Sibling dirs (e.g., GCPAuditLogs_ccp/ next to GCPAuditLogs/)
    for sibling_dir in parent_dir.parent.iterdir():
        if sibling_dir.is_dir() and sibling_dir.name.lower().endswith('_ccp'):
            result = _search_dir_for_config(sibling_dir)
            if result:
                return result
    
    return None


def _find_field_values(obj: Any, field_name: str) -> List[Any]:
    """Recursively find all values for a given field name in a nested JSON structure."""
    results: List[Any] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == field_name:
                results.append(v)
            results.extend(_find_field_values(v, field_name))
    elif isinstance(obj, list):
        for item in obj:
            results.extend(_find_field_values(item, field_name))
    return results


def extract_legacy_ccf_capabilities(json_content: str) -> List[str]:
    """
    Extract CCF capabilities from embedded pollingConfig in a connector's primary JSON.
    
    Legacy CCF connectors have their polling configuration embedded directly in the
    ARM template under properties.pollingConfig, rather than in a separate config file.
    
    Analyzes the pollingConfig to identify:
    - Authentication method (APIKey, OAuth2, Basic, JwtToken, etc.)
    - Whether paging is configured
    - HTTP method if POST (GET is default/implied)
    
    Args:
        json_content: Full JSON text of the connector's primary ARM template
    
    Returns:
        List of capability strings (e.g., ["OAuth2", "Paging", "POST"])
    """
    try:
        data = json.loads(json_content)
    except Exception:
        return []
    
    # Find pollingConfig in ARM template resources
    polling_configs = _find_field_values(data, 'pollingConfig')
    if not polling_configs:
        return []
    
    capabilities: List[str] = []
    auth_types_seen: Set[str] = set()
    has_paging = False
    has_post = False
    
    for pc in polling_configs:
        if not isinstance(pc, dict):
            continue
        
        # Auth section
        auth = pc.get('auth', {})
        if isinstance(auth, dict):
            auth_type = auth.get('authType', '') or auth.get('type', '')
            if auth_type:
                auth_types_seen.add(auth_type)
        
        # Request section - may have paging and HTTP method
        request = pc.get('request', {})
        if isinstance(request, dict):
            http_method = request.get('httpMethod', '').upper()
            if http_method == 'POST':
                has_post = True
        
        # Paging section
        paging = pc.get('paging', {})
        if paging and isinstance(paging, dict) and len(paging) > 0:
            has_paging = True
    
    for auth_type in sorted(auth_types_seen):
        capabilities.append(auth_type)
    if has_paging:
        capabilities.append('Paging')
    if has_post:
        capabilities.append('POST')
    
    return capabilities


def extract_ccf_capabilities(config_path: Path) -> List[str]:
    """
    Extract CCF capabilities from a CCF configuration file.
    
    Analyzes the JSON configuration to identify:
    - Connector kind (RestApiPoller, Push, GCP, AmazonWebServicesS3, etc.)
    - Authentication method (APIKey, OAuth2, Basic, JwtToken, Push, Session, etc.)
    - Whether paging is configured
    - HTTP method if POST (GET is default/implied)
    - Whether MvExpand transform is used (nestedTransformName contains MvExpandTransformer)
    - Whether nested steps are used (stepType: Nested)
    
    Args:
        config_path: Path to the CCF config JSON file
        
    Returns:
        List of capability strings (e.g., ["RestApiPoller", "OAuth2", "Paging", "POST"])
    """
    try:
        data = json.loads(config_path.read_text(encoding='utf-8'))
    except Exception:
        return []
    
    capabilities: List[str] = []
    kinds_seen: Set[str] = set()
    auth_types_seen: Set[str] = set()
    has_paging = False
    has_post = False
    has_mvexpand = False
    has_nested = False
    
    # Handle both single object and array of objects
    items = data if isinstance(data, list) else [data]
    
    for item in items:
        if not isinstance(item, dict):
            continue
        
        # Extract kind
        kind = item.get('kind', '')
        if kind:
            kinds_seen.add(kind)
        
        # Get properties (capabilities are in properties for ARM templates, or at top level)
        props = item.get('properties', item)
        if not isinstance(props, dict):
            continue
        
        # Extract auth type
        auth = props.get('auth', {})
        if isinstance(auth, dict):
            auth_type = auth.get('type', '')
            if auth_type:
                auth_types_seen.add(auth_type)
        
        # Check for paging
        paging = props.get('paging', {})
        if paging and isinstance(paging, dict) and paging.get('type'):
            has_paging = True
        elif paging and isinstance(paging, dict) and len(paging) > 0:
            has_paging = True
        
        # Check HTTP method
        request = props.get('request', {})
        if isinstance(request, dict):
            http_method = request.get('httpMethod', '').upper()
            if http_method == 'POST':
                has_post = True
    
    # Deep search for MvExpand: nestedTransformName containing "MvExpandTransformer"
    for val in _find_field_values(data, 'nestedTransformName'):
        if isinstance(val, str) and 'MvExpandTransformer' in val:
            has_mvexpand = True
            break
    
    # Deep search for Nested steps: stepType == "Nested"
    for val in _find_field_values(data, 'stepType'):
        if val == 'Nested':
            has_nested = True
            break
    
    # Build ordered capability list
    # 1. Kind (if not RestApiPoller, which is the default/common kind)
    for kind in sorted(kinds_seen):
        if kind != 'RestApiPoller':
            capabilities.append(kind)
    
    # 2. Auth types (skip "Push" if kind is Push - redundant)
    for auth_type in sorted(auth_types_seen):
        if auth_type == 'Push' and 'Push' in kinds_seen:
            continue
        capabilities.append(auth_type)
    
    # 3. Other capabilities
    if has_paging:
        capabilities.append('Paging')
    if has_post:
        capabilities.append('POST')
    if has_mvexpand:
        capabilities.append('MvExpand')
    if has_nested:
        capabilities.append('Nested')
    
    return capabilities


def resolve_table_token_reference(token: str, root: Any, cache: Dict[str, Optional[str]]) -> Optional[str]:
    key = token.strip()
    if not key:
        return None
    if key not in cache:
        cache[key] = find_value_by_key(root, key)
    value = cache.get(key)
    if isinstance(value, str):
        variables = root.get("variables") if isinstance(root, dict) else None
        resolved = _resolve_arm_reference(value, variables) or value
        cleaned = resolved.strip().strip('"').strip("'")
        if cleaned and cleaned.lower() != key.lower():
            return cleaned
    return None


def extract_tables(data: Any) -> Dict[str, Dict[str, Any]]:
    tables: Dict[str, Dict[str, Any]] = {}
    cache: Dict[str, Optional[str]] = {}

    def build_method_label(path: Iterable[Any]) -> str:
        parts: List[str] = []
        for segment in path:
            if segment is None:
                continue
            if isinstance(segment, str):
                cleaned = segment.strip()
                if cleaned:
                    parts.append(cleaned)
            else:
                parts.append(str(segment))
        return ".".join(parts) if parts else "unknown"

    def record_table(
        name: Optional[str],
        *,
        mismatch: bool = False,
        actual: Optional[str] = None,
        method: str = "unknown",
    ) -> None:
        canonical_name = name.strip() if isinstance(name, str) else ""
        actual_clean = actual.strip() if isinstance(actual, str) else None
        method_label = method or "unknown"

        if mismatch:
            if actual_clean and is_true_table_name(actual_clean):
                canonical_name = actual_clean
                mismatch = False
                actual_clean = None
            elif is_true_table_name(canonical_name):
                mismatch = False
                actual_clean = None
            elif actual_clean and prefers_asim_name(actual_clean):
                canonical_name = actual_clean
                mismatch = False
                actual_clean = None
            elif prefers_asim_name(canonical_name):
                mismatch = False
                actual_clean = None
            elif actual_clean:
                canonical_name = actual_clean
                mismatch = False
                actual_clean = None

        if not canonical_name and actual_clean:
            canonical_name = actual_clean
            mismatch = False
            actual_clean = None

        if not canonical_name:
            return

        canonical_name, plural_source = apply_plural_table_fix(canonical_name)

        entry = tables.setdefault(canonical_name, {"has_mismatch": False, "actual_table": None, "sources": set()})
        entry["has_mismatch"] = entry["has_mismatch"] or mismatch
        if mismatch and actual_clean:
            entry["actual_table"] = actual_clean
        if plural_source:
            plural_list = entry.setdefault("plural_sources", [])
            if plural_source not in plural_list:
                plural_list.append(plural_source)
        sources: Set[str] = entry.setdefault("sources", set())
        sources.add(method_label)

    def walk(obj: Any, key_path: Tuple[Any, ...] = ()):  # noqa: ANN401
        if isinstance(obj, dict):
            for key, value in obj.items():
                lower_key = key.lower()
                current_path = key_path + (key,)
                method_label = build_method_label(current_path)
                if lower_key == "basequery" or lower_key == "query":
                    tokens = extract_query_table_tokens(value, data, cache, allow_parser_tokens=True)
                    if tokens:
                        for token in tokens:
                            record_table(token, method=method_label)
                    else:
                        record_table(
                            extract_table_token(value, data, cache, allow_parser_tokens=True),
                            method=method_label,
                        )
                elif key == "dataTypes" and isinstance(value, list):
                    for idx, item in enumerate(value):
                        if isinstance(item, dict):
                            item_path = current_path + (str(idx),)
                            name_method = build_method_label(item_path + ("name",))
                            name_token = extract_table_token(
                                item.get("name"),
                                data,
                                cache,
                                allow_parser_tokens=True,
                            )
                            query_key = "lastDataReceivedQuery" if item.get("lastDataReceivedQuery") else "query"
                            query_field = item.get("lastDataReceivedQuery") or item.get("query")
                            query_method = build_method_label(item_path + (query_key,))
                            query_tokens = list(
                                extract_query_table_tokens(
                                    query_field,
                                    data,
                                    cache,
                                    allow_parser_tokens=True,
                                )
                            )
                            primary_actual = query_tokens[0] if query_tokens else None
                            if not primary_actual:
                                primary_actual = extract_table_token(
                                    query_field,
                                    data,
                                    cache,
                                    allow_parser_tokens=True,
                                )
                            # Handle Table(Qualifier) pattern in dataTypes.name
                            # e.g., "Event(ThreatIntelligenceIndicator)" where the inner
                            # part is the actual table.  When a lastDataReceivedQuery
                            # exists, the existing mismatch logic already resolves this.
                            # When no query is present, use the inner part as the
                            # cross-check candidate so mismatch resolution can pick
                            # the correct table.
                            if not primary_actual and name_token:
                                raw_name = item.get("name", "")
                                if isinstance(raw_name, str):
                                    paren_match = re.match(
                                        r'^(\w+)\((\w+(?:\.\w+)*)\)$',
                                        raw_name.strip(),
                                    )
                                    if paren_match:
                                        inner_name = paren_match.group(2)
                                        if inner_name.lower() != name_token.lower():
                                            primary_actual = inner_name
                            mismatch = False
                            if name_token and primary_actual and name_token.lower() != primary_actual.lower():
                                mismatch = True
                            record_table(
                                name_token or primary_actual,
                                mismatch=mismatch,
                                actual=primary_actual,
                                method=name_method if name_token else query_method,
                            )
                            for extra_table in query_tokens[1:]:
                                record_table(extra_table, method=query_method)
                walk(value, current_path)
        elif isinstance(obj, list):
            for idx, item in enumerate(obj):
                walk(item, key_path + (str(idx),))

    walk(data)
    return tables



def find_connector_objects(data: Any) -> List[Dict[str, Any]]:
    """Find connector objects and extract description, instructionSteps, and permissions if present."""
    connectors: List[Dict[str, Any]] = []
    stack = [data]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            if {"id", "publisher", "title"}.issubset(current.keys()):
                id_value = current.get("id")
                publisher_value = current.get("publisher")
                title_value = current.get("title")
                # Allow connectors where title is a valid string (most important for display)
                # id and publisher may contain ARM variable references which we can resolve later
                if (
                    isinstance(id_value, str)
                    and isinstance(publisher_value, str)
                    and isinstance(title_value, str)
                    and "[variables(" not in title_value.lower()  # title must be literal
                ):
                    # Extract description, instructionSteps, and permissions if available
                    connector_copy = current.copy()
                    connector_copy["id_generated"] = False
                    # Resolve id if it's a variable reference - use a fallback based on title
                    if "[variables(" in id_value.lower():
                        # Try to create a reasonable id from the title
                        connector_copy["id"] = title_value.replace(" ", "").replace("-", "")
                        connector_copy["id_generated"] = True
                    # Resolve publisher if it's a variable reference - mark as unknown
                    if "[variables(" in publisher_value.lower():
                        connector_copy["publisher"] = "Unknown (ARM variable)"
                    if "descriptionMarkdown" in current:
                        connector_copy["description"] = current["descriptionMarkdown"]
                    if "instructionSteps" in current:
                        # Store instructionSteps as JSON-encoded string
                        connector_copy["instructionSteps"] = json.dumps(current["instructionSteps"])
                    if "permissions" in current:
                        # Store permissions as JSON-encoded string
                        connector_copy["permissions"] = json.dumps(current["permissions"])
                    connectors.append(connector_copy)
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)
    return connectors


def find_connectors_in_main_template(data: Any) -> List[Dict[str, Any]]:
    """
    Find connector definitions in ARM mainTemplate.json files.
    
    Some connectors (e.g., PurviewAudit kind) are only defined as ARM resources
    within the solution Package/mainTemplate.json, not as standalone JSON files
    in the Data Connectors folder. This function searches for
    ``dataConnectorDefinitions`` resources containing ``connectorUiConfig``
    with id, title, and publisher fields.
    
    Returns connector entry dicts compatible with find_connector_objects() output,
    with an additional ``tables_from_datatypes`` key containing table names
    extracted from the ``dataTypes`` section of the connector UI config.
    
    Args:
        data: Parsed JSON data from mainTemplate.json
        
    Returns:
        List of connector entry dicts with keys: id, publisher, title,
        id_generated, description, instructionSteps, permissions,
        tables_from_datatypes
    """
    connectors: List[Dict[str, Any]] = []
    if not isinstance(data, dict):
        return connectors
    
    resources = data.get("resources", [])
    if not isinstance(resources, list):
        return connectors
    
    # DFS through all resources including nested contentTemplates
    stack = list(resources)
    seen_ids: Set[str] = set()
    
    while stack:
        resource = stack.pop()
        if not isinstance(resource, dict):
            continue
        
        resource_type = resource.get("type", "")
        
        # Look for dataConnectorDefinitions resources
        if isinstance(resource_type, str) and "dataconnectordefinitions" in resource_type.lower():
            properties = resource.get("properties", {})
            if isinstance(properties, dict):
                ui_config = properties.get("connectorUiConfig", {})
                if isinstance(ui_config, dict):
                    connector_id = ui_config.get("id", "")
                    title = ui_config.get("title", "")
                    publisher = ui_config.get("publisher", "")
                    
                    # Resolve ARM variable references in the ID
                    # Generate a clean ID from the title (same as find_connector_objects)
                    id_generated = False
                    if isinstance(connector_id, str) and "[variables(" in connector_id.lower():
                        if isinstance(title, str) and title:
                            connector_id = title.replace(" ", "").replace("-", "")
                            id_generated = True
                        else:
                            continue
                    
                    # Resolve ARM variable references in publisher
                    if isinstance(publisher, str) and "[variables(" in publisher.lower():
                        publisher = "Unknown (ARM variable)"
                    
                    if (
                        isinstance(connector_id, str) and connector_id
                        and isinstance(title, str) and title
                        and isinstance(publisher, str) and publisher
                        and connector_id not in seen_ids
                    ):
                        seen_ids.add(connector_id)
                        
                        # Build connector entry compatible with find_connector_objects
                        entry: Dict[str, Any] = {
                            "id": connector_id,
                            "publisher": publisher,
                            "title": title,
                            "id_generated": id_generated,
                        }
                        
                        if "descriptionMarkdown" in ui_config:
                            entry["description"] = ui_config["descriptionMarkdown"]
                        
                        if "instructionSteps" in ui_config:
                            entry["instructionSteps"] = json.dumps(ui_config["instructionSteps"])
                        
                        if "permissions" in ui_config:
                            entry["permissions"] = json.dumps(ui_config["permissions"])
                        
                        # Extract table names from dataTypes (with placeholder expansion)
                        tables: List[str] = []
                        data_types = ui_config.get("dataTypes", [])
                        dt_cache: Dict[str, Optional[str]] = {}
                        if isinstance(data_types, list):
                            for dt in data_types:
                                if isinstance(dt, dict):
                                    tbl_name = dt.get("name", "")
                                    if isinstance(tbl_name, str) and tbl_name.strip():
                                        resolved = extract_table_token(
                                            tbl_name,
                                            ui_config,
                                            dt_cache,
                                            allow_parser_tokens=True,
                                        )
                                        if resolved:
                                            tables.append(resolved.strip())
                        
                        entry["tables_from_datatypes"] = tables
                        connectors.append(entry)
        
        # Recurse into nested resources
        nested_resources = resource.get("resources", [])
        if isinstance(nested_resources, list):
            stack.extend(nested_resources)
        
        # Also check inside properties.mainTemplate.resources for nested ARM templates
        properties = resource.get("properties", {})
        if isinstance(properties, dict):
            main_template = properties.get("mainTemplate", {})
            if isinstance(main_template, dict):
                nested = main_template.get("resources", [])
                if isinstance(nested, list):
                    stack.extend(nested)
    
    return connectors


def find_connector_readme(solution_dir: Path) -> str:
    """
    Find README.md file in Data Connectors folder for a solution.
    Returns relative path within Data Connectors folder, or empty string if not found.
    
    Args:
        solution_dir: Path to the solution directory
    
    Returns:
        Relative path to README file within Data Connectors folder, or empty string
    """


# Top-level JSON files in a solution's Data folder that look like a solution
# definition but are generated side-cars, never the authoritative definition.
_NON_DEFINITION_DATA_FILES = {"system_generated_metadata.json", "solutionmetadata.json"}

# Content arrays that only ever appear in a real solution definition file.
_SOLUTION_DEFINITION_CONTENT_KEYS = (
    "Data Connectors", "Analytic Rules", "Workbooks", "Parsers",
    "Playbooks", "Hunting Queries", "Watchlists",
)


def _looks_like_solution_definition(data: Any) -> bool:
    """Heuristic test for a solution definition JSON.

    A real definition has a top-level "Name" plus at least one content array
    (Data Connectors, Analytic Rules, Workbooks, ...). Used as a fallback when
    the standard ``Solution_*.json`` naming convention is not followed.
    """
    if not isinstance(data, dict) or "Name" not in data:
        return False
    return any(k in data for k in _SOLUTION_DEFINITION_CONTENT_KEYS)


def find_solution_json(solution_dir: Path) -> Optional[Dict[str, Any]]:
    """
    Find and read the solution definition JSON from the Data folder.
    
    The Solution JSON contains metadata like Name, Logo, Author, Version, Description,
    and lists of content items. This is more accurate than SolutionMetadata.json for
    some fields.
    
    Args:
        solution_dir: Path to the solution directory
    
    Returns:
        Parsed JSON content or None if not found
    """
    # Primary: standard Solution_*.json naming convention.
    # Check both "Data" and "data" folders (case-insensitive)
    for data_folder_name in ["Data", "data"]:
        data_dir = solution_dir / data_folder_name
        if not data_dir.exists():
            continue
        
        # Find Solution_*.json file
        for json_path in data_dir.glob("Solution_*.json"):
            data = read_json(json_path)
            if data and isinstance(data, dict):
                return data
    
    # Fallback: some solutions use a non-standard definition file name, e.g.
    # "Solutions_AzureDataLake.json" (plural), "CTM360.json" (no prefix), or
    # "OpenSystems_Solution_Input.json". When no Solution_*.json matched, scan
    # the Data folder for a definition-shaped JSON, excluding generated metadata
    # side-cars. Only adopt it when exactly one candidate is found, so a
    # "system_generated_metadata.json"-style look-alike can never be mistaken
    # for the authoritative definition.
    for data_folder_name in ["Data", "data"]:
        data_dir = solution_dir / data_folder_name
        if not data_dir.exists():
            continue
        candidates = []
        for json_path in sorted(data_dir.glob("*.json")):
            if json_path.name.lower() in _NON_DEFINITION_DATA_FILES:
                continue
            data = read_json(json_path)
            if _looks_like_solution_definition(data):
                candidates.append(data)
        if len(candidates) == 1:
            return candidates[0]
    
    return None


def extract_logo_url(logo_html: str) -> str:
    """
    Extract the URL from an HTML img tag.
    
    Args:
        logo_html: HTML img tag like '<img src="https://..." width="75px" height="75px">'
    
    Returns:
        The src URL or empty string if not found
    """
    if not logo_html:
        return ""
    
    # Match src="..." or src='...'
    match = re.search(r'src\s*=\s*["\']([^"\']+)["\']', logo_html, re.IGNORECASE)
    if match:
        return match.group(1)
    return ""
    for dc_folder_name in ["Data Connectors", "DataConnectors", "Data Connector"]:
        dc_dir = solution_dir / dc_folder_name
        if not dc_dir.exists():
            continue
        # Look for README.md or any .md file directly in Data Connectors folder
        md_files = [f for f in dc_dir.glob('*.md') if f.is_file()]
        if md_files:
            # Prefer README.md if it exists
            for md_file in md_files:
                if md_file.stem.lower() == 'readme':
                    return f"{dc_folder_name}/{md_file.name}"
            # Otherwise use the first .md file
            return f"{dc_folder_name}/{md_files[0].name}"
    return ""


def collect_solution_info(solution_dir: Path) -> Dict[str, str]:
    """
    Collect solution metadata from both SolutionMetadata.json and Solution_*.json files.
    Uses caching based on key file modification times.
    
    The Solution JSON (in Data folder) provides:
    - Name (official name, may differ from folder name)
    - Logo (HTML img tag with URL)
    - Author
    - Version  
    - Description
    
    The SolutionMetadata.json provides:
    - publisherId, offerId
    - firstPublishDate, lastPublishDate
    - support information
    - categories
    """
    # Check cache first - use SolutionMetadata.json as the cache key file
    metadata_path = solution_dir / "SolutionMetadata.json"
    cache_key_file = metadata_path if metadata_path.exists() else solution_dir
    
    cached = get_cached_analysis(cache_key_file, "solutions")
    if cached is not None:
        return cached
    
    # Read SolutionMetadata.json for publishing metadata
    metadata = read_json(metadata_path) if metadata_path.exists() else {}
    if not isinstance(metadata, dict):
        metadata = {}
    
    # Read Solution_*.json from Data folder for richer metadata
    solution_json = find_solution_json(solution_dir)
    if solution_json is None:
        solution_json = {}
    
    # Flatten support object from SolutionMetadata.json
    support = metadata.get("support", {})
    if not isinstance(support, dict):
        support = {}
    
    # Flatten author object from SolutionMetadata.json (legacy)
    author = metadata.get("author", {})
    if not isinstance(author, dict):
        author = {}
    
    # Extract categories as comma-separated string.
    # SolutionMetadata.json stores `categories` as an object whose values are
    # the actual category labels, e.g.
    #   "categories": {"domains": ["Security - Threat Protection"], "verticals": []}
    # Emit the flattened VALUES (the real domain/vertical labels), not the
    # object keys ("domains"/"verticals"), so the column carries usable
    # solution categorization that table category resolution can consume.
    categories = metadata.get("categories", {})
    if isinstance(categories, dict):
        category_values: List[str] = []
        seen_cat: Set[str] = set()
        # Preserve a stable order: domains first, then verticals, then any others.
        ordered_keys = (
            [k for k in ("domains", "verticals") if k in categories]
            + [k for k in categories.keys() if k not in ("domains", "verticals")]
        )
        for key in ordered_keys:
            vals = categories.get(key)
            if isinstance(vals, list):
                for v in vals:
                    label = str(v).strip()
                    if label and label not in seen_cat:
                        seen_cat.add(label)
                        category_values.append(label)
            elif isinstance(vals, str):
                label = vals.strip()
                if label and label not in seen_cat:
                    seen_cat.add(label)
                    category_values.append(label)
        categories_str = ",".join(category_values)
    else:
        categories_str = ""
    
    # Find README file for the solution (at solution root level)
    solution_readme_file = ""
    for readme_name in ["README.md", "readme.md", "Readme.md", "README.MD"]:
        readme_path = solution_dir / readme_name
        if readme_path.exists():
            solution_readme_file = readme_name
            break
    
    # Get name from Solution JSON (preferred) or fall back to folder name
    solution_name = solution_json.get("Name", "") or solution_dir.name
    
    # Extract logo URL from HTML img tag
    logo_html = solution_json.get("Logo", "")
    logo_url = extract_logo_url(logo_html)
    
    # Get author from Solution JSON (preferred) or SolutionMetadata.json
    solution_author = solution_json.get("Author", "") or author.get("name", "")
    
    # Get version from Solution JSON (preferred) or SolutionMetadata.json
    solution_version = solution_json.get("Version", "") or metadata.get("version", "")
    
    # Get description from Solution JSON (strip HTML/markdown for CSV)
    description = solution_json.get("Description", "")
    
    # Get dependencies from Solution JSON
    dependencies = solution_json.get("dependentDomainSolutionIds", [])
    if isinstance(dependencies, list):
        dependencies_str = ";".join(str(d) for d in dependencies if d)
    else:
        dependencies_str = ""
    
    result = {
        "solution_name": solution_name,
        "solution_folder": solution_dir.name,
        "solution_github_url": f"{GITHUB_REPO_URL}/Solutions/{quote(solution_dir.name)}",
        "solution_publisher_id": metadata.get("publisherId", ""),
        "solution_offer_id": metadata.get("offerId", ""),
        "solution_first_publish_date": metadata.get("firstPublishDate", ""),
        "solution_last_publish_date": metadata.get("lastPublishDate", ""),
        "solution_version": solution_version,
        "solution_support_name": support.get("name", ""),
        "solution_support_tier": support.get("tier", ""),
        "solution_support_link": support.get("link", ""),
        "solution_author_name": solution_author,
        "solution_categories": categories_str,
        "solution_readme_file": solution_readme_file,
        "solution_logo_url": logo_url,
        "solution_description": description,
        "solution_dependencies": dependencies_str,
    }
    
    # Cache the result
    set_cached_analysis(cache_key_file, "solutions", result)
    
    return result


# Marketplace cache filename (stored in .cache folder)
MARKETPLACE_CACHE_FILENAME = "marketplace_data.json"

# ----- Microsoft Learn data-connectors-reference anchors -----
# The mapper enriches each connector with a deep-link to its section on the
# Microsoft Learn `data-connectors-reference` page when the connector's title
# slugifies (GitHub-style) to an existing `<a name="…">` anchor on that page.
LEARN_DOCS_URL = "https://learn.microsoft.com/azure/sentinel/data-connectors-reference"
LEARN_DOCS_CACHE_FILENAME = "data_connectors_reference_anchors.json"
LEARN_DOCS_HTML_CACHE_FILENAME = "data_connectors_reference.html"
_LEARN_ANCHOR_RE = re.compile(r'<a\s+(?:[^>]*?\s+)?name="([^"]+)"', re.IGNORECASE)
_LEARN_SLUG_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")

# Trailing qualifier suffixes that Learn appends to anchor slugs but that the
# in-repo connector title may render differently (or omit). When a primary
# slug doesn't match an anchor, we strip these from both sides and try the
# bare base, then re-add each variant. Order matters: longer first.
_LEARN_QUALIFIER_SUFFIXES = (
    "using-azure-functions",
    "using-azure-function",
    "via-codeless-connector-framework",
    "via-legacy-agent",
    "polling-ccf",
    "polling-ccp",  # typo on Learn for a couple of entries
    "via-ama",
    "ccf",
    "ccp",  # typo on Learn for a couple of entries (e.g. box-events-ccp)
    "preview",
)
_LEARN_QUALIFIER_STRIP_RE = re.compile(
    r"-(?:" + "|".join(_LEARN_QUALIFIER_SUFFIXES) + r")(?=-|$)",
    re.IGNORECASE,
)
# Trailing -v<digits> on a slug (e.g., `-v1`, `-v2`). Learn typically exposes
# a single anchor per topic; stripping this from the slug base lets V1/V2
# analyzer connectors collapse onto that single Learn anchor.
_LEARN_VERSION_SUFFIX_RE = re.compile(r"-v\d+(?=-|$)", re.IGNORECASE)
# Trailing parenthesised clause on a title (e.g., `Cloudflare (Preview)`).
_LEARN_PAREN_SUFFIX_RE = re.compile(r"\s*\([^)]*\)\s*$")
# Leading bracket marketing prefix on a title (`[Recommended]`,
# `[Preview]`, `[Deprecated]`) and on a Learn anchor slug
# (`recommended-`, `preview-`, `deprecated-`).
_LEARN_BRACKET_PREFIX_RE = re.compile(
    r"^\s*\[(?:recommended|preview|deprecated)\]\s*", re.IGNORECASE
)
_LEARN_ANCHOR_PREFIX_RE = re.compile(
    r"^(?:recommended|preview|deprecated)-", re.IGNORECASE
)
_LEARN_DASH_RUN_RE = re.compile(r"-+")


def _slugify_for_learn(text: str) -> str:
    """GitHub-style slugify used by the Microsoft Learn TOC.

    Lowercases the input, replaces every run of non-alphanumeric characters
    with a single hyphen, and strips leading/trailing hyphens. This matches
    the way Learn generates anchor names for data-connectors-reference
    section headings.
    """
    if not text:
        return ""
    return _LEARN_SLUG_NON_ALNUM_RE.sub("-", text.lower()).strip("-")


# Characters that the Learn page's heading-anchor generator drops entirely
# (no replacement, no dash). Spaces and `-` are handled separately.
_LEARN_ANCHOR_DROP_RE = re.compile(r"[&/().:,;'\"!?\[\]{}|*<>=+@#$%^`~\\]")
_LEARN_ANCHOR_KEEP_RE = re.compile(r"[^a-z0-9\-]")


def _slugify_learn_anchor(text: str) -> str:
    """Reproduce the Learn data-connectors-reference anchor algorithm.

    Unlike `_slugify_for_learn` (which collapses every non-alnum run to a
    single dash), the live Learn page drops certain punctuation outright
    (so `Pub/Sub` -> `pubsub`, `Audit & Authentication` -> `audit--auth…`)
    and preserves consecutive dashes (so `XDR - Incidents` -> `xdr---incidents`).

    Rules, applied in order:
      1. Lowercase.
      2. Drop characters in `_LEARN_ANCHOR_DROP_RE` with no replacement.
      3. Replace each whitespace character with `-`.
      4. Drop any remaining non `[a-z0-9-]` character.
      5. Strip leading/trailing `-`. Consecutive `-` are preserved.
    """
    if not text:
        return ""
    s = text.lower()
    s = _LEARN_ANCHOR_DROP_RE.sub("", s)
    s = "".join("-" if c.isspace() else c for c in s)
    s = _LEARN_ANCHOR_KEEP_RE.sub("", s)
    return s.strip("-")


def fetch_learn_docs_html(cache_dir: Path, force_refresh: bool = False) -> str:
    """Fetch (and cache) the raw Learn `data-connectors-reference` HTML.

    Shared by both the anchor-set extractor and out-of-band consumers (e.g.,
    the `reports/learn_docs_audit.py` audit). The HTML is cached at
    `.cache/data_connectors_reference.html`. Returns an empty string on any
    fetch/network failure.
    """
    html_cache = cache_dir / LEARN_DOCS_HTML_CACHE_FILENAME
    if not force_refresh and html_cache.exists():
        try:
            return html_cache.read_text(encoding="utf-8")
        except Exception as e:
            log_print(f"  Warning: could not read cached Learn HTML: {e}")

    if not HAS_URLLIB:
        return ""

    log_print(f"  Fetching Microsoft Learn HTML from {LEARN_DOCS_URL} …")
    try:
        request = urllib.request.Request(
            LEARN_DOCS_URL,
            headers={"User-Agent": "Mozilla/5.0 (Azure-Sentinel-Solutions-Analyzer)"},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            html = response.read().decode("utf-8", errors="replace")
    except Exception as e:
        log_print(f"  Warning: failed to fetch Learn docs page: {e}")
        return ""

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        html_cache.write_text(html, encoding="utf-8")
        log_print(f"    Cached {len(html):,} bytes → {html_cache.name}")
    except Exception as e:
        log_print(f"  Warning: could not save Learn HTML cache: {e}")

    return html


def fetch_learn_docs_anchors(cache_dir: Path, force_refresh: bool = False) -> Set[str]:
    """Fetch (and cache) the set of `<a name="…">` anchors on the Learn page.

    The Microsoft Learn `data-connectors-reference` page is a single very
    large document (~5 MB) with one `<a name="connector-slug">` anchor per
    connector section. We fetch it at most once per cache lifetime; pass
    `--force-refresh=learn_docs` to refetch.

    Maintains two cache artefacts:
      * `data_connectors_reference.html` — the raw page (shared with the
        out-of-band audit report).
      * `data_connectors_reference_anchors.json` — the extracted anchor
        index, regenerated whenever the HTML is re-fetched.

    Returns:
        Set of anchor names (lowercase slugs). Empty set on any failure.
    """
    cache_file = cache_dir / LEARN_DOCS_CACHE_FILENAME

    if not force_refresh and cache_file.exists():
        try:
            with cache_file.open("r", encoding="utf-8") as f:
                data = json.load(f)
            anchors = set(data.get("anchors") or [])
            if anchors:
                return anchors
        except Exception as e:
            log_print(f"  Warning: could not load Learn docs anchor cache: {e}")

    html = fetch_learn_docs_html(cache_dir, force_refresh=force_refresh)
    if not html:
        return set()

    anchors = {m.group(1).lower() for m in _LEARN_ANCHOR_RE.finditer(html)}
    log_print(f"    Found {len(anchors)} anchors on the Learn data-connectors-reference page")

    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        with cache_file.open("w", encoding="utf-8") as f:
            json.dump(
                {
                    "url": LEARN_DOCS_URL,
                    "fetched_at": datetime.now().isoformat(timespec="seconds"),
                    "anchors": sorted(anchors),
                },
                f,
                indent=2,
            )
    except Exception as e:
        log_print(f"  Warning: could not save Learn docs anchor cache: {e}")

    return anchors


def _learn_base_slug(slug: str) -> str:
    r"""Strip trailing Learn qualifier suffixes (e.g. `-using-azure-functions`,
    `-ccf`, `-via-legacy-agent`, `-preview`) and any trailing `-v\d+` from a
    slug, repeatedly, until no more strip away. Used to align analyzer titles
    against Learn anchors that carry different (or extra) qualifier suffixes
    or that collapse V1/V2 analyzer connectors onto a single Learn anchor.
    """
    if not slug:
        return slug
    prev = None
    cur = slug
    while prev != cur:
        prev = cur
        cur = _LEARN_QUALIFIER_STRIP_RE.sub("", cur).rstrip("-")
        cur = _LEARN_VERSION_SUFFIX_RE.sub("", cur).rstrip("-")
    return cur


def build_learn_anchor_lookup(anchors: Set[str]) -> Dict[str, str]:
    """Build a normalised lookup `{key: original_anchor}` over Learn anchors.

    The lookup adds extra keys that absorb common normalisation differences
    between in-repo connector titles and Learn page anchor slugs:
      * the raw anchor itself;
      * the anchor with runs of `-` collapsed to single `-`
        (so `mimecast-audit--authentication-using-azure-functions`
         is reachable as the GitHub-style slug);
      * the anchor with a leading `recommended-` / `preview-` /
        `deprecated-` prefix stripped (Learn sometimes carries these,
        in-repo titles usually do not);
      * both transformations combined.
    Later additions never overwrite earlier ones, so the raw anchor wins.
    """
    lookup: Dict[str, str] = {}
    def _add(key: str, anchor: str) -> None:
        if key and key not in lookup:
            lookup[key] = anchor

    for anchor in anchors:
        _add(anchor, anchor)
    for anchor in anchors:
        collapsed = _LEARN_DASH_RUN_RE.sub("-", anchor).strip("-")
        _add(collapsed, anchor)
        stripped = _LEARN_ANCHOR_PREFIX_RE.sub("", anchor)
        _add(stripped, anchor)
        stripped_collapsed = _LEARN_DASH_RUN_RE.sub("-", stripped).strip("-")
        _add(stripped_collapsed, anchor)
    return lookup


def resolve_learn_doc_url(connector_title: str, anchors) -> str:
    r"""Return the Learn deep-link URL for a connector title, or '' if no match.

    `anchors` is either a `Set[str]` of raw anchors (legacy callers) or a
    pre-built lookup dict from `build_learn_anchor_lookup`. Passing the
    lookup avoids rebuilding it for every connector.

    Matching strategy (first hit wins):
      1. Primary slug of the title (GitHub-style and Learn-anchor flavour).
      2. Same, with `[Recommended]` / `[Preview]` / `[Deprecated]` bracketed
         prefix stripped.
      3. Same, after stripping each trailing `(…)` clause iteratively
         (e.g. `Cloudflare (Preview) (using Azure Functions)` → `Cloudflare`).
      4. Base slug (all trailing qualifier suffixes and `-v\d+` stripped)
         combined with each known Learn qualifier suffix.
      5. The bare base slug, in case Learn omits qualifiers entirely.
    All variants are also checked against a normalised anchor lookup so
    that double-dashes and `recommended-`/`deprecated-` prefixes on the
    Learn side do not block a match.
    """
    if not connector_title or not anchors:
        return ""

    lookup: Dict[str, str]
    if isinstance(anchors, dict):
        lookup = anchors
    else:
        lookup = build_learn_anchor_lookup(set(anchors))

    candidates: List[str] = []

    def _add(slug: str) -> None:
        if slug and slug not in candidates:
            candidates.append(slug)

    def _add_slug_variants(text: str) -> None:
        if not text:
            return
        primary = _slugify_for_learn(text)
        _add(primary)
        _add(_slugify_learn_anchor(text))
        if primary:
            base = _learn_base_slug(primary)
            if base and base != primary:
                for suffix in _LEARN_QUALIFIER_SUFFIXES:
                    _add(f"{base}-{suffix}")
                _add(base)
            else:
                for suffix in _LEARN_QUALIFIER_SUFFIXES:
                    _add(f"{primary}-{suffix}")

    _add_slug_variants(connector_title)

    # Strip bracketed marketing prefixes like `[Recommended]` / `[Preview]` /
    # `[Deprecated]` that the in-repo title carries but Learn anchors usually
    # do not (Learn deprecated entries become `deprecated-<slug>` anchors,
    # absorbed via the lookup normalisation).
    cleaned = _LEARN_BRACKET_PREFIX_RE.sub("", connector_title)
    if cleaned != connector_title:
        _add_slug_variants(cleaned)

    # Iteratively strip trailing `(…)` clauses from the title and try the
    # result at each step (handles `Cloudflare (Preview) (using Azure Functions)`,
    # `Auth0 Logs (via Codeless Connector Framework)`, `Abnormal Security (Push)`).
    cur = cleaned
    while True:
        new = _LEARN_PAREN_SUFFIX_RE.sub("", cur).rstrip()
        if new == cur or not new:
            break
        _add_slug_variants(new)
        cur = new

    for slug in candidates:
        anchor = lookup.get(slug)
        if anchor:
            return f"{LEARN_DOCS_URL}#{anchor}"

    return ""


MARKETPLACE_FIELDS = [
    'mp_is_published',
    'mp_url',
    'mp_display_name',
    'mp_summary',
    'mp_long_summary',
    'mp_publisher_display_name',
    'mp_is_preview',
    'mp_is_stop_sell',
    'mp_creation_date',
    'mp_last_modified_date',
    'mp_categories',
    'mp_keywords',
    'mp_popularity',
    'mp_rating_average',
    'mp_rating_count',
    'mp_is_free',
    'mp_is_byol',
    'mp_is_microsoft_product',
    'mp_last_checked',
]


def _parse_marketplace_response(data: dict, legacy_id: str) -> Dict[str, str]:
    """
    Parse marketplace API JSON response into a flat dict of string values.

    Args:
        data: Parsed JSON response from the Azure Marketplace catalog API
        legacy_id: The publisher.offer legacy ID

    Returns:
        Dictionary with mp_* prefixed string fields
    """
    marketplace_url = f"https://azuremarketplace.microsoft.com/en-us/marketplace/apps/{legacy_id}"

    # Extract popularity (prefer azurePortalApps, fall back to ampApps)
    popularity = ''
    enriched = data.get('enrichedData', {})
    pop_data = enriched.get('popularity', {})
    if pop_data:
        popularity = str(pop_data.get('azurePortalApps', pop_data.get('ampApps', '')))

    # Extract rating
    rating_avg = ''
    rating_count = ''
    rating_data = enriched.get('rating', {})
    if rating_data:
        all_ratings = rating_data.get('all', {})
        if all_ratings:
            rating_avg = str(all_ratings.get('averageRating', ''))
            rating_count = str(all_ratings.get('totalRatings', ''))

    # Extract is_free from first plan
    is_free = ''
    plans = data.get('plans', [])
    if plans:
        is_free = 'true' if plans[0].get('isFree', False) else 'false'

    # Format dates to just date portion
    creation_date = data.get('creationDate', '')
    if creation_date and 'T' in creation_date:
        creation_date = creation_date.split('T')[0]
    last_modified = data.get('bigCatLastModifiedDate', '')
    if last_modified and 'T' in last_modified:
        last_modified = last_modified.split('T')[0]

    return {
        'mp_is_published': 'true',
        'mp_url': marketplace_url,
        'mp_display_name': data.get('displayName', ''),
        'mp_summary': data.get('summary', ''),
        'mp_long_summary': data.get('longSummary', ''),
        'mp_publisher_display_name': data.get('publisherDisplayName', ''),
        'mp_is_preview': 'true' if data.get('isPreview', False) else 'false',
        'mp_is_stop_sell': 'true' if data.get('isStopSell', False) else 'false',
        'mp_creation_date': creation_date,
        'mp_last_modified_date': last_modified,
        'mp_categories': ';'.join(data.get('categoryIds', [])),
        'mp_keywords': ';'.join(data.get('keywords', [])),
        'mp_popularity': popularity,
        'mp_rating_average': rating_avg,
        'mp_rating_count': rating_count,
        'mp_is_free': is_free,
        'mp_is_byol': 'true' if data.get('isByol', False) else 'false',
        'mp_is_microsoft_product': 'true' if data.get('isMicrosoftProduct', False) else 'false',
        'mp_last_checked': datetime.now().strftime('%Y-%m-%d'),
    }


def _empty_marketplace_record(is_published: bool = False) -> Dict[str, str]:
    """Return an empty marketplace record (for unpublished or error cases)."""
    return {field: '' for field in MARKETPLACE_FIELDS} | {
        'mp_is_published': 'true' if is_published else 'false',
        'mp_last_checked': datetime.now().strftime('%Y-%m-%d'),
    }


def load_marketplace_cache(cache_dir: Path) -> Dict[str, Dict[str, str]]:
    """
    Load marketplace data cache from JSON file.

    Args:
        cache_dir: Path to the cache directory

    Returns:
        Dictionary mapping legacy_id (publisher.offer) to marketplace data dicts
    """
    cache_file = cache_dir / MARKETPLACE_CACHE_FILENAME
    cache: Dict[str, Dict[str, str]] = {}

    if not cache_file.exists():
        # Try loading old CSV cache and migrate
        old_csv = cache_dir / "marketplace_availability.csv"
        if old_csv.exists():
            log_print("  Migrating old marketplace_availability.csv cache to new JSON format...")
            try:
                with old_csv.open("r", encoding="utf-8", newline='') as f:
                    reader = csv.DictReader(f)
                    for row in reader:
                        legacy_id = row.get('legacy_id', '')
                        if legacy_id:
                            is_published = row.get('is_published', 'true').lower() == 'true'
                            record = _empty_marketplace_record(is_published)
                            record['mp_url'] = row.get('marketplace_url', '')
                            record['mp_last_checked'] = row.get('last_checked', '')
                            cache[legacy_id] = record
                log_print(f"    Migrated {len(cache)} entries from old CSV cache")
            except Exception as e:
                log_print(f"    Warning: Could not migrate old cache: {e}")
        return cache

    try:
        with cache_file.open("r", encoding="utf-8") as f:
            cache = json.load(f)
    except Exception as e:
        print(f"Warning: Could not load marketplace cache: {e}")

    return cache


def save_marketplace_cache(cache_dir: Path, cache: Dict[str, Dict[str, str]]) -> None:
    """
    Save marketplace data cache to JSON file.

    Args:
        cache_dir: Path to the cache directory
        cache: Dictionary mapping legacy_id to marketplace data dicts
    """
    cache_file = cache_dir / MARKETPLACE_CACHE_FILENAME

    # Ensure cache directory exists
    cache_dir.mkdir(parents=True, exist_ok=True)

    try:
        with cache_file.open("w", encoding="utf-8") as f:
            json.dump(cache, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"Warning: Could not save marketplace cache: {e}")


def _build_legacy_id(publisher_id: str, offer_id: str) -> str:
    """
    Build the Azure Marketplace legacy product id ("<publisher>.<offer>").

    Some SolutionMetadata.json files already store the full legacy id in
    offerId (e.g. publisher "azuresentinel" + offerId
    "azuresentinel.trendmicrocas"). Re-prefixing those would produce a
    double-prefixed id that 404s and is mis-reported as unpublished, so the
    offerId is used as-is when it already starts with "<publisher>.".
    """
    prefix = f"{publisher_id}."
    return offer_id if offer_id.startswith(prefix) else f"{publisher_id}.{offer_id}"


def _query_marketplace_by_offer_id(publisher_id: str, offer_id: str) -> Optional[dict]:
    """
    Fallback marketplace lookup by offerId via the catalog filter query.

    The direct legacy-id lookup (`/offers/<publisher>.<offer>`) 404s when a
    solution is republished under a different publisherId than the one stored in
    SolutionMetadata.json (e.g. "zscaler" -> "zscaler1579058425289"). This
    mirrors the official packaging flow
    (.script/package-automation/catalogAPI.ps1), which resolves offers by
    offerId rather than by full legacy id, and so survives publisherId drift.

    Note: this only finds offers whose offerId still matches the stored value.
    Solutions whose offerId itself changed need a SolutionMetadata.json fix.

    Args:
        publisher_id: The publisher ID from SolutionMetadata.json
        offer_id: The offer ID from SolutionMetadata.json (may be prefixed)

    Returns:
        The matching offer item dict from the catalog, or None if not found.
    """
    if not HAS_URLLIB:
        return None

    # Some SolutionMetadata.json files store the full legacy id in offerId
    # ("<publisher>.<offer>"); the catalog offerId is just the "<offer>" part.
    prefix = f"{publisher_id}."
    offer_part = offer_id[len(prefix):] if offer_id.startswith(prefix) else offer_id
    if not offer_part:
        return None

    odata_filter = (
        "(categoryIds/any(cat: cat eq 'AzureSentinelSolution') "
        f"or keywords/any(key: contains(key,'{AZURE_MARKETPLACE_SENTINEL_KEYWORD}'))) "
        f"and (offerId eq '{offer_part}')"
    )
    api_url = (
        f"{AZURE_MARKETPLACE_API_URL}?api-version={AZURE_MARKETPLACE_API_VERSION}"
        f"&$filter={quote(odata_filter, safe='')}"
    )

    try:
        request = urllib.request.Request(api_url)
        request.add_header('Accept', 'application/json')
        with urllib.request.urlopen(request, timeout=10) as response:
            if response.status != 200:
                return None
            data = json.loads(response.read().decode('utf-8'))
    except Exception:
        # Network errors, timeouts, HTTP errors - treat as "no fallback match"
        return None

    items = data.get('items', []) if isinstance(data, dict) else []
    if not items:
        return None

    # Prefer an item whose offerId matches exactly (case-insensitive); the
    # filter is already scoped to offerId, but guard against substring matches.
    offer_part_l = offer_part.lower()
    exact = [it for it in items if (it.get('offerId') or '').lower() == offer_part_l]
    return (exact or items)[0]


def check_marketplace_availability(publisher_id: str, offer_id: str) -> Dict[str, str]:
    """
    Check if a solution is available on Azure Marketplace and retrieve its metadata.

    Args:
        publisher_id: The publisher ID from SolutionMetadata.json
        offer_id: The offer ID from SolutionMetadata.json

    Returns:
        Dictionary with mp_* prefixed marketplace fields.
        mp_is_published is 'true' if found, 'false' if 404.
    """
    if not HAS_URLLIB:
        return _empty_marketplace_record(True)  # Assume published if we can't check

    if not publisher_id or not offer_id:
        return _empty_marketplace_record(False)  # Can't check without both IDs

    # Build the API URL. The legacy id is "<publisher>.<offer>", but some
    # SolutionMetadata.json files already store the full legacy id in offerId
    # (e.g. publisher "azuresentinel" + offerId "azuresentinel.trendmicrocas",
    # or publisher "squadratechnologies" + offerId
    # "squadratechnologies.secrmmsentinel"). Re-prefixing those would produce a
    # double-prefixed id (e.g. "azuresentinel.azuresentinel.trendmicrocas") that
    # 404s and is mis-reported as unpublished, so use offerId as-is when it is
    # already prefixed with "<publisher>." (see _build_legacy_id).
    legacy_id = _build_legacy_id(publisher_id, offer_id)
    # URL-encode the legacy id path segment: some publisher/offer ids contain
    # spaces (e.g. "Red Canary"), which raise urllib InvalidURL before any
    # request is made and were silently swallowed as "assume published".
    api_url = f"{AZURE_MARKETPLACE_API_URL}/{quote(legacy_id, safe='')}?api-version={AZURE_MARKETPLACE_API_VERSION}"

    try:
        request = urllib.request.Request(api_url)
        request.add_header('Accept', 'application/json')

        with urllib.request.urlopen(request, timeout=10) as response:
            if response.status == 200:
                data = json.loads(response.read().decode('utf-8'))
                return _parse_marketplace_response(data, legacy_id)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            # Direct legacy-id lookup failed. Before declaring the solution
            # unpublished, retry via the catalog filter query keyed by offerId
            # (mirrors the official packaging flow). This recovers solutions
            # that were republished under a different publisherId than the one
            # recorded in SolutionMetadata.json (e.g. "zscaler" ->
            # "zscaler1579058425289").
            fallback = _query_marketplace_by_offer_id(publisher_id, offer_id)
            if fallback:
                live_legacy_id = fallback.get('legacyId') or (
                    f"{fallback.get('publisherId', publisher_id)}."
                    f"{fallback.get('offerId', offer_id)}"
                )
                return _parse_marketplace_response(fallback, live_legacy_id)
            # Solution genuinely not found on marketplace
            return _empty_marketplace_record(False)
        # Other HTTP errors - assume published to avoid false negatives
        return _empty_marketplace_record(True)
    except Exception:
        # Network errors, timeouts, etc. - assume published to avoid false negatives
        return _empty_marketplace_record(True)

    return _empty_marketplace_record(True)


def check_all_solutions_marketplace(
    solutions_info: Dict[str, Dict[str, str]],
    cache_dir: Path,
    force_refresh: bool = False
) -> Dict[str, Dict[str, str]]:
    """
    Check marketplace availability for all solutions, using cache when available.

    Args:
        solutions_info: Dictionary mapping solution names to their info dictionaries
        cache_dir: Path to the cache directory for storing/loading cached results
        force_refresh: If True, ignore cache and check all solutions fresh

    Returns:
        Dictionary mapping solution names to marketplace data dicts (mp_* fields)
    """
    results: Dict[str, Dict[str, str]] = {}
    total = len(solutions_info)

    # Load existing cache
    cache = load_marketplace_cache(cache_dir) if not force_refresh else {}

    # Track stats
    cache_hits = 0
    api_calls = 0

    log_print(f"Checking marketplace availability for {total} solutions...")
    if cache and not force_refresh:
        log_print(f"  Using cached results from {cache_dir / MARKETPLACE_CACHE_FILENAME}")
    elif force_refresh:
        log_print(f"  Force refresh enabled - checking all solutions via API")

    for i, (solution_name, info) in enumerate(sorted(solutions_info.items()), 1):
        publisher_id = info.get('solution_publisher_id', '')
        offer_id = info.get('solution_offer_id', '')

        # Check cache first
        if publisher_id and offer_id:
            legacy_id = _build_legacy_id(publisher_id, offer_id)
            if legacy_id in cache:
                results[solution_name] = cache[legacy_id]
                cache_hits += 1
                continue

        # Not in cache, make API call
        mp_data = check_marketplace_availability(publisher_id, offer_id)
        results[solution_name] = mp_data
        api_calls += 1

        # Update cache
        if publisher_id and offer_id:
            legacy_id = _build_legacy_id(publisher_id, offer_id)
            cache[legacy_id] = mp_data

        # Progress indicator every 25 API calls or every 100 solutions processed
        if api_calls > 0 and api_calls % 25 == 0:
            log_print(f"    [{i}/{total}] Made {api_calls} API calls, {cache_hits} cache hits...")

    # Save updated cache
    if api_calls > 0:
        save_marketplace_cache(cache_dir, cache)
        log_print(f"  Updated marketplace cache with {api_calls} new entries")

    # Count unpublished
    unpublished_count = sum(1 for mp in results.values() if mp.get('mp_is_published') != 'true')
    log_print(f"  Results: {cache_hits} from cache, {api_calls} API calls")
    log_print(f"  Found {unpublished_count} unpublished solutions out of {total}")

    return results


def collect_all_parsers_detailed(
    repo_root: Path,
    solutions_dir: Path,
) -> Tuple[List[Dict[str, Any]], Set[str], Dict[str, Set[str]]]:
    """Collect all non-ASIM parsers with detailed metadata.
    
    Collects parsers from:
    1. Top-level /Parsers/* directories (legacy parsers)
    2. Solution-specific Parsers/Parser directories
    
    Returns:
        Tuple of (parser_records, parser_names, parser_table_map)
        - parser_records: List of detailed parser metadata dicts
        - parser_names: Set of all parser names
        - parser_table_map: Dict mapping parser names to their tables
    """
    parser_records: List[Dict[str, Any]] = []
    all_names: Set[str] = set()
    all_tables_by_parser: Dict[str, Set[str]] = defaultdict(set)
    
    # First pass: collect all parser names from all sources for cross-reference
    log_print("  Pass 1: Collecting parser names for cross-reference...")
    # Legacy parsers
    legacy_parsers_dir = repo_root / "Parsers"
    legacy_parser_count = 0
    if legacy_parsers_dir.exists():
        legacy_subdirs = [d for d in legacy_parsers_dir.iterdir() if d.is_dir() and not d.name.lower().startswith('asim')]
        for subdir in legacy_subdirs:
            for file_path in subdir.iterdir():
                if not file_path.is_file():
                    continue
                suffix = file_path.suffix.lower()
                name_lower = file_path.name.lower()
                if name_lower.startswith('readme') or 'sample' in name_lower:
                    continue
                if suffix in ('.txt', '.kql', '.yaml', '.yml'):
                    names = _extract_legacy_parser_names(file_path)
                    all_names.update(names)
                    legacy_parser_count += 1
    log_print(f"    Found {legacy_parser_count} legacy parser files in /Parsers/*/")
    
    # Solution parsers
    solution_parser_count = 0
    if solutions_dir.exists():
        for solution_dir in solutions_dir.iterdir():
            if not solution_dir.is_dir():
                continue
            for parser_folder in ["Parsers", "Parser"]:
                parsers_dir = solution_dir / parser_folder
                if not parsers_dir.exists():
                    continue
                for yaml_path in list(parsers_dir.rglob("*.yml")) + list(parsers_dir.rglob("*.yaml")):
                    names, _ = _extract_parser_details_from_file(yaml_path)
                    all_names.update(names)
                    solution_parser_count += 1
    log_print(f"    Found {solution_parser_count} solution parser files in Solutions/*/Parsers/")
    
    # Build normalized parser names for table extraction
    parser_names_normalized = {normalize_parser_name(p) for p in all_names}
    log_print(f"  Collected {len(all_names)} unique parser names")
    
    # Second pass: collect detailed metadata
    log_print("  Pass 2: Extracting detailed metadata...")
    # Legacy parsers from /Parsers/*
    legacy_record_count = 0
    if legacy_parsers_dir.exists():
        legacy_subdirs = [d for d in legacy_parsers_dir.iterdir() if d.is_dir() and not d.name.lower().startswith('asim')]
        for subdir in legacy_subdirs:
            for file_path in subdir.iterdir():
                if not file_path.is_file():
                    continue
                suffix = file_path.suffix.lower()
                name_lower = file_path.name.lower()
                if name_lower.startswith('readme') or 'sample' in name_lower:
                    continue
                if suffix in ('.txt', '.kql', '.yaml', '.yml'):
                    record = _extract_parser_record(
                        file_path, 
                        repo_root,
                        solution_name="",
                        solution_folder="",
                        parser_names_normalized=parser_names_normalized,
                    )
                    if record:
                        parser_records.append(record)
                        legacy_record_count += 1
                        for name in record.get("parser_names", []):
                            all_names.add(name)
                            name_lower = name.lower()
                            tables = record.get("tables", "")
                            if tables:
                                all_tables_by_parser[name_lower].update(t.strip() for t in tables.split(",") if t.strip())
    log_print(f"    Processed {legacy_record_count} legacy parser records")
    
    # Solution parsers
    solution_record_count = 0
    if solutions_dir.exists():
        solution_dirs = [d for d in solutions_dir.iterdir() if d.is_dir()]
        log_print(f"    Scanning {len(solution_dirs)} solutions for parsers...")
        for sol_idx, solution_dir in enumerate(sorted(solution_dirs, key=lambda p: p.name.lower()), 1):
            solution_folder = solution_dir.name
            # Get solution name from metadata
            solution_info = collect_solution_info(solution_dir)
            solution_name = solution_info.get("solution_name", solution_folder)
            
            # Load Solution JSON to check if parsers are documented
            solution_json = find_solution_json(solution_dir)
            json_items = get_content_items_from_solution_json(solution_json)
            json_parser_basenames = json_items.get("parser", set())
            
            solution_parsers_found = 0
            for parser_folder in ["Parsers", "Parser"]:
                parsers_dir = solution_dir / parser_folder
                if not parsers_dir.exists():
                    continue
                for parser_path in list(parsers_dir.rglob("*.yml")) + list(parsers_dir.rglob("*.yaml")) + list(parsers_dir.rglob("*.kql")) + list(parsers_dir.rglob("*.txt")):
                    # Skip readme and sample files
                    name_lower = parser_path.name.lower()
                    if name_lower.startswith('readme') or 'sample' in name_lower:
                        continue
                    record = _extract_parser_record(
                        parser_path,
                        repo_root,
                        solution_name=solution_name,
                        solution_folder=solution_folder,
                        parser_names_normalized=parser_names_normalized,
                    )
                    if record:
                        # Check if parser is in Solution JSON (discovered vs documented)
                        basename_lower = parser_path.name.lower()
                        record["discovered"] = "true" if basename_lower not in json_parser_basenames else "false"
                        parser_records.append(record)
                        solution_record_count += 1
                        solution_parsers_found += 1
                        for name in record.get("parser_names", []):
                            all_names.add(name)
                            name_lower = name.lower()
                            tables = record.get("tables", "")
                            if tables:
                                all_tables_by_parser[name_lower].update(t.strip() for t in tables.split(",") if t.strip())
            
            # Log progress every 50 solutions or if this solution had parsers
            if sol_idx % 50 == 0:
                log_print(f"    [{sol_idx}/{len(solution_dirs)}] Processed {solution_record_count} solution parsers so far")
    log_print(f"    Processed {solution_record_count} solution parser records")
    
    return parser_records, all_names, dict(all_tables_by_parser)


def _extract_parser_record(
    file_path: Path,
    repo_root: Path,
    solution_name: str,
    solution_folder: str,
    parser_names_normalized: Set[str],
) -> Optional[Dict[str, Any]]:
    """Extract detailed parser record from a parser file.
    
    Returns a dict with parser metadata suitable for CSV export.
    Uses caching to avoid re-processing unchanged files.
    """
    # Check cache first
    cached = get_cached_analysis(file_path, "parsers")
    if cached is not None and "_field_queries" in cached and "_field_params" in cached:
        # Update solution info in cached result (may have changed)
        cached["solution_name"] = solution_name
        cached["solution_folder"] = solution_folder
        cached["solution_github_url"] = f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder)}" if solution_folder else ""
        cached["location"] = "solution" if solution_folder else "legacy"
        return cached
    
    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception:
        return None
    
    suffix = file_path.suffix.lower()
    is_yaml = suffix in ('.yaml', '.yml')
    
    # Extract parser names
    field_params = []
    if is_yaml:
        lines = content.splitlines()
        parser_names = list(_extract_parser_names_from_lines(lines))
        queries = _extract_function_queries_from_lines(lines)
        query = "\n".join(queries) if queries else ""
        if "FunctionParams:" in content:
            params = (read_yaml_safe(file_path) or {}).get("FunctionParams")
            if isinstance(params, list):
                field_params = [p["Name"] for p in params if isinstance(p, dict) and p.get("Name")]
    else:
        parser_names = list(_extract_legacy_parser_names(file_path))
        query = _extract_legacy_parser_query(file_path)
        queries = [query] if query else []
    
    if not parser_names:
        # Use filename as fallback
        parser_names = [file_path.stem]
    
    # Extract tables from query
    tables: Set[str] = set()
    if query:
        tables = extract_query_table_tokens(
            query, {}, {},
            allow_parser_tokens=True,
            known_parser_names=parser_names_normalized,
        )
    
    # Filter out non-table tokens (variable names, etc.)
    valid_tables = {t for t in tables if is_valid_table_candidate(t)}
    
    # Extract filter fields from the parser query
    filter_fields_str = ""
    if query:
        ff = extract_filter_fields_from_query(query, valid_tables)
        filter_fields_str = format_filter_fields(ff)
    
    # Extract additional metadata from YAML files
    title = ""
    version = ""
    last_updated = ""
    category = ""
    description = ""
    
    if is_yaml:
        for line in content.splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            key = key.strip().strip('"\'').lower()
            value = _strip_quoted(value.split("#", 1)[0])
            
            if key == "title" and not title:
                title = value
            elif key == "version" and not version:
                version = value
            elif key == "lastupdated" and not last_updated:
                last_updated = value
            elif key == "category" and not category:
                category = value
            elif key == "description" and not description:
                description = value[:500] if value else ""  # Limit description length
    
    # Build relative path and GitHub URL
    try:
        rel_path = file_path.relative_to(repo_root)
        source_file = str(rel_path).replace("\\", "/")
        # URL-encode path components for GitHub URL (spaces become %20, etc.)
        encoded_parts = [quote(part, safe='') for part in source_file.split('/')]
        encoded_path = '/'.join(encoded_parts)
        github_url = f"https://github.com/Azure/Azure-Sentinel/blob/master/{encoded_path}"
    except ValueError:
        source_file = file_path.name
        github_url = ""
    
    # Determine parser location type
    if solution_folder:
        location = "solution"
    else:
        location = "legacy"
    
    record = {
        "parser_name": parser_names[0] if parser_names else file_path.stem,
        "parser_names": parser_names,
        "parser_title": title or parser_names[0] if parser_names else file_path.stem,
        "parser_version": version,
        "parser_last_updated": last_updated,
        "parser_category": category,
        "description": description,
        "tables": ", ".join(sorted(valid_tables)),
        "_field_queries": queries,
        "_field_params": field_params,
        "filter_fields": filter_fields_str,
        "source_file": source_file,
        "github_url": github_url,
        "solution_name": solution_name,
        "solution_folder": solution_folder,
        "solution_github_url": f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder)}" if solution_folder else "",
        "location": location,
        "file_type": suffix.lstrip('.'),
        "discovered": "false",  # Default to false, set to true for solution parsers not in Solution JSON
    }
    
    # Cache the result (without solution-specific fields that may change)
    cache_record = {k: v for k, v in record.items() if k not in ("solution_name", "solution_folder", "solution_github_url", "location")}
    set_cached_analysis(file_path, "parsers", cache_record)
    
    return record


def write_parsers_csv(parser_records: List[Dict[str, Any]], output_path: Path) -> None:
    """Write parser records to CSV file."""
    if not parser_records:
        log_print("  No parser records to write")
        return
    
    fieldnames = [
        "parser_name",
        "parser_title",
        "parser_version",
        "parser_last_updated",
        "parser_category",
        "description",
        "tables",
        "filter_fields",
        "source_file",
        "github_url",
        "solution_name",
        "solution_folder",
        "solution_github_url",
        "location",
        "file_type",
        "discovered",
    ]
    
    with output_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction='ignore', quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for record in parser_records:
            writer.writerow(record)
    
    log_print(f"  Wrote {len(parser_records)} parser records to {output_path}")


def collect_legacy_parsers(parsers_dir: Path) -> Tuple[Set[str], Dict[str, Set[str]]]:
    """Collect parser names and their table mappings from the top-level Parsers directory.
    
    These are legacy parsers (pre-Solutions) stored as .txt, .kql, or .yaml files.
    Parser names are extracted from:
    - The filename (without extension) for .txt and .kql files
    - Comments like "alias as ParserName" or "alias of ParserName" in .txt files  
    - FunctionName/FunctionAlias fields in .yaml files
    
    Args:
        parsers_dir: Path to the top-level Parsers directory
        
    Returns:
        Tuple of (parser_names, parser_to_tables_map)
    """
    names: Set[str] = set()
    tables_by_parser: Dict[str, Set[str]] = defaultdict(set)
    
    if not parsers_dir.exists():
        return names, tables_by_parser
    
    # Collect all parser files (skip README, sample data, and config files)
    parser_files: List[Path] = []
    for subdir in parsers_dir.iterdir():
        if not subdir.is_dir():
            continue
        for file_path in subdir.iterdir():
            if not file_path.is_file():
                continue
            suffix = file_path.suffix.lower()
            name_lower = file_path.name.lower()
            # Skip readme, sample data, and config files
            if name_lower.startswith('readme') or 'sample' in name_lower:
                continue
            if suffix in ('.txt', '.kql', '.yaml', '.yml'):
                parser_files.append(file_path)
    
    # First pass: collect all parser names
    for file_path in parser_files:
        parser_names_found = _extract_legacy_parser_names(file_path)
        names.update(parser_names_found)
    
    # Build normalized parser names for the second pass
    parser_names_normalized = {normalize_parser_name(p) for p in names}
    
    # Second pass: extract tables with knowledge of all parser names
    for file_path in parser_files:
        parser_names_found = _extract_legacy_parser_names(file_path)
        if not parser_names_found:
            continue
        
        query = _extract_legacy_parser_query(file_path)
        if not query:
            continue
            
        parser_tables: Set[str] = set()
        parser_tables.update(extract_query_table_tokens(
            query, {}, {},
            allow_parser_tokens=True,
            known_parser_names=parser_names_normalized,
        ))
        
        if not parser_tables:
            continue
            
        for parser_name in parser_names_found:
            lowered = parser_name.lower()
            if lowered:
                tables_by_parser.setdefault(lowered, set()).update(parser_tables)
    
    return names, tables_by_parser


def _extract_legacy_parser_names(file_path: Path) -> Set[str]:
    """Extract parser name(s) from a legacy parser file.
    
    For .txt and .kql files:
    - Look for comments like "alias as ParserName" or "alias of ParserName"
    - Fall back to filename without extension
    
    For .yaml files:
    - Look for FunctionName or FunctionAlias fields
    """
    names: Set[str] = set()
    suffix = file_path.suffix.lower()
    
    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception:
        return names
    
    if suffix in ('.yaml', '.yml'):
        # Use existing YAML parser extraction
        lines = content.splitlines()
        names.update(_extract_parser_names_from_lines(lines))
    else:
        # For .txt and .kql files, look for alias comments
        # Patterns: "alias as ParserName", "alias of ParserName"  
        import re
        alias_patterns = [
            r'alias\s+(?:as|of)\s+(\w+)',  # "alias as X" or "alias of X"
            r'function\s+name\s+(?:and\s+)?alias\s+(?:as|of)?\s*(\w+)',  # "function name and alias as X"
        ]
        for pattern in alias_patterns:
            for match in re.finditer(pattern, content, re.IGNORECASE):
                names.add(match.group(1))
        
        # Fall back to filename if no alias found in comments
        if not names:
            # Remove extension and use as name
            stem = file_path.stem
            if stem and not stem.lower().startswith('readme'):
                names.add(stem)
    
    return names


def _extract_legacy_parser_query(file_path: Path) -> str:
    """Extract the KQL query from a legacy parser file.
    
    For .txt and .kql files: Return the file content (it's the query)
    For .yaml files: Extract from FunctionQuery field
    """
    suffix = file_path.suffix.lower()
    
    try:
        content = file_path.read_text(encoding="utf-8")
    except Exception:
        return ""
    
    if suffix in ('.yaml', '.yml'):
        # Use existing YAML parser extraction
        lines = content.splitlines()
        queries = _extract_function_queries_from_lines(lines)
        return "\n".join(queries)
    else:
        # For .txt and .kql files, the content IS the query
        # Strip comment lines for cleaner processing
        lines = content.splitlines()
        query_lines = []
        for line in lines:
            stripped = line.strip()
            # Skip comment-only lines
            if stripped.startswith('//'):
                continue
            query_lines.append(line)
        return "\n".join(query_lines)


def collect_parser_metadata(solution_dir: Path) -> Tuple[Set[str], Dict[str, Set[str]]]:
    """Collect parser names and their table mappings from solution's Parsers directory.
    
    Supports both 'Parsers' and 'Parser' folder names.
    """
    names: Set[str] = set()
    tables_by_parser: Dict[str, Set[str]] = defaultdict(set)
    
    # Support both "Parsers" (common) and "Parser" (some solutions) folder naming
    parsers_dirs = [
        solution_dir / "Parsers",
        solution_dir / "Parser",
    ]
    
    for parsers_dir in parsers_dirs:
        if not parsers_dir.exists():
            continue

        # First pass: collect all parser names
        for yaml_path in list(parsers_dir.rglob("*.yml")) + list(parsers_dir.rglob("*.yaml")):
            parser_names_found, _ = _extract_parser_details_from_file(yaml_path)
            names.update(parser_names_found)
    
    # Build normalized parser names for the second pass
    # This allows union parsers to reference sub-parsers
    parser_names_normalized = {normalize_parser_name(p) for p in names}
    
    for parsers_dir in parsers_dirs:
        if not parsers_dir.exists():
            continue

        # Second pass: extract tables with knowledge of all parser names
        for yaml_path in list(parsers_dir.rglob("*.yml")) + list(parsers_dir.rglob("*.yaml")):
            parser_names_found, function_queries = _extract_parser_details_from_file(yaml_path)
            if not parser_names_found and not function_queries:
                continue
            parser_tables: Set[str] = set()
            for query in function_queries:
                # Pass known parser names so sub-parser references are recognized
                parser_tables.update(extract_query_table_tokens(
                    query, {}, {},
                    allow_parser_tokens=True,
                    known_parser_names=parser_names_normalized,
                ))
            if not parser_tables:
                continue
            for parser_name in parser_names_found:
                lowered = parser_name.lower()
                if lowered:
                    tables_by_parser.setdefault(lowered, set()).update(parser_tables)

    return names, tables_by_parser


def _strip_quoted(value: str) -> str:
    value = value.strip()
    if value.startswith(("'", '"')) and value.endswith(("'", '"')) and len(value) >= 2:
        return value[1:-1]
    return value


def _extract_parser_details_from_file(path: Path) -> Tuple[Set[str], List[str]]:
    names: Set[str] = set()
    queries: List[str] = []
    try:
        content = path.read_text(encoding="utf-8")
    except Exception:
        return names, queries
    lines = content.splitlines()
    names.update(_extract_parser_names_from_lines(lines))
    queries.extend(_extract_function_queries_from_lines(lines))
    return names, queries


def _extract_parser_names_from_lines(lines: List[str]) -> Set[str]:
    names: Set[str] = set()
    for raw_line in lines:
        if ":" not in raw_line:
            continue
        key, value = raw_line.split(":", 1)
        key = key.strip().strip("\"'")
        if key.lower() not in PARSER_NAME_KEYS:
            continue
        cleaned = _strip_quoted(value.split("#", 1)[0])
        if cleaned:
            names.add(cleaned)
    return names


def _extract_function_queries_from_lines(lines: List[str]) -> List[str]:
    queries: List[str] = []
    idx = 0
    total = len(lines)
    while idx < total:
        line = lines[idx]
        stripped = line.strip()
        if ":" not in line:
            idx += 1
            continue
        key, value = line.split(":", 1)
        if key.strip().lower() != "functionquery":
            idx += 1
            continue
        remainder = value.strip()
        if remainder and not remainder.startswith(("|", ">")):
            queries.append(_strip_quoted(remainder))
            idx += 1
            continue
        block, new_index = _capture_block_scalar(lines, idx)
        if block:
            queries.append(block)
        idx = new_index + 1
    return queries


def _capture_block_scalar(lines: List[str], start_index: int) -> Tuple[str, int]:
    buffer: List[str] = []
    block_indent: Optional[int] = None
    idx = start_index + 1
    total = len(lines)
    while idx < total:
        line = lines[idx]
        stripped = line.rstrip("\n")
        if stripped.strip() == "" and block_indent is None:
            buffer.append("")
            idx += 1
            continue
        current_indent = len(line) - len(line.lstrip(" "))
        if block_indent is None and stripped.strip() != "":
            block_indent = current_indent
        if block_indent is not None and stripped.strip() != "" and current_indent < block_indent:
            break
        if block_indent is None:
            buffer.append("")
        else:
            buffer.append(line[block_indent:])
        idx += 1
    joined = "\n".join(buffer).rstrip("\n")
    return joined, idx - 1 if idx <= total else total - 1


def _process_asim_parser_file(
    yaml_path: Path,
    schema_name: str,
    repo_root: Path,
) -> Optional[Dict[str, Any]]:
    """
    Process a single ASIM parser YAML file and return the parser record.
    Uses caching to avoid re-processing unchanged files.
    
    Args:
        yaml_path: Path to the YAML file
        schema_name: The ASIM schema name (e.g., "Dns", "NetworkSession")
        repo_root: Root of the repository
        
    Returns:
        Parser record dict, or None if the file should be skipped
    """
    try:
        import yaml
    except ImportError:
        return None
    
    # Check cache first
    cached = get_cached_analysis(yaml_path, "asim")
    if cached is not None and "_field_queries" in cached:
        return cached
    
    try:
        content = yaml_path.read_text(encoding="utf-8")
        data = yaml.safe_load(content)
        if not isinstance(data, dict):
            return None
        
        # Extract all available fields
        parser_info = data.get("Parser", {}) if isinstance(data.get("Parser"), dict) else {}
        product_info = data.get("Product", {}) if isinstance(data.get("Product"), dict) else {}
        normalization_info = data.get("Normalization", {}) if isinstance(data.get("Normalization"), dict) else {}
        references = data.get("References", []) if isinstance(data.get("References"), list) else []
        
        parser_name = data.get("ParserName", "")
        equivalent_builtin = data.get("EquivalentBuiltInParser", "")
        parser_query = data.get("ParserQuery", "")
        
        # Skip vim* parsers - they have the same filters as their ASim* equivalents
        if parser_name.lower().startswith('vim'):
            set_cached_analysis(yaml_path, "asim", None)
            return None
        
        sub_parsers = data.get("Parsers", [])
        parser_params = data.get("ParserParams", [])
        description = data.get("Description", "")
        
        # Skip if no parser name
        if not parser_name:
            set_cached_analysis(yaml_path, "asim", None)
            return None
        
        # Extract tables from the parser query
        tables: Set[str] = set()
        if parser_query:
            tables = extract_query_table_tokens(parser_query, {}, {})
        
        # Handle sub-parser references
        sub_parsers_list = []
        if isinstance(sub_parsers, list):
            for sub_parser in sub_parsers:
                if isinstance(sub_parser, str) and sub_parser.strip():
                    sub_parsers_list.append(sub_parser.strip())
        
        # Determine parser type
        parser_type = "source"
        if sub_parsers_list:
            parser_type = "union"
        elif parser_name.lower().endswith("empty") or "empty" in yaml_path.name.lower():
            parser_type = "empty"
        
        # Format references as semicolon-separated list
        ref_links = []
        for ref in references:
            if isinstance(ref, dict):
                title = ref.get("Title", "")
                link = ref.get("Link", "")
                if title and link:
                    ref_links.append(f"[{title}]({link})")
                elif link:
                    ref_links.append(link)
        
        # Format parser params
        params_list = []
        if isinstance(parser_params, list):
            for param in parser_params:
                if isinstance(param, dict):
                    param_name = param.get("Name", "")
                    param_type = param.get("Type", "")
                    param_default = param.get("Default", "")
                    if param_name:
                        params_list.append(f"{param_name}:{param_type}={param_default}")
        
        # Extract filter fields from the parser query
        filter_fields_str = ""
        if parser_query:
            limit_table = None
            if 'Syslog' in tables:
                limit_table = 'Syslog'
            ff = extract_filter_fields_from_query(
                parser_query, tables,
                skip_asim_vendor_product=True,
                limit_to_table_let_block=limit_table
            )
            filter_fields_str = format_filter_fields(ff)
        
        # Build the record
        record = {
            "parser_name": parser_name,
            "equivalent_builtin": equivalent_builtin,
            "schema": normalization_info.get("Schema", schema_name),
            "schema_version": normalization_info.get("Version", ""),
            "parser_type": parser_type,
            "parser_title": parser_info.get("Title", ""),
            "parser_version": parser_info.get("Version", ""),
            "parser_last_updated": parser_info.get("LastUpdated", ""),
            "product_name": product_info.get("Name", ""),
            "description": description.strip() if description else "",
            "tables": ";".join(sorted(tables)) if tables else "",
            "_field_queries": [parser_query] if parser_query else [],
            "sub_parsers": ";".join(sub_parsers_list) if sub_parsers_list else "",
            "parser_params": ";".join(params_list) if params_list else "",
            "filter_fields": filter_fields_str,
            "references": ";".join(ref_links) if ref_links else "",
            "source_file": str(yaml_path.relative_to(repo_root)),
            "github_url": f"https://github.com/Azure/Azure-Sentinel/blob/master/{yaml_path.relative_to(repo_root).as_posix()}",
        }
        
        # Cache the result
        set_cached_analysis(yaml_path, "asim", record)
        return record
        
    except Exception:
        return None


def _union_subtype_action(name: str) -> str:
    """Return the sub-type action token of a multi-variant unifying parser.

    Most ASIM schemas have a single unifying parser, but ProcessEvent splits
    into Create/Terminate variants (e.g. ASimProcessEventCreate / imProcessCreate).
    This token lets the ASim and im unifying parsers of the same sub-type be
    paired within a schema. Returns '' for the base (single) variant.
    """
    for action in ('Create', 'Terminate'):
        if name.endswith(action):
            return action
    return ''


def _dedup_union_parsers(parser_records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Collapse duplicate unifying (union) parsers to the ASim variant.

    Each ASIM schema exposes two unifying parsers: a parameter-less ASim variant
    (e.g. ASimDns / _ASim_Dns) and a filtering im variant (e.g. imDns / _Im_Dns).
    They are the same unifying parser, so the CSV should carry only the ASim row.
    The filtering variant's identity is preserved on the ASim row via the
    ``filtering_parser_name`` and ``filtering_equivalent_builtin`` columns so the
    documentation can still surface both variants. Source parsers (all ASim*-named;
    the vim* duplicates are already skipped at load time) and non-union rows pass
    through unchanged.
    """
    # Index im (filtering) union rows by (schema, action) so each ASim union row
    # can find its paired filtering variant. Pairing by schema alone is ambiguous
    # for ProcessEvent (3 variants), so the sub-type action disambiguates.
    im_union_by_key: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for rec in parser_records:
        if rec.get('parser_type') == 'union' and not rec.get('parser_name', '').startswith('ASim'):
            key = (rec.get('schema', ''), _union_subtype_action(rec.get('parser_name', '')))
            im_union_by_key.setdefault(key, rec)

    deduped: List[Dict[str, Any]] = []
    for rec in parser_records:
        is_union = rec.get('parser_type') == 'union'
        name = rec.get('parser_name', '')
        if is_union and not name.startswith('ASim'):
            # Drop the filtering (im) union row; it is represented by the paired ASim row.
            continue
        if is_union and name.startswith('ASim'):
            im_row = im_union_by_key.get((rec.get('schema', ''), _union_subtype_action(name)))
            if im_row:
                rec['filtering_parser_name'] = im_row.get('parser_name', '')
                rec['filtering_equivalent_builtin'] = im_row.get('equivalent_builtin', '')
        deduped.append(rec)
    return deduped


def load_asim_parsers_detailed(repo_root: Path) -> Tuple[List[Dict[str, Any]], Set[str], Dict[str, Set[str]], Dict[str, str]]:
    """
    Load ASIM parsers from /Parsers/ASim*/Parsers directories with full metadata for CSV export.
    
    Returns:
        - parser_records: List of dicts with all parser metadata for CSV export
        - parser_names: Set of all ASIM parser names (both ParserName and EquivalentBuiltInParser)
        - parser_table_map: Dict mapping parser name (lowercased) to tables/sub-parsers it references
        - parser_alias_map: Dict mapping EquivalentBuiltInParser to ParserName (both lowercased)
    """
    try:
        import yaml
    except ImportError:
        log_print("  Warning: PyYAML not installed, skipping ASIM parser loading")
        return [], set(), {}, {}
    
    parsers_dir = repo_root / "Parsers"
    parser_records: List[Dict[str, Any]] = []
    parser_names: Set[str] = set()
    parser_table_map: Dict[str, Set[str]] = defaultdict(set)
    parser_alias_map: Dict[str, str] = {}
    
    if not parsers_dir.exists():
        return parser_records, parser_names, parser_table_map, parser_alias_map
    
    # Find all ASim* directories
    asim_dirs = [d for d in parsers_dir.iterdir() if d.is_dir() and d.name.startswith("ASim")]
    log_print(f"  Found {len(asim_dirs)} ASIM schema directories")
    
    for dir_idx, asim_dir in enumerate(sorted(asim_dirs), 1):
        parsers_subdir = asim_dir / "Parsers"
        if not parsers_subdir.exists():
            continue
        
        # Extract schema name from directory (e.g., "ASimDns" -> "Dns", "ASimNetworkSession" -> "NetworkSession")
        schema_name = asim_dir.name
        if schema_name.startswith("ASim"):
            schema_name = schema_name[4:]  # Remove "ASim" prefix
        
        yaml_files = sorted(list(parsers_subdir.glob("*.yaml")) + list(parsers_subdir.glob("*.yml")))
        log_print(f"  [{dir_idx}/{len(asim_dirs)}] Processing {asim_dir.name}: {len(yaml_files)} parser files")
        
        cache_hits = 0
        for yaml_path in yaml_files:
            # Use helper function with caching
            record = _process_asim_parser_file(yaml_path, schema_name, repo_root)
            if record is None:
                continue
            
            # Check if this was a cache hit (record already existed)
            cached = get_cached_analysis(yaml_path, "asim")
            if cached is not None:
                cache_hits += 1
            
            parser_records.append(record)
            
            # Extract parser names and table mappings from the record
            pname = record.get("parser_name", "")
            equivalent_builtin = record.get("equivalent_builtin", "")
            tables_str = record.get("tables", "")
            sub_parsers_str = record.get("sub_parsers", "")
            
            if pname:
                parser_names.add(pname)
                parser_name_lower = pname.lower()
                
                # Add tables
                if tables_str:
                    for t in tables_str.split(";"):
                        if t.strip():
                            parser_table_map[parser_name_lower].add(t.strip())
                
                # Add sub-parsers
                if sub_parsers_str:
                    for sp in sub_parsers_str.split(";"):
                        if sp.strip():
                            parser_table_map[parser_name_lower].add(sp.strip())
                
                # Handle equivalent builtin
                if equivalent_builtin:
                    parser_names.add(equivalent_builtin)
                    equivalent_lower = equivalent_builtin.lower()
                    parser_alias_map[equivalent_lower] = parser_name_lower
                    if parser_name_lower in parser_table_map:
                        parser_table_map[equivalent_lower] = parser_table_map[parser_name_lower]
        
        if cache_hits > 0:
            log_print(f"    ({cache_hits} from cache)")
    
    # Collapse duplicate unifying parsers (im/vim) to the ASim variant for the CSV,
    # preserving the filtering variant's identity on the ASim row. The parser_names /
    # table / alias maps are intentionally left intact so connector and analytic-rule
    # queries that reference _Im_* / im* functions are still recognized as ASIM parsers.
    parser_records = _dedup_union_parsers(parser_records)

    return parser_records, parser_names, dict(parser_table_map), parser_alias_map


def write_asim_parsers_csv(parser_records: List[Dict[str, Any]], output_path: Path) -> None:
    """Write ASIM parser records to CSV file."""
    if not parser_records:
        log_print("  No ASIM parser records to write")
        return
    
    fieldnames = [
        "parser_name",
        "equivalent_builtin",
        "filtering_parser_name",
        "filtering_equivalent_builtin",
        "schema",
        "schema_version",
        "parser_type",
        "parser_title",
        "parser_version",
        "parser_last_updated",
        "product_name",
        "description",
        "tables",
        "sub_parsers",
        "parser_params",
        "filter_fields",
        "associated_connectors",
        "associated_solutions",
        "references",
        "source_file",
        "github_url",
    ]
    
    with output_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, extrasaction='ignore')
        writer.writeheader()
        for record in parser_records:
            writer.writerow(record)
    
    log_print(f"  Wrote {len(parser_records)} ASIM parser records to {output_path}")


def normalize_parser_name(name: str) -> str:
    """
    Normalize a parser name for consistent lookups.
    
    Handles:
    - ASIM parsers with inconsistent underscore prefixes (_ASim_* vs ASim_*)
    - Parser names with file extensions (.kql, .yaml, .txt)
    
    This normalizes to lowercase form without underscore prefix or extensions.
    """
    lowered = name.lower()
    # Remove common file extensions
    for ext in ('.kql', '.yaml', '.yml', '.txt'):
        if lowered.endswith(ext):
            lowered = lowered[:-len(ext)]
            break
    # Remove leading underscore (ASIM naming variation)
    if lowered.startswith('_'):
        return lowered[1:]
    return lowered


def expand_parser_tables(parser_name: str, parser_table_map: Dict[str, Set[str]], max_depth: int = 5) -> Set[str]:
    """
    Expand a parser name to its underlying tables by recursively resolving sub-parsers.
    
    Handles parser naming variations:
    - ASIM parsers: _ASim_* / ASim_* (underscore prefix variations)
    - File extensions: parser.kql / parser (extension variations)
    """
    visited: Set[str] = set()
    
    def _normalize_parser_key(name: str) -> List[str]:
        """Return possible key variations for a parser name."""
        lowered = name.lower()
        keys = [lowered]
        
        # Strip common file extensions to get base name
        base = lowered
        has_extension = False
        for ext in ('.kql', '.yaml', '.yml', '.txt'):
            if base.endswith(ext):
                base = base[:-len(ext)]
                has_extension = True
                keys.append(base)
                break
        
        # If no extension, try adding common extensions
        if not has_extension:
            for ext in ('.kql', '.yaml', '.yml'):
                keys.append(base + ext)
        
        # Add underscore prefix variations for all forms
        for key in list(keys):  # Iterate over copy since we're modifying
            if key.startswith('_'):
                keys.append(key[1:])
            else:
                keys.append('_' + key)
        
        return list(set(keys))  # Deduplicate

    def _walk(name: str, depth: int) -> Set[str]:
        lowered = name.lower()
        if not lowered or lowered in visited or depth > max_depth:
            return set()
        visited.add(lowered)
        
        # Try different key variations
        direct = None
        for key in _normalize_parser_key(name):
            if key in parser_table_map:
                direct = parser_table_map[key]
                break
        
        if not direct:
            return set()
        resolved: Set[str] = set()
        for candidate in direct:
            candidate_lower = candidate.lower()
            # Check if candidate is a parser using normalized keys
            is_parser = any(k in parser_table_map for k in _normalize_parser_key(candidate))
            if is_parser:
                resolved.update(_walk(candidate, depth + 1))
            else:
                resolved.add(candidate)
        return resolved or set(direct)

    return _walk(parser_name, 0)


def _collect_values_for_key(obj: Any, key: str) -> List[str]:
    values: List[str] = []

    def walk(node: Any) -> None:  # noqa: ANN401
        if isinstance(node, dict):
            for current_key, value in node.items():
                if current_key == key and isinstance(value, str):
                    values.append(value)
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(obj)
    return values


def _resolve_arm_reference(value: Optional[str], variables: Optional[Dict[str, Any]], depth: int = 0) -> Optional[str]:
    if not isinstance(value, str) or depth > 5:
        return None
    trimmed = value.strip().strip('"').strip("'")
    if not trimmed:
        return None
    match = ARM_VARIABLE_PATTERN.fullmatch(trimmed)
    if match and isinstance(variables, dict):
        lookup_key = match.group(1)
        replacement = variables.get(lookup_key)
        if isinstance(replacement, str):
            return _resolve_arm_reference(replacement, variables, depth + 1) or replacement.strip()
        return None
    if trimmed.startswith("[") and trimmed.endswith("]"):
        return None
    return trimmed


def extract_log_analytics_tables(data: Any) -> Set[str]:
    tables: Set[str] = set()
    variables = data.get("variables") if isinstance(data, dict) else None
    for raw_value in _collect_values_for_key(data, "logAnalyticsTableId"):
        resolved = _resolve_arm_reference(raw_value, variables) or raw_value.strip()
        cleaned = resolved.strip('"').strip("'") if isinstance(resolved, str) else ""
        if cleaned:
            tables.add(cleaned)
    return tables


# ===================== DEPRECATION DETECTION =====================

# Patterns for detecting solution-level deprecation from Solution JSON Description field.
# These patterns are deliberately narrow to avoid false positives on solutions that merely
# mention deprecated connectors (e.g., MMA retirement notes) without the solution itself
# being deprecated.
SOLUTION_DEPRECATED_PATTERNS = [
    re.compile(r'this (?:integration|solution) is (?:considered )?deprecated', re.IGNORECASE),
    re.compile(r'this (?:integration|solution) has been deprecated', re.IGNORECASE),
]

# Patterns for extracting deprecation dates from description text.
# Matches dates like "Aug 31, 2024", "August 31, 2024", "2024-08-31" appearing near
# deprecation-related keywords. Also handles markdown bold (**date**) wrapping.
DEPRECATION_DATE_PATTERNS = [
    # "deprecated ... <date>" or "retirement ... <date>" with optional markdown bold
    re.compile(
        r'(?:deprecated|retirement|retire[ds]?|removed|sunset|end.of.life)'
        r'.{0,120}?'
        r'\*{0,2}(\b(?:January|February|March|April|May|June|July|August|September|October|November|December|'
        r'Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\s+\d{1,2},?\s+\d{4})\*{0,2}',
        re.IGNORECASE
    ),
    # ISO date near deprecation text
    re.compile(
        r'(?:deprecated|retirement|retire[ds]?|removed|sunset|end.of.life)'
        r'.{0,120}?'
        r'(\d{4}-\d{2}-\d{2})',
        re.IGNORECASE
    ),
]


def is_solution_deprecated(description: str) -> bool:
    """Check if a solution description indicates the solution itself is deprecated.

    Args:
        description: The Solution JSON 'Description' field text.

    Returns:
        True if the description contains solution-level deprecation language.
    """
    for pattern in SOLUTION_DEPRECATED_PATTERNS:
        if pattern.search(description):
            return True
    return False


def extract_deprecation_date(text: str) -> str:
    """Extract a deprecation/retirement date from free-text description.

    Returns the first date string found near deprecation keywords, or empty
    string if none is found.
    """
    for pattern in DEPRECATION_DATE_PATTERNS:
        m = pattern.search(text)
        if m:
            return m.group(1).strip()
    return ''


def is_connector_deprecated_from_json(entry: Dict[str, Any]) -> bool:
    """Check if a connector entry's availability.status indicates deprecated.

    In the connector JSON schema, ``availability.status`` of 1 means available
    and 2 means GA.  A value of 0 (or the field being absent) is treated as
    potentially deprecated only when the field is explicitly present and zero.

    Args:
        entry: Parsed connector JSON entry from ``find_connector_objects``.

    Returns:
        True if ``availability.status`` is explicitly ``0``.
    """
    availability = entry.get('availability')
    if isinstance(availability, dict):
        status = availability.get('status')
        if status == 0:
            return True
    return False


# ===================== TI UPLOAD API DETECTION =====================
# Patterns indicating that solution code POSTs threat-intelligence indicators
# to ANY Sentinel TI ingestion management-plane API. We deliberately group
# all such Azure Functions under a single "Azure Function (TI Upload API)"
# bucket regardless of which API generation they target, because functionally
# they all feed the Sentinel TI system rather than writing to a regular Log
# Analytics table directly.
#
# Recognised endpoints:
#   * Current  — api.ti.sentinel.azure.com / threat-intelligence-stix-objects:upload
#                (STIX 2.1; data lands in `ThreatIntelIndicators` + `ThreatIntelObjects`)
#   * Variant  — sentinelus.azure-api.net/.../threatintelligenceindicators:upload
#                (STIX 2.0 Upload Indicators API; same destination tables)
#   * Legacy A — graph.microsoft.com/.../tiIndicators/submitTiIndicators
#                (deprecated; lands in legacy `ThreatIntelligenceIndicator`)
#   * Legacy B — Microsoft.SecurityInsights/threatIntelligence/main/createIndicator
#                (deprecated; lands in legacy `ThreatIntelligenceIndicator`)
TI_UPLOAD_API_PATTERNS = [
    # Current STIX 2.1 endpoint
    "api.ti.sentinel.azure.com",
    "threat-intelligence-stix-objects:upload",
    "stixobjects",
    # STIX 2.0 Upload Indicators API variant (e.g. CrowdStrike Falcon Adversary Intel)
    "threatintelligenceindicators:upload",
    "sentinelus.azure-api.net",
    # Legacy MS Graph tiIndicators API
    "tiindicators/submittiindicators",
    # Legacy Sentinel REST createIndicator API. Two substrings are checked
    # because the path is sometimes split across multiple string literals
    # in the source (e.g. CofenseTriage's consts.py). The shorter
    # `/main/createindicator` substring is sufficient to identify the API
    # without requiring the preceding `threatintelligence/` segment.
    "threatintelligence/main/createindicator",
    "/main/createindicator",
]
# Subset of patterns whose data lands in the new `ThreatIntelIndicators` /
# `ThreatIntelObjects` tables (STIX 2.x Upload Indicators API family). The
# remaining patterns are legacy APIs that still write to the deprecated
# `ThreatIntelligenceIndicator` table; we group them under the same method
# bucket but DO NOT rewrite their table associations.
TI_UPLOAD_NEW_TABLE_PATTERNS = {
    "api.ti.sentinel.azure.com",
    "threat-intelligence-stix-objects:upload",
    "stixobjects",
    "threatintelligenceindicators:upload",
    "sentinelus.azure-api.net",
}
TI_UPLOAD_METHOD = "Azure Function (TI Upload API)"
TI_UPLOAD_TABLES: Tuple[str, ...] = ("ThreatIntelIndicators", "ThreatIntelObjects")
# Internal Sentinel tables are frequently referenced by connector UX/status
# queries (for example in lastDataReceivedQuery) without being actual
# ingestion targets. Suppress connector->table mapping rows for such tables,
# except TI tables where connector attribution is intentional.
CONNECTOR_INTERNAL_TABLE_ALLOWLIST: Set[str] = {
    "ThreatIntelIndicators",
    "ThreatIntelObjects",
    "ThreatIntelligenceIndicator",
}
_TI_UPLOAD_SKIP_DIRS = {".python_packages", "__pycache__", "node_modules", ".venv", "venv"}


def is_internal_connector_association_table(
    table_name: str,
    tables_reference: Dict[str, Dict[str, str]],
) -> bool:
    """Return True when connector attribution for this table should be suppressed.

    A table is considered suppressible when tables_reference marks it as
    internal (either category token "Internal" or collection_method "Internal")
    and it is not explicitly allowlisted for TI connector attribution.
    """
    if not table_name:
        return False
    normalized_name = normalize_table_case(table_name)
    if normalized_name in CONNECTOR_INTERNAL_TABLE_ALLOWLIST:
        return False

    ref = tables_reference.get(normalized_name, {})
    if not ref:
        return False

    categories = {c.lower() for c in _table_categories(ref)}
    if "internal" in categories:
        return True

    methods = {m.strip().lower() for m in (ref.get("collection_method") or "").split("|") if m.strip()}
    return "internal" in methods

# Methods superseded by TI Upload API. When a connector is reclassified as
# Azure Function (TI Upload API), the generic / parent classifications are
# dropped: TI Upload IS a specific Azure Function variant publishing via the
# Sentinel management-plane REST push, so keeping the generic
# 'REST Pull API' / 'REST Push API' label alongside it is redundant, and the
# unrefined 'Azure Function' parent is implied by the refined form (avoids
# noisy composite labels like 'Azure Function (TI Upload API)|Azure Function'
# in the connectors and statistics breakdowns).
_TI_UPLOAD_SUPERSEDES: Set[str] = {"REST Pull API", "REST Push API", "Azure Function"}


def _drop_ti_upload_superseded(methods: List[str], reasons: List[str]) -> Tuple[List[str], List[str]]:
    """Filter methods (and their parallel reasons) superseded by TI Upload API.

    Removes any method listed in ``_TI_UPLOAD_SUPERSEDES`` — currently the
    generic ``Azure Function`` parent and the ``REST Pull API`` / ``REST Push API``
    family — so that a connector reclassified as
    ``Azure Function (TI Upload API)`` no longer carries the redundant parent
    or sibling label in its composite ``collection_method``.
    """
    kept_methods: List[str] = []
    kept_reasons: List[str] = []
    for i, m in enumerate(methods):
        if m in _TI_UPLOAD_SUPERSEDES:
            continue
        kept_methods.append(m)
        if i < len(reasons):
            kept_reasons.append(reasons[i])
    return kept_methods, kept_reasons

# Friendly API name per matched URL substring. Stored in the `ingestion_api`
# field, alongside the existing `Log Ingestion API` / `HTTP Data Collector API`
# values used for non-TI Azure Function connectors.
TI_UPLOAD_API_NAME_BY_PATTERN: Dict[str, str] = {
    "api.ti.sentinel.azure.com": "STIX 2.1 Upload Indicators API",
    "threat-intelligence-stix-objects:upload": "STIX 2.1 Upload Indicators API",
    "stixobjects": "STIX 2.1 Upload Indicators API",
    "threatintelligenceindicators:upload": "STIX 2.0 Upload Indicators API",
    "sentinelus.azure-api.net": "STIX 2.0 Upload Indicators API",
    "tiindicators/submittiindicators": "Microsoft Graph tiIndicators API",
    "threatintelligence/main/createindicator": "Sentinel REST createIndicator API",
    "/main/createindicator": "Sentinel REST createIndicator API",
}
# Default API name to assume for connectors classified into TI_UPLOAD_METHOD
# without a pattern match (e.g. via the `_UploadIndicatorsAPI` filename
# heuristic or via overrides such as Datalake2SentinelConnector).
TI_UPLOAD_DEFAULT_API_NAME = "STIX 2.1 Upload Indicators API"


def solution_uses_ti_upload_api(solution_dir: Optional[Path]) -> Optional[str]:
    """Return the matching pattern if any Python file under the solution's
    Data Connectors folder references a Sentinel TI ingestion management-plane
    API (current STIX 2.1, STIX 2.0 variant, or legacy createIndicator /
    tiIndicators). Returns None if no pattern matches.

    Scoped to Data Connectors folders (matching how Azure Function code is
    located elsewhere in the mapper) and skips vendored/build directories.

    NOTE: This is solution-wide; for connector-scoped detection (which avoids
    cross-connector false positives within multi-connector solutions) use
    `connector_uses_ti_upload_api()` instead.
    """
    if solution_dir is None or not solution_dir.exists():
        return None
    for dc_name in ("Data Connectors", "DataConnectors", "Data Connector"):
        dc = solution_dir / dc_name
        if not dc.exists():
            continue
        for py in dc.rglob("*.py"):
            if any(part in _TI_UPLOAD_SKIP_DIRS for part in py.parts):
                continue
            try:
                text = py.read_text(encoding="utf-8", errors="ignore").lower()
            except OSError:
                continue
            for pat in TI_UPLOAD_API_PATTERNS:
                if pat in text:
                    return pat
    return None


def _connector_folders_from_files(
    connector_files: str, repo_root: Path
) -> List[Path]:
    """Derive on-disk folders that contain a connector's source files from
    the GitHub URLs stored in the connector_files field.

    Each URL is converted to a repo-relative path and its parent folder is
    used as the search root. Returns an empty list if no usable URLs are
    found.
    """
    if not connector_files:
        return []
    folders: List[Path] = []
    seen: Set[Path] = set()
    prefix = f"{GITHUB_REPO_URL}/"
    for url in connector_files.split(";"):
        url = url.strip()
        if not url.startswith(prefix):
            continue
        rel = url[len(prefix):]
        # Decode percent-encoding (e.g. %20 -> space).
        try:
            rel = unquote(rel)
        except Exception:
            pass
        path = repo_root / rel
        parent = path.parent
        if parent in seen:
            continue
        seen.add(parent)
        if parent.exists():
            folders.append(parent)
    return folders


def connector_uses_ti_upload_api(
    connector_files: str, repo_root: Path
) -> Optional[str]:
    """Return the matching pattern if any Python file under any folder
    derived from `connector_files` references a Sentinel TI ingestion API.
    Returns None if no pattern matches or no usable folders are found.

    This is the connector-scoped variant of `solution_uses_ti_upload_api`,
    used to avoid false positives where a multi-connector solution contains
    one TI connector and one unrelated connector that happen to share the
    same `Data Connectors/` parent folder.
    """
    folders = _connector_folders_from_files(connector_files, repo_root)
    if not folders:
        return None
    for folder in folders:
        for py in folder.rglob("*.py"):
            if any(part in _TI_UPLOAD_SKIP_DIRS for part in py.parts):
                continue
            try:
                text = py.read_text(encoding="utf-8", errors="ignore").lower()
            except OSError:
                continue
            for pat in TI_UPLOAD_API_PATTERNS:
                if pat in text:
                    return pat
    return None


# ===================== INGESTION API DETECTION =====================
# Patterns for detecting Log Ingestion API vs HTTP Data Collector API

# Azure Function code patterns for Log Ingestion API (new)
LOG_INGESTION_API_PATTERNS = [
    "LogsIngestionClient",
    "azure.monitor.ingestion",
    "logs_ingestion",
    "data_collection_rule",
    "data_collection_endpoint",
    "upload.*rule_id",
    "upload.*stream_name",
    "LogIngestion",
    "log_ingestion",
]

# Azure Function code patterns for HTTP Data Collector API (old)
# Note: Deliberately excluded patterns that cause false positives:
#   - post_data: common method name even in Log Ingestion API code
#   - log_analytics_uri/logAnalyticsUri: often used for gov-cloud endpoint detection, not ingestion
#   - log_type: generic variable name used by both APIs
HTTP_COLLECTOR_API_PATTERNS = [
    "SharedKey",
    "build_signature",
    "api/logs",
    "Log-Type",
    "LogAnalyticsData",
]

# Old HTTP Data Collector API column type suffixes
HTTP_COLLECTOR_COLUMN_SUFFIXES = {"_s", "_d", "_b", "_t", "_g"}


def _scan_python_files_for_api_patterns(
    solution_dir: Path,
) -> Tuple[bool, bool]:
    """Scan Python files in a solution's Data Connectors folder for API patterns.
    
    Returns:
        Tuple of (has_log_ingestion, has_http_collector) booleans
    """
    has_log_ingestion = False
    has_http_collector = False
    
    # Check all possible Data Connectors folder names
    dc_dirs = [
        solution_dir / "Data Connectors",
        solution_dir / "DataConnectors",
        solution_dir / "Data Connector",
    ]
    
    # Directories to skip (vendored dependencies, build artifacts)
    SKIP_DIRS = {".python_packages", "__pycache__", "node_modules", ".venv", "venv"}
    
    for dc_dir in dc_dirs:
        if not dc_dir.exists():
            continue
        # Scan Python files recursively, skipping vendored directories
        for py_file in dc_dir.rglob("*.py"):
            # Skip files in vendored/build directories
            if any(skip_dir in py_file.parts for skip_dir in SKIP_DIRS):
                continue
            try:
                content = py_file.read_text(encoding="utf-8", errors="ignore")
            except Exception:
                continue
            content_lower = content.lower()
            
            # Check for Log Ingestion API patterns
            for pattern in LOG_INGESTION_API_PATTERNS:
                if pattern.lower() in content_lower:
                    has_log_ingestion = True
                    break
            
            # Check for HTTP Data Collector API patterns
            for pattern in HTTP_COLLECTOR_API_PATTERNS:
                if pattern.lower() in content_lower:
                    has_http_collector = True
                    break
            
            if has_log_ingestion and has_http_collector:
                return has_log_ingestion, has_http_collector
    
    return has_log_ingestion, has_http_collector


def _check_table_column_suffixes(
    connector_tables: List[str],
    table_schemas_lookup: Dict[str, List[Dict[str, str]]],
) -> Optional[str]:
    """Check table column naming patterns to infer ingestion API.
    
    Old HTTP Data Collector API auto-appends type suffixes (_s, _d, _b, _t, _g)
    to column names. If a significant proportion of columns have these suffixes,
    the connector likely uses the old API.
    
    Args:
        connector_tables: List of table names for this connector
        table_schemas_lookup: Dict mapping table_name -> list of schema rows
    
    Returns:
        "HTTP Data Collector API" if high proportion of suffixed columns,
        "Log Ingestion API" if clean column names and DCR sourced,
        None if insufficient data
    """
    total_columns = 0
    suffixed_columns = 0
    has_dcr_source = False
    
    for table_name in connector_tables:
        schema_rows = table_schemas_lookup.get(table_name.lower(), [])
        for row in schema_rows:
            col_name = row.get("column_name", "")
            source = row.get("source", "")
            if source == "DCR":
                has_dcr_source = True
            if col_name and col_name not in ("TimeGenerated", "TenantId", "Type", "MG", "ManagementGroupName",
                                              "SourceSystem", "_ResourceId", "_SubscriptionId"):
                total_columns += 1
                # Check if the column name ends with a type suffix
                for suffix in HTTP_COLLECTOR_COLUMN_SUFFIXES:
                    if col_name.endswith(suffix) and len(col_name) > len(suffix):
                        suffixed_columns += 1
                        break
    
    if total_columns == 0:
        return None
    
    suffix_ratio = suffixed_columns / total_columns
    
    # If >40% of columns have type suffixes, it's likely HTTP Data Collector API
    if suffix_ratio > 0.4:
        return "HTTP Data Collector API"
    
    # If we have DCR-sourced schema and low suffix ratio, it's Log Ingestion API
    if has_dcr_source and suffix_ratio < 0.1:
        return "Log Ingestion API"
    
    return None


def determine_ingestion_api(
    collection_method: str,
    connector_id: str,
    json_content: str,
    solution_dir: Optional[Path],
    connector_tables: List[str],
    table_schemas_lookup: Dict[str, List[Dict[str, str]]],
) -> Tuple[str, str]:
    """Determine whether a connector uses the Log Ingestion API or HTTP Data Collector API.
    
    This is only applicable to connectors that push data via an API:
    CCF Push, Azure Function, REST Pull API, and Unknown (Custom Log).
    
    CCF and CCF (Legacy) are excluded because their ingestion mechanism is
    platform-managed (Sentinel PaaS) — the connector definition doesn't configure
    the ingestion API, so it's not meaningful to classify.
    
    Detection priority:
    1. CCF Push → always Log Ingestion API (DCR-based, solution code pushes data)
    2. Azure Function → scan Python code for API patterns
    3. REST Pull API / Unknown (Custom Log) → check connector JSON for sharedKeys/WorkspaceId patterns
    4. Fallback: table column suffix heuristic from table_schemas
    
    Args:
        collection_method: The detected collection method
        connector_id: The connector ID
        json_content: Raw JSON content of the connector definition
        solution_dir: Path to the solution directory (for scanning Python files)
        connector_tables: List of table names associated with this connector
        table_schemas_lookup: Dict mapping lowercase table_name -> list of schema rows
    
    Returns:
        Tuple of (ingestion_api, detection_reason) where ingestion_api is one of:
        - "Log Ingestion API" (new, DCR-based)
        - "HTTP Data Collector API" (old, SharedKey-based)
        - "" (not applicable or not determined)
    """
    # Only applicable to collection methods where the solution code pushes data via an API
    # CCF and CCF (Legacy) are excluded — their ingestion is platform-managed
    api_methods = {"CCF Push", "Azure Function", "REST Pull API", "Unknown (Custom Log)"}
    if collection_method not in api_methods:
        return "", ""
    
    # Rule 1: CCF Push always uses Log Ingestion API (solution code pushes via DCR)
    if collection_method == "CCF Push":
        return "Log Ingestion API", "CCF Push connectors use DCR-based Log Ingestion API"
    
    # Rule 2: Azure Function - scan Python code
    if collection_method == "Azure Function" and solution_dir and solution_dir.exists():
        has_log_ingestion, has_http_collector = _scan_python_files_for_api_patterns(solution_dir)
        if has_log_ingestion and has_http_collector:
            return "Undetermined", "Azure Function code contains both Log Ingestion API and HTTP Data Collector API patterns"
        if has_log_ingestion:
            return "Log Ingestion API", "Azure Function code uses LogsIngestionClient/Log Ingestion API"
        if has_http_collector:
            return "HTTP Data Collector API", "Azure Function code uses SharedKey/HTTP Data Collector API"
    
    # Rule 3: Check connector JSON content for HTTP Data Collector API patterns
    if json_content:
        has_shared_keys = "sharedKeys" in json_content or "SharedKey" in json_content
        has_workspace_id = "WorkspaceId" in json_content or "workspaceId" in json_content
        has_primary_key = "PrimaryKey" in json_content or "primaryKey" in json_content
        
        if has_shared_keys or (has_workspace_id and has_primary_key):
            return "HTTP Data Collector API", "Connector definition requires workspace key (SharedKey pattern)"
    
    # Rule 4: Table column suffix heuristic
    if connector_tables and table_schemas_lookup:
        suffix_result = _check_table_column_suffixes(connector_tables, table_schemas_lookup)
        if suffix_result:
            return suffix_result, f"Inferred from table column naming patterns ({'type suffixes' if 'HTTP' in suffix_result else 'clean names with DCR schema'})"
    
    return "", "Could not determine ingestion API"


def _scan_arm_template_for_function_dcr(
    connector_folder: Path,
) -> Optional[Tuple[str, str, List[str]]]:
    """Scan sibling ARM templates for Azure Function App + DCR/Log Ingestion API pattern.
    
    Detects the "NordPass pattern": an azuredeploy*.json containing both a Function App
    resource and DCR/Log Ingestion API resources. Returns the detected method, API, and
    table names declared in the ARM template.
    
    Args:
        connector_folder: Path to the connector folder (e.g., Solutions/X/Data Connectors/Y)
    
    Returns:
        Tuple of (method, api, table_names) if pattern detected, else None
        - method: "Azure Function"
        - api: "Log Ingestion API"
        - table_names: List of table names from Microsoft.OperationalInsights/workspaces/tables resources
    """
    if not connector_folder or not connector_folder.exists():
        return None

    # Collect ARM template candidates from:
    #   1. The connector folder itself (azuredeploy*.json)
    #   2. The parent Data Connectors/ folder (NordPass-style flat layout)
    #   3. Nested template folders the outer ARM links to (deployment/,
    #      nested/, templates/) so we can see the FunctionApp + DCR resources
    #      that the outer ARM defers to via Microsoft.Resources/deployments.
    arm_templates: List[Path] = list(connector_folder.glob("azuredeploy*.json"))
    parent = connector_folder.parent
    if parent != connector_folder and parent.exists() and parent.name in ("Data Connectors", "DataConnectors"):
        for p in parent.glob("azuredeploy*.json"):
            if p not in arm_templates:
                arm_templates.append(p)

    # Recurse into nested template folders one level deep
    nested_dirs: List[Path] = []
    for base in (connector_folder, parent):
        if not base or not base.exists():
            continue
        for sub_name in ("deployment", "deployments", "nested", "templates", "linkedTemplates"):
            nested = base / sub_name
            if nested.exists() and nested.is_dir():
                nested_dirs.append(nested)
    for nested in nested_dirs:
        for p in nested.glob("*.json"):
            if p not in arm_templates:
                arm_templates.append(p)

    if not arm_templates:
        return None

    # Aggregate signals across ALL candidate templates so layouts that split
    # FunctionApp + DCR resources across linked templates (e.g. NordPass'
    # outer azuredeploy + nested deployment/*.json files) are detected.
    has_function_app = False
    has_dcr = False
    table_names: List[str] = []

    for arm_path in arm_templates:
        try:
            with arm_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue

        if not isinstance(data, dict):
            continue

        resources = data.get("resources")
        if not isinstance(resources, list):
            resources = []

        for resource in resources:
            if not isinstance(resource, dict):
                continue

            rtype = str(resource.get("type", "")).lower()

            if rtype == "microsoft.web/sites":
                kind = str(resource.get("kind", "")).lower()
                if "functionapp" in kind:
                    has_function_app = True

            if rtype in ("microsoft.insights/datacollectionrules",
                        "microsoft.insights/datacollectionendpoints"):
                has_dcr = True

            if rtype == "microsoft.operationalinsights/workspaces/tables":
                name = resource.get("name")
                if isinstance(name, str):
                    if "/" in name:
                        table_name = name.split("/")[-1].strip("'\"[] ")
                    else:
                        table_name = name.strip("'\"[] ")
                    if table_name and not table_name.startswith("["):
                        if table_name not in table_names:
                            table_names.append(table_name)

        # Also accept string-pattern evidence of DCR/Log Ingestion plumbing
        if not has_dcr:
            content_str = json.dumps(data).lower()
            if any(pat in content_str for pat in (
                "logsingestion",
                "datacollectionendpointid",
                "immutableid",
                "datacollectionrule",
            )):
                has_dcr = True

    if has_function_app and has_dcr:
        return ("Azure Function", "Log Ingestion API", table_names)

    return None


def determine_collection_method(
    connector_id: str,
    connector_title: str,
    connector_description: str,
    json_content: Optional[str] = None,
    filename: Optional[str] = None,
    table_metadata: Optional[List[Dict[str, str]]] = None,
) -> Tuple[str, str, List[Tuple[str, str]]]:
    """
    Determine the data collection method based on connector metadata, JSON content, and table metadata.
    
    Collection Methods:
    - CCF (Codeless Connector Framework): Uses pollingConfig, RestApiPoller, CCP/CCF patterns
    - Azure Function: Uses Azure Functions to collect and ingest data
    - AMA (Azure Monitor Agent): Uses Azure Monitor Agent for CEF/Syslog collection
    - MMA (Log Analytics Agent): Legacy agent using workspace ID/key
    - Azure Diagnostics: Uses Azure diagnostic settings
    - REST Pull API: Direct REST Pull API integration
    - Native: Built-in Microsoft integrations
    
    Detection Priority:
    1. Explicit AMA/MMA in title (strongest indicator)
    2. Azure Diagnostics patterns
    3. Native Microsoft integrations
    4. CCF patterns (content-based)
    5. Azure Function patterns
    6. REST Pull API patterns
    7. Table metadata fallback
    
    Args:
        connector_id: The connector identifier
        connector_title: The connector title
        connector_description: The connector description
        json_content: Optional JSON content from the connector definition file
        filename: Optional filename of the connector definition
        table_metadata: Optional list of table metadata dicts with 'category' and 'resource_types'
    
    Returns:
        Tuple of (collection_method, detection_reason, all_matches)
        where all_matches is a list of (method, reason) for all detected methods
    """
    # Normalize inputs for case-insensitive matching
    conn_id_lower = (connector_id or "").lower()
    conn_title_lower = (connector_title or "").lower()
    conn_desc_lower = (connector_description or "").lower()
    content = json_content or ""
    file_lower = (filename or "").lower()
    
    # Track all matching methods for reporting
    all_matches: List[Tuple[str, str]] = []
    
    # === PRIORITY 1: Explicit AMA/MMA in title only (strongest indicator) ===
    # Only title-based detection - must be explicit in connector name
    title_indicates_ama = ('AMA' in connector_title or 'via AMA' in connector_title or
                           'ama' in conn_id_lower.split('-') or conn_id_lower.endswith('ama'))
    title_indicates_mma = ('Legacy Agent' in connector_title or 'via Legacy Agent' in connector_title)

    # Per-connector override from solution_analyzer_overrides.csv:
    # `Connector,<connector_id>,collection_method,MMA` forces MMA classification
    # for connectors whose title/ID does not advertise the legacy agent.
    if (get_connector_override_value(connector_id, 'collection_method') or '').strip().upper() == 'MMA':
        title_indicates_mma = True

    if title_indicates_ama:
        all_matches.append(("AMA", "Title/ID indicates AMA"))
    if title_indicates_mma:
        all_matches.append(("MMA", "Title mentions Legacy Agent"))
    
    # === PRIORITY 2: Azure Function Detection - FILENAME ONLY ===
    # Only filename-based detection at this priority - content patterns are lower
    is_azure_function_filename = False
    if 'functionapp' in file_lower or 'function_app' in file_lower or '_api_function' in file_lower:
        all_matches.append(("Azure Function", "Filename indicates Azure Function"))
        is_azure_function_filename = True
    if 'azurefunction' in conn_id_lower or 'functionapp' in conn_id_lower:
        all_matches.append(("Azure Function", "ID contains AzureFunction/FunctionApp"))
        is_azure_function_filename = True
    
    # === PRIORITY 3: CCF Content Detection (strong patterns - before Azure Diagnostics) ===
    is_ccf_content = False
    # CCF Push variant - uses DCR/DCE for partner push ingestion
    is_ccf_push = False
    if 'DeployPushConnectorButton' in content:
        all_matches.append(("CCF Push", "CCF Push connector (DCR/DCE based)"))
        is_ccf_push = True
        is_ccf_content = True
    # Check content-based patterns (more reliable than name-based)
    if 'pollingConfig' in content:
        all_matches.append(("CCF", "Has pollingConfig"))
        is_ccf_content = True
    if 'dcrConfig' in content and '"type"' in content and 'RestApiPoller' in content:
        all_matches.append(("CCF", "Has dcrConfig with RestApiPoller"))
        is_ccf_content = True
    if 'GCPAuthConfig' in content:
        all_matches.append(("CCF", "Has GCPAuthConfig"))
        is_ccf_content = True
    # dataConnectorDefinitions - but not if AMA is in title
    if 'dataConnectorDefinitions' in content and not title_indicates_ama:
        all_matches.append(("CCF", "Uses dataConnectorDefinitions"))
        is_ccf_content = True
    
    # === PRIORITY 4: Azure Diagnostics patterns (before CCF name patterns) ===
    is_azure_diagnostics = False
    if not is_azure_function_filename:
        if 'AzureDiagnostics' in content or 'diagnostic settings' in conn_desc_lower:
            all_matches.append(("Azure Diagnostics", "References Azure Diagnostics"))
            is_azure_diagnostics = True
        if 'Microsoft.Insights/diagnosticSettings' in content:
            all_matches.append(("Azure Diagnostics", "Uses diagnostic settings resource"))
            is_azure_diagnostics = True
        if 'policyDefinitionGuid' in content and 'PolicyAssignment' in content:
            all_matches.append(("Azure Diagnostics", "Uses Azure Policy for diagnostics"))
            is_azure_diagnostics = True
    
    # === PRIORITY 5: CCF Name-based Detection (lower priority - after Azure Diagnostics) ===
    # Only use name-based CCF if no Azure Diagnostics patterns found
    is_ccf_name = False
    if not is_azure_diagnostics:
        if ('ccp' in conn_id_lower or 'ccf' in conn_id_lower or 'codeless' in conn_title_lower):
            all_matches.append(("CCF", "ID/title contains CCP/CCF/Codeless"))
            is_ccf_name = True
        if 'polling' in conn_id_lower and 'function' not in conn_id_lower:
            all_matches.append(("CCF", "ID contains Polling pattern (CCF)"))
            is_ccf_name = True
    
    is_ccf = is_ccf_content or is_ccf_name
    
    # === PRIORITY 6: Azure Function Content Detection (lower priority) ===
    # Content-based Azure Function patterns - only if not already detected as CCF content
    is_azure_function_content = False
    if not is_ccf_content:
        if 'azure functions' in conn_desc_lower:
            all_matches.append(("Azure Function", "Description mentions Azure Functions"))
            is_azure_function_content = True
        if 'Deploy to Azure' in content and 'Function App' in content:
            all_matches.append(("Azure Function", "Deploy Azure Function pattern"))
            is_azure_function_content = True
        if 'Azure Function App' in content:
            all_matches.append(("Azure Function", "Content mentions Azure Function App"))
            is_azure_function_content = True
        if 'azure-functions' in content.lower() and 'pricing/details/functions' in content.lower():
            all_matches.append(("Azure Function", "References Azure Functions pricing"))
            is_azure_function_content = True
    
    is_azure_function = is_azure_function_filename or is_azure_function_content
    
    # === PRIORITY 7: Native Microsoft Integration (skip if CCF content detected) ===
    # Only generic schema-level signals are detected here. Specific connector
    # IDs that should be classified as Native (e.g. Office 365 management
    # activity) are handled via Connector overrides in
    # solution_analyzer_overrides.csv, not hardcoded here.
    is_native = False
    if not is_ccf_content:
        if 'SentinelKinds' in content:
            all_matches.append(("Native", "Uses SentinelKinds (Native integration)"))
            is_native = True
        if any(x in connector_title for x in ['Microsoft 365', 'Office 365']):
            all_matches.append(("Native", "Microsoft native integration"))
            is_native = True
    
    # === PRIORITY 8: Additional AMA/MMA patterns (lower priority) ===
    if 'Azure Monitor Agent' in connector_description and 'AMA' in content:
        all_matches.append(("AMA", "Description mentions Azure Monitor Agent"))
    if 'sent_by_ama' in content:
        all_matches.append(("AMA", "Uses sent_by_ama field"))
    if 'CEF via AMA' in content or 'Syslog via AMA' in content:
        all_matches.append(("AMA", "References CEF/Syslog via AMA"))
    if 'cef_installer.py' in content:
        all_matches.append(("MMA", "Uses CEF installer script"))
    if 'omsagent' in content.lower():
        all_matches.append(("MMA", "References omsagent"))
    if 'Install the agent' in content and 'Syslog' in content and 'AMA' not in content:
        all_matches.append(("MMA", "Syslog with agent installation (no AMA)"))
    if ('workspaceId' in content.lower() and 'sharedKeys' in content.lower() and 
        'Azure Function' not in connector_description):
        all_matches.append(("MMA", "Uses workspace ID/key pattern"))
    
    # MMA-specific patterns: OmsSolutions and InstallAgentOn* instructions
    # These are MMA-era patterns that indicate the connector uses the legacy agent
    if '"solutionName"' in content and 'OmsSolutions' in content:
        all_matches.append(("MMA", "Uses OmsSolutions (MMA-era technology)"))
    if '"linkType":' in content and ('InstallAgentOnVirtualMachine' in content or 
                                      'InstallAgentOnNonAzure' in content or
                                      'InstallAgentOnLinuxNonAzure' in content):
        all_matches.append(("MMA", "Uses InstallAgent patterns (MMA-era)"))
    
    # === PRIORITY 9: REST Pull API patterns ===
    if 'REST API' in connector_title or 'REST API' in connector_description:
        all_matches.append(("REST Pull API", "Title/description mentions REST API"))
    if 'push' in conn_title_lower or 'push' in conn_id_lower:
        all_matches.append(("REST Pull API", "Push connector (REST API based)"))
    if 'webhook' in conn_title_lower or ('webhook' in conn_desc_lower and 'http' in conn_desc_lower):
        all_matches.append(("REST Pull API", "Webhook pattern (REST API based)"))
    if 'http endpoint' in conn_desc_lower or 'http trigger' in conn_desc_lower:
        all_matches.append(("REST Pull API", "HTTP endpoint/trigger (REST API)"))
    
    # === PRIORITY 10: Table metadata-based detection (lowest content-based priority) ===
    # Only use if no stronger patterns detected - this is a fallback
    if table_metadata and not is_azure_function and not is_ccf and not is_native and not is_azure_diagnostics:
        for table_info in table_metadata:
            category = table_info.get('category', '')
            resource_types = table_info.get('resource_types', '').lower()
            
            # Azure Resources category -> Azure Diagnostics
            if category == 'Azure Resources':
                all_matches.append(("Azure Diagnostics", f"Table category is 'Azure Resources'"))
                break  # Only add once
            
            # virtualmachines in resource_types -> AMA
            if 'virtualmachines' in resource_types:
                all_matches.append(("AMA", f"Table resource_types includes 'virtualmachines'"))
                break  # Only add once
    
    # === PRIORITY 10b: Defender (XDR) classification driven by table metadata ===
    # If every table this connector ingests is documented as a Defender XDR
    # advanced-hunting table (source_defender_xdr=Yes in tables_reference.csv),
    # surface the connector as "Defender". This is purely table-driven so the
    # classification follows the table catalog, not a hardcoded connector list.
    if table_metadata:
        xdr_tables = [t for t in table_metadata
                      if str(t.get('source_defender_xdr', '')).strip().lower() == 'yes']
        if xdr_tables and len(xdr_tables) == len(table_metadata):
            all_matches.append(("Defender", "All ingested tables are Defender XDR advanced hunting tables"))
    
    # === PRIORITY 11: Custom log fallback ===
    if '_CL' in content and not all_matches:
        all_matches.append(("Unknown (Custom Log)", "Custom log table - needs analysis"))
    
    # Determine final method based on priority
    # Priority order reflects detection order - higher = selected first
    # Title-based AMA/MMA > Azure Function (filename) > CCF (content) > Azure Diagnostics > CCF (name) > Azure Function (content) > Native > AMA/MMA (content) > REST Pull API
    # MMA from content patterns (OmsSolutions, InstallAgent) should take precedence over AMA from table metadata
    priority_order = ["Azure Diagnostics", "CCF Push", "CCF", "Azure Function", "Defender", "Native", "MMA", "AMA", "REST Pull API", "Unknown (Custom Log)", "Unknown"]
    
    # Special case: If title explicitly indicates AMA/MMA, prioritize that
    if title_indicates_ama:
        priority_order = ["AMA"] + [m for m in priority_order if m != "AMA"]
    elif title_indicates_mma:
        priority_order = ["MMA"] + [m for m in priority_order if m != "MMA"]
    
    if all_matches:
        # Select based on priority
        for method in priority_order:
            for match in all_matches:
                if match[0] == method:
                    return match[0], match[1], all_matches
    
    return "Unknown", "Method not detected", all_matches

def add_issue(
    issues: List[Dict[str, str]],
    *,
    solution_name: str,
    solution_folder: str,
    reason: str,
    details: str,
    connector_id: str = "",
    connector_title: str = "",
    connector_publisher: str = "",
    relevant_file: str = "",
) -> None:
    issues.append({
        "solution_name": solution_name,
        "solution_folder": solution_folder,
        "connector_id": connector_id,
        "connector_title": connector_title,
        "connector_publisher": connector_publisher,
        "relevant_file": relevant_file,
        "reason": reason,
        "details": details,
    })


# ============================================================================
# Content Items Extraction (Analytics Rules, Hunting Queries, Workbooks, etc.)
# ============================================================================

# Content type folder name variations (within solution directories)
CONTENT_TYPE_FOLDERS: Dict[str, List[str]] = {
    "analytic_rule": ["Analytic Rules", "Analytical Rules", "Analytics Rules"],
    "custom_detection": ["XDR Detections", "Custom Detections"],
    "hunting_query": ["Hunting Queries"],
    "workbook": ["Workbooks", "Workbook"],
    "defender_workbook": ["XDR Workbooks"],
    "playbook": ["Playbooks", "Playbook"],
    "parser": ["Parsers", "Parser"],
    "watchlist": ["Watchlists"],
    "summary_rule": ["Summary Rules", "Summary rules"],
}

# Standalone content directories at repo root level
# Maps content type to (directory name, file type: 'yaml', 'json', or 'folder')
STANDALONE_CONTENT_DIRS: Dict[str, Tuple[str, str]] = {
    "analytic_rule": ("Detections", "yaml"),
    "hunting_query": ("Hunting Queries", "yaml"),
    "workbook": ("Workbooks", "json"),
    "playbook": ("Playbooks", "folder"),  # Each playbook is a folder
    "summary_rule": ("Summary rules", "yaml"),
    "watchlist": ("Watchlists", "folder"),  # Each watchlist is a folder
}

# Patterns that indicate a stub file (content moved to solutions)
STUB_FILE_PATTERNS = [
    r"moved\s+to\s+(new\s+)?location",
    r"as\s+part\s+of\s+content\s+migration",
    r"this\s+file\s+(is|has\s+been)\s+moved",
    r"content\s+has\s+been\s+migrated",
]

# Mapping from Solution JSON keys to our internal content types
# Some Solution JSONs use alternate key names (e.g., "AnalyticsRules" vs "Analytic Rules")
# so we support multiple keys per content type (case-insensitive matching applied at runtime)
SOLUTION_JSON_CONTENT_KEYS: Dict[str, List[str]] = {
    "analytic_rule": ["Analytic Rules", "AnalyticsRules", "Analytics Rules", "analyticRules"],
    "custom_detection": ["XDR Detections", "XDRDetections", "xdrDetections", "Custom Detections", "CustomDetections", "customDetections"],
    "hunting_query": ["Hunting Queries", "HuntingQueries", "huntingQueries"],
    "workbook": ["Workbooks", "WorkBooks", "workbooks"],
    "defender_workbook": ["XDR Workbooks", "XDRWorkbooks", "xdrWorkbooks"],
    "playbook": ["Playbooks", "playbooks"],
    "parser": ["Parsers", "parsers"],
    "watchlist": ["Watchlists", "watchlists"],
    "data_connector": ["Data Connectors", "DataConnectors", "dataConnectors"],
    "summary_rule": ["SummaryRules", "Summary Rules", "summaryRules"],
}

PACKAGE_CONTENT_KINDS = {
    "AnalyticsRule",
    "AzureFunction",
    "CustomDetection",
    "DataConnector",
    "DefenderWorkbook",
    "HuntingQuery",
    "LogicAppsCustomConnector",
    "Parser",
    "Playbook",
    "ResourcesDataConnector",
    "Solution",
    "SummaryRule",
    "Workbook",
}

XDR_PACKAGE_CONTENT_KINDS = {"CustomDetection", "DefenderWorkbook"}
XDR_CONTENT_TYPES = {"custom_detection", "defender_workbook"}

CONTENT_CATALOG_STATE_NOT_CHECKED = "not_checked"
CONTENT_CATALOG_EVIDENCE_NOT_CHECKED = (
    "No catalog query performed; repository evidence only. "
    "Marketplace is_published remains a separate legacy solution-level field."
)

CONTENT_ITEMS_LEGACY_FIELDNAMES = [
    "content_id",
    "content_name",
    "content_type",
    "content_description",
    "content_file",
    "content_readme_file",
    "content_github_url",
    "content_severity",
    "content_status",
    "content_kind",
    "content_tactics",
    "content_techniques",
    "content_required_connectors",
    "content_query_status",
    "content_event_vendor",
    "content_event_product",
    "content_filter_fields",
    "associated_connectors",
    "associated_solutions",
    "content_source",
    "metadata_source_kind",
    "metadata_author",
    "metadata_support_tier",
    "metadata_categories",
    "not_in_solution_json",
    "solution_name",
    "solution_folder",
    "solution_github_url",
    "is_published",
]

CONTENT_ITEMS_ADDITIVE_FIELDNAMES = [
    "content_version",
    "content_instance_id",
    "content_schema_version",
    "resource_type",
    "api_version",
    "deployment_scope",
    "query_surface",
    "content_query_count",
    "content_relative_path",
    "provenance_kind",
    "source_content_id",
    "source_content_type",
    "source_content_path",
    "repository_state",
    "manifest_selection_state",
    "package_state",
    "package_content_version",
    "catalog_state",
    "catalog_evidence",
    "legacy_workbook_metadata",
    "alternative_content_sources",
    "content_description_source",
]

CONTENT_ITEMS_FIELDNAMES = (
    CONTENT_ITEMS_LEGACY_FIELDNAMES + CONTENT_ITEMS_ADDITIVE_FIELDNAMES
)

CONTENT_TABLES_MAPPING_FIELDNAMES = [
    "solution_name",
    "solution_folder",
    "solution_github_url",
    "content_type",
    "content_id",
    "content_name",
    "content_file",
    "table_name",
    "table_usage",
    "source_parser",
    "is_published",
]


def _normalize_manifest_path(path: str) -> str:
    """Normalize a solution-manifest path for case-insensitive exact matching."""
    return str(path or "").strip().replace("\\", "/").lstrip("./").lower()


def get_manifest_content_paths(solution_json: Optional[Dict[str, Any]]) -> Dict[str, Set[str]]:
    """Return normalized solution-relative manifest paths by analyzer content type."""
    result: Dict[str, Set[str]] = {}
    if not isinstance(solution_json, dict):
        return result

    for content_type, json_keys in SOLUTION_JSON_CONTENT_KEYS.items():
        key_lookup = {key.casefold(): key for key in json_keys}
        paths: Set[str] = set()
        for actual_key, items in solution_json.items():
            if actual_key.casefold() not in key_lookup or not isinstance(items, list):
                continue
            for item_path in items:
                if isinstance(item_path, str):
                    normalized = _normalize_manifest_path(item_path)
                    if normalized:
                        paths.add(normalized)
        if paths:
            result[content_type] = paths
    return result


def _manifest_selects_path(relative_path: str, manifest_paths: Set[str]) -> bool:
    """Match exact relative paths while retaining legacy basename-only manifests."""
    normalized = _normalize_manifest_path(relative_path)
    if normalized in manifest_paths:
        return True
    basename = normalized.rsplit("/", 1)[-1]
    return any("/" not in candidate and candidate == basename for candidate in manifest_paths)


def get_unknown_manifest_content_keys(solution_json: Optional[Dict[str, Any]]) -> Dict[str, List[str]]:
    """Find path-list manifest keys that the analyzer does not recognize."""
    unknown: Dict[str, List[str]] = {}
    if not isinstance(solution_json, dict):
        return unknown

    known_keys = {
        key.casefold()
        for aliases in SOLUTION_JSON_CONTENT_KEYS.values()
        for key in aliases
    }
    for key, value in solution_json.items():
        if key.casefold() in known_keys or not isinstance(value, list):
            continue
        file_paths = [
            _normalize_manifest_path(item)
            for item in value
            if isinstance(item, str)
            and re.search(r"\.(?:json|ya?ml)$", item, re.IGNORECASE)
        ]
        if file_paths:
            unknown[str(key)] = file_paths
    return unknown


def _extract_arm_string_literal(value: Any, prefix: str = "") -> str:
    """Extract a stable literal identifier from an ARM expression when present."""
    if not isinstance(value, str):
        return ""
    pattern = re.compile(
        rf"(?:{re.escape(prefix)})?[0-9a-f]{{8}}-(?:[0-9a-f]{{4}}-){{3}}[0-9a-f]{{12}}",
        re.IGNORECASE,
    )
    match = pattern.search(value)
    if match:
        return match.group(0)
    return value if "[" not in value and "]" not in value else ""


def collect_package_content_evidence(
    main_template_path: Path,
    issues: Optional[List[Dict[str, str]]] = None,
    *,
    solution_name: str = "",
    solution_folder: str = "",
) -> Tuple[bool, Dict[str, Dict[str, Any]]]:
    """Reconcile package payload and registration evidence by logical identity."""
    if not main_template_path.exists():
        return False, {}

    data = read_json(main_template_path)
    if not isinstance(data, dict):
        return True, {}

    records: Dict[str, Dict[str, Any]] = {}
    unknown_kinds: Set[str] = set()

    def get_record(identity: str, content_kind: str) -> Optional[Dict[str, Any]]:
        normalized = str(identity or "").strip().lower()
        if not normalized:
            return None
        record = records.setdefault(normalized, {
            "content_id": identity,
            "content_kind": content_kind,
            "payload": False,
            "registration": False,
            "version": "",
            "resource_type": "",
            "api_version": "",
            "aliases": set(),
        })
        record["aliases"].add(normalized)
        if content_kind and not record.get("content_kind"):
            record["content_kind"] = content_kind
        return record

    def visit(obj: Any, inherited_identity: str = "", inherited_kind: str = "") -> None:
        if isinstance(obj, list):
            for child in obj:
                visit(child, inherited_identity, inherited_kind)
            return
        if not isinstance(obj, dict):
            return

        properties = obj.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        content_kind = str(properties.get("contentKind") or "")
        registration_identity = ""
        if content_kind:
            if content_kind not in PACKAGE_CONTENT_KINDS:
                unknown_kinds.add(content_kind)
            if content_kind in XDR_PACKAGE_CONTENT_KINDS:
                registration_identity = str(properties.get("contentId") or "")
                record = get_record(registration_identity, content_kind)
                if record is not None:
                    record["registration"] = True
                    record["version"] = str(properties.get("version") or "")
                    record["resource_type"] = (
                        "Microsoft.Security/detectionRules"
                        if content_kind == "CustomDetection"
                        else "Microsoft.Security/workbooks"
                    )
                inherited_identity = registration_identity or inherited_identity
                inherited_kind = content_kind

        resource_type = str(obj.get("type") or "")
        base_resource_type, _, api_version = resource_type.partition("@")
        lowered_type = base_resource_type.lower()
        payload_kind = ""
        if lowered_type.endswith("microsoft.security/detectionrules"):
            payload_kind = "CustomDetection"
        elif lowered_type.endswith("microsoft.security/workbooks"):
            payload_kind = "DefenderWorkbook"

        if payload_kind:
            raw_id = properties.get("id")
            payload_id = _extract_arm_string_literal(raw_id, "xdr-" if payload_kind == "CustomDetection" else "")
            identity = inherited_identity or payload_id
            record = get_record(identity, inherited_kind or payload_kind)
            if record is not None:
                record["payload"] = True
                if payload_id:
                    record["aliases"].add(payload_id.lower())
                record["resource_type"] = base_resource_type
                record["api_version"] = api_version
                if payload_id:
                    alias_record = records.setdefault(payload_id.lower(), record)
                    alias_record["aliases"].add(str(identity).lower())

        for value in obj.values():
            visit(value, inherited_identity, inherited_kind)

    visit(data)

    if issues is not None:
        for kind in sorted(unknown_kinds):
            add_issue(
                issues,
                solution_name=solution_name,
                solution_folder=solution_folder,
                reason="package_unknown_content_kind",
                details=f"Package/mainTemplate.json uses unrecognized contentKind '{kind}'.",
                relevant_file="Package/mainTemplate.json",
            )

    return True, records


def apply_package_evidence(item: Dict[str, Any], package_found: bool, package_records: Dict[str, Dict[str, Any]]) -> None:
    """Attach package serialization evidence without changing marketplace status."""
    if not package_found:
        item["package_state"] = "unknown"
        item["package_content_version"] = ""
        return

    candidates = [
        str(item.get("content_id") or "").lower(),
        str(item.get("content_instance_id") or "").lower(),
    ]
    records = [package_records[candidate] for candidate in candidates if candidate in package_records]
    record = next((candidate for candidate in records if candidate), None)
    if record is None:
        item["package_state"] = "not_found"
        item["package_content_version"] = ""
        return

    has_payload = bool(record.get("payload"))
    has_registration = bool(record.get("registration"))
    if has_payload and has_registration:
        item["package_state"] = "payload_and_registration"
    elif has_payload:
        item["package_state"] = "payload"
    elif has_registration:
        item["package_state"] = "registration"
    else:
        item["package_state"] = "unknown"
    item["package_content_version"] = str(record.get("version") or "")
    if not item.get("resource_type") and record.get("resource_type"):
        item["resource_type"] = str(record["resource_type"])
    if not item.get("api_version") and record.get("api_version"):
        item["api_version"] = str(record["api_version"])


def _normalize_requirement_values(value: Any) -> List[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, (dict, str)) and value not in (None, ""):
        return [value]
    return []


def extract_content_dependencies(data: Dict[str, Any]) -> List[Dict[str, str]]:
    """Normalize declared connector, datatype, workload, function, and provenance edges."""
    aggregated: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    def add_edge(
        dependency_type: str,
        dependency_id: str,
        *,
        evidence: str,
        parent: str = "",
        data_types: Iterable[str] = (),
        location: str = "",
    ) -> None:
        dependency_id = str(dependency_id or "").strip()
        unresolved = not dependency_id
        key = (dependency_type, dependency_id.lower(), parent.lower())
        edge = aggregated.setdefault(key, {
            "dependency_type": dependency_type,
            "dependency_id": dependency_id,
            "dependency_parent": parent,
            "dependency_evidence": set(),
            "dependency_data_types": set(),
            "dependency_locations": set(),
            "dependency_required": "true",
        })
        edge["dependency_evidence"].add(evidence)
        if unresolved:
            edge["dependency_evidence"].add("unresolved")
        if location:
            edge["dependency_locations"].add(location)
        edge["dependency_data_types"].update(
            str(value).strip() for value in data_types if str(value).strip()
        )

    def walk(obj: Any, location: str, in_provenance: bool = False) -> None:
        if isinstance(obj, list):
            for index, value in enumerate(obj):
                walk(value, f"{location}/{index}", in_provenance)
            return
        if not isinstance(obj, dict):
            return

        for key, value in obj.items():
            child_location = f"{location}/{key}".strip("/")
            lower_key = str(key).lower()
            next_in_provenance = in_provenance or lower_key == "contentprovenance"
            evidence = "provenance" if next_in_provenance else "declared"
            if lower_key == "requireddataconnectors":
                for index, requirement in enumerate(_normalize_requirement_values(value)):
                    if not isinstance(requirement, dict):
                        continue
                    connector_id = str(requirement.get("connectorId") or "")
                    data_types = [
                        str(entry).strip()
                        for entry in _normalize_requirement_values(requirement.get("dataTypes"))
                        if isinstance(entry, (str, int))
                    ]
                    add_edge(
                        "data_connector",
                        connector_id,
                        evidence=evidence,
                        data_types=data_types,
                        location=f"{child_location}/{index}",
                    )
                    for data_type in data_types:
                        add_edge(
                            "data_type",
                            data_type,
                            evidence=evidence,
                            parent=connector_id,
                            location=f"{child_location}/{index}/dataTypes",
                        )
            elif lower_key == "requiredworkloads":
                for index, requirement in enumerate(_normalize_requirement_values(value)):
                    if isinstance(requirement, dict):
                        workload = str(requirement.get("workload") or requirement.get("name") or "")
                        data_types = [
                            str(entry).strip()
                            for entry in _normalize_requirement_values(requirement.get("dataTypes"))
                            if isinstance(entry, (str, int))
                        ]
                    else:
                        workload = str(requirement)
                        data_types = []
                    add_edge(
                        "workload",
                        workload,
                        evidence=evidence,
                        data_types=data_types,
                        location=f"{child_location}/{index}",
                    )
                    for data_type in data_types:
                        add_edge(
                            "data_type",
                            data_type,
                            evidence=evidence,
                            parent=workload,
                            location=f"{child_location}/{index}/dataTypes",
                        )
            elif lower_key in ("workspacefunctions", "requiredfunctions", "requiredworkspacefunctions"):
                for index, requirement in enumerate(_normalize_requirement_values(value)):
                    if isinstance(requirement, dict):
                        function_name = str(
                            requirement.get("name")
                            or requirement.get("function")
                            or requirement.get("id")
                            or ""
                        )
                    else:
                        function_name = str(requirement)
                    add_edge(
                        "workspace_function",
                        function_name,
                        evidence=evidence,
                        location=f"{child_location}/{index}",
                    )
            walk(value, child_location, next_in_provenance)

    walk(data, "")

    provenance = data.get("contentProvenance")
    if isinstance(provenance, dict):
        source = provenance.get("source")
        if isinstance(source, dict):
            source_id = str(source.get("id") or source.get("contentId") or source.get("path") or "")
            add_edge(
                "source_content",
                source_id,
                evidence="provenance",
                parent=str(source.get("kind") or source.get("platform") or ""),
                data_types=(),
                location="contentProvenance/source",
            )

    return [
        {
            "dependency_type": edge["dependency_type"],
            "dependency_id": edge["dependency_id"],
            "dependency_parent": edge["dependency_parent"],
            "dependency_data_types": ",".join(sorted(edge["dependency_data_types"])),
            "dependency_evidence": ";".join(sorted(edge["dependency_evidence"])),
            "dependency_required": edge["dependency_required"],
            "source_location": ";".join(sorted(edge["dependency_locations"])),
        }
        for edge in aggregated.values()
    ]


def get_content_items_from_solution_json(solution_json: Optional[Dict[str, Any]]) -> Dict[str, Set[str]]:
    """
    Extract the list of content items from a Solution JSON file.
    
    The Solution JSON contains lists of content files for each content type.
    This function extracts and normalizes these file paths for comparison.
    
    Args:
        solution_json: Parsed Solution JSON data, or None if not found
    
    Returns:
        Dictionary mapping content type to set of normalized basenames (lowercase)
    """
    return {
        content_type: {
            path.rsplit("/", 1)[-1]
            for path in paths
        }
        for content_type, paths in get_manifest_content_paths(solution_json).items()
    }


def read_yaml_safe(path: Path) -> Optional[Dict[str, Any]]:
    """Read a YAML file safely, handling common issues."""
    try:
        import yaml
        with path.open("r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    except ImportError:
        # Fallback to basic parsing if PyYAML not available
        return _parse_yaml_basic(path)
    except Exception as e:
        # Try basic parsing as fallback
        result = _parse_yaml_basic(path)
        if result:
            return result
        return None


def _parse_yaml_basic(path: Path) -> Optional[Dict[str, Any]]:
    """Basic YAML parsing for simple key: value structures."""
    try:
        content = path.read_text(encoding="utf-8")
        result: Dict[str, Any] = {}
        current_key = None
        multiline_value: List[str] = []
        in_multiline = False
        
        for line in content.splitlines():
            # Skip comments
            if line.strip().startswith("#"):
                continue
            
            # Check for multiline continuation
            if in_multiline:
                if line.startswith("  ") or line.startswith("\t"):
                    multiline_value.append(line.strip())
                    continue
                else:
                    # End of multiline
                    if current_key:
                        result[current_key] = "\n".join(multiline_value)
                    in_multiline = False
                    multiline_value = []
            
            # Parse key: value
            if ":" in line and not line.strip().startswith("-"):
                parts = line.split(":", 1)
                key = parts[0].strip().strip("'\"")
                value = parts[1].strip() if len(parts) > 1 else ""
                
                # Check for multiline indicator
                if value == "|" or value == ">":
                    current_key = key
                    in_multiline = True
                    multiline_value = []
                elif value.startswith("'") or value.startswith('"'):
                    result[key] = value.strip("'\"")
                elif value:
                    result[key] = value
                else:
                    current_key = key
        
        # Handle any remaining multiline content
        if in_multiline and current_key:
            result[current_key] = "\n".join(multiline_value)
        
        return result if result else None
    except Exception:
        return None


def extract_queries_from_workbook(data: Dict[str, Any]) -> List[str]:
    """Extract all KQL queries from a workbook JSON structure."""
    queries: List[str] = []
    
    def traverse(obj: Any) -> None:
        if isinstance(obj, dict):
            # Look for query fields
            if "query" in obj and isinstance(obj["query"], str):
                query = obj["query"]
                # Workbook queries often have \r\n or escaped characters
                query = query.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")
                queries.append(query)
            for value in obj.values():
                traverse(value)
        elif isinstance(obj, list):
            for item in obj:
                traverse(item)
    
    traverse(data)
    return queries


def is_stub_file(data: Dict[str, Any]) -> bool:
    """
    Check if a YAML file is a stub pointing to content moved to a solution.
    
    Stub files typically have:
    - Minimal fields (usually just id, name, description, version)
    - Description containing phrases like "moved to new location" or "content migration"
    - No query field
    
    Args:
        data: Parsed YAML data
        
    Returns:
        True if this is a stub file that should be ignored
    """
    if not isinstance(data, dict):
        return False
    
    # Check if it has a query - if it does, it's not a stub
    if data.get("query"):
        return False
    
    # Check description for stub patterns
    description = data.get("description", "")
    if isinstance(description, str):
        desc_lower = description.lower()
        for pattern in STUB_FILE_PATTERNS:
            if re.search(pattern, desc_lower, re.IGNORECASE):
                return True
    
    return False


def extract_yaml_metadata(data: Dict[str, Any]) -> Dict[str, str]:
    """
    Extract metadata section from a YAML content file.
    
    The metadata section indicates the content is a standalone Content Hub item.
    Format:
        metadata:
            source:
                kind: Community|Solution
            author:
                name: Author Name
            support:
                tier: Community|Partner|Microsoft
            categories:
                domains: [ "Security - Others" ]
    
    Args:
        data: Parsed YAML data
        
    Returns:
        Dict with extracted metadata fields, empty if no metadata section
    """
    result = {
        "metadata_source_kind": "",
        "metadata_author": "",
        "metadata_support_tier": "",
        "metadata_categories": "",
    }
    
    metadata = data.get("metadata")
    if not isinstance(metadata, dict):
        return result
    
    # Extract source kind
    source = metadata.get("source")
    if isinstance(source, dict):
        result["metadata_source_kind"] = source.get("kind", "")
    
    # Extract author
    author = metadata.get("author")
    if isinstance(author, dict):
        result["metadata_author"] = author.get("name", "")
    
    # Extract support tier
    support = metadata.get("support")
    if isinstance(support, dict):
        result["metadata_support_tier"] = support.get("tier", "")
    
    # Extract categories
    categories = metadata.get("categories")
    if isinstance(categories, dict):
        domains = categories.get("domains", [])
        if isinstance(domains, list):
            result["metadata_categories"] = ";".join(str(d) for d in domains)
    
    return result


def extract_content_item_from_yaml(
    yaml_path: Path,
    content_type: str,
    solution_name: str,
    solution_folder: str,
) -> Optional[Dict[str, Any]]:
    """Extract content item metadata and query from a YAML file.
    Uses caching to avoid re-processing unchanged files."""
    
    # Check cache first
    cached = get_cached_analysis(yaml_path, "standalone")
    if cached is not None and "content_query" in cached:
        # Standalone cleanup drops content_query; never mutate the cached source.
        cached = cached.copy()
        # Update solution info in cached result
        cached["solution_name"] = solution_name
        cached["solution_folder"] = solution_folder
        cached["solution_github_url"] = f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder)}" if solution_folder else ""
        return cached
    
    data = read_yaml_safe(yaml_path)
    if not data:
        return None
    
    # Extract common fields
    item_id = data.get("id", "")
    name = data.get("name", yaml_path.stem)
    description = data.get("description", "")
    if isinstance(description, str):
        description = description.replace("\n", " ").replace("\r", "").strip()
    
    # Get query
    query = data.get("query", "")
    if isinstance(query, str):
        query = query.strip()
    
    # Determine query status for analytic rules and hunting queries
    query_status = "has_query"
    if content_type in ("analytic_rule", "hunting_query"):
        if not query:
            # No query present - check if retired or deprecated
            desc_lower = description.lower() if description else ""
            name_lower = name.lower() if name else ""
            
            if "retired" in desc_lower or "retired" in name_lower:
                query_status = "retired"
            elif "deprecated" in desc_lower or "deprecated" in name_lower:
                query_status = "deprecated"
            elif "moved" in desc_lower or "replaced" in desc_lower:
                query_status = "moved_or_replaced"
            else:
                query_status = "missing_query"
    
    # Get required data connectors
    required_connectors: List[str] = []
    req_dc = data.get("requiredDataConnectors", [])
    if isinstance(req_dc, list):
        for dc in req_dc:
            if isinstance(dc, dict) and "connectorId" in dc:
                required_connectors.append(dc["connectorId"])
    
    # Get tactics and techniques (for analytics/hunting)
    tactics = data.get("tactics", [])
    if isinstance(tactics, list):
        tactics = ",".join(tactics)
    else:
        tactics = str(tactics) if tactics else ""
    
    techniques = data.get("relevantTechniques", [])
    if isinstance(techniques, list):
        techniques = ",".join(techniques)
    else:
        techniques = str(techniques) if techniques else ""
    
    # Get severity (for analytics)
    severity = data.get("severity", "")
    
    # Get status
    status = data.get("status", "")
    
    # Get kind (for analytics rules)
    kind = data.get("kind", "")
    
    # Extract vendor/product from query (legacy)
    vp = extract_vendor_product_from_query(query) if query else {'vendor': set(), 'product': set()}
    
    # Detect tables in the query for context (enables proper EventID/EventName attribution)
    tables_in_query: Set[str] = set()
    if query:
        # Pattern 1: Table at start of line followed by pipe or newline
        # e.g., "AWSCloudTrail\n| where ..."
        table_pattern1 = re.compile(r'^\s*(\w+)\s*[\|\n]', re.MULTILINE)
        for match in table_pattern1.finditer(query):
            table_name = match.group(1)
            if table_name.lower() not in ('let', 'union', 'print', 'range', 'datatable'):
                tables_in_query.add(table_name)
        
        # Pattern 2: Table after let assignment: let VarName = TableName
        # e.g., "let EventInfo = AWSCloudTrail"
        table_pattern2 = re.compile(r'let\s+\w+\s*=\s*(\w+)\s*[\|\n]', re.MULTILINE | re.IGNORECASE)
        for match in table_pattern2.finditer(query):
            table_name = match.group(1)
            if table_name.lower() not in ('let', 'union', 'print', 'range', 'datatable', 'dynamic', 'pack', 'bag_pack', 'materialize'):
                tables_in_query.add(table_name)
    
    # Extract comprehensive filter fields (new)
    ff = extract_filter_fields_from_query(query, tables_in_query) if query else {}
    filter_fields_str = format_filter_fields(ff)
    
    result = {
        "content_id": item_id,
        "content_name": name,
        "content_type": content_type,
        "content_description": description[:500] if description else "",  # Truncate long descriptions
        "content_file": yaml_path.name,
        "content_readme_file": "",  # YAML content items don't typically have README files
        "content_severity": severity,
        "content_status": status,
        "content_kind": kind,
        "content_tactics": tactics,
        "content_techniques": techniques,
        "content_required_connectors": ",".join(required_connectors),
        "content_query": query,
        "content_query_status": query_status,
        "content_event_vendor": ";".join(sorted(vp['vendor'])) if vp['vendor'] else "",
        "content_event_product": ";".join(sorted(vp['product'])) if vp['product'] else "",
        "content_filter_fields": filter_fields_str,
        "solution_name": solution_name,
        "solution_folder": solution_folder,
        "solution_github_url": f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder)}" if solution_folder else "",
    }
    
    # Cache the result (without solution-specific fields that may change)
    cache_record = {k: v for k, v in result.items() if k not in ("solution_name", "solution_folder", "solution_github_url")}
    set_cached_analysis(yaml_path, "standalone", cache_record)
    
    return result


def _extract_content_provenance(data: Dict[str, Any]) -> Dict[str, str]:
    provenance = data.get("contentProvenance")
    if not isinstance(provenance, dict):
        return {
            "provenance_kind": (
                "native"
                if data.get("kind") == "CustomDetection" or isinstance(data.get("xdrMetadata"), dict)
                else "unknown"
            ),
            "source_content_id": "",
            "source_content_type": "",
            "source_content_path": "",
        }

    source = provenance.get("source")
    if not isinstance(source, dict):
        conversion = provenance.get("conversion")
        if (
            isinstance(conversion, dict)
            and str(conversion.get("status") or "").lower() == "converted"
        ):
            return {
                "provenance_kind": "converted",
                "source_content_id": "",
                "source_content_type": "",
                "source_content_path": "",
            }
        return {
            "provenance_kind": "native",
            "source_content_id": "",
            "source_content_type": "",
            "source_content_path": "",
        }

    return {
        "provenance_kind": "converted",
        "source_content_id": str(source.get("id") or source.get("contentId") or ""),
        "source_content_type": str(source.get("kind") or source.get("platform") or ""),
        "source_content_path": str(source.get("path") or ""),
    }


def extract_content_item_from_custom_detection(
    yaml_path: Path,
    solution_name: str,
    solution_folder: str,
) -> Optional[Dict[str, Any]]:
    """Extract a Defender custom detection using its nested resource payload."""
    data = read_yaml_safe(yaml_path)
    if not isinstance(data, dict):
        return None

    properties = data.get("properties")
    properties = properties if isinstance(properties, dict) else {}
    if data.get("kind") != "CustomDetection" and not properties.get("queryCondition"):
        return None

    query_condition = properties.get("queryCondition")
    query_condition = query_condition if isinstance(query_condition, dict) else {}
    query = query_condition.get("queryText", "")
    queries = [query.strip()] if isinstance(query, str) and query.strip() else []

    alert_template = properties.get("detectionAction")
    alert_template = alert_template if isinstance(alert_template, dict) else {}
    alert_template = alert_template.get("alertTemplate")
    alert_template = alert_template if isinstance(alert_template, dict) else {}

    tactic_names: List[str] = []
    technique_names: List[str] = []
    for tactic in _normalize_requirement_values(alert_template.get("tactics")):
        if isinstance(tactic, dict):
            tactic_name = tactic.get("tactic")
            if tactic_name:
                tactic_names.append(str(tactic_name))
            for technique in _normalize_requirement_values(tactic.get("techniques")):
                technique_name = technique.get("technique") if isinstance(technique, dict) else technique
                if technique_name:
                    technique_names.append(str(technique_name))
        elif tactic:
            tactic_names.append(str(tactic))

    required_connectors = set()
    for source in (data, data.get("contentProvenance")):
        if not isinstance(source, dict):
            continue
        for requirement in _normalize_requirement_values(source.get("requiredDataConnectors")):
            if isinstance(requirement, dict) and requirement.get("connectorId"):
                required_connectors.add(str(requirement["connectorId"]))

    description = alert_template.get("description", "") or data.get("description", "")
    if not isinstance(description, str):
        description = str(description)
    description = " ".join(description.replace("\r", "").split())

    vp = extract_vendor_product_from_query(queries[0]) if queries else {
        "vendor": set(),
        "product": set(),
    }
    all_tables: Set[str] = set()
    filter_fields: Dict[str, Set[str]] = {}
    if queries:
        table_pattern = re.compile(r"^\s*(\w+)\s*[\|\n]", re.MULTILINE)
        for kql in queries:
            for match in table_pattern.finditer(kql):
                table_name = match.group(1)
                if table_name.lower() not in ("let", "union", "print", "range", "datatable"):
                    all_tables.add(table_name)
        filter_fields = get_filter_fields_by_table(queries, all_tables)

    result = {
        "content_id": str(properties.get("id") or data.get("id") or ""),
        "content_name": str(properties.get("displayName") or data.get("name") or yaml_path.stem),
        "content_type": "custom_detection",
        "content_description": description[:500],
        "content_file": yaml_path.name,
        "content_readme_file": "",
        "content_severity": str(alert_template.get("severity") or ""),
        "content_status": str(properties.get("status") or data.get("status") or ""),
        "content_kind": str(data.get("kind") or "CustomDetection"),
        "content_tactics": ",".join(tactic_names),
        "content_techniques": ",".join(dict.fromkeys(technique_names)),
        "content_required_connectors": ",".join(sorted(required_connectors)),
        "content_query": query.strip() if isinstance(query, str) else "",
        "content_query_status": "has_query" if queries else "missing_query",
        "content_event_vendor": ";".join(sorted(vp["vendor"])) if vp["vendor"] else "",
        "content_event_product": ";".join(sorted(vp["product"])) if vp["product"] else "",
        "content_filter_fields": format_filter_fields(filter_fields),
        "content_version": str(data.get("version") or ""),
        "content_instance_id": "",
        "content_schema_version": str(data.get("schemaVersion") or ""),
        "resource_type": str(data.get("resourceType") or "Microsoft.Security/detectionRules"),
        "api_version": str(data.get("apiVersion") or ""),
        "deployment_scope": "tenant",
        "query_surface": "advanced_hunting",
        "content_query_count": len(queries),
        "solution_name": solution_name,
        "solution_folder": solution_folder,
        "solution_github_url": f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder)}" if solution_folder else "",
        "_content_queries": queries,
        "_content_dependencies": extract_content_dependencies(data),
    }
    result.update(_extract_content_provenance(data))
    return result


def extract_workbook_query_surface(data: Dict[str, Any]) -> str:
    """Classify explicit workbook query types without inferring deployment state."""
    query_types: Set[str] = set()

    def walk(obj: Any) -> None:
        if isinstance(obj, dict):
            query_type = obj.get("queryType")
            if isinstance(query_type, str) and query_type.strip():
                query_types.add(query_type.strip().lower())
            for value in obj.values():
                walk(value)
        elif isinstance(obj, list):
            for value in obj:
                walk(value)

    walk(data)
    if not query_types:
        return "unknown"
    if query_types == {"advancedhunting"}:
        return "advanced_hunting"
    if len(query_types) == 1:
        return next(iter(query_types))
    return "mixed"


def canonicalize_workbook_json(data: Any) -> str:
    """Return a stable representation of the parsed workbook for exact matching."""
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def extract_content_item_from_workbook(
    json_path: Path,
    solution_name: str,
    solution_folder: str,
    content_type: str = "workbook",
) -> Optional[Dict[str, Any]]:
    """Extract content item metadata from a workbook JSON file.
    Uses caching to avoid re-processing unchanged files."""
    
    # Check cache first
    cached = get_cached_analysis(json_path, "standalone")
    if (cached is not None and content_type == "workbook"
            and "content_query" in cached and "_content_queries" in cached):
        cached = cached.copy()
        if (
            "_workbook_normalized_json" not in cached
            or "_workbook_name_explicit" not in cached
        ):
            cached_data = read_json(json_path)
            if isinstance(cached_data, dict):
                cached["_workbook_normalized_json"] = canonicalize_workbook_json(cached_data)
                explicit_name = next(
                    (
                        str(cached_data[key]).strip()
                        for key in ("displayName", "name", "title")
                        if isinstance(cached_data.get(key), str)
                        and str(cached_data[key]).strip()
                    ),
                    "",
                )
                cached["_workbook_name_explicit"] = bool(explicit_name)
                if explicit_name:
                    cached["content_name"] = explicit_name
                description = cached_data.get("description")
                if isinstance(description, str) and description.strip():
                    cached["content_description"] = description.strip()
                    cached["content_description_source"] = "workbook_json"
        # Update solution info in cached result
        cached["solution_name"] = solution_name
        cached["solution_folder"] = solution_folder
        cached["solution_github_url"] = f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder)}" if solution_folder else ""
        return cached
    
    data = read_json(json_path)
    if not data:
        return None
    
    # Skip ARM template files (azuredeploy*.json)
    if json_path.name.lower().startswith("azuredeploy"):
        return None
    
    # Skip ARM deployment templates - they have $schema field and are NOT actual workbooks
    # Real workbooks have "version": "Notebook/1.0" at the root level
    if isinstance(data, dict):
        # Check for ARM template schema - these are deployment wrappers, not workbook content
        if "$schema" in data:
            schema_val = data.get("$schema", "")
            if isinstance(schema_val, str) and "deploymentTemplate" in schema_val:
                return None
        
        # Verify this is actually a workbook (has "version": "Notebook/..." or contains "items" array)
        version = data.get("version", "")
        has_items = "items" in data
        if not (version.startswith("Notebook/") or has_items):
            # Not a valid workbook structure
            return None
    
    xdr_metadata = data.get("xdrMetadata") if isinstance(data, dict) else None
    xdr_metadata = xdr_metadata if isinstance(xdr_metadata, dict) else {}
    is_defender_workbook = content_type == "defender_workbook"

    # Use xdrMetadata for Defender identity; retain legacy workbook behavior otherwise.
    explicit_name = ""
    explicit_description = ""
    if is_defender_workbook:
        name = str(xdr_metadata.get("displayName") or json_path.stem)
    elif isinstance(data, dict):
        for key in ("displayName", "name", "title"):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                explicit_name = value.strip()
                break
        name = explicit_name or json_path.stem
        value = data.get("description")
        if isinstance(value, str):
            explicit_description = value.strip()
    else:
        name = json_path.stem
    
    # Extract all queries from the workbook
    queries = extract_queries_from_workbook(data) if isinstance(data, dict) else []
    combined_query = "\n---\n".join(queries) if queries else ""
    
    # Extract vendor/product from combined queries (legacy)
    vp = {'vendor': set(), 'product': set()}
    for q in queries:
        qvp = extract_vendor_product_from_query(q)
        vp['vendor'].update(qvp['vendor'])
        vp['product'].update(qvp['product'])
    
    # Detect tables across all queries for context (enables proper EventID attribution)
    all_tables: Set[str] = set()
    if queries:
        table_pattern = re.compile(r'^\s*(\w+)\s*[\|\n]', re.MULTILINE)
        for q in queries:
            for match in table_pattern.finditer(q):
                table_name = match.group(1)
                if table_name.lower() not in ('let', 'union', 'print', 'range', 'datatable'):
                    all_tables.add(table_name)
    
    # Extract comprehensive filter fields (new)
    ff = get_filter_fields_by_table(queries, all_tables) if queries else {}
    filter_fields_str = format_filter_fields(ff)
    
    result = {
        "content_id": str(xdr_metadata.get("contentId") or "") if is_defender_workbook else "",
        "content_name": name,
        "content_type": content_type,
        "content_description": explicit_description,
        "content_description_source": "workbook_json" if explicit_description else "",
        "content_file": json_path.name,
        "content_readme_file": "",  # Workbooks don't typically have README files
        "content_severity": "",
        "content_status": "",
        "content_kind": "",
        "content_tactics": "",
        "content_techniques": "",
        "content_required_connectors": "",
        "content_query": combined_query,
        "content_query_status": "has_query" if combined_query else "no_query",
        "content_event_vendor": ";".join(sorted(vp['vendor'])) if vp['vendor'] else "",
        "content_event_product": ";".join(sorted(vp['product'])) if vp['product'] else "",
        "content_filter_fields": filter_fields_str,
        "content_version": str(xdr_metadata.get("version") or "") if is_defender_workbook else "",
        "content_instance_id": str(xdr_metadata.get("instanceId") or "") if is_defender_workbook else "",
        "content_schema_version": str(xdr_metadata.get("schemaVersion") or "") if is_defender_workbook else "",
        "resource_type": "Microsoft.Security/workbooks" if is_defender_workbook else "",
        "api_version": "",
        "deployment_scope": "tenant" if is_defender_workbook else "",
        "query_surface": extract_workbook_query_surface(data) if is_defender_workbook else "",
        "content_query_count": len(queries),
        "solution_name": solution_name,
        "solution_folder": solution_folder,
        "solution_github_url": f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder)}" if solution_folder else "",
        "_content_queries": queries,
        "_workbook_normalized_json": canonicalize_workbook_json(data),
        "_workbook_name_explicit": bool(explicit_name),
    }
    if is_defender_workbook:
        result.update(_extract_content_provenance(data))
        result["_content_dependencies"] = extract_content_dependencies(data)
    
    # Cache the result (without solution-specific fields that may change)
    cache_record = {k: v for k, v in result.items() if k not in ("solution_name", "solution_folder", "solution_github_url")}
    if not is_defender_workbook:
        set_cached_analysis(json_path, "standalone", cache_record)
    
    return result


# Logic App connector extraction --------------------------------------------------

# Regex to pull the connector identifier following /managedApis/ or /customApis/.
# The api id often appears inside an ARM `[concat(...)]` expression and may end
# with `'`, `)`, `]`, `"`, whitespace, comma, or end-of-string.
_LOGIC_APP_API_ID_RE = re.compile(
    r"/(managedApis|customApis)/([^'\"\)\]\s,/]*)",
    re.IGNORECASE,
)

# When the api name segment is empty (because the next token is `parameters('...')`)
# look for an inline parameter reference appearing within the same expression.
_LOGIC_APP_API_PARAM_REF_RE = re.compile(
    r"/(managedApis|customApis)/[^A-Za-z0-9_\-]*parameters\(\s*'([^']+)'\s*\)",
    re.IGNORECASE,
)

# A parameter named e.g. `customApis_AbuseIPDBAPI_name` carries the api name in
# its middle segment when no defaultValue is available.
_API_PARAM_NAME_RE = re.compile(
    r"^(?:customApis|managedApis)_(.+?)_name$",
    re.IGNORECASE,
)


# Regex to extract the connection key from
# `@parameters('$connections')['<KEY>']['connectionId']` action expressions.
_LOGIC_APP_CONNECTION_KEY_RE = re.compile(
    r"\$connections['\"]?\)?\s*\[\s*['\"]([^'\"]+)['\"]\s*\]",
    re.IGNORECASE,
)


def _extract_action_params_of_interest(action_type: str, inputs: Any) -> Dict[str, str]:
    """
    Return a dict of "interesting" parameter values for a single action invocation.
    Empty dict if nothing relevant.
    """
    if not isinstance(inputs, dict):
        return {}
    t = (action_type or "").lower()
    out: Dict[str, str] = {}
    if t == "http":
        for k in ("method", "uri"):
            v = inputs.get(k)
            if isinstance(v, str) and v.strip():
                out[k] = v.strip()
    elif t == "apiconnection":
        for k in ("method", "path"):
            v = inputs.get(k)
            if isinstance(v, str) and v.strip():
                out[k] = v.strip()
    elif t == "function":
        fn = inputs.get("function")
        if isinstance(fn, dict) and isinstance(fn.get("id"), str):
            out["functionId"] = fn["id"].strip()
        v = inputs.get("method")
        if isinstance(v, str) and v.strip():
            out["method"] = v.strip()
    elif t == "workflow":
        host = inputs.get("host")
        if isinstance(host, dict):
            wf = host.get("workflow")
            if isinstance(wf, dict) and isinstance(wf.get("id"), str):
                out["workflowId"] = wf["id"].strip()
            tn = host.get("triggerName")
            if isinstance(tn, str) and tn.strip():
                out["triggerName"] = tn.strip()
    elif t == "apimanagement":
        am = inputs.get("apiManagement")
        if isinstance(am, dict):
            if isinstance(am.get("name"), str):
                out["apiManagementName"] = am["name"].strip()
            if isinstance(am.get("operationId"), str):
                out["operationId"] = am["operationId"].strip()
        tpl = inputs.get("pathTemplate")
        if isinstance(tpl, dict) and isinstance(tpl.get("template"), str):
            out["pathTemplate"] = tpl["template"].strip()
        v = inputs.get("method")
        if isinstance(v, str) and v.strip():
            out["method"] = v.strip()
    return out


def extract_playbook_logic_app_connectors(data: Dict[str, Any]) -> List[Dict[str, Any]]:
    """
    Extract Logic App connectors and built-in actions used by a playbook.

    Sources scanned:
      * ``Microsoft.Web/connections`` resources -- managed/custom API connection
        instances (yields ``managedApi``/``customApi`` rows).
      * ``Microsoft.Logic/workflows`` ``properties.definition.actions`` (and any
        top-level ``definition.actions``) -- walked recursively. Built-in action
        types ``Http``, ``Function``, ``Workflow``, ``ApiManagement`` are emitted
        as ``api_kind='builtin'`` rows. ``ApiConnection`` actions are matched
        back to managed/custom connection rows by connection key (the
        ``$connections`` lookup name) so per-action ``method``/``path`` are
        attached as parameters. Pure control-flow actions (Compose, If, Foreach,
        Switch, Until, Scope, InitializeVariable, SetVariable, ParseJson,
        Terminate, Response, etc.) are intentionally ignored.

    Returns a list of dicts aggregated per (api_name, api_kind), with these keys:
        api_name, api_kind ('managedApi'|'customApi'|'builtin'|'other'),
        is_custom (bool), is_sentinel (bool),
        connection_count (int) -- number of Microsoft.Web/connections resources
            of this api (always 0 for builtins),
        connection_kinds (list[str]), connection_names (list[str]),
        action_count (int) -- number of action invocations of this type/api,
        parameters (list[dict]) -- one dict per action invocation, containing
            an ``action`` key (action name in workflow) plus any captured
            parameters of interest (e.g. ``method``, ``uri``, ``path``,
            ``functionId``, ``workflowId``, ``apiManagementName``,
            ``pathTemplate``).
    """
    if not isinstance(data, dict):
        return []

    arm_parameters = data.get("parameters") if isinstance(data.get("parameters"), dict) else {}

    def resolve_param_value(param_name: str) -> str:
        """Resolve an ARM parameter reference. Falls back to deriving from the param name."""
        if not param_name:
            return ""
        param = arm_parameters.get(param_name) if isinstance(arm_parameters, dict) else None
        if isinstance(param, dict):
            default = param.get("defaultValue")
            if isinstance(default, str) and default.strip():
                return default.strip()
        # Fallback: parse out the api name from the parameter name itself
        m = _API_PARAM_NAME_RE.match(param_name)
        if m:
            return m.group(1)
        return ""

    # Aggregate by (api_name, api_kind)
    aggregated: Dict[Tuple[str, str], Dict[str, Any]] = {}

    def _get_or_create_entry(api_name: str, api_kind: str) -> Optional[Dict[str, Any]]:
        api_name = (api_name or "").strip()
        if not api_name:
            return None
        api_kind = api_kind or "other"
        if api_kind == "managedApi":
            api_name = api_name.lower()
        key = (api_name.lower(), api_kind)
        entry = aggregated.get(key)
        if entry is None:
            entry = {
                "api_name": api_name,
                "api_kind": api_kind,
                "is_custom": api_kind == "customApi",
                "is_sentinel": api_name.lower() == "azuresentinel",
                "connection_count": 0,
                "connection_kinds": [],
                "connection_names": [],
                "action_count": 0,
                "parameters": [],
            }
            aggregated[key] = entry
        return entry

    def add_entry(api_name: str, api_kind: str, conn_name: str, conn_kind: str) -> None:
        # Managed Logic App connector identifiers are case-insensitive in ARM and
        # canonically lowercase (e.g. `azuresentinel`, `office365`). Solutions
        # sometimes capitalize them inconsistently -- normalize to lowercase so
        # the same connector doesn't appear as multiple rows in aggregations.
        # Custom API names are author-defined and case-sensitive, so leave them.
        entry = _get_or_create_entry(api_name, api_kind)
        if entry is None:
            return
        entry["connection_count"] += 1
        if conn_kind and conn_kind not in entry["connection_kinds"]:
            entry["connection_kinds"].append(conn_kind)
        if conn_name and conn_name not in entry["connection_names"]:
            entry["connection_names"].append(conn_name)

    def add_action(api_name: str, api_kind: str, action_name: str, params: Dict[str, str]) -> None:
        entry = _get_or_create_entry(api_name, api_kind)
        if entry is None:
            return
        entry["action_count"] += 1
        record: Dict[str, str] = {"action": action_name} if action_name else {}
        record.update(params or {})
        if record:
            entry["parameters"].append(record)

    def parse_api_id(api_id_value: Any) -> Tuple[str, str]:
        """Return (api_kind, api_name) from a (possibly ARM-expression) api.id string."""
        if not isinstance(api_id_value, str):
            return ("", "")
        m = _LOGIC_APP_API_ID_RE.search(api_id_value)
        if not m:
            return ("other", "")
        kind_raw = m.group(1).lower()
        api_kind = "managedApi" if kind_raw == "managedapis" else "customApi"
        api_name = m.group(2)
        if not api_name:
            # Look for an inline parameter reference (e.g. /customApis/', parameters('x'))
            pm = _LOGIC_APP_API_PARAM_REF_RE.search(api_id_value)
            if pm:
                api_name = resolve_param_value(pm.group(2))
        return (api_kind, api_name)

    # Built-in workflow action types (option 2 set) -- map type -> api_name.
    # Other action types are control-flow / data-shaping (Compose, If, Foreach,
    # Switch, Until, Scope, InitializeVariable, SetVariable, ParseJson,
    # Terminate, Response, Wait, Recurrence, etc.) and intentionally skipped.
    builtin_action_map = {
        "http": "http",
        "function": "function",
        "workflow": "workflow",
        "apimanagement": "apimanagement",
    }

    # Workflow definitions to scan for actions/triggers.
    workflow_definitions: List[Dict[str, Any]] = []

    # Walk top-level resources for Microsoft.Web/connections + Microsoft.Logic/workflows
    resources = data.get("resources")
    if isinstance(resources, list):
        for resource in resources:
            if not isinstance(resource, dict):
                continue
            rtype = str(resource.get("type", "")).lower()
            if rtype == "microsoft.web/connections":
                props = resource.get("properties", {}) if isinstance(resource.get("properties"), dict) else {}
                api = props.get("api", {}) if isinstance(props.get("api"), dict) else {}
                api_kind, api_name = parse_api_id(api.get("id", ""))
                if not api_name:
                    continue
                conn_name = str(resource.get("name", "")) if resource.get("name") is not None else ""
                conn_kind = str(resource.get("kind", "")) if resource.get("kind") is not None else ""
                add_entry(api_name, api_kind, conn_name, conn_kind)
            elif rtype == "microsoft.logic/workflows":
                props = resource.get("properties", {}) if isinstance(resource.get("properties"), dict) else {}
                definition = props.get("definition")
                if isinstance(definition, dict):
                    workflow_definitions.append(definition)
    # Also accept a top-level definition (rare bare-Logic-App format).
    top_def = data.get("definition")
    if isinstance(top_def, dict):
        workflow_definitions.append(top_def)

    def _resolve_apiconnection_key(inputs: Any) -> str:
        """Pull the connection key (e.g. 'azuresentinel') from an ApiConnection action's
        host.connection.name expression."""
        if not isinstance(inputs, dict):
            return ""
        host = inputs.get("host")
        if not isinstance(host, dict):
            return ""
        conn = host.get("connection")
        if not isinstance(conn, dict):
            return ""
        # Newer format: explicit referenceName
        ref = conn.get("referenceName")
        if isinstance(ref, str) and ref.strip():
            return ref.strip()
        name_expr = conn.get("name")
        if isinstance(name_expr, str):
            m = _LOGIC_APP_CONNECTION_KEY_RE.search(name_expr)
            if m:
                return m.group(1)
        return ""

    def _walk_actions(actions_obj: Any) -> None:
        if not isinstance(actions_obj, dict):
            return
        for action_name, action in actions_obj.items():
            if not isinstance(action, dict):
                continue
            atype = str(action.get("type", "") or "")
            atype_lower = atype.lower()
            inputs = action.get("inputs", {})
            params = _extract_action_params_of_interest(atype, inputs)

            if atype_lower in builtin_action_map:
                add_action(
                    api_name=builtin_action_map[atype_lower],
                    api_kind="builtin",
                    action_name=str(action_name),
                    params=params,
                )
            elif atype_lower == "apiconnection":
                # Map back to the managed/custom api entry by connection key.
                key = _resolve_apiconnection_key(inputs)
                if key:
                    # Default to managedApi; if a customApi entry already exists
                    # under this name, _get_or_create_entry will reuse it.
                    api_kind = "customApi" if (key.lower(), "customApi") in aggregated else "managedApi"
                    add_action(
                        api_name=key,
                        api_kind=api_kind,
                        action_name=str(action_name),
                        params=params,
                    )

            # Recurse into nested action containers
            _walk_actions(action.get("actions"))
            else_branch = action.get("else")
            if isinstance(else_branch, dict):
                _walk_actions(else_branch.get("actions"))
            cases = action.get("cases")
            if isinstance(cases, dict):
                for case in cases.values():
                    if isinstance(case, dict):
                        _walk_actions(case.get("actions"))
            default = action.get("default")
            if isinstance(default, dict):
                _walk_actions(default.get("actions"))

    for wf_def in workflow_definitions:
        _walk_actions(wf_def.get("actions"))
        # Triggers can also be Http / Recurrence / ApiConnection; include the
        # action-equivalent ones for completeness.
        triggers = wf_def.get("triggers")
        if isinstance(triggers, dict):
            _walk_actions(triggers)

    return list(aggregated.values())


def extract_playbook_queries_and_tables(data: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    """
    Extract KQL queries and write-to tables from a playbook (Logic App) JSON structure.
    
    Returns:
        Tuple of (queries, write_tables):
        - queries: List of KQL query strings from /queryData steps
        - write_tables: List of table names from /api/logs steps (Log-Type header)
    """
    queries: List[str] = []
    write_tables: List[str] = []
    
    def traverse(obj: Any) -> None:
        if isinstance(obj, dict):
            # Check if this is an ApiConnection action
            if obj.get("type") == "ApiConnection":
                inputs = obj.get("inputs", {})
                if isinstance(inputs, dict):
                    path = inputs.get("path", "")
                    
                    # Query step: /queryData or /queryDataV2
                    if path in ("/queryData", "/queryDataV2"):
                        body = inputs.get("body", "")
                        if isinstance(body, str) and body.strip():
                            # Clean up the query - may have escaped newlines
                            query = body.replace("\\r\\n", "\n").replace("\\n", "\n").replace("\\t", "\t")
                            queries.append(query)
                    
                    # Write to table step: /api/logs
                    elif path == "/api/logs":
                        headers = inputs.get("headers", {})
                        if isinstance(headers, dict):
                            log_type = headers.get("Log-Type", "")
                            if isinstance(log_type, str) and log_type.strip():
                                # Log-Type is the table name (without _CL suffix typically added by LA)
                                table_name = log_type.strip()
                                if not table_name.endswith("_CL"):
                                    table_name = f"{table_name}_CL"
                                if table_name not in write_tables:
                                    write_tables.append(table_name)
            
            # Continue traversing
            for value in obj.values():
                traverse(value)
        elif isinstance(obj, list):
            for item in obj:
                traverse(item)
    
    traverse(data)
    return queries, write_tables


def extract_content_item_from_playbook(
    json_path: Path,
    solution_name: str,
    solution_folder: str,
) -> Optional[Dict[str, Any]]:
    """Extract content item metadata from a playbook (Logic App) JSON file."""
    data = read_json(json_path)
    if not data:
        return None
    
    # Playbooks are ARM templates or Logic App definitions
    if not isinstance(data, dict):
        return None
    
    # Check if this is a valid Logic App (playbook)
    # Valid playbooks must have a Microsoft.Logic/workflows resource (ARM template format)
    # or a definition with triggers/actions (Logic App definition format)
    is_logic_app = False
    
    if "resources" in data:
        resources = data.get("resources", [])
        if isinstance(resources, list):
            for resource in resources:
                if isinstance(resource, dict):
                    res_type = resource.get("type", "")
                    # Check if this is a Logic App workflow
                    if res_type == "Microsoft.Logic/workflows":
                        is_logic_app = True
                        break
    
    # Check for Logic App definition format (non-ARM)
    if not is_logic_app and "definition" in data:
        definition = data.get("definition", {})
        if isinstance(definition, dict) and ("triggers" in definition or "actions" in definition):
            is_logic_app = True
    
    # If this is not a Logic App, skip it
    if not is_logic_app:
        return None
    
    name = None
    description = ""
    
    # Priority 1: metadata.title (most reliable for display name)
    if "metadata" in data:
        meta = data["metadata"]
        if isinstance(meta, dict):
            if "title" in meta:
                name = meta.get("title")
            description = meta.get("description", "")
    
    # Priority 2: parameters.PlaybookName.defaultValue (only if no metadata title)
    if not name and "parameters" in data:
        params = data["parameters"]
        if isinstance(params, dict):
            if "PlaybookName" in params:
                param_def = params["PlaybookName"]
                if isinstance(param_def, dict):
                    name = param_def.get("defaultValue")
    
    # Priority 3: Use parent folder name if file is azuredeploy.json
    if not name:
        if json_path.stem.lower() == "azuredeploy":
            # Use the parent folder name as the playbook name
            name = json_path.parent.name
        else:
            name = json_path.stem
    
    # Clean up description - replace newlines with space for single-line display
    if description:
        description = " ".join(description.split())
    
    # Always look for README.md file in the playbook folder
    readme_file = ""
    playbook_folder = json_path.parent
    
    # Look for README files in the playbook folder
    for readme_name in ["readme.md", "README.md", "Readme.md", "readme.MD", "README.MD"]:
        candidate = playbook_folder / readme_name
        if candidate.exists():
            # Store the relative path to the README file (will be updated by caller)
            readme_file = readme_name
            
            # If no description from metadata, extract from README
            if not description:
                try:
                    with candidate.open("r", encoding="utf-8", errors="ignore") as f:
                        readme_content = f.read()
                    
                    # Extract description from README
                    # Skip the title (first # line) and get the first paragraph
                    lines = readme_content.split('\n')
                    content_lines = []
                    in_content = False
                    
                    for line in lines:
                        stripped = line.strip()
                        # Skip title lines (start with #)
                        if stripped.startswith('#'):
                            if in_content:
                                break  # Stop at next header
                            continue
                        # Skip empty lines at the beginning
                        if not stripped and not in_content:
                            continue
                        # Skip image links and badges
                        if stripped.startswith('![') or stripped.startswith('[!['):
                            continue
                        # Skip HTML comments
                        if stripped.startswith('<!--'):
                            continue
                        # Start collecting content
                        if stripped:
                            in_content = True
                            content_lines.append(stripped)
                        elif in_content:
                            # Empty line after content - stop at first paragraph
                            break
                    
                    if content_lines:
                        description = " ".join(content_lines)
                        # Clean up markdown formatting
                        description = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', description)  # Remove links
                        description = re.sub(r'\*\*([^*]+)\*\*', r'\1', description)  # Remove bold
                        description = re.sub(r'\*([^*]+)\*', r'\1', description)  # Remove italic
                        description = re.sub(r'`([^`]+)`', r'\1', description)  # Remove code
                        description = " ".join(description.split())  # Normalize whitespace
                except Exception:
                    pass  # Ignore errors reading README
            break
    
    # content_file will be overwritten by the caller with the full relative path
    content_file = json_path.name
    
    # Extract queries and write-to tables from the playbook
    queries, write_tables = extract_playbook_queries_and_tables(data)
    combined_query = "\n---\n".join(queries) if queries else ""
    write_tables_str = ",".join(write_tables) if write_tables else ""

    # Extract Logic App connectors (Microsoft.Web/connections). Stashed under a
    # leading-underscore key so the content_items.csv DictWriter (extrasaction=
    # 'ignore') skips it; consumed later to emit playbook_connectors.csv.
    logic_app_connectors = extract_playbook_logic_app_connectors(data)
    
    # Extract vendor/product from combined queries (legacy)
    vp = {'vendor': set(), 'product': set()}
    for q in queries:
        qvp = extract_vendor_product_from_query(q)
        vp['vendor'].update(qvp['vendor'])
        vp['product'].update(qvp['product'])
    
    # Extract comprehensive filter fields (new)
    ff = get_filter_fields_by_table(queries) if queries else {}
    filter_fields_str = format_filter_fields(ff)
    
    return {
        "content_id": "",
        "content_name": name,
        "content_type": "playbook",
        "content_description": description[:500] if description else "",
        "content_file": content_file,
        "content_readme_file": readme_file,  # New field for README file path
        "content_severity": "",
        "content_status": "",
        "content_kind": "",
        "content_tactics": "",
        "content_techniques": "",
        "content_required_connectors": "",
        "content_query": combined_query,
        "content_query_status": "has_query" if combined_query else "no_query",
        "content_event_vendor": ";".join(sorted(vp['vendor'])) if vp['vendor'] else "",
        "content_event_product": ";".join(sorted(vp['product'])) if vp['product'] else "",
        "content_filter_fields": filter_fields_str,
        "content_write_tables": write_tables_str,
        "solution_name": solution_name,
        "solution_folder": solution_folder,
        "solution_github_url": f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder)}" if solution_folder else "",
        # Internal-only field (leading underscore) -- ignored by the content_items.csv
        # DictWriter and consumed later to emit playbook_connectors.csv.
        "_logic_app_connectors": logic_app_connectors,
        "_field_queries": queries,
    }


def collect_content_items(
    solution_dir: Path,
    solution_name: str,
    solution_folder: str,
    solution_json: Optional[Dict[str, Any]] = None,
    issues: Optional[List[Dict[str, str]]] = None,
) -> List[Dict[str, Any]]:
    """
    Collect all content items from a solution directory.
    
    Uses file system scanning as the primary discovery method, then checks each
    discovered item against the Solution JSON to determine if it's documented.
    Also adds placeholder items for items listed in Solution JSON but not found
    by file scanning.
    
    Args:
        solution_dir: Path to the solution directory
        solution_name: Display name of the solution
        solution_folder: Folder name of the solution
        solution_json: Optional parsed Solution JSON data for checking documentation status
    
    Returns:
        List of content item dictionaries with 'not_in_solution_json' field indicating items found by scanning but not in Solution JSON
    """
    content_items: List[Dict[str, Any]] = []
    
    manifest_paths = get_manifest_content_paths(solution_json)
    legacy_manifest_basenames = get_content_items_from_solution_json(solution_json)
    has_manifest = isinstance(solution_json, dict)
    package_found, package_records = collect_package_content_evidence(
        solution_dir / "Package" / "mainTemplate.json",
        issues,
        solution_name=solution_name,
        solution_folder=solution_folder,
    )
    found_paths: Dict[str, Set[str]] = defaultdict(set)
    scanned_paths: Set[str] = set()

    if issues is not None:
        for key, paths in sorted(get_unknown_manifest_content_keys(solution_json).items()):
            add_issue(
                issues,
                solution_name=solution_name,
                solution_folder=solution_folder,
                reason="manifest_unknown_content_kind",
                details=f"Manifest key '{key}' contains file paths but is not recognized: {', '.join(sorted(paths))}.",
                relevant_file="Data",
            )

    def enrich_item(item: Dict[str, Any], content_type: str, source_path: Path) -> None:
        try:
            relative_path = source_path.relative_to(solution_dir).as_posix()
        except ValueError:
            relative_path = source_path.name
        normalized_relative_path = _normalize_manifest_path(relative_path)
        selected_paths = manifest_paths.get(content_type, set())
        if content_type in XDR_CONTENT_TYPES:
            selected = _manifest_selects_path(relative_path, selected_paths)
        else:
            selected = source_path.name.lower() in legacy_manifest_basenames.get(
                content_type, set()
            )
        item["content_relative_path"] = relative_path
        item["repository_state"] = "found"
        if has_manifest:
            item["manifest_selection_state"] = "selected" if selected else "found_not_selected"
            item["not_in_solution_json"] = "false" if selected else "true"
        else:
            item["manifest_selection_state"] = "unknown"
            item["not_in_solution_json"] = "true"
        item["catalog_state"] = CONTENT_CATALOG_STATE_NOT_CHECKED
        item["catalog_evidence"] = CONTENT_CATALOG_EVIDENCE_NOT_CHECKED
        item.setdefault("content_version", "")
        item.setdefault("content_instance_id", "")
        item.setdefault("content_schema_version", "")
        item.setdefault("resource_type", "")
        item.setdefault("api_version", "")
        item.setdefault("deployment_scope", "")
        item.setdefault("query_surface", "")
        item.setdefault("content_query_count", 1 if item.get("content_query") else 0)
        item.setdefault("provenance_kind", "")
        item.setdefault("source_content_id", "")
        item.setdefault("source_content_type", "")
        item.setdefault("source_content_path", "")
        _retain_content_queries(item)
        item.setdefault("_content_dependencies", [])
        if content_type in XDR_CONTENT_TYPES:
            normalized_kind = (
                "CustomDetection" if content_type == "custom_detection" else "DefenderWorkbook"
            )
            records = dict(package_records)
            apply_package_evidence(item, package_found, records)
            package_matches = [
                record for record in records.values()
                if record.get("content_kind") == normalized_kind
                and (
                    str(item.get("content_id") or "").lower() in record.get("aliases", set())
                    or str(item.get("content_instance_id") or "").lower() in record.get("aliases", set())
                )
            ]
            if package_matches:
                item["package_content_version"] = next(
                    (
                        str(record.get("version") or "")
                        for record in package_matches
                        if record.get("version")
                    ),
                    item.get("package_content_version", ""),
                )
        else:
            item["package_state"] = "unknown"
            item["package_content_version"] = ""
        found_paths[content_type].add(normalized_relative_path)
        scanned_paths.add(normalized_relative_path)

    for content_type, folder_names in CONTENT_TYPE_FOLDERS.items():
        for folder_name in folder_names:
            content_dir = solution_dir / folder_name
            if not content_dir.exists():
                continue

            if content_type in ["analytic_rule", "custom_detection", "hunting_query", "parser", "summary_rule"]:
                # YAML-based content
                for yaml_path in list(content_dir.rglob("*.yaml")) + list(content_dir.rglob("*.yml")):
                    if content_type == "custom_detection":
                        item = extract_content_item_from_custom_detection(
                            yaml_path, solution_name, solution_folder
                        )
                    else:
                        item = extract_content_item_from_yaml(
                            yaml_path, content_type, solution_name, solution_folder
                        )
                    if item:
                        # Calculate relative path within the content folder
                        try:
                            rel_path = yaml_path.relative_to(content_dir)
                            item["content_file"] = str(rel_path).replace("\\", "/")
                        except ValueError:
                            pass
                        enrich_item(item, content_type, yaml_path)
                        content_items.append(item)

            elif content_type in ("workbook", "defender_workbook"):
                # JSON-based content (workbooks)
                for json_path in content_dir.rglob("*.json"):
                    # Skip ARM templates
                    if json_path.name.lower().startswith("azuredeploy"):
                        continue
                    item = extract_content_item_from_workbook(
                        json_path, solution_name, solution_folder, content_type
                    )
                    if item:
                        if content_type == "defender_workbook":
                            try:
                                item["content_file"] = json_path.relative_to(content_dir).as_posix()
                            except ValueError:
                                pass
                        enrich_item(item, content_type, json_path)
                        content_items.append(item)

            elif content_type == "playbook":
                # JSON-based content (playbooks/Logic Apps)
                for json_path in content_dir.rglob("*.json"):
                    item = extract_content_item_from_playbook(json_path, solution_name, solution_folder)
                    if item:
                        # Calculate relative path from content folder (Playbooks folder)
                        try:
                            rel_path = json_path.relative_to(content_dir)
                            item["content_file"] = str(rel_path).replace("\\", "/")
                            # Update readme file path to include the folder
                            if item.get("content_readme_file"):
                                readme_rel_path = json_path.parent / item["content_readme_file"]
                                readme_rel = readme_rel_path.relative_to(content_dir)
                                item["content_readme_file"] = str(readme_rel).replace("\\", "/")
                        except ValueError:
                            pass
                        enrich_item(item, content_type, json_path)
                        content_items.append(item)

            elif content_type == "watchlist":
                # Watchlists are typically JSON
                for json_path in content_dir.rglob("*.json"):
                    data = read_json(json_path)
                    if data:
                        name = json_path.stem
                        if isinstance(data, dict):
                            name = data.get("name", name) or data.get("displayName", name)
                        item = {
                            "content_id": "",
                            "content_name": name,
                            "content_type": "watchlist",
                            "content_description": "",
                            "content_file": json_path.name,
                            "content_readme_file": "",  # Watchlists don't have README files
                            "content_severity": "",
                            "content_status": "",
                            "content_kind": "",
                            "content_tactics": "",
                            "content_techniques": "",
                            "content_required_connectors": "",
                            "content_query": "",
                            "content_query_status": "no_query",  # Watchlists don't have queries
                            "content_event_vendor": "",
                            "content_event_product": "",
                            "content_filter_fields": "",  # Watchlists don't have filter fields
                            "solution_name": solution_name,
                            "solution_folder": solution_folder,
                        }
                        enrich_item(item, content_type, json_path)
                        content_items.append(item)

    if issues is not None:
        for content_type, selected_paths in manifest_paths.items():
            if content_type not in XDR_CONTENT_TYPES:
                continue
            for missing_path in sorted(selected_paths - found_paths.get(content_type, set())):
                add_issue(
                    issues,
                    solution_name=solution_name,
                    solution_folder=solution_folder,
                    reason="manifest_content_missing",
                    details=(
                        f"Manifest references '{missing_path}' as {content_type}, "
                        "but no matching source file was inventoried."
                    ),
                    relevant_file=missing_path,
                )

        seen_package_records: Set[int] = set()
        source_identities = {
            str(item.get("content_id") or "").lower()
            for item in content_items
            if item.get("content_type") in XDR_CONTENT_TYPES
        }
        source_identities.update(
            str(item.get("content_instance_id") or "").lower()
            for item in content_items
            if item.get("content_type") in XDR_CONTENT_TYPES
        )
        for record in package_records.values():
            record_marker = id(record)
            if record_marker in seen_package_records:
                continue
            seen_package_records.add(record_marker)
            if not record.get("registration") or record.get("content_kind") not in XDR_PACKAGE_CONTENT_KINDS:
                continue
            aliases = record.get("aliases", set())
            if not aliases.intersection(source_identities):
                add_issue(
                    issues,
                    solution_name=solution_name,
                    solution_folder=solution_folder,
                    reason="package_content_missing_source",
                    details=(
                        f"Package registers {record.get('content_kind')} "
                        f"'{record.get('content_id')}' but no matching XDR source file was inventoried."
                    ),
                    relevant_file="Package/mainTemplate.json",
                )

    return content_items


def load_legacy_workbook_catalog(repo_root: Path) -> Dict[str, Dict[str, Any]]:
    """Load legacy top-level workbook metadata keyed by repository-relative path."""
    catalog_path = repo_root / "Workbooks" / "WorkbooksMetadata.json"
    catalog = read_json(catalog_path)
    if not isinstance(catalog, list):
        return {}

    by_path: Dict[str, Dict[str, Any]] = {}
    for entry in catalog:
        if not isinstance(entry, dict):
            continue
        relative_path = entry.get("templateRelativePath")
        if not isinstance(relative_path, str) or not relative_path.strip():
            continue
        normalized = relative_path.replace("\\", "/").lstrip("./").casefold()
        by_path[normalized] = entry
    return by_path


def merge_legacy_workbook_metadata(
    item: Dict[str, Any],
    catalog_entry: Optional[Dict[str, Any]],
) -> None:
    """Enrich a workbook without replacing authored workbook or solution values."""
    if not catalog_entry:
        return

    item["legacy_workbook_metadata"] = json.dumps(
        catalog_entry, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    )

    title = catalog_entry.get("title")
    if (
        isinstance(title, str)
        and title.strip()
        and not item.get("_workbook_name_explicit")
    ):
        item["content_name"] = title.strip()

    description = catalog_entry.get("description")
    if (
        not item.get("content_description")
        and isinstance(description, str)
        and description.strip()
    ):
        item["content_description"] = description.strip()
        item["content_description_source"] = "legacy_workbook_catalog"

    version = catalog_entry.get("version")
    if not item.get("content_version") and version is not None:
        item["content_version"] = str(version)

    provider = catalog_entry.get("provider")
    if (
        not item.get("metadata_author")
        and isinstance(provider, str)
        and provider.strip()
    ):
        item["metadata_author"] = provider.strip()

    connectors = catalog_entry.get("dataConnectorsDependencies")
    if not item.get("content_required_connectors") and isinstance(connectors, list):
        item["content_required_connectors"] = ",".join(
            str(value) for value in connectors if str(value).strip()
        )


def _parse_alternative_content_sources(item: Dict[str, Any]) -> List[Dict[str, str]]:
    raw = item.get("alternative_content_sources", "")
    if isinstance(raw, list):
        return [entry for entry in raw if isinstance(entry, dict)]
    if not isinstance(raw, str) or not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [entry for entry in parsed if isinstance(entry, dict)] if isinstance(parsed, list) else []


def _add_alternative_content_source(
    item: Dict[str, Any],
    source: Dict[str, str],
) -> bool:
    """Append a de-duplicated source relationship to an item."""
    existing = _parse_alternative_content_sources(item)
    if source in existing:
        return False
    existing.append(source)
    item["alternative_content_sources"] = json.dumps(
        sorted(
            existing,
            key=lambda entry: (
                entry.get("path", ""),
                entry.get("url", ""),
                entry.get("relationship", ""),
            ),
        ),
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return True


def _workbook_query_signature(item: Dict[str, Any]) -> Tuple[str, ...]:
    """Return the ordered normalized query sequence for a workbook."""
    queries = item.get("_content_queries") or []
    if not isinstance(queries, list):
        query = item.get("content_query", "")
        queries = query.split("\n---\n") if query else []
    return tuple(
        query.strip()
        for query in queries
        if isinstance(query, str) and query.strip()
    )


def _workbook_repository_source(item: Dict[str, Any]) -> Dict[str, str]:
    """Return a workbook's repository-relative source location and URL."""
    content_file = str(item.get("content_file") or "").replace("\\", "/")
    if item.get("content_source") == "Solution":
        relative_path = str(
            item.get("content_relative_path") or f"Workbooks/{content_file}"
        ).replace("\\", "/")
        path = f"Solutions/{item.get('solution_folder', '')}/{relative_path}"
    else:
        path = f"Workbooks/{content_file}"
    return {
        "path": path,
        "url": str(item.get("content_github_url") or f"{GITHUB_REPO_URL}/{quote(path, safe='/')}"),
    }


def link_nonidentical_ordinary_workbook_counterparts(
    all_content_items: List[Dict[str, Any]],
) -> Dict[str, int]:
    """Link top-level/solution companions with exact query parity but different JSON."""
    solutions_by_file: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    top_level: List[Dict[str, Any]] = []
    for item in all_content_items:
        if item.get("content_type") != "workbook":
            continue
        content_file = str(item.get("content_file") or "")
        if item.get("content_source") == "Solution":
            solutions_by_file[Path(content_file).name.casefold()].append(item)
        else:
            top_level.append(item)

    paired_records = 0
    related_pairs = 0
    propagated_descriptions = 0
    for legacy in top_level:
        signature = _workbook_query_signature(legacy)
        if not signature:
            continue
        file_name = Path(str(legacy.get("content_file") or "")).name.casefold()
        for solution in solutions_by_file.get(file_name, []):
            if (
                signature != _workbook_query_signature(solution)
                or legacy.get("_workbook_normalized_json")
                == solution.get("_workbook_normalized_json")
            ):
                continue

            evidence = (
                f"{len(signature)} extracted workbook "
                f"{'query matches' if len(signature) == 1 else 'queries match'} "
                "exactly; full parsed JSON differs"
            )
            legacy_source = _workbook_repository_source(legacy)
            solution_source = _workbook_repository_source(solution)
            added_legacy = _add_alternative_content_source(
                legacy,
                {
                    **solution_source,
                    "relationship": "query_equivalent_nonidentical",
                    "evidence": evidence,
                },
            )
            added_solution = _add_alternative_content_source(
                solution,
                {
                    **legacy_source,
                    "relationship": "query_equivalent_nonidentical",
                    "evidence": evidence,
                },
            )
            if added_legacy:
                paired_records += 1
            if added_solution:
                paired_records += 1
            related_pairs += 1

            if (
                not solution.get("content_description")
                and legacy.get("content_description")
            ):
                solution["content_description"] = legacy["content_description"]
                solution["content_description_source"] = (
                    "related_legacy_workbook_catalog"
                    if legacy.get("legacy_workbook_metadata")
                    else "related_workbook_source"
                )
                propagated_descriptions += 1

    return {
        "related_pairs": related_pairs,
        "paired_records": paired_records,
        "propagated_descriptions": propagated_descriptions,
    }


def deduplicate_ordinary_workbooks(
    all_content_items: List[Dict[str, Any]],
    content_table_mappings: List[Dict[str, str]],
) -> Dict[str, int]:
    """Prefer exact solution-owned ordinary workbooks over duplicate top-level copies."""
    solution_by_json: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for item in all_content_items:
        if (
            item.get("content_type") == "workbook"
            and item.get("content_source") == "Solution"
            and item.get("_workbook_normalized_json")
        ):
            solution_by_json[item["_workbook_normalized_json"]].append(item)

    retained: List[Dict[str, Any]] = []
    removed_item_keys: Set[Tuple[str, str, str, str, str, str]] = set()
    duplicate_top_level = 0
    affected_solution_items = 0
    attached_locations = 0

    for item in all_content_items:
        normalized_json = item.get("_workbook_normalized_json", "")
        matches = (
            solution_by_json.get(normalized_json, [])
            if item.get("content_type") == "workbook"
            and item.get("content_source") != "Solution"
            else []
        )
        if matches:
            duplicate_top_level += 1
            removed_item_keys.add((
                str(item.get("content_type") or ""),
                str(item.get("content_id") or ""),
                str(item.get("content_name") or ""),
                str(item.get("content_file") or "").replace("\\", "/"),
                str(item.get("solution_name") or ""),
                str(item.get("solution_folder") or ""),
            ))
            source_location = {
                **_workbook_repository_source(item),
                "relationship": "exact_parsed_json",
                "evidence": "Full parsed JSON equality",
            }
            for match in matches:
                if item.get("legacy_workbook_metadata") and not match.get("legacy_workbook_metadata"):
                    catalog_entry = json.loads(item["legacy_workbook_metadata"])
                    merge_legacy_workbook_metadata(match, catalog_entry)
                if _add_alternative_content_source(match, source_location):
                    attached_locations += 1
            affected_solution_items += len(matches)
            continue
        retained.append(item)

    all_content_items[:] = retained
    if removed_item_keys:
        content_table_mappings[:] = [
            mapping
            for mapping in content_table_mappings
            if (
                str(mapping.get("content_type") or ""),
                str(mapping.get("content_id") or ""),
                str(mapping.get("content_name") or ""),
                str(mapping.get("content_file") or "").replace("\\", "/"),
                str(mapping.get("solution_name") or ""),
                str(mapping.get("solution_folder") or ""),
            ) not in removed_item_keys
        ]

    relation_stats = link_nonidentical_ordinary_workbook_counterparts(all_content_items)
    return {
        "duplicate_top_level": duplicate_top_level,
        "affected_solution_items": affected_solution_items,
        "attached_locations": attached_locations,
        **relation_stats,
    }


def collect_standalone_content_items(repo_root: Path) -> List[Dict[str, Any]]:
    """
    Collect standalone content items from top-level repository directories.
    
    These are content items that exist outside of Solutions:
    - Detections/ - Analytic rules
    - Hunting Queries/ - Hunting queries  
    - Workbooks/ - Workbook definitions
    - Playbooks/ - Playbook folders
    - Summary rules/ - Summary rules
    - Watchlists/ - Watchlist folders
    
    Items with a metadata section are marked as "Standalone" (Content Hub items).
    Items without metadata are marked as "GitHub Only".
    Stub files (pointing to items moved to solutions) are skipped.
    
    Args:
        repo_root: Path to repository root
        
    Returns:
        List of content item dictionaries with content_source field
    """
    content_items: List[Dict[str, Any]] = []
    workbook_catalog = load_legacy_workbook_catalog(repo_root)
    
    for content_type, (dir_name, file_type) in STANDALONE_CONTENT_DIRS.items():
        content_dir = repo_root / dir_name
        if not content_dir.exists():
            continue
        
        dir_start_count = len(content_items)
        
        if file_type == "yaml":
            # Process YAML files (Detections, Hunting Queries, Summary Rules)
            yaml_files = list(content_dir.rglob("*.yaml")) + list(content_dir.rglob("*.yml"))
            total_files = len(yaml_files)
            log_print(f"  Processing {dir_name}/: {total_files} YAML files...")
            
            for i, yaml_path in enumerate(yaml_files, 1):
                if i % 500 == 0:
                    log_print(f"    {dir_name}/: {i}/{total_files} files processed, {len(content_items) - dir_start_count} items found...")
                
                # Skip README files and templates
                if yaml_path.name.lower().startswith("readme") or yaml_path.name.lower() == "query_template.md":
                    continue
                
                data = read_yaml_safe(yaml_path)
                if not data or not isinstance(data, dict):
                    continue
                
                # Skip stub files
                if is_stub_file(data):
                    continue
                
                # Extract the content item
                # Calculate relative path from content directory
                try:
                    rel_path = yaml_path.relative_to(content_dir)
                    content_folder = str(rel_path.parent).replace("\\", "/") if rel_path.parent != Path(".") else ""
                except ValueError:
                    content_folder = ""
                
                item = extract_content_item_from_yaml(
                    yaml_path, content_type, 
                    solution_name="",  # No solution
                    solution_folder=""
                )
                if not item:
                    continue
                
                # Extract metadata to determine if Standalone or GitHub Only
                metadata = extract_yaml_metadata(data)
                has_metadata = bool(metadata.get("metadata_source_kind") or metadata.get("metadata_author"))
                
                # Set content source
                item["content_source"] = "Standalone" if has_metadata else "GitHub Only"
                
                # Add metadata fields
                item["metadata_source_kind"] = metadata.get("metadata_source_kind", "")
                item["metadata_author"] = metadata.get("metadata_author", "")
                item["metadata_support_tier"] = metadata.get("metadata_support_tier", "")
                item["metadata_categories"] = metadata.get("metadata_categories", "")
                
                # Set standalone-specific fields
                item["content_file"] = str(yaml_path.relative_to(content_dir)).replace("\\", "/")
                item["content_github_url"] = f"{GITHUB_REPO_URL}/{dir_name}/{quote(str(yaml_path.relative_to(content_dir)).replace(chr(92), '/'))}"
                item["not_in_solution_json"] = ""  # Not applicable for standalone
                # Only set solution_name for Standalone items with metadata
                item["solution_name"] = "Standalone Content" if has_metadata else ""
                item["solution_folder"] = dir_name if has_metadata else ""
                
                content_items.append(item)
                
        elif file_type == "json":
            # Process JSON files (Workbooks)
            json_files = list(content_dir.glob("*.json"))
            log_print(f"  Processing {dir_name}/: {len(json_files)} JSON files...")
            
            for json_path in json_files:
                # Skip README and metadata files
                if json_path.name.lower().startswith("readme") or json_path.name.lower() == "workbooksmetadata.json":
                    continue
                
                item = extract_content_item_from_workbook(
                    json_path,
                    solution_name="",
                    solution_folder=""
                )
                if not item:
                    continue

                relative_path = json_path.relative_to(content_dir).as_posix()
                merge_legacy_workbook_metadata(
                    item, workbook_catalog.get(relative_path.casefold())
                )
                
                # Workbooks don't have YAML metadata - check for metadata JSON
                # Mark as GitHub Only by default (no metadata section in JSON workbooks)
                item["content_source"] = "GitHub Only"
                item["metadata_source_kind"] = ""
                item["metadata_author"] = ""
                item["metadata_support_tier"] = ""
                item["metadata_categories"] = ""
                item["content_github_url"] = f"{GITHUB_REPO_URL}/{dir_name}/{quote(json_path.name)}"
                item["not_in_solution_json"] = ""
                # GitHub Only items don't belong to a specific solution
                item["solution_name"] = ""
                item["solution_folder"] = ""
                
                content_items.append(item)
                
        elif file_type == "folder":
            # Process folder-based content (Playbooks, Watchlists)
            folders = [f for f in content_dir.iterdir() if f.is_dir() and not f.name.startswith(".") and f.name.lower() != "templates"]
            log_print(f"  Processing {dir_name}/: {len(folders)} folders...")
            
            for i, item_folder in enumerate(folders, 1):
                if i % 100 == 0:
                    log_print(f"    {dir_name}/: {i}/{len(folders)} folders processed, {len(content_items) - dir_start_count} items found...")
                
                if content_type == "playbook":
                    # Look for azuredeploy.json or other Logic App JSON files
                    json_files = list(item_folder.rglob("*.json"))
                    for json_path in json_files:
                        item = extract_content_item_from_playbook(
                            json_path,
                            solution_name="",
                            solution_folder=""
                        )
                        if not item:
                            continue
                        
                        # Playbooks have metadata in their ARM template
                        # Check for metadata section
                        data = read_json(json_path)
                        has_metadata = False
                        if isinstance(data, dict) and "metadata" in data:
                            meta = data["metadata"]
                            if isinstance(meta, dict) and (meta.get("title") or meta.get("author")):
                                has_metadata = True
                                item["metadata_author"] = meta.get("author", {}).get("name", "") if isinstance(meta.get("author"), dict) else ""
                                item["metadata_support_tier"] = meta.get("support", {}).get("tier", "") if isinstance(meta.get("support"), dict) else ""
                        
                        item["content_source"] = "Standalone" if has_metadata else "GitHub Only"
                        item["metadata_source_kind"] = ""
                        item["metadata_categories"] = ""
                        
                        try:
                            rel_path = json_path.relative_to(content_dir)
                            item["content_file"] = str(rel_path).replace("\\", "/")
                            item["content_github_url"] = f"{GITHUB_REPO_URL}/{dir_name}/{quote(str(rel_path).replace(chr(92), '/'))}"
                        except ValueError:
                            item["content_github_url"] = ""
                        
                        item["not_in_solution_json"] = ""
                        # Only set solution_name for Standalone items with metadata
                        item["solution_name"] = "Standalone Content" if has_metadata else ""
                        item["solution_folder"] = dir_name if has_metadata else ""
                        
                        content_items.append(item)
                        
                elif content_type == "watchlist":
                    # Look for JSON files in watchlist folders
                    json_files = list(item_folder.glob("*.json"))
                    for json_path in json_files:
                        data = read_json(json_path)
                        if not data:
                            continue
                        
                        name = item_folder.name
                        if isinstance(data, dict):
                            name = data.get("name", name) or data.get("displayName", name)
                        
                        try:
                            rel_path = json_path.relative_to(content_dir)
                            content_file = str(rel_path).replace("\\", "/")
                            github_url = f"{GITHUB_REPO_URL}/{dir_name}/{quote(str(rel_path).replace(chr(92), '/'))}"
                        except ValueError:
                            content_file = json_path.name
                            github_url = ""
                        
                        content_items.append({
                            "content_id": "",
                            "content_name": name,
                            "content_type": "watchlist",
                            "content_description": "",
                            "content_file": content_file,
                            "content_readme_file": "",
                            "content_severity": "",
                            "content_status": "",
                            "content_kind": "",
                            "content_tactics": "",
                            "content_techniques": "",
                            "content_required_connectors": "",
                            "content_query": "",
                            "content_query_status": "no_query",
                            "content_event_vendor": "",
                            "content_event_product": "",
                            "content_filter_fields": "",
                            "content_source": "GitHub Only",
                            "content_github_url": github_url,
                            "metadata_source_kind": "",
                            "metadata_author": "",
                            "metadata_support_tier": "",
                            "metadata_categories": "",
                            "not_in_solution_json": "",
                            "solution_name": "",
                            "solution_folder": "",
                        })
        
        # Log summary for this directory
        dir_items_found = len(content_items) - dir_start_count
        if dir_items_found > 0:
            log_print(f"    {dir_name}/: completed, {dir_items_found} items found")
    
    return content_items


def extract_tables_from_content_query(
    query: str,
    parser_names: Set[str],
    parser_table_map: Dict[str, Set[str]],
    return_rejected: bool = False,
    return_parser_map: bool = False,
) -> Union[Set[str], Tuple[Set[str], Set[str]], Tuple[Set[str], Set[str], Dict[str, str]]]:
    """Extract table names from a content item's KQL query.
    
    ASIM parsers (starting with _Im_ or _ASim_) are kept as-is and NOT expanded
    to their underlying tables. This allows documentation to show which parsers
    a content item uses rather than the expanded table list.
    
    Non-ASIM parsers (e.g., solution-specific parsers) are still expanded to their
    underlying tables so documentation shows actual data sources.
    
    Args:
        query: The KQL query to extract tables from
        parser_names: Set of known parser names
        parser_table_map: Mapping of parser names to their underlying tables
        return_rejected: If True, also return rejected table candidates
        return_parser_map: If True, also return mapping of table -> source parser name
        
    Returns:
        If return_rejected is False and return_parser_map is False: Set of valid table names
        If return_rejected is True and return_parser_map is False: Tuple of (valid tables, rejected candidates)
        If return_rejected is True and return_parser_map is True: Tuple of (valid tables, rejected candidates, table_to_parser_map)
    """
    if not query:
        if return_rejected and return_parser_map:
            return (set(), set(), {})
        elif return_rejected:
            return (set(), set())
        else:
            return set()
    
    # Build normalized parser names set for validation
    parser_names_normalized = {normalize_parser_name(p) for p in parser_names}
    parser_table_map_normalized = {normalize_parser_name(k): v for k, v in parser_table_map.items()}
    
    # Build reverse mapping from normalized to original parser name for lookup
    normalized_to_original = {normalize_parser_name(p): p for p in parser_names}
    
    # Use existing query parsing infrastructure, passing known parser names
    # so they're recognized as valid candidates for extraction
    cache: Dict[str, Optional[str]] = {}
    tables = extract_query_table_tokens(
        query, {}, cache,
        allow_parser_tokens=True,
        known_parser_names=parser_names_normalized,
    )
    
    # Process tables - keep ASIM parsers as-is, expand other parsers
    result_tables: Set[str] = set()
    # Track which tables came from which parser (resolved_table -> source_parser)
    table_to_parser: Dict[str, str] = {}
    
    # Helper to check if a name is an ASIM parser/view
    # Matches: _Im_*, _ASim_*, im*, Im*, asim*, ASim* (with or without underscore prefix)
    def is_asim_parser(name: str) -> bool:
        lowered = name.lower() if name else ""
        return (lowered.startswith("_im_") or lowered.startswith("_asim_") or
                lowered.startswith("im") or lowered.startswith("asim"))
    
    for table in tables:
        lowered = table.lower() if table else ""
        # Check if this is an ASIM parser (with or without underscore prefix)
        if is_asim_parser(table):
            # Keep ASIM parser as-is, don't expand
            result_tables.add(table)
        else:
            table_normalized = normalize_parser_name(table)
            if table_normalized in parser_names_normalized or table_normalized in parser_table_map_normalized:
                # This is a non-ASIM parser, expand recursively to underlying tables
                derived_tables = expand_parser_tables(table, parser_table_map)
                if derived_tables:
                    result_tables.update(derived_tables)
                    # Track that these tables came from this parser
                    # Use original parser name (not normalized) for display
                    original_parser = normalized_to_original.get(table_normalized, table)
                    for derived_table in derived_tables:
                        # Only track if not already tracked (first parser wins)
                        if derived_table not in table_to_parser:
                            table_to_parser[derived_table] = original_parser
                else:
                    # Keep the parser name if we can't expand it
                    result_tables.add(table)
            else:
                result_tables.add(table)
    
    # Filter tables through is_valid_table_candidate to remove helper functions
    valid_tables = {t for t in result_tables if is_valid_table_candidate(t)}
    # Also filter table_to_parser to only include valid tables
    valid_table_to_parser = {t: p for t, p in table_to_parser.items() if t in valid_tables}
    
    if return_rejected and return_parser_map:
        # Filter out ASIM Empty parsers from rejected tables - these are expected infrastructure
        # patterns used as schema placeholders, not actual unknown tables
        rejected_tables = {
            t for t in (result_tables - valid_tables)
            if not (t.lower().endswith("_empty") and 
                    (t.lower().startswith("_im_") or t.lower().startswith("_asim_")))
        }
        return valid_tables, rejected_tables, valid_table_to_parser
    elif return_rejected:
        # Filter out ASIM Empty parsers from rejected tables - these are expected infrastructure
        # patterns used as schema placeholders, not actual unknown tables
        rejected_tables = {
            t for t in (result_tables - valid_tables)
            if not (t.lower().endswith("_empty") and 
                    (t.lower().startswith("_im_") or t.lower().startswith("_asim_")))
        }
        return valid_tables, rejected_tables
    return valid_tables


def parse_args(default_repo_root: Path) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Extract connector metadata and table usage per solution")
    parser.add_argument(
        "--solutions-dir",
        type=Path,
        default=default_repo_root / "Solutions",
        help="Path to the Solutions directory (default: %(default)s)",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "solutions_connectors_tables_mapping.csv",
        help="Path for the generated CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--report",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "solutions_connectors_tables_issues_and_exceptions_report.csv",
        help="Path for the no-table issues report file (default: %(default)s)",
    )
    parser.add_argument(
        "--connectors-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "connectors.csv",
        help="Path for the connectors CSV file with collection methods (default: %(default)s)",
    )
    parser.add_argument(
        "--solutions-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "solutions.csv",
        help="Path for the solutions CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--tables-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "tables.csv",
        help="Path for the tables CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--tables-reference-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "tables_reference.csv",
        help="Path to tables_reference.csv for table metadata (default: %(default)s)",
    )
    parser.add_argument(
        "--la-table-schemas-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "la_table_schemas.csv",
        help="Path to la_table_schemas.csv for table column schemas from Azure Monitor docs (default: %(default)s)",
    )
    parser.add_argument(
        "--custom-tables-dir",
        type=Path,
        default=default_repo_root / ".script" / "tests" / "KqlvalidationsTests" / "CustomTables",
        help="Path to CustomTables directory for KQL validation table schemas (default: %(default)s)",
    )
    parser.add_argument(
        "--mapping-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "solutions_connectors_tables_mapping_simplified.csv",
        help="Path for the simplified mapping CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--show-detection-methods",
        action="store_true",
        default=False,
        help="Include table_detection_methods column in output CSV (default: False)",
    )
    parser.add_argument(
        "--overrides-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "solution_analyzer_overrides.csv",
        help="Path to overrides CSV file for field value overrides (default: %(default)s)",
    )
    parser.add_argument(
        "--content-items-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "content_items.csv",
        help="Path for the content items CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--content-tables-mapping-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "content_tables_mapping.csv",
        help="Path for the content items to tables mapping CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--content-dependencies-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "content_dependencies.csv",
        help="Path for normalized content dependency and provenance edges (default: %(default)s)",
    )
    parser.add_argument(
        "--playbook-connectors-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "playbook_connectors.csv",
        help="Path for the playbook (Logic App) connectors CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--asim-parsers-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "asim_parsers.csv",
        help="Path for the ASIM parsers CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--parsers-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "parsers.csv",
        help="Path for the non-ASIM parsers CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--solution-dependencies-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "solution_dependencies.csv",
        help="Path for the solution dependencies CSV file (default: %(default)s)",
    )
    parser.add_argument(
        "--table-schemas-csv",
        type=Path,
        default=default_repo_root / "Tools" / "Solutions Analyzer" / "table_schemas.csv",
        help="Path for the table schemas CSV file extracted from DCR definitions (default: %(default)s)",
    )
    parser.add_argument(
        "--force-refresh",
        type=str,
        default="",
        help=(
            "Force re-analysis of specified types, ignoring cached results. "
            "Comma-separated list of: asim, parsers, solutions, standalone, "
            "marketplace, tables, learn_docs. "
            "Use 'all' to refresh everything, or 'all-offline' to refresh all except "
            "network-dependent types (ASIM field docs, marketplace, tables, learn_docs). "
            "'tables' also re-runs collect_table_info.py; 'asim' also re-runs collect_asim_fields.py. "
            "Example: --force-refresh=asim,parsers"
        ),
    )
    parser.add_argument(
        "--skip-marketplace",
        action="store_true",
        help="Skip Azure Marketplace availability checks (offline generation)",
    )
    return parser.parse_args()


def _retain_content_queries(item: Dict[str, Any]) -> List[str]:
    """Preserve single-query records before removing the CSV-excluded source text."""
    queries = item.get("_content_queries")
    if not queries:
        query = item.get("content_query")
        queries = [query] if query else []
        item["_content_queries"] = queries
    return queries


def analyze_artifact_fields(
    parsers: List[Dict[str, Any]],
    content: List[Dict[str, Any]],
    schema_rows: Iterable[Dict[str, str]],
    expanded_aliases: Optional[Dict[str, Set[str]]] = None,
) -> None:
    """Resolve reads after the mapper has assembled custom and documented schemas."""
    schemas: Dict[str, Set[str]] = defaultdict(set)
    for row in schema_rows:
        schemas[row["table_name"].lower()].add(row["column_name"])

    by_name = defaultdict(list)
    for parser in parsers:
        tables = [t.strip() for t in re.split("[;,]", parser["tables"])]
        parameters = parser.get("_field_params") or [p.partition(":")[0] for p in parser.get("parser_params", "").split(";")]
        parser["_table_fields"] = analyze_fields(
            parser["_field_queries"], tables, schemas, parameters, parser_definition=True
        )
        for name in parser.get("parser_names") or [parser["parser_name"]]:
            by_name[normalize_parser_name(name)].append(parser)

    for item in content:
        queries = item.get("_field_queries") or item.get("_content_queries", [])
        # Table discovery may have resolved a parser alias after collecting the
        # query. Mirror that expansion without treating its outputs as inputs.
        tables = set(item.get("_field_tables", []))
        sources = set(item.get("_field_sources", []))
        if expanded_aliases:
            for alias in tables.intersection(expanded_aliases):
                tables.remove(alias)
                tables.update(expanded_aliases[alias])
                sources.update((t, alias) for t in expanded_aliases[alias])
            sources = {(t, p) for t, p in sources if t not in expanded_aliases}
        # The CSV tracks only one parser per table. A second parser in a join
        # can read additional inputs from the same already-detected table.
        other_sources = set()
        fields = analyze_fields(queries, tables, schemas, other_sources=other_sources)
        read_tables = {t.lower() for t in tables}
        for name in other_sources:
            for parser in by_name.get(normalize_parser_name(name), []):
                sources.update((t, name) for t in read_tables.intersection(parser["_table_fields"]))
        # A parser call reads its underlying fields, not the normalized output
        # names used by the caller. Don't guess between same-named parsers.
        for table, parser_name in sources:
            candidates = by_name[normalize_parser_name(parser_name)]
            local = [p for p in candidates if p.get("solution_folder") == item.get("solution_folder")]
            key = table.lower()
            inputs = {tuple(p["_table_fields"].get(key, [])) for p in local or candidates}
            if len(inputs) == 1:
                columns = inputs.pop()
                if columns:
                    fields[key] = sorted(set(fields.get(key, [])) | set(columns), key=lambda c: (c.lower(), c))
        item["_table_fields"] = fields


def main() -> None:
    global KNOWN_TABLES_LOWER, KNOWN_TABLES_PROPER_CASE
    # Script is in Tools/Solutions Analyzer, repo root is 2 levels up
    repo_root = Path(__file__).resolve().parents[2]
    script_dir = Path(__file__).resolve().parent
    args = parse_args(repo_root)

    # Initialize logging - log file goes to .logs folder (separate from cache)
    logs_dir = script_dir / ".logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    log_path = logs_dir / "map_solutions_connectors_tables.log"
    init_logging(log_path)

    # Initialize file analysis cache (separate .cache folder)
    cache_dir = script_dir / ".cache"
    init_cache(cache_dir, args.force_refresh)

    # Load known tables from tables_reference.csv for whitelist-based table validation
    KNOWN_TABLES_LOWER, KNOWN_TABLES_PROPER_CASE = load_known_tables(script_dir)
    if KNOWN_TABLES_LOWER:
        log_print(f"Loaded {len(KNOWN_TABLES_LOWER)} known table names from tables_reference.csv")

    solutions_dir = args.solutions_dir.resolve()
    if not solutions_dir.exists() or not solutions_dir.is_dir():
        raise SystemExit(f"Solutions directory not found: {solutions_dir}")

    output_path = args.output.resolve()
    output_parent = output_path.parent
    output_parent.mkdir(parents=True, exist_ok=True)

    report_path = args.report.resolve()
    report_parent = report_path.parent
    report_parent.mkdir(parents=True, exist_ok=True)

    # Load ASIM parsers with full metadata for CSV export and parser expansion
    log_print("Loading ASIM parsers from /Parsers/ASim*/Parsers...")
    asim_parser_records, asim_parser_names, asim_parser_table_map, asim_alias_map = load_asim_parsers_detailed(repo_root)
    log_print(f"  Loaded {len(asim_parser_records)} ASIM parser records, {len(asim_parser_names)} parser names, {len(asim_parser_table_map)} parser mappings")
    
    # Load all non-ASIM parsers with detailed metadata
    log_print("Loading non-ASIM parsers from /Parsers/*/ and Solutions/*/Parsers/...")
    all_parser_records, all_parser_names, all_parser_table_map = collect_all_parsers_detailed(repo_root, solutions_dir)
    log_print(f"  Loaded {len(all_parser_records)} parser records, {len(all_parser_names)} parser names, {len(all_parser_table_map)} parser mappings")

    # Build parser_name (lowercase) -> filter_fields_str map. Used by
    # get_connector_filter_fields so a connector whose baseQuery is just a
    # vendor parser call (e.g. "ClarotyEvent") still surfaces the parser's
    # selection-criteria predicates.
    parser_filter_map: Dict[str, str] = {}
    for rec in all_parser_records:
        pname = (rec.get('parser_name') or '').strip()
        ff = (rec.get('filter_fields') or '').strip()
        if pname and ff:
            parser_filter_map[pname.lower()] = ff
    for rec in asim_parser_records:
        pname = (rec.get('parser_name') or '').strip()
        ff = (rec.get('filter_fields') or '').strip()
        if pname and ff:
            parser_filter_map.setdefault(pname.lower(), ff)
        # Also map the parser's equivalent_builtin alias (e.g. "ASimDns" -> imDns) where present
        eq = (rec.get('equivalent_builtin') or '').strip()
        if eq and ff:
            parser_filter_map.setdefault(eq.lower(), ff)
    log_print(f"  Built parser_filter_map with {len(parser_filter_map)} entries (parser-function predicates)")
    
    # For backwards compatibility, also load legacy parsers the old way
    legacy_parsers_dir = repo_root / "Parsers"
    legacy_parser_names, legacy_parser_table_map = collect_legacy_parsers(legacy_parsers_dir)
    
    # Merge all parsers (ASIM takes precedence)
    global_parser_names = all_parser_names | asim_parser_names
    global_parser_table_map = {**all_parser_table_map, **asim_parser_table_map}
    
    # Note: ASIM parsers CSV writing moved to after connectors_data is built
    # to allow connector association to be computed first
    asim_parsers_csv_path = args.asim_parsers_csv.resolve()
    
    # Write non-ASIM parsers CSV
    parsers_csv_path = args.parsers_csv.resolve()
    write_parsers_csv(all_parser_records, parsers_csv_path)

    # Load tables_reference.csv early for use in collection method detection
    tables_reference: Dict[str, Dict[str, str]] = {}
    tables_reference_path = args.tables_reference_csv.resolve()
    if tables_reference_path.exists():
        with tables_reference_path.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                table_name = row.get('table_name', '')
                if table_name:
                    tables_reference[table_name] = row

    # Load overrides from CSV file
    overrides: List[Override] = load_overrides(args.overrides_csv.resolve())
    if overrides:
        log_print(f"Loaded {len(overrides)} override(s) from {args.overrides_csv}")

    # Load synthetic connector definitions from overrides
    synthetic_connectors = load_synthetic_connectors(args.overrides_csv.resolve())
    if synthetic_connectors:
        total_synth = sum(len(v) for v in synthetic_connectors.values())
        log_print(f"Loaded {total_synth} synthetic connector(s) for {len(synthetic_connectors)} solution(s)")

    grouped_rows: Dict[Tuple[str, ...], Dict[str, bool]] = defaultdict(dict)
    row_key_metadata: Dict[Tuple[str, ...], Dict[str, str]] = {}
    combo_with_non_azure: Set[Tuple[str, str, str]] = set()
    missing_connector_json: List[str] = []
    missing_metadata_with_connectors: List[str] = []

    solution_rows_kept: Dict[str, int] = defaultdict(int)
    solution_parser_skipped: Dict[str, Set[str]] = defaultdict(set)
    issues: List[Dict[str, str]] = []
    
    # Content items tracking
    all_content_items: List[Dict[str, Any]] = []
    content_table_mappings: List[Dict[str, str]] = []
    
    # Table schemas from DCR files
    table_schemas_data: List[Dict[str, str]] = []
    
    # Track connector documentation status (filename -> not_in_solution_json)
    connector_not_in_solution_json: Dict[str, str] = {}
    # Connector-level DCR definition URLs discovered from companion DCR files.
    connector_dcr_definition_files: Dict[str, List[str]] = {}
    
    # Track all solutions and identify those without any connectors
    all_solutions_info: Dict[str, Dict[str, str]] = {}
    solutions_without_connectors: Set[str] = set()

    # Get list of solution directories for progress tracking
    solution_dirs = sorted([p for p in solutions_dir.iterdir() if p.is_dir() and p.name.lower() not in EXCLUDED_SOLUTION_FOLDERS], key=lambda p: p.name.lower())
    total_solutions = len(solution_dirs)
    log_print(f"\nProcessing {total_solutions} solution directories...")
    
    for solution_idx, solution_dir in enumerate(solution_dirs, 1):
        # Progress checkpoint every 50 solutions
        if solution_idx % 50 == 0 or solution_idx == 1:
            log_print(f"  [{solution_idx}/{total_solutions}] Processing {solution_dir.name}...")
        solution_info = collect_solution_info(solution_dir.resolve())
        
        # Store all solution info for later processing
        all_solutions_info[solution_info["solution_name"]] = solution_info
        
        has_metadata = (solution_dir / "SolutionMetadata.json").exists()
        solution_parser_names, solution_parser_table_map = collect_parser_metadata(solution_dir.resolve())
        
        # Merge solution parsers with global parsers (ASIM + legacy)
        # ASIM parsers take precedence, then legacy parsers, then solution-specific parsers
        parser_names = solution_parser_names | global_parser_names
        parser_table_map = {**solution_parser_table_map, **global_parser_table_map}
        # Normalize parser names for lookups (handles underscore prefix variations)
        parser_names_lower = {normalize_parser_name(name) for name in parser_names if name}
        
        # Read Solution JSON for content item comparison
        solution_json = find_solution_json(solution_dir.resolve())
        
        # Collect content items for this solution
        solution_content_items = collect_content_items(
            solution_dir.resolve(),
            solution_info["solution_name"],
            solution_info["solution_folder"],
            solution_json=solution_json,
            issues=issues,
        )
        
        # Extract tables from content queries and build mappings
        # Consolidate read/write usage per table per content item
        for item in solution_content_items:
            # Track table usage for this content item: table_name -> set of usages
            item_table_usage: Dict[str, set] = defaultdict(set)
            
            # Extract read tables from queries, also get rejected candidates and parser mappings
            queries = _retain_content_queries(item)
            table_to_parser: Dict[str, str] = {}  # Track which parser each table came from
            field_sources = set()
            rejected_tables: Set[str] = set()
            for query_index, query in enumerate(queries):
                tables, query_rejected_tables, query_table_to_parser = extract_tables_from_content_query(
                    query, parser_names, parser_table_map,
                    return_rejected=True, return_parser_map=True
                )
                for table in tables:
                    if is_valid_table_candidate(table):
                        item_table_usage[table].add("read")
                for table, parser_name in query_table_to_parser.items():
                    table_to_parser.setdefault(table, parser_name)
                    field_sources.add((table, parser_name))
                rejected_tables.update(query_rejected_tables)

            if queries:
                # Log rejected table candidates as issues
                if rejected_tables:
                    # Construct the file path with content type folder for GitHub URL
                    content_type = item.get("content_type", "")
                    content_file = item.get("content_file", "")
                    # Map content_type to its folder name
                    content_type_folder_map = {
                        "analytic_rule": "Analytic Rules",
                        "custom_detection": "XDR Detections",
                        "hunting_query": "Hunting Queries",
                        "workbook": "Workbooks",
                        "defender_workbook": "XDR Workbooks",
                        "playbook": "Playbooks",
                        "parser": "Parsers",
                        "watchlist": "Watchlists",
                        "summary_rule": "Summary Rules",
                    }
                    folder_name = content_type_folder_map.get(content_type, "")
                    if folder_name and content_file:
                        relevant_file_path = item.get("content_relative_path") or f"{folder_name}/{content_file}"
                    else:
                        relevant_file_path = content_file
                    
                    add_issue(
                        issues,
                        solution_name=item["solution_name"],
                        solution_folder=item.get("solution_folder", ""),
                        connector_id="",
                        connector_title="",
                        connector_publisher="",
                        relevant_file=relevant_file_path,
                        reason="content_unknown_table",
                        details=f"{item['content_type']} '{item['content_name']}' references unknown tables: {', '.join(sorted(rejected_tables))}",
                    )
            
            # Extract write tables (from playbooks)
            write_tables_str = item.get("content_write_tables", "")
            if write_tables_str:
                for table in write_tables_str.split(","):
                    table = table.strip()
                    if table and is_valid_table_candidate(table):
                        item_table_usage[table].add("write")
            
            # Now emit one row per table with consolidated usage
            for table, usages in item_table_usage.items():
                # Determine usage string: read, write, or read/write
                if "read" in usages and "write" in usages:
                    usage_str = "read/write"
                elif "write" in usages:
                    usage_str = "write"
                else:
                    usage_str = "read"
                
                # Get the source parser name if this table came from a parser
                source_parser = table_to_parser.get(table, "")
                
                # Normalize table name to proper case from reference
                normalized_table = normalize_table_case(table)
                
                content_table_mappings.append({
                    "solution_name": item["solution_name"],
                    "solution_folder": item.get("solution_folder", ""),
                    "solution_github_url": item.get("solution_github_url", ""),
                    "content_type": item["content_type"],
                    "content_id": item.get("content_id", ""),
                    "content_name": item["content_name"],
                    "content_file": item.get("content_file", ""),
                    "table_name": normalized_table,
                    "table_usage": usage_str,
                    "source_parser": source_parser,
                })
            
            # Remove query and write_tables from output to keep CSV manageable
            item_for_csv = {k: v for k, v in item.items() if k not in ("content_query", "content_write_tables")}
            item_for_csv["_field_tables"] = [t for t, usage in item_table_usage.items() if "read" in usage]
            item_for_csv["_field_sources"] = sorted(field_sources)
            
            # Mark solution-sourced content items
            item_for_csv["content_source"] = "Solution"
            item_for_csv["content_github_url"] = ""  # Will be empty for solution items (use solution_folder)
            item_for_csv["metadata_source_kind"] = ""
            item_for_csv["metadata_author"] = ""
            item_for_csv["metadata_support_tier"] = ""
            item_for_csv["metadata_categories"] = ""
            
            all_content_items.append(item_for_csv)
        
        # Get connector files listed in Solution JSON for comparison
        json_connector_basenames = get_content_items_from_solution_json(solution_json).get("data_connector", set())
        
        # Support "Data Connectors" (preferred), "DataConnectors", and "Data Connector" (singular) folder naming
        data_connectors_dirs = [
            solution_dir / "Data Connectors",
            solution_dir / "DataConnectors",
            solution_dir / "Data Connector",
        ]
        has_valid_connector = False
        has_data_connectors_dir = False
        found_connector_ids: Set[str] = set()
        found_connector_titles: Set[str] = set()

        # Track connector titles seen from non-azuredeploy definition files per directory.
        # This is used to deduplicate CCP v2 azuredeploy wrapper files that produce
        # phantom connector IDs. In CCP v2 folders, two files typically coexist:
        #   1. *_DataConnectorDefinition.json — the actual definition with a literal "id"
        #   2. azuredeploy_*_poller_connector.json — an ARM deployment wrapper whose "id"
        #      is an ARM variable reference (e.g. "[variables('...')]").
        # Both describe the SAME connector. But because the ARM template's "id" cannot be
        # resolved, find_connector_objects() generates a synthetic ID from the title, which
        # differs from the definition file's literal ID. This causes one logical connector
        # to appear as two in the output.
        # Fix: when an azuredeploy file produces a connector with id_generated=True and the
        # same (directory, title) was already seen from a non-azuredeploy file with a literal
        # ID, skip the azuredeploy entry.
        # Key: (parent_directory, connector_title) -> literal connector_id
        definition_title_by_dir: Dict[Tuple[str, str], str] = {}

        for data_connectors_dir in data_connectors_dirs:
            if not data_connectors_dir.exists():
                continue
            has_data_connectors_dir = True
            for json_path in sorted(data_connectors_dir.rglob("*.json")):
                # Track connector documentation status
                basename_lower = json_path.name.lower()
                not_in_json = "true" if basename_lower not in json_connector_basenames else "false"
                # Build a unique key using solution folder and relative path
                connector_file_key = f"{solution_info['solution_folder']}:{json_path.name}"
                connector_not_in_solution_json[connector_file_key] = not_in_json
                
                data = read_json(json_path)
                if data is None:
                    # Log JSON parsing failure as an issue
                    relative_path = safe_relative(json_path, data_connectors_dir)
                    issues.append({
                        "solution_name": solution_info["solution_name"],
                        "solution_folder": solution_info["solution_folder"],
                        "connector_id": "",
                        "connector_title": "",
                        "connector_publisher": "",
                        "relevant_file": str(relative_path),
                        "reason": "json_parse_error",
                        "details": f"Failed to parse JSON file: {json_path.name}",
                    })
                    continue

                # Skip full solution-package ARM templates that happen to live in the
                # Data Connectors folder (e.g. azuredeploy_*.json that bundle analytic
                # rules, hunting queries, playbooks, parsers and a contentPackages
                # resource). They are deployment artifacts, not connector definitions;
                # the connectors they embed are discovered from their authoritative
                # *_DataConnectorDefinition.json / Connector_*.json files. Mining the
                # package template yields a phantom connector (wrong title + merged
                # tables), so drop it here.
                if is_solution_package_template(data):
                    add_issue(
                        issues,
                        solution_name=solution_info["solution_name"],
                        solution_folder=solution_info["solution_folder"],
                        connector_id="",
                        connector_title="",
                        connector_publisher="",
                        relevant_file=safe_relative(json_path, data_connectors_dir),
                        reason="solution_package_template_skipped",
                        details=(
                            f"Skipped '{json_path.name}': it is a full solution-package "
                            f"ARM template (has a contentPackages resource), not a "
                            f"connector definition. Its connectors are discovered from "
                            f"their own definition files."
                        ),
                    )
                    continue

                connector_entries = find_connector_objects(data)
                if not connector_entries:
                    continue

                # --- Deduplicate CCP v2 azuredeploy wrapper connectors ---
                # Phase 1: Register titles from non-azuredeploy files (literal IDs)
                is_azuredeploy_file = json_path.name.lower().startswith("azuredeploy")
                parent_dir_key = str(json_path.parent)
                if not is_azuredeploy_file:
                    for entry in connector_entries:
                        if not entry.get("id_generated", False):
                            title = entry.get("title", "")
                            if title:
                                definition_title_by_dir[(parent_dir_key, title)] = entry.get("id", "")

                # Phase 2: Filter out azuredeploy entries that duplicate a definition file
                if is_azuredeploy_file:
                    # Titles that already have a literal (non-generated) id within THIS
                    # azuredeploy file. A generated-id entry sharing such a title is an
                    # intra-file phantom duplicate: some azuredeploy wrappers emit both a
                    # resource whose id resolves to a literal value AND a second resource
                    # whose id is an unresolvable ARM expression (so it gets a synthetic
                    # title-derived id). For example Cisco Meraki's
                    # azuredeploy_Cisco_Meraki_native_poller_connector.json yields both the
                    # literal "CiscoMerakiNativePoller" and a title-generated
                    # "CiscoMeraki(usingRESTAPI)" — both titled "Cisco Meraki (using REST
                    # API)". They describe the same connector, so the generated one is
                    # dropped. (The pre-existing cross-file dedup below still handles the
                    # literal-id-in-a-separate-definition-file case.)
                    local_literal_id_by_title = {
                        e.get("title", ""): e.get("id", "")
                        for e in connector_entries
                        if not e.get("id_generated", False) and e.get("title")
                    }
                    filtered_entries = []
                    for entry in connector_entries:
                        if entry.get("id_generated", False):
                            title = entry.get("title", "")
                            key = (parent_dir_key, title)
                            real_id = None
                            if key in definition_title_by_dir:
                                real_id = definition_title_by_dir[key]
                            elif title and title in local_literal_id_by_title:
                                real_id = local_literal_id_by_title[title]
                            if real_id is not None:
                                synthetic_id = entry.get("id", "")
                                add_issue(
                                    issues,
                                    solution_name=solution_info["solution_name"],
                                    solution_folder=solution_info["solution_folder"],
                                    connector_id=synthetic_id,
                                    connector_title=title,
                                    connector_publisher=entry.get("publisher", ""),
                                    relevant_file=safe_relative(json_path, data_connectors_dir),
                                    reason="azuredeploy_duplicate_skipped",
                                    details=f"Skipped azuredeploy wrapper connector '{synthetic_id}' "
                                            f"(synthetic ID from title); same title already registered "
                                            f"with literal ID '{real_id}'.",
                                )
                                continue  # Skip this duplicate entry
                        filtered_entries.append(entry)
                    connector_entries = filtered_entries
                    if not connector_entries:
                        continue

                has_valid_connector = True
                
                # === Table extraction with priority ordering ===
                # Priority 1: *_Table.json companion files
                # Priority 2: *_DCR.json companion files
                # Priority 3: Query analysis from connector JSON
                # Priority 4 (fallback): dataTypes from connector definition
                
                table_map: Dict[str, Dict[str, Any]] = {}
                tables_from_companion_files = False
                
                data_types_fallback_tables = extract_tables_from_datatypes_fallback(data)
                
                # Check for companion Table and DCR files
                table_json_files, dcr_json_files = find_companion_table_files(json_path)
                
                # Priority 1: Extract from *_Table.json files
                # Trust tables from companion files - they are explicitly defined
                for table_json_path in table_json_files:
                    table_tables = extract_tables_from_table_json(table_json_path)
                    for tbl_name, tbl_info in table_tables.items():
                        if tbl_name.lower() != "let" and tbl_name.strip():
                            if tbl_name not in table_map:
                                tbl_info["from_companion_file"] = True  # Mark as trusted
                                table_map[tbl_name] = tbl_info
                                tables_from_companion_files = True
                            else:
                                # Merge sources
                                existing_sources = table_map[tbl_name].get("sources", set())
                                if isinstance(existing_sources, set):
                                    existing_sources.update(tbl_info.get("sources", set()))
                
                # Priority 2: Extract from *_DCR.json files
                # Trust tables from companion files - they are explicitly defined
                dcr_schema_rows_for_file: List[Dict[str, str]] = []
                dcr_definition_urls_for_file: List[str] = []
                for dcr_json_path in dcr_json_files:
                    dcr_tables = extract_tables_from_dcr_json(dcr_json_path)
                    for tbl_name, tbl_info in dcr_tables.items():
                        if tbl_name.lower() != "let" and tbl_name.strip():
                            if tbl_name not in table_map:
                                tbl_info["from_companion_file"] = True  # Mark as trusted
                                table_map[tbl_name] = tbl_info
                                tables_from_companion_files = True
                            else:
                                # Merge sources
                                existing_sources = table_map[tbl_name].get("sources", set())
                                if isinstance(existing_sources, set):
                                    existing_sources.update(tbl_info.get("sources", set()))
                    # Extract schema information from this DCR file
                    dcr_relative = safe_relative(dcr_json_path, repo_root)
                    dcr_github_url = f"{GITHUB_REPO_URL}/{quote(str(dcr_relative).replace(chr(92), '/'))}"
                    dcr_definition_urls_for_file.append(dcr_github_url)
                    schema_rows = extract_schema_from_dcr_json(dcr_json_path)
                    for row in schema_rows:
                        row["dcr_file"] = str(dcr_relative)
                        row["solution_name"] = solution_info["solution_name"]
                        row["source"] = "DCR"
                        row["source_url"] = dcr_github_url
                        row["description"] = ""
                    dcr_schema_rows_for_file.extend(schema_rows)

                if dcr_definition_urls_for_file:
                    unique_dcr_urls = sorted(set(dcr_definition_urls_for_file))
                    for entry in connector_entries:
                        # Connector entries may use either connector_id or id depending on source shape.
                        conn_id = entry.get('connector_id', '') or entry.get('id', '')
                        if not conn_id:
                            continue
                        existing_urls = connector_dcr_definition_files.setdefault(conn_id, [])
                        for dcr_url in unique_dcr_urls:
                            if dcr_url not in existing_urls:
                                existing_urls.append(dcr_url)
                
                # Priority 3: Query analysis from connector JSON.
                # When authoritative companion *_Table.json / *_DCR.json files already
                # define the connector's tables, treat the DCR/Table files as the ground
                # truth for what the connector ingests and skip query analysis. Connector
                # UI status queries (e.g. lastDataReceivedQuery) frequently run through a
                # parser that unions legacy tables; mining them would otherwise attach
                # non-ingested tables to the connector (e.g. a v2 CCF connector picking up
                # a legacy *_CL table via its shared parser). The DCR trumps when present.
                if not tables_from_companion_files:
                    query_tables = {k: v for k, v in extract_tables(data).items() if k.lower() != "let"}
                    for tbl_name, tbl_info in query_tables.items():
                        # Accept both valid tables and known parser names (parsers will be expanded later)
                        tbl_name_normalized = normalize_parser_name(tbl_name)
                        if is_valid_table_candidate(tbl_name) or tbl_name_normalized in parser_names_lower:
                            if tbl_name not in table_map:
                                table_map[tbl_name] = tbl_info
                            else:
                                # Merge sources
                                existing_sources = table_map[tbl_name].get("sources", set())
                                if isinstance(existing_sources, set):
                                    existing_sources.update(tbl_info.get("sources", set()))

                # Priority 4: dataTypes fallback (placeholder-expanded) only when
                # companion files and query analysis produced no table definitions.
                if not table_map and data_types_fallback_tables:
                    table_map.update(data_types_fallback_tables)
                
                log_table_candidates = extract_log_analytics_tables(data)
                used_loganalytics_fallback = False
                had_raw_table_definitions = bool(table_map)
                if not table_map and log_table_candidates:
                    used_loganalytics_fallback = True
                    for table_name in log_table_candidates:
                        table_map[table_name] = {
                            "has_mismatch": False,
                            "actual_table": None,
                            "sources": {"logAnalyticsTableId"},
                        }
                if parser_names_lower:
                    for info in table_map.values():
                        actual_name = info.get("actual_table")
                        if actual_name and normalize_parser_name(actual_name) in parser_names_lower:
                            info["has_mismatch"] = False
                            info["actual_table"] = None
                table_entries = list(table_map.items())
                relative_path = safe_relative(json_path, data_connectors_dir)
                is_azuredeploy = json_path.name.lower().startswith("azuredeploy")
                for entry in connector_entries:
                    connector_id = entry.get("id", "")
                    found_connector_ids.add(connector_id)
                    connector_publisher = entry.get("publisher", "")
                    connector_title = entry.get("title", "")
                    found_connector_titles.add(connector_title)
                    connector_id_generated = entry.get("id_generated", False)
                    # Replace newlines with <br> for GitHub CSV rendering
                    connector_description = entry.get("description", "").replace("\n", "<br>").replace("\r", "")
                    connector_instruction_steps = entry.get("instructionSteps", "")
                    connector_permissions = entry.get("permissions", "")
                    had_table_definitions = had_raw_table_definitions
                    parser_filtered_tables: Set[str] = set()
                    parser_expansion_details: Dict[str, Set[str]] = {}
                    produced_rows = 0
                    total_table_entries = len(table_entries)

                    effective_table_entries: List[Tuple[str, Dict[str, Any]]] = []
                    for original_name, table_info in table_entries:
                        if not isinstance(original_name, str) or not original_name:
                            continue
                        lowered = normalize_parser_name(original_name)
                        if lowered and lowered in parser_names_lower:
                            original_sources = set(table_info.get("sources") or [])
                            derived_tables = expand_parser_tables(original_name, parser_table_map)
                            if derived_tables:
                                parser_expansion_details[original_name] = derived_tables
                                for derived_table in sorted(derived_tables):
                                    if not is_valid_table_candidate(derived_table):
                                        continue
                                    derived_sources = set(original_sources)
                                    derived_sources.add(f"parser:{original_name}")
                                    effective_table_entries.append((
                                        derived_table,
                                        {
                                            "has_mismatch": False,
                                            "actual_table": None,
                                            "sources": derived_sources,
                                        },
                                    ))
                                continue
                            solution_parser_skipped[solution_info["solution_name"]].add(original_name)
                            parser_filtered_tables.add(original_name)
                            continue
                        # Trust tables from companion files even if not in known tables list
                        if not table_info.get("from_companion_file") and not is_valid_table_candidate(original_name):
                            continue
                        effective_table_entries.append((original_name, table_info))

                    # Drop tables that this connector references in queries but does not
                    # actually ingest (e.g., Function App health-monitoring queries against
                    # AzureDiagnostics / AzureMetrics). Driven by
                    # Connector,<id>,reported_table_exclusions,table1;table2 in
                    # solution_analyzer_overrides.csv.
                    reported_exclusions = get_connector_override_set(
                        connector_id, 'reported_table_exclusions'
                    )
                    if reported_exclusions and effective_table_entries:
                        filtered_entries: List[Tuple[str, Dict[str, Any]]] = []
                        for entry_name, entry_info in effective_table_entries:
                            if isinstance(entry_name, str) and entry_name.lower() in reported_exclusions:
                                add_issue(
                                    issues,
                                    solution_name=solution_info["solution_name"],
                                    solution_folder=solution_info["solution_folder"],
                                    connector_id=connector_id,
                                    connector_title=connector_title,
                                    connector_publisher=connector_publisher,
                                    relevant_file=relative_path,
                                    reason="reported_table_excluded",
                                    details=(
                                        f"Table '{entry_name}' dropped from connector tables "
                                        f"per Connector reported_table_exclusions override "
                                        f"(referenced in queries but not ingested)."
                                    ),
                                )
                                continue
                            filtered_entries.append((entry_name, entry_info))
                        effective_table_entries = filtered_entries

                    if (
                        effective_table_entries
                        and log_table_candidates
                        and not used_loganalytics_fallback
                    ):
                        extracted_lower = {
                            name.lower()
                            for name, _ in effective_table_entries
                            if isinstance(name, str)
                        }
                        extracted_names = sorted(
                            name for name, _ in effective_table_entries if isinstance(name, str)
                        )
                        for log_name in log_table_candidates:
                            if log_name.lower() not in extracted_lower:
                                add_issue(
                                    issues,
                                    solution_name=solution_info["solution_name"],
                                    solution_folder=solution_info["solution_folder"],
                                    connector_id=connector_id,
                                    connector_title=connector_title,
                                    connector_publisher=connector_publisher,
                                    relevant_file=relative_path,
                                    reason="loganalytics_mismatch",
                                    details=f"logAnalyticsTableId '{log_name}' differs from detected table tokens {extracted_names}",
                                )

                    for table_name, table_info in effective_table_entries:
                        # Trust tables from companion files even if not in known tables list
                        if table_name and not table_info.get("from_companion_file") and not is_valid_table_candidate(table_name):
                            continue
                        if table_name and normalize_parser_name(table_name) in parser_names_lower:
                            continue
                        if not table_name:
                            continue
                        normalized_table_name = normalize_table_case(table_name)
                        if is_internal_connector_association_table(normalized_table_name, tables_reference):
                            add_issue(
                                issues,
                                solution_name=solution_info["solution_name"],
                                solution_folder=solution_info["solution_folder"],
                                connector_id=connector_id,
                                connector_title=connector_title,
                                connector_publisher=connector_publisher,
                                relevant_file=relative_path,
                                reason="internal_table_excluded",
                                details=(
                                    f"Table '{normalized_table_name}' dropped from connector tables "
                                    "because it is classified as an internal Sentinel table; "
                                    "TI tables remain allowlisted for connector attribution."
                                ),
                            )
                            continue
                        plural_sources = table_info.get("plural_sources") or []
                        mismatch = table_info.get("has_mismatch", False)
                        actual_name = table_info.get("actual_table")
                        if plural_sources:
                            plural_list = ", ".join(sorted(plural_sources))
                            add_issue(
                                issues,
                                solution_name=solution_info["solution_name"],
                                solution_folder=solution_info["solution_folder"],
                                connector_id=connector_id,
                                connector_title=connector_title,
                                connector_publisher=connector_publisher,
                                relevant_file=relative_path,
                                reason="plural_table_name",
                                details=f"Plural table name(s) {plural_list} replaced with '{table_name}'.",
                            )
                        row_key = (
                            solution_info["solution_name"],
                            solution_info["solution_folder"],
                            solution_info["solution_publisher_id"],
                            solution_info["solution_offer_id"],
                            solution_info["solution_first_publish_date"],
                            solution_info["solution_last_publish_date"],
                            solution_info["solution_version"],
                            solution_info["solution_support_name"],
                            solution_info["solution_support_tier"],
                            solution_info["solution_support_link"],
                            solution_info["solution_author_name"],
                            solution_info["solution_categories"],
                            connector_id,
                            connector_publisher,
                            connector_title,
                            connector_description,
                            connector_instruction_steps,
                            connector_permissions,
                            connector_id_generated,
                            normalized_table_name,
                        )
                        combo_key = (solution_info["solution_name"], connector_id, normalized_table_name)
                        if not is_azuredeploy:
                            combo_with_non_azure.add(combo_key)

                        existing_flag = grouped_rows[row_key].get(relative_path)
                        if existing_flag is None or (existing_flag and not is_azuredeploy):
                            grouped_rows[row_key][relative_path] = is_azuredeploy
                        metadata_entry = row_key_metadata.setdefault(row_key, {
                            "table_detection_methods": set(),
                        })
                        sources = table_info.get("sources")
                        if sources:
                            existing_sources: Set[str] = metadata_entry.setdefault("table_detection_methods", set())
                            if isinstance(sources, set):
                                existing_sources.update(sources)
                            else:
                                existing_sources.update(set(sources))
                        produced_rows += 1

                    if parser_expansion_details:
                        expansion_messages = []
                        for parser_name in sorted(parser_expansion_details.keys()):
                            resolved_tables = ", ".join(sorted(parser_expansion_details[parser_name]))
                            expansion_messages.append(f"{parser_name}: {resolved_tables}")
                        add_issue(
                            issues,
                            solution_name=solution_info["solution_name"],
                            solution_folder=solution_info["solution_folder"],
                            connector_id=connector_id,
                            connector_title=connector_title,
                            connector_publisher=connector_publisher,
                            relevant_file=relative_path,
                            reason="parser_tables_resolved",
                            details="Parser functions expanded to tables -> " + "; ".join(expansion_messages),
                        )

                    # Associate DCR schema rows with this connector entry
                    for schema_row in dcr_schema_rows_for_file:
                        table_schemas_data.append({
                            **schema_row,
                            "connector_id": connector_id,
                        })

                    if produced_rows == 0:
                        if not had_table_definitions:
                            reason = "no_table_definitions"
                            details = "Connector definition did not expose any table tokens."
                        elif parser_filtered_tables and len(parser_filtered_tables) == total_table_entries:
                            reason = "parser_tables_only"
                            tables_list = ", ".join(sorted(parser_filtered_tables))
                            details = f"All table tokens correspond to parser functions: {tables_list}"
                        elif parser_filtered_tables:
                            reason = "partial_parser_tables"
                            tables_list = ", ".join(sorted(parser_filtered_tables))
                            details = f"Parser tables removed output rows: {tables_list}"
                        else:
                            reason = "table_detection_failed"
                            details = "Table tokens were detected but none could be emitted."
                        if used_loganalytics_fallback and reason == "no_table_definitions":
                            details = "No table tokens detected; emitted tables solely from logAnalyticsTableId values but still filtered."
                        # Always include the connector in the output with an empty
                        # table, regardless of WHY no table rows were produced. A
                        # connector whose every table token was filtered out (parser
                        # functions, failed validation, or a reported_table_exclusions
                        # override — e.g. a Function App health connector that only
                        # references AzureDiagnostics/AzureMetrics) is still a real
                        # connector. Dropping its row would silently remove the whole
                        # solution from the mapping CSV (and therefore the docs index)
                        # when the connector is the solution's only one.
                        row_key = (
                            solution_info["solution_name"],
                            solution_info["solution_folder"],
                            solution_info["solution_publisher_id"],
                            solution_info["solution_offer_id"],
                            solution_info["solution_first_publish_date"],
                            solution_info["solution_last_publish_date"],
                            solution_info["solution_version"],
                            solution_info["solution_support_name"],
                            solution_info["solution_support_tier"],
                            solution_info["solution_support_link"],
                            solution_info["solution_author_name"],
                            solution_info["solution_categories"],
                            connector_id,
                            connector_publisher,
                            connector_title,
                            connector_description,
                            connector_instruction_steps,
                            connector_permissions,
                            connector_id_generated,
                            "",  # Empty table name
                        )
                        existing_flag = grouped_rows[row_key].get(relative_path)
                        if existing_flag is None or (existing_flag and not is_azuredeploy):
                            grouped_rows[row_key][relative_path] = is_azuredeploy
                        produced_rows += 1
                        # Log all issues including no_table_definitions to track items without detected tables
                        add_issue(
                            issues,
                            solution_name=solution_info["solution_name"],
                            solution_folder=solution_info["solution_folder"],
                            connector_id=connector_id,
                            connector_title=connector_title,
                            connector_publisher=connector_publisher,
                            relevant_file=relative_path,
                            reason=reason,
                            details=details,
                        )

        # === Fallback: Check Package/mainTemplate.json for connectors ===
        # Some connectors (e.g., PurviewAudit kind) only exist as ARM resources
        # in the solution package template, not as standalone JSON files.
        main_template_path = solution_dir / "Package" / "mainTemplate.json"
        if main_template_path.exists():
            main_template_data = read_json(main_template_path)
            if main_template_data is not None:
                arm_connectors = find_connectors_in_main_template(main_template_data)
                # Filter out connectors already discovered via Data Connectors files
                # Check both ID and title to avoid duplicates when generated IDs differ
                new_arm_connectors = [
                    c for c in arm_connectors
                    if c.get("id", "") not in found_connector_ids
                    and c.get("title", "") not in found_connector_titles
                ]
                if new_arm_connectors:
                    log_print(f"  Found {len(new_arm_connectors)} additional connector(s) in mainTemplate.json for {solution_info['solution_name']}")
                for arm_entry in new_arm_connectors:
                    arm_connector_id = arm_entry.get("id", "")
                    found_connector_ids.add(arm_connector_id)
                    has_valid_connector = True
                    has_data_connectors_dir = True  # Treat as having connectors
                    # Mark as in-solution: these connectors are ARM resources
                    # defined in the solution's package template
                    mt_file_key = f"{solution_info['solution_folder']}:mainTemplate.json"
                    connector_not_in_solution_json[mt_file_key] = "false"

                    connector_id = arm_connector_id
                    connector_publisher = arm_entry.get("publisher", "")
                    connector_title = arm_entry.get("title", "")
                    connector_id_generated = arm_entry.get("id_generated", False)
                    connector_description = arm_entry.get("description", "").replace("\n", "<br>").replace("\r", "")
                    connector_instruction_steps = arm_entry.get("instructionSteps", "")
                    connector_permissions = arm_entry.get("permissions", "")

                    # Use tables from dataTypes section of connectorUiConfig
                    arm_tables = arm_entry.get("tables_from_datatypes", [])
                    relative_path = "Package/mainTemplate.json"
                    is_azuredeploy = False

                    produced_rows = 0
                    for table_name in arm_tables:
                        if not table_name or not is_valid_table_candidate(table_name):
                            continue

                        normalized_table_name = normalize_table_case(table_name)
                        if is_internal_connector_association_table(normalized_table_name, tables_reference):
                            add_issue(
                                issues,
                                solution_name=solution_info["solution_name"],
                                solution_folder=solution_info["solution_folder"],
                                connector_id=connector_id,
                                connector_title=connector_title,
                                connector_publisher=connector_publisher,
                                relevant_file=str(relative_path),
                                reason="internal_table_excluded",
                                details=(
                                    f"Table '{normalized_table_name}' dropped from connector tables "
                                    "because it is classified as an internal Sentinel table; "
                                    "TI tables remain allowlisted for connector attribution."
                                ),
                            )
                            continue
                        row_key = (
                            solution_info["solution_name"],
                            solution_info["solution_folder"],
                            solution_info["solution_publisher_id"],
                            solution_info["solution_offer_id"],
                            solution_info["solution_first_publish_date"],
                            solution_info["solution_last_publish_date"],
                            solution_info["solution_version"],
                            solution_info["solution_support_name"],
                            solution_info["solution_support_tier"],
                            solution_info["solution_support_link"],
                            solution_info["solution_author_name"],
                            solution_info["solution_categories"],
                            connector_id,
                            connector_publisher,
                            connector_title,
                            connector_description,
                            connector_instruction_steps,
                            connector_permissions,
                            connector_id_generated,
                            normalized_table_name,
                        )
                        combo_key = (solution_info["solution_name"], connector_id, normalized_table_name)
                        combo_with_non_azure.add(combo_key)

                        grouped_rows[row_key][relative_path] = is_azuredeploy
                        metadata_entry = row_key_metadata.setdefault(row_key, {
                            "table_detection_methods": set(),
                        })
                        metadata_entry.setdefault("table_detection_methods", set()).add("mainTemplate:dataTypes")
                        produced_rows += 1

                    if produced_rows == 0:
                        # Connector found but no valid tables - still include with empty table
                        row_key = (
                            solution_info["solution_name"],
                            solution_info["solution_folder"],
                            solution_info["solution_publisher_id"],
                            solution_info["solution_offer_id"],
                            solution_info["solution_first_publish_date"],
                            solution_info["solution_last_publish_date"],
                            solution_info["solution_version"],
                            solution_info["solution_support_name"],
                            solution_info["solution_support_tier"],
                            solution_info["solution_support_link"],
                            solution_info["solution_author_name"],
                            solution_info["solution_categories"],
                            connector_id,
                            connector_publisher,
                            connector_title,
                            connector_description,
                            connector_instruction_steps,
                            connector_permissions,
                            connector_id_generated,
                            "",  # Empty table name
                        )
                        grouped_rows[row_key][relative_path] = is_azuredeploy
                        add_issue(
                            issues,
                            solution_name=solution_info["solution_name"],
                            solution_folder=solution_info["solution_folder"],
                            connector_id=connector_id,
                            connector_title=connector_title,
                            connector_publisher=connector_publisher,
                            relevant_file=str(relative_path),
                            reason="no_table_definitions",
                            details="mainTemplate connector definition did not expose any table dataTypes.",
                        )

        # === Override: Inject synthetic connectors from overrides ===
        # Some connectors (e.g., SAP Docker agent) have no standard definition files
        # and must be defined manually in the overrides CSV.
        folder_key = solution_info["solution_folder"].lower()
        if folder_key in synthetic_connectors:
            synth_entries = synthetic_connectors[folder_key]
            new_synth = [s for s in synth_entries if s["connector_id"] not in found_connector_ids]
            if new_synth:
                log_print(f"  Injecting {len(new_synth)} synthetic connector(s) for {solution_info['solution_name']}")
            for synth in new_synth:
                found_connector_ids.add(synth["connector_id"])
                has_valid_connector = True
                # Mark as in-solution: synthetic connectors are explicitly
                # declared as part of a solution via the override CSV
                synth_file_key = f"{solution_info['solution_folder']}:synthetic_connector_override"
                connector_not_in_solution_json[synth_file_key] = "false"

                connector_id = synth["connector_id"]
                connector_publisher = synth["publisher"]
                connector_title = synth["title"]
                connector_id_generated = False
                connector_description = synth.get("description", "").replace("\n", "<br>").replace("\r", "")
                connector_instruction_steps = synth.get("instruction_steps", "")
                connector_permissions = synth.get("permissions", "")

                synth_tables = synth.get("tables", [])
                relative_path = "synthetic_connector_override"
                is_azuredeploy = False

                produced_rows = 0
                for table_name in synth_tables:
                    if not table_name:
                        continue

                    normalized_table_name = normalize_table_case(table_name)
                    if is_internal_connector_association_table(normalized_table_name, tables_reference):
                        add_issue(
                            issues,
                            solution_name=solution_info["solution_name"],
                            solution_folder=solution_info["solution_folder"],
                            connector_id=connector_id,
                            connector_title=connector_title,
                            connector_publisher=connector_publisher,
                            relevant_file=relative_path,
                            reason="internal_table_excluded",
                            details=(
                                f"Table '{normalized_table_name}' dropped from connector tables "
                                "because it is classified as an internal Sentinel table; "
                                "TI tables remain allowlisted for connector attribution."
                            ),
                        )
                        continue
                    row_key = (
                        solution_info["solution_name"],
                        solution_info["solution_folder"],
                        solution_info["solution_publisher_id"],
                        solution_info["solution_offer_id"],
                        solution_info["solution_first_publish_date"],
                        solution_info["solution_last_publish_date"],
                        solution_info["solution_version"],
                        solution_info["solution_support_name"],
                        solution_info["solution_support_tier"],
                        solution_info["solution_support_link"],
                        solution_info["solution_author_name"],
                        solution_info["solution_categories"],
                        connector_id,
                        connector_publisher,
                        connector_title,
                        connector_description,
                        connector_instruction_steps,
                        connector_permissions,
                        connector_id_generated,
                        normalized_table_name,
                    )
                    combo_key = (solution_info["solution_name"], connector_id, normalized_table_name)
                    combo_with_non_azure.add(combo_key)

                    grouped_rows[row_key][relative_path] = is_azuredeploy
                    metadata_entry = row_key_metadata.setdefault(row_key, {
                        "table_detection_methods": set(),
                    })
                    metadata_entry.setdefault("table_detection_methods", set()).add("synthetic_connector_override")
                    produced_rows += 1

                if produced_rows == 0:
                    # Synthetic connector with no tables - still include with empty table
                    row_key = (
                        solution_info["solution_name"],
                        solution_info["solution_folder"],
                        solution_info["solution_publisher_id"],
                        solution_info["solution_offer_id"],
                        solution_info["solution_first_publish_date"],
                        solution_info["solution_last_publish_date"],
                        solution_info["solution_version"],
                        solution_info["solution_support_name"],
                        solution_info["solution_support_tier"],
                        solution_info["solution_support_link"],
                        solution_info["solution_author_name"],
                        solution_info["solution_categories"],
                        connector_id,
                        connector_publisher,
                        connector_title,
                        connector_description,
                        connector_instruction_steps,
                        connector_permissions,
                        connector_id_generated,
                        "",  # Empty table name
                    )
                    grouped_rows[row_key][relative_path] = is_azuredeploy

        if has_data_connectors_dir and not has_valid_connector:
            missing_connector_json.append(solution_dir.name)
            add_issue(
                issues,
                solution_name=solution_info["solution_name"],
                solution_folder=solution_info["solution_folder"],
                reason="missing_connector_json",
                details="Data Connectors folder exists but contains no readable connector JSON files.",
            )
        if not has_metadata and has_valid_connector:
            missing_metadata_with_connectors.append(solution_dir.name)
            add_issue(
                issues,
                solution_name=solution_info["solution_name"],
                solution_folder=solution_info["solution_folder"],
                reason="missing_solution_metadata",
                details="Solution contains connectors but is missing SolutionMetadata.json.",
            )
        
        # Track solutions that truly have no connectors (no Data Connectors dir or no valid connectors)
        if not has_data_connectors_dir or not has_valid_connector:
            solutions_without_connectors.add(solution_info["solution_name"])

    # Add rows for solutions without any connectors
    for solution_name in sorted(solutions_without_connectors):
        solution_info = all_solutions_info[solution_name]
        # Create a row with solution info but empty connector and table fields
        row_key = (
            solution_info["solution_name"],
            solution_info["solution_folder"],
            solution_info["solution_publisher_id"],
            solution_info["solution_offer_id"],
            solution_info["solution_first_publish_date"],
            solution_info["solution_last_publish_date"],
            solution_info["solution_version"],
            solution_info["solution_support_name"],
            solution_info["solution_support_tier"],
            solution_info["solution_support_link"],
            solution_info["solution_author_name"],
            solution_info["solution_categories"],
            "",  # connector_id
            "",  # connector_publisher
            "",  # connector_title
            "",  # connector_description
            "",  # connector_instruction_steps
            "",  # connector_permissions
            False,  # connector_id_generated
            "",  # table_name
        )
        grouped_rows[row_key] = {}  # Empty file map for solutions without connectors

    rows: List[Dict[str, str]] = []
    
    # Track unique connectors for connectors.csv with collection method info
    connector_info_map: Dict[str, Dict[str, Any]] = {}
    # Track connector -> json_content for collection method detection
    connector_json_content: Dict[str, Tuple[str, str]] = {}  # connector_id -> (json_content, filename)
    # Track whether each (solution_folder, connector_id) was matched to the Solution
    # definition file, and which solutions have at least one matched connector. Used by
    # the post-loop filter to drop folder-only connector artifacts from solutions that
    # ship a working definition file.
    documented_by_sol_conn: Dict[Tuple[str, str], bool] = {}
    solutions_with_documented_connector: Set[str] = set()
    
    for row_key in sorted(grouped_rows.keys()):
        path_map = grouped_rows[row_key]
        combo_key = (row_key[0], row_key[12], row_key[19])  # solution_name, connector_id, table_name
        non_azure_files = sorted([path for path, is_azure in path_map.items() if not is_azure])
        if non_azure_files:
            file_list = non_azure_files
        elif combo_key in combo_with_non_azure:
            continue
        else:
            file_list = sorted(path_map.keys())
        
        # Convert file paths to GitHub URLs
        github_urls = []
        # Resolve the actual Data Connectors folder name on disk for this solution.
        # Solutions use one of three naming conventions; we must use the real one in the
        # GitHub URL or the link 404s.
        solution_folder_name = row_key[1]
        sol_dir = repo_root / "Solutions" / solution_folder_name
        dc_folder_name = "Data Connectors"
        for _candidate in ("Data Connectors", "DataConnectors", "Data Connector"):
            if (sol_dir / _candidate).exists():
                dc_folder_name = _candidate
                break
        for file_path in file_list:
            # Convert backslashes to forward slashes
            normalized = str(file_path).replace("\\", "/")
            # Skip synthetic/override paths that have no real file
            if normalized == "synthetic_connector_override":
                continue
            # Paths from mainTemplate fallback already include their folder prefix (e.g., "Package/mainTemplate.json")
            # Paths from Data Connectors scanning are relative to the Data Connectors folder
            if normalized.startswith("Package/") or "/" in normalized.split("/", 1)[0]:
                # Path includes its own folder prefix
                github_url = f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder_name)}/{quote(normalized)}"
            else:
                # Standard Data Connectors path; use the actual folder name on disk
                github_url = f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder_name)}/{quote(dc_folder_name)}/{quote(normalized)}"
            github_urls.append(github_url)
        
        support_info = row_key_metadata.get(row_key, {"table_detection_methods": set()})
        
        # Build row data WITHOUT collection_method for main CSV (to match master branch format)
        row_data = {
            "Table": row_key[19],
            "solution_name": row_key[0],
            "solution_folder": row_key[1],
            "solution_github_url": f"{GITHUB_REPO_URL}/Solutions/{quote(row_key[1])}",
            "solution_publisher_id": row_key[2],
            "solution_offer_id": row_key[3],
            "solution_first_publish_date": row_key[4],
            "solution_last_publish_date": row_key[5],
            "solution_version": row_key[6],
            "solution_support_name": row_key[7],
            "solution_support_tier": row_key[8],
            "solution_support_link": row_key[9],
            "solution_author_name": row_key[10],
            "solution_categories": row_key[11],
            "connector_id": row_key[12],
            "connector_publisher": row_key[13],
            "connector_title": row_key[14],
            "connector_description": row_key[15],
            "connector_instruction_steps": row_key[16],
            "connector_permissions": row_key[17],
            "connector_id_generated": "true" if row_key[18] else "false",
            "connector_files": ";".join(github_urls),
            "is_unique": "true" if len(file_list) == 1 else "false",
        }
        
        # Only add detection methods if flag is set
        if args.show_detection_methods:
            row_data["table_detection_methods"] = ";".join(sorted(support_info.get("table_detection_methods", set()))) if support_info.get("table_detection_methods") else ""
        
        rows.append(row_data)
        solution_rows_kept[row_key[0]] += 1
        
        # Track connector info for connectors.csv
        connector_id = row_key[12]
        solution_folder = row_key[1]
        # Determine whether this connector is referenced by the Solution definition file
        # (i.e. documented). Computed for every row so the post-loop filter can drop
        # folder-only connector artifacts from solutions that ship a working definition.
        is_documented = False
        if connector_id:
            for github_url in github_urls:
                # github_url is URL-encoded (quote()), but connector_not_in_solution_json
                # is keyed by the raw on-disk filename. Decode before lookup, otherwise any
                # connector whose Data Connectors file name contains a space or parenthesis
                # (e.g. "CEF AMA.json", "Windows Firewall.json") fails to match and is
                # wrongly treated as undocumented.
                filename = unquote(github_url.split('/')[-1]) if github_url else ""
                if connector_not_in_solution_json.get(f"{solution_folder}:{filename}") == "false":
                    is_documented = True
                    break
            # Also check mainTemplate and synthetic connector entries
            if not is_documented:
                for suffix in ("mainTemplate.json", "synthetic_connector_override"):
                    if connector_not_in_solution_json.get(f"{solution_folder}:{suffix}") == "false":
                        is_documented = True
                        break
            if is_documented:
                solutions_with_documented_connector.add(solution_folder)
                documented_by_sol_conn[(solution_folder, connector_id)] = True
            elif (solution_folder, connector_id) not in documented_by_sol_conn:
                documented_by_sol_conn[(solution_folder, connector_id)] = False
        if connector_id and connector_id not in connector_info_map:
            not_in_json = "false" if is_documented else "true"
            
            connector_info_map[connector_id] = {
                'connector_id': connector_id,
                'connector_publisher': row_key[13],
                'connector_title': row_key[14],
                'connector_description': row_key[15],
                'connector_instruction_steps': row_key[16],
                'connector_permissions': row_key[17],
                'connector_id_generated': "true" if row_key[18] else "false",
                'connector_files': ";".join(github_urls),
                'solution_name': row_key[0],  # First solution name (can be multiple)
                'solution_folder': row_key[1],  # Solution folder for README lookup
                'not_in_solution_json': not_in_json,
            }

    # ------------------------------------------------------------------
    # Canonical attribution fix: the per-connector connectors.csv record takes
    # its not_in_solution_json from the FIRST mapping row encountered for that
    # connector_id. A connector can legitimately appear in several rows sourced
    # from different files — e.g. the 1Password connector is mapped from both
    # the definition-referenced "1Password_API_FunctionApp.json" (documented)
    # and a non-referenced "deployment/1Password_data_connector.json" wrapper.
    # If the undocumented row happens to be processed first, the canonical
    # record is wrongly flagged not_in_solution_json="true" ("discovered") even
    # though the connector IS referenced by the solution definition through
    # another file. Re-assert the canonical flag as documented ("false")
    # whenever the connector id is documented in ANY (solution, connector)
    # association.
    # ------------------------------------------------------------------
    documented_any_cids = {
        cid for (_folder, cid), is_doc in documented_by_sol_conn.items() if is_doc
    }
    for cid in documented_any_cids:
        info = connector_info_map.get(cid)
        if info is not None and info.get("not_in_solution_json") == "true":
            info["not_in_solution_json"] = "false"

    # ------------------------------------------------------------------
    # Flag folder-discovered connectors that are NOT referenced by the
    # Solution definition file as UNPUBLISHED (not on the content hub),
    # but ONLY for solutions that HAVE a working definition (i.e. at least
    # one of their connectors matched the Solution JSON).
    #
    # Rationale: when a Solution JSON exists and references its connectors,
    # that definition is authoritative for what ships to the content hub.
    # Extra connector artifacts left in the Data Connectors folder
    # (legacy/superseded poller templates, sample files, ARM wrappers that
    # mint phantom IDs, etc.) are still real, discovered connectors and are
    # RETAINED, but because they are absent from the shipped definition they
    # are not published to the content hub. We keep them and mark
    # is_published=false in the marketplace/is_published pass below, rather
    # than deleting them. When NO connector matched the definition (no
    # Solution JSON, or it references none of the discovered connectors), the
    # folder is the only discovery source and we cannot reliably distinguish a
    # genuinely-unpublished connector from a definition-matching miss, so those
    # are left at their solution-level marketplace status.
    #
    # Two collaborating structures are produced here and consumed in the
    # is_published pass:
    #   * folder_only_sol_conn      -> per-(folder, connector) associations that
    #                                  are folder-only; used to mark the matching
    #                                  mapping rows is_published=false.
    #   * unpublished_folder_only_ids -> connector_ids that are folder-only in
    #                                  EVERY solution they appear in (never
    #                                  documented anywhere); used to mark the
    #                                  canonical connectors.csv record
    #                                  is_published=false. A connector documented
    #                                  by at least one solution stays published
    #                                  through that solution.
    # ------------------------------------------------------------------
    folder_only_sol_conn: Dict[Tuple[str, str], Tuple[str, str]] = {}  # (folder,cid) -> (solution_name, title)
    unpublished_folder_only_ids: Set[str] = set()  # connector_ids folder-only in every solution
    if solutions_with_documented_connector:
        for row in rows:
            cid = row.get("connector_id", "")
            folder = row.get("solution_folder", "")
            if (
                cid
                and folder in solutions_with_documented_connector
                and documented_by_sol_conn.get((folder, cid)) is False
            ):
                folder_only_sol_conn[(folder, cid)] = (
                    row.get("solution_name", ""),
                    row.get("connector_title", ""),
                )

        # A connector is unpublished by this rule only if EVERY solution it
        # appears in is folder-only. Any connector with at least one row that is
        # NOT a folder-only association is documented somewhere and remains
        # published through that solution.
        documented_cids = {
            row.get("connector_id", "")
            for row in rows
            if row.get("connector_id")
            and (row.get("solution_folder", ""), row.get("connector_id", "")) not in folder_only_sol_conn
        }
        unpublished_folder_only_ids = {
            cid for (_folder, cid) in folder_only_sol_conn if cid not in documented_cids
        }

        # Record each folder-only (solution, connector) association in the
        # issues report. The connector is retained but flagged unpublished.
        for (folder, cid), (sol_name, title) in sorted(folder_only_sol_conn.items()):
            add_issue(
                issues,
                solution_name=sol_name,
                solution_folder=folder,
                connector_id=cid,
                connector_title=title,
                connector_publisher="",
                relevant_file="",
                reason="connector_not_in_solution_definition",
                details=(
                    f"Connector '{cid}' was discovered by scanning the '{folder}' "
                    f"Data Connectors folder but is not referenced by the solution "
                    f"definition file (Solution_*.json). Because this solution has a "
                    f"working definition that references other connectors, this "
                    f"folder-only artifact does not ship to the content hub; it is "
                    f"retained but marked is_published=false."
                ),
            )
        if folder_only_sol_conn:
            log_print(
                f"  Flagged {len(folder_only_sol_conn)} folder-only mapping row(s) "
                f"covering {len(unpublished_folder_only_ids)} connector(s) not "
                f"referenced by their solution definition file as unpublished "
                f"(retained, is_published=false)."
            )

    # Build connector -> tables mapping BEFORE filter field extraction
    # This allows filter fields to use the connector's known tables as context
    connector_tables_map: Dict[str, List[str]] = defaultdict(list)
    for row in rows:
        connector_id = row.get('connector_id', '')
        table_name = row.get('Table', '')
        if connector_id and table_name:
            connector_tables_map[connector_id].append(table_name)

    # Now analyze collection methods for all connectors
    # We need to read JSON files again to get content for analysis
    # Also extract vendor/product information from connector queries
    connector_vendor_product: Dict[str, Dict[str, Set[str]]] = {}  # connector_id -> {'vendor': set, 'product': set}
    connector_vendor_product_by_table: Dict[str, Dict[str, Dict[str, Set[str]]]] = {}  # connector_id -> {table_name -> {'vendor': set, 'product': set}}
    connector_filter_fields: Dict[str, Dict[str, Dict[str, Set[str]]]] = {}  # connector_id -> {table_name -> {field_name -> set of values}}
    connector_ccf_config: Dict[str, Tuple[str, Path]] = {}  # connector_id -> (github_url, local_path)
    connector_availability_deprecated: Dict[str, bool] = {}  # connector_id -> True if availability.status == 0
    
    log_print(f"\nAnalyzing connector collection methods and filter fields...")
    for solution_dir in sorted([p for p in solutions_dir.iterdir() if p.is_dir() and p.name.lower() not in EXCLUDED_SOLUTION_FOLDERS], key=lambda p: p.name.lower()):
        for dc_folder_name in ["Data Connectors", "DataConnectors", "Data Connector"]:
            data_connectors_dir = solution_dir / dc_folder_name
            if not data_connectors_dir.exists():
                continue
            for json_path in sorted(data_connectors_dir.rglob("*.json")):
                # Skip non-connector files
                filename = json_path.name.lower()
                if filename in ['function.json', 'host.json', 'proxies.json', 'local.settings.json']:
                    continue
                try:
                    content = json_path.read_text(encoding='utf-8')
                    data = read_json(json_path)
                    if data is None:
                        continue
                    connector_entries = find_connector_objects(data)
                    for entry in connector_entries:
                        conn_id = entry.get('id', '')
                        if conn_id:
                            if conn_id not in connector_json_content:
                                connector_json_content[conn_id] = (content, json_path.name)
                            # Check availability.status for deprecation
                            if conn_id not in connector_availability_deprecated:
                                if is_connector_deprecated_from_json(entry):
                                    connector_availability_deprecated[conn_id] = True
                            # Extract vendor/product from connector queries (aggregated) - legacy
                            vp = get_connector_vendor_product(data)
                            if vp['vendor'] or vp['product']:
                                if conn_id not in connector_vendor_product:
                                    connector_vendor_product[conn_id] = {'vendor': set(), 'product': set()}
                                connector_vendor_product[conn_id]['vendor'].update(vp['vendor'])
                                connector_vendor_product[conn_id]['product'].update(vp['product'])
                            # Extract vendor/product per table - legacy
                            vp_by_table = get_connector_vendor_product_by_table(data)
                            if vp_by_table:
                                if conn_id not in connector_vendor_product_by_table:
                                    connector_vendor_product_by_table[conn_id] = {}
                                for table_name, table_vp in vp_by_table.items():
                                    if table_name not in connector_vendor_product_by_table[conn_id]:
                                        connector_vendor_product_by_table[conn_id][table_name] = {'vendor': set(), 'product': set()}
                                    connector_vendor_product_by_table[conn_id][table_name]['vendor'].update(table_vp['vendor'])
                                    connector_vendor_product_by_table[conn_id][table_name]['product'].update(table_vp['product'])
                            # Extract comprehensive filter fields (new)
                            # Pass the connector's known tables for context (helps when queries use parser functions)
                            known_tables = set(connector_tables_map.get(conn_id, []))
                            ff = get_connector_filter_fields(data, known_tables, parser_filter_map)
                            if ff:
                                if conn_id not in connector_filter_fields:
                                    connector_filter_fields[conn_id] = {}
                                for table_name, fields in ff.items():
                                    if table_name not in connector_filter_fields[conn_id]:
                                        connector_filter_fields[conn_id][table_name] = {}
                                    for field_name, values in fields.items():
                                        if field_name not in connector_filter_fields[conn_id][table_name]:
                                            connector_filter_fields[conn_id][table_name][field_name] = set()
                                        connector_filter_fields[conn_id][table_name][field_name].update(values)
                            # Find CCF config file in the same directory
                            if conn_id not in connector_ccf_config:
                                ccf_config = find_ccf_config_file(json_path)
                                if ccf_config:
                                    # Build GitHub URL for the config file
                                    rel_path = ccf_config.relative_to(solutions_dir)
                                    parts = rel_path.parts
                                    github_url = f"{GITHUB_REPO_URL}/Solutions/" + "/".join(quote(p) for p in parts)
                                    connector_ccf_config[conn_id] = (github_url, ccf_config)
                except Exception:
                    continue
    
    # Build set of deprecated solutions (for inheriting deprecation to connectors)
    deprecated_solutions: Set[str] = set()
    for solution_name, sol_info in all_solutions_info.items():
        sol_description = sol_info.get('solution_description', '')
        if is_solution_deprecated(sol_description):
            deprecated_solutions.add(solution_name)

    # Build connectors with collection method info
    connectors_data: List[Dict[str, str]] = []
    
    # Track per-table attribution for multi-method/API connectors
    # connector_id -> {table_name -> (method, api, reason)}
    per_connector_table_attribution: Dict[str, Dict[str, Tuple[str, str, str]]] = {}
    
    for connector_id, info in sorted(connector_info_map.items()):
        json_content, filename = connector_json_content.get(connector_id, ("", ""))
        
        # Get table metadata for this connector's tables
        table_metadata_list = []
        for table_name in connector_tables_map.get(connector_id, []):
            if table_name in tables_reference:
                table_metadata_list.append(tables_reference[table_name])
        
        collection_method, detection_reason, all_matches = determine_collection_method(
            connector_id=info['connector_id'],
            connector_title=info['connector_title'],
            connector_description=info['connector_description'],
            json_content=json_content,
            filename=filename,
            table_metadata=table_metadata_list if table_metadata_list else None,
        )
        
        # Initialize lists for multi-value collection
        methods: List[str] = [collection_method] if collection_method else []
        method_reasons: List[str] = [detection_reason] if detection_reason else []
        apis: List[str] = []
        api_reasons: List[str] = []
        
        # ARM template scan heuristic (NordPass / Dataminr pattern)
        solution_folder = info.get('solution_folder', '')
        if solution_folder:
            solution_dir = solutions_dir / solution_folder
            # Build candidate connector folders to scan for sibling
            # azuredeploy*.json templates. Try the per-connector subfolder
            # first (most solutions), then fall back to the solution-level
            # Data Connectors/ folder (NordPass-style flat layout).
            candidate_folders: List[Path] = []
            connector_files = info.get('connector_files', '')
            if connector_files:
                first_url = connector_files.split(';')[0]
                parts = unquote(first_url).split('/')
                try:
                    dc_idx = next(i for i, p in enumerate(parts) if p in ('Data Connectors', 'DataConnectors'))
                    if dc_idx + 1 < len(parts):
                        connector_folder_name = parts[dc_idx + 1]
                        # Only treat the next path segment as a folder if it is
                        # not the JSON file itself (flat layouts have the
                        # connector JSON directly under Data Connectors/).
                        if not connector_folder_name.lower().endswith('.json'):
                            candidate_folders.append(solution_dir / parts[dc_idx] / connector_folder_name)
                        # Always also consider the parent Data Connectors/
                        candidate_folders.append(solution_dir / parts[dc_idx])
                except (StopIteration, IndexError):
                    pass
            # Fallback: scan both naming conventions at the solution root
            for dc_name in ("Data Connectors", "DataConnectors"):
                dc_path = solution_dir / dc_name
                if dc_path not in candidate_folders:
                    candidate_folders.append(dc_path)

            arm_result = None
            for candidate in candidate_folders:
                arm_result = _scan_arm_template_for_function_dcr(candidate)
                if arm_result:
                    break

            if arm_result:
                arm_method, arm_api, arm_tables = arm_result
                # Suppress sibling-ARM 'Azure Function' addition when the
                # connector has already self-identified as CCF. CCF v2
                # deployments include a Function App in the sibling
                # azuredeploy_*_poller_connector.json as the poller runner,
                # but from the customer's perspective the connector is still
                # codeless. Keep the API/table attribution since the Function
                # App genuinely participates in ingestion.
                ccf_methods = {"CCF", "CCF Push", "CCF (Legacy)"}
                arm_is_function_for_ccf = (
                    arm_method == "Azure Function"
                    and any(m in ccf_methods for m in methods)
                )
                if arm_method and arm_method not in methods and not arm_is_function_for_ccf:
                    methods.append(arm_method)
                    method_reasons.append("Sibling ARM template declares Function App + DCR / Log Ingestion API resources")
                if arm_api and arm_api not in apis:
                    apis.append(arm_api)
                    api_reasons.append("Sibling ARM template declares DCR / Log Ingestion API resources")
                # Record per-table attribution for ARM-discovered tables
                if connector_id not in per_connector_table_attribution:
                    per_connector_table_attribution[connector_id] = {}
                known_tables = list(connector_tables_map.get(connector_id, []))
                attributed: Set[str] = set()
                if arm_tables:
                    for tbl in arm_tables:
                        # Normalize: drop _CL suffix and surrounding ARM noise
                        tbl_norm = tbl.rstrip("_CL") if tbl.endswith("_CL") else tbl
                        # Try exact, suffix-trimmed, and case-insensitive matches
                        for known in known_tables:
                            known_norm = known.rstrip("_CL") if known.endswith("_CL") else known
                            if known == tbl or known_norm == tbl_norm or known.lower() == tbl.lower():
                                attributed.add(known)
                # Fallback: when ARM expressions like
                # `[concat(parameters('AlertsTableName'),'_CL')]` prevented
                # extracting concrete table names, attribute the ARM-detected
                # method/API to every custom (`_CL`) table the connector owns.
                if not attributed:
                    for known in known_tables:
                        if known.endswith("_CL"):
                            attributed.add(known)
                for matched in attributed:
                    per_connector_table_attribution[connector_id][matched] = (
                        arm_method,
                        arm_api,
                        "Declared in ARM template DCR / Log Ingestion API resources"
                    )
        
        # Get vendor/product info for this connector (legacy)
        vp_info = connector_vendor_product.get(connector_id, {'vendor': set(), 'product': set()})
        
        # Get per-table vendor/product info - serialize as JSON (legacy)
        vp_by_table = connector_vendor_product_by_table.get(connector_id, {})
        # Convert sets to lists for JSON serialization
        vp_by_table_serialized = {}
        for table_name, table_vp in vp_by_table.items():
            vp_by_table_serialized[table_name] = {
                'vendor': sorted(table_vp['vendor']),
                'product': sorted(table_vp['product'])
            }
        
        # Get comprehensive filter fields (new unified format)
        ff = connector_filter_fields.get(connector_id, {})
        filter_fields_str = format_filter_fields(ff)
        
        # Find connector README file
        solution_folder = info.get('solution_folder', '')
        connector_readme_file = ''
        if solution_folder:
            solution_dir = solutions_dir / solution_folder
            readme_rel_path = find_connector_readme(solution_dir)
            if readme_rel_path:
                connector_readme_file = f"Solutions/{quote(solution_folder)}/{readme_rel_path}"
        
        # Determine if connector is deprecated based on title, availability.status, or solution deprecation
        connector_title = info['connector_title']
        solution_name = info.get('solution_name', '')
        is_deprecated = (
            '[DEPRECATED]' in connector_title.upper()
            or connector_title.startswith('[Deprecated]')
            or connector_availability_deprecated.get(connector_id, False)
            or solution_name in deprecated_solutions
        )
        
        # Extract deprecation date from connector description
        connector_deprecation_date = ''
        if is_deprecated:
            connector_deprecation_date = extract_deprecation_date(info['connector_description'])
        
        # Get CCF config file and extract capabilities
        ccf_config_url = ''
        ccf_capabilities_str = ''
        # Check primary method (first in list)
        primary_method = methods[0] if methods else ''
        if primary_method in ('CCF', 'CCF Push'):
            ccf_info = connector_ccf_config.get(connector_id)
            if ccf_info:
                ccf_config_url, ccf_config_path = ccf_info
                capabilities = extract_ccf_capabilities(ccf_config_path)
                ccf_capabilities_str = ';'.join(capabilities) if capabilities else ''
            elif 'pollingConfig' in json_content:
                # Legacy CCF: pollingConfig embedded in primary connector JSON, no separate config
                # Update the primary method in the lists
                methods[0] = 'CCF (Legacy)'
                method_reasons[0] = 'CCF with embedded pollingConfig (no separate config file)'
                capabilities = extract_legacy_ccf_capabilities(json_content)
                ccf_capabilities_str = ';'.join(capabilities) if capabilities else ''
        
        # Drop non-informative collection-method placeholders when at least one
        # informative value (e.g. real Azure Function detection) is also present.
        # Without this, NordPass-style connectors end up with both "Azure Function"
        # and "Unknown (Custom Log)" which clutters downstream rendering.
        _NON_INFO_METHODS = {"Unknown", "Unknown (Custom Log)"}
        if methods and any(m not in _NON_INFO_METHODS for m in methods):
            filtered = [(m, r) for m, r in zip(methods, method_reasons + [""] * (len(methods) - len(method_reasons)))
                        if m not in _NON_INFO_METHODS]
            if filtered:
                methods = [m for m, _ in filtered]
                method_reasons = [r for _, r in filtered]

        # Join multi-valued fields with precedence sorting
        final_method, final_method_reason = _join_multi(methods, method_reasons, COLLECTION_METHOD_PRECEDENCE)
        final_api, final_api_reason = _join_multi(apis, api_reasons, INGESTION_API_PRECEDENCE)

        # Normalize legacy/lowercased labels and collapse parenthesized
        # refinements at write time (COLLECTION_METHOD_GUIDANCE.md §4.4, §4.5).
        final_method = _collapse_parenthesized_refinement(
            _normalize_collection_method(final_method)
        )
        
        connectors_data.append({
            'connector_id': info['connector_id'],
            'connector_publisher': info['connector_publisher'],
            'connector_title': info['connector_title'],
            'connector_description': info['connector_description'],
            'connector_instruction_steps': info['connector_instruction_steps'],
            'connector_permissions': info['connector_permissions'],
            'connector_id_generated': info['connector_id_generated'],
            'connector_files': info['connector_files'],
            'connector_readme_file': connector_readme_file,
            'collection_method': final_method,
            'collection_method_reason': final_method_reason,
            'ingestion_api': final_api,
            'ingestion_api_reason': final_api_reason,
            'event_vendor': ';'.join(sorted(vp_info['vendor'])) if vp_info['vendor'] else '',
            'event_product': ';'.join(sorted(vp_info['product'])) if vp_info['product'] else '',
            'event_vendor_product_by_table': json.dumps(vp_by_table_serialized) if vp_by_table_serialized else '',
            'filter_fields': filter_fields_str,
            'not_in_solution_json': info.get('not_in_solution_json', 'false'),
            'solution_name': info.get('solution_name', ''),
            'is_deprecated': 'true' if is_deprecated else 'false',
            'deprecation_date': connector_deprecation_date,
            'dcr_definition_files': ';'.join(connector_dcr_definition_files.get(connector_id, [])),
            'ccf_config_file': ccf_config_url,
            'ccf_capabilities': ccf_capabilities_str,
        })

    # === TI Upload API detection ===
    # Azure Function connectors whose solution code POSTs indicators to ANY
    # Sentinel TI ingestion management-plane API (current STIX 2.1, STIX 2.0
    # Upload Indicators variant, or the deprecated createIndicator /
    # tiIndicators endpoints) are grouped under a single TI_UPLOAD_METHOD
    # bucket. They do not feed a regular Log Analytics table directly.
    #
    # Table remap: only connectors using the STIX Upload Indicators family
    # actually populate `ThreatIntelIndicators` / `ThreatIntelObjects`. Legacy
    # API users still write to the deprecated `ThreatIntelligenceIndicator`
    # table, so we leave their existing table associations alone.
    ti_upload_connectors: Set[str] = set()
    ti_upload_new_connectors: Set[str] = set()
    repo_root = solutions_dir.parent
    for connector in connectors_data:
        # Check if primary method is Azure Function
        methods_list = connector.get('collection_method', '').split('|')
        if 'Azure Function' not in methods_list:
            continue
        cid = connector.get('connector_id', '')
        files = connector.get('connector_files', '') or ''
        match = connector_uses_ti_upload_api(files, repo_root)
        if match:
            ti_upload_connectors.add(cid)
            # Append to existing methods/APIs instead of replacing
            api_name = TI_UPLOAD_API_NAME_BY_PATTERN.get(match, TI_UPLOAD_DEFAULT_API_NAME)
            
            # Parse existing values
            existing_methods = connector.get('collection_method', '').split('|')
            existing_method_reasons = connector.get('collection_method_reason', '').split('|')
            existing_apis = connector.get('ingestion_api', '').split('|') if connector.get('ingestion_api') else []
            existing_api_reasons = connector.get('ingestion_api_reason', '').split('|') if connector.get('ingestion_api_reason') else []
            
            # Add TI Upload method if not already present
            if TI_UPLOAD_METHOD not in existing_methods:
                existing_methods.append(TI_UPLOAD_METHOD)
                if match in TI_UPLOAD_NEW_TABLE_PATTERNS:
                    ti_upload_new_connectors.add(cid)
                    existing_method_reasons.append(f"Connector code uses Sentinel TI Upload Indicators API ({match})")
                else:
                    existing_method_reasons.append(f"Connector code uses legacy Sentinel TI ingestion API ({match})")
                existing_methods, existing_method_reasons = _drop_ti_upload_superseded(
                    existing_methods, existing_method_reasons
                )
            
            # Add TI Upload API if not already present
            if api_name not in existing_apis:
                existing_apis.append(api_name)
                existing_api_reasons.append(f"Connector code references {api_name} endpoint (matched '{match}')")
            
            # Re-join with precedence
            connector['collection_method'], connector['collection_method_reason'] = _join_multi(
                existing_methods, existing_method_reasons, COLLECTION_METHOD_PRECEDENCE
            )
            connector['ingestion_api'], connector['ingestion_api_reason'] = _join_multi(
                existing_apis, existing_api_reasons, INGESTION_API_PRECEDENCE
            )

    # Filename-suffix heuristic for connectors with no in-repo Function code
    # (e.g. external/doc-only connectors like MISP2Sentinel and the built-in
    # ThreatIntelligenceUploadIndicatorsAPI). The `_UploadIndicatorsAPI`
    # suffix on the connector definition JSON is a strong signal that the
    # connector publishes to the Sentinel STIX Upload Indicators API, which
    # populates the new `ThreatIntelIndicators` / `ThreatIntelObjects` tables.
    # Applied regardless of the original collection_method (covers Unknown,
    # REST Pull API, etc.) but does NOT override an already-detected
    # TI_UPLOAD_METHOD classification.
    for connector in connectors_data:
        cid = connector.get('connector_id', '')
        if cid in ti_upload_connectors:
            continue
        files = connector.get('connector_files', '') or ''
        if not any('_UploadIndicatorsAPI' in seg for seg in files.split(';')):
            continue
        ti_upload_connectors.add(cid)
        ti_upload_new_connectors.add(cid)
        
        # Append to existing lists
        existing_methods = connector.get('collection_method', '').split('|') if connector.get('collection_method') else []
        existing_method_reasons = connector.get('collection_method_reason', '').split('|') if connector.get('collection_method_reason') else []
        existing_apis = connector.get('ingestion_api', '').split('|') if connector.get('ingestion_api') else []
        existing_api_reasons = connector.get('ingestion_api_reason', '').split('|') if connector.get('ingestion_api_reason') else []
        
        if TI_UPLOAD_METHOD not in existing_methods:
            existing_methods.append(TI_UPLOAD_METHOD)
            existing_method_reasons.append(
                "Connector definition filename suffix '_UploadIndicatorsAPI' "
                "indicates Sentinel STIX Upload Indicators API ingestion"
            )
            existing_methods, existing_method_reasons = _drop_ti_upload_superseded(
                existing_methods, existing_method_reasons
            )
        
        if TI_UPLOAD_DEFAULT_API_NAME not in existing_apis:
            existing_apis.append(TI_UPLOAD_DEFAULT_API_NAME)
            existing_api_reasons.append(
                f"Connector definition filename suffix '_UploadIndicatorsAPI' indicates {TI_UPLOAD_DEFAULT_API_NAME}"
            )
        
        # Re-join with precedence
        connector['collection_method'], connector['collection_method_reason'] = _join_multi(
            existing_methods, existing_method_reasons, COLLECTION_METHOD_PRECEDENCE
        )
        connector['ingestion_api'], connector['ingestion_api_reason'] = _join_multi(
            existing_apis, existing_api_reasons, INGESTION_API_PRECEDENCE
        )

    # Override-driven TI Upload reclassification. Picks up connectors whose
    # source code lives outside this repo (e.g. Datalake2SentinelConnector,
    # whose Function App code lives in cert-orangecyberdefense/datalake2sentinel)
    # and is therefore not visible to the URL-pattern or filename heuristics.
    # The override CSV must contain a `Connector,<id>,collection_method,Azure
    # Function (TI Upload API),...` row. We pre-apply that override here so the
    # table-association rewrite below also covers these connectors. The same
    # override is applied again later in the normal override pass, which is
    # idempotent.
    override_ti_ids: Set[str] = set()
    for ov in overrides:
        if (
            ov.entity == 'connector'
            and ov.field == 'collection_method'
            and TI_UPLOAD_METHOD in ov.value.split('|')  # Support multi-value overrides
        ):
            for connector in connectors_data:
                cid = connector.get('connector_id', '')
                if not cid or cid in ti_upload_connectors:
                    continue
                if ov.matches(cid):
                    override_ti_ids.add(cid)
    for connector in connectors_data:
        cid = connector.get('connector_id', '')
        if cid not in override_ti_ids:
            continue
        ti_upload_connectors.add(cid)
        # Default to the new STIX 2.x API family unless a sibling override
        # explicitly sets a different ingestion_api value (applied later).
        ti_upload_new_connectors.add(cid)
        
        # Append to existing lists
        existing_methods = connector.get('collection_method', '').split('|') if connector.get('collection_method') else []
        existing_method_reasons = connector.get('collection_method_reason', '').split('|') if connector.get('collection_method_reason') else []
        existing_apis = connector.get('ingestion_api', '').split('|') if connector.get('ingestion_api') else []
        existing_api_reasons = connector.get('ingestion_api_reason', '').split('|') if connector.get('ingestion_api_reason') else []
        
        if TI_UPLOAD_METHOD not in existing_methods:
            existing_methods.append(TI_UPLOAD_METHOD)
            if not connector.get('collection_method_reason'):
                existing_method_reasons.append("Override classified connector as Sentinel TI Upload Indicators API")
            existing_methods, existing_method_reasons = _drop_ti_upload_superseded(
                existing_methods, existing_method_reasons
            )
        
        if TI_UPLOAD_DEFAULT_API_NAME not in existing_apis and not connector.get('ingestion_api'):
            existing_apis.append(TI_UPLOAD_DEFAULT_API_NAME)
            existing_api_reasons.append("Override classified connector as Sentinel TI Upload Indicators API")
        
        # Re-join with precedence
        connector['collection_method'], connector['collection_method_reason'] = _join_multi(
            existing_methods, existing_method_reasons, COLLECTION_METHOD_PRECEDENCE
        )
        connector['ingestion_api'], connector['ingestion_api_reason'] = _join_multi(
            existing_apis, existing_api_reasons, INGESTION_API_PRECEDENCE
        )

    if ti_upload_connectors:
        # Replace tables only for connectors using the new STIX Upload API
        # family. Legacy-API connectors retain their original table mapping
        # (typically the deprecated `ThreatIntelligenceIndicator`).
        for cid in ti_upload_new_connectors:
            connector_tables_map[cid] = list(TI_UPLOAD_TABLES)

        # Rewrite per-(solution,connector,table) rows: drop the legacy table
        # rows for new-API connectors and emit one row per TI Upload table,
        # preserving all other fields from the original row(s). Legacy-API
        # connectors are left untouched.
        new_rows: List[Dict[str, Any]] = []
        seen_ti_keys: Set[Tuple[str, str, str]] = set()
        for row in rows:
            cid = row.get('connector_id', '')
            if cid in ti_upload_new_connectors:
                base = {k: v for k, v in row.items() if k != 'Table'}
                sol = row.get('solution_name', '')
                for t in TI_UPLOAD_TABLES:
                    key = (sol, cid, t)
                    if key in seen_ti_keys:
                        continue
                    seen_ti_keys.add(key)
                    new_row = dict(base)
                    new_row['Table'] = t
                    new_rows.append(new_row)
            else:
                new_rows.append(row)
        rows = new_rows
        log_print(
            f"\nReclassified {len(ti_upload_connectors)} connector(s) as "
            f"'{TI_UPLOAD_METHOD}' "
            f"({len(ti_upload_new_connectors)} new-API, "
            f"{len(ti_upload_connectors) - len(ti_upload_new_connectors)} legacy-API): "
            + ", ".join(sorted(ti_upload_connectors))
        )

    # === Deprecated-solution duplicate connector pruning ===
    # When a connector_id ships in BOTH a deprecated solution package and a
    # non-deprecated one (e.g. legacy "Threat Intelligence" vs. "Threat
    # Intelligence (NEW)"), the deprecated package's JSON typically still
    # references retired tables (e.g. ThreatIntelligenceIndicator). Those
    # references are misleading because the connector itself only ships data
    # to the tables declared by the active package. Drop the deprecated
    # package's rows for such connectors and re-attribute the canonical
    # connector record to its active-solution instance. Connectors that ONLY
    # exist in deprecated solutions are left untouched.
    deprecated_solution_names: Set[str] = set()
    # Auto-detected from solution description text.
    for sol_name, sol_info in all_solutions_info.items():
        if is_solution_deprecated(sol_info.get('solution_description', '') or ''):
            deprecated_solution_names.add(sol_name)
    # Override-driven (Solution entity, field=is_deprecated, value truthy).
    for ov in overrides:
        if ov.entity == 'solution' and ov.field == 'is_deprecated' \
                and str(ov.value).strip().lower() in ('true', '1', 'yes'):
            for sol_name in all_solutions_info:
                if ov.matches(sol_name):
                    deprecated_solution_names.add(sol_name)

    if deprecated_solution_names:
        # connector_id -> set of solutions it ships in (from rows)
        connector_solution_map: Dict[str, Set[str]] = defaultdict(set)
        for row in rows:
            cid = row.get('connector_id', '')
            sol = row.get('solution_name', '')
            if cid and sol:
                connector_solution_map[cid].add(sol)

        # Connectors that appear in at least one deprecated AND at least one
        # non-deprecated solution: prune the deprecated-solution rows.
        prunable: Dict[str, Set[str]] = {}
        for cid, sols in connector_solution_map.items():
            dep = sols & deprecated_solution_names
            non_dep = sols - deprecated_solution_names
            if dep and non_dep:
                prunable[cid] = dep

        if prunable:
            kept: List[Dict[str, Any]] = []
            dropped_count = 0
            for row in rows:
                cid = row.get('connector_id', '')
                sol = row.get('solution_name', '')
                if cid in prunable and sol in prunable[cid]:
                    dropped_count += 1
                    continue
                kept.append(row)
            rows = kept

            # Re-attribute connector_info_map and connectors_data so the
            # canonical connector record points at an active-solution
            # instance (alphabetically first non-deprecated solution).
            for cid in prunable:
                active_sols = sorted(connector_solution_map[cid] - deprecated_solution_names)
                if not active_sols:
                    continue
                preferred_sol = active_sols[0]
                preferred_info = all_solutions_info.get(preferred_sol, {})
                preferred_folder = preferred_info.get('solution_folder', '')
                if cid in connector_info_map:
                    connector_info_map[cid]['solution_name'] = preferred_sol
                    if preferred_folder:
                        connector_info_map[cid]['solution_folder'] = preferred_folder
                for connector in connectors_data:
                    if connector.get('connector_id') == cid:
                        connector['solution_name'] = preferred_sol

            # Rebuild connector_tables_map from the pruned rows so downstream
            # aggregations (table->connector mappings, intrinsic resolution)
            # see the active-solution view only.
            connector_tables_map = defaultdict(list)
            seen_ct: Set[Tuple[str, str]] = set()
            for row in rows:
                cid = row.get('connector_id', '')
                tname = row.get('Table', '')
                if cid and tname and (cid, tname) not in seen_ct:
                    seen_ct.add((cid, tname))
                    connector_tables_map[cid].append(tname)

            log_print(
                f"\nPruned {dropped_count} row(s) for {len(prunable)} connector(s) "
                f"shared between deprecated and active solutions: "
                + ", ".join(sorted(prunable.keys()))
            )

    # Redirect the marketplace lookup key BEFORE checking availability.
    #
    # The published signal is derived purely from the public Azure Marketplace
    # catalog API, keyed by the solution's "<publisher_id>.<offer_id>" legacy
    # id taken from SolutionMetadata.json. When a solution ships under a
    # different marketplace offer than its repo metadata records — e.g. a
    # renamed/re-published offer, a publisher hand-off, or a repo folder that
    # carries no SolutionMetadata.json at all — the direct lookup 404s and the
    # solution is mis-reported as unpublished even though it is live.
    #
    # Rather than masking that with a blanket `is_published` override (which
    # hard-codes the conclusion and hides any future marketplace change), a
    # Solution-scoped `solution_publisher_id` / `solution_offer_id` override
    # redirects WHAT is looked up so the public marketplace check itself
    # returns the correct, self-maintaining answer. These overrides are applied
    # here, before the check, because the standard solution-override pass runs
    # later (after marketplace status has already been resolved). The mapper
    # never calls the authenticated Content Hub APIs; only the public
    # marketplace catalog is consulted.
    if overrides:
        for _sol_info in all_solutions_info.values():
            apply_overrides_to_row(_sol_info, overrides, 'solution', 'solution_name')

    marketplace_status: Dict[str, Dict[str, str]] = {}
    cache_dir = script_dir / ".cache"
    if args.skip_marketplace:
        log_print("Skipping marketplace availability checks (--skip-marketplace).")
        marketplace_status = {
            solution_name: _empty_marketplace_record(True)
            for solution_name in all_solutions_info
        }
    else:
        marketplace_status = check_all_solutions_marketplace(
            all_solutions_info,
            cache_dir,
            force_refresh=("marketplace" in _force_refresh_types),
        )
    
    # Add is_published to content items based on their solution's marketplace status
    _default_mp = _empty_marketplace_record(True)
    for item in all_content_items:
        solution_name = item.get('solution_name', '')
        mp = marketplace_status.get(solution_name, _default_mp)
        item['is_published'] = mp.get('mp_is_published', 'true')
    
    # Add is_published to content table mappings
    for mapping in content_table_mappings:
        solution_name = mapping.get('solution_name', '')
        mp = marketplace_status.get(solution_name, _default_mp)
        mapping['is_published'] = mp.get('mp_is_published', 'true')
    
    # Add is_published to connectors data. A connector that is not referenced
    # by its solution's definition file (Solution_*.json) does not ship to the
    # content hub, so it is marked unpublished regardless of the solution's own
    # marketplace availability (see the folder-only flagging pass above).
    for connector in connectors_data:
        solution_name = connector.get('solution_name', '')
        mp = marketplace_status.get(solution_name, _default_mp)
        if connector.get('connector_id', '') in unpublished_folder_only_ids:
            connector['is_published'] = 'false'
        else:
            connector['is_published'] = mp.get('mp_is_published', 'true')
    
    # Add is_published to main mapping rows. A folder-only (solution, connector)
    # association is absent from that solution's definition file and therefore
    # is not published to the content hub for that solution, even if the
    # connector is published through a different solution.
    for row in rows:
        solution_name = row.get('solution_name', '')
        mp = marketplace_status.get(solution_name, _default_mp)
        key = (row.get('solution_folder', ''), row.get('connector_id', ''))
        if key in folder_only_sol_conn:
            row['is_published'] = 'false'
        else:
            row['is_published'] = mp.get('mp_is_published', 'true')
    
    # Collect standalone content items from top-level directories
    log_print("\nCollecting standalone content items from top-level directories...")
    standalone_items = collect_standalone_content_items(repo_root)
    
    # Add is_published status to standalone items (standalone items are not in marketplace)
    for item in standalone_items:
        item['is_published'] = ''  # Not applicable for standalone items
    
    # Extract table mappings from standalone content items
    for item in standalone_items:
        query = item.get('content_query', '')
        write_tables_raw = item.get('content_write_tables', '')
        # content_write_tables is a comma-separated string, not a list
        write_tables = [t.strip() for t in write_tables_raw.split(',') if t.strip()] if write_tables_raw else []
        if query or write_tables:
            # Extract read tables from query using global parsers
            read_tables, _, field_sources = extract_tables_from_content_query(
                query, global_parser_names, global_parser_table_map, return_rejected=True, return_parser_map=True
            )
            _retain_content_queries(item)
            item["_field_tables"] = sorted(read_tables)
            item["_field_sources"] = list(field_sources.items())
            for table in read_tables:
                # Normalize table name to proper case from reference
                normalized_table = normalize_table_case(table)
                content_table_mappings.append({
                    "solution_name": item.get("solution_name", "Standalone Content"),
                    "solution_folder": item.get("solution_folder", ""),
                    "solution_github_url": item.get("solution_github_url", ""),
                    "content_type": item.get("content_type", ""),
                    "content_id": item.get("content_id", ""),
                    "content_name": item.get("content_name", ""),
                    "content_file": item.get("content_file", ""),
                    "table_name": normalized_table,
                    "table_usage": "read",
                    "is_published": "",  # Not applicable
                })
            # Add write tables
            for table in write_tables:
                usage = "read/write" if table in read_tables else "write"
                # Normalize table name to proper case from reference
                normalized_table = normalize_table_case(table)
                content_table_mappings.append({
                    "solution_name": item.get("solution_name", "Standalone Content"),
                    "solution_folder": item.get("solution_folder", ""),
                    "solution_github_url": item.get("solution_github_url", ""),
                    "content_type": item.get("content_type", ""),
                    "content_id": item.get("content_id", ""),
                    "content_name": item.get("content_name", ""),
                    "content_file": item.get("content_file", ""),
                    "table_name": normalized_table,
                    "table_usage": usage,
                    "is_published": "",
                })
        
        # Remove query and write_tables from output for CSV
        item.pop('content_query', None)
        item.pop('content_write_tables', None)
    
    # Merge standalone items with solution content items
    all_content_items.extend(standalone_items)
    log_print(f"  Added {len(standalone_items)} standalone content items")
    workbook_dedup = deduplicate_ordinary_workbooks(
        all_content_items, content_table_mappings
    )
    log_print(
        "  Deduplicated "
        f"{workbook_dedup['duplicate_top_level']} exact top-level workbook copies "
        f"into {workbook_dedup['affected_solution_items']} retained solution records "
        f"with {workbook_dedup['attached_locations']} alternative source locations"
    )
    log_print(
        "  Linked "
        f"{workbook_dedup['related_pairs']} query-equivalent nonidentical workbook "
        f"pairs across {workbook_dedup['paired_records']} records and propagated "
        f"{workbook_dedup['propagated_descriptions']} supported descriptions"
    )

    # ---- Resolve parser names mis-recorded as tables --------------------------
    # Some content-item queries call a solution/ASIM parser function (e.g.
    # `ImpervaWAFCloud`, `OktaSSO`) that the per-query expansion failed to
    # resolve, so the parser NAME leaked into content_table_mappings as if it
    # were a table -- and would otherwise surface as a phantom table page with no
    # data. Rewrite every mapping whose table_name is actually a known parser
    # into that parser's underlying tables (tagging `source_parser`). A token
    # that is itself a genuine table -- documented in tables_reference.csv or a
    # `*_CL` custom log (e.g. the parser-and-table `CortexXDR_Incidents_CL`) -- is
    # always kept as-is.
    #
    # The parser universe is built from the exact records written to parsers.csv /
    # asim_parsers.csv (each record's `parser_name` + `tables`), so it matches
    # precisely what the analyzer reports as a parser.
    _parser_tables_map: Dict[str, Set[str]] = {}
    _parser_names_norm: Set[str] = set()
    for _rec in list(all_parser_records) + list(asim_parser_records):
        _nm = (_rec.get('parser_name') or '').strip()
        if not _nm:
            continue
        _parser_names_norm.add(normalize_parser_name(_nm))
        _raw_tbls = (_rec.get('tables') or '').replace(';', ',')
        _parser_tables_map[_nm.lower()] = {
            t.strip() for t in _raw_tbls.split(',') if t.strip()
        }

    def _is_parser_not_table(name: str) -> bool:
        """True if `name` is a parser function that is NOT itself a real table.

        A parser name is kept as a genuine table when ANY of these hold:
          - the parser reads a same-named table (self-referential, e.g.
            `CortexXDR_Incidents_CL`, whose parser resolves to that table), or
          - the name is a `*_CL` custom log, or
          - tables_reference.csv documents it as a real Azure Monitor / Defender
            XDR table (`source_azure_monitor`/`source_defender_xdr` == `Yes`).
        Otherwise it is a pure parser alias and must not surface as a table -- even
        when it was mistakenly listed in tables_reference.csv via the
        `source_sentinel_tables` discovery source (the phantom-table bug).
        """
        if not name:
            return False
        if normalize_parser_name(name) not in _parser_names_norm:
            return False  # not a known parser at all
        low = name.strip().lower()
        if low.endswith('_cl'):
            return False  # real custom-log table
        own = {t.strip().lower() for t in _parser_tables_map.get(low, set())}
        if low in own:
            return False  # self-referential parser over a same-named real table
        ref = tables_reference.get(name, {}) or tables_reference.get(normalize_table_case(name), {})
        if (ref.get('source_azure_monitor', '').strip().lower() == 'yes' or
                ref.get('source_defender_xdr', '').strip().lower() == 'yes'):
            return False  # genuinely documented Azure Monitor / Defender table
        return True  # pure parser alias -> not a table

    def _expand_parser_to_real_tables(name: str) -> Set[str]:
        """Expand a parser name to its underlying real table names (recursively),
        dropping any residual parser tokens. May be empty (parser with no tables)."""
        expanded = expand_parser_tables(name, _parser_tables_map)
        return {
            normalize_table_case(t) for t in expanded
            if t and not _is_parser_not_table(t)
        }

    _resolved_mappings: List[Dict[str, str]] = []
    _seen_map_keys: Set[Tuple[str, str, str, str]] = set()
    _phantom_parser_tables: Set[str] = set()
    for mapping in content_table_mappings:
        tname = mapping.get('table_name', '')
        if not _is_parser_not_table(tname):
            _resolved_mappings.append(mapping)
            continue
        _phantom_parser_tables.add(tname)
        for real_table in sorted(_expand_parser_to_real_tables(tname)):
            new_map = dict(mapping)
            new_map['table_name'] = real_table
            new_map['source_parser'] = tname
            key = (new_map.get('content_id', ''), new_map.get('content_name', ''),
                   real_table, new_map.get('table_usage', ''))
            if key in _seen_map_keys:
                continue
            _seen_map_keys.add(key)
            _resolved_mappings.append(new_map)
    if _phantom_parser_tables:
        content_table_mappings[:] = _resolved_mappings
        log_print(
            f"  Resolved {len(_phantom_parser_tables)} parser name(s) mis-recorded as "
            f"tables into their underlying tables: {', '.join(sorted(_phantom_parser_tables))}"
        )
    log_print("\nAssociating connectors to ASIM parsers and content items...")
    
    # Load connector association overrides from the main overrides file
    overrides_path = script_dir / "solution_analyzer_overrides.csv"
    connector_assoc_overrides = load_connector_association_overrides(overrides_path)
    if connector_assoc_overrides:
        log_print(f"  Loaded {len(connector_assoc_overrides)} connector association override(s)")
    
    # Associate connectors to ASIM parsers
    # ASIM parsers use 'tables' (semicolon-separated) and 'filter_fields' keys
    # Convert semicolon-separated tables to comma-separated for consistency
    for parser in asim_parser_records:
        tables_str = parser.get('tables', '')
        if tables_str:
            # Convert semicolon-separated to comma-separated
            parser['tables_for_matching'] = tables_str.replace(';', ',')
        else:
            parser['tables_for_matching'] = ''
    
    associate_connectors_to_items(
        asim_parser_records, 
        connectors_data,
        connector_tables_map=connector_tables_map,
        tables_key='tables_for_matching',
        filter_fields_key='filter_fields',
        item_type_name='ASIM parsers',
        name_key='parser_name',
        connector_assoc_overrides=connector_assoc_overrides
    )
    
    # Remove temporary key
    for parser in asim_parser_records:
        parser.pop('tables_for_matching', None)
    
    parsers_with_connectors = sum(1 for p in asim_parser_records if p.get('associated_connectors'))
    log_print(f"  Associated {parsers_with_connectors} ASIM parsers with connectors")
    
    # Generate report of ASIM parsers without connector associations
    unmatched_parsers_report_path = args.output.parent / "asim_parsers_unmatched_report.csv"
    unmatched_parsers = []
    for parser in asim_parser_records:
        if not parser.get('associated_connectors'):
            # Determine reason for no match
            tables_str = parser.get('tables', '')
            filter_fields_str = parser.get('filter_fields', '')
            parser_type = parser.get('parser_type', '')
            sub_parsers = parser.get('sub_parsers', '')
            
            # Determine the reason
            if parser_type == 'union':
                reason = "Union parser (uses sub-parsers, not direct tables)"
            elif parser_type == 'empty':
                reason = "Empty parser (placeholder only)"
            elif not tables_str:
                reason = "No tables detected"
            else:
                # Check if any connector uses the same tables
                parser_tables = {t.strip().lower() for t in tables_str.replace(';', ',').split(',') if t.strip()}
                matching_connectors_for_table = []
                for table in parser_tables:
                    for conn_id, conn_tables in connector_tables_map.items():
                        if table in [t.lower() for t in conn_tables]:
                            matching_connectors_for_table.append((table, conn_id))
                
                if not matching_connectors_for_table:
                    reason = f"No connectors provide tables: {tables_str}"
                else:
                    # There are connectors for the table, but filter mismatch
                    reason = f"Filter mismatch - parser uses: {filter_fields_str or 'no filters'}"
            
            unmatched_parsers.append({
                'parser_name': parser.get('parser_name', ''),
                'parser_type': parser_type,
                'tables': tables_str,
                'filter_fields': filter_fields_str,
                'sub_parsers': sub_parsers,
                'reason': reason,
            })
    
    if unmatched_parsers:
        with unmatched_parsers_report_path.open("w", encoding="utf-8", newline="") as f:
            fieldnames = ['parser_name', 'parser_type', 'tables', 'filter_fields', 'sub_parsers', 'reason']
            writer = csv.DictWriter(f, fieldnames=fieldnames, quoting=csv.QUOTE_ALL)
            writer.writeheader()
            writer.writerows(unmatched_parsers)
        log_print(f"  Wrote {len(unmatched_parsers)} unmatched ASIM parsers to {unmatched_parsers_report_path.name}")
    
    # Write ASIM parsers CSV (now with association data)
    write_asim_parsers_csv(asim_parser_records, asim_parsers_csv_path)
    
    # Associate connectors to standalone/GitHub Only content items
    # Content items use content_table_mappings for tables and 'content_filter_fields' key
    # Build a lookup of content item -> tables from content_table_mappings
    content_item_tables: Dict[str, Set[str]] = {}
    for mapping in content_table_mappings:
        content_name = mapping.get('content_name', '')
        content_source = ''
        # Find source from all_content_items
        for item in all_content_items:
            if item.get('content_name') == content_name:
                content_source = item.get('content_source', '')
                break
        # Only process Standalone and GitHub Only items
        if content_source in ('Standalone', 'GitHub Only'):
            table = mapping.get('table_name', '')
            if content_name and table:
                if content_name not in content_item_tables:
                    content_item_tables[content_name] = set()
                content_item_tables[content_name].add(table)
    
    # Add tables to content items and associate connectors
    standalone_count = 0
    for item in all_content_items:
        source = item.get('content_source', '')
        if source in ('Standalone', 'GitHub Only'):
            # Get tables for this item
            content_name = item.get('content_name', '')
            tables = content_item_tables.get(content_name, set())
            # Temporarily add tables for matching
            item['_tables'] = ','.join(sorted(tables))
            standalone_count += 1
        else:
            item['_tables'] = ''
            # Solution content items don't need association (they have solution_name)
            item['associated_connectors'] = ''
            item['associated_solutions'] = ''
    
    # Associate connectors to standalone/GitHub Only items
    standalone_items_only = [i for i in all_content_items if i.get('content_source') in ('Standalone', 'GitHub Only')]
    associate_connectors_to_items(
        standalone_items_only,
        connectors_data,
        connector_tables_map=connector_tables_map,
        tables_key='_tables',
        filter_fields_key='content_filter_fields',
        item_type_name='standalone content items',
        name_key='content_name',
        connector_assoc_overrides=connector_assoc_overrides
    )
    
    # Clean up temporary keys
    for item in all_content_items:
        item.pop('_tables', None)
    
    items_with_connectors = sum(1 for i in standalone_items_only if i.get('associated_connectors'))
    log_print(f"  Associated {items_with_connectors} standalone/GitHub Only content items with connectors")
    
    # Build solutions data
    solutions_data: List[Dict[str, str]] = []
    for solution_name, info in sorted(all_solutions_info.items()):
        # Build full path to README if it exists
        readme_file = info.get('solution_readme_file', '')
        if readme_file:
            readme_full_path = f"Solutions/{quote(info['solution_folder'])}/{readme_file}"
        else:
            readme_full_path = ""
        
        # Get marketplace status if available
        mp_data = _empty_marketplace_record(True)
        if marketplace_status:
            mp_data = marketplace_status.get(solution_name, _empty_marketplace_record(True))
        
        # Detect solution-level deprecation from description
        sol_description = info.get('solution_description', '')
        sol_is_deprecated = is_solution_deprecated(sol_description)
        sol_deprecation_date = extract_deprecation_date(sol_description) if sol_is_deprecated else ''
        
        solution_row = {
            'solution_name': info['solution_name'],
            'solution_folder': info['solution_folder'],
            'solution_github_url': f"{GITHUB_REPO_URL}/Solutions/{quote(info['solution_folder'])}",
            'solution_publisher_id': info['solution_publisher_id'],
            'solution_offer_id': info['solution_offer_id'],
            'solution_first_publish_date': info['solution_first_publish_date'],
            'solution_last_publish_date': info['solution_last_publish_date'],
            'solution_version': info['solution_version'],
            'solution_support_name': info['solution_support_name'],
            'solution_support_tier': info['solution_support_tier'],
            'solution_support_link': info['solution_support_link'],
            'solution_author_name': info['solution_author_name'],
            'solution_categories': info['solution_categories'],
            'solution_readme_file': readme_full_path,
            'solution_logo_url': info.get('solution_logo_url', ''),
            'solution_description': sol_description,
            'solution_dependencies': info.get('solution_dependencies', ''),
            'has_connectors': 'true' if solution_name not in solutions_without_connectors else 'false',
            'is_deprecated': 'true' if sol_is_deprecated else 'false',
            'deprecation_date': sol_deprecation_date,
            'is_published': mp_data.get('mp_is_published', 'true'),
            'marketplace_url': mp_data.get('mp_url', ''),
        }
        # Add all marketplace fields
        for field in MARKETPLACE_FIELDS:
            solution_row[field] = mp_data.get(field, '')
        solutions_data.append(solution_row)
    
    # Build tables data from tables_reference.csv metadata (tables_reference was loaded early)
    # Collect all unique tables from connector data AND content items
    # Normalize table names to proper case from tables_reference.csv to avoid duplicates
    all_tables: Set[str] = set()
    for row in rows:
        table = row.get('Table', '')
        if table:
            all_tables.add(normalize_table_case(table))
    # Also add tables from content items (includes custom tables written by playbooks)
    for mapping in content_table_mappings:
        table = mapping.get('table_name', '')
        if table:
            all_tables.add(normalize_table_case(table))
    # COLLECTION_METHOD_GUIDANCE.md §9.1+§9.2: also emit a tables.csv row for
    # every table documented in tables_reference.csv, even when no solution /
    # connector / content item references it. The dashboard wants tables.csv to
    # be the authoritative source of `collection_method`, so tables like
    # AKSAudit, AppTraces, FunctionAppLogs, ContainerLogV2,
    # MicrosoftGraphActivityLogs (which carry valid intrinsic metadata but no
    # public solution) must appear so the category / resource_types /
    # source_azure_monitor fallbacks can fire.
    for table in tables_reference:
        if table:
            all_tables.add(table)

    # Safety net: never emit a parser function name as a table. Content mappings
    # were already rewritten above; this also catches any parser token that
    # reached all_tables via the connector mapping rows. Genuine tables
    # (documented or *_CL) are preserved by _is_parser_not_table().
    _phantom_in_tables = {t for t in all_tables if _is_parser_not_table(t)}
    if _phantom_in_tables:
        all_tables -= _phantom_in_tables
        log_print(
            f"  Dropped {len(_phantom_in_tables)} parser name(s) from the table set: "
            f"{', '.join(sorted(_phantom_in_tables))}"
        )
    
    # Apply solution overrides to rows early, before building table_support_tiers
    # This ensures solution-level overrides (like support_tier fixes) affect derived table data
    if overrides:
        rows = apply_overrides_to_data(rows, overrides, 'solution', 'solution_name')
    
    # Build table -> support_tier mapping from solution data
    # For each table, collect all unique support tiers from associated solutions
    table_support_tiers: Dict[str, Set[str]] = {}
    for row in rows:
        table = row.get('Table', '')
        support_tier = row.get('solution_support_tier', '')
        if table and support_tier:
            if table not in table_support_tiers:
                table_support_tiers[table] = set()
            table_support_tiers[table].add(support_tier)
    
    # Build inverted map: table_name -> set of distinct collection methods used by
    # connectors that ingest into this table. Used below to (a) back-propagate a
    # connector's collection method onto a table when the relationship is 1:1,
    # and (b) report conflicts where a table already has an intrinsic
    # collection_method that disagrees with its single feeding connector.
    NON_INFORMATIVE_METHODS = {'', 'unknown', 'unknown (custom log)'}

    def _norm_method(m: str) -> str:
        # Case-insensitive comparison key. Returns lowercased value or '' for None.
        return (m or '').strip().lower()

    table_connector_methods: Dict[str, Set[str]] = defaultdict(set)
    table_connector_ids: Dict[str, Set[str]] = defaultdict(set)
    connector_method_lookup = {c['connector_id']: c.get('collection_method', '') for c in connectors_data}
    # Per-connector published flag (string 'true'/'false'/''). Used to apply the
    # "published connectors trump" rule when a table is fed by connectors with
    # different collection methods.
    connector_published_lookup = {
        c['connector_id']: (c.get('is_published', '') or '').strip().lower() == 'true'
        for c in connectors_data
    }
    # connector_id -> owning solution_name, and solution_name -> support tier.
    # Used by category_primary resolution to place _CL custom-log tables via the
    # publisher of their feeding connector's solution (R3 solution signal).
    connector_solution_lookup = {
        c['connector_id']: (c.get('solution_name', '') or '')
        for c in connectors_data
    }
    solution_tier_lookup = {
        s.get('solution_name', ''): (s.get('solution_support_tier', '') or '')
        for s in solutions_data
    }
    for conn_id, ctables in connector_tables_map.items():
        method = connector_method_lookup.get(conn_id, '')
        if _norm_method(method) in NON_INFORMATIVE_METHODS:
            continue
        for tname in ctables:
            if not tname:
                continue
            table_connector_methods[tname].add(method)
            table_connector_ids[tname].add(conn_id)

    # Conflicts and ambiguities are no longer written to dedicated CSVs;
    # both are surfaced as rows in the main exceptions/issues report.

    # Build tables data with metadata from tables_reference.csv
    tables_data: List[Dict[str, str]] = []
    for table_name in sorted(all_tables):
        ref = tables_reference.get(table_name, {})
        
        # Determine support_tier based on associated solutions
        tiers = table_support_tiers.get(table_name, set())
        if len(tiers) == 0:
            support_tier = ''
        elif len(tiers) == 1:
            support_tier = next(iter(tiers))
        else:
            support_tier = 'Various'
        
        # === Table collection_method resolution ===
        # Priority order (see COLLECTION_METHOD_GUIDANCE.md):
        #   0. ASim* normalized tables are by definition fed by many parsers/
        #      sources, so always 'Various' regardless of any other signal.
        #   1. Hard table-name overrides (CommonSecurityLog, Syslog,
        #      AzureDiagnostics) — publicly verifiable, trump everything else.
        #   2. Intrinsic value from tables_reference.csv (e.g. AMA from VM resource type).
        #   3. Intrinsic XDR override: source_defender_xdr=Yes -> Defender.
        #   4. Inherited from feeding connector when there is exactly one distinct
        #      informative collection method across all connectors that ingest
        #      this table (1:1 method relationship, even if multiple connectors).
        #      Connector evidence wins over the category/resource_types Azure
        #      fallback, so SigninLogs/AuditLogs (fed by the Entra connector)
        #      correctly resolve to 'Native' rather than 'Azure Diagnostics'.
        #   5. Category fallback: 'Azure Resources' in the category set
        #      (treated as a multi-value, not a strict-equality string).
        #   6. resource_types shortcut: any non-empty resource_types implies the
        #      table is delivered through a resource (or Entra) Diagnostic Setting.
        #   7. Last resort: *_CL custom-log tables with no other signal -> Custom.
        # If (2)-(3) is set AND the connector-derived method (4 candidate)
        # disagrees (case-insensitively), a conflict is logged but the intrinsic
        # value wins. Comparisons are case-insensitive to tolerate stray casing
        # in tables_reference.csv (e.g. 'native' vs 'Native').
        if table_name.startswith('ASim'):
            collection_method = 'Various'
            method_source = 'asim_table'
        else:
            collection_method = ref.get('collection_method', '')
            method_source = 'tables_reference' if collection_method else ''
            if not collection_method and ref.get('source_defender_xdr', '').strip().lower() == 'yes':
                collection_method = 'Defender'
                method_source = 'source_defender_xdr'

        connector_methods = table_connector_methods.get(table_name, set())
        # "Published connectors trump" rule: when a table is fed by multiple
        # connectors with different collection methods, restrict the candidate
        # set to methods coming from published connectors only (if any exist).
        # This lets retired/unpublished legacy connectors stop polluting the
        # verdict. The original (full) set is still used for diagnostics.
        feeding_conn_ids = table_connector_ids.get(table_name, set())
        published_methods: Set[str] = set()
        for conn_id in feeding_conn_ids:
            if not connector_published_lookup.get(conn_id, False):
                continue
            m = connector_method_lookup.get(conn_id, '')
            if _norm_method(m) in NON_INFORMATIVE_METHODS:
                continue
            published_methods.add(m)
        published_trumped = False
        if (
            len(connector_methods) > 1
            and published_methods
            and published_methods != connector_methods
        ):
            connector_methods = published_methods
            published_trumped = True
        # A connector's collection_method may itself be multi-valued, encoded as
        # `'A|B'` (the connector ingests via either A or B depending on
        # packaging). For precedence collapse we atomize on `|` so a rule like
        # `{azure function, ccf} -> CCF` can fire when one feeding connector is
        # `'Azure Function'` and another is `'CCF|Azure Function'`.
        atomic_methods: Set[str] = set()
        for m in connector_methods:
            for atom in m.split('|'):
                atom = atom.strip()
                if atom:
                    atomic_methods.add(atom)
        if len(atomic_methods) == 1:
            inferred = next(iter(atomic_methods))
            if not collection_method:
                collection_method = inferred
                method_source = 'connector_published_only' if published_trumped else 'connector'
            elif _norm_method(inferred) != _norm_method(collection_method):
                conn_ids = sorted(table_connector_ids.get(table_name, set()))
                add_issue(
                    issues,
                    solution_name="",
                    solution_folder="",
                    reason="table_method_conflict",
                    details=(
                        f"Table '{table_name}' has intrinsic collection_method "
                        f"'{collection_method}' (source: {method_source}) but its "
                        f"feeding connectors imply '{inferred}'. Feeding connectors: "
                        f"{','.join(conn_ids)}."
                    ),
                )
        elif len(atomic_methods) > 1:
            # Multiple distinct connector methods feed this table. Try precedence
            # rules to collapse them to a single winner (e.g. {AMA, MMA} -> AMA).
            # If collapse succeeds, treat the result like the 1:1 case (back-
            # propagate or log conflict). Otherwise, capture for the ambiguity
            # report so we can see which tables didn't get an inferred method.
            norm_to_orig: Dict[str, str] = {}
            for m in atomic_methods:
                norm_to_orig.setdefault(_norm_method(m), m)
            norm_set = set(norm_to_orig.keys())
            applied_rules: List[str] = []
            changed = True
            while changed and len(norm_set) > 1:
                changed = False
                for src, winner in METHOD_PRECEDENCE_RULES:
                    if src.issubset(norm_set):
                        winner_norm = _norm_method(winner)
                        norm_set = (norm_set - src) | {winner_norm}
                        norm_to_orig[winner_norm] = winner
                        applied_rules.append(f"{{{','.join(sorted(src))}}}->{winner}")
                        changed = True
                        break

            if len(norm_set) == 1:
                inferred = norm_to_orig[next(iter(norm_set))]
                rule_trail = ';'.join(applied_rules)
                if not collection_method:
                    collection_method = inferred
                    method_source = f'connector_precedence({rule_trail})'
                elif _norm_method(inferred) != _norm_method(collection_method):
                    conn_ids = sorted(table_connector_ids.get(table_name, set()))
                    add_issue(
                        issues,
                        solution_name="",
                        solution_folder="",
                        reason="table_method_conflict",
                        details=(
                            f"Table '{table_name}' has intrinsic collection_method "
                            f"'{collection_method}' (source: {method_source}) but its "
                            f"feeding connectors imply '{inferred}' via precedence "
                            f"({rule_trail}). Feeding connectors: {','.join(conn_ids)}."
                        ),
                    )
            else:
                # Genuinely ambiguous after precedence collapse.
                # Only report tables that did NOT receive an intrinsic value:
                # if `collection_method` is already set, the intrinsic wins anyway,
                # so the "ambiguity" is not actually blocking back-propagation.
                # Disagreements between an intrinsic value and connector methods
                # are surfaced as `table_method_conflict` issues instead.
                if collection_method:
                    pass
                else:
                    # Build "method:[connector_id,...]" segments so the cause is visible.
                    method_to_conns: Dict[str, List[str]] = defaultdict(list)
                    for conn_id in sorted(table_connector_ids.get(table_name, set())):
                        m = connector_method_lookup.get(conn_id, '')
                        if _norm_method(m) in NON_INFORMATIVE_METHODS:
                            continue
                        method_to_conns[m].append(conn_id)
                    breakdown = "; ".join(
                        f"{m}:[{','.join(method_to_conns[m])}]"
                        for m in sorted(method_to_conns)
                    )
                    add_issue(
                        issues,
                        solution_name="",
                        solution_folder="",
                        reason="table_method_ambiguity",
                        details=(
                            f"Table '{table_name}' has multiple distinct feeding-connector "
                            f"collection methods that could not be reduced via precedence rules: "
                            f"{','.join(sorted(connector_methods))}. Per-method connectors: {breakdown}"
                        ),
                    )

        # Category fallback (after connector inference, so connector evidence
        # like SigninLogs/AuditLogs -> Native wins). 'Azure Resources' is
        # treated as a set member because tables_reference.csv stores it as a
        # comma-joined multi-value (e.g. 'Audit, Azure Resources, Containers').
        # See COLLECTION_METHOD_GUIDANCE.md §3.
        if not collection_method and 'Azure Resources' in _table_categories(ref):
            collection_method = 'Azure Diagnostics'
            method_source = 'category=Azure Resources'

        # resource_types shortcut: any documented resource_types implies the
        # table is delivered through an Azure (or Entra) Diagnostic Setting.
        # See COLLECTION_METHOD_GUIDANCE.md §4.1. Note that
        # tables_reference.csv uses '-' as a placeholder for "no resource
        # types", so we treat that as empty.
        if not collection_method:
            rt = (ref.get('resource_types') or '').strip()
            if rt and rt != '-':
                collection_method = 'Azure Diagnostics'
                method_source = 'resource_types'

        # source_azure_monitor=Yes last-resort fallback per
        # COLLECTION_METHOD_GUIDANCE.md §9.3: any table documented as an Azure
        # Monitor table without a more specific signal is delivered via
        # Diagnostic Settings. Catches Application Insights tables (AppTraces,
        # AppRequests, AppMetrics, ...), Microsoft Graph activity logs, AAD
        # B2C/Domain Services / Intune tables that are categorized as
        # 'Low value' / 'Microsoft Graph' / 'Entra' / 'Intune' but lack a
        # resource_types entry.
        if not collection_method and ref.get('source_azure_monitor', '').strip().lower() == 'yes':
            collection_method = 'Azure Diagnostics'
            method_source = 'source_azure_monitor'

        # Last-resort fallback per COLLECTION_METHOD_GUIDANCE.md §4.6: any *_CL
        # table the analyzer sees but cannot attribute to a connector or
        # tables_reference row gets the umbrella label 'Custom' (intentionally
        # distinct from CCF). Customer custom-log tables ingested via either
        # Customer CCF or the Log Ingestion API both fall here; the public data
        # does not let us distinguish them.
        if not collection_method and table_name.endswith('_CL'):
            collection_method = 'Custom'
            method_source = 'cl_table_fallback'

        # Tenant-scope diagnostics override: tables whose category is in
        # TENANT_DIAGNOSTICS_CATEGORIES, or whose resource_types are *all*
        # tenant-scope providers, are delivered via Entra/Intune/Graph tenant
        # Diagnostic Settings. This overrides 'Native' inferred from
        # connectors like AzureActiveDirectory whose dataTypes list these
        # tables but which actually configure a tenant diagnostic setting
        # rather than a true first-party native pipeline.
        if collection_method in ('', 'Native'):
            cats = _table_categories(ref)
            matched_cats = cats & TENANT_DIAGNOSTICS_CATEGORIES
            rt_tokens = [
                t.strip().lower()
                for t in (ref.get('resource_types') or '').split(',')
                if t.strip() and t.strip() != '-'
            ]
            all_tenant_rt = bool(rt_tokens) and all(
                tok.startswith(TENANT_DIAGNOSTICS_RESOURCE_PREFIXES)
                for tok in rt_tokens
            )
            if matched_cats:
                collection_method = 'Azure Diagnostics'
                method_source = (
                    f"tenant_diagnostics(category={'|'.join(sorted(matched_cats))})"
                )
            elif all_tenant_rt:
                collection_method = 'Azure Diagnostics'
                method_source = 'tenant_diagnostics(resource_types)'

        # Apply normalization (e.g. lowercase 'native' -> 'Native', legacy
        # 'MMA' -> 'AMA') and collapse parenthesized refinements
        # (e.g. 'Azure Function (TI Upload API)|Azure Function' -> 'Azure Function')
        # at write time. See COLLECTION_METHOD_GUIDANCE.md §4.4 and §4.5.
        collection_method = _collapse_parenthesized_refinement(
            _normalize_collection_method(collection_method)
        )

        # === Table category_primary resolution ===
        # Normalize the raw doc `category` into a single closed-taxonomy value
        # plus provenance and candidates. Uses the resolved collection_method,
        # resource_types, vendor/product, and the feeding connectors' solution
        # publisher tiers. Internal tables are reclassified below, after the
        # internal-table detection pass. See TABLE_CATEGORIZATION_GUIDANCE.md.
        category_primary, category_source, category_candidates = resolve_category_primary(
            table_name,
            ref,
            collection_method,
            table_connector_ids.get(table_name, set()),
            connector_vendor_product,
            connector_solution_lookup,
            solution_tier_lookup,
        )

        tables_data.append({
            'table_name': table_name,
            'description': ref.get('description', ''),
            'category': ref.get('category', ''),
            'category_primary': category_primary,
            'category_source': category_source,
            'category_candidates': category_candidates,
            'support_tier': support_tier,
            'collection_method': collection_method,
            'collection_method_source': method_source,
            # Diagnostic columns: every distinct collection method observed
            # across all feeding connectors (before precedence/published
            # filtering), and the connector ids that feed this table. Useful
            # to audit how `collection_method` was derived.
            'collection_method_candidates': ','.join(
                sorted(table_connector_methods.get(table_name, set()))
            ),
            'feeding_connector_ids': ','.join(
                sorted(table_connector_ids.get(table_name, set()))
            ),
            'resource_types': ref.get('resource_types', ''),
            'source_azure_monitor': ref.get('source_azure_monitor', ''),
            'source_defender_xdr': ref.get('source_defender_xdr', ''),
            'azure_monitor_doc_link': ref.get('azure_monitor_doc_link', ''),
            'defender_xdr_doc_link': ref.get('defender_xdr_doc_link', ''),
            'basic_logs_eligible': ref.get('basic_logs_eligible', ''),
            'supports_transformations': ref.get('supports_transformations', ''),
            'ingestion_api_supported': ref.get('ingestion_api_supported', ''),
            'is_clv1': '',
        })
        # Apply _CL table rules: custom log tables always support Ingestion API,
        # and those with lake-only support also support transformations
        if table_name.endswith('_CL'):
            entry = tables_data[-1]
            entry['ingestion_api_supported'] = 'Yes'
            if entry.get('lake_only_supported') == 'Yes' and not entry.get('supports_transformations'):
                entry['supports_transformations'] = 'Yes'
    
    # Build simplified mapping (key fields only)
    mapping_data: List[Dict[str, str]] = []
    seen_mappings: Set[Tuple[str, str, str]] = set()
    for row in rows:
        key = (row['solution_name'], row.get('connector_id', ''), row.get('Table', ''))
        if key not in seen_mappings:
            seen_mappings.add(key)
            mapping_data.append({
                'solution_name': row['solution_name'],
                'connector_id': row.get('connector_id', ''),
                'table_name': row.get('Table', ''),
            })

    # Apply overrides to all data sets
    if overrides:
        # Apply table overrides (key field is 'Table' in rows, 'table_name' in tables_data)
        rows = apply_overrides_to_data(rows, overrides, 'table', 'Table')
        tables_data = apply_overrides_to_data(tables_data, overrides, 'table', 'table_name')
        mapping_data = apply_overrides_to_data(mapping_data, overrides, 'table', 'table_name')
        
        # Apply connector overrides
        connectors_data = apply_overrides_to_data(connectors_data, overrides, 'connector', 'connector_id')
        rows = apply_overrides_to_data(rows, overrides, 'connector', 'connector_id')
        
        # Apply solution overrides (rows already had solution overrides applied earlier for table_support_tiers)
        solutions_data = apply_overrides_to_data(solutions_data, overrides, 'solution', 'solution_name')
        # Also apply solution overrides to connectors, content items, and content table mappings
        # This ensures is_published overrides are consistently applied across all data sets
        connectors_data = apply_overrides_to_data(connectors_data, overrides, 'solution', 'solution_name')
        all_content_items = apply_overrides_to_data(all_content_items, overrides, 'solution', 'solution_name')
        content_table_mappings = apply_overrides_to_data(content_table_mappings, overrides, 'solution', 'solution_name')

        # Re-assert the definition-authoritative unpublished flag. The
        # solution-level is_published overrides applied just above (and to
        # `rows` earlier, before table_support_tiers) are keyed by
        # solution_name and would otherwise re-publish folder-only connectors
        # that are absent from their solution's definition file. The
        # definition-authoritative rule wins, so force those back to
        # is_published=false here, after all overrides have been applied.
        for connector in connectors_data:
            if connector.get('connector_id', '') in unpublished_folder_only_ids:
                connector['is_published'] = 'false'
        for row in rows:
            key = (row.get('solution_folder', ''), row.get('connector_id', ''))
            if key in folder_only_sol_conn:
                row['is_published'] = 'false'

        log_print(f"Applied overrides to data")

    # Identify internal use tables: custom tables (_CL) written by playbooks AND used by non-playbook content
    # These are solution-specific data storage tables (e.g., summarization tables for DNS/Network/Web Essentials)
    # Standard Sentinel tables (SecurityAlert, SecurityIncident, etc.) are NOT internal even if solutions write to them
    table_playbook_writers: Dict[str, Set[str]] = defaultdict(set)  # table -> solutions with playbooks that write
    table_nonplaybook_readers: Dict[str, Set[str]] = defaultdict(set)  # table -> solutions with non-playbook content that reads
    for mapping in content_table_mappings:
        table = mapping.get('table_name', '')
        solution = mapping.get('solution_name', '')
        content_type = mapping.get('content_type', '')
        usage = mapping.get('table_usage', 'read')
        if table and solution:
            # Track playbooks that write
            if content_type == 'playbook' and usage in ('write', 'read/write'):
                table_playbook_writers[table].add(solution)
            # Track non-playbook content that reads (analytics, hunting, workbooks)
            if content_type != 'playbook' and usage in ('read', 'read/write'):
                table_nonplaybook_readers[table].add(solution)
    
    internal_tables: Set[str] = set()
    for table in table_playbook_writers:
        # Only custom tables (_CL suffix) can be internal - these are created by solutions
        # Standard Sentinel tables (SecurityAlert, SecurityIncident, IdentityInfo, etc.) are not internal
        if not table.endswith('_CL'):
            continue
        writing_solutions = table_playbook_writers[table]
        reading_solutions = table_nonplaybook_readers.get(table, set())
        # If any solution both writes (via playbook) and reads (via non-playbook content), it's internal
        if writing_solutions & reading_solutions:
            internal_tables.add(table)
    
    # Update tables_data category to "Internal" for internal tables
    if internal_tables:
        for table_entry in tables_data:
            if table_entry['table_name'] in internal_tables:
                table_entry['category'] = 'Internal'
                # Internal wins over the source-type taxonomy: these are
                # solution-private storage tables, not an ingestion source.
                table_entry['category_primary'] = 'Internal'
                table_entry['category_source'] = 'internal_table'
                existing = [
                    c for c in (table_entry.get('category_candidates', '') or '').split(',')
                    if c and c != 'Internal'
                ]
                table_entry['category_candidates'] = ','.join(['Internal', *existing])
        log_print(f"Identified {len(internal_tables)} internal use tables (custom tables written by playbooks AND used by non-playbook content)")

    # =========================================================================
    # Build solution dependencies (explicit + ASIM-based)
    # =========================================================================
    log_print("\nBuilding solution dependencies...")

    # Build publisherId.offerId -> solution_name lookup
    dep_id_to_solution: Dict[str, str] = {}
    for sol_name, info in all_solutions_info.items():
        publisher_id = info.get('solution_publisher_id', '')
        offer_id = info.get('solution_offer_id', '')
        if publisher_id and offer_id:
            dep_id = f"{publisher_id}.{offer_id}"
            dep_id_to_solution[dep_id] = sol_name

    # Build ASIM schema -> set of (solution_name, connector_id) from parser records
    # Source-level parsers have associated_connectors and associated_solutions
    asim_schema_to_solutions: Dict[str, Set[str]] = defaultdict(set)
    asim_schema_to_connectors: Dict[str, Dict[str, str]] = defaultdict(dict)  # schema -> {connector_id: solution_name}
    for parser in asim_parser_records:
        schema = parser.get('schema', '')
        if not schema:
            continue
        associated_solutions_str = parser.get('associated_solutions', '')
        associated_connectors_str = parser.get('associated_connectors', '')
        if not associated_solutions_str:
            continue
        sol_list = [s.strip() for s in associated_solutions_str.split(',') if s.strip()]
        conn_list = [c.strip() for c in associated_connectors_str.split(',') if c.strip()] if associated_connectors_str else []
        for sol in sol_list:
            asim_schema_to_solutions[schema].add(sol)
        # Map connectors to their solutions
        for i, conn in enumerate(conn_list):
            # Pair connector with solution (zip if same count, else use first solution)
            sol = sol_list[i] if i < len(sol_list) else sol_list[-1] if sol_list else ''
            if sol:
                asim_schema_to_connectors[schema][conn] = sol

    # Build ASIM parser name -> schema lookup (all name variants)
    asim_name_to_schema: Dict[str, str] = {}
    for parser in asim_parser_records:
        schema = parser.get('schema', '')
        if not schema:
            continue
        parser_name = parser.get('parser_name', '')
        equiv_builtin = parser.get('equivalent_builtin', '')
        if parser_name:
            asim_name_to_schema[parser_name.lower()] = schema
        if equiv_builtin:
            asim_name_to_schema[equiv_builtin.lower()] = schema

    # Build solution -> set of ASIM schemas used (from content table mappings)
    solution_asim_schemas: Dict[str, Set[str]] = defaultdict(set)
    for mapping in content_table_mappings:
        solution_name = mapping.get('solution_name', '')
        table_name = mapping.get('table_name', '')
        if not solution_name or not table_name:
            continue
        # Check if this table is an ASIM parser reference
        lowered = table_name.lower()
        if lowered.startswith('_im_') or lowered.startswith('_asim_') or lowered.startswith('im') or lowered.startswith('asim'):
            # Try direct lookup
            schema = asim_name_to_schema.get(lowered)
            if not schema:
                # Try extracting schema from name pattern
                if lowered.startswith('_im_'):
                    candidate = table_name[4:]
                elif lowered.startswith('_asim_'):
                    candidate = table_name[6:]
                elif lowered.startswith('im'):
                    candidate = table_name[2:]
                elif lowered.startswith('asim'):
                    candidate = table_name[4:]
                else:
                    candidate = ''
                # Check if candidate matches a known schema
                if candidate and candidate in asim_schema_to_solutions:
                    schema = candidate
            if schema:
                solution_asim_schemas[solution_name].add(schema)

    # Generate solution dependency records
    solution_dependencies_data: List[Dict[str, str]] = []

    for sol_name, info in sorted(all_solutions_info.items()):
        # 1. Explicit dependencies from dependentDomainSolutionIds
        deps_str = info.get('solution_dependencies', '')
        if deps_str:
            for dep_id in deps_str.split(';'):
                dep_id = dep_id.strip()
                if not dep_id:
                    continue
                dep_sol = dep_id_to_solution.get(dep_id, '')
                solution_dependencies_data.append({
                    'solution_name': sol_name,
                    'dependency_solution_name': dep_sol,
                    'dependency_solution_id': dep_id,
                    'dependency_type': 'explicit',
                    'asim_schema': '',
                })

        # 2. ASIM-based dependencies
        schemas = solution_asim_schemas.get(sol_name, set())
        for schema in sorted(schemas):
            dep_solutions = asim_schema_to_solutions.get(schema, set())
            for dep_sol in sorted(dep_solutions):
                if dep_sol == sol_name:
                    continue  # Don't depend on yourself
                solution_dependencies_data.append({
                    'solution_name': sol_name,
                    'dependency_solution_name': dep_sol,
                    'dependency_solution_id': '',
                    'dependency_type': 'ASIM',
                    'asim_schema': schema,
                })

    # Count stats
    explicit_deps = sum(1 for d in solution_dependencies_data if d['dependency_type'] == 'explicit')
    asim_deps = sum(1 for d in solution_dependencies_data if d['dependency_type'] == 'ASIM')
    solutions_with_deps = len(set(d['solution_name'] for d in solution_dependencies_data))
    log_print(f"  Found {len(solution_dependencies_data)} dependency records ({explicit_deps} explicit, {asim_deps} ASIM) across {solutions_with_deps} solutions")

    # Load la_table_schemas.csv (from Azure Monitor/XDR documentation)
    la_schemas_path = args.la_table_schemas_csv.resolve()
    la_schema_count = 0
    if la_schemas_path.exists():
        try:
            with la_schemas_path.open("r", encoding="utf-8-sig") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    la_table_name = row.get("table_name", "")
                    la_doc_url = f"https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/{la_table_name.lower()}" if la_table_name else ""
                    table_schemas_data.append({
                        "table_name": la_table_name,
                        "column_name": row.get("column_name", ""),
                        "column_type": row.get("column_type", ""),
                        "description": row.get("description", ""),
                        "source": "Azure Monitor docs",
                        "source_url": la_doc_url,
                        "stream_name": "",
                        "connector_id": "",
                        "solution_name": "",
                        "dcr_file": "",
                        "transform_kql": "",
                    })
                    la_schema_count += 1
            log_print(f"  Loaded {la_schema_count} column schemas from {safe_relative(la_schemas_path, repo_root)}")
        except Exception as e:
            log_print(f"  Warning: Could not load la_table_schemas.csv: {e}")
    else:
        log_print(f"  Note: {safe_relative(la_schemas_path, repo_root)} not found - run collect_table_info.py to generate it")

    # Load schemas from ARM table definition files in connector directories
    # These have richer metadata (descriptions) and are preferred over CustomTables
    arm_table_count = 0
    arm_table_tables = 0
    existing_tables_before_arm = set(row['table_name'] for row in table_schemas_data)
    arm_schemas = extract_schema_from_arm_table_files(solutions_dir)
    for table_name, columns in arm_schemas.items():
        if table_name in existing_tables_before_arm:
            continue
        arm_table_tables += 1
        for col in columns:
            source_dir = col.get('source_dir', '')
            source_file = col.get('source_file', '')
            source_url = f"{GITHUB_REPO_URL}/Solutions/{quote(source_dir)}/{quote(source_file)}" if source_dir and source_file else ""
            table_schemas_data.append({
                "table_name": table_name,
                "column_name": col["column_name"],
                "column_type": col["column_type"],
                "description": col.get("description", ""),
                "source": "Connector definition",
                "source_url": source_url,
                "stream_name": "",
                "connector_id": "",
                "solution_name": "",
                "dcr_file": "",
                "transform_kql": "",
            })
            arm_table_count += 1
    arm_skipped = len(set(arm_schemas.keys()) & existing_tables_before_arm)
    log_print(f"  Loaded {arm_table_count} column schemas across {arm_table_tables} new tables from connector ARM table definitions (skipped {arm_skipped} already-covered tables)")

    # Load schemas from CustomTables directory (only for tables not already covered)
    custom_tables_dir = args.custom_tables_dir.resolve()
    custom_tables_count = 0
    if custom_tables_dir.is_dir():
        existing_tables = set(row['table_name'] for row in table_schemas_data)
        custom_schemas = extract_schema_from_custom_tables_dir(custom_tables_dir)
        ct_skipped_non_cl = 0
        for table_name, columns in custom_schemas.items():
            if table_name in existing_tables:
                continue
            # Only discover _CL (custom log) tables from KQL validation;
            # non-CL tables should already be in the Azure Monitor table reference
            if not table_name.endswith("_CL"):
                ct_skipped_non_cl += 1
                continue
            for col in columns:
                ct_source_file = col.get('source_file', '')
                ct_source_url = f"{GITHUB_REPO_URL}/.script/tests/KqlvalidationsTests/CustomTables/{quote(ct_source_file)}" if ct_source_file else ""
                table_schemas_data.append({
                    "table_name": table_name,
                    "column_name": col["column_name"],
                    "column_type": col["column_type"],
                    "description": "",
                    "source": "KQL validation",
                    "source_url": ct_source_url,
                    "stream_name": "",
                    "connector_id": "",
                    "solution_name": "",
                    "dcr_file": "",
                    "transform_kql": "",
                })
                custom_tables_count += 1
        ct_tables = len(custom_schemas) - len(existing_tables & set(custom_schemas.keys())) - ct_skipped_non_cl
        log_print(f"  Loaded {custom_tables_count} column schemas across {ct_tables} new tables from {safe_relative(custom_tables_dir, repo_root)} (skipped {len(existing_tables & set(custom_schemas.keys()))} already-covered tables, {ct_skipped_non_cl} non-CL tables)")
    else:
        log_print(f"  Note: {safe_relative(custom_tables_dir, repo_root)} not found")

    # Table schemas stats
    dcr_rows = sum(1 for row in table_schemas_data if row.get('source') == 'DCR')
    doc_rows = sum(1 for row in table_schemas_data if row.get('source') == 'Azure Monitor docs')
    arm_rows = sum(1 for row in table_schemas_data if row.get('source') == 'Connector definition')
    ct_rows = sum(1 for row in table_schemas_data if row.get('source') == 'KQL validation')
    unique_schema_tables = len(set(row['table_name'] for row in table_schemas_data)) if table_schemas_data else 0
    unique_schema_connectors = len(set(row['connector_id'] for row in table_schemas_data if row['connector_id'])) if table_schemas_data else 0
    log_print(f"  Total {len(table_schemas_data)} schema columns across {unique_schema_tables} tables ({dcr_rows} from DCR, {doc_rows} from docs, {arm_rows} from connector defs, {ct_rows} from KQL validation)")

    # ===================== INGESTION API DETECTION =====================
    # Determine whether each API-based connector uses Log Ingestion API or HTTP Data Collector API
    # This runs after table schemas are fully loaded so the column suffix heuristic has complete data
    log_print("\nDetecting ingestion API for API-based connectors...")
    
    # Build table_schemas_lookup: lowercase table_name -> list of schema rows
    table_schemas_lookup: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for schema_row in table_schemas_data:
        table_schemas_lookup[schema_row["table_name"].lower()].append(schema_row)
    
    ingestion_api_counts: Dict[str, int] = defaultdict(int)
    promoted_count = 0
    for connector in connectors_data:
        collection_method_field = connector.get('collection_method', '')
        collection_methods = collection_method_field.split('|') if collection_method_field else []
        primary_method = collection_methods[0] if collection_methods else ''
        
        connector_id = connector.get('connector_id', '')
        json_content, _ = connector_json_content.get(connector_id, ("", ""))
        
        # Get solution directory for Python code scanning
        solution_folder = connector.get('solution_folder', '') or connector_info_map.get(connector_id, {}).get('solution_folder', '')
        solution_dir_path = solutions_dir / solution_folder if solution_folder else None
        
        # Get tables for this connector
        connector_tables = connector_tables_map.get(connector_id, [])

        # Skip if TI Upload Method is present (ingestion_api already set)
        if TI_UPLOAD_METHOD in collection_methods:
            api_field = connector.get('ingestion_api', '')
            apis = api_field.split('|') if api_field else []
            for api in apis:
                if api:
                    ingestion_api_counts[api] += 1
            continue

        ingestion_api, api_reason = determine_ingestion_api(
            collection_method=primary_method,  # Pass primary method
            connector_id=connector_id,
            json_content=json_content,
            solution_dir=solution_dir_path,
            connector_tables=connector_tables,
            table_schemas_lookup=table_schemas_lookup,
        )
        
        # Append to existing API list if detected and not already present
        if ingestion_api:
            existing_apis = connector.get('ingestion_api', '').split('|') if connector.get('ingestion_api') else []
            existing_api_reasons = connector.get('ingestion_api_reason', '').split('|') if connector.get('ingestion_api_reason') else []
            
            if ingestion_api not in existing_apis:
                existing_apis.append(ingestion_api)
                existing_api_reasons.append(api_reason)
                
                # Re-join with precedence
                connector['ingestion_api'], connector['ingestion_api_reason'] = _join_multi(
                    existing_apis, existing_api_reasons, INGESTION_API_PRECEDENCE
                )
        
        # Promote Unknown (Custom Log) to REST Pull API if ingestion API was detected from JSON patterns
        # The presence of sharedKeys/WorkspaceId/PrimaryKey in the connector definition proves
        # the connector uses an API-based approach, so it should be classified as REST Pull API
        if primary_method == "Unknown (Custom Log)" and ingestion_api and "Connector definition" in api_reason:
            # Update all methods in the list
            updated_methods = [
                "REST Pull API" if m == "Unknown (Custom Log)" else m
                for m in collection_methods
            ]
            updated_reasons = connector.get('collection_method_reason', '').split('|')
            if updated_reasons and updated_reasons[0]:
                updated_reasons[0] = f"Promoted from Unknown (Custom Log): {api_reason}"
            
            connector['collection_method'], connector['collection_method_reason'] = _join_multi(
                updated_methods, updated_reasons, COLLECTION_METHOD_PRECEDENCE
            )
            promoted_count += 1
        
        # Count APIs
        api_field = connector.get('ingestion_api', '')
        apis = api_field.split('|') if api_field else []
        for api in apis:
            if api:
                ingestion_api_counts[api] += 1
    
    # Apply overrides after ingestion API detection (e.g., to fix dead code false positives)
    if overrides:
        connectors_data = apply_overrides_to_data(connectors_data, overrides, 'connector', 'connector_id')
    
    if promoted_count:
        log_print(f"  Promoted {promoted_count} Unknown (Custom Log) connectors to REST Pull API based on ingestion API detection")
    
    # Recount after overrides (split multi-values)
    ingestion_api_counts = defaultdict(int)
    for connector in connectors_data:
        api_field = connector.get('ingestion_api', '')
        apis = api_field.split('|') if api_field else []
        for api in apis:
            if api:
                ingestion_api_counts[api] += 1
    
    # Log summary
    total_api_connectors = sum(ingestion_api_counts.values())
    if total_api_connectors:
        log_print(f"  Detected ingestion API for {total_api_connectors} connectors:")
        for api_name, count in sorted(ingestion_api_counts.items(), key=lambda x: -x[1]):
            log_print(f"    {api_name}: {count}")
    
    # ===================== PER-TABLE ATTRIBUTION CSV =====================
    # Emit connector_table_ingestion.csv for multi-method/API connectors with per-table attribution
    connector_table_ingestion_path = args.connectors_csv.parent / "connector_table_ingestion.csv"
    attribution_rows: List[Dict[str, str]] = []
    
    for connector in connectors_data:
        cid = connector.get('connector_id', '')
        methods = connector.get('collection_method', '').split('|')
        apis = connector.get('ingestion_api', '').split('|') if connector.get('ingestion_api') else []
        
        # Only emit for multi-method or multi-API connectors with attribution data
        if (len(methods) <= 1 and len(apis) <= 1) or cid not in per_connector_table_attribution:
            continue
        
        solution_name = connector.get('solution_name', '')
        table_attribution = per_connector_table_attribution[cid]
        
        for table_name, (method, api, reason) in sorted(table_attribution.items()):
            attribution_rows.append({
                'Solution': solution_name,
                'ConnectorId': cid,
                'Table': table_name,
                'collection_method': method,
                'ingestion_api': api,
                'reason': reason,
            })
    
    if attribution_rows:
        with connector_table_ingestion_path.open("w", encoding="utf-8", newline="") as f:
            fieldnames = ['Solution', 'ConnectorId', 'Table', 'collection_method', 'ingestion_api', 'reason']
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(attribution_rows)
        log_print(f"  Wrote {len(attribution_rows)} per-table attribution records to {safe_relative(connector_table_ingestion_path, repo_root)}")
    else:
        log_print("  No multi-method connectors with per-table attribution found")

    # ===================== CUSTOM LOG V1 (CLv1) DETECTION =====================
    # Detect tables using HTTP Data Collector API type suffixes (_s, _d, _b, _t, _g)
    # These tables use the legacy Custom Log V1 schema format
    log_print("\nDetecting Custom Log V1 (CLv1) tables...")
    clv1_table_count = 0
    clv1_tables_set: Set[str] = set()
    for table_entry in tables_data:
        table_name = table_entry['table_name']
        schema_rows = table_schemas_lookup.get(table_name.lower(), [])
        if not schema_rows:
            continue
        # Count non-standard columns with type suffixes
        total_cols = 0
        suffixed_cols = 0
        for row in schema_rows:
            col_name = row.get("column_name", "")
            if col_name and col_name not in ("TimeGenerated", "TenantId", "Type", "MG", "ManagementGroupName",
                                              "SourceSystem", "_ResourceId", "_SubscriptionId"):
                total_cols += 1
                for suffix in HTTP_COLLECTOR_COLUMN_SUFFIXES:
                    if col_name.endswith(suffix) and len(col_name) > len(suffix):
                        suffixed_cols += 1
                        break
        if total_cols > 0 and (suffixed_cols / total_cols) > 0.4:
            table_entry['is_clv1'] = 'true'
            clv1_tables_set.add(table_name)
            clv1_table_count += 1

    # Additional CLv1 rule: any _CL table from a connector using HTTP Data Collector API
    # Build reverse map: table_name -> set of connector_ids
    table_to_connectors: Dict[str, Set[str]] = defaultdict(set)
    for cid, tbl_list in connector_tables_map.items():
        for tbl in tbl_list:
            table_to_connectors[tbl].add(cid)

    # Build connector lookup for collection_method and ingestion_api
    connector_lookup: Dict[str, Dict[str, str]] = {}
    for connector in connectors_data:
        cid = connector.get('connector_id', '')
        if cid:
            connector_lookup[cid] = connector

    clv1_from_connector_count = 0
    clv1_skipped_has_schema = 0
    for table_entry in tables_data:
        table_name = table_entry['table_name']
        if table_name in clv1_tables_set:
            continue  # Already marked by suffix detection
        if not table_name.endswith('_CL'):
            continue
        # If schema data exists and shows no type suffixes, trust the schema
        # This prevents false positives for tables that have both a legacy connector
        # and a modern connector (e.g., CrowdStrike with both Azure Function and CCF)
        schema_rows = table_schemas_lookup.get(table_name.lower(), [])
        if schema_rows:
            has_any_suffix = False
            for row in schema_rows:
                col_name = row.get("column_name", "")
                if col_name and col_name not in ("TimeGenerated", "TenantId", "Type", "MG", "ManagementGroupName",
                                                  "SourceSystem", "_ResourceId", "_SubscriptionId"):
                    for suffix in HTTP_COLLECTOR_COLUMN_SUFFIXES:
                        if col_name.endswith(suffix) and len(col_name) > len(suffix):
                            has_any_suffix = True
                            break
                    if has_any_suffix:
                        break
            if not has_any_suffix:
                clv1_skipped_has_schema += 1
                continue  # Schema exists with no suffix columns - not CLv1
        # Check if any connector for this table uses HTTP Data Collector API
        for cid in table_to_connectors.get(table_name, set()):
            conn = connector_lookup.get(cid, {})
            api = conn.get('ingestion_api', '')
            if api == 'HTTP Data Collector API':
                table_entry['is_clv1'] = 'true'
                clv1_tables_set.add(table_name)
                clv1_from_connector_count += 1
                break

    if clv1_from_connector_count:
        log_print(f"  Additionally marked {clv1_from_connector_count} _CL tables as CLv1 based on HTTP Data Collector connector")
    if clv1_skipped_has_schema:
        log_print(f"  Skipped {clv1_skipped_has_schema} _CL tables with schema showing no type suffixes (connector-based rule)")
    clv1_table_count += clv1_from_connector_count

    # Mark connectors that use CLv1 tables
    clv1_connector_count = 0
    for connector in connectors_data:
        connector_id = connector.get('connector_id', '')
        connector_tables = connector_tables_map.get(connector_id, [])
        if any(t in clv1_tables_set for t in connector_tables):
            connector['is_clv1'] = 'true'
            clv1_connector_count += 1

    log_print(f"  Found {clv1_table_count} CLv1 tables and {clv1_connector_count} connectors using CLv1 tables")

    # Enrich connectors with Microsoft Learn deep-links from the
    # `data-connectors-reference` page (cached; refetch with
    # --force-refresh=learn_docs).
    learn_anchors = fetch_learn_docs_anchors(
        cache_dir,
        force_refresh=("learn_docs" in _force_refresh_types),
    )
    learn_lookup = build_learn_anchor_lookup(learn_anchors) if learn_anchors else {}
    learn_matched = 0
    for connector in connectors_data:
        title = connector.get('connector_title', '')
        url = resolve_learn_doc_url(title, learn_lookup) if learn_lookup else ''
        connector['learn_doc_url'] = url
        if url:
            learn_matched += 1
    if learn_anchors:
        log_print(
            f"  Matched {learn_matched} of {len(connectors_data)} connectors "
            f"to Microsoft Learn anchors"
        )

    # Write main CSV (without collection_method to match master branch format)
    fieldnames = [
        "Table",
        "solution_name",
        "solution_folder",
        "solution_github_url",
        "solution_publisher_id",
        "solution_offer_id",
        "solution_first_publish_date",
        "solution_last_publish_date",
        "solution_version",
        "solution_support_name",
        "solution_support_tier",
        "solution_support_link",
        "solution_author_name",
        "solution_categories",
        "connector_id",
        "connector_publisher",
        "connector_title",
        "connector_description",
        "connector_instruction_steps",
        "connector_permissions",
        "connector_id_generated",
        "connector_files",
        "is_unique",
        "is_published",
    ]
    
    if args.show_detection_methods:
        fieldnames.append("table_detection_methods")

    with output_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(rows)
    
    # Write connectors.csv
    connectors_fieldnames = [
        'connector_id',
        'connector_publisher',
        'connector_title',
        'connector_description',
        'connector_instruction_steps',
        'connector_permissions',
        'connector_id_generated',
        'connector_files',
        'connector_readme_file',
        'collection_method',
        'collection_method_reason',
        'event_vendor',
        'event_product',
        'event_vendor_product_by_table',
        'filter_fields',
        'not_in_solution_json',
        'solution_name',
        'is_deprecated',
        'deprecation_date',
        'is_published',
        'dcr_definition_files',
        'ccf_config_file',
        'ccf_capabilities',
        'ingestion_api',
        'ingestion_api_reason',
        'is_clv1',
        'learn_doc_url',
    ]
    connectors_path = args.connectors_csv.resolve()
    with connectors_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=connectors_fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(connectors_data)
    
    # Write solutions.csv
    solutions_fieldnames = [
        'solution_name',
        'solution_folder',
        'solution_github_url',
        'solution_publisher_id',
        'solution_offer_id',
        'solution_first_publish_date',
        'solution_last_publish_date',
        'solution_version',
        'solution_support_name',
        'solution_support_tier',
        'solution_support_link',
        'solution_author_name',
        'solution_categories',
        'solution_readme_file',
        'solution_logo_url',
        'solution_description',
        'solution_dependencies',
        'has_connectors',
        'is_deprecated',
        'deprecation_date',
        'is_published',
        'marketplace_url',
    ] + MARKETPLACE_FIELDS
    solutions_path = args.solutions_csv.resolve()
    with solutions_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=solutions_fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(solutions_data)
    
    # Write solution_dependencies.csv
    solution_deps_fieldnames = [
        'solution_name',
        'dependency_solution_name',
        'dependency_solution_id',
        'dependency_type',
        'asim_schema',
    ]
    solution_deps_path = args.solution_dependencies_csv.resolve()
    with solution_deps_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=solution_deps_fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(solution_dependencies_data)
    
    # Write table_schemas.csv
    table_schemas_fieldnames = [
        'table_name',
        'column_name',
        'column_type',
        'description',
        'source',
        'source_url',
        'stream_name',
        'connector_id',
        'solution_name',
        'dcr_file',
        'transform_kql',
    ]
    table_schemas_path = args.table_schemas_csv.resolve()
    with table_schemas_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=table_schemas_fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(table_schemas_data)
    
    # Write tables.csv
    tables_fieldnames = [
        'table_name',
        'description',
        'category',
        'category_primary',
        'category_source',
        'category_candidates',
        'support_tier',
        'collection_method',
        'collection_method_source',
        'collection_method_candidates',
        'feeding_connector_ids',
        'resource_types',
        'source_azure_monitor',
        'source_defender_xdr',
        'azure_monitor_doc_link',
        'defender_xdr_doc_link',
        'basic_logs_eligible',
        'supports_transformations',
        'ingestion_api_supported',
        'is_clv1',
    ]
    tables_path = args.tables_csv.resolve()
    with tables_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=tables_fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(tables_data)
    
    # Write simplified mapping CSV
    mapping_fieldnames = ['solution_name', 'connector_id', 'table_name']
    mapping_path = args.mapping_csv.resolve()
    with mapping_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=mapping_fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(mapping_data)
    
    # Write content items CSV
    content_items_path = args.content_items_csv.resolve()
    with content_items_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=CONTENT_ITEMS_FIELDNAMES, quoting=csv.QUOTE_ALL, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(all_content_items)

    content_dependencies_fieldnames = [
        'solution_name',
        'solution_folder',
        'solution_github_url',
        'content_type',
        'content_id',
        'content_name',
        'content_file',
        'dependency_type',
        'dependency_id',
        'dependency_parent',
        'dependency_data_types',
        'dependency_evidence',
        'dependency_required',
        'source_location',
        'is_published',
    ]
    content_dependency_rows: List[Dict[str, Any]] = []
    for item in all_content_items:
        for dependency in item.get("_content_dependencies") or []:
            content_dependency_rows.append({
                "solution_name": item.get("solution_name", ""),
                "solution_folder": item.get("solution_folder", ""),
                "solution_github_url": item.get("solution_github_url", ""),
                "content_type": item.get("content_type", ""),
                "content_id": item.get("content_id", ""),
                "content_name": item.get("content_name", ""),
                "content_file": item.get("content_file", ""),
                "dependency_type": dependency.get("dependency_type", ""),
                "dependency_id": dependency.get("dependency_id", ""),
                "dependency_parent": dependency.get("dependency_parent", ""),
                "dependency_data_types": dependency.get("dependency_data_types", ""),
                "dependency_evidence": dependency.get("dependency_evidence", ""),
                "dependency_required": dependency.get("dependency_required", ""),
                "source_location": dependency.get("source_location", ""),
                "is_published": item.get("is_published", ""),
            })
    content_dependencies_path = args.content_dependencies_csv.resolve()
    with content_dependencies_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(
            csvfile,
            fieldnames=content_dependencies_fieldnames,
            quoting=csv.QUOTE_ALL,
        )
        writer.writeheader()
        writer.writerows(content_dependency_rows)

    # Write content-to-tables mapping CSV
    content_tables_path = args.content_tables_mapping_csv.resolve()
    with content_tables_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=CONTENT_TABLES_MAPPING_FIELDNAMES, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(content_table_mappings)

    log_print("Analyzing input fields for parser and content table rows...")
    analyze_artifact_fields(
        all_parser_records + asim_parser_records, all_content_items, table_schemas_data,
        {alias: _expand_parser_to_real_tables(alias) for alias in _phantom_parser_tables},
    )
    write_fields(parsers_csv_path, all_parser_records)
    write_fields(asim_parsers_csv_path, asim_parser_records)
    write_fields(content_items_path, all_content_items)

    # Write playbook (Logic App) connectors CSV. One row per
    # (playbook, api_name, api_kind) -- multiple connection instances of the
    # same connector type within a playbook are aggregated into connection_count.
    playbook_connectors_fieldnames = [
        'solution_name',
        'solution_folder',
        'solution_github_url',
        'playbook_name',
        'playbook_file',
        'api_name',
        'api_kind',
        'is_custom',
        'is_sentinel',
        'connection_count',
        'connection_kinds',
        'connection_names',
        'action_count',
        'parameters',
    ]
    playbook_connectors_rows: List[Dict[str, Any]] = []
    for ci in all_content_items:
        if ci.get('content_type') != 'playbook':
            continue
        connectors = ci.get('_logic_app_connectors') or []
        if not connectors:
            continue
        # Re-aggregate per-playbook by normalized (api_name, api_kind) to defend
        # against cached entries that predate the managedApi lowercase fix in
        # add_entry(): if a playbook has both `Azuresentinel` and `azuresentinel`
        # rows in cache, merge them here so the CSV is consistent.
        merged: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for c in connectors:
            api_kind = c.get('api_kind', '') or 'other'
            api_name = (c.get('api_name', '') or '').strip()
            if not api_name:
                continue
            if api_kind == 'managedApi':
                api_name = api_name.lower()
            key = (api_name.lower(), api_kind)
            agg = merged.get(key)
            if agg is None:
                agg = {
                    'api_name': api_name,
                    'api_kind': api_kind,
                    'is_custom': api_kind == 'customApi',
                    'is_sentinel': api_name.lower() == 'azuresentinel',
                    'connection_count': 0,
                    'connection_kinds': [],
                    'connection_names': [],
                    'action_count': 0,
                    'parameters': [],
                }
                merged[key] = agg
            agg['connection_count'] += int(c.get('connection_count', 0) or 0)
            agg['action_count'] += int(c.get('action_count', 0) or 0)
            for k in (c.get('connection_kinds') or []):
                if k and k not in agg['connection_kinds']:
                    agg['connection_kinds'].append(k)
            for n in (c.get('connection_names') or []):
                if n and n not in agg['connection_names']:
                    agg['connection_names'].append(n)
            for p in (c.get('parameters') or []):
                if isinstance(p, dict):
                    agg['parameters'].append(p)
        for c in merged.values():
            playbook_connectors_rows.append({
                'solution_name': ci.get('solution_name', ''),
                'solution_folder': ci.get('solution_folder', ''),
                'solution_github_url': ci.get('solution_github_url', ''),
                'playbook_name': ci.get('content_name', ''),
                'playbook_file': ci.get('content_file', ''),
                'api_name': c['api_name'],
                'api_kind': c['api_kind'],
                'is_custom': 'true' if c['is_custom'] else 'false',
                'is_sentinel': 'true' if c['is_sentinel'] else 'false',
                'connection_count': c['connection_count'],
                'connection_kinds': ';'.join(c['connection_kinds']),
                'connection_names': ';'.join(c['connection_names']),
                'action_count': c['action_count'],
                # JSON array of action invocations w/ params; loadable in Kusto
                # via `parse_json(parameters)`.
                'parameters': json.dumps(c['parameters'], ensure_ascii=False) if c['parameters'] else '',
            })
    playbook_connectors_path = args.playbook_connectors_csv.resolve()
    with playbook_connectors_path.open("w", encoding="utf-8", newline="") as csvfile:
        writer = csv.DictWriter(csvfile, fieldnames=playbook_connectors_fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(playbook_connectors_rows)
    log_print(f"Wrote {len(playbook_connectors_rows)} rows to {playbook_connectors_path}")

    report_fieldnames = [
        "solution_name",
        "solution_folder",
        "solution_github_url",
        "connector_id",
        "connector_title",
        "connector_publisher",
        "relevant_file",
        "reason",
        "details",
    ]
    
    # Filter out parser_tables_resolved and add GitHub URLs to relevant_file
    filtered_issues = []
    for issue in issues:
        if issue.get("reason") == "parser_tables_resolved":
            continue
        # Add solution_github_url field (keep solution_folder as folder name)
        solution_folder_raw = issue.get("solution_folder", "")
        if solution_folder_raw:
            issue["solution_github_url"] = f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder_raw)}"
        # Convert relevant_file path to GitHub URL if present
        if issue.get("relevant_file"):
            normalized = issue["relevant_file"].replace("\\", "/")
            reason = issue.get("reason", "")
            if reason == "content_unknown_table":
                # Content files: use the full path from content_file which includes the folder type
                issue["relevant_file"] = f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder_raw)}/{quote(normalized)}"
            else:
                # Connector files: always in Data Connectors folder
                issue["relevant_file"] = f"{GITHUB_REPO_URL}/Solutions/{quote(solution_folder_raw)}/Data Connectors/{quote(normalized)}"
        filtered_issues.append(issue)
    
    with report_path.open("w", encoding="utf-8", newline="") as report_file:
        writer = csv.DictWriter(report_file, fieldnames=report_fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        writer.writerows(filtered_issues)

    # Print summary
    if missing_connector_json:
        log_print("Solutions with Data Connectors folder but no connector JSON detected:")
        for name in missing_connector_json:
            log_print(f" - {name}")
    else:
        log_print("All Data Connectors folders contained connector definitions.")

    if missing_metadata_with_connectors:
        log_print("Solutions containing connectors but missing SolutionMetadata.json:")
        for name in missing_metadata_with_connectors:
            log_print(f" - {name}")
    else:
        log_print("All connector-producing solutions include SolutionMetadata.json.")

    solutions_missing_due_to_parsers = [
        name
        for name, skipped_tables in solution_parser_skipped.items()
        if skipped_tables and solution_rows_kept.get(name, 0) == 0
    ]
    if solutions_missing_due_to_parsers:
        log_print("Solutions skipped entirely because tables map to parser functions:")
        for name in sorted(solutions_missing_due_to_parsers):
            skipped_list = ", ".join(sorted(solution_parser_skipped[name]))
            log_print(f" - {name} (parser tables: {skipped_list})")

    # Print collection method distribution
    method_counts: Dict[str, int] = defaultdict(int)
    for conn in connectors_data:
        method_counts[conn['collection_method']] += 1
    
    log_print(f"\nCollection Method Distribution ({len(connectors_data)} connectors):")
    log_print("-" * 50)
    for method, count in sorted(method_counts.items(), key=lambda x: -x[1]):
        pct = (count / len(connectors_data) * 100) if connectors_data else 0
        log_print(f"  {method:30} {count:4} ({pct:.1f}%)")
    
    # Print content type distribution
    content_type_counts: Dict[str, int] = defaultdict(int)
    for item in all_content_items:
        content_type_counts[item['content_type']] += 1
    
    log_print(f"\nContent Type Distribution ({len(all_content_items)} items):")
    log_print("-" * 50)
    for ctype, count in sorted(content_type_counts.items(), key=lambda x: -x[1]):
        pct = (count / len(all_content_items) * 100) if all_content_items else 0
        log_print(f"  {ctype:30} {count:4} ({pct:.1f}%)")

    # Print content source distribution (Solution vs Standalone vs GitHub Only)
    content_source_counts: Dict[str, int] = defaultdict(int)
    for item in all_content_items:
        source = item.get('content_source', 'Unknown')
        content_source_counts[source] += 1
    
    log_print(f"\nContent Source Distribution ({len(all_content_items)} items):")
    log_print("-" * 50)
    for source, count in sorted(content_source_counts.items(), key=lambda x: -x[1]):
        pct = (count / len(all_content_items) * 100) if all_content_items else 0
        log_print(f"  {source:30} {count:4} ({pct:.1f}%)")

    # Generate filter fields findings report
    filter_fields_report_path = args.output.parent / "filter_fields_findings.md"
    
    # Collect filter field statistics
    connector_ff_count = sum(1 for c in connectors_data if c.get('filter_fields'))
    content_ff_count = sum(1 for c in all_content_items if c.get('content_filter_fields'))
    parser_ff_count = sum(1 for p in asim_parser_records if p.get('filter_fields'))
    
    # Aggregate filter field patterns across all sources
    all_filter_patterns: Dict[str, int] = defaultdict(int)  # pattern -> count
    
    def extract_table_field_pattern(part: str) -> Optional[str]:
        """Extract table.field from a filter part like 'Table.Field == "value"'."""
        part = part.strip()
        if not part:
            return None
        # Pattern format: Table.Field operator "value"
        # Find the first space after table.field to isolate the table.field part
        space_idx = part.find(' ')
        if space_idx > 0:
            return part[:space_idx].strip()
        return None
    
    for c in connectors_data:
        ff = c.get('filter_fields', '')
        if ff:
            for part in ff.split(' | '):
                pattern = extract_table_field_pattern(part)
                if pattern:
                    all_filter_patterns[pattern] += 1
    
    for item in all_content_items:
        ff = item.get('content_filter_fields', '')
        if ff:
            for part in ff.split(' | '):
                pattern = extract_table_field_pattern(part)
                if pattern:
                    all_filter_patterns[pattern] += 1
    
    for p in asim_parser_records:
        ff = p.get('filter_fields', '')
        if ff:
            for part in ff.split(' | '):
                pattern = extract_table_field_pattern(part)
                if pattern:
                    all_filter_patterns[pattern] += 1
    
    # Write the report
    with filter_fields_report_path.open("w", encoding="utf-8") as f:
        f.write("# Filter Fields Extraction Report\n\n")
        f.write("This report summarizes the filter field values extracted from queries across connectors, content items, and ASIM parsers.\n\n")
        
        f.write("## Summary\n\n")
        f.write(f"| Source Type | Total Items | With Filter Fields | Percentage |\n")
        f.write(f"|-------------|-------------|-------------------|------------|\n")
        f.write(f"| Connectors | {len(connectors_data)} | {connector_ff_count} | {connector_ff_count/len(connectors_data)*100:.1f}% |\n" if connectors_data else "")
        f.write(f"| Content Items | {len(all_content_items)} | {content_ff_count} | {content_ff_count/len(all_content_items)*100:.1f}% |\n" if all_content_items else "")
        f.write(f"| ASIM Parsers | {len(asim_parser_records)} | {parser_ff_count} | {parser_ff_count/len(asim_parser_records)*100:.1f}% |\n" if asim_parser_records else "")
        
        f.write("\n## Filter Field Patterns Found\n\n")
        f.write("The following table.field combinations were detected in queries:\n\n")
        f.write("| Table.Field | Occurrences |\n")
        f.write("|-------------|-------------|\n")
        for pattern, count in sorted(all_filter_patterns.items(), key=lambda x: (-x[1], x[0])):
            f.write(f"| {pattern} | {count} |\n")
        
        f.write("\n## Filter Field Format\n\n")
        f.write("Filter fields are stored in the format:\n")
        f.write("```\n")
        f.write('table.field operator "value(s)" | table.field operator "value" | ...\n')
        f.write("```\n\n")
        f.write("Supported operators:\n")
        f.write("- Equality: `==`, `=~` (case-insensitive), `!=`\n")
        f.write("- Set membership: `in`, `in~` (case-insensitive), `!in`, `!in~`\n")
        f.write("- String matching: `has`, `has_cs`, `contains`, `contains_cs`, `startswith`, `startswith_cs`, `endswith`, `endswith_cs`\n")
        f.write("- Multi-value string: `has_any`, `has_all`\n")
        f.write("- Negative string: `!has`, `!contains`, `!startswith`, `!endswith`\n")
        f.write("- Regex: `matches regex`\n\n")
        f.write("Multiple values for in/has_any/has_all operators are comma-separated inside the quotes.\n\n")
        
        f.write("## Fields Extracted\n\n")
        f.write("The following fields are extracted from queries:\n\n")
        f.write("| Field | Typical Table | Purpose |\n")
        f.write("|-------|---------------|--------|\n")
        f.write("| DeviceVendor | CommonSecurityLog | CEF source vendor |\n")
        f.write("| DeviceProduct | CommonSecurityLog | CEF source product |\n")
        f.write("| EventVendor | ASIM tables | Normalized source vendor |\n")
        f.write("| EventProduct | ASIM tables | Normalized source product |\n")
        f.write("| ResourceType | AzureDiagnostics | Azure resource type |\n")
        f.write("| Category | AzureDiagnostics | Log category |\n")
        f.write("| EventID | WindowsEvent/SecurityEvent/Event | Windows event identifier |\n")
        f.write("| Source | Event | Event log source (e.g., Service Control Manager) |\n")
        f.write("| Provider | WindowsEvent | Windows event provider |\n")
        f.write("| Facility | Syslog | Syslog facility (e.g., auth, authpriv, cron) |\n")
        f.write("| ProcessName | Syslog | Process that generated the log |\n")
        f.write("| ProcessID | Syslog | Process ID |\n")
        f.write("| SyslogMessage | Syslog | Message content (uses string operators: has, contains, etc.) |\n")
        
        # Full listings with file links
        f.write("\n---\n\n")
        f.write("# Full Listings\n\n")
        
        # Connectors with filter fields
        f.write("## Connectors with Filter Fields\n\n")
        connector_with_ff = [c for c in connectors_data if c.get('filter_fields')]
        if connector_with_ff:
            f.write(f"Total: {len(connector_with_ff)} connectors\n\n")
            f.write("| Connector ID | Title | Filter Fields | File |\n")
            f.write("|--------------|-------|---------------|------|\n")
            for c in sorted(connector_with_ff, key=lambda x: x.get('connector_id', '')):
                conn_id = c.get('connector_id', '')
                title = c.get('connector_title', '').replace('|', '\\|')[:60]
                ff = c.get('filter_fields', '').replace('|', ' \\| ')
                # Get first file from the list
                files = c.get('connector_files', '')
                first_file = files.split(';')[0] if files else ''
                if first_file:
                    file_link = f"[Link]({first_file})"
                else:
                    file_link = ""
                f.write(f"| {conn_id} | {title} | {ff} | {file_link} |\n")
        else:
            f.write("No connectors with filter fields found.\n")
        
        # Content Items with filter fields - grouped by solution
        f.write("\n## Content Items with Filter Fields\n\n")
        content_with_ff = [c for c in all_content_items if c.get('content_filter_fields')]
        if content_with_ff:
            f.write(f"Total: {len(content_with_ff)} content items\n\n")
            
            # Group by solution
            by_solution: Dict[str, List[Dict]] = defaultdict(list)
            for c in content_with_ff:
                sol = c.get('solution_name', 'Unknown')
                by_solution[sol].append(c)
            
            for sol_name in sorted(by_solution.keys()):
                items = by_solution[sol_name]
                f.write(f"### {sol_name}\n\n")
                f.write("| Type | Name | Filter Fields | File |\n")
                f.write("|------|------|---------------|------|\n")
                for c in sorted(items, key=lambda x: (x.get('content_type', ''), x.get('content_name', ''))):
                    ctype = c.get('content_type', '')
                    name = c.get('content_name', '').replace('|', '\\|')[:50]
                    ff = c.get('content_filter_fields', '').replace('|', ' \\| ')
                    sol_folder = c.get('solution_folder', '')
                    content_file = c.get('content_file', '')
                    # Build GitHub link
                    if sol_folder and content_file:
                        # Determine content type folder
                        type_folders = {
                            'analytic_rule': 'Analytic Rules',
                            'hunting_query': 'Hunting Queries',
                            'workbook': 'Workbooks',
                            'playbook': 'Playbooks',
                            'parser': 'Parsers',
                        }
                        type_folder = type_folders.get(ctype, ctype.replace('_', ' ').title())
                        file_url = f"https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/{quote(sol_folder)}/{quote(type_folder)}/{quote(content_file)}"
                        file_link = f"[{content_file}]({file_url})"
                    else:
                        file_link = content_file
                    f.write(f"| {ctype} | {name} | {ff} | {file_link} |\n")
                f.write("\n")
        else:
            f.write("No content items with filter fields found.\n")
        
        # ASIM Parsers with filter fields
        f.write("\n## ASIM Parsers with Filter Fields\n\n")
        parser_with_ff = [p for p in asim_parser_records if p.get('filter_fields')]
        if parser_with_ff:
            f.write(f"Total: {len(parser_with_ff)} parsers\n\n")
            
            # Group by schema
            by_schema: Dict[str, List[Dict]] = defaultdict(list)
            for p in parser_with_ff:
                schema = p.get('schema', 'Unknown')
                by_schema[schema].append(p)
            
            for schema_name in sorted(by_schema.keys()):
                parsers = by_schema[schema_name]
                f.write(f"### {schema_name} Schema\n\n")
                f.write("| Parser Name | Product | Filter Fields | File |\n")
                f.write("|-------------|---------|---------------|------|\n")
                for p in sorted(parsers, key=lambda x: x.get('parser_name', '')):
                    pname = p.get('parser_name', '')
                    product = p.get('product_name', '').replace('|', '\\|')[:30]
                    ff = p.get('filter_fields', '').replace('|', ' \\| ')
                    github_url = p.get('github_url', '')
                    source_file = p.get('source_file', '')
                    if github_url:
                        file_link = f"[{source_file.split('/')[-1]}]({github_url})"
                    else:
                        file_link = source_file
                    f.write(f"| {pname} | {product} | {ff} | {file_link} |\n")
                f.write("\n")
        else:
            f.write("No ASIM parsers with filter fields found.\n")
    
    log_print(f"\nFilter fields report: {connector_ff_count} connectors, {content_ff_count} content items, {parser_ff_count} parsers")
    log_print(f"Wrote filter fields report to {safe_relative(filter_fields_report_path, repo_root)}")

    log_print(f"\nWrote {len(rows)} rows to {safe_relative(output_path, repo_root)}")
    log_print(f"Wrote {len(connectors_data)} connectors to {safe_relative(connectors_path, repo_root)}")
    log_print(f"Wrote {len(solutions_data)} solutions to {safe_relative(solutions_path, repo_root)}")
    log_print(f"Wrote {len(solution_dependencies_data)} solution dependencies to {safe_relative(solution_deps_path, repo_root)}")
    log_print(f"Wrote {len(table_schemas_data)} table schema columns to {safe_relative(table_schemas_path, repo_root)}")
    log_print(f"Wrote {len(tables_data)} tables to {safe_relative(tables_path, repo_root)}")
    log_print(f"Wrote {len(mapping_data)} mappings to {safe_relative(mapping_path, repo_root)}")
    log_print(f"Wrote {len(all_content_items)} content items to {safe_relative(content_items_path, repo_root)}")
    log_print(f"Wrote {len(content_table_mappings)} content-table mappings to {safe_relative(content_tables_path, repo_root)}")
    log_print(f"Logged {len(issues)} connector issues to {safe_relative(report_path, repo_root)}")

    # Save the file analysis cache
    save_cache()

    # Close logging
    close_logging()


if __name__ == "__main__":
    main()
