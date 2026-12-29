"""
Generate Microsoft Learn-style connector documentation from CSV.

Creates markdown documentation organized by solution, mimicking the structure
of https://learn.microsoft.com/en-us/azure/sentinel/data-connectors-reference
"""

import csv
from html import escape
from collections import defaultdict
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Set, Tuple
import argparse
from urllib.parse import quote
import json
import re
import shutil
import subprocess
import sys

from kql_field_usage import read_artifacts


# Default Solutions directory path (relative to this script)
DEFAULT_SOLUTIONS_DIR = Path(__file__).parent.parent.parent / "Solutions"

# Global set tracking internal tables (tables with category="Internal" in tables.csv)
# Internal tables are written AND read by the same solution for internal data storage
INTERNAL_TABLES: Set[str] = set()

# Global set of known ASIM parser names (built-in function names like _Im_Dns, _ASim_NetworkSession, etc.)
# This is populated when loading asim_parsers.csv
ASIM_PARSER_NAMES: Set[str] = set()

# Global mapping from any ASIM parser identifier to its documentation filename (without .md)
# Maps both parser_name and equivalent_builtin to the same filename
# e.g., "imDns" -> "imdns", "_Im_Dns" -> "imdns"
ASIM_PARSER_TO_FILENAME: Dict[str, str] = {}

# Global mapping from ASIM parser identifier to product name
# Maps both parser_name and equivalent_builtin to the product_name
# e.g., "_Im_Dns_AzureFirewall" -> "Azure Firewall"
ASIM_PARSER_TO_PRODUCT: Dict[str, str] = {}

# Global mapping from union parser to its sub-parsers (member parsers)
# Maps both parser_name and equivalent_builtin of union parsers to list of sub-parser equivalent_builtins
# e.g., "_Im_Dns" -> ["_Im_Dns_AzureFirewall", "_Im_Dns_CiscoUmbrella", ...]
ASIM_UNION_TO_SUB_PARSERS: Dict[str, List[str]] = {}

# Global mapping from ASIM product name to set of associated solution names
# e.g., "Azure Firewall" -> {"Azure Firewall", "SlashNext"}
ASIM_PRODUCT_TO_SOLUTIONS: Dict[str, Set[str]] = {}

# Relative path (or absolute URL) from the docs root to index.html.
# Default is "index.html" (co-located). When --html-docs-path is a relative path (e.g., "Solutions Docs/"),
# this becomes "../index.html" so that markdown pages link up to the repo root.
# When --html-index-url is set, this is an absolute URL (e.g., "https://oshezaf.github.io/sentinelninja/index.html").
_INTERACTIVE_INDEX_PATH: str = "index.html"
_ASIM_BROWSER_PATH: str = "index.html#asim"

# ASIM graphics files (source in graphics/ folder)
ASIM_BADGE_LARGE_FILE = "Large ASIM badge.png"
ASIM_LOGO_SMALL_FILE = "Small ASIM logo.png"

# ASIM icon/badge HTML - using img tags to control size for proper text alignment.
# Inline ``style`` is used (not the legacy ``height`` attribute) because the
# published interactive site's stylesheet sets ``img { height: auto }`` which
# overrides the HTML ``height`` attribute and lets these badges render at their
# native (much larger) pixel dimensions. Inline ``style`` wins over the CSS
# rule and keeps the badge sized to match heading / inline text.
# Large badge for page titles (H1 headers) - sized to match heading text (~32px)
ASIM_BADGE_LARGE = '<img src="../images/asim-badge.png" alt="ASIM" style="height:32px;width:auto;vertical-align:middle">'
# Small logo for inline use (lists, tables, section headers) - sized to match text (~16px)
ASIM_ICON = '<img src="../images/asim-logo-small.png" alt="ASIM" style="height:16px;width:auto;vertical-align:middle">'
# Small logo for root-level files (no ../ prefix needed)
ASIM_ICON_ROOT = '<img src="images/asim-logo-small.png" alt="ASIM" style="height:16px;width:auto;vertical-align:middle">'

# Icons for unpublished, deprecated, and discovered items
UNPUBLISHED_ICON = "⚠️"  # Warning icon for unpublished solutions/connectors/content
DEPRECATED_ICON = "🚫"   # Deprecated/no-entry icon for deprecated connectors
DISCOVERED_ICON = "🔍"   # Magnifying glass for discovered items not in solution JSON
ADDITIONAL_INFO_ICON = "➕"  # Plus icon for items with additional documentation/info
SCHEMA_ICON = "📖"  # Book icon for tables with schema information
CLV1_ICON = "🔶"  # 🔶 Orange diamond for Custom Log V1 (legacy) tables

# Footnotes for icons
UNPUBLISHED_FOOTNOTE = f"> {UNPUBLISHED_ICON} **Unpublished:** This item is from a solution that is not yet published on Azure Marketplace or not installed in Content Hub."
DEPRECATED_FOOTNOTE = f"> {DEPRECATED_ICON} **Deprecated:** This connector has been deprecated and may be removed in future versions."
DEPRECATED_SOLUTION_FOOTNOTE = f"> {DEPRECATED_ICON} **Deprecated:** This solution has been deprecated and replaced by a newer integration."
DISCOVERED_FOOTNOTE = f"> {DISCOVERED_ICON} **Discovered:** This item was discovered by scanning the solution folder but is not listed in the Solution JSON file."
ADDITIONAL_INFO_FOOTNOTE = f"> {ADDITIONAL_INFO_ICON} **Additional Info:** This item has extra documentation, setup guides, or troubleshooting resources."
SCHEMA_FOOTNOTE = f"> {SCHEMA_ICON} **Schema:** Column schema information is available for this table."
CLV1_TABLE_FOOTNOTE = f"> {CLV1_ICON} **CLv1:** This table uses the legacy Custom Log V1 schema format with type-suffixed column names (e.g. `_s`, `_d`, `_b`, `_t`, `_g`). Note: identification is based on column name suffixes which are also permitted in CLv2, so this classification may not always be accurate."
CLV1_CONNECTOR_FOOTNOTE = f"> {CLV1_ICON} **CLv1:** This connector ingests into a table that uses the legacy Custom Log V1 schema format with type-suffixed column names (e.g. `_s`, `_d`, `_b`, `_t`, `_g`). Note: identification is based on column name suffixes which are also permitted in CLv2, so this classification may not always be accurate."

# ----- Logic App Connector / Built-in Action Microsoft Learn URLs -----
# Hardcoded Learn pages for built-in Logic Apps actions (no per-connector page in /connectors/).
LOGIC_APPS_BUILTIN_LEARN_URLS: Dict[str, str] = {
    "http": "https://learn.microsoft.com/en-us/azure/connectors/connectors-native-http",
    "function": "https://learn.microsoft.com/en-us/azure/connectors/connectors-native-azurefunctions",
    "workflow": "https://learn.microsoft.com/en-us/azure/connectors/connectors-native-logic-apps",
    "apimanagement": "https://learn.microsoft.com/en-us/azure/connectors/connectors-native-azureapim",
}

# ----- Schema Reference Mappings -----
# Maps specific table names to their official Microsoft Learn schema documentation URLs.
# These links provide comprehensive field/column information for tables.
TABLE_SCHEMA_REFERENCES: Dict[str, str] = {
    # General data source schema reference (master index of all Sentinel table schemas)
    "": "https://learn.microsoft.com/en-us/azure/sentinel/data-source-schema-reference",
    
    # Security Alert table schema
    "SecurityAlert": "https://learn.microsoft.com/en-us/azure/sentinel/security-alert-schema",
    
    # DNS data via Azure Monitor Agent (AMA) - comprehensive field mapping
    "AMA_DNS": "https://learn.microsoft.com/en-us/azure/sentinel/dns-ama-fields",
    "DnsEvents": "https://learn.microsoft.com/en-us/azure/sentinel/dns-ama-fields",
    "DnsInventory": "https://learn.microsoft.com/en-us/azure/sentinel/dns-ama-fields",
}

# Cache file for resolved Microsoft Learn URLs of managed/custom Logic Apps connectors.
# Persists between runs; entries are kept indefinitely (only re-probed when missing).
_LEARN_URL_CACHE_PATH: Path = Path(__file__).parent / ".cache" / "connector_learn_urls.json"
_LEARN_URL_CACHE: Optional[Dict[str, Optional[str]]] = None
_LEARN_URL_CACHE_DIRTY: bool = False


def _load_learn_url_cache() -> Dict[str, Optional[str]]:
    """Load the persistent connector-Learn-URL cache, returning the in-memory dict."""
    global _LEARN_URL_CACHE
    if _LEARN_URL_CACHE is not None:
        return _LEARN_URL_CACHE
    cache: Dict[str, Optional[str]] = {}
    try:
        if _LEARN_URL_CACHE_PATH.exists():
            with _LEARN_URL_CACHE_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    cache = {str(k): (v if isinstance(v, str) or v is None else None) for k, v in data.items()}
    except (OSError, json.JSONDecodeError):
        cache = {}
    _LEARN_URL_CACHE = cache
    return cache


def _save_learn_url_cache() -> None:
    """Persist the in-memory cache to disk if anything changed during this run."""
    global _LEARN_URL_CACHE_DIRTY
    if not _LEARN_URL_CACHE_DIRTY or _LEARN_URL_CACHE is None:
        return
    try:
        _LEARN_URL_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _LEARN_URL_CACHE_PATH.open("w", encoding="utf-8") as f:
            json.dump(_LEARN_URL_CACHE, f, indent=2, sort_keys=True)
        _LEARN_URL_CACHE_DIRTY = False
    except OSError:
        pass


def resolve_connector_learn_url(api_name: str, api_kind: str) -> Optional[str]:
    """
    Resolve the Microsoft Learn page URL for a Logic Apps connector / built-in action.
    
    - Built-in (`api_kind == 'builtin'`) → hardcoded URL from `LOGIC_APPS_BUILTIN_LEARN_URLS`.
    - Custom (`customApi`) → no Learn page (returns None).
    - Managed (`managedApi`) → probes `https://learn.microsoft.com/en-us/connectors/<name>/`
      with a HEAD request. Result (URL or None) is persisted in `.cache/connector_learn_urls.json`
      so subsequent runs are offline.
    """
    if not api_name:
        return None
    api_kind = (api_kind or '').strip()
    name_l = api_name.strip().lower()
    if api_kind == 'builtin':
        return LOGIC_APPS_BUILTIN_LEARN_URLS.get(name_l)
    if api_kind == 'customApi':
        return None
    cache = _load_learn_url_cache()
    cache_key = f"{api_kind}|{name_l}"
    if cache_key in cache:
        return cache[cache_key]
    # Not cached → probe
    candidate = f"https://learn.microsoft.com/en-us/connectors/{name_l}/"
    resolved: Optional[str] = None
    try:
        import requests  # local import; only needed when probing
        resp = requests.head(candidate, timeout=10, allow_redirects=True)
        if 200 <= resp.status_code < 400:
            resolved = candidate
    except Exception:
        resolved = None
    cache[cache_key] = resolved
    global _LEARN_URL_CACHE_DIRTY
    _LEARN_URL_CACHE_DIRTY = True
    return resolved


def get_schema_references(table_name: str) -> List[Tuple[str, str]]:
    """
    Get schema reference documentation links for a given table.
    
    Returns a list of (display_name, url) tuples for schema documentation.
    Checks for exact match first, then returns the general schema reference.
    
    Args:
        table_name: Name of the table (e.g., 'SecurityAlert', 'DnsEvents')
    
    Returns:
        List of (display_name, url) tuples. First item is most specific.
    """
    results = []
    
    # Check for exact table name match
    if table_name in TABLE_SCHEMA_REFERENCES:
        url = TABLE_SCHEMA_REFERENCES[table_name]
        results.append((f"{table_name} Schema Reference", url))
    
    # Always add the general schema reference at the end
    general_url = TABLE_SCHEMA_REFERENCES.get("", "")
    if general_url:
        results.append(("Data Source Schema Reference", general_url))
    
    return results


# Collection method metadata: descriptions and documentation links
COLLECTION_METHODS_METADATA: Dict[str, Dict[str, str]] = {
    "AMA": {
        "name": "Azure Monitor Agent (AMA)",
        "description": "The Azure Monitor Agent (AMA) is the recommended agent for collecting logs from Azure VMs, on-premises servers, and multi-cloud environments. It replaces the legacy Log Analytics agent (MMA) and provides improved performance, security, and manageability.",
        "links": [
            ("📖 Azure Monitor Agent overview", "https://learn.microsoft.com/azure/azure-monitor/agents/azure-monitor-agent-overview"),
            ("📖 Install and manage the Azure Monitor Agent", "https://learn.microsoft.com/azure/azure-monitor/agents/azure-monitor-agent-manage"),
            ("📖 Connect via Windows agent-based connectors", "https://learn.microsoft.com/azure/sentinel/connect-services-windows-based"),
            ("📖 Migrate to Azure Monitor Agent from Log Analytics agent", "https://learn.microsoft.com/azure/azure-monitor/agents/azure-monitor-agent-migration"),
            ("📖 AMA migration for Microsoft Sentinel", "https://learn.microsoft.com/azure/sentinel/ama-migrate"),
            ("📖 Data collection rules in Azure Monitor", "https://learn.microsoft.com/azure/azure-monitor/essentials/data-collection-rule-overview"),
            ("📖 CEF and Syslog via AMA overview", "https://learn.microsoft.com/azure/sentinel/cef-syslog-ama-overview"),
            ("📖 Connect CEF and Syslog via AMA", "https://learn.microsoft.com/azure/sentinel/connect-cef-syslog-ama"),
            ("📖 Device configuration for CEF via AMA", "https://learn.microsoft.com/azure/sentinel/unified-connector-cef-device"),
            ("📖 Syslog device configuration", "https://learn.microsoft.com/azure/sentinel/unified-connector-syslog-device"),
            ("📖 Troubleshoot CEF and Syslog via AMA", "https://learn.microsoft.com/azure/sentinel/cef-syslog-ama-troubleshooting"),
            ("📖 Collect logs from text files via AMA", "https://learn.microsoft.com/azure/sentinel/connect-custom-logs-ama"),
            ("📖 Custom logs device configuration", "https://learn.microsoft.com/azure/sentinel/unified-connector-custom-device"),
            ("📖 DNS via AMA", "https://learn.microsoft.com/azure/sentinel/connect-dns-ama"),
        ],
    },
    "MMA": {
        "name": "Microsoft Monitoring Agent (Legacy)",
        "description": "The Microsoft Monitoring Agent (MMA), also known as the Log Analytics agent, is a legacy agent for collecting logs. **Note:** The MMA is deprecated and will be retired on August 31, 2024. Microsoft recommends migrating to the Azure Monitor Agent (AMA).",
        "links": [
            ("⚠️ Log Analytics agent retirement", "https://learn.microsoft.com/azure/azure-monitor/agents/log-analytics-agent"),
            ("📖 Migrate to Azure Monitor Agent", "https://learn.microsoft.com/azure/azure-monitor/agents/azure-monitor-agent-migration"),
            ("📖 AMA migration for Microsoft Sentinel", "https://learn.microsoft.com/azure/sentinel/ama-migrate"),
        ],
    },
    "Azure Diagnostics": {
        "name": "Azure Diagnostics Settings",
        "description": "Azure Diagnostics Settings enable native log collection from Azure resources directly to Log Analytics workspaces. This is the recommended method for collecting logs from Azure services like Azure Firewall, Azure Key Vault, Azure SQL, and other Azure PaaS services.",
        "links": [
            ("📖 Connect via diagnostic settings-based connectors", "https://learn.microsoft.com/azure/sentinel/connect-services-diagnostic-setting-based"),
            ("📖 Diagnostic settings in Azure Monitor", "https://learn.microsoft.com/azure/azure-monitor/essentials/diagnostic-settings"),
            ("📖 Azure resource logs", "https://learn.microsoft.com/azure/azure-monitor/essentials/resource-logs"),
            ("📖 Supported services for diagnostic logs", "https://learn.microsoft.com/azure/azure-monitor/essentials/resource-logs-categories"),
        ],
    },
    "Azure Function": {
        "name": "Azure Functions",
        "description": "Azure Functions-based connectors use serverless functions to pull data from external APIs and ingest it into Microsoft Sentinel. These connectors are commonly used for third-party SaaS applications and cloud services that provide REST APIs.",
        "links": [
            ("📖 Azure Functions overview", "https://learn.microsoft.com/azure/azure-functions/functions-overview"),
            ("📖 Deploy Azure Function connectors", "https://learn.microsoft.com/azure/sentinel/connect-azure-functions-template"),
            ("📖 Create custom connectors with Azure Functions", "https://learn.microsoft.com/azure/sentinel/create-custom-connector"),
        ],
    },
    "CCF": {
        "name": "Codeless Connector Framework (CCF)",
        "description": "The Codeless Connector Framework (CCF) enables creating data connectors using a declarative JSON configuration without writing code. CCF connectors can poll REST APIs, process responses, and ingest data into custom log tables. This framework is used for many modern Microsoft Sentinel connectors.",
        "links": [
            ("📖 Create a codeless connector", "https://learn.microsoft.com/azure/sentinel/create-codeless-connector"),
            ("📖 Codeless Connector Platform reference", "https://learn.microsoft.com/azure/sentinel/data-connector-connection-rules-reference"),
            ("📖 Connector definition reference", "https://learn.microsoft.com/azure/sentinel/data-connector-ui-definitions-reference"),
        ],
    },
    "CCF Push": {
        "name": "Codeless Connector Framework - Push Mode (CCF Push)",
        "description": "CCF Push connectors use the Codeless Connector Framework in push mode, where the data source pushes events to Microsoft Sentinel via a DCR/DCE (Data Collection Rule / Data Collection Endpoint) pipeline. Unlike polling-based CCF connectors, CCF Push connectors do not actively pull data — the partner or data source sends data to the ingestion endpoint.",
        "links": [
            ("📖 Create a codeless connector", "https://learn.microsoft.com/azure/sentinel/create-codeless-connector"),
            ("📖 Codeless Connector Platform reference", "https://learn.microsoft.com/azure/sentinel/data-connector-connection-rules-reference"),
            ("📖 Logs Ingestion API overview", "https://learn.microsoft.com/azure/azure-monitor/logs/logs-ingestion-api-overview"),
        ],
    },
    "CCF (Legacy)": {
        "name": "Codeless Connector Framework - Legacy (CCF Legacy)",
        "description": "Legacy CCF connectors embed their polling configuration directly in the connector's ARM template (`pollingConfig`) rather than using a separate CCF configuration file. These connectors predate the modern CCF architecture and typically use the `Microsoft.OperationalInsights/workspaces/providers/dataConnectors` resource type.",
        "links": [
            ("📖 Create a codeless connector", "https://learn.microsoft.com/azure/sentinel/create-codeless-connector"),
            ("📖 Codeless Connector Platform reference", "https://learn.microsoft.com/azure/sentinel/data-connector-connection-rules-reference"),
        ],
    },
    "Native": {
        "name": "Native Microsoft Integration",
        "description": "Native connectors provide built-in integration with Microsoft services and are typically enabled directly in the Microsoft Sentinel portal or through Azure Policy. These connectors offer the most seamless experience for Microsoft-to-Microsoft data ingestion.",
        "links": [
            ("📖 Connect via API-based connectors", "https://learn.microsoft.com/azure/sentinel/connect-services-api-based"),
            ("📖 Connect Microsoft Sentinel to Microsoft connectors", "https://learn.microsoft.com/azure/sentinel/connect-azure-windows-microsoft-services"),
            ("📖 Connect Microsoft 365 Defender", "https://learn.microsoft.com/azure/sentinel/connect-microsoft-365-defender"),
            ("📖 Connect Microsoft Entra ID", "https://learn.microsoft.com/azure/sentinel/connect-azure-active-directory"),
            ("📖 Connect Microsoft Defender for Cloud", "https://learn.microsoft.com/azure/sentinel/connect-defender-for-cloud"),
        ],
    },
    "REST Push API": {
        "name": "REST Push API / Custom Integration",
        "description": "REST Push API-based connectors push data into Microsoft Sentinel via the Azure Monitor HTTP Data Collector API or the Logs Ingestion API (DCR/DCE). The external source initiates the HTTP requests; Sentinel does not poll. These connectors may use custom scripts, Logic Apps, or other integration methods to collect data and send it to the workspace.",
        "links": [
            ("📖 Logs Ingestion API overview", "https://learn.microsoft.com/azure/azure-monitor/logs/logs-ingestion-api-overview"),
            ("📖 Send data using the Logs Ingestion API", "https://learn.microsoft.com/azure/azure-monitor/logs/logs-ingestion-api-walkthrough"),
            ("📖 Create custom logs", "https://learn.microsoft.com/azure/sentinel/create-custom-connector"),
        ],
    },
    "Unknown": {
        "name": "Unknown Collection Method",
        "description": "The collection method for these connectors could not be automatically determined. Please refer to the individual connector documentation for setup instructions.",
        "links": [
            ("📖 Microsoft Sentinel data connectors", "https://learn.microsoft.com/azure/sentinel/connect-data-sources"),
        ],
    },
    "Unknown (Custom Log)": {
        "name": "Custom Log Integration",
        "description": "These connectors use custom log tables to store ingested data. The specific collection method may vary - some use the Logs Ingestion API, Azure Functions, or other custom integration approaches.",
        "links": [
            ("📖 Custom logs overview", "https://learn.microsoft.com/azure/azure-monitor/logs/custom-logs-overview"),
            ("📖 Create custom logs tables", "https://learn.microsoft.com/azure/azure-monitor/logs/create-custom-logs"),
        ],
    },
}


# Metadata and descriptions for Ingestion API pages
INGESTION_API_METADATA: Dict[str, Dict[str, str]] = {
    "Log Ingestion API": {
        "name": "Log Ingestion API",
        "description": "The Log Ingestion API is the modern, recommended method for sending custom data to Azure Monitor Logs (and Microsoft Sentinel). It uses Data Collection Rules (DCRs) and Data Collection Endpoints (DCEs) to define the data pipeline, providing schema validation, transformation, and routing capabilities.",
        "links": [
            ("📖 Logs Ingestion API overview", "https://learn.microsoft.com/azure/azure-monitor/logs/logs-ingestion-api-overview"),
            ("📖 Logs Ingestion API tutorial", "https://learn.microsoft.com/azure/azure-monitor/logs/tutorial-logs-ingestion-api"),
            ("📖 Data Collection Rules overview", "https://learn.microsoft.com/azure/azure-monitor/essentials/data-collection-rule-overview"),
            ("📖 Data Collection Endpoints overview", "https://learn.microsoft.com/azure/azure-monitor/essentials/data-collection-endpoint-overview"),
        ],
    },
    "HTTP Data Collector API": {
        "name": "HTTP Data Collector API (Legacy)",
        "description": "The HTTP Data Collector API (also known as the Log Analytics Data Collector API) is the legacy method for sending custom log data to Azure Monitor Logs. It uses workspace shared keys for authentication and writes to custom log tables with the `_CL` suffix. **Note:** This API is deprecated in favor of the Logs Ingestion API and will be retired on September 14, 2026.",
        "links": [
            ("⚠️ HTTP Data Collector API retirement", "https://learn.microsoft.com/azure/azure-monitor/logs/custom-logs-migrate"),
            ("📖 HTTP Data Collector API reference", "https://learn.microsoft.com/azure/azure-monitor/logs/data-collector-api"),
            ("📖 Migrate to Logs Ingestion API", "https://learn.microsoft.com/azure/azure-monitor/logs/custom-logs-migrate"),
        ],
    },
    "Undetermined": {
        "name": "Undetermined (Mixed Signals)",
        "description": "These connectors contain code patterns for both the Log Ingestion API and the HTTP Data Collector API. This typically indicates connectors in transition from the legacy API to the modern API, where both old and new Function Apps coexist during migration.",
        "links": [
            ("📖 Logs Ingestion API overview", "https://learn.microsoft.com/azure/azure-monitor/logs/logs-ingestion-api-overview"),
            ("📖 HTTP Data Collector API migration", "https://learn.microsoft.com/azure/azure-monitor/logs/custom-logs-migrate"),
        ],
    },
}


def get_ingestion_api_filename(api_name: str) -> str:
    """Get the sanitized filename for an ingestion API page."""
    return sanitize_filename(api_name.lower().replace(" ", "-").replace("(", "").replace(")", ""))


def get_ingestion_api_link(api_name: str, relative_path: str = "") -> str:
    """Get a markdown link to an ingestion API page."""
    if not api_name:
        return ''
    filename = get_ingestion_api_filename(api_name)
    # Escape pipe characters in the display label so a combined value like "A|B"
    # cannot break a markdown table cell when this link is placed in a table.
    display = api_name.replace('|', '\\|')
    return f"[{display}]({relative_path}methods/{filename}.md)"


def get_collection_method_filename(method: str) -> str:
    """Get the sanitized filename for a collection method page.
    
    Args:
        method: The collection method name
    
    Returns:
        Sanitized filename (without .md extension)
    """
    # Create a URL-safe filename
    return sanitize_filename(method.lower().replace(" ", "-").replace("(", "").replace(")", ""))


def get_collection_method_link(method: str, relative_path: str = "") -> str:
    """Get a markdown link to a collection method page.
    
    Args:
        method: The collection method name
        relative_path: Relative path prefix (e.g., "../" or "methods/")
    
    Returns:
        Markdown link to the collection method page
    """
    if not method or method == '?':
        return '?'
    filename = get_collection_method_filename(method)
    # Escape pipe characters in the display label so combined methods like
    # "A|B" don't break markdown table cells when this link is placed in a table.
    display = method.replace('|', '\\|')
    return f"[{display}]({relative_path}methods/{filename}.md)"


def get_asim_icon(relative_path: str = "../tables/") -> str:
    """Get the appropriate ASIM icon HTML based on the relative path context.
    
    Args:
        relative_path: The relative path being used (e.g., '../tables/' or 'tables/')
    
    Returns:
        ASIM_ICON if path starts with '../', otherwise ASIM_ICON_ROOT
    """
    if relative_path.startswith("../"):
        return ASIM_ICON
    return ASIM_ICON_ROOT


def copy_asim_images(output_dir: Path) -> None:
    """Copy ASIM images to the output directory images folder.
    
    Args:
        output_dir: Output directory for documentation
    """
    # Source graphics folder
    graphics_dir = Path(__file__).parent / "graphics"
    
    # Destination images folder
    images_dir = output_dir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    
    # Copy large badge
    src_badge = graphics_dir / ASIM_BADGE_LARGE_FILE
    if src_badge.exists():
        dst_badge = images_dir / "asim-badge.png"
        shutil.copy2(src_badge, dst_badge)
    
    # Copy small logo
    src_logo = graphics_dir / ASIM_LOGO_SMALL_FILE
    if src_logo.exists():
        dst_logo = images_dir / "asim-logo-small.png"
        shutil.copy2(src_logo, dst_logo)


# Global dict for documentation overrides (additional_information, etc.)
# Structure: {entity_type: {pattern: {field: [values]}}}
DOC_OVERRIDES: Dict[str, Dict[str, Dict[str, List[str]]]] = {
    'table': {},
    'connector': {},
    'solution': {},
}

# Global dict for solution dependency overrides
# Structure: {"solution_pattern|dependency_id": "resolved_name"}
DEPENDENCY_OVERRIDES: Dict[str, str] = {}


def load_doc_overrides(overrides_path: Path) -> None:
    """Load documentation-only overrides from CSV file.
    
    CSV format: Entity,Pattern,Field,Value
    Currently used for: additional_information, dependency_override
    
    For dependency_override:
      - Entity: Solution
      - Pattern: solution_pattern|dependency_id (pipe-separated)
      - Field: dependency_override
      - Value: The resolved name to display for the dependency
    
    Populates the global DOC_OVERRIDES and DEPENDENCY_OVERRIDES dicts.
    """
    global DOC_OVERRIDES, DEPENDENCY_OVERRIDES
    
    if not overrides_path.exists():
        return
    
    try:
        with overrides_path.open("r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                entity = row.get("Entity", "").strip().lower()
                pattern = row.get("Pattern", "").strip()
                field = row.get("Field", "").strip()
                value = row.get("Value", "")
                
                if not entity or not pattern or not field:
                    continue
                
                # Handle dependency_override separately
                if field == "dependency_override" and entity == "solution":
                    # Pattern format: solution_pattern|dependency_id
                    DEPENDENCY_OVERRIDES[pattern] = value
                    continue
                
                # Only load doc-specific fields for DOC_OVERRIDES
                if field != "additional_information":
                    continue
                
                if entity not in DOC_OVERRIDES:
                    continue
                
                if pattern not in DOC_OVERRIDES[entity]:
                    DOC_OVERRIDES[entity][pattern] = {}
                
                # Accumulate multiple values for the same field into a list
                if field not in DOC_OVERRIDES[entity][pattern]:
                    DOC_OVERRIDES[entity][pattern][field] = []
                DOC_OVERRIDES[entity][pattern][field].append(value)
    except Exception as e:
        print(f"Warning: Could not load doc overrides from {overrides_path}: {e}")


def get_doc_override(entity_type: str, key: str, field: str) -> Optional[List[str]]:
    """Get documentation override values for an entity.
    
    Args:
        entity_type: 'table', 'connector', or 'solution'
        key: The entity key (table name, connector id, solution name)
        field: The field to get (e.g., 'additional_information')
    
    Returns:
        List of override values or None if not found
    """
    entity_overrides = DOC_OVERRIDES.get(entity_type.lower(), {})
    
    for pattern, fields in entity_overrides.items():
        try:
            # Full match, case insensitive
            if re.fullmatch(pattern, key, re.IGNORECASE):
                if field in fields:
                    return fields[field]
        except re.error:
            # Invalid regex pattern, try exact match
            if pattern.lower() == key.lower():
                if field in fields:
                    return fields[field]
    
    return None


def get_dependency_override(solution_name: str, dependency_id: str) -> Optional[str]:
    """Get dependency override for a specific solution and dependency ID.
    
    Args:
        solution_name: The solution name to check
        dependency_id: The dependency ID to resolve
    
    Returns:
        The resolved dependency name if an override exists, None otherwise
    """
    for pattern, resolved_name in DEPENDENCY_OVERRIDES.items():
        if '|' not in pattern:
            continue
        
        solution_pattern, dep_id_pattern = pattern.split('|', 1)
        
        try:
            # Check if solution matches the pattern
            solution_match = re.fullmatch(solution_pattern, solution_name, re.IGNORECASE)
            if not solution_match:
                continue
            
            # Check if dependency ID matches (exact or regex)
            dep_match = re.fullmatch(dep_id_pattern, dependency_id, re.IGNORECASE)
            if dep_match:
                return resolved_name
        except re.error:
            # Invalid regex, try exact match
            if (solution_pattern.lower() == solution_name.lower() and 
                dep_id_pattern.lower() == dependency_id.lower()):
                return resolved_name
    
    return None


def format_additional_info(info_list: Optional[List[str]]) -> str:
    """Format additional information as markdown.
    
    Args:
        info_list: List of additional information entries
    
    Returns:
        Formatted markdown string with bullets if multiple entries
    """
    if not info_list:
        return ""
    
    if len(info_list) == 1:
        return info_list[0]
    
    # Multiple entries - format as bullet list
    return "\n".join(f"- {item}" for item in info_list)


def clean_asim_description(description: str, has_asim_section: bool = True, has_explicit_deps: bool = False) -> str:
    """Remove inline prerequisite/dependency sections from ASIM solution descriptions.
    
    ASIM domain solutions often have embedded prerequisite lists in their descriptions
    that are now redundant with the structured Pre-requisites and ASIM Pre-requisites 
    sections. This function detects and removes those sections, replacing with a 
    reference to the structured sections.
    
    Handles two patterns:
    - Pattern A: **Prerequisite :-** + numbered list + **Underlying Microsoft Technologies used:** 
    - Pattern B: **Pre-requisites:** + numbered list (followed by **Keywords:** which is kept)
    
    Args:
        description: The raw solution description text
        has_asim_section: Whether the solution will have an ASIM Pre-requisites section
        has_explicit_deps: Whether the solution will have a Pre-requisites section
    
    Returns:
        Cleaned description with inline prerequisites replaced by section reference
    """
    import re
    
    # Detect if there's a prerequisite section to clean
    prereq_pattern = r'\*\*Pre-?requisites?\s*(?::-?|:)\s*\*\*'
    if not re.search(prereq_pattern, description, re.IGNORECASE):
        return description
    
    # Build appropriate replacement text based on available sections
    if has_asim_section:
        replacement = 'For details on the data sources and ASIM parsers supported by this solution, see the [ASIM Pre-requisites](#asim-pre-requisites) section below.\n\n'
    elif has_explicit_deps:
        replacement = 'For details on the required solutions, see the [Pre-requisites](#pre-requisites) section below.\n\n'
    else:
        replacement = ''
    
    result = description
    
    # Remove **Prerequisite :-** or **Pre-requisites:** section with numbered list
    # Matches from the header through numbered list items, up to next bold header or end
    result = re.sub(
        prereq_pattern + r'.*?(?=\*\*[A-Z]|\Z)',
        replacement,
        result,
        count=1,
        flags=re.DOTALL | re.IGNORECASE
    )
    
    # Remove **Underlying Microsoft Technologies used:** section (up to next bold header or end)
    result = re.sub(
        r'\*\*Underlying Microsoft Technologies used:\*\*.*?(?=\*\*[A-Z]|\Z)',
        '',
        result,
        flags=re.DOTALL | re.IGNORECASE
    )
    
    # Clean up excessive whitespace
    result = re.sub(r'\n{3,}', '\n\n', result)
    
    return result.strip()


def is_asim_parser(table_name: str) -> bool:
    """
    Check if a table name is actually an ASIM parser.
    
    ASIM parsers are identified by:
    1. Being in the global ASIM_PARSER_NAMES set (from asim_parsers.csv)
    2. Starting with underscore (like _Im_, _ASim_) - these are KQL functions
    
    Args:
        table_name: The name to check
    
    Returns:
        True if the name represents an ASIM parser, False otherwise
    """
    if not table_name:
        return False
    # Check if it's in the known ASIM parsers set (includes both the parser name and equivalent_builtin)
    if table_name in ASIM_PARSER_NAMES:
        return True
    # Also check if it starts with underscore (ASIM parser functions)
    if table_name.startswith('_'):
        return True
    return False


def get_asim_changelog_url(parser: Dict[str, str]) -> str:
    """
    Generate the changelog URL for an ASIM parser.
    
    The changelog is located at:
    https://github.com/Azure/Azure-Sentinel/tree/master/Parsers/ASim<schema>/CHANGELOG/<parser_name>.md
    
    Args:
        parser: Parser data dictionary containing 'source_file' and 'parser_name'
    
    Returns:
        The GitHub URL to the changelog file, or empty string if cannot be constructed
    """
    source_file = parser.get('source_file', '')
    parser_name = parser.get('parser_name', '')
    
    if not source_file or not parser_name:
        return ''
    
    # Extract the schema folder from source_file
    # source_file format: Parsers\ASimDns\Parsers\ASimDnsAzureFirewall.yaml
    # We need to get: ASimDns (the schema folder name)
    parts = source_file.replace('\\', '/').split('/')
    if len(parts) < 2 or parts[0] != 'Parsers':
        return ''
    
    schema_folder = parts[1]  # e.g., "ASimDns"
    
    # Construct the changelog URL
    # Format: https://github.com/Azure/Azure-Sentinel/tree/master/Parsers/<schema_folder>/CHANGELOG/<parser_name>.md
    changelog_url = f"https://github.com/Azure/Azure-Sentinel/tree/master/Parsers/{schema_folder}/CHANGELOG/{parser_name}.md"
    
    return changelog_url


def load_asim_parser_names(asim_parsers_path: Path) -> None:
    """
    Load ASIM parser names from CSV file into global set.
    Loads both parser_name and equivalent_builtin columns.
    Also builds a mapping from any parser identifier to its documentation filename.
    Also builds a mapping from parser identifier to product name.
    
    The filename is generated using sanitize_filename(parser_name) - the same
    function used when creating the actual parser documentation pages.
    
    Args:
        asim_parsers_path: Path to asim_parsers.csv
    """
    global ASIM_PARSER_NAMES, ASIM_PARSER_TO_FILENAME, ASIM_PARSER_TO_PRODUCT, ASIM_UNION_TO_SUB_PARSERS, ASIM_PRODUCT_TO_SOLUTIONS
    
    if not asim_parsers_path.exists():
        return
    
    try:
        with asim_parsers_path.open("r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                parser_name = row.get('parser_name', '').strip()
                equivalent_builtin = row.get('equivalent_builtin', '').strip()
                product_name = row.get('product_name', '').strip()
                
                if parser_name:
                    ASIM_PARSER_NAMES.add(parser_name)
                    # Generate filename using the same function as generate_asim_parser_page
                    filename = sanitize_filename(parser_name)
                    ASIM_PARSER_TO_FILENAME[parser_name] = filename
                    # Map parser_name to product
                    if product_name:
                        ASIM_PARSER_TO_PRODUCT[parser_name] = product_name
                if equivalent_builtin:
                    ASIM_PARSER_NAMES.add(equivalent_builtin)
                    # Map equivalent_builtin to the same filename as parser_name
                    if parser_name:
                        filename = sanitize_filename(parser_name)
                        ASIM_PARSER_TO_FILENAME[equivalent_builtin] = filename
                    # Map equivalent_builtin to product
                    if product_name:
                        ASIM_PARSER_TO_PRODUCT[equivalent_builtin] = product_name
                    # Also register _Im_ variant for _ASim_ parsers.
                    # Union parsers reference sub-parsers using _Im_ prefix (e.g., _Im_Dns_AzureFirewall),
                    # but source parsers only have _ASim_ equivalent_builtin (e.g., _ASim_Dns_AzureFirewall).
                    if equivalent_builtin.startswith('_ASim_'):
                        im_variant = '_Im_' + equivalent_builtin[6:]  # Replace _ASim_ with _Im_
                        ASIM_PARSER_NAMES.add(im_variant)
                        if parser_name:
                            ASIM_PARSER_TO_FILENAME[im_variant] = sanitize_filename(parser_name)
                        if product_name:
                            ASIM_PARSER_TO_PRODUCT[im_variant] = product_name
                
                # For union parsers, store the sub-parsers mapping
                sub_parsers = row.get('sub_parsers', '').strip()
                if sub_parsers:
                    sub_list = [s.strip() for s in sub_parsers.split(';') if s.strip()]
                    if parser_name:
                        ASIM_UNION_TO_SUB_PARSERS[parser_name] = sub_list
                    if equivalent_builtin:
                        ASIM_UNION_TO_SUB_PARSERS[equivalent_builtin] = sub_list
                
                # Build product -> solutions mapping
                associated_solutions = row.get('associated_solutions', '').strip()
                if product_name and associated_solutions:
                    if product_name not in ASIM_PRODUCT_TO_SOLUTIONS:
                        ASIM_PRODUCT_TO_SOLUTIONS[product_name] = set()
                    for sol in associated_solutions.split(','):
                        sol = sol.strip()
                        if sol:
                            ASIM_PRODUCT_TO_SOLUTIONS[product_name].add(sol)
    except Exception as e:
        print(f"Warning: Could not load ASIM parser names from {asim_parsers_path}: {e}")


def is_connector_deprecated(connector_id: str,
                            connectors_reference: Dict[str, Dict[str, str]]) -> bool:
    """
    Check if a specific connector is deprecated.
    
    Args:
        connector_id: The connector ID to check
        connectors_reference: Dictionary of connector_id -> connector info
        
    Returns:
        True if the connector is deprecated
    """
    if not connector_id:
        return False
    
    conn_info = connectors_reference.get(connector_id.strip(), {})
    is_deprecated = conn_info.get('is_deprecated', 'false') == 'true'
    if not is_deprecated:
        # Check title fallback
        title = conn_info.get('title', '')
        is_deprecated = '[DEPRECATED]' in title.upper() or title.startswith('[Deprecated]')
    return is_deprecated


def format_solution_link_with_legacy(solution_name: str,
                                     connector_id: str,
                                     connectors_reference: Dict[str, Dict[str, str]],
                                     relative_path: str = "../solutions/") -> str:
    """
    Format a solution link, adding "(legacy connector)" suffix if the connector is deprecated.
    
    Args:
        solution_name: Name of the solution
        connector_id: The specific connector ID that relates the parser to this solution
        connectors_reference: Dictionary of connector_id -> connector info
        relative_path: Relative path to solutions directory
        
    Returns:
        Markdown link with optional "(legacy connector)" suffix
    """
    # Don't add suffix if solution name already contains "Legacy"
    if '(legacy)' in solution_name.lower():
        return f"[{solution_name}]({relative_path}{sanitize_filename(solution_name)}.md)"
    
    is_legacy = is_connector_deprecated(connector_id, connectors_reference)
    display_name = f"{solution_name} (legacy connector)" if is_legacy else solution_name
    return f"[{display_name}]({relative_path}{sanitize_filename(solution_name)}.md)"


def format_popularity(value: str) -> str:
    """Format marketplace popularity score (0-1) as a descriptive label with percentage.
    
    Azure Marketplace popularity is a relative ranking score between 0 and 1 where
    higher values indicate more popular solutions. There are no official labels,
    so we use descriptive ranges.
    """
    if not value:
        return ''
    try:
        score = float(value)
    except ValueError:
        return ''
    pct = int(score * 100)
    if score >= 0.8:
        return f"🟢 High ({pct}%)"
    elif score >= 0.5:
        return f"🔵 Medium ({pct}%)"
    elif score >= 0.1:
        return f"🟡 Low ({pct}%)"
    else:
        return f"⚪ Very Low ({pct}%)"


def format_rating(avg: str, count: str) -> str:
    """Format marketplace rating for display."""
    if not avg or not count:
        return ''
    try:
        avg_f = float(avg)
        count_i = int(float(count))
    except ValueError:
        return ''
    if count_i == 0:
        return ''
    stars = '★' * int(round(avg_f)) + '☆' * (5 - int(round(avg_f)))
    return f"{stars} {avg_f:.1f}/5 ({count_i:,} ratings)"


def sanitize_anchor(text: str) -> str:
    """Convert text to URL-safe anchor and filename-safe identifier.
    
    This function should produce the same result as sanitize_filename to ensure
    consistency between file creation and link generation.
    """
    result = text.lower().replace(" ", "-").replace("/", "-").replace("_", "-")
    # Remove or replace characters invalid in Windows filenames: \ / : * ? " < > |
    result = result.replace(":", "-").replace("*", "-").replace("?", "-")
    result = result.replace('"', "-").replace("<", "-").replace(">", "-").replace("|", "-")
    # Remove parentheses and percent signs (these break file systems or cause issues)
    result = result.replace("(", "-").replace(")", "-").replace("%", "-")
    # Clean up multiple consecutive hyphens
    while "--" in result:
        result = result.replace("--", "-")
    # Remove leading/trailing hyphens
    result = result.strip("-")
    return result


def sanitize_filename(text: str) -> str:
    """Convert text to safe filename, removing special characters that break file systems or Markdown links."""
    result = text.lower().replace(" ", "-").replace("/", "-").replace("_", "-")
    # Remove or replace characters invalid in Windows filenames: \ / : * ? " < > |
    result = result.replace(":", "-").replace("*", "-").replace("?", "-")
    result = result.replace('"', "-").replace("<", "-").replace(">", "-").replace("|", "-")
    # Remove parentheses and percent signs (these break file systems or cause issues)
    result = result.replace("(", "-").replace(")", "-").replace("%", "-")
    # Clean up multiple consecutive hyphens
    while "--" in result:
        result = result.replace("--", "-")
    # Remove leading/trailing hyphens
    result = result.strip("-")
    return result


def convert_relative_images_to_github(content: str, github_base_url: str) -> str:
    """
    Convert relative image paths in markdown content to absolute GitHub URLs.
    
    This handles common patterns like:
    - ![alt](./image.png)
    - ![alt](images/screenshot.png)
    - ![alt](../images/image.png)
    - <img src="./image.png" ...>
    - <img src="images/screenshot.png" ...>
    
    Args:
        content: Markdown content with potential relative image paths
        github_base_url: Base GitHub URL for the directory containing the markdown file
                        e.g., "https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/AbuseIPDB/Playbooks/PlaybookName"
    
    Returns:
        Content with image paths converted to absolute GitHub URLs
    """
    if not content or not github_base_url:
        return content
    
    # Ensure base URL doesn't end with slash
    base_url = github_base_url.rstrip('/')
    
    # Pattern for markdown images: ![alt](path)
    # Match relative paths (not starting with http://, https://, or /)
    def replace_md_image(match):
        alt_text = match.group(1)
        img_path = match.group(2)
        
        # Skip if already absolute URL
        if img_path.startswith(('http://', 'https://', '/')):
            return match.group(0)
        
        # Handle ./ prefix
        if img_path.startswith('./'):
            img_path = img_path[2:]
        
        # URL encode the path but keep forward slashes
        encoded_path = quote(img_path, safe='/')
        return f"![{alt_text}]({base_url}/{encoded_path})"
    
    # Pattern for HTML img tags: <img src="path" ...>
    def replace_html_image(match):
        prefix = match.group(1)  # <img ... src=
        quote_char = match.group(2)  # " or '
        img_path = match.group(3)
        suffix = match.group(4)  # rest of the tag
        
        # Skip if already absolute URL
        if img_path.startswith(('http://', 'https://', '/')):
            return match.group(0)
        
        # Handle ./ prefix
        if img_path.startswith('./'):
            img_path = img_path[2:]
        
        # URL encode the path but keep forward slashes
        encoded_path = quote(img_path, safe='/')
        return f'{prefix}{quote_char}{base_url}/{encoded_path}{quote_char}{suffix}'
    
    # Apply markdown image replacement
    content = re.sub(r'!\[([^\]]*)\]\(([^)]+)\)', replace_md_image, content)
    
    # Apply HTML img replacement
    content = re.sub(r'(<img[^>]*\ssrc=)(["\'])([^"\']+)\2([^>]*>)', replace_html_image, content, flags=re.IGNORECASE)
    
    return content


def get_content_key(
    content_id: str,
    content_name: str,
    solution_name: str,
    content_file: str = "",
    content_type: str = "",
    solution_folder: str = "",
) -> str:
    """
    Generate a unique key for content items.
    Source file identity takes precedence when available so display-name
    enrichment and synthetic solution labels cannot disconnect table mappings.
    """
    if content_file:
        owner = solution_folder or solution_name
        if owner in ("GitHub Only", "Standalone Content"):
            owner = solution_folder
        return "::".join((
            content_type or "content",
            owner,
            content_file.replace("\\", "/"),
        ))
    if content_id:
        return content_id
    return f"{content_name}::{solution_name}"


def get_content_item_key(item: Dict[str, str]) -> str:
    """Build a stable key directly from a content item or mapping CSV row."""
    return get_content_key(
        item.get("content_id", ""),
        item.get("content_name", ""),
        item.get("solution_name", ""),
        item.get("content_file", ""),
        item.get("content_type", ""),
        item.get("solution_folder", ""),
    )


def format_content_description(description: str, max_length: int = 160) -> str:
    """Format a content description for use in a Markdown table."""
    rendered = " ".join((description or "").split()).replace("|", "\\|")
    if len(rendered) > max_length:
        return f"{rendered[:max_length - 3].rstrip()}..."
    return rendered or "-"


def format_display_list(value: str, separator: str = ',') -> str:
    """Normalize separators for fields whose source contract is a delimited list."""
    if not value or value == '-':
        return value
    return ', '.join(
        item.strip()
        for item in value.split(separator)
        if item.strip()
    )


def format_tactics(tactics: str) -> str:
    """
    Format a tactics string with spaces after commas for better wrapping in tables.
    """
    if not tactics or tactics == '-':
        return '-'
    return format_display_list(tactics)


def normalize_selection_criteria(criteria: str) -> str:
    """
    Normalize selection criteria by converting case-insensitive operators to case-sensitive versions.
    This allows for deduplication and consistent counting of equivalent filters.
    
    Args:
        criteria: Selection criteria string like 'field1 =~ "value1" and field2 in~ ("a","b")'
    
    Returns:
        Normalized string with case-sensitive operators:
        - =~ becomes ==
        - !~ becomes !=
        - in~ becomes in
        - !in~ becomes !in
        - has_cs becomes has
        - !has_cs becomes !has
        - hasprefix_cs becomes hasprefix
        - !hasprefix_cs becomes !hasprefix
        - hassuffix_cs becomes hassuffix
        - !hassuffix_cs becomes !hassuffix
        - contains_cs becomes contains
        - !contains_cs becomes !contains
        - startswith_cs becomes startswith
        - !startswith_cs becomes !startswith
        - endswith_cs becomes endswith
        - !endswith_cs becomes !endswith
    """
    if not criteria:
        return ''
    
    import re
    result = criteria
    
    # Normalize case-insensitive operators to case-sensitive versions
    # Order matters - longer patterns first to avoid partial matches
    operator_mappings = [
        (r'\s+!hasprefix_cs\s+', ' !hasprefix '),
        (r'\s+hasprefix_cs\s+', ' hasprefix '),
        (r'\s+!hassuffix_cs\s+', ' !hassuffix '),
        (r'\s+hassuffix_cs\s+', ' hassuffix '),
        (r'\s+!startswith_cs\s+', ' !startswith '),
        (r'\s+startswith_cs\s+', ' startswith '),
        (r'\s+!endswith_cs\s+', ' !endswith '),
        (r'\s+endswith_cs\s+', ' endswith '),
        (r'\s+!contains_cs\s+', ' !contains '),
        (r'\s+contains_cs\s+', ' contains '),
        (r'\s+!has_cs\s+', ' !has '),
        (r'\s+has_cs\s+', ' has '),
        (r'\s+!in~\s+', ' !in '),
        (r'\s+in~\s+', ' in '),
        (r'\s+!~\s+', ' != '),
        (r'\s+=~\s+', ' == '),
    ]
    
    for pattern, replacement in operator_mappings:
        result = re.sub(pattern, replacement, result, flags=re.IGNORECASE)
    
    return result


def parse_criteria_into_field_values(criteria: str) -> Dict[str, List[Tuple[str, str]]]:
    """
    Parse selection criteria into individual field-value pairs, splitting 'and' conditions
    and expanding 'in' operators into individual values.
    
    Args:
        criteria: Normalized selection criteria string like 'field1 == "value1" and field2 in "a,b,c"'
    
    Returns:
        Dictionary mapping field names to list of (operator, value) tuples.
        For == operator, operator is empty string.
        For 'in' operator, each value in the list is expanded to a separate ('' , value) tuple.
        
    Example:
        Input: 'DeviceVendor == "Cisco" and DeviceProduct in "ASA,FTD"'
        Output: {
            'DeviceVendor': [('', 'Cisco')],
            'DeviceProduct': [('', 'ASA'), ('', 'FTD')]
        }
    """
    if not criteria:
        return {}
    
    import re
    result: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    
    # First normalize the criteria
    normalized = normalize_selection_criteria(criteria)
    
    # Split by ' and ' to get individual conditions
    conditions = [c.strip() for c in normalized.split(' and ') if c.strip()]
    
    # Regex patterns for different operator types
    # Pattern for equality operators: field == "value" or field != "value"
    eq_pattern = re.compile(r'^(\w+)\s*(==|!=)\s*["\']?([^"\']+)["\']?$')
    
    # Pattern for 'in' operators: field in "a,b,c" or field in ("a","b") or field !in "a,b"
    in_pattern = re.compile(r'^(\w+)\s*(!?in)\s*[\("\']?([^)"\'\|]+)[\)"\']?$')
    
    # Pattern for string operators: field has "value", field startswith "value", etc.
    str_op_pattern = re.compile(r'^(\w+)\s+(!?(?:has|hasprefix|hassuffix|startswith|endswith|contains|has_any|has_all))\s+["\']?([^"\']+)["\']?$')
    
    for condition in conditions:
        condition = condition.strip()
        
        # Try equality pattern first
        match = eq_pattern.match(condition)
        if match:
            field, op, value = match.groups()
            value = value.strip().strip('"\'')
            if op == '==':
                result[field].append(('', value))
            else:
                result[field].append((op, value))
            continue
        
        # Try 'in' pattern - expand to individual values
        match = in_pattern.match(condition)
        if match:
            field, op, values_str = match.groups()
            # Split values by comma, handling quoted values
            values_str = values_str.strip().strip('()"\'')
            # Split by comma and clean up each value
            values = [v.strip().strip('"\'') for v in values_str.split(',') if v.strip()]
            for val in values:
                if op == 'in':
                    # in becomes == (empty operator for display)
                    result[field].append(('', val))
                else:
                    # !in becomes != for individual values
                    result[field].append(('!=', val))
            continue
        
        # Try string operator pattern
        match = str_op_pattern.match(condition)
        if match:
            field, op, value = match.groups()
            value = value.strip().strip('"\'')
            # For has_any with multiple values, split them
            if op in ('has_any', 'has_all') and ',' in value:
                values = [v.strip().strip('"\'') for v in value.split(',') if v.strip()]
                for val in values:
                    result[field].append((op, val))
            else:
                result[field].append((op, value))
            continue
    
    return dict(result)


def format_field_value_display(op: str, value: str) -> str:
    """
    Format a field value for display in markdown tables.
    
    Args:
        op: The operator (empty string for ==, or the actual operator)
        value: The value
    
    Returns:
        Formatted string. For == (empty op), just the value in backticks.
        For other operators, "op value" in backticks.
    """
    if not op:
        return f'`{value}`'
    else:
        return f'`{op} {value}`'


def format_selection_criteria(criteria: str, use_backticks: bool = True) -> str:
    """
    Format selection criteria for display in markdown tables.
    Normalizes operators to case-sensitive versions, adds line breaks, and wraps parts in backticks.
    
    Args:
        criteria: Selection criteria string like 'field1 =~ "value1" and field2 in~ ("a","b")'
        use_backticks: If True, wrap each part in backticks (default True)
    
    Returns:
        Formatted string with normalized operators and <br> between backtick-wrapped parts
    """
    if not criteria:
        return ''
    # First normalize operators to case-sensitive versions
    normalized = normalize_selection_criteria(criteria)
    # Split by ' and ', wrap each part in backticks, join with <br>
    parts = normalized.split(' and ')
    if use_backticks:
        # Wrap each part in backticks, with <br> between them (outside backticks)
        return '<br>'.join(
            f'<code>{escape(part.strip(), quote=False).replace("|", "&#124;")}</code>'
            if "|" in part else f'`{part.strip()}`'
            for part in parts if part.strip()
        )
    else:
        # Just add line breaks without backticks
        return '<br>and '.join(parts)


def get_item_selection_criteria(item: Dict[str, str], table: str, 
                                  content_filter_fields_lookup: Dict[str, str]) -> str:
    """
    Get the selection criteria for a content item for a specific table.
    
    Args:
        item: Content item dictionary
        table: Table name to get criteria for
        content_filter_fields_lookup: Dictionary of content_id/key to filter_fields
    
    Returns:
        Raw selection criteria string (not formatted with <br>)
    """
    content_id = item.get('content_id', '')
    content_name = item.get('content_name', '')
    item_solution = item.get('solution_name', '')
    content_key = get_content_item_key(item)
    
    # Try both content_id and content_key for lookup
    filter_fields = content_filter_fields_lookup.get(content_id, '')
    if not filter_fields:
        filter_fields = content_filter_fields_lookup.get(content_key, '')
    
    if filter_fields:
        criteria_by_table = parse_filter_fields(filter_fields)
        if table in criteria_by_table:
            criteria_list = criteria_by_table[table]
            if criteria_list:
                return ' and '.join(criteria_list)
    return ''


def write_content_items_section(f, items: List[Dict[str, str]], section_header: str, 
                                  table: str, content_filter_fields_lookup: Dict[str, str],
                                  relative_path: str = "../content/",
                                  content_type_label: str = "Content Item") -> List[str]:
    """
    Write a section of content items with smart selection criteria handling.
    If all items have the same selection criteria, put it in the header.
    
    Args:
        f: File handle to write to
        items: List of content items
        section_header: Header text for the section (e.g., "**In solution [Name](link):**")
        table: Table name to get criteria for
        content_filter_fields_lookup: Dictionary of content_id/key to filter_fields
        relative_path: Relative path to content directory
        content_type_label: Column header label (e.g., "Analytic Rule", "Hunting Query")
        
    Returns:
        List of selection criteria strings found (for summary stats)
    """
    if not items:
        return []
    
    # Collect selection criteria for all items
    items_with_criteria = []
    all_criteria = []
    for item in sorted(items, key=lambda x: x.get('content_name', '')):
        criteria = get_item_selection_criteria(item, table, content_filter_fields_lookup)
        items_with_criteria.append((item, criteria))
        all_criteria.append(criteria)
    
    # Check if all items have the same criteria (including empty)
    unique_criteria = set(all_criteria)
    all_same_criteria = len(unique_criteria) == 1
    common_criteria = all_criteria[0] if all_same_criteria else None
    
    # Write section header
    if all_same_criteria and common_criteria:
        # Put criteria in header, omit column
        f.write(f"{section_header} {format_selection_criteria(common_criteria)}\n\n")
        f.write(f"| {content_type_label} |\n")
        f.write("|:-------------|\n")
    else:
        # Different criteria, use column
        f.write(f"{section_header}\n\n")
        f.write(f"| {content_type_label} | Selection Criteria |\n")
        f.write("|:-------------|:-------------------|\n")
    
    # Write items
    for item, criteria in items_with_criteria:
        content_link = get_content_item_link(item, relative_path, show_not_in_json=True)
        if all_same_criteria and common_criteria:
            f.write(f"| {content_link} |\n")
        else:
            formatted_criteria = format_selection_criteria(criteria) if criteria else ""
            f.write(f"| {content_link} | {formatted_criteria} |\n")
    
    f.write("\n")
    return all_criteria


# Mapping from content type to possible folder names in the Solutions directory
CONTENT_TYPE_FOLDER_MAP = {
    'analytic_rule': ['Analytic Rules', 'Analytical Rules', 'Analytics Rules'],
    'custom_detection': ['XDR Detections', 'Custom Detections'],
    'hunting_query': ['Hunting Queries'],
    'workbook': ['Workbooks', 'Workbook'],
    'defender_workbook': ['XDR Workbooks'],
    'playbook': ['Playbooks', 'Playbook'],
    'parser': ['Parsers', 'Parser'],
    'watchlist': ['Watchlists'],
    'summary_rule': ['Summary Rules', 'Summary rules'],
}


def get_content_item_github_url(item: Dict[str, str], solutions_dir: Path = None) -> Optional[str]:
    """
    Build GitHub URL for a content item file.
    
    Args:
        item: Content item dictionary with solution_folder, content_type, content_file
        solutions_dir: Path to Solutions directory for checking which folder variant exists
    
    Returns:
        GitHub URL string or None if not enough information
    """
    solution_folder = item.get('solution_folder', '')
    content_type = item.get('content_type', '')
    content_file = item.get('content_file', '')
    
    if not solution_folder or not content_file:
        return None
    
    # Get the folder name variants for this content type
    folder_variants = CONTENT_TYPE_FOLDER_MAP.get(content_type, [])
    if not folder_variants:
        return None
    
    # Determine which folder variant actually exists
    folder_name = folder_variants[0]  # Default to first variant
    
    if solutions_dir:
        for variant in folder_variants:
            variant_path = solutions_dir / solution_folder / variant
            if variant_path.exists():
                folder_name = variant
                break
    
    # Build the GitHub URL - URL encode the path components
    # Keep slashes in content_file since it may include subdirectory paths
    base_url = "https://github.com/Azure/Azure-Sentinel/blob/master/Solutions"
    encoded_solution = quote(solution_folder, safe='')
    encoded_folder = quote(folder_name, safe='')
    encoded_file = quote(content_file, safe='/')
    
    return f"{base_url}/{encoded_solution}/{encoded_folder}/{encoded_file}"


def get_asim_parser_filename(parser_identifier: str) -> str:
    """
    Get the documentation filename for an ASIM parser identifier.
    
    Looks up the filename in ASIM_PARSER_TO_FILENAME mapping. If not found,
    tries stripping version suffix (e.g., V03) and looking up again.
    Falls back to sanitize_filename if no mapping exists.
    
    Args:
        parser_identifier: Parser name or equivalent_builtin (e.g., "imDns", "_Im_Dns")
    
    Returns:
        Filename without .md extension (e.g., "imdns")
    """
    # Direct lookup
    filename = ASIM_PARSER_TO_FILENAME.get(parser_identifier)
    if filename:
        return filename
    
    # Try stripping version suffix (e.g., _Im_NetworkSession_AWSVPCV03 -> _Im_NetworkSession_AWSVPC)
    import re
    stripped = re.sub(r'V\d+$', '', parser_identifier)
    if stripped != parser_identifier:
        filename = ASIM_PARSER_TO_FILENAME.get(stripped)
        if filename:
            return filename
    
    # Fallback: use sanitize_filename on the identifier itself
    # This handles cases where the parser is detected but not in the CSV
    return sanitize_filename(parser_identifier)


def format_table_link(table_name: str, relative_path: str = "../tables/", asim_path: str = None, backticks: bool = True) -> str:
    """
    Format a table name (or ASIM parser) as a markdown link to its documentation page.
    
    If the table_name is an ASIM parser, links to the ASIM parser page instead of tables page.
    Uses get_asim_parser_filename() which consults ASIM_PARSER_TO_FILENAME mapping.
    
    Args:
        table_name: The name of the table or ASIM parser
        relative_path: Relative path to tables directory (default: ../tables/)
        asim_path: Relative path to ASIM directory (default: derived from relative_path)
        backticks: Whether to wrap the table name in backticks (default: True)
    
    Returns:
        Markdown formatted link like [`TableName`](../tables/tablename.md) or
        [TableName](../tables/tablename.md) (when backticks=False)
    """
    # Determine ASIM path based on tables path if not explicitly provided
    if asim_path is None:
        # Replace 'tables/' with 'asim/' in the relative path
        if relative_path.endswith('tables/'):
            asim_path = relative_path[:-7] + 'asim/'
        else:
            asim_path = relative_path.replace('/tables/', '/asim/')
    
    fmt_name = f"`{table_name}`" if backticks else table_name
    
    # Check if this is an ASIM parser
    if is_asim_parser(table_name):
        parser_filename = get_asim_parser_filename(table_name) + ".md"
        return f"[{fmt_name}]({asim_path}{parser_filename})"
    
    table_filename = sanitize_filename(table_name) + ".md"
    return f"[{fmt_name}]({relative_path}{table_filename})"


def format_tables_with_links(tables: List[str], relative_path: str = "../tables/") -> str:
    """
    Format a list of table names as line-separated markdown links.
    
    Args:
        tables: List of table names
        relative_path: Relative path to tables directory
    
    Returns:
        Line-separated markdown links using HTML br tags, or '-' if no tables
    """
    if not tables:
        return '-'
    return '<br>'.join(format_table_link(t, relative_path) for t in sorted(tables))


def format_tables_with_usage(tables_with_usage: List[Tuple[str, str]], relative_path: str = "../tables/") -> str:
    """
    Format a list of (table_name, usage) tuples as line-separated markdown links with usage indicators.
    Separates ASIM parsers from regular tables and internal tables.
    
    Args:
        tables_with_usage: List of (table_name, usage) tuples where usage is 'read', 'write', or 'read/write'
        relative_path: Relative path to tables directory
    
    Returns:
        Line-separated markdown links with usage indicators, ASIM parsers and internal tables listed separately, or '-' if no tables
    """
    if not tables_with_usage:
        return '-'
    
    # Separate into ASIM parsers, regular tables, and internal tables
    asim_parsers = [(t, u) for t, u in tables_with_usage if is_asim_parser(t)]
    regular_tables = [(t, u) for t, u in tables_with_usage if t not in INTERNAL_TABLES and not is_asim_parser(t)]
    internal_tables = [(t, u) for t, u in tables_with_usage if t in INTERNAL_TABLES]
    
    # Get appropriate ASIM icon based on relative path
    asim_icon = get_asim_icon(relative_path)
    
    def format_with_usage(table_name: str, usage: str, with_asim_icon: bool = False) -> str:
        link = format_table_link(table_name, relative_path)
        prefix = f"{asim_icon} " if with_asim_icon else ""
        if usage == 'read':
            return f"{prefix}{link} *(read)*"
        elif usage == 'write':
            return f"{prefix}{link} *(write)*"
        elif usage == 'read/write':
            return f"{prefix}{link} *(read/write)*"
        return f"{prefix}{link}"
    
    result_parts = []
    
    # ASIM parsers first (with icon)
    for table_name, usage in sorted(asim_parsers, key=lambda x: x[0]):
        result_parts.append(format_with_usage(table_name, usage, with_asim_icon=True))
    
    # Regular tables
    for table_name, usage in sorted(regular_tables, key=lambda x: x[0]):
        result_parts.append(format_with_usage(table_name, usage))
    
    # Internal tables with prefix
    if internal_tables:
        result_parts.append("*Internal use:*")
        for table_name, usage in sorted(internal_tables, key=lambda x: x[0]):
            result_parts.append(format_with_usage(table_name, usage))
    
    return '<br>'.join(result_parts) if result_parts else '-'


def format_tables_simple(tables_with_usage: List[Tuple[str, str]], relative_path: str = "../tables/") -> str:
    """
    Format a list of (table_name, usage) tuples as line-separated markdown links WITHOUT usage indicators.
    Separates ASIM parsers from regular tables and internal tables.
    
    Args:
        tables_with_usage: List of (table_name, usage) tuples - usage is ignored
        relative_path: Relative path to tables directory
    
    Returns:
        Line-separated markdown links with ASIM parsers and internal tables listed separately, or '-' if no tables
    """
    if not tables_with_usage:
        return '-'
    
    # Separate into ASIM parsers, regular tables, and internal tables
    table_names = sorted(set(t[0] for t in tables_with_usage))
    asim_parsers = [t for t in table_names if is_asim_parser(t)]
    regular_tables = [t for t in table_names if t not in INTERNAL_TABLES and not is_asim_parser(t)]
    internal_tables = [t for t in table_names if t in INTERNAL_TABLES]
    
    result_parts = []
    
    # ASIM parsers first (with icon) - use appropriate icon based on relative path
    asim_icon = get_asim_icon(relative_path)
    if asim_parsers:
        for t in asim_parsers:
            result_parts.append(f"{asim_icon} {format_table_link(t, relative_path)}")
    
    # Regular tables
    if regular_tables:
        result_parts.extend(format_table_link(t, relative_path) for t in regular_tables)
    
    # Internal tables with prefix
    if internal_tables:
        result_parts.append("*Internal use:*")
        result_parts.extend(format_table_link(t, relative_path) for t in internal_tables)
    
    return '<br>'.join(result_parts) if result_parts else '-'


def parse_filter_fields(filter_fields: str) -> Dict[str, List[str]]:
    """
    Parse a filter_fields string into a dictionary mapping table names to their selection criteria.
    
    The filter_fields format is: "Table.Field operator value | Table.Field operator value"
    Each criterion is separated by ' | ' and specifies Table.Field operator "value".
    
    Args:
        filter_fields: The filter_fields string from CSV (e.g., 
            "CommonSecurityLog.DeviceProduct == \"X Series\" | CommonSecurityLog.DeviceVendor == \"Vectra Networks\"")
    
    Returns:
        Dictionary mapping table names to list of criteria for that table (e.g.,
            {"CommonSecurityLog": ["DeviceProduct == \"X Series\"", "DeviceVendor == \"Vectra Networks\""]})
    """
    if not filter_fields:
        return {}
    
    criteria_by_table: Dict[str, List[str]] = defaultdict(list)
    
    # Split by ' | ' to get individual criteria
    criteria = [c.strip() for c in filter_fields.split(' | ') if c.strip()]
    
    for criterion in criteria:
        # Parse "Table.Field operator value" pattern
        # The table name is everything before the first '.'
        # The rest is the field and condition
        dot_pos = criterion.find('.')
        if dot_pos > 0:
            table_name = criterion[:dot_pos].strip()
            field_condition = criterion[dot_pos + 1:].strip()
            criteria_by_table[table_name].append(field_condition)
    
    return dict(criteria_by_table)


def write_tables_table(f, tables: List[str], tables_reference: Dict[str, Dict[str, str]], 
                       relative_path: str = "../tables/", filter_fields: str = "",
                       include_transforms: bool = True, include_ingestion_api: bool = True,
                       include_lake_only: bool = True,
                       table_fields: Optional[Dict[str, List[str]]] = None) -> None:
    """
    Write a standardized tables table with optional Selection Criteria, Transformations, Ingestion API, and Lake-Only columns.
    
    This function is used by connector pages, ASIM parser pages, and content item pages to display
    a consistent tables table format.
    
    Args:
        f: File handle to write to
        tables: List of table names to include in the table
        tables_reference: Dictionary of table metadata (for transformations/ingestion API info)
        relative_path: Relative path to tables directory (default: ../tables/)
        filter_fields: Filter fields string from CSV to parse for selection criteria
        include_transforms: Whether to include Transformations column (default: True)
        include_ingestion_api: Whether to include Ingestion API column (default: True)
        include_lake_only: Whether to include Lake-Only column (default: True)
        table_fields: Mapper input fields keyed by lowercase table name, when available
    """
    if not tables:
        return
    
    # Parse filter_fields to get selection criteria by table
    criteria_by_table = parse_filter_fields(filter_fields)
    has_selection_criteria = bool(criteria_by_table)
    
    # Build header based on what columns to include
    headers = ["Table"]
    if table_fields is not None:
        headers.append("Fields Used")
    if has_selection_criteria:
        headers.append("Selection Criteria")
    if include_transforms:
        headers.append("Transformations")
    if include_ingestion_api:
        headers.append("Ingestion API")
    if include_lake_only:
        headers.append("Lake-Only")
    
    # Write header row
    f.write("| " + " | ".join(headers) + " |\n")
    
    # Write separator row with appropriate alignment
    separators = [":------"]  # Table column left-aligned
    if table_fields is not None:
        separators.append(":-----------")
    if has_selection_criteria:
        separators.append(":-------------")  # Selection Criteria left-aligned
    if include_transforms:
        separators.append(":---------------:")  # Transformations centered
    if include_ingestion_api:
        separators.append(":-------------:")  # Ingestion API centered
    if include_lake_only:
        separators.append(":---------:")  # Lake-Only centered
    f.write("|" + "|".join(separators) + "|\n")
    
    # Write data rows
    for table in sorted(tables):
        table_ref = tables_reference.get(table, {})
        
        # Format table link
        table_link = format_table_link(table, relative_path)
        # Add CLv1 icon if table uses Custom Log V1 schema
        if table_ref.get('is_clv1', '').lower() == 'true':
            table_link += f" {CLV1_ICON}"
        
        row = [table_link]
        if table_fields is not None:
            fields = ", ".join(table_fields.get(table.lower(), []))
            row.append(escape(fields, quote=False).replace("|", "&#124;").replace("\n", " "))
        
        # Selection criteria for this table
        if has_selection_criteria:
            criteria = criteria_by_table.get(table, [])
            if criteria:
                # Join multiple criteria with " and " and format with line breaks
                raw_criteria = re.sub(r'[\r\n]+\s*', ' ', ' and '.join(criteria))
                criteria_text = format_selection_criteria(raw_criteria)
            else:
                criteria_text = ""
            row.append(criteria_text)
        
        # Transformations
        if include_transforms:
            supports_transforms = table_ref.get('supports_transformations', '')
            transforms_cell = "✓" if supports_transforms.lower() == 'yes' else "✗" if supports_transforms.lower() == 'no' else "?"
            row.append(transforms_cell)
        
        # Ingestion API
        if include_ingestion_api:
            ingestion_api = table_ref.get('ingestion_api_supported', '')
            ingestion_cell = "✓" if ingestion_api.lower() == 'yes' else "✗" if ingestion_api.lower() == 'no' else "?"
            row.append(ingestion_cell)
        
        # Lake-Only
        if include_lake_only:
            lake_only = table_ref.get('lake_only_supported', '')
            lake_only_cell = "✓" if lake_only.lower() == 'yes' else "✗" if lake_only.lower() == 'no' else "?"
            row.append(lake_only_cell)
        
        f.write("| " + " | ".join(row) + " |\n")
    
    f.write("\n")


def get_asim_products_from_tables(tables: Set[str]) -> Set[str]:
    """
    Extract the set of ASIM product names from a set of table names.
    
    For union parsers (like _Im_Dns), looks up the products from all member parsers.
    
    Args:
        tables: Set of table names (may include ASIM parsers and regular tables)
    
    Returns:
        Set of unique product names from any ASIM parsers in the tables
    """
    products = set()
    for table in tables:
        if is_asim_parser(table):
            # Check if this is a union parser with sub-parsers
            sub_parsers = ASIM_UNION_TO_SUB_PARSERS.get(table, [])
            if sub_parsers:
                # For union parsers, get products from all sub-parsers
                for sub in sub_parsers:
                    product = ASIM_PARSER_TO_PRODUCT.get(sub, '')
                    if product and product.lower() != 'source agnostic':
                        products.add(product)
            else:
                # For source parsers, get product directly
                product = ASIM_PARSER_TO_PRODUCT.get(table, '')
                if product and product.lower() != 'source agnostic':
                    products.add(product)
    return products


def write_browse_section(f, page_type: str, relative_to_root: str = "", **kwargs) -> None:
    """
    Write a standardized browse section to a file.
    
    This centralizes browse section generation to ensure consistency across all pages.
    All pages should include the same navigation options: Home, Solutions, Connectors, Tables, Content, Parsers, ASIM.
    
    Args:
        f: File object to write to
        page_type: Type of current page ('solutions', 'connectors', 'tables', 'content', 'asim', 
                   'solution-page', 'connector-page', 'table-page', 'content-item-page', 'content-type', 
                   'content-type-letter', 'content-type-letter-header', 'asim-parser', 'asim-index', 'asim-products',
                   'parser', 'parser-index', 'methods', 'method-page')
        relative_to_root: Path prefix to get from current directory to root 
                          (e.g., "../" for pages in subdirectories, "" for root pages)
        **kwargs: Additional parameters:
            - solution_name: For content-item-page, the parent solution name
            - content_type_plural: For content-item-page, the plural name of the content type
            - content_type_slug: For content-item-page, the slug for the content type index
            - type_name: For content-type-letter, the plural name of the content type
            - type_slug: For content-type-letter, the slug for the content type index
    """
    # Define the navigation items - all pages should include all items
    # Use a compact format: Home | Solutions | Connectors | Methods | Tables | Content | Parsers | ASIM Parsers | ASIM Products | Statistics
    nav_items = [
        ('🏠', f'{relative_to_root}README.md', 'Home'),
        ('Solutions', f'{relative_to_root}solutions-index.md', None),
        ('Connectors', f'{relative_to_root}connectors-index.md', None),
        ('Methods', f'{relative_to_root}methods-index.md', None),
        ('Tables', f'{relative_to_root}tables-index.md', None),
        ('Content', f'{relative_to_root}content/content-index.md', None),
        ('Parsers', f'{relative_to_root}parsers/parsers-index.md', None),
        ('ASIM Parsers', f'{relative_to_root}asim/asim-index.md', None),
        ('ASIM Products', f'{relative_to_root}asim/asim-products-index.md', None),
        ('ASIM Schemas', (
            _ASIM_BROWSER_PATH
            if _ASIM_BROWSER_PATH.startswith(('http://', 'https://'))
            else f'{relative_to_root}{_ASIM_BROWSER_PATH}'
        ), None),
        ('Logic Apps', f'{relative_to_root}logic-apps/logic-apps-index.md', None),
        ('📊', f'{relative_to_root}statistics.md', 'Statistics'),
    ]
    
    # Build navigation line
    nav_parts = []
    for name, path, alt_name in nav_items:
        # Check if this is the current page
        is_current = False
        if page_type == 'statistics' and name == '📊':
            is_current = True
        elif page_type == 'readme' and name == '🏠':
            is_current = True
        elif page_type == 'solutions' and name == 'Solutions':
            is_current = True
        elif page_type == 'connectors' and name == 'Connectors':
            is_current = True
        elif page_type == 'methods' and name == 'Methods':
            is_current = True
        elif page_type == 'tables' and name == 'Tables':
            is_current = True
        elif page_type == 'content' and name == 'Content':
            is_current = True
        elif page_type in ('asim-index', 'asim-parser') and name == 'ASIM Parsers':
            is_current = True
        elif page_type == 'asim-products' and name == 'ASIM Products':
            is_current = True
        elif page_type in ('parser', 'parser-index') and name == 'Parsers':
            is_current = True
        elif page_type in ('logic-apps-index', 'logic-apps-page') and name == 'Logic Apps':
            is_current = True
        
        if is_current:
            nav_parts.append(f"**{name}**")
        else:
            display_name = alt_name if alt_name else name
            nav_parts.append(f"[{name}]({path})")
    
    f.write(f"**Browse:** {' · '.join(nav_parts)}\n\n")
    
    # Add back links for specific page types
    if page_type == 'content-item-page':
        content_type_plural = kwargs.get('content_type_plural', 'Items')
        content_type_slug = kwargs.get('content_type_slug', 'content-index')
        solution_name = kwargs.get('solution_name', '')
        f.write(f"↑ [Back to {content_type_plural}]({content_type_slug}.md)")
        # Don't link to solution page for GitHub Only or synthetic solution names (no page exists)
        if solution_name and solution_name not in ('GitHub Only', 'Standalone Content'):
            f.write(f" · [Back to {solution_name}]({relative_to_root}solutions/{sanitize_filename(solution_name)}.md)")
        f.write("\n\n")
    elif page_type == 'content-type-letter':
        type_name = kwargs.get('type_name', 'Content')
        type_slug = kwargs.get('type_slug', 'content-index')
        f.write(f"↑ [Back to Content Index](content-index.md) · [Back to {type_name}]({type_slug}.md)\n\n")
    elif page_type == 'table-page':
        f.write(f"↑ [Back to Tables Index]({relative_to_root}tables-index.md)\n\n")
    elif page_type == 'connector-page':
        f.write(f"↑ [Back to Connectors Index]({relative_to_root}connectors-index.md)\n\n")
    elif page_type == 'solution-page':
        f.write(f"↑ [Back to Solutions Index]({relative_to_root}solutions-index.md)\n\n")
    elif page_type == 'method-page':
        f.write(f"↑ [Back to Methods Index]({relative_to_root}methods-index.md)\n\n")
    elif page_type == 'content-type':
        f.write("↑ [Back to Content Index](content-index.md)\n\n")
    elif page_type == 'content-page':
        f.write(f"↑ [Back to Content Index]({relative_to_root}content/content-index.md)\n\n")
    elif page_type == 'asim-parser':
        f.write("↑ [Back to ASIM Index](asim-index.md)\n\n")
    elif page_type == 'parser':
        f.write(f"↑ [Back to Parsers Index](parsers-index.md)\n\n")
    elif page_type == 'logic-apps-page':
        f.write(f"↑ [Back to Logic Apps Index](logic-apps-index.md)\n\n")
    elif page_type == 'content-type-letter-header':
        type_name = kwargs.get('type_name', 'Content')
        type_slug = kwargs.get('type_slug', 'content-index')
        f.write(f"↑ [All {type_name}]({type_slug}.md)\n\n")


def get_release_notes(solution_name: str, solutions_dir: Path) -> Optional[str]:
    """
    Read ReleaseNotes.md from a solution directory if it exists.
    
    Args:
        solution_name: Name of the solution folder
        solutions_dir: Path to the Solutions directory
    
    Returns:
        Content of ReleaseNotes.md or None if not found
    """
    release_notes_path = solutions_dir / solution_name / "ReleaseNotes.md"
    if release_notes_path.exists():
        try:
            return release_notes_path.read_text(encoding='utf-8')
        except Exception as e:
            print(f"  Warning: Could not read {release_notes_path}: {e}")
    return None


def get_solution_readme(solution_name: str, solutions_dir: Path) -> Tuple[Optional[str], Optional[str]]:
    """
    Read README.md from a solution directory if it exists.
    
    Args:
        solution_name: Name of the solution folder
        solutions_dir: Path to the Solutions directory
    
    Returns:
        Tuple of (readme_content, github_url) or (None, None) if not found
    """
    solution_dir = solutions_dir / solution_name
    
    # Try common README filename variations (case-insensitive on Windows)
    for readme_name in ['README.md', 'readme.md', 'Readme.md']:
        readme_path = solution_dir / readme_name
        if readme_path.exists():
            try:
                content = readme_path.read_text(encoding='utf-8')
                github_url = f"https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/{quote(solution_name, safe='')}/{readme_name}"
                # Build base URL for the solution directory (for image conversion)
                dir_base_url = f"https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/{quote(solution_name, safe='')}"
                # Convert relative image paths to absolute GitHub URLs
                content = convert_relative_images_to_github(content, dir_base_url)
                return content, github_url
            except Exception as e:
                print(f"  Warning: Could not read {readme_path}: {e}")
    return None, None


# Folders to exclude when searching for documentation files
EXCLUDED_FOLDERS = {
    '.python_packages', 'node_modules', '__pycache__', '.venv', 'venv', 
    'site-packages', 'dist-info', 'egg-info', '.git', '.vs', 'bin', 'obj'
}

# Files to exclude (non-documentation markdown files)
EXCLUDED_FILES = {
    'license', 'licence', 'copying', 'notice', 'authors', 'contributors',
    'history', 'news', 'todo', 'metadata'
}


def is_valid_doc_file(md_file: Path) -> bool:
    """
    Check if a markdown file is a valid documentation file.
    Excludes files in package/dependency folders and non-documentation files.
    """
    # Check if any parent folder is in the excluded list
    for parent in md_file.parents:
        if parent.name.lower() in EXCLUDED_FOLDERS or parent.name.endswith('.dist-info') or parent.name.endswith('.egg-info'):
            return False
    
    # Check if the file itself is a non-documentation file
    if md_file.stem.lower() in EXCLUDED_FILES:
        return False
    
    return True


def get_connector_readme(solution_name: str, connector_id: str, connector_files: str, 
                         solutions_dir: Path) -> Tuple[Optional[str], Optional[str]]:
    """
    Find and read documentation markdown file associated with a connector.
    
    Association rules:
    1. If connector has a dedicated subfolder with .md files (e.g., Data Connectors/ConnectorName/*.md)
    2. .md file with connector name in filename anywhere in Data Connectors folder
    3. If solution has only one connector, any .md file in Data Connectors folder (handled by caller)
    
    Args:
        solution_name: Name of the solution folder
        connector_id: The connector identifier
        connector_files: Semicolon-separated list of connector definition file URLs
        solutions_dir: Path to the Solutions directory
    
    Returns:
        Tuple of (readme_content, readme_path) or (None, None) if not found
    """
    solution_path = solutions_dir / solution_name
    if not solution_path.exists():
        return None, None
    
    # Find the Data Connectors folder (with various naming conventions)
    data_connector_folders = []
    for folder in solution_path.iterdir():
        if folder.is_dir() and ('data' in folder.name.lower() and 'connector' in folder.name.lower()):
            data_connector_folders.append(folder)
    
    if not data_connector_folders:
        return None, None
    
    # Parse connector file paths to find the connector's folder
    connector_folder_name = None
    connector_json_folder = None
    if connector_files:
        for file_url in connector_files.split(';'):
            file_url = file_url.strip()
            if not file_url:
                continue
            # Extract path after solution name
            # URL format: .../Solutions/{solution}/Data Connectors/{subfolder}/file.json
            parts = file_url.split('/')
            try:
                dc_idx = None
                for i, part in enumerate(parts):
                    if 'data' in part.lower() and 'connector' in part.lower():
                        dc_idx = i
                        break
                if dc_idx is not None and dc_idx + 1 < len(parts):
                    next_part = parts[dc_idx + 1]
                    # Check if this is a subfolder (not a JSON file)
                    if not next_part.endswith('.json'):
                        connector_folder_name = next_part
                        connector_json_folder = "/".join(parts[dc_idx:dc_idx+2])
            except (IndexError, ValueError):
                pass
    
    # Strategy 1: Look for any .md file in connector's dedicated subfolder
    for dc_folder in data_connector_folders:
        if connector_folder_name:
            connector_subfolder = dc_folder / connector_folder_name
            if connector_subfolder.exists() and connector_subfolder.is_dir():
                # Find all .md files in the subfolder (excluding package folders)
                md_files = [f for f in connector_subfolder.glob('*.md') if is_valid_doc_file(f)]
                if md_files:
                    # Prefer README.md if it exists, otherwise use the first .md file
                    readme_file = None
                    for md_file in md_files:
                        if md_file.stem.lower() == 'readme':
                            readme_file = md_file
                            break
                    if readme_file is None:
                        readme_file = md_files[0]
                    try:
                        content = readme_file.read_text(encoding='utf-8')
                        rel_path = str(readme_file.relative_to(solutions_dir))
                        # Build base URL for image conversion (directory containing the README)
                        readme_dir = str(readme_file.parent.relative_to(solutions_dir))
                        dir_base_url = f"https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/{quote(readme_dir, safe='/')}"
                        content = convert_relative_images_to_github(content, dir_base_url)
                        return content, rel_path
                    except Exception:
                        pass
    
    # Strategy 2: Look for README with connector name in filename
    for dc_folder in data_connector_folders:
        # Look for files like ConnectorName_README.md or ConnectorName.md
        connector_id_lower = connector_id.lower()
        for md_file in dc_folder.glob('**/*.md'):
            if not is_valid_doc_file(md_file):
                continue
            file_stem_lower = md_file.stem.lower()
            if connector_id_lower in file_stem_lower or file_stem_lower in connector_id_lower:
                try:
                    content = md_file.read_text(encoding='utf-8')
                    rel_path = str(md_file.relative_to(solutions_dir))
                    # Build base URL for image conversion (directory containing the README)
                    readme_dir = str(md_file.parent.relative_to(solutions_dir))
                    dir_base_url = f"https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/{quote(readme_dir, safe='/')}"
                    content = convert_relative_images_to_github(content, dir_base_url)
                    return content, rel_path
                except Exception:
                    pass
    
    # Strategy 3: If only one connector in solution, use README in Data Connectors folder
    # We'll check this in the caller where we have access to all connectors for a solution
    
    return None, None


def get_single_connector_readme(solution_name: str, solutions_dir: Path) -> Tuple[Optional[str], Optional[str]]:
    """
    Get documentation .md file from Data Connectors folder when solution has only one connector.
    Prefers README.md if it exists, otherwise uses the first .md file found.
    
    Args:
        solution_name: Name of the solution folder
        solutions_dir: Path to the Solutions directory
    
    Returns:
        Tuple of (readme_content, readme_path) or (None, None) if not found
    """
    solution_path = solutions_dir / solution_name
    if not solution_path.exists():
        return None, None
    
    # Find the Data Connectors folder
    for folder in solution_path.iterdir():
        if folder.is_dir() and ('data' in folder.name.lower() and 'connector' in folder.name.lower()):
            # Look for any .md file directly in Data Connectors folder (excluding package folders)
            md_files = [f for f in folder.glob('*.md') if is_valid_doc_file(f)]
            if md_files:
                # Prefer README.md if it exists, otherwise use the first .md file
                readme_file = None
                for md_file in md_files:
                    if md_file.stem.lower() == 'readme':
                        readme_file = md_file
                        break
                if readme_file is None:
                    readme_file = md_files[0]
                try:
                    content = readme_file.read_text(encoding='utf-8')
                    rel_path = str(readme_file.relative_to(solutions_dir))
                    # Build base URL for image conversion (directory containing the README)
                    readme_dir = str(readme_file.parent.relative_to(solutions_dir))
                    dir_base_url = f"https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/{quote(readme_dir, safe='/')}"
                    content = convert_relative_images_to_github(content, dir_base_url)
                    return content, rel_path
                except Exception:
                    pass
    
    return None, None


def get_playbook_readme_content(solution_folder: str, content_readme_file: str, 
                                solutions_dir: Path) -> Tuple[Optional[str], Optional[str]]:
    """
    Read README.md content for a playbook.
    
    Args:
        solution_folder: Name of the solution folder
        content_readme_file: Relative path to the README file within Playbooks folder
        solutions_dir: Path to the Solutions directory
    
    Returns:
        Tuple of (readme_content, readme_github_url) or (None, None) if not found
    """
    if not solution_folder or not content_readme_file or not solutions_dir:
        return None, None
    
    solution_path = solutions_dir / solution_folder
    if not solution_path.exists():
        return None, None
    
    # The content_readme_file is relative to the Playbooks folder
    readme_path = solution_path / "Playbooks" / content_readme_file
    
    if readme_path.exists():
        try:
            content = readme_path.read_text(encoding='utf-8')
            # Build the GitHub URL for the README file
            readme_github_path = f"Solutions/{quote(solution_folder, safe='')}/Playbooks/{quote(content_readme_file, safe='/')}"
            github_url = f"https://github.com/Azure/Azure-Sentinel/blob/master/{readme_github_path}"
            
            # Build base URL for the directory containing the README (for image conversion)
            readme_dir = str(Path(content_readme_file).parent)
            if readme_dir and readme_dir != '.':
                dir_github_path = f"Solutions/{quote(solution_folder, safe='')}/Playbooks/{quote(readme_dir, safe='/')}"
            else:
                dir_github_path = f"Solutions/{quote(solution_folder, safe='')}/Playbooks"
            dir_base_url = f"https://github.com/Azure/Azure-Sentinel/blob/master/{dir_github_path}"
            
            # Convert relative image paths to absolute GitHub URLs
            content = convert_relative_images_to_github(content, dir_base_url)
            
            return content, github_url
        except Exception as e:
            print(f"  Warning: Could not read {readme_path}: {e}")
    
    return None, None


def format_instruction_steps(instruction_steps: str) -> str:
    """
    Parse and format instruction steps from CSV field.
    
    The instruction_steps field contains escaped JSON representing the instructionSteps array.
    This function parses the JSON and formats it as markdown.
    """
    if not instruction_steps:
        return ""
    
    try:
        # Parse the JSON string
        steps_data = json.loads(instruction_steps)
    except (json.JSONDecodeError, TypeError):
        # Fallback for old format (already formatted string with <br> tags)
        formatted = instruction_steps.replace('<br>', '\n')
        formatted = re.sub(r'\n{3,}', '\n\n', formatted)
        formatted = re.sub(r'/\*\s*Lines\s+\d+-\d+\s+omitted\s*\*/', '', formatted)
        return formatted.strip()
    
    # Format the instruction steps recursively
    return _format_instruction_steps_recursive(steps_data, indent_level=0)


def _format_data_connectors_grid(parameters: Dict[str, Any], indent: str = "") -> str:
    """Format DataConnectorsGrid instruction type with clear explanation."""
    mapping = parameters.get("mapping", [])
    menu_items = parameters.get("menuItems", [])
    
    lines = [
        f"{indent}**Connector Management Interface**\n\n",
        f"{indent}This section is an interactive interface in the Microsoft Sentinel portal that allows you to manage your data collectors.\n\n"
    ]
    
    if mapping:
        lines.append(f"{indent}📊 **View Existing Collectors**: A management table displays all currently configured data collectors with the following information:\n")
        for col in mapping:
            col_name = col.get("columnName", "")
            if col_name:
                lines.append(f"{indent}- **{col_name}**\n")
        lines.append("\n")
    
    lines.append(f"{indent}➕ **Add New Collector**: Click the \"Add new collector\" button to configure a new data collector (see configuration form below).\n\n")
    
    if "DeleteConnector" in menu_items or "EditConnector" in menu_items:
        lines.append(f"{indent}🔧 **Manage Collectors**: Use the actions menu to delete or modify existing collectors.\n\n")
    
    lines.append(f"{indent}> 💡 **Portal-Only Feature**: This configuration interface is only available when viewing the connector in the Microsoft Sentinel portal. You cannot configure data collectors through this static documentation.\n\n")
    
    return "".join(lines)


def _format_context_pane(parameters: Dict[str, Any], indent: str = "") -> str:
    """Format ContextPane instruction type with detailed form field explanation."""
    title = parameters.get("title", "Configuration Form")
    subtitle = parameters.get("subtitle", "")
    label = parameters.get("label", "Add new collector")
    instruction_steps = parameters.get("instructionSteps", [])
    
    lines = [
        f"{indent}**{title}**\n\n",
    ]
    
    if subtitle:
        lines.append(f"{indent}*{subtitle}*\n\n")
    
    lines.append(f"{indent}When you click the \"{label}\" button in the portal, a configuration form will open. You'll need to provide:\n\n")
    
    # Process instruction steps to show what fields are required
    if instruction_steps:
        for step in instruction_steps:
            step_title = step.get("title", "")
            step_instructions = step.get("instructions", [])
            
            if step_title:
                lines.append(f"{indent}*{step_title}*\n\n")
            
            for instruction in step_instructions:
                if not isinstance(instruction, dict):
                    continue
                
                instr_type = instruction.get("type", "")
                params = instruction.get("parameters", {})
                
                if instr_type == "Textbox":
                    label_text = params.get("label", "")
                    placeholder = params.get("placeholder", "")
                    required = params.get("validations", {}).get("required", False)
                    req_marker = " (required)" if required else " (optional)"
                    
                    if label_text:
                        lines.append(f"{indent}- **{label_text}**{req_marker}")
                        if placeholder:
                            lines.append(f": {placeholder}")
                        lines.append("\n")
                
                elif instr_type == "Dropdown":
                    label_text = params.get("label", "")
                    options = params.get("options", [])
                    required = params.get("required", False)
                    req_marker = " (required)" if required else " (optional)"
                    
                    if label_text:
                        lines.append(f"{indent}- **{label_text}**{req_marker}: Select from available options\n")
                        if options:
                            for opt in options[:5]:  # Show first 5 options
                                opt_text = opt.get('text', opt.get('key', ''))
                                if opt_text:
                                    lines.append(f"{indent}  - {opt_text}\n")
                            if len(options) > 5:
                                lines.append(f"{indent}  - ... and {len(options) - 5} more options\n")
                
                elif instr_type == "Markdown":
                    content = params.get("content", "")
                    if content:
                        lines.append(f"{indent}{content}\n\n")
        
        lines.append("\n")
    
    lines.append(f"{indent}> 💡 **Portal-Only Feature**: This configuration form is only available in the Microsoft Sentinel portal.\n\n")
    
    return "".join(lines)


def _format_gcp_grid(parameters: Dict[str, Any], indent: str = "") -> str:
    """Format GCPGrid instruction type."""
    lines = [
        f"{indent}**GCP Collector Management**\n\n",
        f"{indent}📊 **View GCP Collectors**: A management interface displays your configured Google Cloud Platform data collectors.\n\n",
        f"{indent}➕ **Add New Collector**: Click \"Add new collector\" to configure a new GCP data connection.\n\n",
        f"{indent}> 💡 **Portal-Only Feature**: This configuration interface is only available in the Microsoft Sentinel portal.\n\n"
    ]
    return "".join(lines)


def _format_gcp_context_pane(parameters: Dict[str, Any], indent: str = "") -> str:
    """Format GCPContextPane instruction type."""
    lines = [
        f"{indent}**GCP Connection Configuration**\n\n",
        f"{indent}When you click \"Add new collector\" in the portal, you'll be prompted to provide:\n",
        f"{indent}- **Project ID**: Your Google Cloud Platform project ID\n",
        f"{indent}- **Service Account**: GCP service account credentials with appropriate permissions\n",
        f"{indent}- **Subscription**: The Pub/Sub subscription to monitor for log data\n\n",
        f"{indent}> 💡 **Portal-Only Feature**: This configuration form is only available in the Microsoft Sentinel portal.\n\n"
    ]
    return "".join(lines)


def _format_data_type_selector(instr_type: str, parameters: Dict[str, Any], indent: str = "") -> str:
    """Format data type selector instruction types (AADDataTypes, MCasDataTypes, OfficeDataTypes)."""
    data_types = parameters.get("dataTypes", [])
    
    type_names = {
        "AADDataTypes": "Microsoft Entra ID",
        "MCasDataTypes": "Microsoft Defender for Cloud Apps",
        "OfficeDataTypes": "Microsoft 365"
    }
    
    type_name = type_names.get(instr_type, "Data")
    
    lines = [
        f"{indent}**Select {type_name} Data Types**\n\n",
        f"{indent}In the Microsoft Sentinel portal, select which data types to enable:\n\n"
    ]
    
    if data_types:
        for dt in data_types:
            if isinstance(dt, dict):
                dt_name = dt.get("name", "")
                dt_title = dt.get("title", dt_name)
                if dt_title:
                    lines.append(f"{indent}- ☐ **{dt_title}**\n")
                    
                    # Add info box if available
                    info_html = dt.get("infoBoxHtmlTemplate", "")
                    if info_html and len(info_html) < 200:
                        # Strip HTML tags for simple display
                        info_text = re.sub(r'<[^>]+>', '', info_html).strip()
                        if info_text:
                            lines.append(f"{indent}  *{info_text}*\n")
        lines.append("\n")
    
    lines.append(f"{indent}Each data type may have specific licensing requirements. Review the information provided for each type in the portal before enabling.\n\n")
    lines.append(f"{indent}> 💡 **Portal-Only Feature**: Data type selection is only available in the Microsoft Sentinel portal.\n\n")
    
    return "".join(lines)


def _format_instruction_steps_recursive(instruction_steps: Any, indent_level: int = 0) -> str:
    """
    Recursively format instructionSteps array to markdown.
    
    Args:
        instruction_steps: List of instruction step objects
        indent_level: Current nesting level for indentation (0 = top level)
    
    Returns:
        Formatted markdown string
    """
    if not isinstance(instruction_steps, list):
        return ""
    
    lines = []
    step_num = 0
    indent = "  " * indent_level  # 2 spaces per level
    
    for step in instruction_steps:
        if not isinstance(step, dict):
            continue
        
        title = step.get("title", "") or ""
        description = step.get("description", "") or ""
        title = title.strip() if isinstance(title, str) else ""
        description = description.strip() if isinstance(description, str) else ""
        instructions = step.get("instructions", [])
        inner_steps = step.get("innerSteps", [])
        
        # Skip empty steps unless they have instructions or innerSteps
        if not title and not description and not instructions and not inner_steps:
            continue
        
        # Check if title already starts with a number (to avoid duplicate numbering)
        title_has_number = bool(title and re.match(r'^\d+\.', title))
        
        # Only increment step number if there's substantial content and title doesn't already have a number
        if (title or (description and not description.startswith(">"))) and not title_has_number:
            step_num += 1
        
        # Format the step with indentation
        if title and description:
            if indent_level == 0:
                if title_has_number:
                    lines.append(f"**{title}**\n\n{description}\n")
                else:
                    lines.append(f"**{step_num}. {title}**\n\n{description}\n")
            else:
                lines.append(f"{indent}**{title}**\n\n{indent}{description}\n")
        elif title:
            if indent_level == 0:
                if title_has_number:
                    lines.append(f"**{title}**\n")
                else:
                    lines.append(f"**{step_num}. {title}**\n")
            else:
                lines.append(f"{indent}**{title}**\n")
        elif description:
            # For notes without titles (usually start with >)
            lines.append(f"{indent}{description}\n")
        
        # Process instructions array if present (UI elements like CopyableLabel)
        if isinstance(instructions, list):
            for instruction in instructions:
                if not isinstance(instruction, dict):
                    continue
                
                instr_type = instruction.get("type", "")
                parameters = instruction.get("parameters", {})
                
                # Handle different instruction types
                if instr_type == "CopyableLabel" and isinstance(parameters, dict):
                    label = parameters.get("label", "")
                    # Check for both fillWith (array) and value (string) patterns
                    fill_with = parameters.get("fillWith", [])
                    value = parameters.get("value", "")
                    if label:
                        if value:
                            # Use direct value if present
                            fill_value = value
                            lines.append(f"{indent}- **{label}**: `{fill_value}`\n")
                        elif fill_with:
                            # Use first element from fillWith array
                            fill_value = fill_with[0] if isinstance(fill_with, list) and fill_with else ""
                            lines.append(f"{indent}- **{label}**: `{fill_value}`\n")
                            lines.append(f"{indent}  > *Note: The value above is dynamically provided when these instructions are presented within Microsoft Sentinel.*\n")
                        else:
                            lines.append(f"{indent}- **{label}**\n")
                
                elif instr_type == "InfoMessage" and isinstance(parameters, dict):
                    # InfoMessage: inline information message
                    # Parameters: text, visible, inline
                    text = parameters.get("text", "")
                    inline = parameters.get("inline", True)
                    visible = parameters.get("visible", True)
                    if text and visible:
                        lines.append(f"\n{indent}ℹ️ {text}\n")
                
                elif instr_type == "Markdown" and isinstance(parameters, dict):
                    # Markdown: displays formatted markdown text
                    # Parameters: content
                    content = parameters.get("content", "")
                    if content:
                        lines.append(f"{indent}{content}\n")
                
                elif instr_type == "MarkdownControlEnvBased" and isinstance(parameters, dict):
                    # Environment-based markdown (prod/gov scripts)
                    prod_script = parameters.get("prodScript", "")
                    gov_script = parameters.get("govScript", "")
                    if prod_script:
                        lines.append(f"{indent}{prod_script}\n")
                    if gov_script and gov_script != prod_script:
                        lines.append(f"{indent}\n**Government Cloud:**\n{indent}{gov_script}\n")
                
                elif instr_type == "Textbox" and isinstance(parameters, dict):
                    # Textbox: input field for text, password, number, or email
                    # Parameters: label, placeholder, type, name, validations
                    label = parameters.get("label", "")
                    placeholder = parameters.get("placeholder", "")
                    text_type = parameters.get("type", "text")
                    if label:
                        if text_type == "password":
                            lines.append(f"{indent}- **{label}**: (password field)\n")
                        elif placeholder:
                            lines.append(f"{indent}- **{label}**: {placeholder}\n")
                        else:
                            lines.append(f"{indent}- **{label}**\n")
                
                elif instr_type == "OAuthForm" and isinstance(parameters, dict):
                    # OAuthForm: OAuth connection form
                    # Parameters: clientIdLabel, clientSecretLabel, connectButtonLabel, disconnectButtonLabel
                    client_id_label = parameters.get("clientIdLabel", "Client ID")
                    client_secret_label = parameters.get("clientSecretLabel", "Client Secret")
                    connect_label = parameters.get("connectButtonLabel", "Connect")
                    lines.append(f"{indent}- **OAuth Configuration**:\n")
                    lines.append(f"{indent}  - {client_id_label}\n")
                    lines.append(f"{indent}  - {client_secret_label}\n")
                    lines.append(f"{indent}  - Click '{connect_label}' to authenticate\n")
                
                elif instr_type == "Dropdown" and isinstance(parameters, dict):
                    # Dropdown: dropdown selection list
                    # Parameters: label, name, options, placeholder, isMultiSelect, required, defaultAllSelected
                    label = parameters.get("label", "")
                    options = parameters.get("options", [])
                    is_multi = parameters.get("isMultiSelect", False)
                    if label:
                        select_type = "multi-select" if is_multi else "select"
                        lines.append(f"{indent}- **{label}** ({select_type})\n")
                        if options and isinstance(options, list):
                            for opt in options[:5]:  # Show first 5 options
                                if isinstance(opt, dict):
                                    opt_text = opt.get("text", opt.get("key", ""))
                                    if opt_text:
                                        lines.append(f"{indent}  - {opt_text}\n")
                            if len(options) > 5:
                                lines.append(f"{indent}  - ... and {len(options) - 5} more options\n")
                
                elif instr_type == "InstallAgent" and isinstance(parameters, dict):
                    # InstallAgent: displays link to Azure portal sections for installation
                    # Parameters: linkType, policyDefinitionGuid, assignMode, dataCollectionRuleType
                    link_type = parameters.get("linkType", "")
                    if link_type:
                        # Map technical linkType names to user-friendly descriptions
                        link_descriptions = {
                            "InstallAgentOnWindowsVirtualMachine": "Install agent on Windows Virtual Machine",
                            "InstallAgentOnWindowsNonAzure": "Install agent on Windows (Non-Azure)",
                            "InstallAgentOnLinuxVirtualMachine": "Install agent on Linux Virtual Machine",
                            "InstallAgentOnLinuxNonAzure": "Install agent on Linux (Non-Azure)",
                            "OpenSyslogSettings": "Open Syslog settings",
                            "OpenCustomLogsSettings": "Open custom logs settings",
                            "OpenWaf": "Configure Web Application Firewall",
                            "OpenAzureFirewall": "Configure Azure Firewall",
                            "OpenMicrosoftAzureMonitoring": "Open Azure Monitoring",
                            "OpenFrontDoors": "Configure Azure Front Door",
                            "OpenCdnProfile": "Configure CDN Profile",
                            "AutomaticDeploymentCEF": "Automatic CEF deployment",
                            "OpenAzureInformationProtection": "Configure Azure Information Protection",
                            "OpenAzureActivityLog": "Configure Azure Activity Log",
                            "OpenIotPricingModel": "Configure IoT pricing",
                            "OpenPolicyAssignment": "Configure policy assignment",
                            "OpenAllAssignmentsBlade": "View all assignments",
                            "OpenCreateDataCollectionRule": "Create data collection rule"
                        }
                        description = link_descriptions.get(link_type, f"Install/configure: {link_type}")
                        lines.append(f"{indent}- **{description}**\n")
                
                elif instr_type == "ConnectionToggleButton" and isinstance(parameters, dict):
                    # ConnectionToggleButton: toggle button to connect/disconnect
                    # Parameters: connectLabel, disconnectLabel, name, disabled, isPrimary
                    connect_label = parameters.get("connectLabel", "Connect")
                    disconnect_label = parameters.get("disconnectLabel", "Disconnect")
                    lines.append(f"{indent}- Click '{connect_label}' to establish connection\n")
                
                elif instr_type == "InstructionStepsGroup" and isinstance(parameters, dict):
                    # InstructionStepsGroup: collapsible group of instructions
                    # Parameters: title, description, instructionSteps, canCollapseAllSections, expanded
                    group_title = parameters.get("title", "")
                    group_description = parameters.get("description", "")
                    group_steps = parameters.get("instructionSteps", [])
                    can_collapse = parameters.get("canCollapseAllSections", False)
                    
                    if group_title:
                        collapse_indicator = " (expandable)" if can_collapse else ""
                        lines.append(f"{indent}**{group_title}{collapse_indicator}**\n\n")
                    if group_description:
                        lines.append(f"{indent}{group_description}\n\n")
                    if group_steps:
                        nested_content = _format_instruction_steps_recursive(group_steps, indent_level + 1)
                        if nested_content:
                            lines.append(nested_content + "\n")
                
                elif instr_type == "ConfigureLogSettings" and isinstance(parameters, dict):
                    link_type = parameters.get("linkType", "")
                    lines.append(f"{indent}- Configure log settings: {link_type}\n")
                
                elif instr_type == "MSG" and isinstance(parameters, dict):
                    # Microsoft Security Graph items
                    msg_description = parameters.get("description", "")
                    items = parameters.get("items", [])
                    if msg_description:
                        lines.append(f"{indent}{msg_description}\n")
                    if items:
                        for item in items:
                            if isinstance(item, dict):
                                label = item.get("label", "")
                                if label:
                                    lines.append(f"{indent}  - {label}\n")
                
                elif instr_type in ["SecurityEvents", "WindowsSecurityEvents", "WindowsForwardedEvents", 
                                   "WindowsFirewallAma", "SysLogAma", "CefAma", "CiscoAsaAma"]:
                    # Data connector configuration types
                    lines.append(f"{indent}- Configure {instr_type} data connector\n")
                
                elif instr_type == "OmsDatasource" and isinstance(parameters, dict):
                    datasource = parameters.get("datasourceName", "")
                    if datasource:
                        lines.append(f"{indent}- Configure data source: {datasource}\n")
                
                elif instr_type == "OmsSolutions" and isinstance(parameters, dict):
                    solution = parameters.get("solutionName", "")
                    if solution:
                        lines.append(f"{indent}- Install solution: {solution}\n")
                
                elif instr_type == "SentinelResourceProvider" and isinstance(parameters, dict):
                    connector_kind = parameters.get("connectorKind", "")
                    title = parameters.get("title", connector_kind)
                    if title:
                        lines.append(f"{indent}- Connect {title}\n")
                
                elif instr_type == "DeployPushConnectorButton_test" and isinstance(parameters, dict):
                    label = parameters.get("label", "Deploy connector")
                    app_name = parameters.get("applicationDisplayName", "")
                    if label:
                        lines.append(f"{indent}- {label}\n")
                    if app_name:
                        lines.append(f"{indent}  Application: {app_name}\n")
                
                # UI-centric instruction types
                elif instr_type == "DataConnectorsGrid" and isinstance(parameters, dict):
                    # DataConnectorsGrid: displays a grid of data connectors
                    # Parameters: mapping, menuItems
                    lines.append(_format_data_connectors_grid(parameters, indent))
                
                elif instr_type == "ContextPane" and isinstance(parameters, dict):
                    # ContextPane: displays a contextual information pane
                    # Parameters: title, subtitle, contextPaneType, instructionSteps, label, isPrimary
                    lines.append(_format_context_pane(parameters, indent))
                
                elif instr_type == "GCPGrid":
                    # GCP-specific grid display
                    lines.append(_format_gcp_grid(parameters if isinstance(parameters, dict) else {}, indent))
                
                elif instr_type == "GCPContextPane":
                    # GCP-specific context pane
                    lines.append(_format_gcp_context_pane(parameters if isinstance(parameters, dict) else {}, indent))
                
                elif instr_type in ["AADDataTypes", "MCasDataTypes", "OfficeDataTypes"] and isinstance(parameters, dict):
                    # Data type selector for Microsoft services
                    lines.append(_format_data_type_selector(instr_type, parameters, indent))
                
                # For any other types, show basic info if available
                elif instr_type:
                    # For types we haven't explicitly handled, try to extract useful information
                    if isinstance(parameters, dict):
                        # Try to find useful text fields in order of preference
                        useful_text = None
                        for key in ['text', 'content', 'description', 'label', 'title', 'message']:
                            if key in parameters and isinstance(parameters[key], str) and parameters[key].strip():
                                useful_text = parameters[key].strip()
                                break
                        
                        if useful_text:
                            # Found useful text, display it
                            lines.append(f"{indent}{useful_text}\n")
                        else:
                            # No useful text found, provide a generic note
                            lines.append(f"{indent}> 📋 **Additional Configuration Step**: This connector includes a configuration step of type `{instr_type}`. Please refer to the Microsoft Sentinel portal for detailed configuration options for this step.\n")
        
        # Recursively process innerSteps if present (nested sub-steps)
        if isinstance(inner_steps, list) and inner_steps:
            inner_content = _format_instruction_steps_recursive(inner_steps, indent_level + 1)
            if inner_content:
                lines.append(inner_content)
        
        lines.append("\n")
    
    return "".join(lines).strip()


def format_permissions(permissions_json: str) -> str:
    """
    Parse and format permissions from JSON-encoded CSV field.
    
    Renders permissions based on the official Microsoft Sentinel data connector UI definitions:
    https://learn.microsoft.com/en-us/azure/sentinel/data-connector-ui-definitions-reference#permissions
    
    Args:
        permissions_json: JSON-encoded permissions object from CSV
        
    Returns:
        Formatted markdown string with permissions
    """
    if not permissions_json:
        return ""
    
    try:
        permissions = json.loads(permissions_json)
    except json.JSONDecodeError:
        # If it's not JSON, return as-is (backward compatibility)
        return permissions_json.replace('<br>', '\n').strip()
    
    if not isinstance(permissions, dict):
        return ""
    
    lines = []
    
    # Resource Provider permissions
    resource_providers = permissions.get("resourceProvider", [])
    if isinstance(resource_providers, list) and resource_providers:
        lines.append("**Resource Provider Permissions:**\n")
        for rp in resource_providers:
            if not isinstance(rp, dict):
                continue
            
            provider = rp.get("provider", "")
            provider_display = rp.get("providerDisplayName", "")
            scope = rp.get("scope", "Workspace")
            perms_text = rp.get("permissionsDisplayText", "")
            required_perms = rp.get("requiredPermissions", {})
            
            # Build permission description
            display_name = provider_display or provider
            if not display_name:
                continue
                
            perm_parts = []
            if isinstance(required_perms, dict):
                if required_perms.get("read"):
                    perm_parts.append("read")
                if required_perms.get("write"):
                    perm_parts.append("write")
                if required_perms.get("delete"):
                    perm_parts.append("delete")
                if required_perms.get("action"):
                    perm_parts.append("action")
            
            # Use permissionsDisplayText if available, otherwise build from requiredPermissions
            if perms_text:
                lines.append(f"- **{display_name}** ({scope}): {perms_text}\n")
            elif perm_parts:
                perms_desc = " and ".join(perm_parts) + " permission" + ("s" if len(perm_parts) > 1 else "")
                lines.append(f"- **{display_name}** ({scope}): {perms_desc} required.\n")
            else:
                lines.append(f"- **{display_name}** ({scope})\n")
    
    # Custom permissions
    customs = permissions.get("customs", [])
    if isinstance(customs, list) and customs:
        if lines:
            lines.append("\n")
        lines.append("**Custom Permissions:**\n")
        for custom in customs:
            if not isinstance(custom, dict):
                continue
            name = custom.get("name", "")
            description = custom.get("description", "")
            
            if name:
                if description:
                    lines.append(f"- **{name}**: {description}\n")
                else:
                    lines.append(f"- **{name}**\n")
    
    # Licenses
    licenses = permissions.get("licenses", [])
    if isinstance(licenses, list) and licenses:
        if lines:
            lines.append("\n")
        lines.append("**Licenses:**\n")
        # Map license codes to friendly names
        license_names = {
            "OfficeIRM": "Office Information Rights Management",
            "OfficeATP": "Office Advanced Threat Protection",
            "Office365": "Office 365",
            "AadP1P2": "Azure AD Premium P1/P2",
            "Mcas": "Microsoft Defender for Cloud Apps",
            "Aatp": "Microsoft Defender for Identity",
            "Mdatp": "Microsoft Defender for Endpoint",
            "Mtp": "Microsoft Threat Protection",
            "IoT": "Azure IoT"
        }
        for license in licenses:
            if isinstance(license, str):
                license_name = license_names.get(license, license)
                lines.append(f"- {license_name}\n")
    
    # Tenant permissions
    tenant = permissions.get("tenant", [])
    if isinstance(tenant, list) and tenant:
        if lines:
            lines.append("\n")
        lines.append("**Tenant Permissions:**\n")
        tenant_roles = ", ".join(tenant)
        lines.append(f"Requires {tenant_roles} on the workspace's tenant\n")
    
    return "".join(lines).strip()


# Display friendly names for content types
CONTENT_TYPE_DISPLAY_NAMES = {
    'analytic_rule': 'Analytic Rule',
    'custom_detection': 'ISOC Customer Detection',
    'hunting_query': 'Hunting Query',
    'workbook': 'Workbook',
    'defender_workbook': 'ISOC Workbook',
    'playbook': 'Playbook',
    'parser': 'Parser',
    'watchlist': 'Watchlist',
}

# Plural display names for content types
CONTENT_TYPE_PLURAL_NAMES = {
    'analytic_rule': 'Analytic Rules',
    'custom_detection': 'ISOC Customer Detections',
    'hunting_query': 'Hunting Queries',
    'workbook': 'Workbooks',
    'defender_workbook': 'ISOC Workbooks',
    'playbook': 'Playbooks',
    'parser': 'Parsers',
    'watchlist': 'Watchlists',
    'summary_rule': 'Summary Rules',
}

# URL-safe slugs for content type index files
CONTENT_TYPE_SLUGS = {
    'analytic_rule': 'analytic-rules',
    'custom_detection': 'defender-custom-detections',
    'hunting_query': 'hunting-queries',
    'workbook': 'workbooks',
    'defender_workbook': 'defender-workbooks',
    'playbook': 'playbooks',
    'parser': 'parsers',
    'watchlist': 'watchlists',
    'summary_rule': 'summary-rules',
}


def get_content_type_slug(content_type: str) -> str:
    """Get the URL-safe slug for a content type."""
    return CONTENT_TYPE_SLUGS.get(content_type, content_type.replace('_', '-') + 's')


def get_content_item_filename(content_id: str, content_name: str, solution_name: str, 
                              content_file: str = '', content_type: str = '') -> str:
    """
    Generate a unique filename for a content item page.
    Always includes solution name AND content name to avoid collisions.
    Some solutions reuse the same content_id for multiple different content items
    (e.g., same YAML file generates both analytic_rule and hunting_query, or
    duplicate items across different folders with the same ID).
    
    Truncates long filenames to stay within Windows MAX_PATH limits while
    preserving uniqueness by keeping the content_id (or a hash) at the end.
    
    Args:
        content_id: Unique ID of the content item (often a GUID)
        content_name: Display name of the content item
        solution_name: Name of the solution containing the item
        content_file: Path to the content file (used for uniqueness hash)
        content_type: Type of content (analytic_rule, hunting_query, etc.)
    """
    import hashlib
    
    sanitized_solution = sanitize_filename(solution_name)
    sanitized_name = sanitize_filename(content_name)
    
    # Windows MAX_PATH is 260, but we need room for directory path + .md extension
    # Keep filename under 150 characters for safety (path can be ~100 chars)
    MAX_FILENAME_LENGTH = 150
    
    # Always generate a uniqueness hash from all identifying fields
    # This handles: same ID different type, same ID different file, no ID at all
    hash_input = f"{solution_name}|{content_name}|{content_id}|{content_file}|{content_type}".encode('utf-8')
    uniqueness_hash = hashlib.md5(hash_input).hexdigest()[:8]
    
    if content_id:
        sanitized_id = sanitize_filename(content_id)
        # Include name, id, and uniqueness hash
        filename = f"{sanitized_solution}-{sanitized_name}-{sanitized_id}-{uniqueness_hash}"
    else:
        # For items without ID, use name and uniqueness hash
        filename = f"{sanitized_solution}-{sanitized_name}-{uniqueness_hash}"
    
    # Truncate if too long, preserving the unique suffix at the end
    if len(filename) > MAX_FILENAME_LENGTH:
        if content_id:
            # Keep the ID + hash part 
            id_part = f"-{sanitized_id}-{uniqueness_hash}"
            available = MAX_FILENAME_LENGTH - len(id_part)
            if available > 20:  # Ensure we keep some meaningful prefix
                filename = filename[:available] + id_part
            else:
                # ID is too long, use full hash instead
                full_hash = hashlib.md5(filename.encode('utf-8')).hexdigest()[:16]
                filename = filename[:MAX_FILENAME_LENGTH - 17] + f"-{full_hash}"
        else:
            # Hash is already included, just truncate preserving the hash
            hash_part = f"-{uniqueness_hash}"
            available = MAX_FILENAME_LENGTH - len(hash_part)
            filename = filename[:available] + hash_part
    
    return filename


def get_content_item_link(item: Dict[str, str], relative_path: str = "../content/", show_not_in_json: bool = False) -> str:
    """
    Generate a markdown link to a content item's documentation page.
    
    Args:
        item: Content item dictionary with content_id, content_name, solution_name, content_file, content_type
        relative_path: Relative path to content directory
        show_not_in_json: If True, show indicator for items not in Solution JSON
    
    Returns:
        Markdown formatted link like [Content Name](../content/filename.md)
        For parsers, links to the dedicated parser page in parsers/ instead.
    """
    content_id = item.get('content_id', '')
    content_name = item.get('content_name', 'Unknown')
    solution_name = item.get('solution_name', '')
    content_file = item.get('content_file', '')
    content_type = item.get('content_type', '')
    not_in_solution_json = item.get('not_in_solution_json', 'false')
    
    # Parsers have dedicated pages in parsers/ directory (not in content/)
    if content_type == 'parser':
        parser_filename = sanitize_anchor(content_name)
        # Compute path to parsers/ relative to the calling page's directory
        if "content/" in relative_path:
            parser_path = relative_path.replace("content/", "parsers/")
        else:
            # Caller is in content/ dir (relative_path="") or unknown location
            parser_path = "../parsers/"
        link = f"[{content_name}]({parser_path}{parser_filename}.md)"
        if show_not_in_json and not_in_solution_json == 'true':
            return f"{link} ⚠️"
        return link
    
    filename = get_content_item_filename(content_id, content_name, solution_name, content_file, content_type)
    
    # Add indicator if item was found by scanning but not in Solution JSON
    if show_not_in_json and not_in_solution_json == 'true':
        return f"[{content_name}]({relative_path}{filename}.md) ⚠️"
    return f"[{content_name}]({relative_path}{filename}.md)"


def generate_content_item_pages(content_items_by_solution: Dict[str, List[Dict[str, str]]],
                                 content_tables_mapping: Dict[str, List[Tuple[str, str]]],
                                 output_dir: Path,
                                 solutions_dir: Path = None,
                                 tables_reference: Dict[str, Dict[str, str]] = None,
                                 content_table_parser_mapping: Dict[str, Dict[str, str]] = None,
                                 parser_filter_fields: Dict[str, str] = None,
                                 connectors_reference: Dict[str, Dict[str, str]] = None,
                                 playbook_connectors_by_playbook: Dict[Tuple[str, str], List[Dict[str, str]]] = None) -> int:
    """
    Generate individual documentation pages for each content item.
    
    Args:
        content_items_by_solution: Dict mapping solution name to list of content items
        content_tables_mapping: Dict mapping content_key to list of (table, usage) tuples
        output_dir: Output directory for documentation
        solutions_dir: Path to Solutions directory for checking folder variants
        tables_reference: Dictionary of table metadata for transformations/ingestion API info
        content_table_parser_mapping: Dict mapping content_key -> table_name -> source_parser
        parser_filter_fields: Dict mapping parser_name (lowercase) -> filter_fields string
        connectors_reference: Dictionary of connector metadata for looking up solution names
    
    Returns:
        Number of pages generated
    """
    content_dir = output_dir / "content"
    content_dir.mkdir(parents=True, exist_ok=True)
    
    if tables_reference is None:
        tables_reference = {}
    if content_table_parser_mapping is None:
        content_table_parser_mapping = {}
    if parser_filter_fields is None:
        parser_filter_fields = {}
    if connectors_reference is None:
        connectors_reference = {}
    if playbook_connectors_by_playbook is None:
        playbook_connectors_by_playbook = {}
    
    pages_created = 0
    
    # Track generated filenames to handle collisions
    generated_filenames: Dict[str, int] = {}  # filename -> count of times used
    
    for solution_name, items in content_items_by_solution.items():
        for item in items:
            content_id = item.get('content_id', '')
            content_name = item.get('content_name', 'Unknown')
            content_type = item.get('content_type', 'unknown')
            
            # Skip parsers - they have dedicated pages in the parsers directory
            if content_type == 'parser':
                continue
            
            content_description = item.get('content_description', '')
            content_file = item.get('content_file', '')
            content_readme_file = item.get('content_readme_file', '')
            content_severity = item.get('content_severity', '')
            content_status = item.get('content_status', '')
            content_kind = item.get('content_kind', '')
            content_event_vendor = item.get('content_event_vendor', '')
            content_event_product = item.get('content_event_product', '')
            content_tactics = item.get('content_tactics', '')
            content_techniques = item.get('content_techniques', '')
            content_required_connectors = item.get('content_required_connectors', '')
            content_query_status = item.get('content_query_status', '')
            content_version = item.get('content_version', '')
            content_instance_id = item.get('content_instance_id', '')
            content_schema_version = item.get('content_schema_version', '')
            resource_type = item.get('resource_type', '')
            api_version = item.get('api_version', '')
            deployment_scope = item.get('deployment_scope', '')
            query_surface = item.get('query_surface', '')
            solution_folder = item.get('solution_folder', '')
            
            # Generate filename and handle collisions
            base_filename = get_content_item_filename(content_id, content_name, solution_name, content_file, content_type)
            if base_filename in generated_filenames:
                # Add counter suffix for collision - this shouldn't happen often with hash-based filenames
                generated_filenames[base_filename] += 1
                filename = f"{base_filename}-{generated_filenames[base_filename]}"
                print(f"  Warning: Filename collision for '{content_name}' ({content_type}) in {solution_name}, using suffix -{generated_filenames[base_filename]}")
            else:
                generated_filenames[base_filename] = 1
                filename = base_filename
            
            page_path = content_dir / f"{filename}.md"
            
            # Get content type display name
            type_display = CONTENT_TYPE_DISPLAY_NAMES.get(content_type, content_type.replace('_', ' ').title())
            
            # Get tables used by this content item
            content_key = get_content_item_key(item)
            tables_with_usage = content_tables_mapping.get(content_key, [])
            
            # Check if this content item uses any ASIM parsers
            uses_asim = any(is_asim_parser(t[0]) for t in tables_with_usage) if tables_with_usage else False
            
            # Get GitHub URL - prefer content_github_url from CSV, fall back to generated URL
            github_url = item.get('content_github_url', '') or get_content_item_github_url(item, solutions_dir)
            
            with page_path.open("w", encoding="utf-8") as f:
                # Title with ASIM badge if applicable
                title_prefix = f"{ASIM_BADGE_LARGE} " if uses_asim else ""
                f.write(f"# {title_prefix}{content_name}\n\n")
                
                # Browse navigation at top
                write_browse_section(f, 'content-page', "../")
                f.write("---\n\n")
                
                # Status banner if retired/deprecated
                if content_query_status in ('retired', 'deprecated', 'moved_or_replaced'):
                    status_display = content_query_status.replace('_', ' ').title()
                    f.write(f"> ⚠️ **{status_display}:** This content item has been {status_display.lower()}.\n\n")
                
                # Description
                if content_description:
                    # Clean up description - remove outer quotes if present
                    desc = content_description.strip()
                    if desc.startswith("'") and desc.endswith("'"):
                        desc = desc[1:-1]
                    if desc.startswith('"') and desc.endswith('"'):
                        desc = desc[1:-1]
                    f.write(f"{desc}\n\n")
                    description_source = item.get('content_description_source', '')
                    if description_source == 'related_legacy_workbook_catalog':
                        f.write(
                            "> *Description source: related legacy workbook catalog entry; "
                            "the companion workbook JSON is query-equivalent but nonidentical.*\n\n"
                        )
                    elif description_source == 'related_workbook_source':
                        f.write(
                            "> *Description source: related workbook source; "
                            "the companion workbook JSON is query-equivalent but nonidentical.*\n\n"
                        )
                
                # Metadata table
                f.write("| Attribute | Value |\n")
                f.write("|:----------|:------|\n")
                f.write(f"| **Type** | {type_display} |\n")
                # Don't link to solution page for GitHub Only or synthetic solution names (no page exists)
                if solution_name in ('GitHub Only', 'Standalone Content'):
                    f.write(f"| **Solution** | {solution_name} |\n")
                else:
                    f.write(f"| **Solution** | [{solution_name}](../solutions/{sanitize_filename(solution_name)}.md) |\n")
                
                if content_id:
                    f.write(f"| **ID** | `{content_id}` |\n")
                if content_instance_id:
                    f.write(f"| **Instance ID** | `{content_instance_id}` |\n")
                if content_version:
                    f.write(f"| **Content Version** | `{content_version}` |\n")
                if content_schema_version:
                    f.write(f"| **Schema Version** | `{content_schema_version}` |\n")
                if resource_type:
                    f.write(f"| **Resource Type** | `{resource_type}` |\n")
                if api_version:
                    f.write(f"| **API Version** | `{api_version}` |\n")
                if deployment_scope:
                    f.write(f"| **Deployment Scope** | {deployment_scope} |\n")
                if query_surface:
                    f.write(f"| **Query Surface** | {query_surface} |\n")
                
                if content_severity:
                    f.write(f"| **Severity** | {content_severity} |\n")
                
                if content_status:
                    f.write(f"| **Status** | {content_status} |\n")
                
                if content_kind:
                    f.write(f"| **Kind** | {content_kind} |\n")
                
                if content_tactics:
                    tactics_formatted = format_tactics(content_tactics)
                    f.write(f"| **Tactics** | {tactics_formatted} |\n")
                
                if content_techniques:
                    techniques_formatted = ', '.join(t.strip() for t in content_techniques.split(',') if t.strip())
                    f.write(f"| **Techniques** | {techniques_formatted} |\n")
                
                if content_required_connectors:
                    # Format connectors as links to connector pages
                    connector_ids = [c.strip() for c in content_required_connectors.split(',') if c.strip()]
                    connector_links = []
                    for conn_id in connector_ids:
                        conn_filename = sanitize_filename(conn_id)
                        connector_links.append(f"[{conn_id}](../connectors/{conn_filename}.md)")
                    connectors_formatted = ', '.join(connector_links)
                    f.write(f"| **Required Connectors** | {connectors_formatted} |\n")
                
                is_isoc = content_type in ("custom_detection", "defender_workbook")
                source_content_path = item.get('source_content_path', '')
                provenance_kind = item.get('provenance_kind', '')
                if is_isoc and provenance_kind == "converted":
                    source_id = item.get("source_content_id", "")
                    if source_content_path:
                        path = source_content_path.replace("\\", "/")
                        label = path.replace("|", "&#124;")
                        source = f"`{label}`"
                        if solution_folder:
                            repo_path = path if path.startswith("Solutions/") else f"Solutions/{solution_folder}/{path}"
                            source = f"[{label}](https://github.com/Azure/Azure-Sentinel/blob/master/{quote(repo_path)})"
                        f.write(f"| **Source** | {source} |\n")
                    elif source_id:
                        f.write(f"| **Source** | `{source_id}` |\n")
                if github_url:
                    label = "GitHub" if is_isoc else "Source"
                    f.write(f"| **{label}** | [View on GitHub]({github_url}) |\n")
                
                f.write("\n")

                legacy_metadata: Dict[str, Any] = {}
                legacy_metadata_raw = item.get('legacy_workbook_metadata', '')
                if legacy_metadata_raw:
                    try:
                        parsed_legacy_metadata = json.loads(legacy_metadata_raw)
                        if isinstance(parsed_legacy_metadata, dict):
                            legacy_metadata = parsed_legacy_metadata
                    except (TypeError, ValueError):
                        legacy_metadata = {}

                if legacy_metadata:
                    f.write("## Workbook Catalog Metadata\n\n")
                    f.write("| Attribute | Value |\n")
                    f.write("|:----------|:------|\n")
                    catalog_fields = [
                        ("Catalog Key", "workbookKey", False),
                        ("Title", "title", False),
                        ("Provider", "provider", False),
                        ("Version", "version", False),
                        ("Data Type Dependencies", "dataTypesDependencies", True),
                        ("Data Connector Dependencies", "dataConnectorsDependencies", True),
                        ("Logo", "logoFileName", False),
                        ("Preview Images", "previewImagesFileNames", True),
                    ]
                    for label, field, is_list in catalog_fields:
                        value = legacy_metadata.get(field, '')
                        if is_list and isinstance(value, list):
                            value = ", ".join(str(entry) for entry in value if str(entry).strip())
                        if value:
                            rendered = str(value).replace("|", "\\|")
                            f.write(f"| **{label}** | {rendered} |\n")
                    f.write("\n")

                alternative_sources: List[Dict[str, str]] = []
                alternative_sources_raw = item.get('alternative_content_sources', '')
                if alternative_sources_raw:
                    try:
                        parsed_sources = json.loads(alternative_sources_raw)
                        if isinstance(parsed_sources, list):
                            alternative_sources = [
                                source for source in parsed_sources
                                if isinstance(source, dict)
                            ]
                    except (TypeError, ValueError):
                        alternative_sources = []
                if alternative_sources:
                    f.write("## Alternative Source Locations\n\n")
                    for source in sorted(
                        alternative_sources,
                        key=lambda entry: (entry.get('path', ''), entry.get('url', '')),
                    ):
                        path = str(source.get('path', '') or source.get('url', '')).strip()
                        url = str(source.get('url', '') or '').strip()
                        if not path:
                            continue
                        relationship = source.get('relationship', '')
                        if relationship == 'exact_parsed_json':
                            relationship_label = "Exact parsed-JSON copy"
                        elif relationship == 'query_equivalent_nonidentical':
                            relationship_label = "Query-equivalent, nonidentical companion"
                        else:
                            relationship_label = "Exact parsed-JSON copy"
                        detail = str(source.get('evidence', '') or '').strip()
                        if url:
                            rendered = f"- [{path}]({url}) — **{relationship_label}**"
                        else:
                            rendered = f"- `{path}` — **{relationship_label}**"
                        if detail:
                            rendered += f": {detail}"
                        f.write(f"{rendered}\n")
                    f.write("\n")

                if not is_isoc and (provenance_kind or source_content_path):
                    f.write("## Content Provenance\n\n")
                    f.write("| Evidence | Value |\n")
                    f.write("|:---------|:------|\n")
                    if provenance_kind:
                        f.write(f"| **Provenance** | {provenance_kind} |\n")
                    if source_content_path:
                        source_type = item.get('source_content_type', '')
                        source_id = item.get('source_content_id', '')
                        source_value = f"`{source_content_path}`"
                        if source_type:
                            source_value += f" ({source_type})"
                        if source_id:
                            source_value += f" — ID `{source_id}`"
                        f.write(f"| **Source Content** | {source_value} |\n")
                    f.write("\n")

                # Add footnote explaining "Not listed" status for items discovered by file scanning only
                not_in_solution_json = item.get('not_in_solution_json', 'false')
                if not_in_solution_json == 'true':
                    f.write("> ⚠️ **Not listed in Solution JSON:** This content item was discovered by scanning the solution folder but is not included in the official Solution JSON file. It may be a legacy item, under development, or excluded from the official solution package.\n\n")
                
                # Tables section - using standardized tables table with Selection Criteria
                if tables_with_usage:
                    # Separate ASIM parsers from regular tables
                    asim_parsers_used = [(t, u) for t, u in tables_with_usage if is_asim_parser(t)]
                    regular_tables_used = [(t, u) for t, u in tables_with_usage if not is_asim_parser(t)]
                    
                    # ASIM Parsers section
                    if asim_parsers_used:
                        f.write(f"## {ASIM_ICON} ASIM Parsers Used\n\n")
                        f.write("This content item uses ASIM (Advanced Security Information Model) parsers for normalized data:\n\n")
                        for parser, _ in sorted(set(asim_parsers_used), key=lambda x: x[0]):
                            parser_link = format_table_link(parser, "../tables/")
                            fields = item.get("_table_fields", {}).get(parser.lower(), [])
                            suffix = f": {escape(', '.join(fields), quote=False)}" if fields else ""
                            f.write(f"- {parser_link}{suffix}\n")
                        f.write("\n")
                    
                    # Regular Tables section
                    if regular_tables_used:
                        content_filter_fields = item.get('content_filter_fields', '')
                        tables_list = sorted(set(t for t, _ in regular_tables_used))
                        
                        # Merge parser filter_fields for tables that came from parsers
                        table_parser_map = content_table_parser_mapping.get(content_key, {})
                        merged_filter_fields = content_filter_fields
                        for table in tables_list:
                            source_parser = table_parser_map.get(table, '')
                            if source_parser:
                                parser_ff = parser_filter_fields.get(source_parser.lower(), '')
                                if parser_ff:
                                    # Merge parser filter_fields with content's own filter_fields
                                    if merged_filter_fields:
                                        merged_filter_fields = merged_filter_fields + " | " + parser_ff
                                    else:
                                        merged_filter_fields = parser_ff
                        
                        f.write("## Tables Used\n\n")
                        f.write("This content item queries data from the following tables:\n\n")
                        
                        write_tables_table(f, tables_list, tables_reference, "../tables/", merged_filter_fields,
                                          include_transforms=True, include_ingestion_api=True,
                                          table_fields=item.get("_table_fields"))
                
                # Associated Connectors (for standalone/GitHub Only content items)
                content_source = item.get('content_source', 'Solution')
                if content_source in ('Standalone', 'GitHub Only'):
                    associated_connectors = item.get('associated_connectors', '')
                    associated_solutions = item.get('associated_solutions', '')
                    if associated_connectors:
                        f.write("## Associated Connectors\n\n")
                        f.write("The following connectors provide data for this content item:\n\n")
                        
                        connector_list = [c.strip() for c in associated_connectors.split(',') if c.strip()]
                        solution_list = [s.strip() for s in associated_solutions.split(',') if s.strip()] if associated_solutions else []
                        
                        f.write("| Connector | Solution |\n")
                        f.write("|:----------|:---------|\n")
                        for connector in connector_list:
                            # Each connector links to its connector page
                            connector_link = f"[{connector}](../connectors/{sanitize_filename(connector)}.md)"
                            # Look up solution_name from connectors_reference
                            solution_name_for_conn = ''
                            if connector in connectors_reference:
                                solution_name_for_conn = connectors_reference[connector].get('solution_name', '')
                            if solution_name_for_conn:
                                solution_link = format_solution_link_with_legacy(solution_name_for_conn, connector, connectors_reference, "../solutions/")
                                f.write(f"| {connector_link} | {solution_link} |\n")
                            else:
                                f.write(f"| {connector_link} | |\n")
                        f.write("\n")
                        
                        # List unique solutions separately with legacy markers
                        if solution_list:
                            f.write("**Solutions:** ")
                            solution_links = []
                            for s in solution_list:
                                # Find connectors for this solution - check if any are deprecated
                                solution_connectors = [c for c in connector_list
                                                       if connectors_reference.get(c, {}).get('solution_name', '') == s]
                                # Use the first deprecated connector, or first connector if none deprecated
                                connector_for_legacy = ''
                                for c in solution_connectors:
                                    if is_connector_deprecated(c, connectors_reference):
                                        connector_for_legacy = c
                                        break
                                if not connector_for_legacy and solution_connectors:
                                    connector_for_legacy = solution_connectors[0]
                                link = format_solution_link_with_legacy(s, connector_for_legacy, connectors_reference, "../solutions/")
                                solution_links.append(link)
                            f.write(", ".join(solution_links))
                            f.write("\n\n")
                
                # Logic App Connectors section for playbooks
                if content_type == 'playbook':
                    pb_connectors = playbook_connectors_by_playbook.get(
                        (solution_folder or '', content_file or ''), []
                    )
                    if pb_connectors:
                        f.write("## Logic App Connectors\n\n")
                        f.write(f"This playbook uses **{len(pb_connectors)}** Logic App connector"
                                f"{'s' if len(pb_connectors) != 1 else ''} / built-in action"
                                f"{'s' if len(pb_connectors) != 1 else ''}:\n\n")
                        f.write("| Connector / Action | Type | Connections | Actions |\n")
                        f.write("|:-------------------|:-----|:-----------:|:-------:|\n")
                        # Sort: managed first, then custom, then builtin, then by name
                        def _pbc_sort_key(r):
                            k = r.get('api_kind') or ''
                            kind_rank = {'managedApi': 0, 'customApi': 1, 'builtin': 2}.get(k, 3)
                            return (kind_rank, (r.get('api_name') or '').lower())
                        sorted_pbcs = sorted(pb_connectors, key=_pbc_sort_key)
                        for r in sorted_pbcs:
                            api_name = r.get('api_name', '')
                            api_kind = r.get('api_kind', '')
                            if api_kind == 'managedApi':
                                kind_label = 'Managed'
                            elif api_kind == 'customApi':
                                kind_label = 'Custom'
                            elif api_kind == 'builtin':
                                kind_label = 'Built-in'
                            else:
                                kind_label = api_kind or '-'
                            count = r.get('connection_count', '') or '0'
                            action_count = r.get('action_count', '') or '0'
                            # Link the connector / action name to its per-connector page
                            # under ../logic-apps/. Fall back to plain code if api_name or
                            # api_kind is empty (shouldn't happen, defensive).
                            if api_name and api_kind:
                                la_slug = _logic_apps_page_filename(api_name, api_kind)
                                api_cell = f"[`{api_name}`](../logic-apps/{la_slug}.md)"
                            else:
                                api_cell = f"`{api_name}`"
                            f.write(f"| {api_cell} | {kind_label} | {count} | {action_count} |\n")
                        f.write("\n")

                        # Per-connector action parameter details (URLs, paths, etc.)
                        # Render as a separate sub-heading + table per connector so that
                        # each action's parameters are clearly attributed and easy to scan.
                        params_blocks = []
                        kind_label_map = {'managedApi': 'Managed', 'customApi': 'Custom', 'builtin': 'Built-in'}
                        endpoint_keys = ('uri', 'path', 'pathTemplate')
                        other_keys = ('functionId', 'workflowId', 'apiManagementName', 'operationId', 'triggerName')
                        for r in sorted_pbcs:
                            params_raw = r.get('parameters') or ''
                            if not params_raw:
                                continue
                            try:
                                params_list = json.loads(params_raw) if isinstance(params_raw, str) else params_raw
                            except (ValueError, TypeError):
                                continue
                            if not isinstance(params_list, list) or not params_list:
                                continue
                            api_name = r.get('api_name', '')
                            api_kind = r.get('api_kind', '')
                            kind_label = kind_label_map.get(api_kind, api_kind or '-')
                            rows: List[str] = []
                            for p in params_list:
                                if not isinstance(p, dict):
                                    continue
                                action = p.get('action', '') or '—'
                                method = p.get('method', '') or '—'
                                # Endpoint: first non-empty of uri / path / pathTemplate
                                endpoint = ''
                                for k in endpoint_keys:
                                    v = p.get(k)
                                    if v:
                                        endpoint = str(v)
                                        break
                                endpoint_cell = f"`{endpoint}`" if endpoint else '—'
                                # Other params
                                other_parts = [f"{k}=`{p[k]}`" for k in other_keys if p.get(k)]
                                other_cell = '<br>'.join(other_parts) if other_parts else '—'
                                rows.append(
                                    f"| {action} | {method} | {endpoint_cell} | {other_cell} |"
                                )
                            if not rows:
                                continue
                            block = [
                                f"#### [`{api_name}`](../logic-apps/{_logic_apps_page_filename(api_name, api_kind)}.md) ({kind_label})",
                                "",
                                "| Action | Method | Endpoint | Other |",
                                "|:-------|:-------|:---------|:------|",
                                *rows,
                            ]
                            params_blocks.append('\n'.join(block))
                        if params_blocks:
                            f.write("<details><summary>Action parameters (URLs, paths, function IDs)</summary>\n\n")
                            for blk in params_blocks:
                                f.write(blk + "\n\n")
                            f.write("</details>\n\n")

                # Additional Documentation section for playbooks (embedded README content)
                if content_type == 'playbook' and content_readme_file and solution_folder and solutions_dir:
                    readme_content, readme_github_url = get_playbook_readme_content(
                        solution_folder, content_readme_file, solutions_dir
                    )
                    if readme_content:
                        f.write("## Additional Documentation\n\n")
                        # Clean up README content - remove the title if it matches playbook name
                        lines = readme_content.strip().split('\n')
                        # Skip first line if it's a title that matches the playbook name
                        if lines and lines[0].strip().startswith('#'):
                            first_title = lines[0].strip().lstrip('#').strip()
                            if first_title.lower() == content_name.lower() or content_name.lower() in first_title.lower():
                                lines = lines[1:]
                        
                        # Include the README content (limit to reasonable size)
                        readme_text = '\n'.join(lines).strip()
                        if len(readme_text) > 5000:
                            readme_text = readme_text[:5000].rsplit('\n', 1)[0] + '\n\n*[Content truncated...]*'
                        
                        f.write(f"> 📄 *Source: [{content_readme_file}]({readme_github_url})*\n\n")
                        f.write(readme_text)
                        f.write("\n\n")
                
                # Navigation footer - link to type-specific index
                type_plural = CONTENT_TYPE_PLURAL_NAMES.get(content_type, content_type.replace('_', ' ').title())
                type_slug = get_content_type_slug(content_type)
                
                f.write("---\n\n")
                write_browse_section(f, 'content-item-page', "../", 
                                    content_type_plural=type_plural, 
                                    content_type_slug=type_slug, 
                                    solution_name=solution_name)
            
            pages_created += 1
    
    return pages_created


def generate_content_type_letter_page(content_type: str, letter: str, items: List[Dict[str, str]], 
                                      output_dir: Path, all_letters: List[str]) -> None:
    """
    Generate a letter-specific page for a content type (e.g., analytic-rules-a.md).
    
    Args:
        content_type: The content type (e.g., 'analytic_rule')
        letter: The letter for this page (e.g., 'A')
        items: List of content items starting with this letter
        output_dir: Output directory
        all_letters: All available letters for navigation
    """
    type_name = CONTENT_TYPE_PLURAL_NAMES.get(content_type, content_type.replace('_', ' ').title())
    type_slug = get_content_type_slug(content_type)
    
    # Content index files go in the content/ folder
    content_dir = output_dir / "content"
    content_dir.mkdir(parents=True, exist_ok=True)
    # Use 'other' for filename when letter is '#' (non-alphabetic items)
    file_letter = 'other' if letter == '#' else letter.lower()
    page_path = content_dir / f"{type_slug}-{file_letter}.md"
    
    with page_path.open("w", encoding="utf-8") as f:
        f.write(f"# {type_name} - {letter}\n\n")
        f.write(f"**{len(items)} {type_name.lower()}** starting with '{letter}'.\n\n")
        
        # Navigation header
        write_browse_section(f, 'content-type-letter-header', "../", 
                            type_name=type_name, type_slug=type_slug)
        f.write("---\n\n")
        
        # Letter navigation
        f.write("**Jump to letter:** ")
        letter_links = []
        for l in all_letters:
            link_letter = 'other' if l == '#' else l.lower()
            if l == letter:
                letter_links.append(f"**{l}**")
            else:
                letter_links.append(f"[{l}]({type_slug}-{link_letter}.md)")
        f.write(" | ".join(letter_links))
        f.write("\n\n")
        
        # Source legend at top of table
        f.write("> **Source:** 📦 Solution | 📄 Standalone | 🔗 GitHub Only\n\n")
        
        # Table header varies by content type - Source column uses icon+text format
        if content_type == 'analytic_rule':
            f.write("| Name | Severity | Source |\n")
            f.write("|:-----|:---------|:-------|\n")
        elif content_type == 'hunting_query':
            f.write("| Name | Tactics | Source |\n")
            f.write("|:-----|:--------|:-------|\n")
        elif content_type == 'workbook':
            f.write("| Name | Description | Source |\n")
            f.write("|:-----|:------------|:-------|\n")
        else:
            f.write("| Name | Source |\n")
            f.write("|:-----|:-------|\n")
        
        for item in sorted(items, key=lambda x: x.get('content_name', '').lower()):
            content_name = item.get('content_name', 'Unknown')
            solution_name = item.get('solution_name', '') or ''
            content_source = item.get('content_source', 'Solution')
            
            # Source display: icon + solution name (as link) or just icon + source type
            source_icon = {
                'Solution': '📦',
                'Standalone': '📄',
                'GitHub Only': '🔗',
            }.get(content_source, '')
            
            # Generate link to content page (content pages are in the same folder)
            content_link = get_content_item_link(item, "", show_not_in_json=True)
            
            # Build source column: icon + solution name (linked if solution exists, plain text otherwise)
            if solution_name and content_source == 'Solution':
                source_display = f"{source_icon} [{solution_name}](../solutions/{sanitize_filename(solution_name)}.md)"
            elif solution_name and content_source == 'Standalone':
                source_display = f"{source_icon} {solution_name}"
            else:
                source_display = f"{source_icon} {content_source}"
            
            if content_type == 'analytic_rule':
                severity = item.get('content_severity', '-') or '-'
                f.write(f"| {content_link} | {severity} | {source_display} |\n")
            elif content_type == 'hunting_query':
                tactics = format_tactics(item.get('content_tactics', '-')) or '-'
                f.write(f"| {content_link} | {tactics} | {source_display} |\n")
            elif content_type == 'workbook':
                description = format_content_description(
                    item.get('content_description', '')
                )
                f.write(f"| {content_link} | {description} | {source_display} |\n")
            else:
                f.write(f"| {content_link} | {source_display} |\n")
        
        f.write("\n")
        
        # Add footnote if any items have status flags
        has_unlisted = any(item.get('not_in_solution_json', 'false') == 'true' for item in items)
        if has_unlisted:
            f.write("> ⚠️ Items marked with ⚠️ are not listed in their Solution JSON file. They were discovered by scanning solution folders.\n\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'content-type-letter', "../", 
                            type_name=type_name, type_slug=type_slug)


def generate_content_type_index(content_type: str, items: List[Dict[str, str]], 
                                output_dir: Path, use_letter_pages: bool = False) -> None:
    """
    Generate an index page for a specific content type.
    
    Args:
        content_type: The content type (e.g., 'analytic_rule')
        items: List of all content items of this type
        output_dir: Output directory
        use_letter_pages: If True, create separate pages per letter (for large types)
    """
    type_name = CONTENT_TYPE_PLURAL_NAMES.get(content_type, content_type.replace('_', ' ').title())
    type_slug = get_content_type_slug(content_type)
    
    # Content index files go in the content/ folder
    content_dir = output_dir / "content"
    page_path = content_dir / f"{type_slug}.md"
    
    # Group by first letter
    by_letter: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for item in items:
        name = item.get('content_name', 'Unknown')
        first_letter = name[0].upper() if name else '#'
        if first_letter.isalpha():
            by_letter[first_letter].append(item)
        else:
            by_letter['#'].append(item)
    
    letters = sorted(by_letter.keys())
    
    # Generate letter pages if needed
    if use_letter_pages:
        for letter in letters:
            generate_content_type_letter_page(content_type, letter, by_letter[letter], output_dir, letters)
    
    with page_path.open("w", encoding="utf-8") as f:
        f.write(f"# {type_name}\n\n")
        
        # Add browse section at top
        write_browse_section(f, 'content-type', "../")
        f.write("---\n\n")
        
        # Add intro paragraph based on content type
        type_intros = {
            'analytic_rule': "Analytic rules are the core detection mechanism in Microsoft Sentinel. They run scheduled queries against your data to identify security threats, anomalies, and suspicious activities. When a rule's conditions are met, it generates alerts that can trigger incidents for investigation. [Learn more](https://learn.microsoft.com/azure/sentinel/detect-threats-built-in)",
            'hunting_query': "Hunting queries enable proactive threat hunting by security analysts. Unlike analytic rules that run automatically, hunting queries are designed for manual investigation to uncover hidden threats, explore suspicious patterns, and identify indicators of compromise that automated detection may have missed. [Learn more](https://learn.microsoft.com/azure/sentinel/hunting)",
            'playbook': "Playbooks are automated workflows built on Azure Logic Apps that respond to alerts and incidents. They can perform actions such as enriching alerts with threat intelligence, isolating compromised devices, blocking malicious IPs, notifying stakeholders, or creating tickets in external systems. [Learn more](https://learn.microsoft.com/azure/sentinel/automate-responses-with-playbooks)",
            'workbook': "Workbooks are interactive dashboards that visualize security data from Microsoft Sentinel. They combine charts, tables, and text to provide insights into your security posture, help monitor key metrics, and support investigation with drill-down capabilities. [Learn more](https://learn.microsoft.com/azure/sentinel/monitor-your-data)",
            'parser': "Parsers are KQL functions that normalize and transform raw log data into a consistent format. They extract fields, standardize naming conventions, and prepare data for use by analytic rules, hunting queries, and workbooks. [Learn more](https://learn.microsoft.com/azure/sentinel/normalization)",
            'watchlist': "Watchlists are reference data tables that you can import into Microsoft Sentinel and use in queries and analytic rules. They are useful for storing lists of high-value assets, VIP users, known malicious indicators, or approved IP addresses for allowlisting. [Learn more](https://learn.microsoft.com/azure/sentinel/watchlists)",
            'summary_rule': "Summary rules aggregate and summarize data over time, creating pre-computed results that improve query performance. They are useful for creating dashboards with historical trends or analyzing large volumes of data efficiently. [Learn more](https://learn.microsoft.com/azure/sentinel/summary-rules)",
        }
        
        intro = type_intros.get(content_type, '')
        if intro:
            f.write(f"{intro}\n\n")
        
        f.write(f"**{len(items)} {type_name.lower()}** across all Microsoft Sentinel solutions.\n\n")
        
        # Letter navigation
        f.write("**Jump to:** ")
        if use_letter_pages:
            letter_links = []
            for letter in letters:
                link_letter = 'other' if letter == '#' else letter.lower()
                letter_links.append(f"[{letter}]({type_slug}-{link_letter}.md)")
            f.write(" | ".join(letter_links))
        else:
            f.write(" | ".join(f"[{letter}](#{letter.lower()})" for letter in letters))
        f.write("\n\n")
        
        if use_letter_pages:
            # Summary table showing letter counts and links
            f.write("| Letter | Count |\n")
            f.write("|:-------|------:|\n")
            for letter in letters:
                link_letter = 'other' if letter == '#' else letter.lower()
                count = len(by_letter[letter])
                f.write(f"| [{letter}]({type_slug}-{link_letter}.md) | {count} |\n")
            f.write("\n")
        else:
            # Source legend at top
            f.write("> **Source:** 📦 Solution | 📄 Standalone | 🔗 GitHub Only\n\n")
            
            # Full listing with separate tables per letter
            for letter in letters:
                f.write(f"## {letter}\n\n")
                
                # Table header varies by content type - Source column uses icon+text format
                if content_type == 'analytic_rule':
                    f.write("| Name | Severity | Source |\n")
                    f.write("|:-----|:---------|:-------|\n")
                elif content_type == 'hunting_query':
                    f.write("| Name | Tactics | Source |\n")
                    f.write("|:-----|:--------|:-------|\n")
                elif content_type == 'workbook':
                    f.write("| Name | Description | Source |\n")
                    f.write("|:-----|:------------|:-------|\n")
                else:
                    f.write("| Name | Source |\n")
                    f.write("|:-----|:-------|\n")
                
                for item in sorted(by_letter[letter], key=lambda x: x.get('content_name', '').lower()):
                    content_name = item.get('content_name', 'Unknown')
                    solution_name = item.get('solution_name', '') or ''
                    content_source = item.get('content_source', 'Solution')
                    
                    # Source display: icon + solution name (as link) or just icon + source type
                    source_icon = {
                        'Solution': '📦',
                        'Standalone': '📄',
                        'GitHub Only': '🔗',
                    }.get(content_source, '')
                    
                    # Generate link to content page (content pages are in the same folder)
                    content_link = get_content_item_link(item, "", show_not_in_json=True)
                    
                    # Build source column: icon + solution name (linked if solution exists, plain text otherwise)
                    if solution_name and content_source == 'Solution':
                        source_display = f"{source_icon} [{solution_name}](../solutions/{sanitize_filename(solution_name)}.md)"
                    elif solution_name and content_source == 'Standalone':
                        source_display = f"{source_icon} {solution_name}"
                    else:
                        source_display = f"{source_icon} {content_source}"
                    
                    if content_type == 'analytic_rule':
                        severity = item.get('content_severity', '-') or '-'
                        f.write(f"| {content_link} | {severity} | {source_display} |\n")
                    elif content_type == 'hunting_query':
                        tactics = format_tactics(item.get('content_tactics', '-')) or '-'
                        f.write(f"| {content_link} | {tactics} | {source_display} |\n")
                    elif content_type == 'workbook':
                        description = format_content_description(
                            item.get('content_description', '')
                        )
                        f.write(f"| {content_link} | {description} | {source_display} |\n")
                    else:
                        f.write(f"| {content_link} | {source_display} |\n")
                
                f.write("\n")
            
            # Add footnote if any items have status flags
            has_unlisted = any(item.get('not_in_solution_json', 'false') == 'true' for item in items)
            if has_unlisted:
                f.write("> ⚠️ Items marked with ⚠️ are not listed in their Solution JSON file. They were discovered by scanning solution folders.\n\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'content-type', "../")
    
    print(f"Generated {type_name.lower()} index: {page_path}")


def generate_content_index(content_items_by_solution: Dict[str, List[Dict[str, str]]],
                           output_dir: Path) -> None:
    """
    Generate the main content index page and type-specific sub-indexes.
    
    Creates:
    - content-index.md: Main index with overview and links to type indexes
    - analytic-rules.md + analytic-rules-a.md, etc.: Analytic rules with letter pages
    - hunting-queries.md: Hunting queries index
    - playbooks.md: Playbooks index
    - workbooks.md: Workbooks index
    - parsers.md: Parsers index
    - watchlists.md: Watchlists index
    
    Args:
        content_items_by_solution: Dict mapping solution name to list of content items
        output_dir: Output directory for documentation
    """
    # Content index goes in the content/ folder
    content_dir = output_dir / "content"
    index_path = content_dir / "content-index.md"
    
    # Flatten and group all content items by type
    content_by_type: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for solution_name, items in content_items_by_solution.items():
        for item in items:
            content_type = item.get('content_type', 'unknown')
            content_by_type[content_type].append(item)
    
    # Count totals
    total_items = sum(len(items) for items in content_by_type.values())
    
    # Generate type-specific index pages
    type_order = ['analytic_rule', 'custom_detection', 'hunting_query', 'playbook', 'workbook', 'defender_workbook', 'parser', 'watchlist', 'summary_rule']
    
    for content_type in type_order:
        items = content_by_type.get(content_type, [])
        if not items:
            continue
        
        # Skip parser type - it's covered by the comprehensive parsers/parsers-index.md
        if content_type == 'parser':
            continue
        
        # Use letter pages for large types (analytic rules, hunting queries)
        use_letter_pages = content_type in ('analytic_rule',) and len(items) > 500
        generate_content_type_index(content_type, items, output_dir, use_letter_pages)
    
    # Generate main content index
    with index_path.open("w", encoding="utf-8") as f:
        f.write("# Microsoft Sentinel Content Index\n\n")
        f.write("Content items are the security artifacts that provide value from the data collected by Microsoft Sentinel. ")
        f.write("They include analytics rules for detecting threats, hunting queries for proactive investigation, ")
        f.write("playbooks for automated response and remediation, workbooks for interactive dashboards, ")
        f.write("and parsers for data normalization.\n\n")
        
        # Navigation
        write_browse_section(f, 'content', "../")
        f.write("---\n\n")
        
        # Summary count
        f.write(f"**{total_items:,} content items** across all Microsoft Sentinel solutions. ")
        f.write(f"See [📊 Statistics](../statistics.md) for detailed breakdowns by type and source.\n\n")
        
        f.write("---\n\n")
        
        # Overview
        f.write(f"Content is organized by type. Click on a content type below to browse all items of that type.\n\n")
        
        # Summary by type with links to sub-indexes
        f.write("| Content Type | Count | Description |\n")
        f.write("|:-------------|------:|:------------|\n")
        
        type_descriptions = {
            'analytic_rule': 'Detection rules for identifying security threats. [Learn more](https://learn.microsoft.com/azure/sentinel/detect-threats-built-in)',
            'custom_detection': 'Defender XDR custom detection rules inventoried from XDR source payloads; authored status and source conversion evidence are shown per item.',
            'hunting_query': 'Proactive threat hunting queries. [Learn more](https://learn.microsoft.com/azure/sentinel/hunting)',
            'playbook': 'Automated response and remediation workflows. [Learn more](https://learn.microsoft.com/azure/sentinel/automate-responses-with-playbooks)',
            'workbook': 'Interactive dashboards and reports. [Learn more](https://learn.microsoft.com/azure/sentinel/monitor-your-data)',
            'defender_workbook': 'Defender XDR workbooks with tenant-scoped identity, nested advanced-hunting queries, and package evidence.',
            'parser': 'Data normalization and transformation functions. [Learn more](https://learn.microsoft.com/azure/sentinel/normalization)',
            'watchlist': 'Reference data lists for enrichment and filtering. [Learn more](https://learn.microsoft.com/azure/sentinel/watchlists)',
            'summary_rule': 'Rules for aggregating and summarizing data. [Learn more](https://learn.microsoft.com/azure/sentinel/summary-rules)',
        }
        
        for content_type in type_order:
            if content_type in content_by_type:
                type_name = CONTENT_TYPE_PLURAL_NAMES.get(content_type, content_type.replace('_', ' ').title())
                type_slug = get_content_type_slug(content_type)
                count = len(content_by_type[content_type])
                description = type_descriptions.get(content_type, '')
                # Parser links to parsers-index.md which is more comprehensive
                if content_type == 'parser':
                    f.write(f"| [{type_name}](../parsers/parsers-index.md) | {count}* | {description} |\n")
                else:
                    f.write(f"| [{type_name}]({type_slug}.md) | {count} | {description} |\n")
        
        # Add any other types not in the order list
        for content_type in sorted(content_by_type.keys()):
            if content_type not in type_order:
                type_name = CONTENT_TYPE_PLURAL_NAMES.get(content_type, content_type.replace('_', ' ').title())
                count = len(content_by_type[content_type])
                f.write(f"| {type_name} | {count} | |\n")
        
        f.write("\n")
        f.write("\\* *Parser count shows solution parsers only. The [Parsers Index](../parsers/parsers-index.md) includes additional legacy and discovered parsers.*\n\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'content', "../")
    
    print(f"Generated content index: {index_path}")


def generate_index_page(solutions: Dict[str, List[Dict[str, str]]], output_dir: Path,
                       content_items_by_solution: Dict[str, List[Dict[str, str]]] = None,
                       tables_count: int = None,
                       tables_in_solutions: int = None,
                       content_tables_mapping: Dict[str, List[Tuple[str, str]]] = None) -> None:
    """Generate the main index page with table of all solutions.
    
    Args:
        solutions: Dictionary mapping solution name to list of connector entries
        output_dir: Output directory for documentation
        content_items_by_solution: Dictionary mapping solution name to list of content items
        tables_count: Total number of tables (from tables_map)
        tables_in_solutions: Number of tables linked to solutions via connectors
        content_tables_mapping: Dictionary mapping content_key to list of (table_name, usage) tuples
    """
    if content_items_by_solution is None:
        content_items_by_solution = {}
    if content_tables_mapping is None:
        content_tables_mapping = {}
    
    index_path = output_dir / "solutions-index.md"
    
    with index_path.open("w", encoding="utf-8") as f:
        f.write("# Microsoft Sentinel Solutions Index\n\n")
        f.write("Microsoft Sentinel Solutions are packaged content bundles that provide out-of-the-box ")
        f.write("integration with various data sources and security products. Each Solution can include ")
        f.write("data connectors for data ingestion, analytics rules for threat detection, hunting queries ")
        f.write("for proactive threat hunting, workbooks for visualization, playbooks for automated ")
        f.write("response, and other content types.\n\n")
        
        f.write("📚 **Learn more:** [Deploy Microsoft Sentinel solutions](https://learn.microsoft.com/azure/sentinel/sentinel-solutions-deploy)\n\n")
        
        # Add navigation to other indexes
        write_browse_section(f, 'solutions', "")
        f.write("---\n\n")
        
        # Count solutions with connectors (solutions that have at least one REAL connector - not discovered)
        # A "real" connector is one that is in the Solution JSON, not just discovered in the folder
        solutions_with_connectors = 0
        for connectors in solutions.values():
            # A solution has a real connector if at least one of its rows has a non-empty connector_id
            # AND that connector is NOT discovered (not_in_solution_json != 'true')
            has_real_connector = False
            for conn in connectors:
                connector_id = conn.get('connector_id', '')
                not_in_json = conn.get('not_in_solution_json', 'false')
                # Handle both empty strings and 'nan' string values
                if connector_id and str(connector_id).strip() and str(connector_id).strip().lower() != 'nan':
                    # Only count as real connector if it's in the Solution JSON
                    if not_in_json != 'true':
                        has_real_connector = True
                        break
            if has_real_connector:
                solutions_with_connectors += 1
        
        # Build a set of unpublished solutions
        unpublished_solutions: Set[str] = set()
        for sol_name, connectors in solutions.items():
            if connectors and connectors[0].get('solution_is_published', 'true') == 'false':
                unpublished_solutions.add(sol_name)
        published_solutions_count = len(solutions) - len(unpublished_solutions)
        
        # Build a set of deprecated solutions
        deprecated_solutions: Set[str] = set()
        for sol_name, connectors in solutions.items():
            if connectors and connectors[0].get('solution_is_deprecated', 'false') == 'true':
                deprecated_solutions.add(sol_name)
        
        # Count solutions with content
        solutions_with_content = sum(1 for sol in solutions.keys() if sol in content_items_by_solution)
        solutions_with_content_published = sum(1 for sol in solutions.keys() if sol in content_items_by_solution and sol not in unpublished_solutions)
        solutions_with_content_unpublished = sum(1 for sol in solutions.keys() if sol in content_items_by_solution and sol in unpublished_solutions)
        
        solutions_with_connectors_published = sum(1 for sol_name, connectors in solutions.items() 
                                                   if any(c.get('connector_id', '') and c.get('not_in_solution_json', 'false') != 'true' for c in connectors) 
                                                   and sol_name not in unpublished_solutions)
        solutions_with_connectors_unpublished = solutions_with_connectors - solutions_with_connectors_published
        
        # Count unique REAL connectors across all solutions (not discovered)
        all_connector_ids = set()
        all_discovered_connector_ids = set()
        for connectors in solutions.values():
            for conn in connectors:
                connector_id = conn.get('connector_id', '')
                if connector_id:
                    not_in_json = conn.get('not_in_solution_json', 'false')
                    if not_in_json == 'true':
                        all_discovered_connector_ids.add(connector_id)
                    else:
                        all_connector_ids.add(connector_id)
        
        # Count unique tables across all solutions (fallback if not provided)
        if tables_in_solutions is None:
            all_tables = set()
            for connectors in solutions.values():
                for conn in connectors:
                    table = conn.get('Table', '')
                    if table:
                        all_tables.add(table)
            tables_in_solutions = len(all_tables)
        
        # Summary counts
        f.write(f"**{len(solutions)} solutions** with {len(all_connector_ids)} unique connectors and {solutions_with_content} providing content items. ")
        f.write(f"See [📊 Statistics](statistics.md) for detailed breakdowns.\n\n")
        
        f.write("---\n\n")
        
        # Generate alphabetical index
        f.write("Browse solutions alphabetically:\n\n")
        
        # Create alphabetical sections
        by_letter: Dict[str, List[str]] = defaultdict(list)
        for solution_name in sorted(solutions.keys(), key=str.casefold):
            first_letter = solution_name[0].upper()
            if first_letter.isalpha():
                by_letter[first_letter].append(solution_name)
            else:
                by_letter['#'].append(solution_name)
        
        # Letter navigation
        f.write("**Jump to:** ")
        letters = sorted(by_letter.keys())
        f.write(" | ".join(f"[{letter}](#{letter.lower()})" for letter in letters))
        f.write("\n\n")
        
        # Build a set of solutions that use ASIM
        solutions_using_asim: Set[str] = set()
        for sol_name, sol_content_items in content_items_by_solution.items():
            for item in sol_content_items:
                content_key = get_content_item_key(item)
                tables_with_usage = content_tables_mapping.get(content_key, [])
                if any(is_asim_parser(t[0]) for t in tables_with_usage):
                    solutions_using_asim.add(sol_name)
                    break  # No need to check more items for this solution
        
        # Add footnotes for unpublished solutions, deprecated solutions, and ASIM icon
        has_unpublished = len(unpublished_solutions) > 0
        has_deprecated = len(deprecated_solutions) > 0
        if has_unpublished:
            f.write(UNPUBLISHED_FOOTNOTE + "\n\n")
        
        if has_deprecated:
            f.write(DEPRECATED_SOLUTION_FOOTNOTE + "\n\n")
        
        if solutions_using_asim:
            f.write(f"> {ASIM_ICON_ROOT} **Uses ASIM:** This icon indicates the solution uses ASIM parsers for normalized data.\n\n")
        
        # Check if any solutions have additional_information
        has_additional_info = any(get_doc_override('solution', sol_name, 'additional_information') for sol_name in solutions.keys())
        if has_additional_info:
            f.write(ADDITIONAL_INFO_FOOTNOTE + "\n\n")
        
        # Generate sections by letter
        for letter in letters:
            f.write(f"### {letter}\n\n")
            f.write("| | Solution | First Published | Popularity | Publisher |\n")
            f.write("|:--:|----------|----------------|:----------:|----------|\n")
            
            for solution_name in sorted(by_letter[letter], key=str.casefold):
                connectors = solutions[solution_name]
                
                support_tier = connectors[0].get('solution_support_tier', 'N/A')
                support_name = connectors[0].get('solution_support_name', 'N/A')
                first_published = connectors[0].get('solution_first_publish_date', 'N/A')
                popularity = format_popularity(connectors[0].get('mp_popularity', ''))
                
                # Add logo column
                logo_url = connectors[0].get('solution_logo_url', '')
                if logo_url:
                    logo_cell = f'<img src="{logo_url}" alt="" width="40" height="40">'
                else:
                    logo_cell = ''
                
                # Add ASIM icon if solution uses ASIM - place OUTSIDE link for proper rendering
                # Use ASIM_ICON_ROOT since index file is in root directory
                asim_prefix = f"{ASIM_ICON_ROOT} " if solution_name in solutions_using_asim else ""
                
                # Add status suffix icons
                status_suffix = ""
                if solution_name in deprecated_solutions:
                    status_suffix += f" {DEPRECATED_ICON}"
                if solution_name in unpublished_solutions:
                    status_suffix += f" {UNPUBLISHED_ICON}"
                # Check for additional_information override
                if get_doc_override('solution', solution_name, 'additional_information'):
                    status_suffix += f" {ADDITIONAL_INFO_ICON}"
                
                solution_link = f"{asim_prefix}[{solution_name}](solutions/{sanitize_filename(solution_name)}.md){status_suffix}"
                f.write(f"| {logo_cell} | {solution_link} | {first_published} | {popularity} | {support_name} |\n")
            
            f.write("\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'solutions', "")
    
    print(f"Generated index: {index_path}")


def generate_connectors_index(solutions: Dict[str, List[Dict[str, str]]], output_dir: Path,
                              connectors_reference: Dict[str, Dict[str, str]] = None) -> None:
    """Generate connectors index page organized alphabetically."""
    if connectors_reference is None:
        connectors_reference = {}
    
    index_path = output_dir / "connectors-index.md"
    
    # Collect all unique connectors with their metadata
    connectors_map: Dict[str, Dict[str, any]] = {}
    
    for solution_name, connectors in solutions.items():
        for conn in connectors:
            connector_id = conn.get('connector_id', '')
            if not connector_id or connector_id in connectors_map:
                continue
            
            connector_title = conn.get('connector_title', connector_id).strip()
            connectors_map[connector_id] = {
                'title': connector_title,
                'publisher': conn.get('connector_publisher', 'N/A'),
                'solution_name': solution_name,
                'solution_folder': conn.get('solution_folder', ''),
                'tables': set(),
                'description': conn.get('connector_description', ''),
                'collection_method': conn.get('collection_method', ''),
                'is_published': conn.get('is_published', 'true'),  # Track publication status
                'is_deprecated': conn.get('is_deprecated', 'false'),  # Track deprecation status
                'not_in_solution_json': conn.get('not_in_solution_json', 'false'),  # Track discovered connectors
                'logo_url': conn.get('solution_logo_url', ''),  # Solution logo for connector display
                'support_tier': conn.get('solution_support_tier', ''),  # Support tier for statistics
            }
        
        # Collect all tables for each connector
        for conn in connectors:
            connector_id = conn.get('connector_id', '')
            if connector_id in connectors_map:
                table = conn.get('Table', '')
                if table:
                    connectors_map[connector_id]['tables'].add(table)
    
    with index_path.open("w", encoding="utf-8") as f:
        f.write("# Microsoft Sentinel Connectors Index\n\n")
        f.write("Data connectors are the ingestion mechanism for Microsoft Sentinel, enabling ")
        f.write("you to collect security data from various sources into your Log Analytics workspace. ")
        f.write("Each connector defines how data flows from a source system to Sentinel tables, ")
        f.write("including the collection method (such as Azure Functions, Diagnostic Settings, ")
        f.write("or Log Analytics Agent) and the target table schema.\n\n")
        
        # Add navigation
        write_browse_section(f, 'connectors', "")
        f.write("---\n\n")
        
        # Separate deprecated and active connectors using is_deprecated field
        deprecated_connectors = {}
        active_connectors = {}
        
        for connector_id, info in connectors_map.items():
            if info.get('is_deprecated', 'false') == 'true':
                deprecated_connectors[connector_id] = info
            else:
                active_connectors[connector_id] = info
        
        # Track unpublished connectors
        unpublished_connectors: Set[str] = {
            cid for cid, info in connectors_map.items() 
            if info.get('is_published', 'true') == 'false'
        }
        has_unpublished = len(unpublished_connectors) > 0
        
        # Track discovered connectors (not in solution JSON)
        discovered_connectors: Set[str] = {
            cid for cid, info in connectors_map.items() 
            if info.get('not_in_solution_json', 'false') == 'true'
        }
        
        # Summary count
        f.write(f"**{len(connectors_map)} unique connectors** ({len(active_connectors)} active, {len(deprecated_connectors)} deprecated). ")
        f.write(f"See [📊 Statistics](statistics.md) for detailed breakdowns.\n\n")
        
        f.write("---\n\n")
        
        f.write(f"Browse connectors alphabetically:\n\n")
        
        # Create alphabetical index for active connectors
        by_letter: Dict[str, List[str]] = defaultdict(list)
        for connector_id, info in active_connectors.items():
            title = info['title']
            first_letter = title[0].upper()
            if first_letter.isalpha():
                by_letter[first_letter].append(connector_id)
            else:
                by_letter['#'].append(connector_id)
        
        # Letter navigation
        f.write("**Jump to:** ")
        letters = sorted(by_letter.keys())
        f.write(" | ".join(f"[{letter}](#{letter.lower()})" for letter in letters))
        if deprecated_connectors:
            f.write(" | [Deprecated](#deprecated-connectors)")
        f.write("\n\n")
        
        # Add footnotes for icons
        if has_unpublished:
            f.write(UNPUBLISHED_FOOTNOTE + "\n\n")
        if deprecated_connectors:
            f.write(DEPRECATED_FOOTNOTE + "\n\n")
        if discovered_connectors:
            f.write(DISCOVERED_FOOTNOTE + "\n\n")
        # Check if any connectors have additional_information
        has_additional_info = any(get_doc_override('connector', cid, 'additional_information') for cid in connectors_map.keys())
        if has_additional_info:
            f.write(ADDITIONAL_INFO_FOOTNOTE + "\n\n")
        # Check if any connectors use CLv1 tables
        has_clv1_connectors = any(
            connectors_reference.get(cid, {}).get('is_clv1', '').lower() == 'true'
            for cid in connectors_map.keys()
        )
        if has_clv1_connectors:
            f.write(CLV1_CONNECTOR_FOOTNOTE + "\n\n")
        
        # Generate sections by letter with table format
        for letter in letters:
            f.write(f"## {letter}\n\n")
            f.write("| | Connector | Publisher | Collection Method | Tables | Solution |\n")
            f.write("|:--:|:----------|:----------|:------------------|:------:|:---------|\n")
            
            for connector_id in sorted(by_letter[letter], key=lambda cid: connectors_map[cid]['title'].lower()):
                info = connectors_map[connector_id]
                title = info['title']
                publisher = info['publisher']
                solution_name = info['solution_name']
                tables = sorted(info['tables'])
                collection_method = info.get('collection_method', '') or '?'
                collection_method_cell = get_collection_method_link(collection_method, "")
                solution_folder = info.get('solution_folder', '')
                
                # Get solution logo from first entry
                logo_url = info.get('logo_url', '')
                if logo_url:
                    logo_cell = f'<img src="{logo_url}" alt="" width="40" height="40">'
                else:
                    logo_cell = ''
                
                # Add status icons
                status_suffix = ""
                if connector_id in unpublished_connectors:
                    status_suffix += f" {UNPUBLISHED_ICON}"
                if connector_id in discovered_connectors:
                    status_suffix += f" {DISCOVERED_ICON}"
                # Check for additional_information override
                if get_doc_override('connector', connector_id, 'additional_information'):
                    status_suffix += f" {ADDITIONAL_INFO_ICON}"
                # Check for CLv1 tables
                if connectors_reference.get(connector_id, {}).get('is_clv1', '').lower() == 'true':
                    status_suffix += f" {CLV1_ICON}"
                
                connector_link = f"[{title}](connectors/{sanitize_filename(connector_id)}.md){status_suffix}"
                solution_link = f"[{solution_name}](solutions/{sanitize_filename(solution_name)}.md)"
                tables_count = str(len(tables)) if tables else '?'
                
                f.write(f"| {logo_cell} | {connector_link} | {publisher} | {collection_method_cell} | {tables_count} | {solution_link} |\n")
            
            f.write("\n")
        
        # Add deprecated connectors section at the end
        if deprecated_connectors:
            f.write(f"## {DEPRECATED_ICON} Deprecated Connectors\n\n")
            f.write(f"The following **{len(deprecated_connectors)} connector(s)** are deprecated:\n\n")
            f.write("| | Connector | Publisher | Collection Method | Tables | Solution |\n")
            f.write("|:--:|:----------|:----------|:------------------|:------:|:---------|\n")
            
            for connector_id in sorted(deprecated_connectors.keys(), key=lambda cid: deprecated_connectors[cid]['title'].lower()):
                info = deprecated_connectors[connector_id]
                title = info['title']
                publisher = info['publisher']
                solution_name = info['solution_name']
                tables = sorted(info['tables'])
                collection_method = info.get('collection_method', '') or '?'
                collection_method_cell = get_collection_method_link(collection_method, "")
                
                # Get solution logo
                logo_url = info.get('logo_url', '')
                if logo_url:
                    logo_cell = f'<img src="{logo_url}" alt="" width="40" height="40">'
                else:
                    logo_cell = ''
                
                # Add status icons (in addition to deprecated icon prefix)
                status_suffix = ""
                if connector_id in unpublished_connectors:
                    status_suffix += f" {UNPUBLISHED_ICON}"
                if connector_id in discovered_connectors:
                    status_suffix += f" {DISCOVERED_ICON}"
                # Check for additional_information override
                if get_doc_override('connector', connector_id, 'additional_information'):
                    status_suffix += f" {ADDITIONAL_INFO_ICON}"
                
                connector_link = f"{DEPRECATED_ICON} [{title}](connectors/{sanitize_filename(connector_id)}.md){status_suffix}"
                solution_link = f"[{solution_name}](solutions/{sanitize_filename(solution_name)}.md)"
                tables_count = str(len(tables)) if tables else '?'
                
                f.write(f"| {logo_cell} | {connector_link} | {publisher} | {collection_method_cell} | {tables_count} | {solution_link} |\n")
            
            f.write("\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'connectors', "")
    
    print(f"Generated connectors index: {index_path}")


def generate_collection_methods_index(solutions: Dict[str, List[Dict[str, str]]], output_dir: Path,
                                      connectors_reference: Dict[str, Dict[str, str]] = None) -> Dict[str, Dict[str, any]]:
    """Generate the collection methods index page and individual method pages.
    
    Args:
        solutions: Dictionary of solution_name to list of connector rows (same as generate_connectors_index)
        output_dir: Output directory for documentation
    
    Returns:
        Dictionary mapping method names to their stats and connectors
    """
    # Build connectors_map the same way as generate_connectors_index
    connectors_map: Dict[str, Dict[str, any]] = {}
    
    for solution_name, connectors in solutions.items():
        for conn in connectors:
            connector_id = conn.get('connector_id', '')
            if not connector_id or connector_id in connectors_map:
                continue
            
            connector_title = conn.get('connector_title', connector_id)
            connectors_map[connector_id] = {
                'title': connector_title,
                'publisher': conn.get('connector_publisher', 'N/A'),
                'solution_name': solution_name,
                'solution_folder': conn.get('solution_folder', ''),
                'tables': set(),
                'description': conn.get('connector_description', ''),
                'collection_method': conn.get('collection_method', ''),
                'ingestion_api': conn.get('ingestion_api', ''),
                'is_published': conn.get('is_published', 'true'),
                'is_deprecated': conn.get('is_deprecated', 'false'),
                'not_in_solution_json': conn.get('not_in_solution_json', 'false'),
                'logo_url': conn.get('solution_logo_url', ''),
                'support_tier': conn.get('solution_support_tier', ''),
            }
        
        # Collect all tables for each connector
        for conn in connectors:
            connector_id = conn.get('connector_id', '')
            if connector_id in connectors_map:
                table = conn.get('Table', '')
                if table:
                    connectors_map[connector_id]['tables'].add(table)
    
    # Build deprecated and unpublished sets from connector data
    deprecated_connectors: Set[str] = {
        cid for cid, info in connectors_map.items()
        if info.get('is_deprecated', 'false') == 'true'
    }
    unpublished_connectors: Set[str] = {
        cid for cid, info in connectors_map.items()
        if info.get('is_published', 'true') == 'false'
    }
    
    # Create methods directory
    methods_dir = output_dir / "methods"
    methods_dir.mkdir(parents=True, exist_ok=True)
    
    # Build method stats
    method_stats: Dict[str, Dict[str, any]] = defaultdict(lambda: {
        'total': 0, 'active': 0, 'deprecated': 0, 'unpublished': 0, 'connectors': []
    })
    
    for connector_id, info in connectors_map.items():
        method = info.get('collection_method', '') or 'Unknown'
        method_stats[method]['total'] += 1
        method_stats[method]['connectors'].append((connector_id, info))
        
        if connector_id in deprecated_connectors:
            method_stats[method]['deprecated'] += 1
        elif connector_id in unpublished_connectors:
            method_stats[method]['unpublished'] += 1
        else:
            method_stats[method]['active'] += 1
    
    # Generate the methods index page
    index_path = output_dir / "methods-index.md"
    with index_path.open("w", encoding="utf-8") as f:
        f.write("# Collection Methods Index\n\n")
        f.write("Data connectors use different collection methods to ingest data into Microsoft Sentinel. ")
        f.write("This page provides an overview of all collection methods and the connectors that use each method.\n\n")
        
        f.write("📚 **Learn more:** [Microsoft Sentinel data connectors overview](https://learn.microsoft.com/azure/sentinel/connect-data-sources)\n\n")
        
        # Navigation
        write_browse_section(f, 'methods', "")
        f.write("---\n\n")
        
        # Summary table
        f.write("## Collection Methods Summary\n\n")
        f.write(f"| Collection Method | Total | Active | Deprecated {DEPRECATED_ICON} | Unpublished {UNPUBLISHED_ICON} |\n")
        f.write("|:------------------|------:|-------:|-------------:|---------------:|\n")
        
        sorted_methods = sorted(method_stats.items(), key=lambda x: x[1]['total'], reverse=True)
        
        for method, stats in sorted_methods:
            method_link = f"[{method}](methods/{get_collection_method_filename(method)}.md)"
            f.write(f"| {method_link} | **{stats['total']}** | {stats['active']} | {stats['deprecated']} | {stats['unpublished']} |\n")
        
        total_all = sum(s['total'] for s in method_stats.values())
        total_active = sum(s['active'] for s in method_stats.values())
        total_deprecated = sum(s['deprecated'] for s in method_stats.values())
        total_unpub = sum(s['unpublished'] for s in method_stats.values())
        f.write(f"| **Total** | **{total_all}** | **{total_active}** | **{total_deprecated}** | **{total_unpub}** |\n")
        f.write("\n")
        
        # Add icon footnotes
        f.write("---\n\n")
        f.write(DEPRECATED_FOOTNOTE + "\n\n")
        f.write(UNPUBLISHED_FOOTNOTE + "\n\n")

        # ===================== HOW TABLE COLLECTION METHODS ARE DETERMINED =====================
        f.write("## How collection methods are assigned to tables\n\n")
        f.write(
            "Each table's `collection_method` is resolved in this order:\n\n"
            "1. **ASIM short-circuit** — tables whose name starts with `ASim` (case-insensitive) are classified as **`Various`**, since ASIM is a normalization layer that aggregates events from many heterogeneous sources.\n"
            "2. **Intrinsic value** from `tables_reference.csv` (e.g. `AMA` for tables with VM resource types). "
            "The shared agent-collected tables — `Syslog`, `CommonSecurityLog`, `SecurityEvent`, and `Event` — are intrinsically classified as **`AMA`** since AMA is the supported modern collection path, even though some legacy connectors that feed them still use MMA.\n"
            "3. **Defender XDR override** — tables flagged `source_defender_xdr=Yes` are classified as `Defender`.\n"
            "4. **Azure Resources override** — tables in the `Azure Resources` category are classified as `Azure Diagnostics`.\n"
            "5. **Inherited from feeding connectors** when all of them use the same atomized method (1:1). Connector `collection_method` values are split on `|` before comparison.\n"
            "6. **Published-connector trump** — when feeding connectors disagree but only some are published in the marketplace, the unpublished connectors are dropped from inference. If that yields a single method, it is used.\n"
            "7. **Precedence collapse** when feeding connectors still disagree and the disagreement is a known generation overlap. "
            "Newer / canonical technology wins:\n\n"
            "   | Co-feeding methods | Inferred method |\n"
            "   |:-------------------|:----------------|\n"
            "   | `AMA` + `MMA` | `AMA` |\n"
            "   | `CCF` + `CCF (Legacy)` | `CCF` |\n"
            "   | `Azure Function` + `CCF` | `CCF` |\n\n"
            "If steps 2–4 produced an intrinsic value that disagrees with what step 5–7 would infer, the intrinsic value wins and the disagreement is logged in the analyzer's exceptions report with `reason=table_method_conflict`. "
            "If feeding connectors still disagree after the published-trump filter and precedence collapse, no method is back-propagated and the table is logged with `reason=table_method_ambiguity` (only when no intrinsic value was set).\n\n"
            "`tables.csv` records the resolution path on every row via the `collection_method_source`, `collection_method_candidates`, and `feeding_connector_ids` columns.\n\n"
        )

        # ===================== INGESTION API BY COLLECTION METHOD TABLE =====================
        # Build ingestion API stats per (collection_method, ingestion_api)
        api_method_stats: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        api_totals: Dict[str, int] = defaultdict(int)
        api_methods_set: Set[str] = set()  # collection methods that have ingestion API info
        
        for connector_id, info in connectors_map.items():
            ingestion_api = info.get('ingestion_api', '')
            if not ingestion_api:
                continue
            method = info.get('collection_method', '') or 'Unknown'
            api_method_stats[method][ingestion_api] += 1
            api_totals[ingestion_api] += 1
            api_methods_set.add(method)
        
        if api_totals:
            f.write("---\n\n")
            f.write("## Ingestion API by Collection Method\n\n")
            f.write("API-based connectors (CCF Push, Azure Function, REST Push API, and Custom Log) ")
            f.write("use one of two APIs to send data to the Log Analytics workspace. ")
            f.write("CCF and CCF (Legacy) are excluded as their ingestion is platform-managed.\n\n")
            
            # Determine API columns in order
            api_order = ['Log Ingestion API', 'HTTP Data Collector API', 'Undetermined']
            api_columns = [api for api in api_order if api in api_totals]
            
            # Header
            f.write("| Collection Method |")
            for api in api_columns:
                api_link = get_ingestion_api_link(api, "")
                f.write(f" {api_link} |")
            f.write(" **Total** |\n")
            
            # Alignment
            f.write("|:-----------------|")
            for _ in api_columns:
                f.write("------:|")
            f.write("------:|\n")
            
            # Data rows - sorted by total across APIs
            sorted_api_methods = sorted(
                api_methods_set,
                key=lambda m: sum(api_method_stats[m].values()),
                reverse=True
            )
            
            for method in sorted_api_methods:
                method_link = get_collection_method_link(method, "")
                f.write(f"| {method_link} |")
                method_total = 0
                for api in api_columns:
                    count = api_method_stats[method].get(api, 0)
                    method_total += count
                    f.write(f" {count if count > 0 else '-'} |")
                f.write(f" **{method_total}** |\n")
            
            # Total row
            grand_total = sum(api_totals.values())
            f.write("| **Total** |")
            for api in api_columns:
                f.write(f" **{api_totals[api]}** |")
            f.write(f" **{grand_total}** |\n")
            f.write("\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'methods', "")
    
    print(f"Generated collection methods index: {index_path}")
    
    # Generate individual method pages
    for method, stats in method_stats.items():
        generate_collection_method_page(method, stats, methods_dir, deprecated_connectors, unpublished_connectors, connectors_reference)
    
    print(f"Generated {len(method_stats)} collection method pages")
    
    # Generate ingestion API pages
    if api_totals:
        for api_name in api_totals:
            # Build stats for this API
            api_connectors = [
                (cid, info) for cid, info in connectors_map.items()
                if info.get('ingestion_api', '') == api_name
            ]
            api_stats = {
                'total': len(api_connectors),
                'active': sum(1 for cid, _ in api_connectors if cid not in deprecated_connectors and cid not in unpublished_connectors),
                'deprecated': sum(1 for cid, _ in api_connectors if cid in deprecated_connectors),
                'unpublished': sum(1 for cid, _ in api_connectors if cid in unpublished_connectors),
                'connectors': api_connectors,
            }
            generate_ingestion_api_page(api_name, api_stats, methods_dir, deprecated_connectors, unpublished_connectors, connectors_reference)
        print(f"Generated {len(api_totals)} ingestion API pages")
    
    return dict(method_stats)


def generate_collection_method_page(method: str, stats: Dict[str, any], methods_dir: Path,
                                     deprecated_connectors: Set[str], unpublished_connectors: Set[str],
                                     connectors_reference: Dict[str, Dict[str, str]] = None) -> None:
    """Generate an individual collection method page.
    
    Args:
        method: Collection method name
        stats: Stats dict with total, active, deprecated, unpublished, and connectors list
        methods_dir: Directory for method pages
        deprecated_connectors: Set of deprecated connector IDs
        unpublished_connectors: Set of unpublished connector IDs
    """
    filename = get_collection_method_filename(method)
    page_path = methods_dir / f"{filename}.md"
    
    # Get metadata for this method
    metadata = COLLECTION_METHODS_METADATA.get(method, COLLECTION_METHODS_METADATA.get('Unknown'))
    display_name = metadata.get('name', method)
    description = metadata.get('description', '')
    links = metadata.get('links', [])
    
    with page_path.open("w", encoding="utf-8") as f:
        f.write(f"# {display_name}\n\n")
        
        # Navigation
        write_browse_section(f, 'method-page', "../")
        f.write("---\n\n")
        
        # Description
        if description:
            f.write(f"{description}\n\n")
        
        # Documentation links
        if links:
            f.write("## Documentation\n\n")
            for link_text, link_url in links:
                f.write(f"- [{link_text}]({link_url})\n")
            f.write("\n")
        
        # Stats summary
        f.write("## Statistics\n\n")
        f.write(f"| Metric | Count |\n")
        f.write("|:-------|------:|\n")
        f.write(f"| Total Connectors | **{stats['total']}** |\n")
        f.write(f"| Active | {stats['active']} |\n")
        f.write(f"| Deprecated {DEPRECATED_ICON} | {stats['deprecated']} |\n")
        f.write(f"| Unpublished {UNPUBLISHED_ICON} | {stats['unpublished']} |\n")
        f.write("\n")
        
        # Connectors list
        f.write("## Connectors Using This Method\n\n")
        
        # Separate into active and deprecated
        active_connectors = []
        deprecated_list = []
        
        for connector_id, info in stats['connectors']:
            if connector_id in deprecated_connectors:
                deprecated_list.append((connector_id, info))
            else:
                active_connectors.append((connector_id, info))
        
        # Active connectors table
        if active_connectors:
            f.write("### Active Connectors\n\n")
            f.write("| Connector | Publisher | Tables | Solution |\n")
            f.write("|:----------|:----------|:------:|:---------|\n")
            
            for connector_id, info in sorted(active_connectors, key=lambda x: x[1].get('title', '').lower()):
                title = info.get('title', connector_id)
                publisher = info.get('publisher', '')
                solution_name = info.get('solution_name', '')
                tables = info.get('tables', [])
                tables_count = str(len(tables)) if tables else '?'
                
                # Status icons
                status_suffix = ""
                if connector_id in unpublished_connectors:
                    status_suffix += f" {UNPUBLISHED_ICON}"
                if info.get('discovered', False):
                    status_suffix += f" {DISCOVERED_ICON}"
                if get_doc_override('connector', connector_id, 'additional_information'):
                    status_suffix += f" {ADDITIONAL_INFO_ICON}"
                if connectors_reference and connectors_reference.get(connector_id, {}).get('is_clv1', '').lower() == 'true':
                    status_suffix += f" {CLV1_ICON}"
                
                connector_link = f"[{title}](../connectors/{sanitize_filename(connector_id)}.md){status_suffix}"
                solution_link = f"[{solution_name}](../solutions/{sanitize_filename(solution_name)}.md)" if solution_name else '?'
                
                f.write(f"| {connector_link} | {publisher} | {tables_count} | {solution_link} |\n")
            
            f.write("\n")
        
        # Deprecated connectors table
        if deprecated_list:
            f.write(f"### Deprecated Connectors {DEPRECATED_ICON}\n\n")
            f.write("| Connector | Publisher | Tables | Solution |\n")
            f.write("|:----------|:----------|:------:|:---------|\n")
            
            for connector_id, info in sorted(deprecated_list, key=lambda x: x[1].get('title', '').lower()):
                title = info.get('title', connector_id)
                publisher = info.get('publisher', '')
                solution_name = info.get('solution_name', '')
                tables = info.get('tables', [])
                tables_count = str(len(tables)) if tables else '?'
                
                connector_link = f"{DEPRECATED_ICON} [{title}](../connectors/{sanitize_filename(connector_id)}.md)"
                solution_link = f"[{solution_name}](../solutions/{sanitize_filename(solution_name)}.md)" if solution_name else '?'
                
                f.write(f"| {connector_link} | {publisher} | {tables_count} | {solution_link} |\n")
            
            f.write("\n")
        
        # Icon footnotes
        f.write("---\n\n")
        if stats['deprecated'] > 0:
            f.write(DEPRECATED_FOOTNOTE + "\n\n")
        if stats['unpublished'] > 0:
            f.write(UNPUBLISHED_FOOTNOTE + "\n\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'method-page', "../")


def generate_ingestion_api_page(api_name: str, stats: Dict[str, any], methods_dir: Path,
                                 deprecated_connectors: Set[str], unpublished_connectors: Set[str],
                                 connectors_reference: Dict[str, Dict[str, str]] = None) -> None:
    """Generate an individual ingestion API page.
    
    Args:
        api_name: Ingestion API name (e.g., "Log Ingestion API", "HTTP Data Collector API", "Undetermined")
        stats: Stats dict with total, active, deprecated, unpublished, and connectors list
        methods_dir: Directory for method pages (API pages go in same directory)
        deprecated_connectors: Set of deprecated connector IDs
        unpublished_connectors: Set of unpublished connector IDs
    """
    filename = get_ingestion_api_filename(api_name)
    page_path = methods_dir / f"{filename}.md"
    
    # Get metadata for this API
    metadata = INGESTION_API_METADATA.get(api_name, {})
    display_name = metadata.get('name', api_name)
    description = metadata.get('description', '')
    links = metadata.get('links', [])
    
    with page_path.open("w", encoding="utf-8") as f:
        f.write(f"# {display_name}\n\n")
        
        # Navigation
        write_browse_section(f, 'method-page', "../")
        f.write("---\n\n")
        
        # Description
        if description:
            f.write(f"{description}\n\n")
        
        # Documentation links
        if links:
            f.write("## Documentation\n\n")
            for link_text, link_url in links:
                f.write(f"- [{link_text}]({link_url})\n")
            f.write("\n")
        
        # Stats summary
        f.write("## Statistics\n\n")
        f.write(f"| Metric | Count |\n")
        f.write("|:-------|------:|\n")
        f.write(f"| Total Connectors | **{stats['total']}** |\n")
        f.write(f"| Active | {stats['active']} |\n")
        f.write(f"| Deprecated {DEPRECATED_ICON} | {stats['deprecated']} |\n")
        f.write(f"| Unpublished {UNPUBLISHED_ICON} | {stats['unpublished']} |\n")
        f.write("\n")
        
        # Breakdown by collection method
        method_counts: Dict[str, int] = defaultdict(int)
        for _, info in stats['connectors']:
            method = info.get('collection_method', '') or 'Unknown'
            method_counts[method] += 1
        
        if method_counts:
            f.write("### By Collection Method\n\n")
            f.write("| Collection Method | Count |\n")
            f.write("|:-----------------|------:|\n")
            for method, count in sorted(method_counts.items(), key=lambda x: -x[1]):
                method_link = get_collection_method_link(method, "../")
                f.write(f"| {method_link} | {count} |\n")
            f.write(f"| **Total** | **{stats['total']}** |\n")
            f.write("\n")
        
        # Connectors list
        f.write("## Connectors Using This API\n\n")
        
        # Separate into active and deprecated
        active_connectors = []
        deprecated_list = []
        
        for connector_id, info in stats['connectors']:
            if connector_id in deprecated_connectors:
                deprecated_list.append((connector_id, info))
            else:
                active_connectors.append((connector_id, info))
        
        # Active connectors table
        if active_connectors:
            f.write("### Active Connectors\n\n")
            f.write("| Connector | Collection Method | Publisher | Tables | Solution |\n")
            f.write("|:----------|:------------------|:----------|:------:|:---------|\n")
            
            for connector_id, info in sorted(active_connectors, key=lambda x: x[1].get('title', '').lower()):
                title = info.get('title', connector_id)
                publisher = info.get('publisher', '')
                solution_name = info.get('solution_name', '')
                method = info.get('collection_method', '')
                tables = info.get('tables', [])
                tables_count = str(len(tables)) if tables else '?'
                
                # Status icons
                status_suffix = ""
                if connector_id in unpublished_connectors:
                    status_suffix += f" {UNPUBLISHED_ICON}"
                if info.get('not_in_solution_json', 'false') == 'true':
                    status_suffix += f" {DISCOVERED_ICON}"
                if connectors_reference and connectors_reference.get(connector_id, {}).get('is_clv1', '').lower() == 'true':
                    status_suffix += f" {CLV1_ICON}"
                
                connector_link = f"[{title}](../connectors/{sanitize_filename(connector_id)}.md){status_suffix}"
                method_link = get_collection_method_link(method, "../")
                solution_link = f"[{solution_name}](../solutions/{sanitize_filename(solution_name)}.md)" if solution_name else '?'
                
                f.write(f"| {connector_link} | {method_link} | {publisher} | {tables_count} | {solution_link} |\n")
            
            f.write("\n")
        
        # Deprecated connectors table
        if deprecated_list:
            f.write(f"### Deprecated Connectors {DEPRECATED_ICON}\n\n")
            f.write("| Connector | Collection Method | Publisher | Tables | Solution |\n")
            f.write("|:----------|:------------------|:----------|:------:|:---------|\n")
            
            for connector_id, info in sorted(deprecated_list, key=lambda x: x[1].get('title', '').lower()):
                title = info.get('title', connector_id)
                publisher = info.get('publisher', '')
                solution_name = info.get('solution_name', '')
                method = info.get('collection_method', '')
                tables = info.get('tables', [])
                tables_count = str(len(tables)) if tables else '?'
                
                connector_link = f"{DEPRECATED_ICON} [{title}](../connectors/{sanitize_filename(connector_id)}.md)"
                method_link = get_collection_method_link(method, "../")
                solution_link = f"[{solution_name}](../solutions/{sanitize_filename(solution_name)}.md)" if solution_name else '?'
                
                f.write(f"| {connector_link} | {method_link} | {publisher} | {tables_count} | {solution_link} |\n")
            
            f.write("\n")
        
        # Icon footnotes
        f.write("---\n\n")
        if stats['deprecated'] > 0:
            f.write(DEPRECATED_FOOTNOTE + "\n\n")
        if stats['unpublished'] > 0:
            f.write(UNPUBLISHED_FOOTNOTE + "\n\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'method-page', "../")


def generate_tables_index(solutions: Dict[str, List[Dict[str, str]]], output_dir: Path, tables_reference: Dict[str, Dict[str, str]],
                          content_table_info: Dict[str, Dict[str, Dict[str, Set[str]]]] = None,
                          tables_with_schemas: Set[str] = None) -> Dict[str, Dict[str, any]]:
    """Generate tables index page organized alphabetically.
    
    Args:
        solutions: Dictionary of solution names to connector rows
        output_dir: Output directory for documentation
        tables_reference: Dictionary of table metadata from reference CSV
        content_table_info: Dictionary of solution -> table -> {types, usage} from content items
        tables_with_schemas: Set of table names that have schema information available
    """
    if content_table_info is None:
        content_table_info = {}
    if tables_with_schemas is None:
        tables_with_schemas = set()
    
    index_path = output_dir / "tables-index.md"
    
    # Helper function to check if table should be skipped (ASIM parsers/functions)
    def is_asim_parser_table(table_name: str) -> bool:
        """Check if table is an ASIM parser/function (starts with underscore)."""
        return table_name.startswith('_')
    
    def is_valid_table_name(table_name: str) -> bool:
        """Check if table name is valid (not too short, not special characters)."""
        if not table_name or len(table_name) < 3:
            return False
        # Reject names that are just special characters or single digits
        if not any(c.isalnum() for c in table_name):
            return False
        # First character should be a letter
        if not table_name[0].isalpha() and table_name[0] != '_':
            return False
        return True
    
    # Collect all unique tables with their usage
    tables_map: Dict[str, Dict[str, any]] = defaultdict(lambda: {
        'solutions': set(),
        'connectors': set(),
        'content_types': set(),
        'is_unique': False,
    })
    
    # Add tables from connectors
    for solution_name, connectors in solutions.items():
        for conn in connectors:
            table = conn.get('Table', '')
            if not table or is_asim_parser_table(table) or not is_valid_table_name(table):
                continue
            
            connector_id = conn.get('connector_id', '')
            # Skip entries with empty connector_id (solutions without connectors)
            if not connector_id.strip():
                continue
            connector_title = conn.get('connector_title', connector_id)
            tables_map[table]['solutions'].add(solution_name)
            tables_map[table]['connectors'].add((connector_id, connector_title))
            
            # Check if unique
            if conn.get('is_unique', 'false') == 'true':
                tables_map[table]['is_unique'] = True
    
    # Add tables from content items (analytics rules, hunting queries, etc.)
    for solution_name, tables_info in content_table_info.items():
        for table_name, info in tables_info.items():
            if table_name and not is_asim_parser_table(table_name) and is_valid_table_name(table_name):  # Skip empty, ASIM parser, and invalid tables
                if solution_name:  # Don't add empty solution names to the solutions set
                    tables_map[table_name]['solutions'].add(solution_name)
                tables_map[table_name]['content_types'].update(info.get('types', set()))
    
    # Add tables from tables_reference that aren't already in the map
    # These are reference tables that may not be actively used by solutions
    for table_name in tables_reference.keys():
        if table_name and table_name not in tables_map and not is_asim_parser_table(table_name) and is_valid_table_name(table_name):
            tables_map[table_name]  # Initialize with defaults from defaultdict
    
    # Add schema-only tables that aren't already in the map
    for table_name in tables_with_schemas:
        if table_name and table_name not in tables_map and not is_asim_parser_table(table_name) and is_valid_table_name(table_name):
            tables_map[table_name]  # Initialize with defaults from defaultdict
    
    with index_path.open("w", encoding="utf-8") as f:
        f.write("# Microsoft Sentinel Tables Index\n\n")
        f.write("Tables in Microsoft Sentinel store the security data ingested by data connectors ")
        f.write("and referenced by content items such as analytics rules and hunting queries. ")
        f.write("Each table represents a specific data type (such as sign-in logs, network traffic, ")
        f.write("or security events) and follows a defined schema with columns for relevant attributes.\n\n")
        
        # Add navigation
        write_browse_section(f, 'tables', "")
        f.write("---\n\n")
        
        # Count tables with connectors vs content-only vs reference-only
        tables_with_connectors = sum(1 for info in tables_map.values() if info['connectors'])
        tables_with_content = sum(1 for info in tables_map.values() if info['content_types'] and not info['connectors'])
        # Reference-only tables are in tables_reference but have no connectors or content
        reference_only_tables = sum(1 for t, info in tables_map.items() if t in tables_reference and not info['connectors'] and not info['content_types'] and not info['solutions'])
        
        # Count total tables in reference
        reference_tables = sum(1 for t in tables_map.keys() if t in tables_reference)
        
        # Count XDR-only tables (available in Defender XDR but not in Azure Monitor Log Analytics)
        xdr_only_tables = sum(1 for t in tables_map.keys() 
                             if t in tables_reference 
                             and tables_reference[t].get('source_azure_monitor', '').lower() == 'no'
                             and tables_reference[t].get('source_defender_xdr', '').lower() == 'yes')
        
        # Summary count
        f.write(f"**{len(tables_map)} tables** documented ({tables_with_connectors} ingested by connectors, {tables_with_content} referenced by content only). ")
        f.write(f"See [📊 Statistics](statistics.md) for detailed breakdowns.\n\n")
        
        # Discovery source explanation
        f.write("The **Discovered Via** column shows how each table was identified. ")
        f.write("When a table appears in multiple sources, the highest-priority source is shown:\n\n")
        f.write("1. **Connector** — the table is ingested by a data connector\n")
        f.write("2. **Content** — the table is referenced by content items (analytics rules, hunting queries, workbooks, or playbooks)\n")
        f.write("3. **Docs** — the table appears in Microsoft documentation (Azure Monitor, Defender XDR, Sentinel, or feature support references)\n")
        f.write("4. **Schema** — the table was identified from schema definitions (DCR files, Azure Monitor docs, or KQL validation)\n\n")
        
        f.write("---\n\n")
        
        f.write(f"Browse tables alphabetically:\n\n")
        
        # Create alphabetical index
        by_letter: Dict[str, List[str]] = defaultdict(list)
        for table in tables_map.keys():
            first_letter = table[0].upper()
            if first_letter.isalpha():
                by_letter[first_letter].append(table)
            else:
                by_letter['#'].append(table)
        
        # Letter navigation
        f.write("**Jump to:** ")
        letters = sorted(by_letter.keys())
        f.write(" | ".join(f"[{letter}](#{letter.lower()})" for letter in letters))
        f.write("\n\n")
        
        # Check if any tables have additional_information and add footnote
        has_additional_info = any(get_doc_override('table', t, 'additional_information') for t in tables_map.keys())
        if has_additional_info:
            f.write(ADDITIONAL_INFO_FOOTNOTE + "\n\n")
        
        # Check if any tables have schema information and add footnote
        has_schemas = bool(tables_with_schemas & set(tables_map.keys()))
        if has_schemas:
            f.write(SCHEMA_FOOTNOTE + "\n\n")
        
        # Check if any tables are CLv1 and add footnote
        has_clv1_tables = any(tables_reference.get(t, {}).get('is_clv1', '').lower() == 'true' for t in tables_map.keys())
        if has_clv1_tables:
            f.write(CLV1_TABLE_FOOTNOTE + "\n\n")
        
        # Generate sections by letter - compact format with counts linking to table pages
        for letter in letters:
            f.write(f"## {letter}\n\n")
            f.write("| Table | Discovered Via | Solutions | Connectors | Content |\n")
            f.write("|-------|:---------------|:---------:|:----------:|:--------|\n")
            
            for table in sorted(by_letter[letter], key=str.casefold):
                info = tables_map[table]
                num_solutions = len(info['solutions'])
                num_connectors = len(info['connectors'])
                content_types = info.get('content_types', set())
                
                # All tables get individual pages now - use format_table_link for proper ASIM handling
                table_cell = format_table_link(table, "tables/", "asim/", backticks=False)
                
                # Add schema icon if table has schema information
                if table in tables_with_schemas:
                    table_cell += " 📖"
                
                # Add ADDITIONAL_INFO_ICON if table has additional_information
                if get_doc_override('table', table, 'additional_information'):
                    table_cell += f" {ADDITIONAL_INFO_ICON}"
                
                # Add CLv1 icon if table uses Custom Log V1 schema
                if tables_reference.get(table, {}).get('is_clv1', '').lower() == 'true':
                    table_cell += f" {CLV1_ICON}"
                
                # Determine primary discovery source by priority:
                # Connector > Content > Docs > Schema
                ref_data = tables_reference.get(table, {})
                has_docs = (ref_data.get('source_azure_monitor', '').lower() == 'yes'
                            or ref_data.get('source_defender_xdr', '').lower() == 'yes'
                            or ref_data.get('source_sentinel_tables', '').lower() == 'yes'
                            or ref_data.get('source_feature_support', '').lower() == 'yes'
                            or ref_data.get('source_ingestion_api', '').lower() == 'yes')
                if info['connectors']:
                    discovery_cell = "Connector"
                elif info.get('content_types'):
                    discovery_cell = "Content"
                elif has_docs:
                    discovery_cell = "Docs"
                elif table in tables_with_schemas:
                    discovery_cell = "Schema"
                else:
                    discovery_cell = "-"
                
                # Get the link target for this table
                if is_asim_parser(table):
                    table_link = f"asim/{get_asim_parser_filename(table)}.md"
                else:
                    table_link = f"tables/{sanitize_filename(table)}.md"
                
                # Solutions cell - simple count with link
                if num_solutions == 0:
                    solutions_cell = "-"
                else:
                    solutions_cell = f"[{num_solutions}]({table_link})"
                
                # Connectors cell - simple count with link
                if num_connectors == 0:
                    connectors_cell = "-"
                else:
                    connectors_cell = f"[{num_connectors}]({table_link})"
                
                # Content types cell - show types with counts
                if not content_types:
                    content_cell = "-"
                else:
                    # Count content types - group similar types
                    type_counts = defaultdict(int)
                    for ct in content_types:
                        ct_lower = ct.lower()
                        # Normalize content type names for display
                        if 'analytic' in ct_lower or 'rule' in ct_lower:
                            type_counts['Analytics'] += 1
                        elif 'hunting' in ct_lower:
                            type_counts['Hunting'] += 1
                        elif 'workbook' in ct_lower:
                            type_counts['Workbooks'] += 1
                        elif 'parser' in ct_lower:
                            type_counts['Parsers'] += 1
                        elif 'playbook' in ct_lower or 'logic' in ct_lower:
                            type_counts['Playbooks'] += 1
                        elif 'watchlist' in ct_lower:
                            type_counts['Watchlists'] += 1
                        elif 'summary' in ct_lower:
                            type_counts['Summary'] += 1
                        else:
                            type_counts[ct] += 1
                    
                    # Format as "Type (N)" or just "Type" if count is 1
                    type_parts = []
                    for ctype in sorted(type_counts.keys()):
                        count = type_counts[ctype]
                        if count > 1:
                            type_parts.append(f"{ctype} ({count})")
                        else:
                            type_parts.append(ctype)
                    content_cell = ", ".join(type_parts)
                
                f.write(f"| {table_cell} | {discovery_cell} | {solutions_cell} | {connectors_cell} | {content_cell} |\n")
            
            f.write("\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'tables', "")
    
    print(f"Generated tables index: {index_path}")
    
    # Return tables_map for use in generating table pages
    return tables_map


def generate_table_pages(tables_map: Dict[str, Dict[str, any]], output_dir: Path, tables_reference: Dict[str, Dict[str, str]],
                         content_tables_by_table: Dict[str, List[Dict[str, str]]] = None,
                         connectors_reference: Dict[str, Dict[str, str]] = None,
                         parsers_by_table: Dict[str, List[Dict[str, str]]] = None,
                         asim_parsers_by_table: Dict[str, List[Dict[str, str]]] = None,
                         content_filter_fields_lookup: Dict[str, str] = None,
                         content_source_lookup: Dict[str, str] = None,
                         table_schemas_by_table: Dict[str, List[Dict[str, str]]] = None) -> None:
    """Generate individual table documentation pages for ALL tables.
    
    Args:
        tables_map: Dictionary of table names to their solution/connector info
        output_dir: Output directory for documentation
        tables_reference: Dictionary of table metadata from reference CSV
        content_tables_by_table: Dictionary of table name to list of content items using that table
        connectors_reference: Dictionary of connector metadata from connectors CSV (includes event_vendor/event_product)
        parsers_by_table: Dictionary mapping table name to list of non-ASIM parsers using that table
        asim_parsers_by_table: Dictionary mapping table name to list of ASIM parsers using that table
        content_filter_fields_lookup: Dictionary of content_id to content_filter_fields string
        content_source_lookup: Dictionary of content_key to content_source ('Solution', 'Standalone', 'GitHub Only')
        table_schemas_by_table: Dictionary mapping table name to list of column schema rows
    """
    if content_tables_by_table is None:
        content_tables_by_table = {}
    if connectors_reference is None:
        connectors_reference = {}
    if parsers_by_table is None:
        parsers_by_table = {}
    if asim_parsers_by_table is None:
        asim_parsers_by_table = {}
    if content_filter_fields_lookup is None:
        content_filter_fields_lookup = {}
    if content_source_lookup is None:
        content_source_lookup = {}
    if table_schemas_by_table is None:
        table_schemas_by_table = {}
    
    table_dir = output_dir / "tables"
    table_dir.mkdir(parents=True, exist_ok=True)
    
    pages_created = 0
    generated_files: Set[str] = set()  # Track generated filenames to avoid case-insensitive collisions
    
    for table, info in sorted(tables_map.items()):
        num_solutions = len(info['solutions'])
        num_connectors = len(info['connectors'])
        
        # Generate page for ALL tables now (removed condition that required multiple solutions/connectors)
        
        filename = sanitize_anchor(table)
        # Skip if we've already generated a file with this name (case collision)
        if filename in generated_files:
            continue
        generated_files.add(filename)
        
        table_path = table_dir / f"{filename}.md"
        
        # Get reference data from tables_reference CSV
        table_ref = tables_reference.get(table, {})
        
        with table_path.open("w", encoding="utf-8") as f:
            f.write(f"# {table}\n\n")
            
            # Browse navigation at top
            write_browse_section(f, 'table-page', "../")
            f.write("---\n\n")
            
            # Check if this is an internal use table
            # Only custom tables (_CL suffix) that are in INTERNAL_TABLES should show the note
            # Standard Sentinel tables (SecurityAlert, etc.) may be categorized as "Internal" in Azure Monitor
            # but they are not solution-specific internal use tables
            if table in INTERNAL_TABLES and table.endswith('_CL'):
                # Find solutions that use this table from content_tables_by_table
                solutions_using = sorted(set(row.get('solution_name', '') for row in content_tables_by_table.get(table, []) if row.get('solution_name', '')))
                if len(solutions_using) == 1:
                    solution_link = f"[{solutions_using[0]}](../solutions/{sanitize_filename(solutions_using[0])}.md)"
                    f.write(f"> **Internal Use Table:** This table is created and used internally by the {solution_link} solution. It is written to by playbooks for solution-specific data storage.\n\n")
                elif solutions_using:
                    solution_links = [f"[{s}](../solutions/{sanitize_filename(s)}.md)" for s in solutions_using]
                    f.write(f"> **Internal Use Table:** This table is created and used internally by the following solutions: {', '.join(solution_links)}. It is written to by playbooks for solution-specific data storage.\n\n")
                else:
                    f.write(f"> **Internal Use Table:** This table is created and used internally by solutions for playbook data storage.\n\n")
            
            # Check for XDR-only tables (not in Azure Monitor Log Analytics)
            source_azure_monitor = table_ref.get('source_azure_monitor', '').lower()
            source_defender_xdr = table_ref.get('source_defender_xdr', '').lower()
            if source_azure_monitor == 'no' and source_defender_xdr == 'yes':
                f.write("> **Defender XDR Only:** This table is available in Microsoft Defender XDR advanced hunting but is not available in the Azure Monitor Log Analytics table reference.\n\n")
            
            # Description from reference CSV
            description = table_ref.get('description', '')
            if description:
                f.write(f"{description}\n\n")
            
            # Metadata table - exclude Table Name (redundant with title)
            # Collect attributes to check if table would be empty
            attributes = []
            
            category = table_ref.get('category', '')
            if category:
                attributes.append(('Category', category))
            
            # Custom Log V1 flag
            is_clv1 = table_ref.get('is_clv1', '').lower() == 'true'
            if is_clv1:
                attributes.append(('Custom Log V1', f'Yes {CLV1_ICON} — uses type-suffixed column names'))
            
            # Table characteristics from reference CSV
            # Build source links for inline attribution
            feature_support_link = ' ([source](https://learn.microsoft.com/azure/azure-monitor/reference/tables-features))' if table_ref.get('source_feature_support', '').lower() == 'yes' else ''
            sentinel_tables_link = ' ([source](https://learn.microsoft.com/azure/sentinel/data-connectors-reference))' if table_ref.get('source_sentinel_tables', '').lower() == 'yes' else ''

            basic_logs = table_ref.get('basic_logs_eligible', '')
            if basic_logs:
                basic_logs_display = "✓ Yes" if basic_logs.lower() == 'yes' else "✗ No" if basic_logs.lower() == 'no' else basic_logs
                attributes.append(('Basic Logs Eligible', basic_logs_display + feature_support_link))
            
            supports_transforms = table_ref.get('supports_transformations', '')
            if supports_transforms:
                transforms_display = "✓ Yes" if supports_transforms.lower() == 'yes' else "✗ No" if supports_transforms.lower() == 'no' else supports_transforms
                attributes.append(('Supports Transformations', transforms_display + feature_support_link))
            
            ingestion_api = table_ref.get('ingestion_api_supported', '')
            if ingestion_api:
                ingestion_display = "✓ Yes" if ingestion_api.lower() == 'yes' else "✗ No" if ingestion_api.lower() == 'no' else ingestion_api
                attributes.append(('Ingestion API Supported', ingestion_display))
            
            lake_only = table_ref.get('lake_only_supported', '')
            if lake_only:
                lake_only_display = "✓ Yes" if lake_only.lower() == 'yes' else "✗ No" if lake_only.lower() == 'no' else lake_only
                attributes.append(('Lake-Only Ingestion', lake_only_display + sentinel_tables_link))
            
            search_job = table_ref.get('search_job_support', '')
            if search_job:
                search_display = "✓ Yes" if search_job.lower() == 'yes' else "✗ No" if search_job.lower() == 'no' else search_job
                attributes.append(('Search Job Support', search_display + feature_support_link))
            
            plan = table_ref.get('plan', '')
            if plan:
                attributes.append(('Plan', plan))
            
            # Documentation references - show all doc sources with links
            azure_monitor_link = table_ref.get('azure_monitor_doc_link', '')
            defender_xdr_link = table_ref.get('defender_xdr_doc_link', '')
            
            # Generate fallback Azure Monitor link if table is in Azure Monitor reference but no link stored
            if not azure_monitor_link and table_ref.get('source_azure_monitor', '').lower() == 'yes':
                azure_monitor_link = f"https://learn.microsoft.com/azure/azure-monitor/reference/tables/{table.lower()}"
            
            doc_refs = []
            if azure_monitor_link:
                doc_refs.append(('Azure Monitor Tables Reference', azure_monitor_link))
            if defender_xdr_link:
                doc_refs.append(('Defender XDR Advanced Hunting Schema', defender_xdr_link))

            if table_ref.get('source_ingestion_api', '').lower() == 'yes':
                doc_refs.append(('Azure Monitor Logs Ingestion API', 'https://learn.microsoft.com/azure/azure-monitor/logs/logs-ingestion-api-overview'))
            
            if doc_refs:
                for doc_name, doc_url in doc_refs:
                    attributes.append((doc_name, f"[View Documentation]({doc_url})"))
            
            # Only write attribute table if there are attributes
            if attributes:
                f.write("| Attribute | Value |\n")
                f.write("|:----------|:------|\n")
                for attr_name, attr_value in attributes:
                    f.write(f"| **{attr_name}** | {attr_value} |\n")
                f.write("\n")
            
            # Build and write Table of Contents
            toc_entries = []
            _has_schema = bool(table_schemas_by_table.get(table, []))
            _has_schema_refs = bool(get_schema_references(table))
            _has_additional_info = bool(get_doc_override('table', table, 'additional_information'))
            _has_solutions = bool(info['solutions'])
            _has_connectors = bool(info['connectors'])
            _has_content_items = bool(content_tables_by_table.get(table, []))
            _table_asim = asim_parsers_by_table.get(table, [])
            _table_non_asim = parsers_by_table.get(table, [])
            _has_parsers = bool(_table_asim) or bool(_table_non_asim)
            _has_resource_types = bool(table_ref.get('resource_types', '')) and table_ref.get('resource_types', '') != '-'
            _has_retention = bool(table_ref.get('retention_default', '')) or bool(table_ref.get('retention_max', ''))

            if _has_schema:
                toc_entries.append(("Schema", "schema"))
            if _has_schema_refs:
                toc_entries.append(("Schema References", "schema-references"))
            if _has_additional_info:
                toc_entries.append(("Additional Information", "additional-information"))
            if _has_solutions:
                toc_entries.append(("Solutions", "solutions"))
            if _has_connectors:
                toc_entries.append(("Connectors", "connectors"))
            if _has_content_items:
                toc_entries.append(("Content Items", "content-items-using-this-table"))
            if _has_parsers:
                toc_entries.append(("Parsers", "parsers-using-this-table"))
            if _has_resource_types:
                toc_entries.append(("Resource Types", "resource-types"))
            if _has_retention:
                toc_entries.append(("Retention", "retention"))

            if len(toc_entries) > 2:
                f.write("## Contents\n\n")
                for title, anchor in toc_entries:
                    f.write(f"- [{title}](#{anchor})\n")
                f.write("\n")

            # Schema section - show column definitions if available
            schema_columns = table_schemas_by_table.get(table, [])
            if schema_columns:
                # Deduplicate columns: if same column appears from multiple sources, keep all but show source
                # Sort by column name for readability
                sorted_columns = sorted(schema_columns, key=lambda c: c.get('column_name', '').lower())
                
                # Check if we need Description and Source columns
                has_descriptions = any(c.get('description', '').strip() for c in sorted_columns)
                sources = set(c.get('source', '').strip() for c in sorted_columns if c.get('source', '').strip())
                has_multiple_sources = len(sources) > 1
                
                # Collect unique source URLs per source type for the header
                source_urls: Dict[str, Set[str]] = defaultdict(set)
                for col in sorted_columns:
                    col_source = col.get('source', '').strip()
                    col_url = col.get('source_url', '').strip()
                    if col_source and col_url:
                        source_urls[col_source].add(col_url)
                
                # Deduplicate: keep unique (column_name, column_type) pairs
                # If same column appears from multiple sources, merge them
                seen = {}
                for col in sorted_columns:
                    col_name = col.get('column_name', '').strip()
                    col_type = col.get('column_type', '').strip()
                    col_desc = col.get('description', '').strip()
                    col_source = col.get('source', '').strip()
                    key = col_name.lower()
                    if key not in seen:
                        seen[key] = {
                            'name': col_name,
                            'type': col_type,
                            'description': col_desc,
                            'sources': [col_source] if col_source else [],
                        }
                    else:
                        # Merge: prefer non-empty description, collect sources
                        if col_desc and not seen[key]['description']:
                            seen[key]['description'] = col_desc
                        if col_source and col_source not in seen[key]['sources']:
                            seen[key]['sources'].append(col_source)
                        # Prefer non-empty type
                        if col_type and not seen[key]['type']:
                            seen[key]['type'] = col_type
                
                unique_columns = sorted(seen.values(), key=lambda c: c['name'].lower())
                
                f.write(f"## Schema ({len(unique_columns)} columns)\n\n")
                
                # Source attribution with links
                source_labels = {
                    'Azure Monitor docs': 'Azure Monitor documentation',
                    'DCR': 'Data Collection Rule definition',
                    'KQL validation': 'KQL validation test schema',
                }
                source_parts = []
                for src in sorted(source_urls.keys()):
                    label = source_labels.get(src, src)
                    urls = sorted(source_urls[src])
                    if len(urls) == 1:
                        source_parts.append(f"[{label}]({urls[0]})")
                    else:
                        # Multiple URLs for same source type - link to first, note count
                        links = ', '.join(f"[{i+1}]({u})" for i, u in enumerate(urls))
                        source_parts.append(f"{label} ({links})")
                if source_parts:
                    f.write(f"**Source:** {' · '.join(source_parts)}\n\n")
                
                # Build header based on available data
                if has_descriptions and has_multiple_sources:
                    f.write("| Column Name | Type | Description | Source |\n")
                    f.write("|:------------|:-----|:------------|:-------|\n")
                    for col in unique_columns:
                        source_display = ', '.join(col['sources']) if col['sources'] else ''
                        f.write(f"| {col['name']} | {col['type']} | {col['description']} | {source_display} |\n")
                elif has_descriptions:
                    f.write("| Column Name | Type | Description |\n")
                    f.write("|:------------|:-----|:------------|\n")
                    for col in unique_columns:
                        f.write(f"| {col['name']} | {col['type']} | {col['description']} |\n")
                elif has_multiple_sources:
                    f.write("| Column Name | Type | Source |\n")
                    f.write("|:------------|:-----|:-------|\n")
                    for col in unique_columns:
                        source_display = ', '.join(col['sources']) if col['sources'] else ''
                        f.write(f"| {col['name']} | {col['type']} | {source_display} |\n")
                else:
                    f.write("| Column Name | Type |\n")
                    f.write("|:------------|:-----|\n")
                    for col in unique_columns:
                        f.write(f"| {col['name']} | {col['type']} |\n")
                
                f.write("\n")
            
            # Schema References section - links to official documentation
            schema_refs = get_schema_references(table)
            # Prefer the table-specific Azure Monitor / Defender XDR reference
            # page (which documents the actual column schema) over the generic
            # fallback. Recomputed locally so it stays correct for categoryless
            # Azure Monitor tables flagged via the tables-features reference.
            sr_am_link = table_ref.get('azure_monitor_doc_link', '')
            if not sr_am_link and table_ref.get('source_azure_monitor', '').lower() == 'yes':
                sr_am_link = f"https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/{table.lower()}"
            sr_xdr_link = table_ref.get('defender_xdr_doc_link', '')
            specific_refs: List[Tuple[str, str]] = []
            if sr_am_link:
                specific_refs.append((f"{table} Schema Reference (Azure Monitor)", sr_am_link))
            if sr_xdr_link:
                specific_refs.append((f"{table} Schema Reference (Defender XDR)", sr_xdr_link))
            if specific_refs:
                # A table-specific reference exists; drop the generic fallback,
                # but keep any curated table-name-specific entry.
                schema_refs = specific_refs + [
                    r for r in schema_refs if r[0] != "Data Source Schema Reference"
                ]
            if schema_refs:
                f.write("## Schema References\n\n")
                f.write("Official Microsoft Learn documentation for field/column information:\n\n")
                for ref_name, ref_url in schema_refs:
                    f.write(f"- [{ref_name}]({ref_url})\n")
                f.write("\n")
            
            # Additional Information section from overrides
            additional_info = get_doc_override('table', table, 'additional_information')
            if additional_info:
                f.write("## Additional Information\n\n")
                f.write(f"{format_additional_info(additional_info)}\n\n")
            
            # Solutions using this table - bullet list
            if info['solutions']:
                f.write(f"## Solutions ({len(info['solutions'])})\n\n")
                f.write("This table is used by the following solutions:\n\n")
                for name in sorted(info['solutions']):
                    f.write(f"- [{name}](../solutions/{sanitize_filename(name)}.md)\n")
                f.write("\n")
            
            # Connectors ingesting this table - table format with selection criteria
            if info['connectors']:
                f.write(f"## Connectors ({len(info['connectors'])})\n\n")
                f.write("This table is ingested by the following connectors:\n\n")
                
                # Check if all connectors have the same selection criteria
                connector_criteria_list = []
                for cid, title in info['connectors']:
                    if connectors_reference and cid in connectors_reference:
                        conn_filter_fields = connectors_reference[cid].get('filter_fields', '')
                        if conn_filter_fields:
                            criteria_by_table = parse_filter_fields(conn_filter_fields)
                            if table in criteria_by_table and criteria_by_table[table]:
                                raw_criteria = ' and '.join(criteria_by_table[table])
                                connector_criteria_list.append(raw_criteria)
                            else:
                                connector_criteria_list.append('')
                        else:
                            connector_criteria_list.append('')
                    else:
                        connector_criteria_list.append('')
                
                # Check if all criteria are the same (and non-empty)
                unique_conn_criteria = set(c for c in connector_criteria_list if c)
                all_same_conn_criteria = len(unique_conn_criteria) == 1 and len([c for c in connector_criteria_list if c]) == len(info['connectors'])
                
                if all_same_conn_criteria:
                    common_criteria = format_selection_criteria(list(unique_conn_criteria)[0])
                    f.write(f"**Selection Criteria:** {common_criteria}\n\n")
                    f.write("| Connector |\n")
                    f.write("|:----------|\n")
                    for cid, title in sorted(info['connectors']):
                        f.write(f"| [{title}](../connectors/{sanitize_filename(cid)}.md) |\n")
                else:
                    f.write("| Connector | Selection Criteria |\n")
                    f.write("|:----------|:-------------------|\n")
                    for cid, title in sorted(info['connectors']):
                        # Get selection criteria for this table from connector's filter_fields
                        selection_criteria = ""
                        if connectors_reference and cid in connectors_reference:
                            conn_filter_fields = connectors_reference[cid].get('filter_fields', '')
                            if conn_filter_fields:
                                criteria_by_table = parse_filter_fields(conn_filter_fields)
                                if table in criteria_by_table:
                                    criteria_list = criteria_by_table[table]
                                    if criteria_list:
                                        raw_criteria = ' and '.join(criteria_list)
                                        selection_criteria = format_selection_criteria(raw_criteria)
                        f.write(f"| [{title}](../connectors/{sanitize_filename(cid)}.md) | {selection_criteria} |\n")
                f.write("\n")
            
            # Vendor/Product section for CommonSecurityLog and ASim* tables
            is_vendor_product_table = (table == 'CommonSecurityLog' or 
                                       table.startswith('ASim') or 
                                       table.startswith('_ASim') or
                                       table.startswith('_Im_'))
            if is_vendor_product_table and info['connectors'] and connectors_reference:
                # Collect vendor/product pairs from all connectors for this table
                vendor_products = []  # List of (vendor, product, connector_id, connector_title)
                for cid, title in info['connectors']:
                    if cid in connectors_reference:
                        conn_ref = connectors_reference[cid]
                        vendors = conn_ref.get('event_vendor', '')
                        products = conn_ref.get('event_product', '')
                        
                        # Parse semicolon-separated values
                        vendor_list = [v.strip() for v in vendors.split(';') if v.strip()] if vendors else []
                        product_list = [p.strip() for p in products.split(';') if p.strip()] if products else []
                        
                        if vendor_list or product_list:
                            for vendor in vendor_list or ['']:
                                for product in product_list or ['']:
                                    if vendor or product:
                                        vendor_products.append((vendor, product, cid, title))
                
                # Note: Vendors and Products section removed - this information is now shown
                # in the Selection Criteria Summary section with the filter field values
                pass
            
            f.write("---\n\n")
            
            # Collect all selection criteria for this table (for summary section)
            # Format: {criteria_string: {'connectors': count, 'content': count, 'asim_parsers': count, 'other_parsers': count}}
            criteria_stats: Dict[str, Dict[str, int]] = defaultdict(lambda: {'connectors': 0, 'content': 0, 'asim_parsers': 0, 'other_parsers': 0})
            
            # Collect connector selection criteria for stats
            if info['connectors'] and connectors_reference:
                for cid, title in info['connectors']:
                    if cid in connectors_reference:
                        conn_filter_fields = connectors_reference[cid].get('filter_fields', '')
                        if conn_filter_fields:
                            criteria_by_table = parse_filter_fields(conn_filter_fields)
                            if table in criteria_by_table and criteria_by_table[table]:
                                raw_criteria = ' and '.join(criteria_by_table[table])
                                # Normalize operators for consistent counting
                                normalized_criteria = normalize_selection_criteria(raw_criteria)
                                criteria_stats[normalized_criteria]['connectors'] += 1
            
            # Content Items section (analytics rules, hunting queries, etc. that use this table)
            table_content_items = content_tables_by_table.get(table, [])
            if table_content_items:
                # Group by content type
                content_by_type: Dict[str, List[Dict[str, str]]] = defaultdict(list)
                for item in table_content_items:
                    content_type = item.get('content_type', 'unknown')
                    content_by_type[content_type].append(item)
                
                content_type_names = {
                    'analytic_rule': 'Analytic Rules',
                    'custom_detection': 'ISOC Customer Detections',
                    'hunting_query': 'Hunting Queries',
                    'workbook': 'Workbooks',
                    'defender_workbook': 'ISOC Workbooks',
                    'playbook': 'Playbooks',
                    'parser': 'Parsers',
                    'watchlist': 'Watchlists',
                }
                
                f.write(f"## Content Items Using This Table ({len(table_content_items)})\n\n")
                
                for content_type in ['analytic_rule', 'custom_detection', 'hunting_query', 'workbook', 'defender_workbook', 'parser']:
                    items = content_by_type.get(content_type, [])
                    if not items:
                        continue
                    
                    type_name = content_type_names.get(content_type, content_type.replace('_', ' ').title())
                    f.write(f"### {type_name} ({len(items)})\n\n")
                    
                    # Group by solution for better organization, and by content_source for no-solution items
                    items_by_solution: Dict[str, List[Dict[str, str]]] = defaultdict(list)
                    standalone_items: List[Dict[str, str]] = []
                    github_only_items: List[Dict[str, str]] = []
                    
                    for item in items:
                        solution = item.get('solution_name', '')
                        content_key = get_content_item_key(item)
                        content_source = content_source_lookup.get(content_key, 'Solution')
                        
                        if solution and content_source == 'Solution':
                            items_by_solution[solution].append(item)
                        elif solution and content_source == 'Standalone':
                            standalone_items.append(item)
                        elif content_source == 'GitHub Only' or not solution:
                            github_only_items.append(item)
                        else:
                            items_by_solution[solution].append(item)
                        
                        # Collect criteria for stats
                        criteria = get_item_selection_criteria(item, table, content_filter_fields_lookup)
                        if criteria:
                            # Normalize operators for consistent counting
                            normalized_criteria = normalize_selection_criteria(criteria)
                            criteria_stats[normalized_criteria]['content'] += 1
                    
                    # Singular label for column header
                    content_type_singular = {
                        'analytic_rule': 'Analytic Rule',
                        'hunting_query': 'Hunting Query',
                        'workbook': 'Workbook',
                        'playbook': 'Playbook',
                        'parser': 'Parser',
                        'watchlist': 'Watchlist',
                    }
                    col_label = content_type_singular.get(content_type, 'Content Item')

                    # Write Solution-based items using smart helper
                    for solution_name, sol_items in sorted(items_by_solution.items()):
                        solution_filename = sanitize_filename(solution_name) + ".md"
                        header = f"**In solution [{solution_name}](../solutions/{solution_filename}):**"
                        write_content_items_section(f, sol_items, header, table, content_filter_fields_lookup, "../content/", col_label)
                    
                    # Write Standalone items
                    if standalone_items:
                        write_content_items_section(f, standalone_items, "**Standalone Content:**", table, content_filter_fields_lookup, "../content/", col_label)
                    
                    # Write GitHub Only items
                    if github_only_items:
                        # Set solution_name for proper link generation
                        for item in github_only_items:
                            if not item.get('solution_name'):
                                item['solution_name'] = 'GitHub Only'
                        write_content_items_section(f, github_only_items, "**GitHub Only:**", table, content_filter_fields_lookup, "../content/", col_label)
                
                # Add footnote if any content items have status flags
                has_unlisted = any(item.get('not_in_solution_json', 'false') == 'true' for item in table_content_items)
                if has_unlisted:
                    f.write("> ⚠️ Items marked with ⚠️ are not listed in their Solution JSON file. They were discovered by scanning solution folders.\n\n")
            
            # Parsers section - show both ASIM and non-ASIM parsers that use this table
            # (Moved before Resource Types per user request)
            table_asim_parsers = asim_parsers_by_table.get(table, [])
            table_non_asim_parsers = parsers_by_table.get(table, [])
            total_parsers = len(table_asim_parsers) + len(table_non_asim_parsers)
            
            if total_parsers > 0:
                f.write(f"## Parsers Using This Table ({total_parsers})\n\n")
                
                # ASIM Parsers section
                if table_asim_parsers:
                    # Check if all ASIM parsers have the same selection criteria
                    asim_criteria_list = []
                    for parser in table_asim_parsers:
                        parser_filter_fields = parser.get('filter_fields', '')
                        if parser_filter_fields:
                            criteria_by_table = parse_filter_fields(parser_filter_fields)
                            if table in criteria_by_table and criteria_by_table[table]:
                                raw_criteria = ' and '.join(criteria_by_table[table])
                                asim_criteria_list.append(raw_criteria)
                                # Normalize operators for consistent counting
                                normalized_criteria = normalize_selection_criteria(raw_criteria)
                                criteria_stats[normalized_criteria]['asim_parsers'] += 1
                            else:
                                asim_criteria_list.append('')
                        else:
                            asim_criteria_list.append('')
                    
                    # Check if all criteria are the same (and non-empty)
                    unique_asim_criteria = set(c for c in asim_criteria_list if c)
                    all_same_asim_criteria = len(unique_asim_criteria) == 1 and len([c for c in asim_criteria_list if c]) == len(table_asim_parsers)
                    
                    if all_same_asim_criteria:
                        common_criteria = format_selection_criteria(list(unique_asim_criteria)[0])
                        f.write(f"### ASIM Parsers ({len(table_asim_parsers)}) — Selection Criteria: {common_criteria}\n\n")
                        f.write("| Parser | Schema | Product |\n")
                        f.write("|:-------|:-------|:--------|\n")
                    else:
                        f.write(f"### ASIM Parsers ({len(table_asim_parsers)})\n\n")
                        f.write("| Parser | Schema | Product | Selection Criteria |\n")
                        f.write("|:-------|:-------|:--------|:-------------------|\n")
                    
                    for parser in sorted(table_asim_parsers, key=lambda p: (p.get('schema', ''), p.get('parser_name', ''))):
                        parser_name = parser.get('parser_name', '')
                        schema = parser.get('schema', '')
                        product = parser.get('product_name', '')
                        parser_filename = sanitize_anchor(parser_name)
                        
                        if all_same_asim_criteria:
                            f.write(f"| [{parser_name}](../asim/{parser_filename}.md) | {schema} | {product} |\n")
                        else:
                            # Get selection criteria for this table from parser's filter_fields
                            selection_criteria = ""
                            parser_filter_fields = parser.get('filter_fields', '')
                            if parser_filter_fields:
                                criteria_by_table = parse_filter_fields(parser_filter_fields)
                                if table in criteria_by_table:
                                    criteria_list = criteria_by_table[table]
                                    if criteria_list:
                                        raw_criteria = ' and '.join(criteria_list)
                                        selection_criteria = format_selection_criteria(raw_criteria)
                            f.write(f"| [{parser_name}](../asim/{parser_filename}.md) | {schema} | {product} | {selection_criteria} |\n")
                    f.write("\n")
                
                # Non-ASIM Parsers section
                if table_non_asim_parsers:
                    # Check if all non-ASIM parsers have the same selection criteria
                    other_criteria_list = []
                    for parser in table_non_asim_parsers:
                        parser_filter_fields = parser.get('filter_fields', '')
                        if parser_filter_fields:
                            criteria_by_table = parse_filter_fields(parser_filter_fields)
                            if table in criteria_by_table and criteria_by_table[table]:
                                raw_criteria = ' and '.join(criteria_by_table[table])
                                other_criteria_list.append(raw_criteria)
                                # Normalize operators for consistent counting
                                normalized_criteria = normalize_selection_criteria(raw_criteria)
                                criteria_stats[normalized_criteria]['other_parsers'] += 1
                            else:
                                other_criteria_list.append('')
                        else:
                            other_criteria_list.append('')
                    
                    # Check if all criteria are the same (and non-empty)
                    unique_other_criteria = set(c for c in other_criteria_list if c)
                    all_same_other_criteria = len(unique_other_criteria) == 1 and len([c for c in other_criteria_list if c]) == len(table_non_asim_parsers)
                    
                    if all_same_other_criteria:
                        common_criteria = format_selection_criteria(list(unique_other_criteria)[0])
                        f.write(f"### Other Parsers ({len(table_non_asim_parsers)}) — Selection Criteria: {common_criteria}\n\n")
                        f.write("| Parser | Solution |\n")
                        f.write("|:-------|:---------|\n")
                    else:
                        f.write(f"### Other Parsers ({len(table_non_asim_parsers)})\n\n")
                        f.write("| Parser | Solution | Selection Criteria |\n")
                        f.write("|:-------|:---------|:-------------------|\n")
                    
                    for parser in sorted(table_non_asim_parsers, key=lambda p: p.get('parser_name', '')):
                        parser_name = parser.get('parser_name', '')
                        solution_name = parser.get('solution_name', '')
                        discovered = parser.get('discovered', 'false') == 'true'
                        parser_filename = sanitize_anchor(parser_name)
                        
                        # Format solution link with discovered flag (⚠️) if applicable
                        if solution_name:
                            solution_link = f"[{solution_name}](../solutions/{sanitize_filename(solution_name)}.md)"
                            if discovered:
                                solution_link += " ⚠️"
                        else:
                            solution_link = "*(Legacy)*"
                        
                        if all_same_other_criteria:
                            f.write(f"| [{parser_name}](../parsers/{parser_filename}.md) | {solution_link} |\n")
                        else:
                            # Get selection criteria for this table from parser's filter_fields
                            selection_criteria = ""
                            parser_filter_fields = parser.get('filter_fields', '')
                            if parser_filter_fields:
                                criteria_by_table = parse_filter_fields(parser_filter_fields)
                                if table in criteria_by_table:
                                    criteria_list = criteria_by_table[table]
                                    if criteria_list:
                                        raw_criteria = ' and '.join(criteria_list)
                                        selection_criteria = format_selection_criteria(raw_criteria)
                            f.write(f"| [{parser_name}](../parsers/{parser_filename}.md) | {solution_link} | {selection_criteria} |\n")
                    f.write("\n")
                    
                    # Add footnote for discovered parsers
                    has_discovered = any(p.get('discovered', 'false') == 'true' for p in table_non_asim_parsers)
                    if has_discovered:
                        f.write("> ⚠️ Parsers marked with ⚠️ are not listed in their Solution JSON file.\n\n")
            
            # Additional reference information (moved after Parsers section)
            resource_types = table_ref.get('resource_types', '')
            if resource_types and resource_types != '-':
                f.write("## Resource Types\n\n")
                f.write("This table collects data from the following Azure resource types:\n\n")
                for rt in resource_types.split(','):
                    rt = rt.strip()
                    if rt:
                        f.write(f"- `{rt}`\n")
                f.write("\n")
            
            # Selection Criteria Summary section
            if criteria_stats:
                # Calculate totals for the header
                total_criteria = len(criteria_stats)
                total_connectors = sum(c['connectors'] for c in criteria_stats.values())
                total_content = sum(c['content'] for c in criteria_stats.values())
                total_asim = sum(c['asim_parsers'] for c in criteria_stats.values())
                total_parsers = sum(c['other_parsers'] for c in criteria_stats.values())
                total_all = total_connectors + total_content + total_asim + total_parsers
                
                f.write(f"## Selection Criteria Summary ({total_criteria} criteria, {total_all} total references)\n\n")
                f.write(f"References by type: {total_connectors} connectors, {total_content} content items, {total_asim} ASIM parsers, {total_parsers} other parsers.\n\n")
                f.write("| Selection Criteria | Connectors | Content Items | ASIM Parsers | Other Parsers | Total |\n")
                f.write("|:-------------------|:----------:|:-------------:|:------------:|:-------------:|:-----:|\n")
                
                # Sort by total count descending
                for criteria, counts in sorted(criteria_stats.items(), 
                                               key=lambda x: sum(x[1].values()), reverse=True):
                    formatted = format_selection_criteria(criteria)
                    row_total = sum(counts.values())
                    conn_count = counts['connectors'] if counts['connectors'] > 0 else '-'
                    content_count = counts['content'] if counts['content'] > 0 else '-'
                    asim_count = counts['asim_parsers'] if counts['asim_parsers'] > 0 else '-'
                    other_count = counts['other_parsers'] if counts['other_parsers'] > 0 else '-'
                    f.write(f"| {formatted} | {conn_count} | {content_count} | {asim_count} | {other_count} | **{row_total}** |\n")
                
                # Totals row
                f.write(f"| **Total** | **{total_connectors}** | **{total_content}** | **{total_asim}** | **{total_parsers}** | **{total_all}** |\n")
                f.write("\n")
                
                # Build field-specific stats by parsing each criteria into field-value pairs
                # Structure: {field_name: {(op, value): {'connectors': n, 'content': n, 'asim_parsers': n, 'other_parsers': n}}}
                field_stats: Dict[str, Dict[Tuple[str, str], Dict[str, int]]] = defaultdict(
                    lambda: defaultdict(lambda: {'connectors': 0, 'content': 0, 'asim_parsers': 0, 'other_parsers': 0})
                )
                
                for criteria, counts in criteria_stats.items():
                    field_values = parse_criteria_into_field_values(criteria)
                    for field_name, op_value_list in field_values.items():
                        for op, value in op_value_list:
                            field_stats[field_name][(op, value)]['connectors'] += counts['connectors']
                            field_stats[field_name][(op, value)]['content'] += counts['content']
                            field_stats[field_name][(op, value)]['asim_parsers'] += counts['asim_parsers']
                            field_stats[field_name][(op, value)]['other_parsers'] += counts['other_parsers']
                
                # Define paired fields that should be displayed together
                paired_fields = [
                    ('DeviceProduct', 'DeviceVendor'),
                    ('EventProduct', 'EventVendor'),
                    ('Facility', 'ProcessName'),
                ]
                
                # Track which fields have been written as pairs
                paired_field_names = set()
                for f1, f2 in paired_fields:
                    paired_field_names.add(f1)
                    paired_field_names.add(f2)
                
                # Write paired field tables
                for field1, field2 in paired_fields:
                    stats1 = field_stats.get(field1, {})
                    stats2 = field_stats.get(field2, {})
                    
                    if not stats1 and not stats2:
                        continue
                    
                    f.write(f"### {field1} / {field2}\n\n")
                    f.write(f"| {field1} | {field2} | Connectors | Content Items | ASIM Parsers | Other Parsers | Total |\n")
                    f.write("|:---------|:---------|:----------:|:-------------:|:------------:|:-------------:|:-----:|\n")
                    
                    # Collect all unique op-value combinations for both fields
                    # We need to show each combination that appears together in criteria
                    # Build a combined view from the original criteria
                    combined_stats: Dict[Tuple[Tuple[str, str], Tuple[str, str]], Dict[str, int]] = defaultdict(
                        lambda: {'connectors': 0, 'content': 0, 'asim_parsers': 0, 'other_parsers': 0}
                    )
                    
                    for criteria, counts in criteria_stats.items():
                        field_values = parse_criteria_into_field_values(criteria)
                        f1_values = field_values.get(field1, [('', '')])
                        f2_values = field_values.get(field2, [('', '')])
                        
                        # If either field is present, add to combined stats
                        if field1 in field_values or field2 in field_values:
                            # If one field is missing, use empty placeholder
                            if not f1_values:
                                f1_values = [('', '')]
                            if not f2_values:
                                f2_values = [('', '')]
                            
                            # Create combinations
                            for f1_op, f1_val in f1_values:
                                for f2_op, f2_val in f2_values:
                                    key = ((f1_op, f1_val), (f2_op, f2_val))
                                    combined_stats[key]['connectors'] += counts['connectors']
                                    combined_stats[key]['content'] += counts['content']
                                    combined_stats[key]['asim_parsers'] += counts['asim_parsers']
                                    combined_stats[key]['other_parsers'] += counts['other_parsers']
                    
                    # Sort by total count descending
                    for (f1_key, f2_key), counts in sorted(combined_stats.items(),
                                                           key=lambda x: sum(x[1].values()), reverse=True):
                        f1_op, f1_val = f1_key
                        f2_op, f2_val = f2_key
                        
                        # Format display values
                        f1_display = format_field_value_display(f1_op, f1_val) if f1_val else ''
                        f2_display = format_field_value_display(f2_op, f2_val) if f2_val else ''
                        
                        row_total = sum(counts.values())
                        conn_count = counts['connectors'] if counts['connectors'] > 0 else '-'
                        content_count = counts['content'] if counts['content'] > 0 else '-'
                        asim_count = counts['asim_parsers'] if counts['asim_parsers'] > 0 else '-'
                        other_count = counts['other_parsers'] if counts['other_parsers'] > 0 else '-'
                        f.write(f"| {f1_display} | {f2_display} | {conn_count} | {content_count} | {asim_count} | {other_count} | **{row_total}** |\n")
                    
                    f.write("\n")
                
                # Write individual field tables for non-paired fields
                for field_name in sorted(field_stats.keys()):
                    if field_name in paired_field_names:
                        continue
                    
                    stats = field_stats[field_name]
                    if not stats:
                        continue
                    
                    f.write(f"### {field_name}\n\n")
                    f.write("| Value | Connectors | Content Items | ASIM Parsers | Other Parsers | Total |\n")
                    f.write("|:------|:----------:|:-------------:|:------------:|:-------------:|:-----:|\n")
                    
                    # Sort by total count descending
                    for (op, value), counts in sorted(stats.items(),
                                                      key=lambda x: sum(x[1].values()), reverse=True):
                        display = format_field_value_display(op, value)
                        row_total = sum(counts.values())
                        conn_count = counts['connectors'] if counts['connectors'] > 0 else '-'
                        content_count = counts['content'] if counts['content'] > 0 else '-'
                        asim_count = counts['asim_parsers'] if counts['asim_parsers'] > 0 else '-'
                        other_count = counts['other_parsers'] if counts['other_parsers'] > 0 else '-'
                        f.write(f"| {display} | {conn_count} | {content_count} | {asim_count} | {other_count} | **{row_total}** |\n")
                    
                    f.write("\n")
            
            # Retention information
            retention_default = table_ref.get('retention_default', '')
            retention_max = table_ref.get('retention_max', '')
            if retention_default or retention_max:
                f.write("## Retention\n\n")
                if retention_default:
                    f.write(f"- **Default Retention:** {retention_default}\n")
                if retention_max:
                    f.write(f"- **Maximum Retention:** {retention_max}\n")
                f.write("\n")
            
            # Navigation
            f.write("---\n\n")
            write_browse_section(f, 'table-page', "../")
        
        pages_created += 1
    
    print(f"Generated {pages_created} individual table pages")


def generate_connector_pages(solutions: Dict[str, List[Dict[str, str]]], output_dir: Path, 
                            tables_reference: Dict[str, Dict[str, str]],
                            solutions_dir: Path = None,
                            connectors_reference: Dict[str, Dict[str, str]] = None) -> None:
    """Generate individual connector documentation pages.
    
    Args:
        solutions: Dictionary of solution name to list of connector entries
        output_dir: Output directory for documentation
        tables_reference: Dictionary of table metadata
        solutions_dir: Path to Solutions directory for reading additional markdown files
        connectors_reference: Dictionary of connector metadata from connectors.csv (includes not_in_solution_json)
    """
    if connectors_reference is None:
        connectors_reference = {}
    
    connector_dir = output_dir / "connectors"
    connector_dir.mkdir(parents=True, exist_ok=True)
    
    # Group all data by connector_id
    by_connector: Dict[str, Dict[str, any]] = defaultdict(lambda: {
        'entries': [],
        'solutions': set(),
        'tables': set()
    })
    
    for solution_name, connectors in solutions.items():
        for conn in connectors:
            connector_id = conn.get('connector_id', '')
            # Skip entries with empty connector_id (solutions without connectors)
            if not connector_id.strip():
                continue
            by_connector[connector_id]['entries'].append(conn)
            by_connector[connector_id]['solutions'].add(solution_name)
            by_connector[connector_id]['tables'].add(conn.get('Table', ''))
    
    # Generate a page for each connector
    for connector_id, data in sorted(by_connector.items()):
        connector_path = connector_dir / f"{sanitize_anchor(connector_id)}.md"
        entries = data['entries']
        first_entry = entries[0]
        
        # Get additional connector info from connectors_reference (includes not_in_solution_json, is_deprecated)
        connector_ref = connectors_reference.get(connector_id, {})
        
        connector_title = first_entry.get('connector_title', connector_id).strip()
        
        # Check status flags - use is_deprecated from CSV if available, fallback to title check
        is_deprecated = connector_ref.get('is_deprecated', first_entry.get('is_deprecated', 'false')) == 'true'
        if not is_deprecated:
            # Fallback for backwards compatibility if is_deprecated not in CSV
            is_deprecated = '[DEPRECATED]' in connector_title.upper() or connector_title.startswith('[Deprecated]')
        is_published = first_entry.get('is_published', 'true') == 'true'
        not_in_json = connector_ref.get('not_in_solution_json', 'false') == 'true'
        
        # Get solution logo URL (from first solution)
        logo_url = first_entry.get('solution_logo_url', '')
        
        with connector_path.open("w", encoding="utf-8") as f:
            # Build title with appropriate icons
            title_icons = []
            if is_deprecated:
                title_icons.append(DEPRECATED_ICON)
            if not is_published:
                title_icons.append(UNPUBLISHED_ICON)
            if not_in_json:
                title_icons.append(DISCOVERED_ICON)
            
            title_prefix = " ".join(title_icons) + " " if title_icons else ""
            f.write(f"# {title_prefix}{connector_title}\n\n")
            
            # Add status footnotes
            if not is_published:
                f.write(UNPUBLISHED_FOOTNOTE + "\n\n")
            if is_deprecated:
                f.write(DEPRECATED_FOOTNOTE + "\n\n")
            if not_in_json:
                f.write(DISCOVERED_FOOTNOTE + "\n\n")
            
            # Add solution logo if available
            if logo_url:
                f.write(f'<img src="{logo_url}" alt="" width="75" height="75">\n\n')
            
            # Browse navigation at top
            write_browse_section(f, 'connector-page', "../")
            f.write("---\n\n")
            
            # Connector metadata table
            f.write("| Attribute | Value |\n")
            f.write("|:----------|:------|\n")
            f.write(f"| **Connector ID** | `{connector_id}` |\n")
            
            publisher = first_entry.get('connector_publisher', '')
            if publisher:
                f.write(f"| **Publisher** | {publisher} |\n")
            
            # Solutions
            solutions_list = ", ".join([f"[{solution_name}](../solutions/{sanitize_filename(solution_name)}.md)" for solution_name in sorted(data['solutions'])])
            f.write(f"| **Used in Solutions** | {solutions_list} |\n")
            
            # Collection Method
            collection_method = first_entry.get('collection_method', '')
            if collection_method:
                collection_method_link = get_collection_method_link(collection_method, "../")
                f.write(f"| **Collection Method** | {collection_method_link} |\n")
            
            # Connector files
            connector_files = first_entry.get('connector_files', '')
            if connector_files:
                files = [f.strip() for f in connector_files.split(';') if f.strip()]
                if files:
                    files_list = ", ".join([f"[{file_url.split('/')[-1]}]({file_url})" for file_url in files])
                    f.write(f"| **Connector Definition Files** | {files_list} |\n")

            dcr_definition_files = connector_ref.get('dcr_definition_files', '')
            if dcr_definition_files:
                dcr_files = [f.strip() for f in dcr_definition_files.split(';') if f.strip()]
                if dcr_files:
                    dcr_files_list = ", ".join([f"[{file_url.split('/')[-1]}]({file_url})" for file_url in dcr_files])
                    f.write(f"| **DCR Definition Files** | {dcr_files_list} |\n")
            
            # CCF config file (for CCF and CCF Push connectors)
            ccf_config_file = connector_ref.get('ccf_config_file', '')
            if ccf_config_file:
                ccf_config_name = ccf_config_file.split('/')[-1]
                f.write(f"| **CCF Configuration** | [{ccf_config_name}]({ccf_config_file}) |\n")
            
            # CCF capabilities
            ccf_capabilities = connector_ref.get('ccf_capabilities', '')
            if ccf_capabilities:
                caps = [c.strip() for c in ccf_capabilities.split(';') if c.strip()]
                caps_display = ', '.join(f"`{c}`" for c in caps)
                f.write(f"| **CCF Capabilities** | {caps_display} |\n")
            
            # Ingestion API
            ingestion_api = connector_ref.get('ingestion_api', '')
            if ingestion_api:
                # ingestion_api may be a pipe-joined combination of detected signals
                # (e.g., "Log Ingestion API|Undetermined"). Render each as its own link
                # and join with an escaped pipe so the markdown table cell stays intact.
                api_parts = [a.strip() for a in ingestion_api.split('|') if a.strip()]
                ingestion_api_link = " \\| ".join(get_ingestion_api_link(a, "../") for a in api_parts)
                ingestion_api_reason = connector_ref.get('ingestion_api_reason', '')
                # The reason is similarly pipe-joined; replace pipes with "; " so the
                # combined explanation reads cleanly and does not break the table cell.
                reason_suffix = f" — *{ingestion_api_reason.replace('|', '; ')}*" if ingestion_api_reason else ""
                f.write(f"| **Ingestion API** | {ingestion_api_link}{reason_suffix} |\n")
            
            # Custom Log V1 tables
            is_clv1 = connector_ref.get('is_clv1', '').lower() == 'true'
            if is_clv1:
                f.write(f"| **Custom Log V1 Tables** | Yes {CLV1_ICON} — ingests into tables with type-suffixed columns |\n")
            
            # Deprecation date
            connector_deprecation_date = connector_ref.get('deprecation_date', '')
            if connector_deprecation_date:
                f.write(f"| **Deprecated** | {connector_deprecation_date} |\n")

            # Microsoft Learn deep-link (populated by the mapper from the
            # `data-connectors-reference` page anchors).
            learn_doc_url = connector_ref.get('learn_doc_url', '') or first_entry.get('learn_doc_url', '')
            if learn_doc_url:
                f.write(f"| **Microsoft Learn** | [View on Learn]({learn_doc_url}) |\n")

            f.write("\n")
            
            # Description
            description = first_entry.get('connector_description', '')
            if description:
                description = description.replace('<br>', '\n\n')
                f.write(f"{description}\n\n")
            
            # Additional Information section (from overrides) - placed after description
            additional_info = get_doc_override('connector', connector_id, 'additional_information')
            if additional_info:
                f.write("## Additional Information\n\n")
                f.write(f"{format_additional_info(additional_info)}\n\n")
            
            # Tables Ingested Section - using standardized tables table with Selection Criteria
            tables = sorted([t for t in data['tables'] if t])
            if tables:
                filter_fields = first_entry.get('filter_fields', '')
                
                f.write("## Tables Ingested\n\n")
                f.write("This connector ingests data into the following tables:\n\n")
                
                write_tables_table(f, tables, tables_reference, "../tables/", filter_fields,
                                  include_transforms=True, include_ingestion_api=True)
                
                # Add note about ingestion API support
                has_ingestion_api_tables = any(
                    tables_reference.get(t, {}).get('ingestion_api_supported', '').lower() == 'yes' 
                    for t in tables
                )
                if has_ingestion_api_tables:
                    f.write("> 💡 **Tip:** Tables with Ingestion API support allow data ingestion via the [Azure Monitor Data Collector API](https://learn.microsoft.com/azure/azure-monitor/logs/logs-ingestion-api-overview), which also enables custom transformations during ingestion.\n\n")
            
            # Permissions section
            permissions = first_entry.get('connector_permissions', '')
            if permissions:
                f.write("## Permissions\n\n")
                formatted_permissions = format_permissions(permissions)
                f.write(f"{formatted_permissions}\n\n")
            
            # Setup Instructions section
            instruction_steps = first_entry.get('connector_instruction_steps', '')
            if instruction_steps:
                f.write("## Setup Instructions\n\n")
                f.write("> ⚠️ **Note**: These instructions were automatically generated from the connector's user interface definition file using AI and may not be fully accurate. Please verify all configuration steps in the Microsoft Sentinel portal.\n\n")
                formatted_instructions = format_instruction_steps(instruction_steps)
                f.write(f"{formatted_instructions}\n\n")
            
            # Additional Documentation section (from README.md files)
            if solutions_dir:
                readme_content = None
                readme_path = None
                
                # Get solution name for this connector
                solution_name = list(data['solutions'])[0] if data['solutions'] else None
                
                if solution_name:
                    # Count connectors in this solution to determine if we can use general README
                    solution_connector_count = sum(
                        1 for cid in by_connector.keys() 
                        if solution_name in by_connector[cid]['solutions']
                    )
                    
                    # Try to find connector-specific README
                    readme_content, readme_path = get_connector_readme(
                        solution_name, connector_id, connector_files, solutions_dir
                    )
                    
                    # If no specific README found and only one connector, try general README
                    if readme_content is None and solution_connector_count == 1:
                        readme_content, readme_path = get_single_connector_readme(solution_name, solutions_dir)
                
                if readme_content:
                    f.write("## Additional Documentation\n\n")
                    f.write(f"> 📄 *Source: [{readme_path}](https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/{readme_path})*\n\n")
                    f.write(readme_content.strip())
                    f.write("\n\n")
            
            # Back navigation
            f.write("---\n\n")
            write_browse_section(f, 'connector-page', "../")
        
        print(f"Generated connector page: {connector_path}")


def generate_solution_page(solution_name: str, connectors: List[Dict[str, str]], output_dir: Path,
                          solutions_dir: Path = None, content_items: List[Dict[str, str]] = None,
                          content_tables_mapping: Dict[str, List[str]] = None,
                          solution_table_content_types: Dict[str, Dict[str, Set[str]]] = None,
                          dependency_id_to_solution: Dict[str, str] = None,
                          solution_deps: List[Dict[str, str]] = None,
                          all_solutions_connectors: Dict[str, List[Dict[str, str]]] = None,
                          connectors_reference: Dict[str, Dict[str, str]] = None,
                          tables_reference: Dict[str, Dict[str, str]] = None) -> None:
    """Generate individual solution documentation page.
    
    Args:
        solution_name: Name of the solution
        connectors: List of connector entries for this solution
        output_dir: Output directory for documentation
        solutions_dir: Path to Solutions directory for reading additional markdown files
        content_items: List of content items (analytics rules, hunting queries, etc.) for this solution
        content_tables_mapping: Dictionary mapping content_id to list of tables used
        solution_table_content_types: Dictionary mapping table_name to content types and usage for this solution
        dependency_id_to_solution: Dictionary mapping publisher_id.offer_id to solution_name for dependency resolution
        solution_deps: List of dependency records for this solution (from solution_dependencies.csv)
        all_solutions_connectors: Dictionary mapping all solution names to their connector entries (for resolving dependency connectors)
    """
    if content_items is None:
        content_items = []
    if content_tables_mapping is None:
        content_tables_mapping = {}
    if solution_table_content_types is None:
        solution_table_content_types = {}
    if dependency_id_to_solution is None:
        dependency_id_to_solution = {}
    if solution_deps is None:
        solution_deps = []
    if all_solutions_connectors is None:
        all_solutions_connectors = {}
    if connectors_reference is None:
        connectors_reference = {}
    if tables_reference is None:
        tables_reference = {}
    
    solution_dir = output_dir / "solutions"
    solution_dir.mkdir(parents=True, exist_ok=True)
    
    solution_path = solution_dir / f"{sanitize_anchor(solution_name)}.md"
    
    # Get solution-level metadata from first connector entry
    metadata = connectors[0]
    
    # Check if this solution has any REAL connectors (not just discovered ones)
    # A "real" connector is in the Solution JSON (not_in_solution_json != 'true')
    has_real_connectors = any(
        bool(conn.get('connector_id', '').strip()) and conn.get('not_in_solution_json', 'false') != 'true'
        for conn in connectors
    )
    # Also check if there are any connectors at all (real or discovered)
    has_any_connectors = any(bool(conn.get('connector_id', '').strip()) for conn in connectors)
    
    # Determine if solution uses ASIM by checking if any content item uses ASIM parsers
    # Collect all tables used by content items
    all_content_tables = set()
    for item in content_items:
        content_key = get_content_item_key(item)
        tables_with_usage = content_tables_mapping.get(content_key, [])
        for table, _ in tables_with_usage:
            all_content_tables.add(table)
    
    # Check if any of these are ASIM parsers
    solution_uses_asim = any(is_asim_parser(t) for t in all_content_tables)
    
    # Get the ASIM products used by this solution
    solution_asim_products = get_asim_products_from_tables(all_content_tables)
    
    # Get release notes if available
    release_notes = None
    if solutions_dir:
        release_notes = get_release_notes(solution_name, solutions_dir)
    
    # Check if solution is published
    is_published = metadata.get('solution_is_published', 'true') == 'true'
    
    # Check if solution is deprecated
    is_deprecated = metadata.get('solution_is_deprecated', 'false') == 'true'
    deprecation_date = metadata.get('solution_deprecation_date', '')
    
    with solution_path.open("w", encoding="utf-8") as f:
        # Build title with appropriate icons
        title_icons = []
        if solution_uses_asim:
            title_icons.append(ASIM_BADGE_LARGE)
        if is_deprecated:
            title_icons.append(DEPRECATED_ICON)
        if not is_published:
            title_icons.append(UNPUBLISHED_ICON)
        
        title_prefix = " ".join(title_icons) + " " if title_icons else ""
        # Use marketplace display name if available (more descriptive), fall back to solution_name
        display_name = metadata.get('mp_display_name', '') or solution_name
        f.write(f"# {title_prefix}{display_name}\n\n")
        
        # Show solution folder name if different from display name
        if display_name != solution_name:
            f.write(f"*Solution: {solution_name}*\n\n")
        
        # Add status footnotes
        if is_deprecated:
            f.write(DEPRECATED_SOLUTION_FOOTNOTE + "\n\n")
        if not is_published:
            f.write(UNPUBLISHED_FOOTNOTE + "\n\n")
        
        # Add logo if available
        logo_url = metadata.get('solution_logo_url', '')
        if logo_url:
            f.write(f'<img src="{logo_url}" alt="{solution_name} Logo" width="75" height="75">\n\n')
        
        # Browse navigation at top
        write_browse_section(f, 'solution-page', "../")
        f.write("---\n\n")
        
        # Solution metadata table (no heading - placed before description for quick reference)
        f.write("| Attribute | Value |\n")
        f.write("|:------------------------|:------|\n")
        f.write(f"| **Publisher** | {metadata.get('solution_support_name', 'N/A')} |\n")
        f.write(f"| **Support Tier** | {metadata.get('solution_support_tier', 'N/A')} |\n")
        
        support_link = metadata.get('solution_support_link', '')
        if support_link:
            f.write(f"| **Support Link** | [{support_link}]({support_link}) |\n")
        
        categories = metadata.get('solution_categories', '')
        if categories:
            f.write(f"| **Categories** | {format_display_list(categories)} |\n")
        
        version = metadata.get('solution_version', '')
        if version:
            f.write(f"| **Version** | {version} |\n")
        
        author = metadata.get('solution_author_name', '')
        if author:
            f.write(f"| **Author** | {author} |\n")
        
        first_publish = metadata.get('solution_first_publish_date', '')
        if first_publish:
            f.write(f"| **First Published** | {first_publish} |\n")
        
        last_publish = metadata.get('solution_last_publish_date', '')
        mp_last_modified = metadata.get('mp_last_modified_date', '')
        # Prefer marketplace last-modified date when it is recent (after
        # 2025-12-13, the last repo-wide bulk update) and newer than the
        # local last-publish date.  This captures marketplace-only updates
        # that are not reflected in the repo.
        last_updated = last_publish
        if mp_last_modified and mp_last_modified > '2025-12-13':
            if not last_publish or mp_last_modified > last_publish:
                last_updated = mp_last_modified
        if last_updated:
            f.write(f"| **Last Updated** | {last_updated} |\n")
        
        if deprecation_date:
            f.write(f"| **Deprecated** | {deprecation_date} |\n")
        
        solution_folder = metadata.get('solution_folder', '')
        solution_github_url = metadata.get('solution_github_url', '')
        if solution_folder:
            if solution_github_url:
                f.write(f"| **Solution Folder** | [{solution_folder}]({solution_github_url}) |\n")
            else:
                f.write(f"| **Solution Folder** | {solution_folder} |\n")
        
        marketplace_url = metadata.get('marketplace_url', '')
        if marketplace_url:
            # Build a single Marketplace cell with link, rating and popularity
            mp_parts = [f"[Azure Marketplace]({marketplace_url})"]
            rating_display = format_rating(metadata.get('mp_rating_average', ''), metadata.get('mp_rating_count', ''))
            if rating_display:
                mp_parts.append(f"Rating: {rating_display}")
            popularity_display = format_popularity(metadata.get('mp_popularity', ''))
            if popularity_display:
                mp_parts.append(f"Popularity: {popularity_display}")
            f.write(f"| **Marketplace** | {' · '.join(mp_parts)} |\n")
        
        # Marketplace popularity (shown standalone only when there's no marketplace URL)
        if not marketplace_url:
            popularity_display = format_popularity(metadata.get('mp_popularity', ''))
            if popularity_display:
                f.write(f"| **Popularity** | {popularity_display} |\n")
        
        # Show pre-requisites summary if any
        dependencies = metadata.get('solution_dependencies', '')
        if dependencies:
            dep_list = [d.strip() for d in dependencies.split(';') if d.strip()]
            if dep_list:
                dep_links = []
                for dep_id in dep_list:
                    override_name = get_dependency_override(solution_name, dep_id)
                    if override_name:
                        dep_filename = sanitize_filename(override_name)
                        dep_links.append(f"[{override_name}]({dep_filename}.md)")
                    elif dep_id in dependency_id_to_solution:
                        dep_name = dependency_id_to_solution[dep_id]
                        dep_filename = sanitize_filename(dep_name)
                        dep_links.append(f"[{dep_name}]({dep_filename}.md)")
                    else:
                        dep_links.append(dep_id)
                deps_formatted = ', '.join(dep_links)
                f.write(f"| **Pre-requisites** | {deps_formatted} |\n")
        
        f.write("\n")
        
        # Build dependency information early (needed for description cleaning and later sections)
        dep_solutions: Dict[str, Dict[str, str]] = {}  # dep_solution_name -> {type, schemas, id}
        dep_connectors: List[Dict[str, str]] = []  # connector entries from dependency solutions
        dep_connector_tables: Set[str] = set()  # tables from dependency connectors
        if solution_deps:
            # Resolve dependency records into unique dependency solutions
            for dep in solution_deps:
                dep_sol = dep.get('dependency_solution_name', '')
                dep_type = dep.get('dependency_type', '')
                dep_id = dep.get('dependency_solution_id', '')
                dep_schema = dep.get('asim_schema', '')
                if not dep_sol:
                    # Try to resolve from dep_id
                    if dep_id and dep_id in dependency_id_to_solution:
                        dep_sol = dependency_id_to_solution[dep_id]
                    else:
                        continue
                if dep_sol not in dep_solutions:
                    dep_solutions[dep_sol] = {'type': dep_type, 'schemas': set(), 'id': dep_id}
                else:
                    # Merge: explicit + ASIM -> both
                    if dep_solutions[dep_sol]['type'] != dep_type:
                        dep_solutions[dep_sol]['type'] = 'explicit, ASIM'
                    if dep_id and not dep_solutions[dep_sol].get('id'):
                        dep_solutions[dep_sol]['id'] = dep_id
                if dep_schema:
                    dep_solutions[dep_sol].setdefault('schemas', set())
                    dep_solutions[dep_sol]['schemas'].add(dep_schema)
            
            # Collect connectors and tables from dependency solutions
            for dep_sol_name in dep_solutions:
                dep_sol_connectors = all_solutions_connectors.get(dep_sol_name, [])
                for conn in dep_sol_connectors:
                    connector_id = conn.get('connector_id', '').strip()
                    if connector_id:
                        dep_connectors.append(conn)
                        table = conn.get('Table', '').strip()
                        if table:
                            dep_connector_tables.add(table)
        
        # Split dependencies into explicit pre-requisites and ASIM pre-requisites
        explicit_dep_names = sorted([n for n, d in dep_solutions.items() if 'explicit' in d['type']])
        asim_dep_names = sorted([n for n, d in dep_solutions.items() if 'ASIM' in d['type']])
        has_asim_prereq_section = bool(asim_dep_names) or bool(solution_asim_products)
        
        # Add description if available, with additional information appended
        # Fall back to marketplace summary if no local description
        description = metadata.get('solution_description', '')
        if not description:
            description = metadata.get('mp_summary', '')
        additional_info = get_doc_override('solution', solution_name, 'additional_information')
        if description:
            # For solutions with structured pre-requisites, clean inline prerequisite sections from description
            if has_asim_prereq_section or explicit_dep_names:
                description = clean_asim_description(description, has_asim_prereq_section, bool(explicit_dep_names))
            f.write(f"{description}\n\n")
        if additional_info:
            f.write(f"**Additional Information**\n\n")
            f.write(f"{format_additional_info(additional_info)}\n\n")
        
        # Load README content early (needed for TOC and later use)
        readme_content = None
        readme_github_url = None
        if solutions_dir:
            readme_content, readme_github_url = get_solution_readme(solution_name, solutions_dir)
        
        # Pre-compute table section presence for TOC
        if has_any_connectors:
            _connector_tables = set(conn['Table'] for conn in connectors if conn.get('Table', '').strip())
            _all_tables = _connector_tables | set(solution_table_content_types.keys()) | dep_connector_tables
        else:
            _all_tables = set(solution_table_content_types.keys())
        _has_asim_parsers = any(is_asim_parser(t) for t in _all_tables)
        _has_regular_tables = any(t not in INTERNAL_TABLES and not is_asim_parser(t) for t in _all_tables)
        _has_internal_tables = any(t in INTERNAL_TABLES for t in _all_tables)
        # Pre-compute ASIM union parsers for the intro paragraph
        _asim_parsers = sorted([t for t in _all_tables if is_asim_parser(t)])
        _asim_union_parsers = sorted([t for t in _asim_parsers if t in ASIM_UNION_TO_SUB_PARSERS])
        
        # Build and write Table of Contents
        toc_entries = []
        if explicit_dep_names:
            toc_entries.append(("Pre-requisites", "pre-requisites"))
        if has_asim_prereq_section:
            toc_entries.append(("ASIM Pre-requisites", "asim-pre-requisites"))
        toc_entries.append(("Data Connectors", "data-connectors"))
        if _has_regular_tables:
            toc_entries.append(("Tables Used", "tables-used"))
        if not _has_regular_tables and _has_internal_tables:
            toc_entries.append(("Internal Tables", "internal-tables"))
        if content_items:
            toc_entries.append(("Content Items", "content-items"))
        if readme_content:
            toc_entries.append(("Additional Documentation", "additional-documentation"))
        
        if len(toc_entries) > 2:
            f.write("## Contents\n\n")
            for title, anchor in toc_entries:
                f.write(f"- [{title}](#{anchor})\n")
            f.write("\n")
        
        # Pre-requisites section (explicit dependencies only)
        if explicit_dep_names:
            f.write("## Pre-requisites\n\n")
            f.write(f"This solution depends on **{len(explicit_dep_names)} other solution(s)**:\n\n")
            # Only show Details column if at least one dependency has ASIM schema info
            any_has_schemas = any(dep_solutions[n].get('schemas') for n in explicit_dep_names)
            if any_has_schemas:
                f.write("| Solution | Details |\n")
                f.write("|:---------|:--------|\n")
                for dep_sol_name in explicit_dep_names:
                    dep_info = dep_solutions[dep_sol_name]
                    dep_filename = sanitize_filename(dep_sol_name)
                    dep_link = f"[{dep_sol_name}]({dep_filename}.md)"
                    schemas = dep_info.get('schemas', set())
                    if schemas:
                        details = f"Also provides ASIM schemas: {', '.join(sorted(schemas))}"
                    else:
                        details = "-"
                    f.write(f"| {dep_link} | {details} |\n")
            else:
                f.write("| Solution |\n")
                f.write("|:---------|\n")
                for dep_sol_name in explicit_dep_names:
                    dep_filename = sanitize_filename(dep_sol_name)
                    dep_link = f"[{dep_sol_name}]({dep_filename}.md)"
                    f.write(f"| {dep_link} |\n")
            f.write("\n")
        
        # ASIM Pre-requisites section (ASIM dependencies + supported products)
        if has_asim_prereq_section:
            f.write(f"## <a id=\"asim-pre-requisites\"></a>{ASIM_ICON} ASIM Pre-requisites\n\n")
            # Build intro paragraph with embedded ASIM parser links
            if _asim_union_parsers:
                parser_links = [format_table_link(p, asim_path='../asim/') for p in _asim_union_parsers]
                if len(parser_links) == 1:
                    parsers_text = f"the {parser_links[0]}"
                    plural = ""
                elif len(parser_links) == 2:
                    parsers_text = f"the {parser_links[0]} and {parser_links[1]}"
                    plural = "s"
                else:
                    parsers_text = "the " + ", ".join(parser_links[:-1]) + f", and {parser_links[-1]}"
                    plural = "s"
                f.write(f"This solution uses {parsers_text} [ASIM (Advanced Security Information Model)](https://learn.microsoft.com/azure/sentinel/normalization) parser{plural} to provide normalized, source-agnostic data access, expanding detection coverage without modifying queries.\n\n")
            else:
                f.write("This solution uses [ASIM (Advanced Security Information Model)](https://learn.microsoft.com/azure/sentinel/normalization) parsers to provide normalized, source-agnostic data access, expanding detection coverage without modifying queries.\n\n")
            
            # Supported Products table - combines products and their dependency solutions
            if solution_asim_products or asim_dep_names:
                f.write(f"### Supported Products\n\n")
                f.write("| Product | Dependency Solution |\n")
                f.write("|:--------|:--------------------|\n")
                
                # Build set of dep solution names for filtering
                asim_dep_set = set(asim_dep_names) if asim_dep_names else set()
                # Track which dependency solutions appear via products
                covered_dep_solutions: Set[str] = set()
                
                for product in sorted(solution_asim_products):
                    product_anchor = sanitize_anchor(product)
                    product_link = f"[{product}](../asim/asim-products-index.md#{product_anchor})"
                    # Find dependency solutions for this product
                    global_solutions = ASIM_PRODUCT_TO_SOLUTIONS.get(product, set())
                    product_dep_solutions = sorted(global_solutions & asim_dep_set)
                    if product_dep_solutions:
                        dep_links = []
                        for dep_sol_name in product_dep_solutions:
                            covered_dep_solutions.add(dep_sol_name)
                            dep_filename = sanitize_filename(dep_sol_name)
                            dep_links.append(f"[{dep_sol_name}]({dep_filename}.md)")
                        f.write(f"| {product_link} | {'<br>'.join(dep_links)} |\n")
                    else:
                        f.write(f"| {product_link} | - |\n")
                
                # Add dependency solutions not associated with any product
                if asim_dep_names:
                    uncovered = [s for s in asim_dep_names if s not in covered_dep_solutions]
                    for dep_sol_name in uncovered:
                        dep_filename = sanitize_filename(dep_sol_name)
                        dep_link = f"[{dep_sol_name}]({dep_filename}.md)"
                        f.write(f"| - | {dep_link} |\n")
                
                f.write("\n")
        
        # Only include connectors section if solution has any connectors
        if not has_any_connectors:
            f.write("## Data Connectors\n\n")
            if dep_connectors:
                f.write("**This solution does not include its own data connectors** but uses connectors from dependency solutions:\n\n")
                # Group dependency connectors by connector_id
                dep_by_connector: Dict[str, str] = {}
                for conn in dep_connectors:
                    cid = conn.get('connector_id', '').strip()
                    if cid:
                        sol = conn.get('solution_name', '')
                        dep_by_connector[cid] = sol
                for cid in sorted(dep_by_connector.keys()):
                    dep_sol_name = dep_by_connector[cid]
                    dep_conn_title = cid
                    for conn in dep_connectors:
                        if conn.get('connector_id', '').strip() == cid:
                            dep_conn_title = conn.get('connector_title', cid)
                            break
                    connector_link = f"[{dep_conn_title}](../connectors/{sanitize_filename(cid)}.md)"
                    f.write(f"- {connector_link} *(dependency on [{dep_sol_name}]({sanitize_filename(dep_sol_name)}.md))*\n")
                f.write("\n")
            else:
                f.write("**This solution does not include data connectors.**\n\n")
                f.write("This solution may contain other components such as analytics rules, workbooks, hunting queries, or playbooks.\n\n")
            
            # For solutions without connectors, show content item tables if any
            content_item_tables = set(solution_table_content_types.keys())
            if content_item_tables:
                # Separate ASIM parsers, regular tables, and internal tables
                asim_parser_tables = sorted([t for t in content_item_tables if is_asim_parser(t)])
                regular_tables = sorted([t for t in content_item_tables if t not in INTERNAL_TABLES and not is_asim_parser(t)])
                internal_tables = sorted([t for t in content_item_tables if t in INTERNAL_TABLES])
                
                # Content type display names
                content_type_short_names = {
                    'analytic_rule': 'Analytics',
                    'hunting_query': 'Hunting',
                    'workbook': 'Workbooks',
                    'playbook': 'Playbooks',
                    'parser': 'Parsers',
                    'watchlist': 'Watchlists',
                }
                
                def write_tables_table(tables: List[str], header: str = None) -> None:
                    """Write a table of tables with their content types."""
                    if header:
                        f.write(f"{header}\n\n")
                    f.write("| Table | Used By Content |\n")
                    f.write("|-------|----------------|\n")
                    for table in tables:
                        table_info = solution_table_content_types.get(table, {'types': set(), 'usage': set()})
                        content_types = table_info.get('types', set())
                        table_usage = table_info.get('usage', set())
                        content_parts = []
                        for ct in sorted(content_types):
                            ct_name = content_type_short_names.get(ct, ct.replace('_', ' ').title())
                            content_parts.append(ct_name)
                        has_write = 'write' in table_usage or 'read/write' in table_usage
                        if has_write:
                            content_parts = [f"{part} (writes)" if part == 'Playbooks' else part for part in content_parts]
                        content_list = ", ".join(content_parts) if content_parts else "-"
                        f.write(f"| {format_table_link(table)} | {content_list} |\n")
                    f.write("\n")
                
                # Regular Tables section (if any)
                if regular_tables:
                    f.write("## Tables Used\n\n")
                    f.write(f"This solution queries **{len(regular_tables)} table(s)** from its content items:\n\n")
                    write_tables_table(regular_tables)
                
                if internal_tables:
                    heading = "##" if not regular_tables else "###"
                    f.write(f"{heading} Internal Tables\n\n")
                    f.write(f"The following **{len(internal_tables)} table(s)** are used internally by this solution's content items:\n\n")
                    write_tables_table(internal_tables)
                
                if not asim_parser_tables and not regular_tables and not internal_tables:
                    f.write("No tables found.\n\n")
        else:
            # Group by connector (filter out empty connector_ids from the row added for solutions without connectors)
            by_connector: Dict[str, List[Dict[str, str]]] = defaultdict(list)
            for conn in connectors:
                connector_id = conn.get('connector_id', '')
                if connector_id.strip():  # Only include non-empty connector_ids
                    by_connector[connector_id].append(conn)
            
            # Count real vs discovered connectors
            real_connector_count = sum(1 for cid in by_connector if by_connector[cid][0].get('not_in_solution_json', 'false') != 'true')
            discovered_connector_count = len(by_connector) - real_connector_count
            
            # Connectors section - simple list with links to connector pages
            f.write("## Data Connectors\n\n")
            if real_connector_count > 0:
                f.write(f"This solution provides **{real_connector_count} data connector(s)**")
                if discovered_connector_count > 0:
                    f.write(f" (plus {discovered_connector_count} discovered⚠️)")
                f.write(":\n\n")
            else:
                # All connectors are discovered
                f.write(f"This solution has **{discovered_connector_count} discovered data connector(s)⚠️** (not in Solution definition):\n\n")
            
            for connector_id in sorted(by_connector.keys()):
                conn_entries = by_connector[connector_id]
                first_conn = conn_entries[0]
                connector_title = first_conn.get('connector_title', connector_id)
                connector_link = f"[{connector_title}](../connectors/{sanitize_filename(connector_id)}.md)"
                not_in_json = first_conn.get('not_in_solution_json', 'false')
                warning = " ⚠️" if not_in_json == 'true' else ""
                clv1_suffix = f" {CLV1_ICON}" if connectors_reference.get(connector_id, {}).get('is_clv1', '').lower() == 'true' else ""
                f.write(f"- {connector_link}{warning}{clv1_suffix}\n")
            
            # Add dependency connectors (from dependency solutions)
            if dep_connectors:
                # Group dependency connectors by connector_id, tracking which dependency solution they come from
                dep_by_connector: Dict[str, str] = {}  # connector_id -> dep_solution_name
                for conn in dep_connectors:
                    cid = conn.get('connector_id', '').strip()
                    if cid and cid not in by_connector:  # Skip if already listed as own connector
                        sol = conn.get('solution_name', '')
                        dep_by_connector[cid] = sol
                if dep_by_connector:
                    f.write(f"\nConnectors from dependency solutions:\n\n")
                    for cid in sorted(dep_by_connector.keys()):
                        dep_sol_name = dep_by_connector[cid]
                        # Get connector title from the dependency connector entries
                        dep_conn_title = cid
                        for conn in dep_connectors:
                            if conn.get('connector_id', '').strip() == cid:
                                dep_conn_title = conn.get('connector_title', cid)
                                break
                        connector_link = f"[{dep_conn_title}](../connectors/{sanitize_filename(cid)}.md)"
                        dep_clv1_suffix = f" {CLV1_ICON}" if connectors_reference.get(cid, {}).get('is_clv1', '').lower() == 'true' else ""
                        f.write(f"- {connector_link}{dep_clv1_suffix} *(dependency on [{dep_sol_name}]({sanitize_filename(dep_sol_name)}.md))*\n")
            
            # Add footnote if there are any discovered connectors
            if discovered_connector_count > 0:
                f.write(f"\n{DISCOVERED_FOOTNOTE}\n")
            
            # Add CLv1 footnote if any connectors use CLv1 tables
            all_solution_connector_ids = set(by_connector.keys())
            if dep_connectors:
                all_solution_connector_ids |= set(dep_by_connector.keys())
            has_clv1_solution_connectors = any(
                connectors_reference.get(cid, {}).get('is_clv1', '').lower() == 'true'
                for cid in all_solution_connector_ids
            )
            if has_clv1_solution_connectors:
                f.write(f"\n{CLV1_CONNECTOR_FOOTNOTE}\n\n")
            
            f.write("\n")
        
            # Tables summary section - combine connector tables, content item tables, and dependency tables
            connector_tables = set(conn['Table'] for conn in connectors if conn.get('Table', '').strip())
            content_item_tables = set(solution_table_content_types.keys())
            # Add dep_connector_tables that are not already present
            all_tables = sorted(connector_tables | content_item_tables | dep_connector_tables)
            
            if all_tables:
                # Separate ASIM parsers, regular tables, and internal tables
                asim_parser_tables = sorted([t for t in all_tables if is_asim_parser(t)])
                regular_tables = sorted([t for t in all_tables if t not in INTERNAL_TABLES and not is_asim_parser(t)])
                internal_tables = sorted([t for t in all_tables if t in INTERNAL_TABLES])
                
                # Content type display names
                content_type_short_names = {
                    'analytic_rule': 'Analytics',
                    'hunting_query': 'Hunting',
                    'workbook': 'Workbooks',
                    'playbook': 'Playbooks',
                    'parser': 'Parsers',
                    'watchlist': 'Watchlists',
                }
                
                def write_connector_tables_table(tables: List[str], header: str = None) -> None:
                    """Write a table of tables with connectors and content types."""
                    if header:
                        f.write(f"{header}\n\n")
                    f.write("| Table | Used By Connectors | Used By Content |\n")
                    f.write("|-------|-------------------|----------------|\n")
                    for table in tables:
                        # Get connector info from this solution's own connectors
                        table_connectors = []
                        for conn in connectors:
                            if conn.get('Table') == table:
                                connector_id = conn.get('connector_id', '')
                                connector_title = conn.get('connector_title', connector_id)
                                table_connectors.append((connector_id, connector_title, False))
                        # Add dependency connectors for tables that come from dependencies
                        own_connector_ids = set(cid for cid, _, _ in table_connectors)
                        for conn in dep_connectors:
                            if conn.get('Table') == table:
                                connector_id = conn.get('connector_id', '').strip()
                                if connector_id and connector_id not in own_connector_ids:
                                    connector_title = conn.get('connector_title', connector_id)
                                    table_connectors.append((connector_id, connector_title, True))
                        unique_connectors = sorted(set(table_connectors), key=lambda x: x[1])
                        connector_links = []
                        for cid, title, is_dep in unique_connectors:
                            link = f"[{title}](../connectors/{sanitize_anchor(cid)}.md)"
                            if is_dep:
                                link += " (dependency)"
                            connector_links.append(link)
                        connector_list = ", ".join(connector_links) if connector_links else "-"
                        # Get content types
                        table_info = solution_table_content_types.get(table, {'types': set(), 'usage': set()})
                        content_types = table_info.get('types', set())
                        table_usage = table_info.get('usage', set())
                        content_parts = []
                        for ct in sorted(content_types):
                            ct_name = content_type_short_names.get(ct, ct.replace('_', ' ').title())
                            content_parts.append(ct_name)
                        has_write = 'write' in table_usage or 'read/write' in table_usage
                        if has_write:
                            content_parts = [f"{part} (writes)" if part == 'Playbooks' else part for part in content_parts]
                        content_list = ", ".join(content_parts) if content_parts else "-"
                        table_cell = format_table_link(table)
                        if tables_reference.get(table, {}).get('is_clv1', '').lower() == 'true':
                            table_cell += f" {CLV1_ICON}"
                        f.write(f"| {table_cell} | {connector_list} | {content_list} |\n")
                    f.write("\n")
                
                def write_asim_parsers_table(tables: List[str]) -> None:
                    """Write a table of ASIM parsers with their content types."""
                    f.write("| Parser | Used By Content |\n")
                    f.write("|--------|----------------|\n")
                    for table in tables:
                        # Get content types
                        table_info = solution_table_content_types.get(table, {'types': set(), 'usage': set()})
                        content_types = table_info.get('types', set())
                        content_parts = []
                        for ct in sorted(content_types):
                            ct_name = content_type_short_names.get(ct, ct.replace('_', ' ').title())
                            content_parts.append(ct_name)
                        content_list = ", ".join(content_parts) if content_parts else "-"
                        f.write(f"| {format_table_link(table)} | {content_list} |\n")
                    f.write("\n")
                
                # Regular Tables section (if any)
                if regular_tables:
                    f.write("## Tables Used\n\n")
                    f.write(f"This solution uses **{len(regular_tables)} table(s)**:\n\n")
                    write_connector_tables_table(regular_tables)
                
                if internal_tables:
                    heading = "##" if not regular_tables else "###"
                    f.write(f"{heading} Internal Tables\n\n")
                    f.write(f"The following **{len(internal_tables)} table(s)** are used internally by this solution's content items:\n\n")
                    write_connector_tables_table(internal_tables)
                
                # Add CLv1 footnote if any tables use Custom Log V1 schema
                has_clv1_solution_tables = any(
                    tables_reference.get(t, {}).get('is_clv1', '').lower() == 'true'
                    for t in all_tables
                )
                if has_clv1_solution_tables:
                    f.write(f"\n{CLV1_TABLE_FOOTNOTE}\n\n")
        
        # Content Items section
        if content_items:
            # Group content items by type
            content_by_type: Dict[str, List[Dict[str, str]]] = defaultdict(list)
            for item in content_items:
                content_type = item.get('content_type', 'unknown')
                content_by_type[content_type].append(item)
            
            # Display friendly names for content types
            content_type_names = {
                'analytic_rule': 'Analytic Rules',
                'hunting_query': 'Hunting Queries',
                'workbook': 'Workbooks',
                'playbook': 'Playbooks',
                'parser': 'Parsers',
                'watchlist': 'Watchlists',
            }
            
            # Count in-solution vs discovered items
            in_solution_items = [i for i in content_items if i.get('not_in_solution_json', 'false') != 'true']
            discovered_items = [i for i in content_items if i.get('not_in_solution_json', 'false') == 'true']
            
            f.write("## Content Items\n\n")
            if discovered_items:
                f.write(f"This solution includes **{len(content_items)} content item(s)** "
                        f"({len(in_solution_items)} in solution, {len(discovered_items)} discovered {DISCOVERED_ICON}):\n\n")
            else:
                f.write(f"This solution includes **{len(content_items)} content item(s)**:\n\n")
            
            # Summary table by type — add Discovered column if any discovered items exist
            has_discovered = len(discovered_items) > 0
            if has_discovered:
                f.write("| Content Type | Total | In Solution | Discovered |\n")
                f.write("|:-------------|------:|------------:|-----------:|\n")
                for content_type, items in sorted(content_by_type.items(), key=lambda x: -len(x[1])):
                    type_name = content_type_names.get(content_type, content_type.replace('_', ' ').title())
                    in_sol = sum(1 for i in items if i.get('not_in_solution_json', 'false') != 'true')
                    disc = sum(1 for i in items if i.get('not_in_solution_json', 'false') == 'true')
                    disc_str = f"{disc}" if disc else "-"
                    f.write(f"| {type_name} | {len(items)} | {in_sol} | {disc_str} |\n")
            else:
                f.write("| Content Type | Count |\n")
                f.write("|:-------------|:------|\n")
                for content_type, items in sorted(content_by_type.items(), key=lambda x: -len(x[1])):
                    type_name = content_type_names.get(content_type, content_type.replace('_', ' ').title())
                    f.write(f"| {type_name} | {len(items)} |\n")
            f.write("\n")
            
            # Detailed sections for each content type
            for content_type in ['analytic_rule', 'custom_detection', 'hunting_query', 'workbook', 'defender_workbook', 'playbook', 'parser', 'watchlist', 'summary_rule']:
                items = content_by_type.get(content_type, [])
                if not items:
                    continue
                
                type_name = content_type_names.get(content_type, content_type.replace('_', ' ').title())
                
                # Separate active items from retired/deprecated/missing
                active_items = []
                retired_items = []
                for item in items:
                    query_status = item.get('content_query_status', 'has_query')
                    if query_status in ('retired', 'deprecated', 'moved_or_replaced', 'missing_query'):
                        retired_items.append((item, query_status))
                    else:
                        active_items.append(item)
                
                f.write(f"### {type_name}\n\n")
                
                # Display active items
                if content_type == 'analytic_rule':
                    if active_items:
                        f.write("| Name | Severity | Tactics | Tables Used |\n")
                        f.write("|:-----|:---------|:--------|:------------|\n")
                        for item in sorted(active_items, key=lambda x: x.get('content_name', '')):
                            name = item.get('content_name', 'N/A')
                            severity = item.get('content_severity', '') or '-'
                            tactics = format_tactics(item.get('content_tactics', ''))
                            content_key = get_content_item_key(item)
                            tables_with_usage = content_tables_mapping.get(content_key, [])
                            tables_str = format_tables_simple(tables_with_usage)
                            # Link to content item page, with ASIM icon if it uses ASIM parsers
                            name_display = get_content_item_link(item, "../content/", show_not_in_json=True)
                            uses_asim = any(is_asim_parser(t[0]) for t in tables_with_usage) if tables_with_usage else False
                            if uses_asim:
                                name_display = f"{ASIM_ICON} {name_display}"
                            f.write(f"| {name_display} | {severity} | {tactics} | {tables_str} |\n")
                        f.write("\n")
                    
                    # Display retired/deprecated items separately
                    if retired_items:
                        f.write("#### Retired/Deprecated Rules\n\n")
                        f.write("| Name | Status | Description |\n")
                        f.write("|:-----|:-------|:------------|\n")
                        for item, status in sorted(retired_items, key=lambda x: x[0].get('content_name', '')):
                            name = item.get('content_name', 'N/A')
                            status_display = status.replace('_', ' ').title()
                            desc = item.get('content_description', '')[:150] + '...' if len(item.get('content_description', '')) > 150 else item.get('content_description', '') or '-'
                            # Link to content item page
                            name_display = get_content_item_link(item, "../content/", show_not_in_json=True)
                            f.write(f"| {name_display} | {status_display} | {desc} |\n")
                        f.write("\n")
                        
                elif content_type == 'hunting_query':
                    if active_items:
                        f.write("| Name | Tactics | Tables Used |\n")
                        f.write("|:-----|:--------|:------------|\n")
                        for item in sorted(active_items, key=lambda x: x.get('content_name', '')):
                            name = item.get('content_name', 'N/A')
                            tactics = format_tactics(item.get('content_tactics', ''))
                            content_key = get_content_item_key(item)
                            tables_with_usage = content_tables_mapping.get(content_key, [])
                            tables_str = format_tables_simple(tables_with_usage)
                            # Link to content item page, with ASIM icon if it uses ASIM parsers
                            name_display = get_content_item_link(item, "../content/", show_not_in_json=True)
                            uses_asim = any(is_asim_parser(t[0]) for t in tables_with_usage) if tables_with_usage else False
                            if uses_asim:
                                name_display = f"{ASIM_ICON} {name_display}"
                            f.write(f"| {name_display} | {tactics} | {tables_str} |\n")
                        f.write("\n")
                    
                    # Display retired/deprecated items separately
                    if retired_items:
                        f.write("#### Retired/Deprecated Queries\n\n")
                        f.write("| Name | Status | Description |\n")
                        f.write("|:-----|:-------|:------------|\n")
                        for item, status in sorted(retired_items, key=lambda x: x[0].get('content_name', '')):
                            name = item.get('content_name', 'N/A')
                            status_display = status.replace('_', ' ').title()
                            desc = item.get('content_description', '')[:150] + '...' if len(item.get('content_description', '')) > 150 else item.get('content_description', '') or '-'
                            # Link to content item page
                            name_display = get_content_item_link(item, "../content/", show_not_in_json=True)
                            f.write(f"| {name_display} | {status_display} | {desc} |\n")
                        f.write("\n")
                else:
                    # Include tables for other content types
                    # Workbook descriptions may come from explicit JSON or supported catalog evidence.
                    if content_type == 'workbook':
                        f.write("| Name | Description | Tables Used |\n")
                        f.write("|:-----|:------------|:------------|\n")
                        for item in sorted(items, key=lambda x: x.get('content_name', '')):
                            name = item.get('content_name', 'N/A')
                            description = format_content_description(
                                item.get('content_description', '')
                            )
                            content_key = get_content_item_key(item)
                            tables_with_usage = content_tables_mapping.get(content_key, [])
                            tables_str = format_tables_simple(tables_with_usage)
                            # Link to content item page, with ASIM icon if it uses ASIM parsers
                            name_display = get_content_item_link(item, "../content/", show_not_in_json=True)
                            uses_asim = any(is_asim_parser(t[0]) for t in tables_with_usage) if tables_with_usage else False
                            if uses_asim:
                                name_display = f"{ASIM_ICON} {name_display}"
                            f.write(f"| {name_display} | {description} | {tables_str} |\n")
                        f.write("\n")
                    else:
                        f.write("| Name | Description | Tables Used |\n")
                        f.write("|:-----|:------------|:------------|\n")
                        for item in sorted(items, key=lambda x: x.get('content_name', '')):
                            name = item.get('content_name', 'N/A')
                            desc = item.get('content_description', '')[:100] + '...' if len(item.get('content_description', '')) > 100 else item.get('content_description', '') or '-'
                            content_key = get_content_item_key(item)
                            tables_with_usage = content_tables_mapping.get(content_key, [])
                            
                            # For parsers, use parser_tables if available (enriched from parsers.csv)
                            if content_type == 'parser' and item.get('parser_tables') and not tables_with_usage:
                                parser_tables_str = item.get('parser_tables', '')
                                tables_list = [t.strip() for t in parser_tables_str.split(',') if t.strip()]
                                tables_with_usage = [(t, 'read') for t in tables_list]
                            
                            tables_str = format_tables_with_usage(tables_with_usage)
                            # Link to content item page, with ASIM icon if it uses ASIM parsers
                            name_display = get_content_item_link(item, "../content/", show_not_in_json=True)
                            uses_asim = any(is_asim_parser(t[0]) for t in tables_with_usage) if tables_with_usage else False
                            if uses_asim:
                                name_display = f"{ASIM_ICON} {name_display}"
                            f.write(f"| {name_display} | {desc} | {tables_str} |\n")
                        f.write("\n")
            
            # Add footnotes if any content items have status flags
            has_unlisted_items = any(item.get('not_in_solution_json', 'false') == 'true' for item in content_items)
            
            if has_unlisted_items:
                f.write("> ⚠️ Items marked with ⚠️ are not listed in the Solution JSON file. They were discovered by scanning the solution folder and may be legacy items, under development, or excluded from the official solution package.\n\n")
        
        # Additional Documentation section (from README.md files) - similar to connector docs
        if readme_content:
            f.write("## Additional Documentation\n\n")
            # Clean up README content - remove the title if it matches solution name
            lines = readme_content.strip().split('\n')
            # Skip first line if it's a title that matches the solution name
            if lines and lines[0].strip().startswith('#'):
                first_title = lines[0].strip().lstrip('#').strip()
                if first_title.lower() == solution_name.lower() or 'solution' in first_title.lower():
                    lines = lines[1:]
            
            # Include the README content (limit to reasonable size)
            readme_text = '\n'.join(lines).strip()
            if len(readme_text) > 3000:
                readme_text = readme_text[:3000].rsplit('\n', 1)[0] + '\n\n*[Content truncated...]*'
            
            f.write(f"> 📄 *Source: [{solution_name}/README.md]({readme_github_url})*\n\n")
            f.write(readme_text)
            f.write("\n\n")
        
        # Release Notes section (if available)
        if release_notes:
            f.write("## Release Notes\n\n")
            # The release notes are usually already in markdown table format
            f.write(release_notes.strip())
            f.write("\n\n")
        
        # Navigation
        f.write("---\n\n")
        write_browse_section(f, 'solution-page', "../")
    
    print(f"Generated solution page: {solution_path}")


# =============================================================================
# ASIM Parser Documentation Functions
# =============================================================================

def generate_asim_parser_page(parser: Dict[str, str], output_dir: Path, sub_to_union: Dict[str, List[str]] = None, 
                              parser_product_map: Dict[str, str] = None, tables_reference: Dict[str, Dict[str, str]] = None,
                              connectors_reference: Dict[str, Dict[str, str]] = None,
                              parser_solutions_map: Dict[str, Dict[str, str]] = None) -> None:
    """Generate a single ASIM parser documentation page.
    
    Args:
        parser: Parser data dictionary
        output_dir: Output directory for documentation
        sub_to_union: Optional mapping from sub-parser names to their parent union parsers
        parser_product_map: Optional mapping from parser equivalent_builtin to product_name
        tables_reference: Optional dictionary of table metadata for transformations/ingestion API info
        connectors_reference: Optional dictionary of connector metadata (includes solution_name)
        parser_solutions_map: Optional mapping from parser equivalent_builtin to {solutions, connectors}
    """
    if sub_to_union is None:
        sub_to_union = {}
    if parser_product_map is None:
        parser_product_map = {}
    if tables_reference is None:
        tables_reference = {}
    if connectors_reference is None:
        connectors_reference = {}
    if parser_solutions_map is None:
        parser_solutions_map = {}
    parser_name = parser.get('parser_name', 'Unknown')
    safe_name = sanitize_filename(parser_name)
    parsers_dir = output_dir / "asim"
    parsers_dir.mkdir(parents=True, exist_ok=True)
    parser_path = parsers_dir / f"{safe_name}.md"
    
    with parser_path.open("w", encoding="utf-8") as f:
        # Title with ASIM badge
        title = parser.get('parser_title', '') or parser_name
        f.write(f"# {ASIM_BADGE_LARGE} {title}\n\n")
        
        # Browse section at top
        write_browse_section(f, 'asim-parser', "../")
        f.write("---\n\n")
        
        # Metadata table
        f.write("## Parser Information\n\n")
        f.write("| Property | Value |\n")
        f.write("|:---------|:------|\n")

        equivalent = parser.get('equivalent_builtin', '')
        parser_type = parser.get('parser_type', '')

        # For unifying (union) parsers, surface both the parameter-less ASim variant and the
        # filtering im/vim variant. The mapper deduplicates the unifying pair to the ASim row
        # and records the filtering variant's identity on it, so read it directly.
        im_variant_name = parser.get('filtering_parser_name', '') if parser_type == 'union' else ''
        im_variant_builtin = parser.get('filtering_equivalent_builtin', '') if parser_type == 'union' else ''

        if im_variant_name:
            f.write(f"| **Parser Name** | `{parser_name}` (parameter-less) · `{im_variant_name}` (filtering) |\n")
        else:
            f.write(f"| **Parser Name** | `{parser_name}` |\n")

        if equivalent:
            if im_variant_builtin:
                f.write(f"| **Built-in Parser** | `{equivalent}` (parameter-less) · `{im_variant_builtin}` (filtering) |\n")
            else:
                f.write(f"| **Built-in Parser** | `{equivalent}` |\n")
        
        schema = parser.get('schema', '')
        if schema:
            f.write(f"| **Schema** | {schema} |\n")
        
        schema_version = parser.get('schema_version', '')
        if schema_version:
            f.write(f"| **Schema Version** | {schema_version} |\n")
        
        parser_type = parser.get('parser_type', '')
        type_display = {
            'union': '📦 Union (schema-level)',
            'source': '🔌 Source (product-specific)',
            'empty': '⬜ Empty (placeholder)',
        }
        if parser_type:
            f.write(f"| **Parser Type** | {type_display.get(parser_type, parser_type)} |\n")
        
        # Only show Product for source parsers (not union parsers)
        product = parser.get('product_name', '')
        if product and parser_type != 'union':
            f.write(f"| **Product** | {product} |\n")
        
        version = parser.get('parser_version', '')
        if version:
            # Add version with changelog link
            changelog_url = get_asim_changelog_url(parser)
            if changelog_url:
                f.write(f"| **Parser Version** | {version} ([version history]({changelog_url})) |\n")
            else:
                f.write(f"| **Parser Version** | {version} |\n")
        
        last_updated = parser.get('parser_last_updated', '')
        if last_updated:
            f.write(f"| **Last Updated** | {last_updated} |\n")
        
        # Unifying parser link (for source parsers) - in properties table
        equivalent = parser.get('equivalent_builtin', '')
        parser_type = parser.get('parser_type', '')
        if parser_type == 'source' and equivalent and equivalent in sub_to_union:
            union_parsers = sub_to_union[equivalent]
            if union_parsers:
                union_links = ", ".join([f"[{name}]({get_asim_parser_filename(name)}.md)" for name in sorted(union_parsers)])
                f.write(f"| **Unifying Parser** | {union_links} |\n")
        
        # Source file link - in properties table
        github_url = parser.get('github_url', '')
        source_file = parser.get('source_file', '')
        if github_url and source_file:
            f.write(f"| **Source File** | [{source_file}]({github_url}) |\n")
        
        f.write("\n")
        
        # Description
        description = parser.get('description', '')
        if description:
            f.write("## Description\n\n")
            f.write(f"{description}\n\n")
        
        # Sub-parsers (for union parsers)
        sub_parsers = parser.get('sub_parsers', '')
        if sub_parsers:
            f.write("## Products\n\n")
            f.write("This union parser includes parsers for the following products:\n\n")
            f.write("| Product | Source Parser | Solutions |\n")
            f.write("|:--------|:--------------|:----------|\n")
            for sub in sorted(sub_parsers.split(';')):
                sub = sub.strip()
                if sub:
                    # Skip empty parsers (e.g., _Im_Dns_Empty) - they have no pages or products
                    if sub.lower().endswith('_empty'):
                        continue
                    # Get product name from mapping, use sub-parser name if not found
                    product = parser_product_map.get(sub, '')
                    # Use get_asim_parser_filename to get correct filename from mapping
                    # Sub-parsers are referenced by equivalent_builtin but files use parser_name
                    sub_filename = get_asim_parser_filename(sub)
                    # Get solutions for this sub-parser
                    sub_sol_info = parser_solutions_map.get(sub, {})
                    solutions_str = sub_sol_info.get('solutions', '')
                    associated_connectors = sub_sol_info.get('connectors', '')
                    solution_display = ''
                    if solutions_str:
                        solution_list = [s.strip() for s in solutions_str.split(',') if s.strip()]
                        connector_list = [c.strip() for c in associated_connectors.split(',') if c.strip()]
                        solution_links = []
                        for s in solution_list:
                            # Find connectors for this solution - check if any are deprecated
                            solution_connectors = [c for c in connector_list
                                                   if connectors_reference.get(c, {}).get('solution_name', '') == s]
                            connector_for_legacy = ''
                            for c in solution_connectors:
                                if is_connector_deprecated(c, connectors_reference):
                                    connector_for_legacy = c
                                    break
                            if not connector_for_legacy and solution_connectors:
                                connector_for_legacy = solution_connectors[0]
                            link = format_solution_link_with_legacy(s, connector_for_legacy, connectors_reference, "../solutions/")
                            solution_links.append(link)
                        solution_display = '<br>'.join(solution_links)
                    f.write(f"| {product} | [{sub}]({sub_filename}.md) | {solution_display} |\n")
            f.write("\n")
        
        # Tables - using standardized tables table with Selection Criteria
        tables = parser.get('tables', '')
        if tables:
            tables_list = [t.strip() for t in tables.split(';') if t.strip()]
            filter_fields = parser.get('filter_fields', '')
            
            f.write("## Source Tables\n\n")
            f.write("This parser reads from the following tables:\n\n")
            
            write_tables_table(f, tables_list, tables_reference, "../tables/", filter_fields,
                              include_transforms=True, include_ingestion_api=True,
                              table_fields=parser.get("_table_fields"))
        
        # Parser Parameters
        params = parser.get('parser_params', '')
        if params:
            f.write("## Parameters\n\n")
            f.write("| Name | Type | Default |\n")
            f.write("|:-----|:-----|:--------|\n")
            for param in params.split(';'):
                param = param.strip()
                if param and ':' in param:
                    parts = param.split(':')
                    name = parts[0]
                    rest = ':'.join(parts[1:])
                    if '=' in rest:
                        ptype, default = rest.split('=', 1)
                        f.write(f"| `{name}` | {ptype} | {default} |\n")
                    else:
                        f.write(f"| `{name}` | {rest} | |\n")
            f.write("\n")
        
        # Associated Connectors (for source parsers with connector associations)
        associated_connectors = parser.get('associated_connectors', '')
        associated_solutions = parser.get('associated_solutions', '')
        if associated_connectors:
            f.write("## Associated Connectors\n\n")
            f.write("The following connectors provide data for this parser:\n\n")
            f.write("| Connector | Solution |\n")
            f.write("|:----------|:---------|\n")
            
            # Parse connector and solution lists
            connector_list = [c.strip() for c in associated_connectors.split(',') if c.strip()]
            solution_list = [s.strip() for s in associated_solutions.split(',') if s.strip()] if associated_solutions else []
            
            # Create a lookup from connector to solutions for better formatting
            for connector in connector_list:
                # Each connector links to its connector page
                connector_link = f"[{connector}](../connectors/{sanitize_filename(connector)}.md)"
                # Look up solution_name from connectors_reference
                solution_name = ''
                if connector in connectors_reference:
                    solution_name = connectors_reference[connector].get('solution_name', '')
                if solution_name:
                    solution_link = format_solution_link_with_legacy(solution_name, connector, connectors_reference, "../solutions/")
                    f.write(f"| {connector_link} | {solution_link} |\n")
                else:
                    f.write(f"| {connector_link} | |\n")
            
            f.write("\n")
            
            # If there are solutions, list them separately with legacy markers
            if solution_list:
                f.write(f"**Solutions:** ")
                solution_links = []
                for s in solution_list:
                    # Find connectors for this solution - check if any are deprecated
                    solution_connectors = [c for c in connector_list
                                           if connectors_reference.get(c, {}).get('solution_name', '') == s]
                    # Use the first deprecated connector, or first connector if none deprecated
                    connector_for_legacy = ''
                    for c in solution_connectors:
                        if is_connector_deprecated(c, connectors_reference):
                            connector_for_legacy = c
                            break
                    if not connector_for_legacy and solution_connectors:
                        connector_for_legacy = solution_connectors[0]
                    link = format_solution_link_with_legacy(s, connector_for_legacy, connectors_reference, "../solutions/")
                    solution_links.append(link)
                f.write(", ".join(solution_links))
                f.write("\n\n")
        
        # References
        refs = parser.get('references', '')
        if refs:
            f.write("## References\n\n")
            for ref in refs.split(';'):
                ref = ref.strip()
                if ref:
                    f.write(f"- {ref}\n")
            f.write("\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'asim-parser', "../")


# ==================== NON-ASIM PARSER DOCUMENTATION ====================

def generate_parsers_index(parsers: List[Dict[str, str]], output_dir: Path, solutions_reference: Dict[str, Dict[str, str]] = None) -> int:
    """Generate non-ASIM parsers index page organized alphabetically like connectors.
    
    Filters out TXT parsers when a YAML version exists in the same directory.
    """
    if not parsers:
        return 0
    
    if solutions_reference is None:
        solutions_reference = {}
    
    parsers_dir = output_dir / "parsers"
    parsers_dir.mkdir(parents=True, exist_ok=True)
    
    # Filter out TXT duplicates - if both TXT and YAML exist for same parser name in same solution, keep YAML
    # Build a set of (parser_name, solution_name) that have YAML versions
    yaml_parsers_set: Set[tuple] = set()
    for p in parsers:
        if p.get('file_type', '').lower() == 'yaml':
            yaml_parsers_set.add((p.get('parser_name', ''), p.get('solution_name', '') or p.get('location', '')))
    
    # Filter parsers - exclude TXT if YAML exists for same parser in same location
    filtered_parsers = []
    txt_duplicates_removed = 0
    for p in parsers:
        parser_name = p.get('parser_name', '')
        location_key = p.get('solution_name', '') or p.get('location', '')
        file_type = p.get('file_type', '').lower()
        
        if file_type == 'txt' and (parser_name, location_key) in yaml_parsers_set:
            txt_duplicates_removed += 1
            continue
        filtered_parsers.append(p)
    
    parsers = filtered_parsers
    
    # Group parsers by type
    legacy_parsers = [p for p in parsers if p.get('location') == 'legacy']
    solution_parsers = [p for p in parsers if p.get('location') == 'solution']
    
    # Count discovered parsers
    discovered_parsers = [p for p in solution_parsers if p.get('discovered', 'false') == 'true']
    listed_solution_parsers = [p for p in solution_parsers if p.get('discovered', 'false') != 'true']
    
    # Count unique solutions with parsers
    solutions_with_parsers: Set[str] = set()
    for parser in solution_parsers:
        solution_name = parser.get('solution_name', '')
        if solution_name:
            solutions_with_parsers.add(solution_name)
    
    # Create alphabetical index for all parsers
    by_letter: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for parser in parsers:
        name = parser.get('parser_name', '')
        if not name:
            continue
        first_letter = name[0].upper()
        if first_letter.isalpha():
            by_letter[first_letter].append(parser)
        else:
            by_letter['#'].append(parser)
    
    index_path = parsers_dir / "parsers-index.md"
    
    with index_path.open("w", encoding="utf-8") as f:
        f.write("# Parsers Index\n\n")
        f.write("This page lists all non-ASIM parsers available in Microsoft Sentinel.\n\n")
        f.write("Parsers are KQL functions that transform and normalize log data for easier querying.\n\n")
        
        # Navigation at top
        write_browse_section(f, 'parser-index', "../")
        f.write("---\n\n")
        
        # Summary count
        f.write(f"**{len(parsers)} parsers** ({len(legacy_parsers)} legacy, {len(listed_solution_parsers)} solution, {len(discovered_parsers)} discovered). ")
        f.write(f"See [📊 Statistics](../statistics.md) for detailed breakdowns.\n\n")
        
        # Footnotes
        f.write("*Legacy parsers are located in the top-level `/Parsers` folder. ")
        f.write("Solution parsers are included within specific solution packages.*\n\n")
        if discovered_parsers:
            f.write("> ⚠️ Discovered parsers were found in solution folders but are not listed in the Solution JSON file. They may be legacy items, under development, or excluded from the official solution package.\n\n")
        
        # Letter navigation
        f.write("---\n\n")
        f.write("**Jump to:** ")
        letters = sorted(by_letter.keys())
        f.write(" | ".join(f"[{letter}](#{letter.lower() if letter != '#' else 'symbols'})" for letter in letters))
        f.write("\n\n")
        
        # Source legend
        f.write("> **Source:** 📦 Solution | 📂 Legacy\n\n")
        
        # Generate sections by letter with table format
        for letter in letters:
            anchor = letter.lower() if letter != '#' else 'symbols'
            display_letter = letter if letter != '#' else '# (Symbols)'
            f.write(f"## {display_letter}\n\n")
            f.write("| Parser | Source | Tables |\n")
            f.write("|:-------|:-------|:-------|\n")
            
            for parser in sorted(by_letter[letter], key=lambda p: p.get('parser_name', '').lower()):
                name = parser.get('parser_name', '')
                solution_name = parser.get('solution_name', '')
                location = parser.get('location', '')
                tables = parser.get('tables', '')
                is_discovered = parser.get('discovered', 'false') == 'true'
                
                # Parser link with discovered marker
                filename = sanitize_anchor(name)
                discovered_marker = " ⚠️" if is_discovered else ""
                parser_link = f"[{name}]({filename}.md){discovered_marker}"
                
                # Source column with icon and solution link
                if location == 'legacy':
                    source_display = "📂 *Legacy*"
                elif solution_name:
                    solution_filename = sanitize_filename(solution_name)
                    source_display = f"📦 [{solution_name}](../solutions/{solution_filename}.md)"
                else:
                    source_display = "?"
                
                # Format tables (limit display)
                tables_list = [t.strip() for t in tables.split(',') if t.strip()][:2]
                tables_display = ', '.join(tables_list)
                if len(tables.split(',')) > 2:
                    tables_display += ', ...'
                if not tables_display:
                    tables_display = "?"
                
                f.write(f"| {parser_link} | {source_display} | {tables_display} |\n")
            
            f.write("\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'parser-index', "../")
    
    return len(parsers), txt_duplicates_removed


def generate_parser_pages(parsers: List[Dict[str, str]], output_dir: Path, solutions_reference: Dict[str, Dict[str, str]] = None,
                          tables_reference: Dict[str, Dict[str, str]] = None) -> int:
    """Generate individual parser documentation pages."""
    if not parsers:
        return 0
    
    if solutions_reference is None:
        solutions_reference = {}
    
    if tables_reference is None:
        tables_reference = {}
    
    parsers_dir = output_dir / "parsers"
    parsers_dir.mkdir(parents=True, exist_ok=True)
    
    pages_created = 0
    generated_files: Set[str] = set()
    
    for parser in parsers:
        name = parser.get('parser_name', '')
        if not name:
            continue
        
        filename = sanitize_anchor(name)
        if filename in generated_files:
            continue
        generated_files.add(filename)
        
        parser_path = parsers_dir / f"{filename}.md"
        
        with parser_path.open("w", encoding="utf-8") as f:
            # Check if discovered
            is_discovered = parser.get('discovered', 'false') == 'true'
            discovered_marker = f" {DISCOVERED_ICON}" if is_discovered else ""
            
            f.write(f"# {name}{discovered_marker}\n\n")
            
            # Add footnote for discovered parsers
            if is_discovered:
                f.write(DISCOVERED_FOOTNOTE + "\n\n")
            
            # Browse navigation at top
            write_browse_section(f, 'parser', "../")
            f.write("---\n\n")
            
            # Description
            description = parser.get('description', '')
            if description:
                f.write(f"{description}\n\n")
            
            # Metadata table
            f.write("## Parser Information\n\n")
            f.write("| Attribute | Value |\n")
            f.write("|:----------|:------|\n")
            
            title = parser.get('parser_title', '')
            if title and title != name:
                f.write(f"| Title | {title} |\n")
            
            location = parser.get('location', '')
            location_display = "Legacy (/Parsers)" if location == 'legacy' else "Solution"
            f.write(f"| Location | {location_display} |\n")
            
            solution_name = parser.get('solution_name', '')
            if solution_name:
                solution_filename = sanitize_filename(solution_name)
                sol_info = solutions_reference.get(solution_name, {})
                is_published = sol_info.get('is_published', 'true') != 'false'
                unpub_marker = " ⚠️" if not is_published else ""
                f.write(f"| Solution | [{solution_name}](../solutions/{solution_filename}.md){unpub_marker} |\n")
            
            version = parser.get('parser_version', '')
            if version:
                f.write(f"| Version | {version} |\n")
            
            last_updated = parser.get('parser_last_updated', '')
            if last_updated:
                f.write(f"| Last Updated | {last_updated} |\n")
            
            category = parser.get('parser_category', '')
            if category:
                f.write(f"| Category | {category} |\n")
            
            file_type = parser.get('file_type', '')
            if file_type:
                f.write(f"| File Type | .{file_type} |\n")
            
            github_url = parser.get('github_url', '')
            if github_url:
                f.write(f"| Source | [View on GitHub]({github_url}) |\n")
            
            f.write("\n")
            
            # Tables section - using standardized tables table with Selection Criteria
            tables = parser.get('tables', '')
            if tables:
                tables_list = [t.strip() for t in tables.split(',') if t.strip()]
                filter_fields = parser.get('filter_fields', '')
                
                f.write("## Source Tables\n\n")
                f.write("This parser reads from the following tables:\n\n")
                
                write_tables_table(f, tables_list, tables_reference, "../tables/", filter_fields,
                                  include_transforms=True, include_ingestion_api=True,
                                  table_fields=parser.get("_table_fields"))
            
            # Navigation footer
            f.write("---\n\n")
            write_browse_section(f, 'parser', "../")
        
        pages_created += 1
    
    return pages_created


def generate_asim_index(parsers: List[Dict[str, str]], output_dir: Path,
                        connectors_reference: Dict[str, Dict[str, str]] = None) -> int:
    """Generate ASIM parsers index page grouped by schema.
    
    Args:
        parsers: List of ASIM parser dictionaries
        output_dir: Output directory path
        connectors_reference: Dictionary of connector_id -> connector info (for legacy detection)
    """
    if not parsers:
        return 0
    
    if connectors_reference is None:
        connectors_reference = {}
    
    asim_dir = output_dir / "asim"
    asim_dir.mkdir(parents=True, exist_ok=True)
    index_path = asim_dir / "asim-index.md"
    
    # Group parsers by schema
    by_schema: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for parser in parsers:
        schema = parser.get('schema', 'Other')
        by_schema[schema].append(parser)
    
    # Count by type. Unifying (union) parsers come as an ASim (parameter-less) and an
    # im/vim (filtering) variant for the same schema; the listing is deduplicated to the
    # ASim variant, so count only those. Source parsers are already a single ASim parser each.
    union_count = sum(1 for p in parsers if p.get('parser_type') == 'union' and p.get('parser_name', '').startswith('ASim'))
    source_count = sum(1 for p in parsers if p.get('parser_type') == 'source')
    empty_count = sum(1 for p in parsers if p.get('parser_type') == 'empty')
    
    with index_path.open("w", encoding="utf-8") as f:
        f.write(f"# {ASIM_BADGE_LARGE} ASIM Parsers Index\n\n")
        
        f.write("The Advanced Security Information Model (ASIM) provides a layer of abstraction between ")
        f.write("the various data sources and the user. ASIM parsers normalize data from different sources ")
        f.write("to a common schema, enabling queries that work across multiple data sources.\n\n")
        
        f.write("📚 **Learn more:** [ASIM-based domain solutions for Microsoft Sentinel](https://learn.microsoft.com/azure/sentinel/domain-based-essential-solutions)\n\n")
        schema_browser_path = (
            _ASIM_BROWSER_PATH
            if _ASIM_BROWSER_PATH.startswith(('http://', 'https://'))
            else f"../{_ASIM_BROWSER_PATH}"
        )
        f.write(f"🔎 **Explore the schemas:** [ASIM field definitions and parser coverage]({schema_browser_path})\n\n")
        
        # Navigation at top
        write_browse_section(f, 'asim-index', "../")
        f.write("---\n\n")
        
        # Summary count
        f.write(f"**{len(by_schema)} schemas** with {source_count} source parsers and {union_count} unifying parsers. ")
        f.write(f"See [📊 Statistics](../statistics.md) for detailed breakdowns.\n\n")
        
        f.write("\\* *Each unifying parser is available as a parameter-less `ASim` parser and a filtering `im`/`vim` parser; both are listed on the parser's page.*\n\n")
        
        # Quick links by schema with detailed counts
        f.write("## Schemas\n\n")
        for schema in sorted(by_schema.keys()):
            anchor = schema.lower().replace(' ', '-')
            schema_parsers = by_schema[schema]
            schema_source = sum(1 for p in schema_parsers if p.get('parser_type') == 'source')
            schema_union = sum(1 for p in schema_parsers if p.get('parser_type') == 'union' and p.get('parser_name', '').startswith('ASim'))
            schema_empty = sum(1 for p in schema_parsers if p.get('parser_type') == 'empty')
            
            # Build counts string
            counts_parts = []
            if schema_source > 0:
                counts_parts.append(f"{schema_source} source")
            if schema_union > 0:
                counts_parts.append(f"{schema_union} unifying")
            if schema_empty > 0:
                counts_parts.append(f"{schema_empty} empty")
            counts_str = ", ".join(counts_parts)
            f.write(f"- [{schema}](#{anchor}) ({counts_str})\n")
        f.write("\n")
        
        # Parsers by schema
        for schema in sorted(by_schema.keys()):
            anchor = schema.lower().replace(' ', '-')
            schema_parsers = by_schema[schema]
            
            f.write(f"## {schema}\n\n")
            
            # Separate union and source parsers. Unifying parsers are deduplicated to the
            # ASim variant; the filtering im/vim variant is surfaced on the parser's page.
            union_parsers = [p for p in schema_parsers if p.get('parser_type') == 'union' and p.get('parser_name', '').startswith('ASim')]
            source_parsers = [p for p in schema_parsers if p.get('parser_type') == 'source']
            empty_parsers = [p for p in schema_parsers if p.get('parser_type') == 'empty']
            
            # Show union parser first (main entry point)
            if union_parsers:
                f.write("### Union Parsers\n\n")
                f.write("These are the main entry points that combine all source parsers:\n\n")
                f.write("| Parser | Built-in Name | Version |\n")
                f.write("|:-------|:--------------|:--------|\n")
                for p in sorted(union_parsers, key=lambda x: x.get('parser_name', '')):
                    name = p.get('parser_name', '')
                    safe_name = sanitize_filename(name)
                    builtin = p.get('equivalent_builtin', '')
                    version = p.get('parser_version', '')
                    # Link version to changelog
                    changelog_url = get_asim_changelog_url(p)
                    version_display = f"[{version}]({changelog_url})" if changelog_url and version else version
                    f.write(f"| [{name}]({safe_name}.md) | `{builtin}` | {version_display} |\n")
                f.write("\n")
            
            # Products list before source parsers
            if source_parsers:
                # Collect unique products
                products = set()
                for p in source_parsers:
                    product = p.get('product_name', '').strip()
                    if product and product.lower() != 'source agnostic':
                        products.add(product)
                
                if products:
                    f.write("### Supported Products\n\n")
                    product_links = []
                    for product in sorted(products, key=str.lower):
                        anchor = product.lower().replace(' ', '-').replace('/', '-').replace('(', '').replace(')', '')
                        product_links.append(f"[{product}](asim-products-index.md#{anchor})")
                    f.write(", ".join(product_links) + "\n\n")
            
            # Source parsers
            if source_parsers:
                f.write("### Source Parsers\n\n")
                f.write("| Parser | Product | Solution | Version |\n")
                f.write("|:-------|:--------|:---------|:--------|\n")
                for p in sorted(source_parsers, key=lambda x: x.get('parser_name', '')):
                    name = p.get('parser_name', '')
                    safe_name = sanitize_filename(name)
                    
                    # Extract display name: remove ASim/vim prefix and schema name
                    # e.g., ASimProcessCreateMicrosoftSecurityEvents -> MicrosoftSecurityEvents
                    display_name = name
                    if name.startswith('ASim'):
                        # Remove 'ASim' prefix
                        display_name = name[4:]
                        # Remove schema name (first part in CamelCase)
                        # Schema is the first word before the product name
                        # We'll use the schema field to determine what to strip
                        parser_schema = p.get('schema', '')
                        if parser_schema and display_name.startswith(parser_schema):
                            display_name = display_name[len(parser_schema):]
                    elif name.startswith('vim'):
                        display_name = name[3:]
                        parser_schema = p.get('schema', '')
                        if parser_schema and display_name.startswith(parser_schema):
                            display_name = display_name[len(parser_schema):]
                    
                    # Link to the parser page
                    parser_cell = f"[{display_name}]({safe_name}.md)"
                    
                    product = p.get('product_name', '')
                    
                    # Get solutions from associated_solutions - show all, separated by <br>
                    # Mark solutions with "(legacy connector)" if the connector relating them is deprecated
                    solutions = p.get('associated_solutions', '')
                    associated_connectors = p.get('associated_connectors', '')
                    solution_display = ''
                    if solutions:
                        solution_list = [s.strip() for s in solutions.split(',') if s.strip()]
                        connector_list = [c.strip() for c in associated_connectors.split(',') if c.strip()]
                        solution_links = []
                        for s in solution_list:
                            # Find connectors for this solution - check if any are deprecated
                            solution_connectors = [c for c in connector_list
                                                   if connectors_reference.get(c, {}).get('solution_name', '') == s]
                            # Use the first deprecated connector, or first connector if none deprecated
                            connector_for_legacy = ''
                            for c in solution_connectors:
                                if is_connector_deprecated(c, connectors_reference):
                                    connector_for_legacy = c
                                    break
                            if not connector_for_legacy and solution_connectors:
                                connector_for_legacy = solution_connectors[0]
                            link = format_solution_link_with_legacy(s, connector_for_legacy, connectors_reference, "../solutions/")
                            solution_links.append(link)
                        solution_display = '<br>'.join(solution_links)
                    
                    version = p.get('parser_version', '')
                    # Link version to changelog
                    changelog_url = get_asim_changelog_url(p)
                    version_display = f"[{version}]({changelog_url})" if changelog_url and version else version
                    f.write(f"| {parser_cell} | {product} | {solution_display} | {version_display} |\n")
                f.write("\n")
            
            # Empty parsers (collapsed)
            if empty_parsers:
                f.write("<details>\n")
                f.write("<summary>Empty Parsers ({} parser{})</summary>\n\n".format(
                    len(empty_parsers), 's' if len(empty_parsers) != 1 else ''))
                f.write("| Parser | Description |\n")
                f.write("|:-------|:------------|\n")
                for p in sorted(empty_parsers, key=lambda x: x.get('parser_name', '')):
                    name = p.get('parser_name', '')
                    safe_name = sanitize_filename(name)
                    desc = p.get('description', 'Empty placeholder parser')
                    if len(desc) > 60:
                        desc = desc[:57] + "..."
                    desc = desc.replace('\n', ' ').replace('|', '\\|')
                    f.write(f"| [{name}]({safe_name}.md) | {desc} |\n")
                f.write("\n</details>\n\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'asim-index', "../")
    
    print(f"Generated ASIM index: {index_path}")
    return len(parsers)


def generate_asim_products_index(parsers: List[Dict[str, str]], output_dir: Path) -> int:
    """Generate ASIM parsers index page grouped by product."""
    if not parsers:
        return 0
    
    asim_dir = output_dir / "asim"
    asim_dir.mkdir(parents=True, exist_ok=True)
    index_path = asim_dir / "asim-products-index.md"
    
    # Group parsers by product (excluding union and empty parsers which are "Source agnostic")
    by_product: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for parser in parsers:
        # Only include source parsers (not union or empty)
        if parser.get('parser_type') != 'source':
            continue
        product = parser.get('product_name', '').strip()
        if product and product.lower() != 'source agnostic':
            by_product[product].append(parser)
    
    # Calculate unique schemas and tables per product
    product_stats: Dict[str, Dict[str, set]] = {}
    for product, product_parsers in by_product.items():
        schemas = set()
        tables = set()
        for p in product_parsers:
            schema = p.get('schema', '')
            if schema:
                schemas.add(schema)
            parser_tables = p.get('tables', '')
            if parser_tables:
                for t in parser_tables.split(';'):
                    t = t.strip()
                    if t:
                        tables.add(t)
        product_stats[product] = {'schemas': schemas, 'tables': tables}
    
    with index_path.open("w", encoding="utf-8") as f:
        f.write(f"# {ASIM_BADGE_LARGE} ASIM Parsers by Product\n\n")
        
        f.write("This index organizes ASIM parsers by the product or data source they normalize. ")
        f.write("Use this view to find ASIM support for a specific product, including which schemas ")
        f.write("are supported and which tables contain the source data.\n\n")
        
        # Navigation at top
        write_browse_section(f, 'asim-products', "../")
        f.write("---\n\n")
        
        # Summary count
        total_parsers = sum(len(p) for p in by_product.values())
        total_parser_pairs = total_parsers // 2
        
        # Count unique schemas and tables
        all_schemas = set()
        all_tables = set()
        for stats in product_stats.values():
            all_schemas.update(stats['schemas'])
            all_tables.update(stats['tables'])
        
        f.write(f"**{len(by_product):,} products** with {total_parser_pairs:,} source parser pairs covering {len(all_schemas)} schemas. ")
        f.write(f"See [📊 Statistics](../statistics.md) for detailed breakdowns.\n\n")
        
        # Quick product list with counts
        f.write("## Products Overview\n\n")
        f.write("| Product | Parsers | Schemas | Tables |\n")
        f.write("|:--------|--------:|--------:|-------:|\n")
        for product in sorted(by_product.keys(), key=str.lower):
            anchor = product.lower().replace(' ', '-').replace('/', '-').replace('(', '').replace(')', '')
            parser_count = len(by_product[product])
            schema_count = len(product_stats[product]['schemas'])
            table_count = len(product_stats[product]['tables'])
            f.write(f"| [{product}](#{anchor}) | {parser_count} | {schema_count} | {table_count} |\n")
        f.write("\n")
        
        # Detailed section per product
        for product in sorted(by_product.keys(), key=str.lower):
            product_parsers = by_product[product]
            stats = product_stats[product]
            
            f.write(f"## {product}\n\n")
            
            # Group by schema within product
            by_schema: Dict[str, List[Dict[str, str]]] = defaultdict(list)
            for p in product_parsers:
                schema = p.get('schema', 'Other')
                by_schema[schema].append(p)
            
            f.write(f"**Schemas:** {', '.join(sorted(stats['schemas']))}\n\n")
            
            if stats['tables']:
                f.write(f"**Tables:** ")
                table_links = []
                for t in sorted(stats['tables']):
                    # Use format_table_link but strip backticks for inline formatting
                    link = format_table_link(t, "../tables/").replace('`', '')
                    table_links.append(link)
                f.write(", ".join(table_links))
                f.write("\n\n")
            
            f.write("### Parsers\n\n")
            f.write("| Parser | Schema | Tables | Version |\n")
            f.write("|:-------|:-------|:-------|:--------|\n")
            
            for p in sorted(product_parsers, key=lambda x: (x.get('schema', ''), x.get('parser_name', ''))):
                name = p.get('parser_name', '')
                safe_name = sanitize_filename(name)
                schema = p.get('schema', '')
                tables = p.get('tables', '')
                version = p.get('parser_version', '')
                
                # Derive vim parser name from ASim parser name
                if name.startswith('ASim'):
                    vim_name = 'vim' + name[4:]  # Replace 'ASim' with 'vim'
                    vim_safe_name = sanitize_filename(vim_name)
                    parser_cell = f"ASim: [{name}]({safe_name}.md)<br>vim: [{vim_name}]({vim_safe_name}.md)"
                else:
                    parser_cell = f"[{name}]({safe_name}.md)"
                
                # Build table links for the Tables column using format_table_link
                if tables:
                    table_list = [t.strip() for t in tables.split(';') if t.strip()]
                    # Use format_table_link but strip backticks for table cell formatting
                    table_links = [format_table_link(t, "../tables/").replace('`', '') for t in sorted(table_list)]
                    tables_cell = ", ".join(table_links)
                else:
                    tables_cell = ""
                f.write(f"| {parser_cell} | {schema} | {tables_cell} | {version} |\n")
            
            f.write("\n")
        
        # Navigation footer
        f.write("---\n\n")
        write_browse_section(f, 'asim-products', "../")
    
    print(f"Generated ASIM products index: {index_path}")
    return len(by_product)


def _logic_apps_page_filename(api_name: str, api_kind: str) -> str:
    """Stable filename slug for a Logic Apps connector / built-in action page."""
    kind_prefix = {'managedApi': 'managed', 'customApi': 'custom', 'builtin': 'builtin'}.get(api_kind, 'other')
    return f"{kind_prefix}-{sanitize_filename(api_name)}"


def generate_logic_apps_index(
    playbook_connectors_by_playbook: Dict[Tuple[str, str], List[Dict[str, str]]],
    output_dir: Path,
    content_items_by_solution: Optional[Dict[str, List[Dict[str, str]]]] = None,
) -> Tuple[int, int]:
    """
    Generate the Logic Apps connectors / built-in actions index plus a per-connector page.
    
    Each per-connector page lists every playbook that uses the connector and the solution it
    belongs to. Microsoft Learn URLs are resolved (and cached) via `resolve_connector_learn_url`.
    
    Returns: (number of connectors/actions, number of per-connector pages written)
    """
    if not playbook_connectors_by_playbook:
        return (0, 0)
    
    la_dir = output_dir / "logic-apps"
    la_dir.mkdir(parents=True, exist_ok=True)
    
    # Build a (solution_folder, content_file) -> playbook content item lookup so we can
    # generate accurate links to playbook content pages (which embed a uniqueness hash).
    # For standalone playbooks (under /Playbooks/ not in any Solutions folder),
    # solution_folder is empty — match those on content_file alone.
    playbook_lookup: Dict[Tuple[str, str], Dict[str, str]] = {}
    if content_items_by_solution:
        for items in content_items_by_solution.values():
            for ci in items:
                if (ci.get('content_type') or '') != 'playbook':
                    continue
                key = (ci.get('solution_folder') or '', ci.get('content_file') or '')
                if key[1]:
                    playbook_lookup[key] = ci
    
    # Aggregate across all playbooks: (api_name, api_kind) -> list of playbook usage records
    # Each record: { playbook_name, solution_name, solution_folder, playbook_file, connection_count, action_count, github_url }
    aggregated: Dict[Tuple[str, str], List[Dict[str, str]]] = defaultdict(list)
    for rows in playbook_connectors_by_playbook.values():
        for r in rows:
            api_name = (r.get('api_name') or '').strip()
            api_kind = (r.get('api_kind') or '').strip()
            if not api_name or not api_kind:
                continue
            aggregated[(api_name, api_kind)].append(r)
    
    # ----- Build the index page -----
    index_path = la_dir / "logic-apps-index.md"
    
    # Per-key counts
    def _kind_label(kind: str) -> str:
        return {'managedApi': 'Managed', 'customApi': 'Custom', 'builtin': 'Built-in'}.get(kind, kind or '-')
    
    # Sort by playbook count desc, then by name (kind is shown in the Type column)
    def _index_sort_key(item):
        (name, kind), records = item
        unique_playbooks = len({(r.get('solution_folder') or '', r.get('playbook_file') or '') for r in records})
        return (-unique_playbooks, name.lower())
    
    sorted_items = sorted(aggregated.items(), key=_index_sort_key)
    
    pages_written = 0
    
    with index_path.open("w", encoding="utf-8") as f:
        f.write("# Logic App Connectors and Built-in Actions\n\n")
        write_browse_section(f, 'logic-apps-index', "../")
        f.write("Logic Apps connectors and built-in actions referenced by Microsoft Sentinel "
                "playbooks. Multiple action instances of the same connector within a playbook "
                "are aggregated.\n\n")
        
        # Summary metrics
        total_managed = sum(1 for (_, k) in aggregated.keys() if k == 'managedApi')
        total_custom = sum(1 for (_, k) in aggregated.keys() if k == 'customApi')
        total_builtin = sum(1 for (_, k) in aggregated.keys() if k == 'builtin')
        total_playbooks = len({(r.get('solution_folder') or '', r.get('playbook_file') or '')
                               for rows in aggregated.values() for r in rows})
        
        f.write("| Type | Count | Description |\n")
        f.write("|:-----|------:|:------------|\n")
        f.write(f"| Managed connectors | {total_managed:,} | `Microsoft.Web/connections` resources backed by Microsoft-published APIs (`/providers/Microsoft.Web/locations/.../managedApis/...`). |\n")
        f.write(f"| Custom connectors | {total_custom:,} | Solution-specific APIs (`/customApis/...`). |\n")
        f.write(f"| Built-in action types | {total_builtin:,} | Workflow actions of type `Http`, `Function`, `Workflow`, or `ApiManagement` that don't use a connection resource. |\n")
        f.write(f"| Playbooks using Logic App connectors / built-ins | {total_playbooks:,} | |\n")
        f.write("\n")
        
        f.write("| Connector / Action | Type | Playbooks | Solutions | Microsoft Learn |\n")
        f.write("|:-------------------|:-----|----------:|----------:|:----------------|\n")
        for (api_name, api_kind), records in sorted_items:
            unique_playbooks = {(r.get('solution_folder') or '', r.get('playbook_file') or '') for r in records}
            unique_solutions = {(r.get('solution_name') or '').strip() for r in records}
            unique_solutions.discard('')
            page_slug = _logic_apps_page_filename(api_name, api_kind)
            learn_url = resolve_connector_learn_url(api_name, api_kind)
            learn_cell = f"[Learn]({learn_url})" if learn_url else "—"
            f.write(f"| [`{api_name}`]({page_slug}.md) | {_kind_label(api_kind)} "
                    f"| {len(unique_playbooks)} | {len(unique_solutions)} | {learn_cell} |\n")
        f.write("\n")
        
        f.write("---\n\n")
        write_browse_section(f, 'logic-apps-index', "../")
    
    print(f"Generated Logic Apps index: {index_path}")
    
    # ----- Build per-connector pages -----
    for (api_name, api_kind), records in sorted_items:
        page_slug = _logic_apps_page_filename(api_name, api_kind)
        page_path = la_dir / f"{page_slug}.md"
        
        # Group records by playbook (dedupe by solution_folder + playbook_file)
        by_playbook: Dict[Tuple[str, str], Dict[str, Any]] = {}
        for r in records:
            key = (r.get('solution_folder') or '', r.get('playbook_file') or '')
            existing = by_playbook.get(key)
            try:
                action_count = int(r.get('action_count') or 0)
            except (TypeError, ValueError):
                action_count = 0
            try:
                connection_count = int(r.get('connection_count') or 0)
            except (TypeError, ValueError):
                connection_count = 0
            if existing is None:
                by_playbook[key] = {
                    'solution_name': r.get('solution_name') or '',
                    'solution_folder': r.get('solution_folder') or '',
                    'solution_github_url': r.get('solution_github_url') or '',
                    'playbook_name': r.get('playbook_name') or '',
                    'playbook_file': r.get('playbook_file') or '',
                    'action_count': action_count,
                    'connection_count': connection_count,
                }
            else:
                existing['action_count'] += action_count
                existing['connection_count'] += connection_count
        
        def _pb_display_name(r: Dict[str, Any]) -> str:
            name = r.get('playbook_name') or ''
            if name in ('', '<PlaybookName>', 'PlaybookName'):
                ci = playbook_lookup.get((r.get('solution_folder') or '', r.get('playbook_file') or ''))
                if ci:
                    name = ci.get('content_name', '') or name
            if not name or name in ('<PlaybookName>', 'PlaybookName'):
                pb_file = r.get('playbook_file') or ''
                name = pb_file.split('/')[0] if '/' in pb_file else (pb_file or '(unnamed)')
            return name

        sorted_playbooks = sorted(
            by_playbook.values(),
            key=lambda r: _pb_display_name(r).lower(),
        )
        
        learn_url = resolve_connector_learn_url(api_name, api_kind)
        
        with page_path.open("w", encoding="utf-8") as f:
            f.write(f"# `{api_name}` — {_kind_label(api_kind)}\n\n")
            write_browse_section(f, 'logic-apps-page', "../")
            
            # Attribute block
            f.write("| Attribute | Value |\n")
            f.write("|:----------|:------|\n")
            f.write(f"| **Type** | {_kind_label(api_kind)} |\n")
            f.write(f"| **Playbooks using** | {len(by_playbook):,} |\n")
            unique_solutions = sorted({(r.get('solution_name') or '').strip() for r in by_playbook.values() if r.get('solution_name')})
            f.write(f"| **Solutions** | {len(unique_solutions):,} |\n")
            if learn_url:
                f.write(f"| **Microsoft Learn** | [View Documentation]({learn_url}) |\n")
            else:
                f.write(f"| **Microsoft Learn** | — |\n")
            f.write("\n")
            
            # Playbooks table
            f.write("## Playbooks Using This Connector\n\n")
            f.write("| Playbook | Solution | Connections | Actions |\n")
            f.write("|:---------|:---------|------------:|--------:|\n")
            for pb in sorted_playbooks:
                pb_name_raw = pb['playbook_name'] or ''
                sol_name = pb['solution_name']
                # Resolve content item to get accurate page filename (includes uniqueness hash).
                pb_lookup_key = (pb.get('solution_folder') or '', pb.get('playbook_file') or '')
                ci = playbook_lookup.get(pb_lookup_key)
                # Some standalone playbook templates leave the ARM displayName as the literal
                # placeholder `<PlaybookName>` (or `PlaybookName`). When that happens fall
                # back to the resolved content_name from content_items.csv (which the mapper
                # derives from the file path) so the cell isn't blank or stripped as HTML.
                pb_name = pb_name_raw
                if pb_name in ('', '<PlaybookName>', 'PlaybookName') and ci:
                    pb_name = ci.get('content_name', '') or pb_name_raw
                if not pb_name or pb_name in ('<PlaybookName>', 'PlaybookName'):
                    # Last-resort fallback: use the playbook folder name from the file path.
                    pb_file = pb.get('playbook_file') or ''
                    pb_name = pb_file.split('/')[0] if '/' in pb_file else (pb_file or '(unnamed)')
                if ci:
                    pb_filename = get_content_item_filename(
                        ci.get('content_id', '') or '',
                        ci.get('content_name', '') or pb_name,
                        ci.get('solution_name', '') or sol_name,
                        ci.get('content_file', '') or pb.get('playbook_file', ''),
                        ci.get('content_type', 'playbook'),
                    )
                    pb_link = f"[{pb_name}](../content/{pb_filename}.md)"
                else:
                    pb_link = pb_name
                if sol_name and sol_name not in ('Standalone Content', 'GitHub Only'):
                    sol_link = f"[{sol_name}](../solutions/{sanitize_filename(sol_name)}.md)"
                elif sol_name == 'Standalone Content' or (ci and (ci.get('content_source') or '') == 'Standalone'):
                    # Standalone content items (in /Playbooks/ but not in any Solution).
                    # Match the icon/label convention used elsewhere in the docs (no link
                    # — there's no Standalone Content solution page).
                    sol_link = '📄 Standalone'
                elif sol_name == 'GitHub Only' or (ci and (ci.get('content_source') or '') == 'GitHub Only'):
                    sol_link = '🔗 GitHub Only'
                else:
                    sol_link = '-'
                f.write(f"| {pb_link} | {sol_link} | {pb['connection_count']} | {pb['action_count']} |\n")
            f.write("\n")
            
            f.write("---\n\n")
            write_browse_section(f, 'logic-apps-page', "../")
        
        pages_written += 1
    
    print(f"Generated {pages_written} Logic Apps connector pages in {la_dir}")
    return (len(aggregated), pages_written)


def generate_asim_parser_pages(parsers: List[Dict[str, str]], output_dir: Path, 
                               tables_reference: Dict[str, Dict[str, str]] = None,
                               connectors_reference: Dict[str, Dict[str, str]] = None) -> int:
    """Generate individual ASIM parser documentation pages.
    
    Args:
        parsers: List of ASIM parser dictionaries from CSV
        output_dir: Output directory for documentation
        tables_reference: Optional dictionary of table metadata for transformations/ingestion API info
        connectors_reference: Optional dictionary of connector metadata (includes solution_name)
    """
    if not parsers:
        return 0
    
    if tables_reference is None:
        tables_reference = {}
    if connectors_reference is None:
        connectors_reference = {}
    
    # Build reverse mapping: sub-parser equivalent_builtin -> list of union parser names
    sub_to_union: Dict[str, List[str]] = defaultdict(list)
    # Build mapping: parser equivalent_builtin -> product_name
    parser_product_map: Dict[str, str] = {}
    
    for parser in parsers:
        # Build product mapping (using equivalent_builtin as key since that's how sub-parsers are listed)
        equiv = parser.get('equivalent_builtin', '')
        product = parser.get('product_name', '')
        if equiv and product:
            parser_product_map[equiv] = product
            # Also register _Im_ variant for _ASim_ parsers (union sub-parser lists may use _Im_ prefix)
            if equiv.startswith('_ASim_'):
                im_variant = '_Im_' + equiv[6:]
                parser_product_map[im_variant] = product
        
        if parser.get('parser_type') == 'union':
            union_name = parser.get('parser_name', '')
            sub_parsers = parser.get('sub_parsers', '')
            if sub_parsers:
                for sub in sub_parsers.split(';'):
                    sub = sub.strip()
                    if sub:
                        sub_to_union[sub].append(union_name)
    
    # Build mapping: parser equivalent_builtin -> {solutions, connectors} for sub-parser solution display
    parser_solutions_map: Dict[str, Dict[str, str]] = {}
    for parser in parsers:
        equiv = parser.get('equivalent_builtin', '')
        solutions = parser.get('associated_solutions', '')
        associated_connectors = parser.get('associated_connectors', '')
        if equiv and solutions:
            parser_solutions_map[equiv] = {
                'solutions': solutions,
                'connectors': associated_connectors
            }
            # Also register _Im_ variant for _ASim_ parsers
            if equiv.startswith('_ASim_'):
                im_variant = '_Im_' + equiv[6:]
                parser_solutions_map[im_variant] = {
                    'solutions': solutions,
                    'connectors': associated_connectors
                }
    
    for parser in parsers:
        generate_asim_parser_page(parser, output_dir, sub_to_union, parser_product_map, tables_reference, connectors_reference, parser_solutions_map)
    
    return len(parsers)


def generate_statistics_page(
    output_dir: Path,
    solutions: Dict[str, List[Dict[str, str]]],
    connectors_map: Dict[str, Dict[str, any]],
    tables_map: Dict[str, Dict[str, any]],
    content_items_by_solution: Dict[str, List[Dict[str, str]]],
    asim_parsers: List[Dict[str, str]],
    non_asim_parsers: List[Dict[str, str]],
    tables_reference: Dict[str, Dict[str, str]] = None,
    solution_dependencies: Dict[str, List[Dict[str, str]]] = None,
    tables_with_schemas: Set[str] = None,
    table_schemas_by_table: Dict[str, List[Dict[str, str]]] = None,
    playbook_connectors_by_playbook: Dict[Tuple[str, str], List[Dict[str, str]]] = None,
) -> None:
    """
    Generate a unified statistics page that consolidates statistics from all index pages.
    """
    from datetime import datetime
    
    if tables_reference is None:
        tables_reference = {}
    if tables_with_schemas is None:
        tables_with_schemas = set()
    if table_schemas_by_table is None:
        table_schemas_by_table = {}
    if playbook_connectors_by_playbook is None:
        playbook_connectors_by_playbook = {}
    
    stats_path = output_dir / "statistics.md"
    
    with stats_path.open("w", encoding="utf-8") as f:
        f.write("# Microsoft Sentinel Documentation Statistics\n\n")
        f.write("This page provides comprehensive statistics across all Microsoft Sentinel solutions, ")
        f.write("connectors, tables, content items, and parsers.\n\n")
        
        # Navigation
        write_browse_section(f, 'statistics', "")
        f.write("---\n\n")
        
        # Table of Contents
        f.write("## Table of Contents\n\n")
        f.write("- [Terminology](#terminology)\n")
        f.write("- [Solutions](#solutions)\n")
        f.write("- [Connectors](#connectors)\n")
        f.write("- [Tables](#tables)\n")
        f.write("- [Content](#content)\n")
        f.write("- [Parsers](#parsers)\n")
        f.write("- [ASIM Parsers](#asim-parsers)\n")
        f.write("- [ASIM Products](#asim-products)\n")
        f.write("- [Pre-requisites](#pre-requisites)\n")
        f.write("\n")
        
        # ===================== TERMINOLOGY DEFINITIONS =====================
        f.write("## Terminology\n\n")
        f.write("| Term | Description |\n")
        f.write("|:-----|:------------|\n")
        f.write("| **Published** | Available in Microsoft Sentinel Content Hub for installation |\n")
        f.write(f"| **Unpublished** {UNPUBLISHED_ICON} | Present on GitHub but not available in Content Hub |\n")
        f.write(f"| **Active** | Published and not deprecated |\n")
        f.write(f"| **Deprecated** {DEPRECATED_ICON} | Marked as no longer maintained or replaced by newer solution |\n")
        f.write(f"| **Discovered** {DISCOVERED_ICON} | Found in solution folders but not listed in Solution JSON definitions |\n")
        f.write("| **In Solutions** | Listed in the Solution JSON definition file |\n")
        f.write("| **📦 Solution** | Content that is part of a published Content Hub package |\n")
        f.write("| **📄 Standalone** | GitHub content with metadata but not part of a Solution |\n")
        f.write("| **🔗 GitHub Only** | GitHub content without formal metadata |\n")
        f.write("| **Standalone Reference Tables** | Tables in Azure Monitor reference not used by any Sentinel solution |\n")
        f.write("| **Support Tier** | Support level: Microsoft, Partner, or Community |\n")
        f.write("\n")
        
        # ===================== SOLUTIONS STATISTICS =====================
        f.write("## Solutions\n\n")
        
        # Build unpublished solutions set
        unpublished_solutions: Set[str] = set()
        for sol_name, connectors in solutions.items():
            if connectors and connectors[0].get('solution_is_published', 'true') == 'false':
                unpublished_solutions.add(sol_name)
        published_solutions_count = len(solutions) - len(unpublished_solutions)
        
        # Count solutions with connectors
        solutions_with_connectors = 0
        solutions_with_connectors_published = 0
        for sol_name, connectors in solutions.items():
            has_real_connector = any(
                c.get('connector_id', '') and 
                str(c.get('connector_id', '')).strip() and 
                str(c.get('connector_id', '')).strip().lower() != 'nan' and
                c.get('not_in_solution_json', 'false') != 'true'
                for c in connectors
            )
            if has_real_connector:
                solutions_with_connectors += 1
                if sol_name not in unpublished_solutions:
                    solutions_with_connectors_published += 1
        solutions_with_connectors_unpublished = solutions_with_connectors - solutions_with_connectors_published
        
        # Count solutions with content
        solutions_with_content = sum(1 for sol in solutions.keys() if sol in content_items_by_solution)
        solutions_with_content_published = sum(1 for sol in solutions.keys() if sol in content_items_by_solution and sol not in unpublished_solutions)
        solutions_with_content_unpublished = sum(1 for sol in solutions.keys() if sol in content_items_by_solution and sol in unpublished_solutions)
        
        # Count unique connectors and tables
        all_connector_ids = set()
        all_discovered_connector_ids = set()
        all_tables = set()
        for connectors in solutions.values():
            for conn in connectors:
                connector_id = conn.get('connector_id', '')
                if connector_id:
                    not_in_json = conn.get('not_in_solution_json', 'false')
                    if not_in_json == 'true':
                        all_discovered_connector_ids.add(connector_id)
                    else:
                        all_connector_ids.add(connector_id)
                table = conn.get('Table', '')
                if table:
                    all_tables.add(table)
        
        # Count by support tier
        support_tier_counts: Dict[str, int] = defaultdict(int)
        with_connectors_by_tier: Dict[str, int] = defaultdict(int)
        with_content_by_tier: Dict[str, int] = defaultdict(int)
        
        for sol_name, connectors in solutions.items():
            tier = connectors[0].get('solution_support_tier', '') if connectors else ''
            tier = tier if tier else 'Unknown'
            support_tier_counts[tier] += 1
            
            has_real_connector = any(
                c.get('connector_id', '') and 
                str(c.get('connector_id', '')).strip() and 
                str(c.get('connector_id', '')).strip().lower() != 'nan' and
                c.get('not_in_solution_json', 'false') != 'true'
                for c in connectors
            )
            if has_real_connector:
                with_connectors_by_tier[tier] += 1
            
            if sol_name in content_items_by_solution:
                with_content_by_tier[tier] += 1
        
        # Count by tier and published status
        tier_published: Dict[str, int] = defaultdict(int)
        tier_unpublished: Dict[str, int] = defaultdict(int)
        for sol_name, connectors in solutions.items():
            tier = connectors[0].get('solution_support_tier', '') if connectors else ''
            tier = tier if tier else 'Unknown'
            if sol_name in unpublished_solutions:
                tier_unpublished[tier] += 1
            else:
                tier_published[tier] += 1
        
        # Solutions Availability Table
        f.write("### Availability\n\n")
        f.write(f"| Metric | Total | Published | Unpublished {UNPUBLISHED_ICON} |\n")
        f.write("|:-------|------:|----------:|------------:|\n")
        f.write(f"| Solutions | **{len(solutions)}** | {published_solutions_count} | {len(unpublished_solutions)} |\n")
        f.write(f"| With Connectors | **{solutions_with_connectors}** | {solutions_with_connectors_published} | {solutions_with_connectors_unpublished} |\n")
        f.write(f"| With Content | **{solutions_with_content}** | {solutions_with_content_published} | {solutions_with_content_unpublished} |\n")
        f.write("\n")
        
        # Solutions Support Ownership Table
        f.write("### Support Ownership\n\n")
        f.write(f"| Support Tier | Total | Published | Unpublished {UNPUBLISHED_ICON} |\n")
        f.write("|:-------------|------:|----------:|------------:|\n")
        for tier in ['Microsoft', 'Partner', 'Community']:
            total = support_tier_counts.get(tier, 0)
            pub = tier_published.get(tier, 0)
            unpub = tier_unpublished.get(tier, 0)
            f.write(f"| {tier} | **{total}** | {pub} | {unpub} |\n")
        if support_tier_counts.get('Unknown', 0) > 0:
            f.write(f"| Unknown | **{support_tier_counts.get('Unknown', 0)}** | {tier_published.get('Unknown', 0)} | {tier_unpublished.get('Unknown', 0)} |\n")
        f.write(f"| **Total** | **{len(solutions)}** | **{published_solutions_count}** | **{len(unpublished_solutions)}** |\n")
        f.write("\n")
        
        # Solutions Other Metrics Table
        f.write("### Other Metrics\n\n")
        f.write("| Metric | Count |\n")
        f.write("|:-------|------:|\n")
        f.write(f"| Unique Connectors | {len(all_connector_ids)} |\n")
        f.write(f"| Tables Used | {len(all_tables)} |\n")
        f.write("\n")
        
        # ===================== CONNECTORS STATISTICS =====================
        f.write("## Connectors\n\n")

        f.write(
            "> **Note:** The connector count Microsoft reports publicly is the number of "
            "**active connectors published in solutions**, plus 41 connectors (at the time of writing) "
            "that are not managed through this GitHub repository — including Logic App connectors and "
            "Sentinel data lake-only connectors.\n\n"
        )

        # Separate deprecated and active connectors
        deprecated_connectors = {}
        active_connectors = {}
        for connector_id, info in connectors_map.items():
            if info.get('is_deprecated', 'false') == 'true':
                deprecated_connectors[connector_id] = info
            else:
                active_connectors[connector_id] = info
        
        # Track unpublished connectors
        unpublished_connectors_set: Set[str] = {
            cid for cid, info in connectors_map.items() 
            if info.get('is_published', 'true') == 'false'
        }
        
        # Track discovered connectors
        discovered_connectors: Set[str] = {
            cid for cid, info in connectors_map.items() 
            if info.get('not_in_solution_json', 'false') == 'true'
        }
        
        # Connectors that are active AND unpublished
        unpub_active = set(cid for cid in unpublished_connectors_set if cid in active_connectors)
        
        # Total counts
        total_deprecated = len(deprecated_connectors)
        total_unpublished = len(unpub_active)
        total_active = len(active_connectors) - len(unpub_active)
        
        # In-solution vs discovered counts
        in_solution_count = len(connectors_map) - len(discovered_connectors)
        active_in_solution = len(active_connectors) - len([cid for cid in discovered_connectors if cid in active_connectors])
        deprecated_in_solution = len(deprecated_connectors) - len([cid for cid in discovered_connectors if cid in deprecated_connectors])
        unpub_in_solution = len([cid for cid in unpub_active if cid not in discovered_connectors])
        
        discovered_active = len([cid for cid in discovered_connectors if cid in active_connectors])
        discovered_deprecated = len([cid for cid in discovered_connectors if cid in deprecated_connectors])
        discovered_unpub = len([cid for cid in discovered_connectors if cid in unpub_active])
        
        # Count by support tier
        tier_counts: Dict[str, int] = defaultdict(int)
        tier_in_solution: Dict[str, int] = defaultdict(int)
        tier_discovered: Dict[str, int] = defaultdict(int)
        for cid, info in connectors_map.items():
            tier = info.get('support_tier', '') or 'Unknown'
            tier_counts[tier] += 1
            if cid in discovered_connectors:
                tier_discovered[tier] += 1
            else:
                tier_in_solution[tier] += 1
        
        # Count by support tier and availability status
        tier_active: Dict[str, int] = defaultdict(int)
        tier_deprecated: Dict[str, int] = defaultdict(int)
        tier_unpublished: Dict[str, int] = defaultdict(int)
        for cid, info in connectors_map.items():
            tier = info.get('support_tier', '') or 'Unknown'
            if cid in deprecated_connectors:
                tier_deprecated[tier] += 1
            elif cid in unpub_active:
                tier_unpublished[tier] += 1
            else:
                tier_active[tier] += 1
        
        # Connectors Availability Table
        f.write("### Availability\n\n")
        f.write(f"| Metric | Total | Active | Deprecated {DEPRECATED_ICON} | Unpublished {UNPUBLISHED_ICON} |\n")
        f.write("|:-------|------:|-------:|-----------:|------------:|\n")
        f.write(f"| In Solutions | **{in_solution_count}** | {active_in_solution - unpub_in_solution} | {deprecated_in_solution} | {unpub_in_solution} |\n")
        if discovered_connectors:
            f.write(f"| Discovered {DISCOVERED_ICON} | **{len(discovered_connectors)}** | {discovered_active - discovered_unpub} | {discovered_deprecated} | {discovered_unpub} |\n")
            f.write(f"| **Total** | **{len(connectors_map)}** | **{total_active}** | **{total_deprecated}** | **{total_unpublished}** |\n")
        f.write("\n")
        
        # Connectors Support Ownership Table
        f.write("### Support Ownership\n\n")
        f.write(f"| Support Tier | Total | Active | Deprecated {DEPRECATED_ICON} | Unpublished {UNPUBLISHED_ICON} |\n")
        f.write("|:-------------|------:|-------:|-----------:|------------:|\n")
        for tier in ['Microsoft', 'Partner', 'Community']:
            total = tier_counts.get(tier, 0)
            active = tier_active.get(tier, 0)
            depr = tier_deprecated.get(tier, 0)
            unpub = tier_unpublished.get(tier, 0)
            f.write(f"| {tier} | **{total}** | {active} | {depr} | {unpub} |\n")
        if tier_counts.get('Unknown', 0) > 0:
            f.write(f"| Unknown | **{tier_counts.get('Unknown', 0)}** | {tier_active.get('Unknown', 0)} | {tier_deprecated.get('Unknown', 0)} | {tier_unpublished.get('Unknown', 0)} |\n")
        f.write(f"| **Total** | **{len(connectors_map)}** | **{total_active}** | **{total_deprecated}** | **{total_unpublished}** |\n")
        f.write("\n")
        
        # Collection Methods table
        collection_method_stats: Dict[str, Dict[str, int]] = defaultdict(lambda: {'total': 0, 'active': 0, 'deprecated': 0, 'unpublished': 0})
        for connector_id, info in connectors_map.items():
            method = info.get('collection_method', '') or 'Unknown'
            collection_method_stats[method]['total'] += 1
            if connector_id in deprecated_connectors:
                collection_method_stats[method]['deprecated'] += 1
            elif connector_id in unpub_active:
                collection_method_stats[method]['unpublished'] += 1
            else:
                collection_method_stats[method]['active'] += 1
        
        if collection_method_stats:
            f.write("### Collection Methods\n\n")
            f.write(f"| Collection Method | Total | Active | Deprecated {DEPRECATED_ICON} | Unpublished {UNPUBLISHED_ICON} |\n")
            f.write("|:-----------------|------:|-------:|-----------:|------------:|\n")
            
            sorted_methods = sorted(collection_method_stats.items(), key=lambda x: x[1]['total'], reverse=True)
            
            for method, stats in sorted_methods:
                method_link = get_collection_method_link(method, "")
                f.write(f"| {method_link} | **{stats['total']}** | {stats['active']} | {stats['deprecated']} | {stats['unpublished']} |\n")
            
            total_all = sum(s['total'] for s in collection_method_stats.values())
            total_active_cm = sum(s['active'] for s in collection_method_stats.values())
            total_deprecated_cm = sum(s['deprecated'] for s in collection_method_stats.values())
            total_unpub_cm = sum(s['unpublished'] for s in collection_method_stats.values())
            f.write(f"| **Total** | **{total_all}** | **{total_active_cm}** | **{total_deprecated_cm}** | **{total_unpub_cm}** |\n")
            f.write("\n")
        
        # Collection Methods by Support Tier table
        # Build a 2D dict: method -> tier -> {active, deprecated, unpublished, total}
        method_tier_stats: Dict[str, Dict[str, Dict[str, int]]] = defaultdict(
            lambda: defaultdict(lambda: {'active': 0, 'deprecated': 0, 'unpublished': 0, 'total': 0})
        )
        
        for connector_id, info in connectors_map.items():
            method = info.get('collection_method', '') or 'Unknown'
            tier = info.get('support_tier', '') or 'Unknown'
            method_tier_stats[method][tier]['total'] += 1
            if connector_id in deprecated_connectors:
                method_tier_stats[method][tier]['deprecated'] += 1
            elif connector_id in unpub_active:
                method_tier_stats[method][tier]['unpublished'] += 1
            else:
                method_tier_stats[method][tier]['active'] += 1
        
        if method_tier_stats:
            f.write("### Collection Methods by Support Tier\n\n")
            f.write("Each cell shows: Active / Deprecated / Unpublished / **Total**\n\n")
            
            # Define tier order
            tier_order = ['Microsoft', 'Partner', 'Community']
            # Add Unknown if present
            all_tiers = set()
            for method_tiers in method_tier_stats.values():
                all_tiers.update(method_tiers.keys())
            if 'Unknown' in all_tiers:
                tier_order.append('Unknown')
            
            # Header
            f.write("| Collection Method |")
            for tier in tier_order:
                f.write(f" {tier} |")
            f.write("\n")
            
            # Alignment row
            f.write("|:-----------------|")
            for _ in tier_order:
                f.write(":---------:|")
            f.write("\n")
            
            # Data rows - sort by total across all tiers
            sorted_methods = sorted(
                method_tier_stats.items(),
                key=lambda x: sum(t['total'] for t in x[1].values()),
                reverse=True
            )
            
            # Calculate tier totals
            tier_totals: Dict[str, Dict[str, int]] = defaultdict(lambda: {'active': 0, 'deprecated': 0, 'unpublished': 0, 'total': 0})
            
            for method, tiers in sorted_methods:
                method_link = get_collection_method_link(method, "")
                f.write(f"| {method_link} |")
                for tier in tier_order:
                    stats = tiers.get(tier, {'active': 0, 'deprecated': 0, 'unpublished': 0, 'total': 0})
                    tier_totals[tier]['active'] += stats['active']
                    tier_totals[tier]['deprecated'] += stats['deprecated']
                    tier_totals[tier]['unpublished'] += stats['unpublished']
                    tier_totals[tier]['total'] += stats['total']
                    if stats['total'] > 0:
                        f.write(f" {stats['active']} / {stats['deprecated']} / {stats['unpublished']} / **{stats['total']}** |")
                    else:
                        f.write(" - |")
                f.write("\n")
            
            # Total row
            f.write("| **Total** |")
            for tier in tier_order:
                stats = tier_totals[tier]
                f.write(f" {stats['active']} / {stats['deprecated']} / {stats['unpublished']} / **{stats['total']}** |")
            f.write("\n")
            f.write("\n")
        
        # ===================== CCF CAPABILITIES STATISTICS =====================
        # Gather CCF/CCF Push/CCF (Legacy) connectors and their capabilities
        ccf_connectors = {
            cid: info for cid, info in connectors_map.items()
            if info.get('collection_method', '') in ('CCF', 'CCF Push', 'CCF (Legacy)')
        }
        
        if ccf_connectors:
            ccf_active = {cid for cid in ccf_connectors if cid not in deprecated_connectors and cid not in unpub_active}
            ccf_deprecated_set = {cid for cid in ccf_connectors if cid in deprecated_connectors}
            ccf_unpub = {cid for cid in ccf_connectors if cid in unpub_active}
            ccf_with_config = {cid for cid, info in ccf_connectors.items() if info.get('ccf_config_file', '')}
            ccf_with_caps = {cid for cid, info in ccf_connectors.items() if info.get('ccf_capabilities', '')}
            
            # Count by CCF variant
            ccf_poll_count = sum(1 for info in ccf_connectors.values() if info.get('collection_method') == 'CCF')
            ccf_push_count = sum(1 for info in ccf_connectors.values() if info.get('collection_method') == 'CCF Push')
            ccf_legacy_count = sum(1 for info in ccf_connectors.values() if info.get('collection_method') == 'CCF (Legacy)')
            
            f.write("### CCF Capabilities\n\n")
            
            # Overview table
            f.write("| Metric | Count |\n")
            f.write("|:-------|------:|\n")
            f.write(f"| CCF Connectors (polling) | {ccf_poll_count} |\n")
            f.write(f"| CCF Push Connectors | {ccf_push_count} |\n")
            f.write(f"| CCF Legacy Connectors | {ccf_legacy_count} |\n")
            f.write(f"| **Total CCF** | **{len(ccf_connectors)}** |\n")
            f.write(f"| With config file | {len(ccf_with_config)} |\n")
            f.write(f"| With capabilities detected | {len(ccf_with_caps)} |\n")
            f.write("\n")
            
            # Parse all capabilities and categorize them
            # Categories: Kind (connector kind), Auth (authentication type), Features (paging, POST, etc.)
            kind_counts: Dict[str, int] = defaultdict(int)
            auth_counts: Dict[str, int] = defaultdict(int)
            feature_counts: Dict[str, int] = defaultdict(int)
            
            KNOWN_AUTH_TYPES = {'APIKey', 'OAuth2', 'Basic', 'JwtToken', 'ServicePrincipal', 'Session'}
            KNOWN_FEATURES = {'Paging', 'POST', 'MvExpand', 'Nested'}
            
            for cid, info in ccf_connectors.items():
                caps_str = info.get('ccf_capabilities', '')
                if not caps_str:
                    continue
                for cap in caps_str.split(';'):
                    cap = cap.strip()
                    if not cap:
                        continue
                    if cap in KNOWN_AUTH_TYPES:
                        auth_counts[cap] += 1
                    elif cap in KNOWN_FEATURES:
                        feature_counts[cap] += 1
                    else:
                        kind_counts[cap] += 1
            
            # Connector Kind table
            if kind_counts:
                # RestApiPoller is implicit/default and not listed, so all listed kinds are non-default
                f.write("**Connector Kind** (non-default kinds; REST Pull API polling is the default):\n\n")
                f.write("| Kind | Count |\n")
                f.write("|:-----|------:|\n")
                rest_api_count = len(ccf_with_caps) - sum(kind_counts.values())
                if rest_api_count > 0:
                    f.write(f"| REST Pull API Polling *(default)* | {rest_api_count} |\n")
                for kind, count in sorted(kind_counts.items(), key=lambda x: x[1], reverse=True):
                    f.write(f"| {kind} | {count} |\n")
                f.write("\n")
            
            # Authentication table
            if auth_counts:
                f.write("**Authentication Methods:**\n\n")
                f.write("| Auth Type | Count |\n")
                f.write("|:----------|------:|\n")
                for auth, count in sorted(auth_counts.items(), key=lambda x: x[1], reverse=True):
                    f.write(f"| {auth} | {count} |\n")
                no_auth = len(ccf_with_caps) - sum(auth_counts.values())
                if no_auth > 0:
                    f.write(f"| *(none detected)* | {no_auth} |\n")
                f.write("\n")
            
            # Features table
            if feature_counts:
                f.write("**Request Features:**\n\n")
                f.write("| Feature | Count |\n")
                f.write("|:--------|------:|\n")
                for feat, count in sorted(feature_counts.items(), key=lambda x: x[1], reverse=True):
                    f.write(f"| {feat} | {count} |\n")
                f.write("\n")
        
        # ===================== INGESTION API STATISTICS =====================
        # Build ingestion API stats for connectors that have API information
        ingestion_api_stats: Dict[str, Dict[str, int]] = defaultdict(lambda: {'total': 0, 'active': 0, 'deprecated': 0, 'unpublished': 0})
        for connector_id, info in connectors_map.items():
            api = info.get('ingestion_api', '')
            if not api:
                continue
            ingestion_api_stats[api]['total'] += 1
            if connector_id in deprecated_connectors:
                ingestion_api_stats[api]['deprecated'] += 1
            elif connector_id in unpub_active:
                ingestion_api_stats[api]['unpublished'] += 1
            else:
                ingestion_api_stats[api]['active'] += 1
        
        if ingestion_api_stats:
            f.write("### Ingestion API\n\n")
            f.write("API-based connectors use one of two APIs to send data to the workspace:\n\n")
            f.write(f"| Ingestion API | Total | Active | Deprecated {DEPRECATED_ICON} | Unpublished {UNPUBLISHED_ICON} |\n")
            f.write("|:-------------|------:|-------:|-----------:|------------:|\n")
            
            api_order = ['Log Ingestion API', 'HTTP Data Collector API', 'Undetermined']
            for api in api_order:
                if api in ingestion_api_stats:
                    stats = ingestion_api_stats[api]
                    api_link = get_ingestion_api_link(api, "")
                    f.write(f"| {api_link} | **{stats['total']}** | {stats['active']} | {stats['deprecated']} | {stats['unpublished']} |\n")
            
            total_api = sum(s['total'] for s in ingestion_api_stats.values())
            total_api_active = sum(s['active'] for s in ingestion_api_stats.values())
            total_api_deprecated = sum(s['deprecated'] for s in ingestion_api_stats.values())
            total_api_unpub = sum(s['unpublished'] for s in ingestion_api_stats.values())
            f.write(f"| **Total** | **{total_api}** | **{total_api_active}** | **{total_api_deprecated}** | **{total_api_unpub}** |\n")
            f.write("\n")
            
            # Ingestion API by Collection Method cross-table
            api_method_stats: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
            api_methods_set: Set[str] = set()
            for connector_id, info in connectors_map.items():
                api = info.get('ingestion_api', '')
                if not api:
                    continue
                method = info.get('collection_method', '') or 'Unknown'
                api_method_stats[method][api] += 1
                api_methods_set.add(method)
            
            if api_method_stats:
                f.write("**By Collection Method:**\n\n")
                api_columns = [a for a in api_order if a in ingestion_api_stats]
                
                f.write("| Collection Method |")
                for api in api_columns:
                    api_link = get_ingestion_api_link(api, "")
                    f.write(f" {api_link} |")
                f.write(" **Total** |\n")
                
                f.write("|:-----------------|")
                for _ in api_columns:
                    f.write("------:|")
                f.write("------:|\n")
                
                sorted_api_methods = sorted(api_methods_set, key=lambda m: sum(api_method_stats[m].values()), reverse=True)
                api_col_totals: Dict[str, int] = defaultdict(int)
                
                for method in sorted_api_methods:
                    method_link = get_collection_method_link(method, "")
                    f.write(f"| {method_link} |")
                    method_total = 0
                    for api in api_columns:
                        count = api_method_stats[method].get(api, 0)
                        api_col_totals[api] += count
                        method_total += count
                        f.write(f" {count if count > 0 else '-'} |")
                    f.write(f" **{method_total}** |\n")
                
                grand_total = sum(api_col_totals.values())
                f.write("| **Total** |")
                for api in api_columns:
                    f.write(f" **{api_col_totals[api]}** |")
                f.write(f" **{grand_total}** |\n")
                f.write("\n")
        
        # ===================== CLV1 CONNECTOR STATISTICS =====================
        clv1_connectors = {cid: info for cid, info in connectors_map.items() if info.get('is_clv1', '') == 'true'}
        if clv1_connectors:
            clv1_active = sum(1 for cid in clv1_connectors if cid not in deprecated_connectors and cid not in unpub_active)
            clv1_deprecated = sum(1 for cid in clv1_connectors if cid in deprecated_connectors)
            clv1_unpub = sum(1 for cid in clv1_connectors if cid in unpub_active)
            
            f.write(f"### Custom Log V1 (CLv1) {CLV1_ICON}\n\n")
            f.write("Connectors that use at least one Custom Log V1 table (identified by type-suffixed columns or `_CL` suffix with compatible collection method).\n\n")
            f.write(f"| Metric | Count |\n")
            f.write(f"|:-------|------:|\n")
            f.write(f"| CLv1 Connectors | **{len(clv1_connectors)}** |\n")
            f.write(f"| Active | {clv1_active} |\n")
            f.write(f"| Deprecated {DEPRECATED_ICON} | {clv1_deprecated} |\n")
            f.write(f"| Unpublished {UNPUBLISHED_ICON} | {clv1_unpub} |\n")
            f.write("\n")
            
            # CLv1 by collection method
            clv1_method_stats: Dict[str, int] = defaultdict(int)
            for cid, info in clv1_connectors.items():
                method = info.get('collection_method', '') or 'Unknown'
                clv1_method_stats[method] += 1
            
            if clv1_method_stats:
                f.write("**By Collection Method:**\n\n")
                f.write("| Collection Method | CLv1 Connectors |\n")
                f.write("|:-----------------|----------------:|\n")
                for method, count in sorted(clv1_method_stats.items(), key=lambda x: x[1], reverse=True):
                    method_link = get_collection_method_link(method, "")
                    f.write(f"| {method_link} | {count} |\n")
                f.write(f"| **Total** | **{len(clv1_connectors)}** |\n")
                f.write("\n")
            
            # CLv1 by ingestion API
            clv1_api_stats: Dict[str, int] = defaultdict(int)
            clv1_no_api = 0
            for cid, info in clv1_connectors.items():
                api = info.get('ingestion_api', '')
                if api:
                    clv1_api_stats[api] += 1
                else:
                    clv1_no_api += 1
            
            if clv1_api_stats:
                f.write("**By Ingestion API:**\n\n")
                f.write("| Ingestion API | CLv1 Connectors |\n")
                f.write("|:-------------|----------------:|\n")
                api_order = ['Log Ingestion API', 'HTTP Data Collector API', 'Undetermined']
                for api in api_order:
                    if api in clv1_api_stats:
                        api_link = get_ingestion_api_link(api, "")
                        f.write(f"| {api_link} | {clv1_api_stats[api]} |\n")
                if clv1_no_api > 0:
                    f.write(f"| *(no API)* | {clv1_no_api} |\n")
                f.write(f"| **Total** | **{len(clv1_connectors)}** |\n")
                f.write("\n")
        
        # ===================== TABLES STATISTICS =====================
        f.write("## Tables\n\n")
        
        # Doc sub-source priority order for primary attribution within Docs
        # Each tuple: (csv_column, display_label, doc_url)
        doc_source_priority = [
            ('source_azure_monitor', 'Azure Monitor Tables Reference', 'https://learn.microsoft.com/azure/azure-monitor/reference/tables/tables-resourcetype'),
            ('source_defender_xdr', 'Defender XDR Advanced Hunting Schema', 'https://learn.microsoft.com/defender-xdr/advanced-hunting-schema-tables'),
            ('source_sentinel_tables', 'Sentinel Tables and Connectors Reference', 'https://learn.microsoft.com/azure/sentinel/data-connectors-reference'),
            ('source_feature_support', 'Azure Monitor Logs Table Feature Support', 'https://learn.microsoft.com/azure/azure-monitor/reference/tables-features'),
            ('source_ingestion_api', 'Azure Monitor Logs Ingestion API', 'https://learn.microsoft.com/azure/azure-monitor/reference/tables-features'),
        ]
        
        # Primary discovery source by priority: Connector > Content > Doc sub-sources (by priority) > Schema
        primary_connector = 0
        primary_content = 0
        primary_doc_sources: Dict[str, int] = {label: 0 for _, label, _ in doc_source_priority}
        primary_schema = 0
        primary_none = 0
        for table, info in tables_map.items():
            if info.get('connectors'):
                primary_connector += 1
            elif info.get('content_types'):
                primary_content += 1
            else:
                ref_data = tables_reference.get(table, {})
                doc_attributed = False
                for col, label, _ in doc_source_priority:
                    if ref_data.get(col, '').lower() == 'yes':
                        primary_doc_sources[label] += 1
                        doc_attributed = True
                        break
                if not doc_attributed:
                    if table in tables_with_schemas:
                        primary_schema += 1
                    else:
                        primary_none += 1
        
        # Total counts per source (regardless of priority - how many tables have each source)
        total_connector = sum(1 for t, info in tables_map.items() if info.get('connectors'))
        total_content = sum(1 for t, info in tables_map.items() if info.get('content_types'))
        total_doc_sources: Dict[str, int] = {}
        for col, label, _ in doc_source_priority:
            total_doc_sources[label] = sum(1 for t in tables_map.keys()
                                           if tables_reference.get(t, {}).get(col, '').lower() == 'yes')
        total_schema = len(tables_with_schemas)
        
        # Schema sub-source counts (from table_schemas.csv source column)
        schema_source_counts: Dict[str, int] = defaultdict(int)
        for table in tables_map.keys():
            if table in table_schemas_by_table:
                sources_for_table = set(row.get('source', '').strip() for row in table_schemas_by_table[table] if row.get('source', '').strip())
                for src in sources_for_table:
                    schema_source_counts[src] += 1
        
        # XDR-only tables (available in Defender XDR but not in Azure Monitor Log Analytics)
        xdr_only_tables = sum(1 for t in tables_map.keys()
                             if tables_reference.get(t, {}).get('source_azure_monitor', '').lower() == 'no'
                             and tables_reference.get(t, {}).get('source_defender_xdr', '').lower() == 'yes')
        
        f.write("### Overview\n\n")
        f.write(f"**{len(tables_map)} tables** documented across all discovery sources. **{total_schema} tables** have schema information.\n\n")
        
        f.write("### Discovery Sources\n\n")
        f.write("Each table is assigned a single discovery source (\"Discovered Via\") by priority: "
                "Connector > Content > Docs > Schema. Within doc sources, priority is: "
                "Azure Monitor > Defender XDR > Sentinel Tables > Feature Support > Ingestion API. "
                "The \"Total\" column shows how many tables have each source regardless of priority, "
                "since a table can appear in multiple sources.\n\n")
        f.write("| Discovery Source | Discovered Via | Total |\n")
        f.write("|:-----------------|---------------:|------:|\n")
        f.write(f"| Connector | {primary_connector} | {total_connector} |\n")
        f.write(f"| Content | {primary_content} | {total_content} |\n")
        for _, label, url in doc_source_priority:
            linked_label = f"[{label}]({url})"
            f.write(f"| {linked_label} | {primary_doc_sources[label]} | {total_doc_sources[label]} |\n")
        f.write(f"| Schema | {primary_schema} | {total_schema} |\n")
        if primary_none > 0:
            f.write(f"| None | {primary_none} | |\n")
        f.write(f"| **Total** | **{len(tables_map)}** | |\n")
        if xdr_only_tables > 0:
            f.write(f"\n*{xdr_only_tables} tables are available in Defender XDR but not in Azure Monitor Log Analytics.*\n")
        f.write("\n")
        
        f.write("### Schema Sources\n\n")
        f.write("Tables with schema information, by schema source. A single table may have schemas from multiple sources.\n\n")
        f.write("| Schema Source | Tables |\n")
        f.write("|:-------------|-------:|\n")
        schema_source_order = ['Azure Monitor docs', 'DCR', 'KQL validation']
        for src in schema_source_order:
            if src in schema_source_counts:
                f.write(f"| {src} | {schema_source_counts[src]} |\n")
        # Any other sources not in the predefined order
        for src in sorted(schema_source_counts.keys()):
            if src not in schema_source_order:
                f.write(f"| {src} | {schema_source_counts[src]} |\n")
        f.write(f"| **Total unique tables with schema** | **{len(tables_with_schemas)}** |\n")
        f.write("\n")
        
        # CLv1 table stats
        clv1_tables = [t for t, info in tables_map.items() if tables_reference.get(t, {}).get('is_clv1', '') == 'true']
        if clv1_tables:
            non_clv1_tables = len(tables_map) - len(clv1_tables)
            f.write(f"### Custom Log V1 (CLv1) {CLV1_ICON}\n\n")
            f.write(f"**{len(clv1_tables)}** of {len(tables_map)} tables are Custom Log V1 tables, "
                    f"identified by type-suffixed columns or `_CL` suffix with compatible collection method.\n\n")
            
            # CLv1 tables by category
            clv1_category_stats: Dict[str, int] = defaultdict(int)
            for t in clv1_tables:
                category = tables_reference.get(t, {}).get('category', '') or 'Uncategorized'
                clv1_category_stats[category] += 1
            
            if clv1_category_stats:
                f.write("**By Table Category:**\n\n")
                f.write("| Category | CLv1 Tables |\n")
                f.write("|:---------|------------:|\n")
                for cat, count in sorted(clv1_category_stats.items(), key=lambda x: x[1], reverse=True):
                    f.write(f"| {cat} | {count} |\n")
                f.write(f"| **Total** | **{len(clv1_tables)}** |\n")
                f.write("\n")
        
        # ===================== CONTENT STATISTICS =====================
        f.write("## Content\n\n")
        
        # Collect all content items and group by type
        content_by_type: Dict[str, List[Dict[str, str]]] = defaultdict(list)
        total_content = 0
        for solution_name, items in content_items_by_solution.items():
            for item in items:
                content_type = item.get('content_type', 'unknown')
                content_by_type[content_type].append(item)
                total_content += 1
        
        # Track unpublished content, source counts, and discovered items
        unpublished_count_by_type: Dict[str, int] = defaultdict(int)
        published_count_by_type: Dict[str, int] = defaultdict(int)
        source_counts: Dict[str, int] = defaultdict(int)
        source_counts_by_type: Dict[str, Dict[str, int]] = defaultdict(lambda: defaultdict(int))
        discovered_count_by_type: Dict[str, int] = defaultdict(int)
        in_solution_count_by_type: Dict[str, int] = defaultdict(int)
        
        for solution_name, items in content_items_by_solution.items():
            for item in items:
                content_type = item.get('content_type', 'unknown')
                content_source = item.get('content_source', 'Solution')
                source_counts[content_source] += 1
                source_counts_by_type[content_type][content_source] += 1
                if content_source == 'Solution':
                    if item.get('not_in_solution_json', 'false') == 'true':
                        discovered_count_by_type[content_type] += 1
                    else:
                        in_solution_count_by_type[content_type] += 1
                    if item.get('is_published', 'true') == 'false':
                        unpublished_count_by_type[content_type] += 1
                    else:
                        published_count_by_type[content_type] += 1
        
        total_unpublished = sum(unpublished_count_by_type.values())
        total_published = sum(published_count_by_type.values())
        total_standalone = source_counts.get('Standalone', 0)
        total_github_only = source_counts.get('GitHub Only', 0)
        total_discovered = sum(discovered_count_by_type.values())
        total_in_solution = sum(in_solution_count_by_type.values())
        
        f.write("### Content Items Summary\n\n")
        f.write("| Metric | Total | 📦 In Solution | 📦 Discovered | 📦 Unpublished | 📄 Standalone | 🔗 GitHub Only |\n")
        f.write("|:-------|------:|---------------:|--------------:|---------------:|--------------:|---------------:|\n")
        f.write(f"| **Content Items** | **{total_content:,}** | {total_in_solution:,} | {total_discovered:,} | {total_unpublished:,} | {total_standalone:,} | {total_github_only:,} |\n")
        f.write("\n")
        
        type_order = ['analytic_rule', 'custom_detection', 'hunting_query', 'playbook', 'workbook', 'defender_workbook', 'parser', 'watchlist', 'summary_rule']
        CONTENT_TYPE_PLURAL_NAMES = {
            'analytic_rule': 'Analytic Rules',
            'custom_detection': 'ISOC Customer Detections',
            'hunting_query': 'Hunting Queries',
            'playbook': 'Playbooks',
            'workbook': 'Workbooks',
            'defender_workbook': 'ISOC Workbooks',
            'parser': 'Parsers',
            'watchlist': 'Watchlists',
            'summary_rule': 'Summary Rules',
        }
        
        f.write("### Content Items by Type\n\n")
        f.write("| Type | Total | 📦 In Solution | 📦 Discovered | 📦 Unpublished | 📄 Standalone | 🔗 GitHub Only |\n")
        f.write("|:-----|------:|---------------:|--------------:|---------------:|--------------:|---------------:|\n")
        
        for content_type in type_order:
            if content_type in content_by_type:
                type_name = CONTENT_TYPE_PLURAL_NAMES.get(content_type, content_type.replace('_', ' ').title())
                total = len(content_by_type[content_type])
                in_sol_count = in_solution_count_by_type.get(content_type, 0)
                disc_count = discovered_count_by_type.get(content_type, 0)
                unpub_count = unpublished_count_by_type.get(content_type, 0)
                standalone_count = source_counts_by_type[content_type].get('Standalone', 0)
                github_only_count = source_counts_by_type[content_type].get('GitHub Only', 0)
                note = "*" if content_type == 'parser' else ""
                f.write(f"| {type_name}{note} | {total:,} | {in_sol_count:,} | {disc_count:,} | {unpub_count:,} | {standalone_count:,} | {github_only_count:,} |\n")
        
        f.write("\n")
        f.write("*\\* Parsers from solution content. See [Parsers](parsers/parsers-index.md) section for all parsers including legacy.*\n\n")
        
        # ----- Logic App connectors used by playbooks -----
        if playbook_connectors_by_playbook:
            total_pb_connector_usages = sum(
                len(rows) for rows in playbook_connectors_by_playbook.values()
            )
            playbooks_using_connectors = len(playbook_connectors_by_playbook)
            unique_managed: Set[str] = set()
            unique_custom: Set[str] = set()
            for rows in playbook_connectors_by_playbook.values():
                for r in rows:
                    api_name = (r.get('api_name', '') or '').lower()
                    if not api_name:
                        continue
                    if r.get('api_kind') == 'managedApi':
                        unique_managed.add(api_name)
                    elif r.get('api_kind') == 'customApi':
                        unique_custom.add(api_name)
            unique_total = len(unique_managed | unique_custom)

            # Built-in actions (Http, Function, Workflow, ApiManagement)
            unique_builtins: Set[str] = set()
            total_builtin_actions = 0
            for rows in playbook_connectors_by_playbook.values():
                for r in rows:
                    if r.get('api_kind') == 'builtin':
                        nm = (r.get('api_name', '') or '').lower()
                        if nm:
                            unique_builtins.add(nm)
                        try:
                            total_builtin_actions += int(r.get('action_count') or 0)
                        except (TypeError, ValueError):
                            pass

            f.write("### Playbook Logic App Connectors\n\n")
            f.write("Connectors and built-in actions referenced by playbooks. Managed/custom rows "
                    "come from `Microsoft.Web/connections` resources; built-in rows come from walking "
                    "`definition.actions` for `Http`, `Function`, `Workflow`, and `ApiManagement` types. "
                    "Multiple connection or action instances of the same type within a playbook are "
                    "aggregated.\n\n")
            f.write("| Metric | Count |\n")
            f.write("|:-------|------:|\n")
            f.write(f"| Playbooks using Logic App connectors / built-ins | {playbooks_using_connectors:,} |\n")
            f.write(f"| Total connector / built-in usages (rows) | {total_pb_connector_usages:,} |\n")
            f.write(f"| Unique managed/custom connector types | {unique_total:,} |\n")
            f.write(f"| &nbsp;&nbsp;Managed (Microsoft-published) | {len(unique_managed):,} |\n")
            f.write(f"| &nbsp;&nbsp;Custom | {len(unique_custom):,} |\n")
            f.write(f"| Unique built-in action types | {len(unique_builtins):,} |\n")
            f.write(f"| Total built-in action invocations | {total_builtin_actions:,} |\n")
            f.write("\n")

            # Top managed connectors by playbook usage
            from collections import Counter
            managed_counter: Counter = Counter()
            custom_counter: Counter = Counter()
            builtin_counter: Counter = Counter()
            builtin_action_counter: Counter = Counter()
            for rows in playbook_connectors_by_playbook.values():
                for r in rows:
                    api_name = r.get('api_name', '') or ''
                    if not api_name:
                        continue
                    kind = r.get('api_kind')
                    if kind == 'managedApi':
                        managed_counter[api_name] += 1
                    elif kind == 'customApi':
                        custom_counter[api_name] += 1
                    elif kind == 'builtin':
                        builtin_counter[api_name] += 1
                        try:
                            builtin_action_counter[api_name] += int(r.get('action_count') or 0)
                        except (TypeError, ValueError):
                            pass

            if managed_counter:
                f.write("**Top managed connectors by playbook usage**\n\n")
                f.write("| Connector | Playbooks |\n")
                f.write("|:----------|----------:|\n")
                for name, count in managed_counter.most_common(15):
                    page_slug = _logic_apps_page_filename(name, 'managedApi')
                    f.write(f"| [`{name}`](logic-apps/{page_slug}.md) | {count} |\n")
                f.write("\n")

            if builtin_counter:
                f.write("**Built-in actions by playbook usage**\n\n")
                f.write("| Action type | Playbooks | Action invocations |\n")
                f.write("|:------------|----------:|-------------------:|\n")
                for name, count in builtin_counter.most_common():
                    invocations = builtin_action_counter.get(name, 0)
                    page_slug = _logic_apps_page_filename(name, 'builtin')
                    f.write(f"| [`{name}`](logic-apps/{page_slug}.md) | {count} | {invocations} |\n")
                f.write("\n")

        # ===================== PARSERS STATISTICS =====================
        f.write("## Parsers\n\n")
        
        legacy_parsers = [p for p in non_asim_parsers if p.get('location') == 'legacy']
        listed_solution_parsers = [p for p in non_asim_parsers if p.get('location') == 'solution' and p.get('discovered', 'false') != 'true']
        discovered_parsers = [p for p in non_asim_parsers if p.get('discovered', 'false') == 'true']
        solutions_with_parsers = set(p.get('solution_name', '') for p in non_asim_parsers if p.get('solution_name'))
        
        f.write("| Category | Count |\n")
        f.write("|:---------|------:|\n")
        f.write(f"| Legacy Parsers | {len(legacy_parsers)} |\n")
        f.write(f"| Solution Parsers (in Solution JSON) | {len(listed_solution_parsers)} |\n")
        if discovered_parsers:
            f.write(f"| Discovered Parsers {DISCOVERED_ICON} | {len(discovered_parsers)} |\n")
        f.write(f"| **Total Parsers** | **{len(non_asim_parsers)}** |\n")
        f.write(f"| Solutions with Parsers | {len(solutions_with_parsers)} |\n")
        f.write("\n")
        
        # ===================== ASIM PARSERS STATISTICS =====================
        f.write("## ASIM Parsers\n\n")
        
        # Group by schema
        by_schema: Dict[str, List[Dict[str, str]]] = defaultdict(list)
        for parser in asim_parsers:
            schema = parser.get('schema', 'Other')
            by_schema[schema].append(parser)
        
        union_count = sum(1 for p in asim_parsers if p.get('parser_type') == 'union')
        source_count = sum(1 for p in asim_parsers if p.get('parser_type') == 'source')
        empty_count = sum(1 for p in asim_parsers if p.get('parser_type') == 'empty')
        source_pair_count = source_count // 2
        union_pair_count = union_count // 2
        
        f.write("| Metric | Count |\n")
        f.write("|:-------|------:|\n")
        f.write(f"| **Schemas** | {len(by_schema)} |\n")
        f.write(f"| **Source Parser Pairs*** | {source_pair_count} |\n")
        f.write(f"| **Union Parser Pairs*** | {union_pair_count} |\n")
        f.write(f"| **Empty Parsers** | {empty_count} |\n")
        f.write("\n")
        f.write("\\* *Each parser pair consists of an ASim filtering parser and a vim parameter-based parser.*\n\n")
        
        # ===================== ASIM PRODUCTS STATISTICS =====================
        f.write("## ASIM Products\n\n")
        
        # Group by product
        by_product: Dict[str, List[Dict[str, str]]] = defaultdict(list)
        for parser in asim_parsers:
            if parser.get('parser_type') != 'source':
                continue
            product = parser.get('product_name', '').strip()
            if product and product.lower() != 'source agnostic':
                by_product[product].append(parser)
        
        total_parsers = sum(len(p) for p in by_product.values())
        total_parser_pairs = total_parsers // 2
        
        all_schemas = set()
        all_tables = set()
        for product, product_parsers in by_product.items():
            for p in product_parsers:
                schema = p.get('schema', '')
                if schema:
                    all_schemas.add(schema)
                parser_tables = p.get('tables', '')
                if parser_tables:
                    for t in parser_tables.split(';'):
                        t = t.strip()
                        if t:
                            all_tables.add(t)
        
        f.write("| Metric | Count |\n")
        f.write("|:-------|------:|\n")
        f.write(f"| **Products** | {len(by_product):,} |\n")
        f.write(f"| **Source Parser Pairs*** | {total_parser_pairs:,} |\n")
        f.write(f"| **Schemas Covered** | {len(all_schemas)} |\n")
        f.write(f"| **Tables Used** | {len(all_tables):,} |\n")
        f.write("\n")
        f.write("\\* *Each parser pair consists of an ASim filtering parser and a vim parameter-based parser.*\n\n")
        
        # ASIM Products per Schema Table
        f.write("### Products per Schema\n\n")
        
        # Count products per schema
        products_per_schema: Dict[str, Set[str]] = defaultdict(set)
        for parser in asim_parsers:
            if parser.get('parser_type') != 'source':
                continue
            product = parser.get('product_name', '').strip()
            if product and product.lower() != 'source agnostic':
                schema = parser.get('schema', 'Other')
                products_per_schema[schema].add(product)
        
        f.write("| Schema | Products |\n")
        f.write("|:-------|--------:|\n")
        
        # Sort schemas by product count descending
        sorted_schemas = sorted(products_per_schema.items(), key=lambda x: len(x[1]), reverse=True)
        for schema, products in sorted_schemas:
            f.write(f"| {schema} | {len(products)} |\n")
        
        f.write(f"| **Total** | **{len(by_product)}** |\n")
        f.write("\n")
        
        # ===================== PRE-REQUISITES STATISTICS =====================
        f.write("## Pre-requisites\n\n")
        
        if solution_dependencies:
            total_dep_records = sum(len(deps) for deps in solution_dependencies.values())
            solutions_with_deps = len(solution_dependencies)
            
            # Count by type
            explicit_records = 0
            asim_records = 0
            explicit_solutions = set()
            asim_solutions = set()
            unique_dep_targets = set()
            unique_dep_targets_explicit = set()
            unique_dep_targets_asim = set()
            asim_schemas_used = set()
            
            for sol_name, deps in solution_dependencies.items():
                for dep in deps:
                    dep_type = dep.get('dependency_type', '')
                    dep_target = dep.get('dependency_solution_name', '')
                    if dep_target:
                        unique_dep_targets.add(dep_target)
                    if dep_type == 'explicit':
                        explicit_records += 1
                        explicit_solutions.add(sol_name)
                        if dep_target:
                            unique_dep_targets_explicit.add(dep_target)
                    elif dep_type == 'ASIM':
                        asim_records += 1
                        asim_solutions.add(sol_name)
                        if dep_target:
                            unique_dep_targets_asim.add(dep_target)
                        schema = dep.get('asim_schema', '')
                        if schema:
                            asim_schemas_used.add(schema)
            
            # Overview table
            f.write("### Overview\n\n")
            f.write("| Metric | Total | Explicit (required) | ASIM (optional) |\n")
            f.write("|:-------|------:|--------------------:|----------------:|\n")
            f.write(f"| Dependency records | **{total_dep_records}** | {explicit_records} | {asim_records} |\n")
            f.write(f"| Solutions with dependencies | **{solutions_with_deps}** | {len(explicit_solutions)} | {len(asim_solutions)} |\n")
            f.write(f"| Unique dependency targets | **{len(unique_dep_targets)}** | {len(unique_dep_targets_explicit)} | {len(unique_dep_targets_asim)} |\n")
            f.write("\n")
            
            # ASIM dependency details
            if asim_schemas_used:
                f.write("### ASIM Pre-requisites by Schema\n\n")
                
                # Count solutions per schema
                schema_to_sources: Dict[str, Set[str]] = defaultdict(set)  # schema -> solutions that USE the parser
                schema_to_targets: Dict[str, Set[str]] = defaultdict(set)  # schema -> solutions that PROVIDE data
                
                for sol_name, deps in solution_dependencies.items():
                    for dep in deps:
                        if dep.get('dependency_type') == 'ASIM':
                            schema = dep.get('asim_schema', '')
                            dep_target = dep.get('dependency_solution_name', '')
                            if schema:
                                schema_to_sources[schema].add(sol_name)
                                if dep_target:
                                    schema_to_targets[schema].add(dep_target)
                
                f.write("| ASIM Schema | Solutions Using | Solutions Providing Data |\n")
                f.write("|:------------|----------------:|------------------------:|\n")
                for schema in sorted(schema_to_sources.keys()):
                    f.write(f"| {schema} | {len(schema_to_sources[schema])} | {len(schema_to_targets[schema])} |\n")
                f.write(f"| **Total unique** | **{len(asim_solutions)}** | **{len(unique_dep_targets_asim)}** |\n")
                f.write("\n")
            
            # Top dependency targets
            target_counts: Dict[str, int] = defaultdict(int)
            for deps in solution_dependencies.values():
                for dep in deps:
                    dep_target = dep.get('dependency_solution_name', '')
                    if dep_target:
                        target_counts[dep_target] += 1
            
            if target_counts:
                f.write("### Most Depended-Upon Solutions\n\n")
                f.write("| Solution | Depended On By |\n")
                f.write("|:---------|---------------:|\n")
                top_targets = sorted(target_counts.items(), key=lambda x: x[1], reverse=True)[:15]
                for target, count in top_targets:
                    target_link = f"[{target}](solutions/{sanitize_filename(target)}.md)"
                    f.write(f"| {target_link} | {count} |\n")
                f.write("\n")
        else:
            f.write("No solution dependency data available.\n\n")
        
        # Footer
        f.write("---\n\n")
        f.write(f"*Generated by Solutions Analyzer - {datetime.now().strftime('%B %Y')}*\n")
    
    print(f"Generated statistics page: {stats_path}")


def generate_docs_readme(
    output_dir: Path,
    solutions_count: int,
    connectors_count: int,
    tables_count: int,
    content_count: int,
    content_items_by_solution: Dict[str, List[Dict[str, str]]],
    solutions: Dict[str, List[Dict[str, str]]] = None,
    tables_in_solutions: int = None,
    asim_source_pairs: int = 0,
    asim_union_pairs: int = 0,
    asim_empty_count: int = 0,
    parser_count: int = 0,
    legacy_parser_count: int = 0,
    solution_parser_count: int = 0,
    discovered_parser_count: int = 0,
    asim_products_count: int = 0,
) -> None:
    """
    Generate the README.md file for the documentation folder with current statistics
    and relative links that work both locally and on GitHub.
    """
    from datetime import datetime
    
    if solutions is None:
        solutions = {}
    
    # Count content items by type (total and unpublished)
    content_by_type: Dict[str, int] = {}
    content_by_type_unpublished: Dict[str, int] = {}
    for sol_name, items in content_items_by_solution.items():
        for item in items:
            content_type = item.get('content_type', 'unknown')
            content_by_type[content_type] = content_by_type.get(content_type, 0) + 1
            # Track unpublished content by type (will be updated after unpublished_solutions_set is built)
    
    # Will recompute unpublished content by type after unpublished_solutions_set is populated
    
    # Format content type counts for display
    content_type_display = {
        'analytic_rule': 'Analytic Rules',
        'custom_detection': 'ISOC Customer Detections',
        'hunting_query': 'Hunting Queries',
        'playbook': 'Playbooks',
        'workbook': 'Workbooks',
        'defender_workbook': 'ISOC Workbooks',
        'parser': 'Parsers',
        'watchlist': 'Watchlists',
        'summary_rule': 'Summary Rules',
    }
    
    # Compute solution and connector statistics
    solutions_with_connectors = 0
    all_connector_ids: Set[str] = set()
    all_discovered_connector_ids: Set[str] = set()
    connectors_map: Dict[str, Dict[str, any]] = {}
    discovered_connectors_map: Dict[str, Dict[str, any]] = {}
    connector_solutions: Dict[str, Set[str]] = defaultdict(set)
    
    # Track unpublished solutions
    unpublished_solutions_set: Set[str] = set()
    
    # Track solutions with connectors (published vs unpublished)
    solutions_with_connectors_published = 0
    solutions_with_connectors_unpublished = 0
    
    for solution_name, connectors in solutions.items():
        has_connectors = False
        is_solution_published = True
        for conn in connectors:
            connector_id = conn.get('connector_id', '')
            if connector_id:
                has_connectors = True
                not_in_json = conn.get('not_in_solution_json', 'false')
                if not_in_json == 'true':
                    all_discovered_connector_ids.add(connector_id)
                    # Also track discovered connectors in a separate map for status tracking
                    if connector_id not in discovered_connectors_map:
                        connector_title = conn.get('connector_title', connector_id)
                        # Compute is_deprecated from CSV or fallback to title check
                        is_deprecated = conn.get('is_deprecated', 'false') == 'true'
                        if not is_deprecated:
                            is_deprecated = '[DEPRECATED]' in connector_title.upper() or connector_title.startswith('[Deprecated]')
                        discovered_connectors_map[connector_id] = {
                            'title': connector_title,
                            'collection_method': conn.get('collection_method', ''),
                            'is_published': conn.get('is_published', 'true'),
                            'is_deprecated': 'true' if is_deprecated else 'false',
                        }
                else:
                    all_connector_ids.add(connector_id)
                
                # Track solutions per connector
                connector_solutions[connector_id].add(solution_name)
                
                if connector_id not in connectors_map:
                    connector_title = conn.get('connector_title', connector_id)
                    # Compute is_deprecated from CSV or fallback to title check
                    is_deprecated = conn.get('is_deprecated', 'false') == 'true'
                    if not is_deprecated:
                        is_deprecated = '[DEPRECATED]' in connector_title.upper() or connector_title.startswith('[Deprecated]')
                    connectors_map[connector_id] = {
                        'title': connector_title,
                        'collection_method': conn.get('collection_method', ''),
                        'is_published': conn.get('is_published', 'true'),
                        'is_deprecated': 'true' if is_deprecated else 'false',
                        'is_clv1': conn.get('is_clv1', ''),
                    }
            
            # Track unpublished solutions
            if conn.get('is_published', 'true') == 'false':
                unpublished_solutions_set.add(solution_name)
                is_solution_published = False
        if has_connectors:
            solutions_with_connectors += 1
            if is_solution_published:
                solutions_with_connectors_published += 1
            else:
                solutions_with_connectors_unpublished += 1
    
    # Count published vs unpublished
    published_solutions_count = len(solutions) - len(unpublished_solutions_set)
    unpublished_connectors_count = sum(1 for info in connectors_map.values() if info.get('is_published', 'true') == 'false')
    
    # Count solutions with content (published vs unpublished)
    solutions_with_content = 0
    solutions_with_content_published = 0
    solutions_with_content_unpublished = 0
    for sol_name, items in content_items_by_solution.items():
        if items:
            solutions_with_content += 1
            if sol_name in unpublished_solutions_set:
                solutions_with_content_unpublished += 1
            else:
                solutions_with_content_published += 1
    
    # Count unpublished content items (content from unpublished solutions)
    unpublished_content_count = sum(
        len(items) for sol_name, items in content_items_by_solution.items()
        if sol_name in unpublished_solutions_set
    )
    
    # Compute unpublished content by type
    for sol_name, items in content_items_by_solution.items():
        if sol_name in unpublished_solutions_set:
            for item in items:
                content_type = item.get('content_type', 'unknown')
                content_by_type_unpublished[content_type] = content_by_type_unpublished.get(content_type, 0) + 1
    
    # Separate deprecated and active connectors (for connectors in solution JSON)
    deprecated_connectors = {}
    active_connectors_map = {}
    for connector_id, info in connectors_map.items():
        if info.get('is_deprecated', 'false') == 'true':
            deprecated_connectors[connector_id] = info
        else:
            active_connectors_map[connector_id] = info
    
    # Compute discovered connectors stats (deprecated, unpublished, active)
    discovered_deprecated_count = 0
    discovered_unpublished_count = 0
    discovered_active_count = 0
    for connector_id, info in discovered_connectors_map.items():
        is_deprecated = info.get('is_deprecated', 'false') == 'true'
        is_published = info.get('is_published', 'true') != 'false'
        
        if is_deprecated:
            discovered_deprecated_count += 1
        elif not is_published:
            discovered_unpublished_count += 1
        else:
            discovered_active_count += 1
    
    # Identify deprecated solutions
    solutions_all_connectors: Dict[str, List[str]] = defaultdict(list)
    for connector_id, solution_names in connector_solutions.items():
        for sol_name in solution_names:
            solutions_all_connectors[sol_name].append(connector_id)
    
    deprecated_solutions: Set[str] = set()
    for sol_name, connector_ids in solutions_all_connectors.items():
        if '[DEPRECATED]' in sol_name.upper() or sol_name.startswith('[Deprecated]'):
            deprecated_solutions.add(sol_name)
        elif all(cid in deprecated_connectors for cid in connector_ids):
            deprecated_solutions.add(sol_name)
    
    # Build collection method stats
    collection_method_stats: Dict[str, Dict[str, any]] = defaultdict(lambda: {
        'total_connectors': 0,
        'active_connectors': 0,
        'deprecated_connectors': 0,
        'unpublished_connectors': 0,
        'total_solutions': set(),
        'active_solutions': set(),
    })
    
    for connector_id, info in connectors_map.items():
        method = info.get('collection_method', 'Unknown') or 'Unknown'
        is_deprecated_connector = connector_id in deprecated_connectors
        is_published = info.get('is_published', 'true') != 'false'
        
        collection_method_stats[method]['total_connectors'] += 1
        
        if is_deprecated_connector:
            collection_method_stats[method]['deprecated_connectors'] += 1
        elif not is_published:
            collection_method_stats[method]['unpublished_connectors'] += 1
        else:
            collection_method_stats[method]['active_connectors'] += 1
        
        for sol_name in connector_solutions[connector_id]:
            collection_method_stats[method]['total_solutions'].add(sol_name)
            if sol_name not in deprecated_solutions:
                collection_method_stats[method]['active_solutions'].add(sol_name)
    
    readme_path = output_dir / "README.md"
    
    with readme_path.open("w", encoding="utf-8") as f:
        f.write("# Microsoft Sentinel Solutions Documentation\n\n")
        f.write("This documentation provides comprehensive information about Microsoft Sentinel Solutions, ")
        f.write("including data connectors, log tables, content items, parsers, and ASIM parsers.\n\n")
        
        # Browse bar
        write_browse_section(f, 'readme', "")
        
        # Quick summary stats
        f.write("## Overview\n\n")
        f.write("| Resource | Count | Details |\n")
        f.write("|:---------|------:|:--------|\n")
        f.write(f"| [Solutions](solutions-index.md) | {solutions_count} | {solutions_with_connectors} with connectors, {solutions_with_content} with content |\n")
        total_connectors_with_discovered = len(all_connector_ids) + len(all_discovered_connector_ids)
        f.write(f"| [Connectors](connectors-index.md) | {total_connectors_with_discovered} | Data ingestion methods |\n")
        methods_count = len(collection_method_stats)
        f.write(f"| [Methods](methods-index.md) | {methods_count} | Data collection methods |\n")
        f.write(f"| [Tables](tables-index.md) | {tables_count} | Log Analytics tables |\n")
        f.write(f"| [Content](content/content-index.md) | {content_count:,} | Analytics, hunting, playbooks, workbooks |\n")
        if parser_count > 0:
            f.write(f"| [Parsers](parsers/parsers-index.md) | {parser_count} | Non-ASIM KQL functions |\n")
        asim_total = asim_source_pairs + asim_union_pairs
        if asim_total > 0:
            f.write(f"| [ASIM Parsers](asim/asim-index.md) | {asim_total} pairs | Normalized schema parsers |\n")
        if asim_products_count > 0:
            f.write(f"| [ASIM Products](asim/asim-products-index.md) | {asim_products_count} | Products with ASIM support |\n")
        f.write(
            f"| [ASIM Schemas]({_ASIM_BROWSER_PATH}) | - | "
            "Field definitions, entity and logical types, and parser coverage |\n"
        )
        f.write(f"| [Statistics](statistics.md) | - | Comprehensive statistics and metrics |\n")
        f.write(f"| [Interactive Index]({_INTERACTIVE_INDEX_PATH}) | - | Sortable/filterable HTML view |\n")
        f.write("\n")
        
        f.write("On content and parser pages, **Fields Used** lists the input columns referenced per table ")
        f.write("across the artifact's queries. A blank cell means no explicit input could be resolved. ")
        f.write("**Selection Criteria** describes filters separately.\n\n")
        f.write("For Defender custom detections and workbooks, **GitHub** links to the current item. ")
        f.write("Converted items also identify the original artifact under **Source**.\n\n")

        # Footnotes for icons if needed
        if len(unpublished_solutions_set) > 0 or len(deprecated_connectors) > 0:
            f.write("---\n\n")
            f.write("### Notes\n\n")
            if len(unpublished_solutions_set) > 0:
                f.write(f"{UNPUBLISHED_FOOTNOTE}\n\n")
            if len(deprecated_connectors) > 0:
                f.write(f"{DEPRECATED_FOOTNOTE}\n\n")
        
        f.write("## Directory Structure\n\n")
        f.write("```\n")
        f.write("├── solutions-index.md      # Main solutions listing\n")
        f.write("├── connectors-index.md     # Data connectors listing\n")
        f.write("├── tables-index.md         # Log tables listing\n")
        f.write("├── solutions/              # Individual solution pages\n")
        f.write("├── connectors/             # Individual connector pages\n")
        f.write("├── tables/                 # Individual table pages\n")
        f.write("├── content/                # Content item pages\n")
        f.write("│   ├── content-index.md    # Content items listing\n")
        f.write("│   └── *.md                # Individual content pages\n")
        f.write("├── parsers/                # Non-ASIM parser documentation\n")
        f.write("│   ├── parsers-index.md    # Parsers listing\n")
        f.write("│   └── *.md                # Individual parser pages\n")
        f.write("├── asim/                   # ASIM parser documentation\n")
        f.write("│   ├── asim-index.md       # ASIM parsers index by schema\n")
        f.write("│   ├── asim-products-index.md  # ASIM parsers index by product\n")
        f.write("│   └── *.md                # Individual parser pages\n")
        if _INTERACTIVE_INDEX_PATH == "index.html":
            f.write("├── index.html              # Interactive index (sortable/filterable)\n")
            f.write("└── asim-browser.html       # ASIM schema fields and parser coverage\n")
        elif _INTERACTIVE_INDEX_PATH.startswith(('http://', 'https://')):
            f.write("├── index.html              # Interactive index (on GitHub Pages)\n")
            f.write("└── asim-browser.html       # ASIM schemas (on GitHub Pages)\n")
        else:
            f.write("├── ../index.html           # Interactive index (at site root)\n")
            f.write("└── ../asim-browser.html    # ASIM schemas (at site root)\n")
        f.write("```\n\n")
        
        f.write("## Source\n\n")
        f.write("This documentation is generated from the [Azure-Sentinel](https://github.com/Azure/Azure-Sentinel) repository ")
        f.write("using the [Solutions Analyzer](https://github.com/Azure/Azure-Sentinel/tree/master/Tools/Solutions%20Analyzer) tool.\n\n")
        
        f.write("### Generating Documentation\n\n")
        f.write("Set `SITE_ROOT` to an external directory for a local preview. Run both commands together: ")
        f.write("the mapper's local field maps are not included in the published CSVs.\n\n")
        f.write("```bash\n")
        f.write("cd \"Tools/Solutions Analyzer\"\n")
        f.write("python map_solutions_connectors_tables.py\n")
        f.write('python generate_connector_docs.py --skip-input-generation --output-dir "$SITE_ROOT" --html-output-dir "$SITE_ROOT"\n')
        f.write("```\n\n")
        
        f.write("---\n\n")
        f.write(f"*Generated by Solutions Analyzer - {datetime.now().strftime('%B %Y')}*\n")
    
    print(f"Generated readme: {readme_path}")


def _infer_artifact_type(relative_md_path: str) -> str:
    """Infer artifact type from a markdown path relative to docs root."""
    rel = PurePosixPath(relative_md_path)
    parts = rel.parts
    if not parts:
        return "unknown"
    if len(parts) == 1:
        name = parts[0]
        if name == "README.md":
            return "docs_root"
        if name.endswith("-index.md"):
            return "index"
        if name == "statistics.md":
            return "statistics"
        return "docs_root"

    first = parts[0]
    if first == "solutions":
        return "solution"
    if first == "connectors":
        return "connector"
    if first == "tables":
        return "table"
    if first == "content":
        return "content"
    if first == "parsers":
        return "parser"
    if first == "asim":
        return "asim_parser"
    if first == "logic-apps":
        return "logic_app"
    if first == "methods":
        return "method"
    if first == "collection-methods":
        return "collection_method"
    return first


def generate_artifact_links_csv(output_dir: Path, csv_path: Path, html_docs_path: str = "") -> int:
    """Generate CSV with markdown and HTML relative links for every markdown artifact page."""
    normalized_docs_prefix = (html_docs_path or "").replace("\\", "/").strip()
    if normalized_docs_prefix and not normalized_docs_prefix.endswith("/"):
        normalized_docs_prefix += "/"
    if normalized_docs_prefix.startswith(("http://", "https://")):
        normalized_docs_prefix = ""

    md_files = sorted(p for p in output_dir.rglob("*.md") if p.is_file())
    csv_path.parent.mkdir(parents=True, exist_ok=True)

    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "artifact_type",
                "artifact_name",
                "markdown_relative_path",
                "html_relative_path",
                "markdown_site_relative_path",
                "html_site_relative_path",
            ],
        )
        writer.writeheader()

        for md_file in md_files:
            md_rel = md_file.relative_to(output_dir).as_posix()
            html_rel = f"{md_rel[:-3]}.html"
            writer.writerow(
                {
                    "artifact_type": _infer_artifact_type(md_rel),
                    "artifact_name": md_file.stem,
                    "markdown_relative_path": md_rel,
                    "html_relative_path": html_rel,
                    "markdown_site_relative_path": f"{normalized_docs_prefix}{md_rel}",
                    "html_site_relative_path": f"{normalized_docs_prefix}{html_rel}",
                }
            )

    print(f"Generated artifact links CSV: {csv_path}")
    return len(md_files)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate Microsoft Learn-style connector documentation from CSV"
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path(__file__).parent / "solutions_connectors_tables_mapping.csv",
        help="Path to input CSV file (default: solutions_connectors_tables_mapping.csv)",
    )
    parser.add_argument(
        "--connectors-csv",
        type=Path,
        default=Path(__file__).parent / "connectors.csv",
        help="Path to connectors CSV file with collection methods (default: connectors.csv)",
    )
    parser.add_argument(
        "--tables-csv",
        type=Path,
        default=Path(__file__).parent / "tables_reference.csv",
        help="Path to tables reference CSV file from Azure Monitor docs (default: tables_reference.csv)",
    )
    parser.add_argument(
        "--tables-overrides-csv",
        type=Path,
        default=Path(__file__).parent / "tables.csv",
        help="Path to tables CSV with solution-specific overrides like internal category (default: tables.csv)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path(__file__).parent / "connector-docs",
        help="Output directory for generated documentation (default: connector-docs/)",
    )
    parser.add_argument(
        "--solutions",
        nargs="*",
        help="Generate docs only for specific solutions (default: all solutions)",
    )
    parser.add_argument(
        "--solutions-dir",
        type=Path,
        default=DEFAULT_SOLUTIONS_DIR,
        help="Path to Solutions directory for reading ReleaseNotes.md and connector README files",
    )
    parser.add_argument(
        "--content-items-csv",
        type=Path,
        default=Path(__file__).parent / "content_items.csv",
        help="Path to content items CSV file (default: content_items.csv)",
    )
    parser.add_argument(
        "--content-tables-csv",
        type=Path,
        default=Path(__file__).parent / "content_tables_mapping.csv",
        help="Path to content-to-tables mapping CSV file (default: content_tables_mapping.csv)",
    )
    parser.add_argument(
        "--playbook-connectors-csv",
        type=Path,
        default=Path(__file__).parent / "playbook_connectors.csv",
        help="Path to playbook (Logic App) connectors CSV file (default: playbook_connectors.csv)",
    )
    parser.add_argument(
        "--solutions-csv",
        type=Path,
        default=Path(__file__).parent / "solutions.csv",
        help="Path to solutions CSV file with logo/description (default: solutions.csv)",
    )
    parser.add_argument(
        "--overrides-csv",
        type=Path,
        default=Path(__file__).parent / "solution_analyzer_overrides.csv",
        help="Path to overrides CSV file for additional_information and other doc-only fields (default: solution_analyzer_overrides.csv)",
    )
    parser.add_argument(
        "--asim-parsers-csv",
        type=Path,
        default=Path(__file__).parent / "asim_parsers.csv",
        help="Path to ASIM parsers CSV file (default: asim_parsers.csv)",
    )
    parser.add_argument(
        "--asim-fields-csv",
        type=Path,
        default=Path(__file__).parent / "asim_fields.csv",
        help="Path to ASIM fields CSV file (default: asim_fields.csv)",
    )
    parser.add_argument(
        "--parsers-csv",
        type=Path,
        default=Path(__file__).parent / "parsers.csv",
        help="Path to non-ASIM parsers CSV file (default: parsers.csv)",
    )
    parser.add_argument(
        "--solution-dependencies-csv",
        type=Path,
        default=Path(__file__).parent / "solution_dependencies.csv",
        help="Path to solution dependencies CSV file (default: solution_dependencies.csv)",
    )
    parser.add_argument(
        "--table-schemas-csv",
        type=Path,
        default=Path(__file__).parent / "table_schemas.csv",
        help="Path to table schemas CSV file with column definitions (default: table_schemas.csv)",
    )
    parser.add_argument(
        "--skip-input-generation",
        action="store_true",
        help="Skip running input CSV generation scripts",
    )
    parser.add_argument(
        "--html-output-dir",
        type=Path,
        default=None,
        help="Output directory for interactive index.html, css/, js/ (default: same as --output-dir)",
    )
    parser.add_argument(
        "--html-docs-path",
        type=str,
        default='',
        help="Relative or absolute URL path from index.html to the docs directory "
             "(e.g. 'Solutions Docs/' when index.html is at repo root). Must end with '/'.",
    )
    parser.add_argument(
        "--html-index-url",
        type=str,
        default='',
        help="Absolute URL for index.html used in static markdown navigation bars "
             "(e.g. 'https://oshezaf.github.io/sentinelninja/index.html'). "
             "Required when docs are viewed on GitHub repo (blob view) but index.html is on GitHub Pages.",
    )
    parser.add_argument(
        "--artifact-links-csv",
        type=Path,
        default=Path(__file__).parent / "artifact_doc_links.csv",
        help="Path for generated CSV containing relative markdown/html links for documentation artifacts "
             "(default: artifact_doc_links.csv in script directory).",
    )
    
    args = parser.parse_args()
    
    # Compute the relative path from docs root to index.html
    global _INTERACTIVE_INDEX_PATH, _ASIM_BROWSER_PATH
    if args.html_index_url:
        # Absolute URL for index.html (used when docs are on GitHub blob view, index on Pages)
        _INTERACTIVE_INDEX_PATH = args.html_index_url
        _ASIM_BROWSER_PATH = f'{args.html_index_url}#asim'
    elif args.html_docs_path and not args.html_docs_path.startswith(('http://', 'https://')):
        # Count directory levels in html_docs_path (e.g., "Solutions Docs/" -> 1 level -> "../")
        levels = len([s for s in args.html_docs_path.replace('\\', '/').split('/') if s])
        _INTERACTIVE_INDEX_PATH = '../' * levels + 'index.html'
        _ASIM_BROWSER_PATH = '../' * levels + 'index.html#asim'
    
    # Run input CSV generation scripts if not skipped
    script_dir = Path(__file__).parent
    if not args.skip_input_generation:
        print("Running input CSV generation scripts...")
        
        # Run compare_connector_catalogs.py
        compare_script = script_dir / "compare_connector_catalogs.py"
        if compare_script.exists():
            print(f"  Running {compare_script.name}...")
            result = subprocess.run(
                [sys.executable, str(compare_script)],
                cwd=str(script_dir),
                capture_output=True,
                text=True
            )
            if result.returncode != 0:
                print(f"    Warning: {compare_script.name} failed: {result.stderr}")
            else:
                print(f"    Done.")
        
        # Run collect_table_info.py (uses local cache by default, no web fetching)
        collect_script = script_dir / "collect_table_info.py"
        if collect_script.exists():
            print(f"  Running {collect_script.name} (using local cache)...")
            result = subprocess.run(
                [sys.executable, str(collect_script)],
                cwd=str(script_dir),
                capture_output=True,
                text=True
            )
            if result.returncode != 0:
                print(f"    Warning: {collect_script.name} failed: {result.stderr}")
            else:
                print(f"    Done.")
    
    if not args.input.exists():
        raise SystemExit(f"Input file not found: {args.input}")
    
    # Load tables reference CSV (Azure Monitor docs) into a dictionary keyed by table name
    tables_reference: Dict[str, Dict[str, str]] = {}
    if args.tables_csv.exists():
        print(f"Reading {args.tables_csv}...")
        with args.tables_csv.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                table_name = row.get('table_name', '')
                if table_name:
                    tables_reference[table_name] = row
        print(f"Loaded {len(tables_reference)} tables from reference CSV")
    else:
        print(f"Warning: Tables reference CSV not found: {args.tables_csv}")
    
    # Load tables overrides CSV (mapper output) to get internal table categories
    if args.tables_overrides_csv.exists():
        print(f"Reading {args.tables_overrides_csv} for overrides...")
        mapper_table_names: Set[str] = set()
        with args.tables_overrides_csv.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                table_name = row.get('table_name', '')
                if table_name:
                    mapper_table_names.add(table_name)
                    # Track internal tables (category="Internal")
                    if row.get('category', '').lower() == 'internal':
                        INTERNAL_TABLES.add(table_name)
                    # Merge overrides into tables_reference (create entry if not exists)
                    if table_name not in tables_reference:
                        tables_reference[table_name] = row
                    else:
                        # Override category if set to Internal
                        if row.get('category', '').lower() == 'internal':
                            tables_reference[table_name]['category'] = 'Internal'
                        # Merge is_clv1 from mapper output
                        if row.get('is_clv1', ''):
                            tables_reference[table_name]['is_clv1'] = row['is_clv1']
        # The mapper's tables.csv is the authoritative real-table list: it emits a
        # row for every genuine table (including reference-only tables like
        # AKSAudit) but excludes parser names mis-listed as tables in
        # tables_reference.csv (e.g. `ImpervaWAFCloud`, `OktaSSO`). Drop any
        # tables_reference entry the mapper did not keep, so those phantoms never
        # get a table page.
        if mapper_table_names:
            _dropped = [t for t in tables_reference if t not in mapper_table_names]
            for _t in _dropped:
                del tables_reference[_t]
            if _dropped:
                print(f"  Excluded {len(_dropped)} non-table entries absent from mapper tables.csv "
                      f"(e.g. parser names): {', '.join(sorted(_dropped)[:12])}")
        print(f"Loaded overrides ({len(INTERNAL_TABLES)} internal tables)")
    else:
        print(f"Warning: Tables overrides CSV not found: {args.tables_overrides_csv}")
    
    # Load documentation overrides (additional_information, etc.)
    if args.overrides_csv.exists():
        print(f"Reading {args.overrides_csv} for documentation overrides...")
        load_doc_overrides(args.overrides_csv)
        # Count loaded overrides
        total_overrides = sum(len(patterns) for patterns in DOC_OVERRIDES.values())
        print(f"Loaded {total_overrides} documentation overrides")
    else:
        print(f"Warning: Overrides CSV not found: {args.overrides_csv}")
    
    # Load solutions CSV for logo, description, author, version info
    solutions_reference: Dict[str, Dict[str, str]] = {}
    # Also build a mapping from publisher_id.offer_id to solution_name for dependency resolution
    dependency_id_to_solution: Dict[str, str] = {}
    if args.solutions_csv.exists():
        print(f"Reading {args.solutions_csv}...")
        with args.solutions_csv.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                solution_name = row.get('solution_name', '')
                if solution_name:
                    solutions_reference[solution_name] = row
                    # Build dependency ID from publisher_id.offer_id
                    publisher_id = row.get('solution_publisher_id', '')
                    offer_id = row.get('solution_offer_id', '')
                    if publisher_id and offer_id:
                        dep_id = f"{publisher_id}.{offer_id}"
                        dependency_id_to_solution[dep_id] = solution_name
        print(f"Loaded {len(solutions_reference)} solutions from solutions CSV")
    else:
        print(f"Warning: Solutions CSV not found: {args.solutions_csv}")
    
    # Load connectors CSV for collection method info
    connectors_reference: Dict[str, Dict[str, str]] = {}
    if args.connectors_csv.exists():
        print(f"Reading {args.connectors_csv}...")
        with args.connectors_csv.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                connector_id = row.get('connector_id', '')
                if connector_id:
                    connectors_reference[connector_id] = row
        print(f"Loaded {len(connectors_reference)} connectors from connectors CSV")
    else:
        print(f"Warning: Connectors CSV not found: {args.connectors_csv}")
    
    # Load solution dependencies CSV
    # Structure: solution_name -> list of dependency dicts
    solution_dependencies: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    if args.solution_dependencies_csv.exists():
        print(f"Reading {args.solution_dependencies_csv}...")
        with args.solution_dependencies_csv.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                sol_name = row.get('solution_name', '')
                if sol_name:
                    solution_dependencies[sol_name].append(row)
        total_deps = sum(len(deps) for deps in solution_dependencies.values())
        print(f"Loaded {total_deps} dependency records for {len(solution_dependencies)} solutions")
    else:
        print(f"Warning: Solution dependencies CSV not found: {args.solution_dependencies_csv}")
    
    # Load content items CSV
    content_items_by_solution: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    if args.content_items_csv.exists():
        print(f"Reading {args.content_items_csv}...")
        for row in read_artifacts(args.content_items_csv):
            solution_name = row.get('solution_name', '')
            content_source = row.get('content_source', 'Solution')
            if solution_name:
                content_items_by_solution[solution_name].append(row)
            elif content_source == 'GitHub Only':
                row['solution_name'] = 'GitHub Only'
                content_items_by_solution['GitHub Only'].append(row)
            elif content_source == 'Standalone':
                # Retain the empty solution name so renderers can detect standalone items.
                content_items_by_solution['Standalone Content'].append(row)
        total_content = sum(len(items) for items in content_items_by_solution.values())
        print(f"Loaded {total_content} content items from {len(content_items_by_solution)} solutions")
    else:
        print(f"Warning: Content items CSV not found: {args.content_items_csv}")
    
    # Load content-to-tables mapping CSV
    content_tables_by_table: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    if args.content_tables_csv.exists():
        print(f"Reading {args.content_tables_csv}...")
        with args.content_tables_csv.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                table_name = row.get('table_name', '')
                if table_name:
                    content_tables_by_table[table_name].append(row)
        total_mappings = sum(len(items) for items in content_tables_by_table.values())
        print(f"Loaded {total_mappings} content-table mappings for {len(content_tables_by_table)} tables")
    else:
        print(f"Warning: Content-tables mapping CSV not found: {args.content_tables_csv}")

    # Load playbook (Logic App) connectors CSV
    # Keyed by (solution_folder, playbook_file) -> list of connector dicts
    playbook_connectors_by_playbook: Dict[Tuple[str, str], List[Dict[str, str]]] = defaultdict(list)
    if args.playbook_connectors_csv.exists():
        print(f"Reading {args.playbook_connectors_csv}...")
        with args.playbook_connectors_csv.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                key = (row.get('solution_folder', ''), row.get('playbook_file', ''))
                playbook_connectors_by_playbook[key].append(row)
        total_pbc = sum(len(v) for v in playbook_connectors_by_playbook.values())
        print(f"Loaded {total_pbc} playbook-connector rows for {len(playbook_connectors_by_playbook)} playbooks")
    else:
        print(f"Warning: Playbook connectors CSV not found: {args.playbook_connectors_csv}")
    
    # Build content_id to tables mapping for solution pages
    # Uses get_content_key() to handle items without content_id (workbooks, playbooks)
    # Maps content_key -> list of (table_name, usage) tuples
    content_tables_mapping: Dict[str, List[Tuple[str, str]]] = defaultdict(list)
    # Map content_key -> table_name -> source_parser (for looking up parser filter_fields)
    content_table_parser_mapping: Dict[str, Dict[str, str]] = defaultdict(dict)
    # Also build solution -> table -> {content_types, table_usage} mapping
    solution_table_content_types: Dict[str, Dict[str, Dict[str, Set[str]]]] = defaultdict(lambda: defaultdict(lambda: {'types': set(), 'usage': set()}))
    if args.content_tables_csv.exists():
        with args.content_tables_csv.open("r", encoding="utf-8") as csvfile:
            reader = csv.DictReader(csvfile)
            for row in reader:
                table_name = row.get('table_name', '')
                content_type = row.get('content_type', '')
                table_usage = row.get('table_usage', 'read')
                source_parser = row.get('source_parser', '')
                solution_name = row.get('solution_name', '')
                content_key = get_content_item_key(row)
                if content_key and table_name:
                    # Check if table already in list (to avoid duplicates)
                    existing_tables = [t for t, u in content_tables_mapping[content_key]]
                    if table_name not in existing_tables:
                        content_tables_mapping[content_key].append((table_name, table_usage))
                    # Track which parser this table came from (if any)
                    if source_parser and table_name not in content_table_parser_mapping[content_key]:
                        content_table_parser_mapping[content_key][table_name] = source_parser
                # Track which content types use each table in each solution
                # Use empty string for standalone content (no solution) so tables still get content_types
                if table_name:
                    solution_table_content_types[solution_name][table_name]['types'].add(content_type)
                    solution_table_content_types[solution_name][table_name]['usage'].add(table_usage)
        
        print(f"Built content-to-tables mapping for {len(content_tables_mapping)} content items")
    
    # Load ASIM parsers CSV
    asim_parsers: List[Dict[str, str]] = []
    if args.asim_parsers_csv.exists():
        print(f"Reading {args.asim_parsers_csv}...")
        asim_parsers = list(read_artifacts(args.asim_parsers_csv))
        print(f"Loaded {len(asim_parsers)} ASIM parsers")
        # Populate global ASIM_PARSER_NAMES set for parser detection
        load_asim_parser_names(args.asim_parsers_csv)
    else:
        print(f"Warning: ASIM parsers CSV not found: {args.asim_parsers_csv}")
    
    # Load non-ASIM parsers CSV
    parsers: List[Dict[str, str]] = []
    if args.parsers_csv.exists():
        print(f"Reading {args.parsers_csv}...")
        parsers = list(read_artifacts(args.parsers_csv))
        print(f"Loaded {len(parsers)} non-ASIM parsers")
    else:
        print(f"Warning: Parsers CSV not found: {args.parsers_csv}")
    
    # Build parser lookup by name+solution for enriching content items
    parsers_by_name_solution: Dict[Tuple[str, str], Dict[str, str]] = {}
    # Build parser_name -> filter_fields mapping (case-insensitive) for content item filter inheritance
    parser_filter_fields: Dict[str, str] = {}
    for p in parsers:
        parser_name = p.get('parser_name', '')
        solution_name = p.get('solution_name', '')
        filter_fields = p.get('filter_fields', '')
        if parser_name:
            parsers_by_name_solution[(parser_name, solution_name)] = p
            # Also index by just name for legacy parsers without solution_name
            if not solution_name:
                parsers_by_name_solution[(parser_name, '')] = p
            # Build filter_fields lookup (case-insensitive, first wins)
            if filter_fields and parser_name.lower() not in parser_filter_fields:
                parser_filter_fields[parser_name.lower()] = filter_fields
    
    # Enrich content items (type=parser) with data from parsers.csv
    enriched_count = 0
    for sol_name, items in content_items_by_solution.items():
        for item in items:
            if item.get('content_type') == 'parser':
                content_name = item.get('content_name', '')
                # Try to find matching parser by name and solution
                parser_data = parsers_by_name_solution.get((content_name, sol_name))
                if not parser_data:
                    # Try without solution name
                    parser_data = parsers_by_name_solution.get((content_name, ''))
                if not parser_data:
                    # Try with common file extensions (parsers.csv often has extensions like .kql, .yaml)
                    for ext in ['.kql', '.yaml', '.txt']:
                        parser_data = parsers_by_name_solution.get((content_name + ext, sol_name))
                        if parser_data:
                            break
                        parser_data = parsers_by_name_solution.get((content_name + ext, ''))
                        if parser_data:
                            break
                if parser_data:
                    # Enrich content item with parser data
                    if not item.get('content_description') and parser_data.get('description'):
                        item['content_description'] = parser_data.get('description', '')
                    # Store parser tables in a special field for later use
                    if parser_data.get('tables'):
                        item['parser_tables'] = parser_data.get('tables', '')
                    enriched_count += 1
    if enriched_count > 0:
        print(f"Enriched {enriched_count} parser content items with parsers.csv data")
    
    # Create output directory
    args.output_dir.mkdir(parents=True, exist_ok=True)
    
    # Copy ASIM images to output directory
    copy_asim_images(args.output_dir)
    
    # Read CSV
    print(f"Reading {args.input}...")
    with args.input.open("r", encoding="utf-8") as csvfile:
        reader = csv.DictReader(csvfile)
        rows = list(reader)
    
    # Enrich rows with collection method and vendor/product from connectors CSV
    for row in rows:
        connector_id = row.get('connector_id', '')
        if connector_id and connector_id in connectors_reference:
            row['collection_method'] = connectors_reference[connector_id].get('collection_method', '')
            row['collection_method_reason'] = connectors_reference[connector_id].get('collection_method_reason', '')
            row['event_vendor'] = connectors_reference[connector_id].get('event_vendor', '')
            row['event_product'] = connectors_reference[connector_id].get('event_product', '')
            row['event_vendor_product_by_table'] = connectors_reference[connector_id].get('event_vendor_product_by_table', '')
            row['filter_fields'] = connectors_reference[connector_id].get('filter_fields', '')
            row['not_in_solution_json'] = connectors_reference[connector_id].get('not_in_solution_json', 'false')
            row['is_deprecated'] = connectors_reference[connector_id].get('is_deprecated', 'false')
            row['deprecation_date'] = connectors_reference[connector_id].get('deprecation_date', '')
            row['dcr_definition_files'] = connectors_reference[connector_id].get('dcr_definition_files', '')
            row['ccf_capabilities'] = connectors_reference[connector_id].get('ccf_capabilities', '')
            row['ccf_config_file'] = connectors_reference[connector_id].get('ccf_config_file', '')
            row['ingestion_api'] = connectors_reference[connector_id].get('ingestion_api', '')
            row['ingestion_api_reason'] = connectors_reference[connector_id].get('ingestion_api_reason', '')
            row['is_clv1'] = connectors_reference[connector_id].get('is_clv1', '')
    
    # Enrich rows with logo/description/author/version/dependencies from solutions CSV
    for row in rows:
        solution_name = row.get('solution_name', '')
        if solution_name and solution_name in solutions_reference:
            sol_info = solutions_reference[solution_name]
            row['solution_logo_url'] = sol_info.get('solution_logo_url', '')
            row['solution_description'] = sol_info.get('solution_description', '')
            row['solution_author_name'] = sol_info.get('solution_author_name', '')
            row['solution_version'] = sol_info.get('solution_version', '')
            row['solution_dependencies'] = sol_info.get('solution_dependencies', '')
            row['solution_is_deprecated'] = sol_info.get('is_deprecated', 'false')
            row['solution_deprecation_date'] = sol_info.get('deprecation_date', '')
            row['solution_is_published'] = sol_info.get('is_published', 'true')
            row['marketplace_url'] = sol_info.get('marketplace_url', '')
            row['mp_display_name'] = sol_info.get('mp_display_name', '')
            row['mp_summary'] = sol_info.get('mp_summary', '')
            row['mp_popularity'] = sol_info.get('mp_popularity', '')
            row['mp_rating_average'] = sol_info.get('mp_rating_average', '')
            row['mp_rating_count'] = sol_info.get('mp_rating_count', '')
            row['mp_last_modified_date'] = sol_info.get('mp_last_modified_date', '')
    
    print(f"Loaded {len(rows)} rows")
    
    # Group by solution
    by_solution: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for row in rows:
        solution_name = row.get('solution_name', 'Unknown')
        by_solution[solution_name].append(row)
    
    # Safety net: seed any solution that exists in solutions.csv but produced no
    # mapping rows so it is never silently dropped from the index. The mapping CSV
    # can lack a solution when all of its connectors had their table tokens filtered
    # out (parser-only, validation, or reported_table_exclusions overrides). Such a
    # solution still has a generated detail page and must remain linked from
    # solutions-index.md. We synthesize a single placeholder row carrying the
    # solution metadata (mirroring the mapper's connector-less placeholder rows).
    seeded_missing_solutions = 0
    for solution_name, sol_info in solutions_reference.items():
        if solution_name in by_solution:
            continue
        placeholder_row: Dict[str, str] = {
            'Table': '',
            'solution_name': solution_name,
            'solution_folder': sol_info.get('solution_folder', ''),
            'solution_github_url': sol_info.get('solution_github_url', ''),
            'solution_publisher_id': sol_info.get('solution_publisher_id', ''),
            'solution_offer_id': sol_info.get('solution_offer_id', ''),
            'solution_first_publish_date': sol_info.get('solution_first_publish_date', ''),
            'solution_last_publish_date': sol_info.get('solution_last_publish_date', ''),
            'solution_version': sol_info.get('solution_version', ''),
            'solution_support_name': sol_info.get('solution_support_name', ''),
            'solution_support_tier': sol_info.get('solution_support_tier', ''),
            'solution_support_link': sol_info.get('solution_support_link', ''),
            'solution_author_name': sol_info.get('solution_author_name', ''),
            'solution_categories': sol_info.get('solution_categories', ''),
            'connector_id': '',
            'connector_publisher': '',
            'connector_title': '',
            'connector_description': '',
            'connector_instruction_steps': '',
            'connector_permissions': '',
            'connector_id_generated': '',
            'connector_files': '',
            'is_unique': '',
            'is_published': sol_info.get('is_published', 'true'),
            'solution_is_published': sol_info.get('is_published', 'true'),
            'not_in_solution_json': 'false',
            'solution_logo_url': sol_info.get('solution_logo_url', ''),
            'solution_description': sol_info.get('solution_description', ''),
            'solution_is_deprecated': sol_info.get('is_deprecated', 'false'),
            'solution_deprecation_date': sol_info.get('deprecation_date', ''),
            'marketplace_url': sol_info.get('marketplace_url', ''),
            'mp_display_name': sol_info.get('mp_display_name', ''),
            'mp_summary': sol_info.get('mp_summary', ''),
            'mp_popularity': sol_info.get('mp_popularity', ''),
            'mp_rating_average': sol_info.get('mp_rating_average', ''),
            'mp_rating_count': sol_info.get('mp_rating_count', ''),
            'mp_last_modified_date': sol_info.get('mp_last_modified_date', ''),
        }
        by_solution[solution_name].append(placeholder_row)
        seeded_missing_solutions += 1
    if seeded_missing_solutions:
        print(f"Seeded {seeded_missing_solutions} solution(s) present in solutions.csv but absent from the mapping CSV")
    
    # Filter solutions if specified
    if args.solutions:
        by_solution = {
            name: connectors
            for name, connectors in by_solution.items()
            if name in args.solutions
        }
        print(f"Filtered to {len(by_solution)} solution(s)")
    
    print(f"Generating documentation for {len(by_solution)} solution(s)...")
    
    # Check if solutions directory exists for additional markdown content
    solutions_dir = args.solutions_dir if args.solutions_dir.exists() else None
    if solutions_dir:
        print(f"Reading additional markdown from: {solutions_dir}")
    else:
        print(f"Warning: Solutions directory not found: {args.solutions_dir} - skipping ReleaseNotes and README enrichment")
    
    # Generate index pages - generate tables_index first to get accurate count
    generate_connectors_index(by_solution, args.output_dir, connectors_reference)
    generate_collection_methods_index(by_solution, args.output_dir, connectors_reference)
    
    # Load table schemas CSV and group by table name (before tables index, for icon display)
    table_schemas_by_table: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    if args.table_schemas_csv.exists():
        with open(args.table_schemas_csv, 'r', encoding='utf-8') as f:
            reader = csv.DictReader(f)
            for row in reader:
                table_name = row.get('table_name', '').strip()
                if table_name:
                    table_schemas_by_table[table_name].append(row)
        print(f"Loaded table schemas: {sum(len(v) for v in table_schemas_by_table.values())} columns across {len(table_schemas_by_table)} tables")
    else:
        print(f"Warning: Table schemas CSV not found: {args.table_schemas_csv}")
    
    tables_with_schemas = set(table_schemas_by_table.keys())
    tables_map = generate_tables_index(by_solution, args.output_dir, tables_reference, solution_table_content_types, tables_with_schemas)
    
    # Count tables that are linked to solutions via connectors (vs all documented tables)
    tables_in_solutions = sum(1 for info in tables_map.values() if info['connectors'])
    
    generate_index_page(by_solution, args.output_dir, content_items_by_solution, 
                       tables_count=len(tables_map), tables_in_solutions=tables_in_solutions,
                       content_tables_mapping=content_tables_mapping)
    generate_content_index(content_items_by_solution, args.output_dir)
    
    # Generate individual connector pages
    generate_connector_pages(by_solution, args.output_dir, tables_reference, solutions_dir, connectors_reference)
    
    # Generate individual solution pages
    for solution_name, connectors in sorted(by_solution.items()):
        solution_content = content_items_by_solution.get(solution_name, [])
        solution_table_types = solution_table_content_types.get(solution_name, {})
        sol_deps = solution_dependencies.get(solution_name, [])
        generate_solution_page(solution_name, connectors, args.output_dir, solutions_dir, solution_content, content_tables_mapping, solution_table_types, dependency_id_to_solution, sol_deps, by_solution, connectors_reference, tables_reference)
    
    # Generate individual table pages with content item references
    # Build parser-to-table mappings for table pages
    parsers_by_table: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for parser in parsers:
        tables_str = parser.get('tables', '')
        if tables_str:
            for t in tables_str.split(','):
                t = t.strip()
                if t:
                    parsers_by_table[t].append(parser)
    
    asim_parsers_by_table: Dict[str, List[Dict[str, str]]] = defaultdict(list)
    for parser in asim_parsers:
        tables_str = parser.get('tables', '')
        if tables_str:
            for t in tables_str.split(','):
                t = t.strip()
                if t:
                    asim_parsers_by_table[t].append(parser)
    
    # Build content_filter_fields_lookup from content_items_by_solution
    # Maps content_id -> content_filter_fields for use in table pages
    # Also inherits filter_fields from source parsers when content items use parser tables
    content_filter_fields_lookup: Dict[str, str] = {}
    for solution_items in content_items_by_solution.values():
        for item in solution_items:
            content_id = item.get('content_id', '')
            content_filter_fields = item.get('content_filter_fields', '')
            
            # Use get_content_key to match the key used in content_table_parser_mapping
            content_key = get_content_item_key(item)
            
            # Merge parser filter_fields for tables that came from parsers
            # (same logic as in generate_content_item_pages)
            table_parser_map = content_table_parser_mapping.get(content_key, {})
            merged_filter_fields = content_filter_fields
            for table_name, source_parser in table_parser_map.items():
                if source_parser:
                    parser_ff = parser_filter_fields.get(source_parser.lower(), '')
                    if parser_ff:
                        # Merge parser filter_fields with content's own filter_fields
                        if merged_filter_fields:
                            merged_filter_fields = merged_filter_fields + " | " + parser_ff
                        else:
                            merged_filter_fields = parser_ff
            
            # Store by both content_id and content_key to handle items without content_id (e.g., workbooks)
            if merged_filter_fields:
                if content_id:
                    content_filter_fields_lookup[content_id] = merged_filter_fields
                # Also store by content_key for items without content_id
                content_filter_fields_lookup[content_key] = merged_filter_fields
    
    # Build content_source_lookup from content_items_by_solution
    # Maps content_key -> content_source for differentiating Standalone vs GitHub Only
    content_source_lookup: Dict[str, str] = {}
    for solution_items in content_items_by_solution.values():
        for item in solution_items:
            content_source = item.get('content_source', 'Solution')
            content_key = get_content_item_key(item)
            if content_key:
                content_source_lookup[content_key] = content_source
    
    generate_table_pages(tables_map, args.output_dir, tables_reference, content_tables_by_table, connectors_reference, parsers_by_table, asim_parsers_by_table, content_filter_fields_lookup, content_source_lookup, table_schemas_by_table)
    
    # Generate individual content item pages (pass solutions_dir for GitHub URL folder detection)
    content_pages_count = generate_content_item_pages(content_items_by_solution, content_tables_mapping, args.output_dir, solutions_dir, tables_reference, content_table_parser_mapping, parser_filter_fields, connectors_reference, playbook_connectors_by_playbook)
    
    # Generate ASIM parser documentation
    asim_source_pairs = 0
    asim_union_pairs = 0
    asim_empty_count = 0
    if asim_parsers:
        print(f"Generating ASIM parser documentation...")
        # Count parser types for readme stats
        asim_source_count = sum(1 for p in asim_parsers if p.get('parser_type') == 'source')
        asim_union_count = sum(1 for p in asim_parsers if p.get('parser_type') == 'union')
        asim_empty_count = sum(1 for p in asim_parsers if p.get('parser_type') == 'empty')
        asim_source_pairs = asim_source_count // 2
        asim_union_pairs = asim_union_count // 2
        
        generate_asim_index(asim_parsers, args.output_dir, connectors_reference)
        asim_products_count = generate_asim_products_index(asim_parsers, args.output_dir)
        asim_parsers_count = generate_asim_parser_pages(asim_parsers, args.output_dir, tables_reference, connectors_reference)
        print(f"  Generated {asim_parsers_count} ASIM parser pages")
    else:
        asim_products_count = 0
    
    # Generate Logic Apps connectors / built-in actions index and per-connector pages
    logic_apps_connector_count = 0
    logic_apps_pages_count = 0
    if playbook_connectors_by_playbook:
        print(f"Generating Logic Apps connector documentation...")
        logic_apps_connector_count, logic_apps_pages_count = generate_logic_apps_index(
            playbook_connectors_by_playbook,
            args.output_dir,
            content_items_by_solution,
        )
        # Persist any newly resolved Microsoft Learn URLs
        try:
            _save_learn_url_cache()
        except Exception as e:
            print(f"  Warning: Could not save Learn URL cache: {e}")
    
    # Generate non-ASIM parser documentation
    parser_pages_count = 0
    legacy_parser_count = 0
    solution_parser_count = 0
    discovered_parser_count = 0
    txt_duplicates_removed = 0
    if parsers:
        print(f"Generating non-ASIM parser documentation...")
        
        # Filter out TXT duplicates first - if both TXT and YAML exist for same parser name in same solution, keep YAML
        yaml_parsers_set: Set[tuple] = set()
        for p in parsers:
            if p.get('file_type', '').lower() == 'yaml':
                yaml_parsers_set.add((p.get('parser_name', ''), p.get('solution_name', '') or p.get('location', '')))
        
        filtered_parsers = []
        for p in parsers:
            parser_name = p.get('parser_name', '')
            location_key = p.get('solution_name', '') or p.get('location', '')
            file_type = p.get('file_type', '').lower()
            
            if file_type == 'txt' and (parser_name, location_key) in yaml_parsers_set:
                txt_duplicates_removed += 1
                continue
            filtered_parsers.append(p)
        
        parsers = filtered_parsers
        
        legacy_parser_count = sum(1 for p in parsers if p.get('location') == 'legacy')
        solution_parser_count = sum(1 for p in parsers if p.get('location') == 'solution')
        discovered_parser_count = sum(1 for p in parsers if p.get('discovered', 'false') == 'true')
        
        parser_count_result, _ = generate_parsers_index(parsers, args.output_dir, solutions_reference)
        parser_pages_count = generate_parser_pages(parsers, args.output_dir, solutions_reference, tables_reference)
        listed_count = solution_parser_count - discovered_parser_count
        if txt_duplicates_removed > 0:
            print(f"  Filtered {txt_duplicates_removed} TXT duplicates (YAML versions exist)")
        print(f"  Generated {parser_pages_count} parser pages ({legacy_parser_count} legacy, {listed_count} solution, {discovered_parser_count} discovered)")
    
    # Count unique connectors and tables
    all_connector_ids = set()
    for connectors in by_solution.values():
        for conn in connectors:
            connector_id = conn.get('connector_id', '')
            if connector_id:
                all_connector_ids.add(connector_id)
    
    # Count table pages created - now counts all tables with pages
    table_pages_count = len(tables_map)
    
    # Build connectors map for statistics page
    connectors_map: Dict[str, Dict[str, any]] = {}
    for solution_name, connectors in by_solution.items():
        for conn in connectors:
            connector_id = conn.get('connector_id', '')
            if not connector_id or connector_id in connectors_map:
                continue
            connectors_map[connector_id] = {
                'title': conn.get('connector_title', connector_id),
                'publisher': conn.get('connector_publisher', 'N/A'),
                'solution_name': solution_name,
                'collection_method': conn.get('collection_method', ''),
                'ingestion_api': conn.get('ingestion_api', ''),
                'is_clv1': conn.get('is_clv1', ''),
                'is_published': conn.get('is_published', 'true'),
                'is_deprecated': conn.get('is_deprecated', 'false'),
                'not_in_solution_json': conn.get('not_in_solution_json', 'false'),
                'support_tier': conn.get('solution_support_tier', ''),
                'dcr_definition_files': conn.get('dcr_definition_files', ''),
                'ccf_capabilities': conn.get('ccf_capabilities', ''),
                'ccf_config_file': conn.get('ccf_config_file', ''),
            }
    
    # Generate the unified statistics page
    generate_statistics_page(
        output_dir=args.output_dir,
        solutions=by_solution,
        connectors_map=connectors_map,
        tables_map=tables_map,
        content_items_by_solution=content_items_by_solution,
        asim_parsers=asim_parsers,
        non_asim_parsers=parsers,
        tables_reference=tables_reference,
        solution_dependencies=solution_dependencies,
        tables_with_schemas=tables_with_schemas,
        table_schemas_by_table=table_schemas_by_table,
        playbook_connectors_by_playbook=playbook_connectors_by_playbook,
    )
    
    # Generate the README.md for the docs folder
    generate_docs_readme(
        output_dir=args.output_dir,
        solutions_count=len(by_solution),
        connectors_count=len(all_connector_ids),
        tables_count=table_pages_count,
        content_count=content_pages_count,
        content_items_by_solution=content_items_by_solution,
        solutions=by_solution,
        tables_in_solutions=tables_in_solutions,
        asim_source_pairs=asim_source_pairs,
        asim_union_pairs=asim_union_pairs,
        asim_empty_count=asim_empty_count,
        parser_count=parser_pages_count,
        legacy_parser_count=legacy_parser_count,
        solution_parser_count=solution_parser_count,
        discovered_parser_count=discovered_parser_count,
        asim_products_count=asim_products_count,
    )

    print(f"\nDocumentation generated successfully in: {args.output_dir}")
    print(f"  - Solutions index: {args.output_dir / 'solutions-index.md'}")
    print(f"  - Connectors index: {args.output_dir / 'connectors-index.md'}")
    print(f"  - Tables index: {args.output_dir / 'tables-index.md'}")
    print(f"  - Content index: {args.output_dir / 'content' / 'content-index.md'}")
    print(f"  - ASIM index: {args.output_dir / 'asim' / 'asim-index.md'}")
    print(f"  - Parsers index: {args.output_dir / 'parsers' / 'parsers-index.md'}")
    print(f"  - Solutions: {args.output_dir / 'solutions'}/ ({len(by_solution)} files)")
    print(f"  - Connectors: {args.output_dir / 'connectors'}/ ({len(all_connector_ids)} files)")
    print(f"  - Tables: {args.output_dir / 'tables'}/ ({table_pages_count} files)")
    print(f"  - Content: {args.output_dir / 'content'}/ ({content_pages_count} files)")
    print(f"  - ASIM Parsers: {args.output_dir / 'asim'}/ ({asim_source_pairs * 2 + asim_union_pairs * 2 + asim_empty_count} files)")
    print(f"  - Parsers: {args.output_dir / 'parsers'}/ ({parser_pages_count} files)")

    # Generate interactive HTML index page
    from generate_interactive_docs import generate_interactive
    generate_interactive(
        mapping_csv=args.input,
        connectors_csv=args.connectors_csv,
        solutions_csv=args.solutions_csv,
        content_items_csv=args.content_items_csv,
        tables_csv=args.tables_csv,
        output_dir=args.output_dir,
        content_tables_csv=args.content_tables_csv,
        tables_overrides_csv=args.tables_overrides_csv,
        table_schemas_csv=args.table_schemas_csv,
        parsers_csv=args.parsers_csv,
        asim_parsers_csv=args.asim_parsers_csv,
        asim_fields_csv=args.asim_fields_csv,
        html_output_dir=args.html_output_dir,
        html_docs_path=args.html_docs_path,
        html_index_url=getattr(args, 'html_index_url', ''),
    )

    generated_artifacts = generate_artifact_links_csv(
        output_dir=args.output_dir,
        csv_path=args.artifact_links_csv,
        html_docs_path=args.html_docs_path,
    )
    print(f"  - Artifact links CSV: {args.artifact_links_csv} ({generated_artifacts} markdown artifacts)")


if __name__ == "__main__":
    main()
