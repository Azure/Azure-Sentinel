#!/usr/bin/env python3
"""
Collect Table Information from Microsoft Documentation

This script collects information about Azure Monitor and Microsoft Sentinel tables
from multiple Microsoft documentation sources and outputs a consolidated CSV.

Sources:
1. Azure Monitor Reference Tables (by category)
   https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables-category

2. Microsoft Defender XDR Advanced Hunting Schema
   https://learn.microsoft.com/en-us/defender-xdr/advanced-hunting-schema-tables

3. Azure Monitor Logs table feature support (consolidated reference)
   https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables-features
   This single page lists every Azure Monitor Logs table with its support for the
   Basic table plan, Auxiliary / Lake table plan, DCR workspace transformations, and
   the Logs Ingestion API. It replaces the retired standalone reference articles
   (tables-feature-support, basic-logs-azure-tables) and the Logs Ingestion API
   supported-tables list that used to live in the logs-ingestion-api-overview article.

Additional potential sources (for future enhancement):
- Azure Resource Graph tables
- Microsoft Sentinel data connectors documentation
- Log Analytics workspace table schemas via API
"""

import argparse
import csv
import re
import os
import sys
import hashlib
import time
import json
from pathlib import Path
from io import StringIO
from typing import Dict, List, Optional, Tuple, Set
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit, urlunsplit

# Try to import requests for web URL support
try:
    import requests
    HAS_REQUESTS = True
except ImportError:
    HAS_REQUESTS = False

# Try to import BeautifulSoup for better HTML parsing
try:
    from bs4 import BeautifulSoup
    HAS_BS4 = True
except ImportError:
    HAS_BS4 = False

# Default documentation URLs (using learn.microsoft.com directly)
AZURE_MONITOR_TABLES_CATEGORY = 'https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables-category'
AZURE_MONITOR_TABLES_CATEGORY_RAW = f'{AZURE_MONITOR_TABLES_CATEGORY}?accept=text/markdown'

DEFENDER_XDR_SCHEMA = 'https://learn.microsoft.com/en-us/defender-xdr/advanced-hunting-schema-tables'
DEFENDER_XDR_SCHEMA_RAW = f'{DEFENDER_XDR_SCHEMA}?accept=text/markdown'

# Consolidated Azure Monitor Logs table feature reference.
# This single page replaced the previously separate reference articles for
# tables-feature-support (ingestion-time / DCR workspace transformations),
# basic-logs-azure-tables (Basic table plan) and the Logs Ingestion API
# supported-tables list that used to live in the logs-ingestion-api-overview
# article. It lists every Azure Monitor Logs table with columns for Basic,
# Auxiliary / Lake, DCR workspace transformation, and Logs Ingestion API support.
TABLES_FEATURES = 'https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables-features'
TABLES_FEATURES_RAW = f'{TABLES_FEATURES}?accept=text/markdown'

# Azure Monitor table reference base URL
AZURE_MONITOR_TABLE_REF_BASE = 'https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables/'

# Sentinel tables and connectors reference (includes lake-only support info)
# Published Markdown includes the matrix without depending on GitHub source access.
SENTINEL_TABLES_CONNECTORS_RAW = 'https://learn.microsoft.com/en-us/azure/sentinel/sentinel-tables-connectors-reference?accept=text/markdown'

# Cache configuration
DEFAULT_CACHE_DIR = Path('.cache')
DEFAULT_CACHE_TTL = 604800  # 1 week in seconds

# Default overrides file
DEFAULT_OVERRIDES_FILE = Path(__file__).parent / 'solution_analyzer_overrides.csv'

# Global cache settings
_cache_enabled = True
_cache_dir = DEFAULT_CACHE_DIR
_cache_ttl = DEFAULT_CACHE_TTL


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
    - Entity: table, connector, or solution (case insensitive)
    - Pattern: regex pattern to match against key (full match, case insensitive)
    - Field: the field to override
    - Value: the new value
    """
    overrides: List[Override] = []
    if not overrides_path.exists():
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
                
                # Skip empty rows
                if not entity or not pattern or not field:
                    continue
                
                overrides.append(Override(entity, pattern, field, value))
    except Exception as e:
        print(f"Warning: Could not load overrides from {overrides_path}: {e}")
    
    return overrides


def apply_overrides_to_tableinfo(
    tables: Dict[str, 'TableInfo'],
    overrides: List[Override],
    verbose: bool = False
) -> int:
    """Apply matching overrides to TableInfo objects.
    
    Args:
        tables: Dictionary of table_name -> TableInfo
        overrides: List of Override objects
        verbose: Print info about applied overrides
    
    Returns:
        Number of tables modified
    """
    modified_count = 0
    
    for table_name, info in tables.items():
        was_modified = False
        for override in overrides:
            if override.entity != 'table':
                continue
            if override.matches(table_name):
                # Apply the override to the TableInfo attribute
                if hasattr(info, override.field):
                    setattr(info, override.field, override.value)
                    was_modified = True
        if was_modified:
            modified_count += 1
    
    return modified_count


@dataclass
class TableInfo:
    """Information about a Log Analytics / Sentinel table."""
    table_name: str
    description: str = ""
    category: str = ""
    solutions: str = ""
    resource_types: str = ""
    table_type: str = ""
    
    # Source tracking
    source_azure_monitor: bool = False
    source_defender_xdr: bool = False
    source_feature_support: bool = False
    source_ingestion_api: bool = False
    source_sentinel_tables: bool = False  # From sentinel-tables-connectors reference
    xdr_only: bool = False  # True if table only exists in Defender XDR (not in Azure Monitor)
    
    # Links
    azure_monitor_doc_link: str = ""
    defender_xdr_doc_link: str = ""
    
    # Feature support attributes
    basic_logs_eligible: str = ""
    auxiliary_table_eligible: str = ""
    supports_transformations: str = ""
    search_job_support: str = ""
    
    # Ingestion API support
    ingestion_api_supported: bool = False
    
    # Sentinel table features (from sentinel-tables-connectors reference)
    lake_only_supported: str = ""  # Supports lake-only ingestion
    
    # Detail page attributes
    retention_default: str = ""
    retention_max: str = ""
    plan: str = ""
    
    # Override target fields
    collection_method: str = ""
    support_tier: str = ""


def get_cache_path(url: str) -> Path:
    """Get the cache file path for a URL."""
    url_hash = hashlib.md5(url.encode()).hexdigest()  # CodeQL [SM02167] MD5 used for cache key generation, not for cryptographic security purposes
    url_parts = url.rstrip('/').split('/')
    readable_name = url_parts[-1] if url_parts else 'unknown'
    readable_name = re.sub(r'[^\w\-.]', '_', readable_name)
    return _cache_dir / f"{readable_name}_{url_hash[:8]}.cache"


def get_cache_metadata_path(cache_path: Path) -> Path:
    """Get the metadata file path for a cache file."""
    return cache_path.with_suffix('.meta')


def is_cache_valid(cache_path: Path) -> bool:
    """Check if a cache file exists and is still valid."""
    if not _cache_enabled:
        return False
    
    if not cache_path.exists():
        return False
    
    meta_path = get_cache_metadata_path(cache_path)
    if not meta_path.exists():
        return False
    
    try:
        with open(meta_path, 'r') as f:
            meta = json.load(f)
        cached_time = meta.get('timestamp', 0)
        if time.time() - cached_time > _cache_ttl:
            return False
        return True
    except (json.JSONDecodeError, KeyError):
        return False


def read_from_cache(cache_path: Path) -> Optional[str]:
    """Read content from cache if valid."""
    if not is_cache_valid(cache_path):
        return None
    
    try:
        with open(cache_path, 'r', encoding='utf-8-sig') as f:
            return f.read()
    except IOError:
        return None


def write_to_cache(cache_path: Path, content: str, url: str) -> None:
    """Write content to cache with metadata."""
    if not _cache_enabled:
        return
    
    try:
        _cache_dir.mkdir(parents=True, exist_ok=True)
        
        with open(cache_path, 'w', encoding='utf-8') as f:
            f.write(content)
        
        meta_path = get_cache_metadata_path(cache_path)
        with open(meta_path, 'w') as f:
            json.dump({
                'url': url,
                'timestamp': time.time(),
                'size': len(content)
            }, f)
    except IOError:
        pass


def clear_cache() -> int:
    """Clear all cached files. Returns the number of files deleted."""
    if not _cache_dir.exists():
        return 0
    
    count = 0
    for cache_file in _cache_dir.glob('*.cache'):
        try:
            cache_file.unlink()
            count += 1
        except IOError:
            pass
    
    for meta_file in _cache_dir.glob('*.meta'):
        try:
            meta_file.unlink()
        except IOError:
            pass
    
    return count


def fetch_content(url: str, verbose: bool = False, headers: Optional[Dict[str, str]] = None) -> str:
    """Fetch content from a URL with caching."""
    if not HAS_REQUESTS:
        raise ImportError("The 'requests' library is required. Install it with: pip install requests")
    
    cache_path = get_cache_path(url)
    cached_content = read_from_cache(cache_path)
    if cached_content is not None:
        if verbose:
            print(f"  [cache hit] {url.split('/')[-1]}")
        return cached_content
    
    if verbose:
        print(f"  [fetching] {url.split('/')[-1]}")
    
    response = requests.get(url, timeout=30, headers=headers)
    response.raise_for_status()
    if 'accept=text/markdown' in url:
        content_type = response.headers.get('Content-Type', '').split(';')[0].strip().lower()
        if content_type != 'text/markdown':
            raise ValueError(f"Expected Markdown from {url}, received {content_type!r}")
    content = response.text
    
    # Remove BOM if present
    if content.startswith('\ufeff'):
        content = content[1:]
    
    write_to_cache(cache_path, content, url)
    return content


def parse_markdown_table(content: str, table_start_pattern: str = None) -> List[List[str]]:
    """Parse a markdown table from content."""
    lines = content.split('\n')
    tables = []
    current_table = []
    in_table = False
    found_start = table_start_pattern is None
    
    for line in lines:
        # Check for table start pattern if specified
        if table_start_pattern and not found_start:
            if table_start_pattern.lower() in line.lower():
                found_start = True
            continue
        
        # Detect table rows
        if re.match(r'^\s*\|.*\|', line):
            # Skip separator rows
            if re.match(r'^\s*\|[-:\s|]+\|', line):
                in_table = True
                continue
            
            if in_table or '|' in line:
                # Parse table row
                parts = [p.strip() for p in line.split('|')]
                # Remove empty first and last elements from split
                if parts and not parts[0]:
                    parts = parts[1:]
                if parts and not parts[-1]:
                    parts = parts[:-1]
                if parts:
                    current_table.append(parts)
                    in_table = True
        elif in_table and current_table:
            # End of table
            tables.append(current_table)
            current_table = []
            in_table = False
            if table_start_pattern:
                break  # Only get first table after pattern
    
    if current_table:
        tables.append(current_table)
    
    return tables[0] if tables else []


def extract_table_links_from_markdown(content: str) -> Dict[str, str]:
    """Extract table names and their documentation links from markdown content."""
    table_links = {}
    
    # Pattern: [TableName](link) or [TableName](/path/to/table)
    pattern = r'\[([A-Za-z0-9_]+)\]\(([^)]+)\)'
    
    for match in re.finditer(pattern, content):
        table_name = match.group(1)
        link = match.group(2)
        
        # Only include if it looks like a table reference
        if table_name and table_name[0].isupper():
            # Normalize link
            if link.startswith('/'):
                link = 'https://learn.microsoft.com' + link
            elif not link.startswith('http'):
                link = AZURE_MONITOR_TABLE_REF_BASE + link
            
            table_links[table_name] = link
    
    return table_links


def normalize_azure_monitor_table_link(link: str) -> Optional[Tuple[str, str]]:
    """Return the table slug and canonical display URL from a Markdown link."""
    target = link.strip()
    target_path = urlsplit(target).path.rstrip('/')
    table_match = re.search(r'(?:^|/)tables/([^/]+?)(?:\.md)?$', target_path)
    if not table_match:
        return None

    resolved = urljoin(AZURE_MONITOR_TABLES_CATEGORY, target)
    parsed = urlsplit(resolved)
    resolved_path = re.sub(r'\.md$', '', parsed.path.rstrip('/'), flags=re.IGNORECASE)
    display_url = urlunsplit((parsed.scheme, parsed.netloc, resolved_path, '', ''))
    return table_match.group(1), display_url


def parse_azure_monitor_tables_category(content: str, verbose: bool = False) -> Dict[str, TableInfo]:
    """Parse the Azure Monitor tables-category page from published Markdown."""
    tables = {}
    
    current_category = ""
    lines = content.split('\n')
    
    for i, line in enumerate(lines):
        # Detect category headers (## or ### in markdown)
        header_match = re.match(r'^#{2,3}\s+(.+)', line)
        if header_match:
            potential_category = header_match.group(1).strip()
            # Skip non-category headers
            if potential_category.lower() not in ['feedback', 'additional resources', 'additional links', 
                                                    'table of contents', 'next steps', 'related content',
                                                    'azure monitor log analytics log tables organized by category']:
                current_category = potential_category
            continue
        
        for match in re.finditer(r'\[([A-Za-z0-9_]+)\]\(([^)]+)\)', line):
            table_name = match.group(1)
            normalized = normalize_azure_monitor_table_link(match.group(2))
            if not normalized:
                continue
            _, doc_link = normalized

            if table_name not in tables:
                tables[table_name] = TableInfo(
                    table_name=table_name,
                    category=current_category,
                    source_azure_monitor=True,
                    azure_monitor_doc_link=doc_link
                )
            elif current_category:
                existing_categories = {
                    category.strip()
                    for category in tables[table_name].category.split(',')
                    if category.strip()
                }
                existing_categories.add(current_category)
                tables[table_name].category = ', '.join(sorted(existing_categories))
    
    if verbose:
        print(f"  Found {len(tables)} tables from Azure Monitor reference")
    
    return tables


def parse_defender_xdr_schema(content: str, verbose: bool = False) -> Dict[str, TableInfo]:
    """Parse the Defender XDR advanced hunting schema page (from raw markdown)."""
    tables = {}
    
    # Find table entries in markdown tables
    # Format: | [TableName](tablename.md) | Description |
    # or: | TableName | Description |
    lines = content.split('\n')
    in_table = False
    
    for line in lines:
        # Detect table header separator
        if re.match(r'^\s*\|[-:\s|]+\|', line):
            in_table = True
            continue
        
        if not in_table or '|' not in line:
            continue
        
        # Try to extract from markdown table row with link
        # Format: | **[TableName](link.md)** | Description |  (bold formatting)
        # or: | [TableName](link.md) | Description |  (no bold)
        # May include (Preview) suffix after the link
        match = re.search(r'\|\s*\*?\*?\[([A-Za-z0-9_]+)\]\(([^)]+)\)\*?\*?\s*(?:\(Preview\))?\s*\|\s*([^|]+)\|', line)
        if match:
            table_name = match.group(1)
            link = match.group(2)
            description = match.group(3).strip()
            
            # Normalize link
            if not link.startswith('http'):
                link = f"https://learn.microsoft.com/en-us/defender-xdr/{link.replace('.md', '')}"
            
            tables[table_name] = TableInfo(
                table_name=table_name,
                description=description,
                source_defender_xdr=True,
                defender_xdr_doc_link=link
            )
            continue
        
        # Try plain table format: | TableName | Description |
        parts = [p.strip() for p in line.split('|')]
        parts = [p for p in parts if p]  # Remove empty parts
        
        if len(parts) >= 2:
            table_name = parts[0]
            description = parts[1] if len(parts) > 1 else ""
            
            # Skip headers
            if table_name.lower() in ['table name', 'table', 'name', '']:
                continue
            
            # Clean up table name (remove any markdown formatting)
            table_name = re.sub(r'[\[\]`*]', '', table_name).strip()
            
            if table_name and table_name[0].isupper():
                tables[table_name] = TableInfo(
                    table_name=table_name,
                    description=description,
                    source_defender_xdr=True,
                    defender_xdr_doc_link=f"https://learn.microsoft.com/en-us/defender-xdr/{table_name.lower()}"
                )
    
    if verbose:
        print(f"  Found {len(tables)} tables from Defender XDR schema")
    
    return tables


def parse_tables_features(content: str, verbose: bool = False) -> Dict[str, Dict]:
    """Parse the consolidated "Azure Monitor Logs table feature support" reference.

    The page (reference/tables-features) contains a single matrix that lists every
    Azure Monitor Logs table with one column per feature:

        | Table | Basic | Aux | DCR | API |

    A cell contains an icon (Basic/Auxiliary/DCR image, or a checkmark for API) when
    the table supports that feature, and is blank otherwise. Because the page lists
    all tables, a blank cell authoritatively means the feature is not supported, so
    each feature can be resolved to a definitive ``Yes``/``No``.

    Returns a dict mapping table name to
    ``{basic_logs, auxiliary, transformations, search_jobs, ingestion_api}``.
    """
    feature_info = {}

    for line in content.split('\n'):
        if '|' not in line:
            continue

        # Standard markdown rows are wrapped in a single leading and trailing pipe.
        # Drop exactly one bounding empty cell on each side so that interior empty
        # cells (blank feature columns) are preserved.
        cells = line.split('|')
        if cells and cells[0].strip() == '':
            cells = cells[1:]
        if cells and cells[-1].strip() == '':
            cells = cells[:-1]
        cells = [c.strip() for c in cells]

        # The feature matrix has exactly five columns.
        if len(cells) != 5:
            continue

        # First column is a link to the table reference page: [TableName](./tables/TableName.md)
        name_match = re.search(r'\[([A-Za-z0-9_]+)\]\([^)]*tables/', cells[0])
        if not name_match:
            continue
        table_name = name_match.group(1)

        feature_info[table_name] = {
            'basic_logs': 'Yes' if cells[1] else 'No',
            'auxiliary': 'Yes' if cells[2] else 'No',
            'transformations': 'Yes' if cells[3] else 'No',
            'search_jobs': '',
            'ingestion_api': 'Yes' if cells[4] else 'No',
        }

    if verbose:
        transforms = sum(1 for f in feature_info.values() if f['transformations'] == 'Yes')
        basic = sum(1 for f in feature_info.values() if f['basic_logs'] == 'Yes')
        aux = sum(1 for f in feature_info.values() if f['auxiliary'] == 'Yes')
        api = sum(1 for f in feature_info.values() if f['ingestion_api'] == 'Yes')
        print(f"  Found {len(feature_info)} tables in the feature reference "
              f"({basic} Basic, {aux} Auxiliary/Lake, {transforms} transformations, {api} Ingestion API)")

    return feature_info


def parse_sentinel_tables_connectors(content: str, verbose: bool = False) -> Dict[str, Dict[str, str]]:
    """Parse the Sentinel tables-connectors reference page.
    
    This page contains a table with columns:
    - Table name
    - Connectors
    - Supports DCR (Yes/No)
    - Lake-only ingestion supported (Yes/No)
    
    Args:
        content: Raw markdown content of the page
        verbose: Whether to print progress messages
    
    Returns:
        Dict mapping table name to {supports_transformations_sentinel, lake_only_supported}
    """
    table_info = {}
    
    lines = content.split('\n')
    in_table = False
    
    for line in lines:
        # Detect table separator row (indicates we're in the table)
        if re.match(r'^\s*\|[-:\s|]+\|', line):
            in_table = True
            continue
        
        if not in_table or '|' not in line:
            continue
        
        # Parse table row: |Table|Connectors|Supports DCR|Lake-only|
        parts = [p.strip() for p in line.strip().strip('|').split('|')]
        
        if len(parts) >= 4:
            # Extract table name from first column (may be markdown link)
            table_col = parts[0].replace(r'\_', '_').strip('`')
            
            # Skip header row
            if table_col.lower() in ['table', 'table name', '']:
                continue
            
            # Extract table name from markdown link like [TableName](/azure/...)
            link_match = re.search(r'\[([A-Za-z0-9_]+)\]', table_col)
            if link_match:
                table_name = link_match.group(1)
            else:
                # Plain table name (may have _CL suffix)
                table_name = table_col.strip()
            
            # Skip non-table entries (like union queries)
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_]*', table_name):
                continue
            
            # Get supports_transformations (column 3) and lake_only (column 4)
            supports_transformations_sentinel = parts[2].strip() if len(parts) > 2 else ''
            lake_only = parts[3].strip() if len(parts) > 3 else ''
            
            # Normalize to Yes/No
            supports_transformations_sentinel = 'Yes' if supports_transformations_sentinel.lower() == 'yes' else ('No' if supports_transformations_sentinel.lower() == 'no' else '')
            lake_only = 'Yes' if lake_only.lower() == 'yes' else ('No' if lake_only.lower() == 'no' else '')
            
            table_info[table_name] = {
                'supports_transformations_sentinel': supports_transformations_sentinel,
                'lake_only_supported': lake_only
            }
    
    if verbose:
        print(f"  Found {len(table_info)} tables with transformation/lake-only info")
    
    return table_info


def fetch_table_details(table_name: str, verbose: bool = False) -> Dict:
    """Fetch detailed information about a table from its reference page."""
    details = {
        'description': '',
        'table_type': '',
        'retention_default': '',
        'retention_max': '',
        'plan': '',
        'solutions': '',
        'resource_types': '',
        'categories': '',
        'basic_log': '',
        'ingestion_transformation': ''
    }
    
    # Construct URL for table reference
    table_file = table_name.lower()
    url = f"{AZURE_MONITOR_TABLE_REF_BASE}{table_file}?accept=text/markdown"
    
    try:
        content = fetch_content(url, verbose=False)
    except Exception as e:
        if verbose:
            print(f"    Could not fetch details for {table_name}: {e}")
        return details
    
    # Parse YAML front matter if present
    yaml_match = re.match(r'^---\s*\n(.*?)\n---', content, re.DOTALL)
    if yaml_match:
        yaml_content = yaml_match.group(1)
        # Extract description from YAML
        desc_match = re.search(r'description:\s*(.+)', yaml_content)
        if desc_match:
            details['description'] = desc_match.group(1).strip().strip('"\'')
    
    # Parse table attributes section
    # Format: |**Attribute**|**Value**| or |Attribute|Value|
    # Extract all attribute rows
    attr_patterns = [
        (r'\|\s*\*?\*?Resource types\*?\*?\s*\|\s*([^|]+)\|', 'resource_types'),
        (r'\|\s*\*?\*?Categories\*?\*?\s*\|\s*([^|]+)\|', 'categories'),
        (r'\|\s*\*?\*?Solutions\*?\*?\s*\|\s*([^|]+)\|', 'solutions'),
        (r'\|\s*\*?\*?(?:Basic log|Basic\*\* table support)\*?\*?\s*\|\s*([^|]+)\|', 'basic_log'),
        (r'\|\s*\*?\*?(?:Ingestion-time transformation|DCR workspace transformation\*\* support)\*?\*?\s*\|\s*([^|]+)\|', 'ingestion_transformation'),
        (r'\|\s*\*?\*?Table type\*?\*?\s*\|\s*([^|]+)\|', 'table_type'),
    ]
    
    for pattern, key in attr_patterns:
        match = re.search(pattern, content, re.IGNORECASE)
        if match:
            value = match.group(1).strip()
            # Clean up markdown formatting
            value = re.sub(r'\*\*([^*]+)\*\*', r'\1', value)  # Remove bold
            value = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', value)  # Remove links
            # Convert <br> tags to commas for multi-value fields
            value = re.sub(r'<br\s*/?>', ', ', value)
            value = re.sub(r'\s*,\s*', ', ', value)  # Normalize comma spacing
            value = re.sub(r',\s*,', ',', value)  # Remove empty items (consecutive commas)
            value = re.sub(r'\s*,\s*', ', ', value)  # Re-normalize comma spacing
            details[key] = value.strip().strip(',')
    
    # If description not found in YAML, try to extract from content
    # The first paragraph after the title heading is usually the description
    if not details['description']:
        # Look for content between title and ## Table attributes
        desc_match = re.search(r'^#\s+[A-Za-z0-9_]+\s*\n+(.+?)(?=\n##|\n\|)', content, re.MULTILINE | re.DOTALL)
        if desc_match:
            desc = desc_match.group(1).strip()
            # Clean up markdown
            desc = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', desc)  # Remove links
            if len(desc) > 10:
                details['description'] = desc
    
    return details


def split_markdown_row(line: str) -> List[str]:
    """Split a Markdown table row without treating escaped pipes as separators."""
    cells = []
    current = []
    escaped = False

    for char in line.strip().strip('|'):
        if escaped:
            current.append(char)
            escaped = False
        elif char == '\\':
            current.append(char)
            escaped = True
        elif char == '|':
            cells.append(''.join(current).strip())
            current = []
        else:
            current.append(char)

    cells.append(''.join(current).strip())
    return cells


def clean_markdown_cell(value: str) -> str:
    """Remove Markdown presentation syntax from a table cell's text."""
    cleaned = re.sub(r'!\[([^\]]*)\]\([^)]+\)', r'\1', value)
    cleaned = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', cleaned)
    cleaned = re.sub(r'<br\s*/?>', ' ', cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.replace(r'\_', '_').replace(r'\|', '|')
    cleaned = re.sub(r'^`(.*)`$', r'\1', cleaned)
    cleaned = re.sub(r'^\*{1,2}(.*)\*{1,2}$', r'\1', cleaned)
    return re.sub(r'\s+', ' ', cleaned).strip()


def parse_table_columns_markdown(content: str) -> List[Dict[str, str]]:
    """Parse a Learn-published table schema from resolved Markdown."""
    columns: List[Dict[str, str]] = []
    schema_indexes: Optional[Tuple[int, int, Optional[int]]] = None

    for line in content.splitlines():
        if not line.lstrip().startswith('|'):
            if line.strip() and schema_indexes and columns:
                break
            continue

        cells = split_markdown_row(line)
        normalized_headers = [clean_markdown_cell(cell).lower() for cell in cells]
        if 'column' in normalized_headers or 'column name' in normalized_headers:
            try:
                col_idx = normalized_headers.index('column')
            except ValueError:
                col_idx = normalized_headers.index('column name')
            type_names = ('type', 'data type')
            type_idx = next(
                (index for index, header in enumerate(normalized_headers) if header in type_names),
                -1,
            )
            if type_idx < 0:
                continue
            desc_idx = normalized_headers.index('description') if 'description' in normalized_headers else None
            schema_indexes = (col_idx, type_idx, desc_idx)
            continue

        if schema_indexes is None or all(re.fullmatch(r'-+', cell.replace(':', '').strip()) for cell in cells):
            continue

        col_idx, type_idx, desc_idx = schema_indexes
        if len(cells) <= max(col_idx, type_idx):
            continue

        column_name = clean_markdown_cell(cells[col_idx])
        column_type = clean_markdown_cell(cells[type_idx])
        description = (
            clean_markdown_cell(cells[desc_idx])
            if desc_idx is not None and desc_idx < len(cells)
            else ''
        )
        if not column_name or not column_type:
            continue
        columns.append({
            'column_name': column_name,
            'column_type': column_type,
            'description': description,
        })

    return columns


def fetch_table_columns(table_name: str, doc_url: str, verbose: bool = False) -> List[Dict[str, str]]:
    """
    Fetch column schema for a table from its rendered documentation page.
    
    The rendered learn.microsoft.com pages contain a table with columns:
    - Azure Monitor tables: Column, Type, Description
    - Defender XDR tables: Column name, Data type, Description
    
    Args:
        table_name: Name of the table
        doc_url: URL to the table's documentation page (learn.microsoft.com)
        verbose: Whether to print verbose output
        
    Returns:
        List of dicts with keys: column_name, column_type, description
    """
    columns: List[Dict[str, str]] = []
    
    fetch_url = doc_url
    parsed_url = urlsplit(doc_url)
    is_learn_page = parsed_url.netloc.lower().endswith('learn.microsoft.com')
    if is_learn_page:
        fetch_url = f"{doc_url}{'&' if parsed_url.query else '?'}accept=text/markdown"

    try:
        content = fetch_content(fetch_url, verbose=False)
    except Exception as e:
        if verbose:
            print(f"    Could not fetch columns for {table_name}: {e}")
        return columns

    if is_learn_page:
        return parse_table_columns_markdown(content)

    if not HAS_BS4:
        # Fall back to regex-based parsing of HTML
        # Look for table rows with column/type/description pattern
        row_pattern = re.compile(
            r'<tr>\s*<td[^>]*>([^<]+)</td>\s*<td[^>]*>([^<]+)</td>\s*<td[^>]*>(.*?)</td>\s*</tr>',
            re.DOTALL | re.IGNORECASE
        )
        for match in row_pattern.finditer(content):
            col_name = match.group(1).strip()
            col_type = match.group(2).strip()
            desc = match.group(3).strip()
            # Skip header rows
            if col_name.lower() in ('column', 'column name', 'name', ''):
                continue
            columns.append({
                'column_name': col_name,
                'column_type': col_type,
                'description': desc,
            })
        return columns
    
    soup = BeautifulSoup(content, 'html.parser')
    
    # Find the table with column schema info
    for html_table in soup.find_all('table'):
        headers = [th.get_text(strip=True).lower() for th in html_table.find_all('th')]
        
        # Match Azure Monitor format: Column, Type, Description
        # or Defender XDR format: Column name, Data type, Description
        col_idx = -1
        type_idx = -1
        desc_idx = -1
        
        for i, h in enumerate(headers):
            if h in ('column', 'column name', 'name'):
                col_idx = i
            elif h in ('type', 'data type'):
                type_idx = i
            elif h == 'description':
                desc_idx = i
        
        if col_idx < 0 or type_idx < 0:
            continue
        
        # Extract rows
        for row in html_table.find_all('tr'):
            cells = row.find_all('td')
            if len(cells) <= max(col_idx, type_idx):
                continue
            
            col_name = cells[col_idx].get_text(strip=True)
            col_type = cells[type_idx].get_text(strip=True)
            desc = cells[desc_idx].get_text(strip=True) if desc_idx >= 0 and desc_idx < len(cells) else ''
            
            if not col_name or col_name.lower() in ('column', 'column name', 'name'):
                continue
            
            columns.append({
                'column_name': col_name,
                'column_type': col_type,
                'description': desc,
            })
        
        # Found and parsed the columns table - no need to check other tables
        if columns:
            break
    
    return columns


def merge_table_info(tables: Dict[str, TableInfo], 
                      defender_tables: Dict[str, TableInfo],
                      feature_info: Dict[str, Dict],
                      ingestion_tables: Set[str],
                      sentinel_tables_info: Dict[str, Dict[str, str]] = None) -> Dict[str, TableInfo]:
    """Merge table information from all sources.
    
    Args:
        tables: Azure Monitor tables
        defender_tables: Defender XDR tables
        feature_info: Feature support info (basic logs, transformations, etc.)
        ingestion_tables: Set of tables that support Ingestion API
        sentinel_tables_info: Dict of table -> {supports_transformations_sentinel, lake_only_supported}
    
    Returns:
        Merged dictionary of table information
    """
    
    # Start with Azure Monitor tables
    merged = dict(tables)
    
    # Merge Defender XDR tables
    for table_name, info in defender_tables.items():
        if table_name in merged:
            # Update existing entry with XDR info
            # Always use XDR description if available (more concise and relevant)
            if info.description:
                merged[table_name].description = info.description
            merged[table_name].source_defender_xdr = True
            merged[table_name].defender_xdr_doc_link = info.defender_xdr_doc_link
            # Overwrite category to XDR for all XDR tables
            merged[table_name].category = "XDR"
            # XDR tables that also exist in Azure Monitor are not XDR-only
            merged[table_name].xdr_only = False
        else:
            # Add new entry - this is an XDR-only table
            info.xdr_only = True
            info.category = "XDR"  # Set category for XDR-only tables
            merged[table_name] = info
    
    # Merge feature support info
    for table_name, features in feature_info.items():
        if table_name in merged:
            merged[table_name].source_feature_support = True
            merged[table_name].basic_logs_eligible = features.get('basic_logs', '')
            merged[table_name].auxiliary_table_eligible = features.get('auxiliary', '')
            merged[table_name].supports_transformations = features.get('transformations', '')
            merged[table_name].search_job_support = features.get('search_jobs', '')
        else:
            # Add new entry with just feature info
            merged[table_name] = TableInfo(
                table_name=table_name,
                source_feature_support=True,
                basic_logs_eligible=features.get('basic_logs', ''),
                auxiliary_table_eligible=features.get('auxiliary', ''),
                supports_transformations=features.get('transformations', ''),
                search_job_support=features.get('search_jobs', '')
            )
    
    # Mark ingestion API supported tables
    for table_name in ingestion_tables:
        if table_name in merged:
            merged[table_name].source_ingestion_api = True
            merged[table_name].ingestion_api_supported = True
        else:
            merged[table_name] = TableInfo(
                table_name=table_name,
                source_ingestion_api=True,
                ingestion_api_supported=True
            )
    
    # Set collection_method based on resource_types
    # Tables with virtualmachines resource type are typically collected via AMA
    for table_name, info in merged.items():
        if info.resource_types and 'virtualmachines' in info.resource_types.lower():
            info.collection_method = 'AMA'
    
    # Merge Sentinel tables/connectors info (enrich supports_transformations and add lake-only)
    if sentinel_tables_info:
        for table_name, info_dict in sentinel_tables_info.items():
            sentinel_transforms = info_dict.get('supports_transformations_sentinel', '')
            if table_name in merged:
                merged[table_name].source_sentinel_tables = True
                merged[table_name].lake_only_supported = info_dict.get('lake_only_supported', '')
                # Enrich supports_transformations if not already set from feature-support page
                if not merged[table_name].supports_transformations and sentinel_transforms:
                    merged[table_name].supports_transformations = sentinel_transforms
            else:
                # Add new entry with just sentinel tables info
                merged[table_name] = TableInfo(
                    table_name=table_name,
                    source_sentinel_tables=True,
                    supports_transformations=sentinel_transforms,
                    lake_only_supported=info_dict.get('lake_only_supported', '')
                )
    
    # Enrich lake-only (Auxiliary) support from the consolidated feature reference.
    # The reference's Auxiliary / Lake column is authoritative for all Azure Monitor
    # Logs tables, so use it to fill lake_only_supported where the Sentinel reference
    # (which only covers connector tables) has no value. Auxiliary and lake-only
    # ingestion are the same capability.
    for info in merged.values():
        if not info.lake_only_supported and info.auxiliary_table_eligible:
            info.lake_only_supported = info.auxiliary_table_eligible

    # Apply rules for custom log tables (_CL suffix):
    # - All _CL tables support Ingestion API (they are custom tables created via DCR/ingestion)
    # - _CL tables that support lake-only also support transformations
    for table_name, info in merged.items():
        if table_name.endswith('_CL'):
            info.ingestion_api_supported = True
            if info.lake_only_supported == 'Yes' and not info.supports_transformations:
                info.supports_transformations = 'Yes'
    
    return merged


def write_tables_csv(tables: Dict[str, TableInfo], output_path: Path) -> None:
    """Write table information to CSV."""
    fieldnames = [
        'table_name',
        'description',
        'category',
        'support_tier',
        'collection_method',
        'solutions',
        'resource_types',
        'table_type',
        'source_azure_monitor',
        'source_defender_xdr',
        'xdr_only',
        'source_feature_support',
        'source_ingestion_api',
        'source_sentinel_tables',
        'azure_monitor_doc_link',
        'defender_xdr_doc_link',
        'basic_logs_eligible',
        'supports_transformations',
        'ingestion_api_supported',
        'lake_only_supported',
    ]
    
    with open(output_path, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        
        for table_name in sorted(tables.keys()):
            info = tables[table_name]
            writer.writerow({
                'table_name': info.table_name,
                'description': info.description,
                'category': info.category,
                'support_tier': info.support_tier,
                'collection_method': info.collection_method,
                'solutions': info.solutions,
                'resource_types': info.resource_types,
                'table_type': info.table_type,
                'source_azure_monitor': 'Yes' if info.source_azure_monitor else 'No',
                'source_defender_xdr': 'Yes' if info.source_defender_xdr else 'No',
                'xdr_only': 'Yes' if info.xdr_only else 'No',
                'source_feature_support': 'Yes' if info.source_feature_support else 'No',
                'source_ingestion_api': 'Yes' if info.source_ingestion_api else 'No',
                'source_sentinel_tables': 'Yes' if info.source_sentinel_tables else 'No',
                'azure_monitor_doc_link': info.azure_monitor_doc_link,
                'defender_xdr_doc_link': info.defender_xdr_doc_link,
                'basic_logs_eligible': info.basic_logs_eligible,
                'supports_transformations': info.supports_transformations,
                'ingestion_api_supported': 'Yes' if info.ingestion_api_supported else 'No',
                'lake_only_supported': info.lake_only_supported,
            })
    
    print(f"Wrote {len(tables)} tables to {output_path}")


def write_la_table_schemas_csv(
    all_columns: Dict[str, List[Dict[str, str]]],
    output_path: Path
) -> None:
    """Write table column schemas to CSV.
    
    Args:
        all_columns: Dictionary mapping table_name -> list of column dicts
            Each column dict has: column_name, column_type, description
        output_path: Path for the output CSV file
    """
    fieldnames = [
        'table_name',
        'column_name',
        'column_type',
        'description',
    ]
    
    total_rows = 0
    with open(output_path, 'w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames, quoting=csv.QUOTE_ALL)
        writer.writeheader()
        
        for table_name in sorted(all_columns.keys()):
            for col in all_columns[table_name]:
                writer.writerow({
                    'table_name': table_name,
                    'column_name': col['column_name'],
                    'column_type': col['column_type'],
                    'description': col.get('description', ''),
                })
                total_rows += 1
    
    unique_tables = len(all_columns)
    print(f"Wrote {total_rows} column schemas across {unique_tables} tables to {output_path}")


def main():
    parser = argparse.ArgumentParser(
        description='Collect table information from Microsoft documentation',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Run with defaults
  python collect_table_info.py

  # Refresh cache and run
  python collect_table_info.py --refresh-cache

  # Fetch detailed info for each table (slower)
  python collect_table_info.py --fetch-details

  # Custom output directory
  python collect_table_info.py --output ./reports
"""
    )
    
    parser.add_argument(
        '--output', '-o',
        type=Path,
        default=Path(__file__).parent,
        help='Output directory for CSV and report (default: script directory)'
    )
    
    parser.add_argument(
        '--skip-details',
        action='store_true',
        help='Skip fetching detailed info from individual table pages (faster but less data)'
    )
    
    parser.add_argument(
        '--max-details',
        type=int,
        default=0,
        metavar='N',
        help='Max number of table detail pages to fetch (0=all, useful for testing)'
    )
    
    parser.add_argument(
        '--refresh-cache',
        action='store_true',
        help='Clear cache and fetch fresh content'
    )
    
    parser.add_argument(
        '--skip-cache',
        action='store_true',
        help='Skip cache for this run only'
    )
    
    parser.add_argument(
        '--cache-ttl',
        type=int,
        default=DEFAULT_CACHE_TTL,
        metavar='SECONDS',
        help=f'Cache time-to-live in seconds (default: {DEFAULT_CACHE_TTL})'
    )
    
    parser.add_argument(
        '--cache-dir',
        type=Path,
        default=DEFAULT_CACHE_DIR,
        help=f'Directory for cache files (default: {DEFAULT_CACHE_DIR})'
    )
    
    parser.add_argument(
        '--overrides-csv',
        type=Path,
        default=DEFAULT_OVERRIDES_FILE,
        help='Path to overrides CSV file for field value overrides (default: %(default)s)'
    )
    
    parser.add_argument(
        '--quiet', '-q',
        action='store_true',
        help='Suppress verbose output'
    )
    
    args = parser.parse_args()
    
    # Configure cache
    global _cache_enabled, _cache_dir, _cache_ttl
    _cache_enabled = not args.skip_cache
    _cache_dir = args.cache_dir
    _cache_ttl = args.cache_ttl
    
    verbose = not args.quiet
    
    # Handle cache refresh
    if args.refresh_cache:
        if verbose:
            print("Refreshing cache...")
        count = clear_cache()
        if verbose:
            print(f"Cleared {count} cached files")
    
    if verbose:
        print("Collecting Table Information from Microsoft Documentation")
        print("=" * 60)
        if _cache_enabled:
            print(f"Cache: enabled (TTL: {_cache_ttl}s, dir: {_cache_dir})")
        else:
            print("Cache: disabled")
        print()
    
    # 1. Fetch Azure Monitor tables-category
    if verbose:
        print("1. Fetching Azure Monitor tables-category...")
    try:
        content = fetch_content(AZURE_MONITOR_TABLES_CATEGORY_RAW, verbose)
        azure_monitor_tables = parse_azure_monitor_tables_category(content, verbose)
        if not azure_monitor_tables:
            raise ValueError("the published category catalog contained no table links")
    except Exception as e:
        raise RuntimeError(f"Could not load the Azure Monitor table category catalog: {e}") from e

    # 2. Fetch Defender XDR schema
    if verbose:
        print("\n2. Fetching Defender XDR advanced hunting schema...")
    try:
        content = fetch_content(DEFENDER_XDR_SCHEMA_RAW, verbose)
        defender_tables = parse_defender_xdr_schema(content, verbose)
        if not defender_tables:
            raise ValueError("the published schema catalog contained no table links")
    except Exception as e:
        raise RuntimeError(f"Could not load the Defender XDR schema catalog: {e}") from e
    
    # 3. Fetch consolidated table feature support (Basic, Auxiliary/Lake, DCR transformations, Ingestion API)
    if verbose:
        print("\n3. Fetching Azure Monitor Logs table feature support (consolidated reference)...")
    try:
        content = fetch_content(TABLES_FEATURES_RAW, verbose)
        feature_info = parse_tables_features(content, verbose)
        if not feature_info:
            raise ValueError("the published feature catalog contained no table rows")
    except Exception as e:
        raise RuntimeError(f"Could not load the Azure Monitor table feature catalog: {e}") from e

    missing_feature_rows = set(azure_monitor_tables) - set(feature_info)
    if missing_feature_rows:
        preview = ', '.join(sorted(missing_feature_rows)[:10])
        raise RuntimeError(
            f"Azure Monitor feature catalog is incomplete: {len(missing_feature_rows)} "
            f"categorized table(s) are absent (examples: {preview})"
        )
    
    # 4. Derive Logs Ingestion API supported tables from the consolidated reference.
    #    The standalone supported-tables list was removed from the
    #    logs-ingestion-api-overview article, so the API column of the feature
    #    reference is now the source of truth.
    ingestion_tables = {name for name, feats in feature_info.items()
                        if feats.get('ingestion_api') == 'Yes'}
    if verbose:
        print(f"\n4. Derived {len(ingestion_tables)} tables supporting the Logs Ingestion API "
              f"from the consolidated reference")
    
    # 5. Fetch Sentinel tables/connectors reference (DCR and lake-only support)
    if verbose:
        print("\n5. Fetching Sentinel tables/connectors reference (lake-only support)...")
    try:
        content = fetch_content(SENTINEL_TABLES_CONNECTORS_RAW, verbose)
        sentinel_tables_info = parse_sentinel_tables_connectors(content, verbose)
        if not sentinel_tables_info:
            raise ValueError("the published Sentinel table catalog contained no table rows")
    except Exception as e:
        raise RuntimeError(f"Could not load the Sentinel tables/connectors catalog: {e}") from e
    
    # Merge all information
    if verbose:
        print("\n6. Merging table information...")
    tables = merge_table_info(azure_monitor_tables, defender_tables, feature_info, ingestion_tables, sentinel_tables_info)
    
    # Flag categoryless Azure Monitor tables that the category page omits but
    # that appear in the tables-features reference (which lists every Azure
    # Monitor Logs table, e.g. ApiManagementGatewayLlmLog).
    am_flagged = 0
    for name, info in tables.items():
        if not info.source_azure_monitor and info.source_feature_support:
            info.source_azure_monitor = True
            if not info.azure_monitor_doc_link:
                info.azure_monitor_doc_link = f"{AZURE_MONITOR_TABLE_REF_BASE}{name.lower()}"
            am_flagged += 1
    if verbose and am_flagged:
        print(f"   Flagged {am_flagged} categoryless table(s) as Azure Monitor via feature-support reference")
    
    if verbose:
        print(f"   Total unique tables: {len(tables)}")
    
    # Fetch detailed info and column schemas for each table (unless --skip-details)
    all_table_columns: Dict[str, List[Dict[str, str]]] = {}  # table_name -> columns
    if not args.skip_details:
        # Collect all tables that have doc links (Azure Monitor + XDR)
        tables_to_fetch = [(name, info) for name, info in tables.items()
                           if info.azure_monitor_doc_link or info.defender_xdr_doc_link]
        
        # Filter to only Azure Monitor tables for detail fetching (existing behavior)
        azure_tables = [(name, info) for name, info in tables.items() if info.source_azure_monitor]
        total = len(azure_tables)
        
        # Apply limit if specified
        if args.max_details > 0:
            azure_tables = azure_tables[:args.max_details]
            tables_to_fetch = [(n, i) for n, i in tables_to_fetch
                               if any(n == an for an, _ in azure_tables) or i.defender_xdr_doc_link]
            if args.max_details > 0:
                tables_to_fetch = tables_to_fetch[:args.max_details]
            if verbose:
                print(f"\n7. Fetching detailed info and column schemas for {len(azure_tables)} of {total} Azure Monitor tables...")
        else:
            if verbose:
                print(f"\n7. Fetching detailed info and column schemas for {total} Azure Monitor tables + {len(tables_to_fetch) - total} XDR tables (this may take a while)...")
        
        fetched_count = 0
        for i, (table_name, info) in enumerate(azure_tables):
            try:
                details = fetch_table_details(table_name, verbose=False)
                fetched_count += 1
                
                if details['description'] and not info.description:
                    info.description = details['description']
                if details['table_type'] and not info.table_type:
                    info.table_type = details['table_type']
                if details['solutions'] and not info.solutions:
                    info.solutions = details['solutions']
                if details['resource_types'] and not info.resource_types:
                    info.resource_types = details['resource_types']
                # Merge categories from individual page
                if details['categories']:
                    if info.category:
                        # Merge if different
                        existing_cats = set(c.strip() for c in info.category.split(','))
                        new_cats = set(c.strip() for c in details['categories'].split(','))
                        all_cats = existing_cats | new_cats
                        info.category = ', '.join(sorted(all_cats))
                    else:
                        info.category = details['categories']
                if details['retention_default'] and not info.retention_default:
                    info.retention_default = details['retention_default']
                if details['retention_max'] and not info.retention_max:
                    info.retention_max = details['retention_max']
                # Update basic log and transformation from individual page
                if details['basic_log']:
                    basic_val = details['basic_log'].lower()
                    if 'yes' in basic_val:
                        info.basic_logs_eligible = 'Yes'
                    elif 'no' in basic_val:
                        info.basic_logs_eligible = 'No'
                if details['ingestion_transformation']:
                    trans_val = details['ingestion_transformation'].lower()
                    if 'yes' in trans_val:
                        info.supports_transformations = 'Yes'
                    elif 'no' in trans_val:
                        info.supports_transformations = 'No'
            except Exception as e:
                if verbose:
                    print(f"   Error fetching {table_name}: {e}")
            
            if verbose and (i + 1) % 25 == 0:
                print(f"   [{i + 1}/{len(azure_tables)}] Fetched details for {fetched_count} tables so far...")
        
        if verbose:
            print(f"   Successfully fetched details for {fetched_count} tables")
        
        # Fetch column schemas from rendered documentation pages
        if verbose:
            print(f"\n8. Fetching column schemas from published documentation pages for {len(tables_to_fetch)} tables...")
        
        columns_fetched = 0
        schema_failures = []
        for i, (table_name, info) in enumerate(tables_to_fetch):
            # Use Azure Monitor doc URL if available, fall back to XDR
            doc_url = info.azure_monitor_doc_link or info.defender_xdr_doc_link
            if not doc_url:
                continue
            
            try:
                cols = fetch_table_columns(table_name, doc_url, verbose=False)
                if cols:
                    all_table_columns[table_name] = cols
                    columns_fetched += 1
                else:
                    schema_failures.append(table_name)
            except Exception as e:
                schema_failures.append(table_name)
                if verbose:
                    print(f"   Error fetching columns for {table_name}: {e}")
            
            if verbose and (i + 1) % 50 == 0:
                print(f"   [{i + 1}/{len(tables_to_fetch)}] Fetched columns for {columns_fetched} tables so far...")
        
        if verbose:
            total_cols = sum(len(cols) for cols in all_table_columns.values())
            print(f"   Successfully fetched {total_cols} columns across {columns_fetched} tables")

        if schema_failures:
            preview = ', '.join(schema_failures[:10])
            raise RuntimeError(
                f"Could not recover documented schemas for {len(schema_failures)} table(s) "
                f"(examples: {preview}); refusing to write an incomplete table catalog"
            )
    
    # Apply overrides
    overrides = load_overrides(args.overrides_csv)
    if overrides:
        if verbose:
            print(f"\nApplying {len(overrides)} override(s) from {args.overrides_csv}...")
        modified_count = apply_overrides_to_tableinfo(tables, overrides, verbose)
        if verbose:
            print(f"   Modified {modified_count} tables")
    
    # Validate transformation support consistency between sources and generate report
    # We need to compare before enrichment, so we need access to sentinel_tables_info
    dcr_mismatches = []
    for table_name, info in tables.items():
        if not info.source_sentinel_tables:
            continue
        # Get sentinel value from the sentinel_tables_info dict (before enrichment)
        sentinel_info = sentinel_tables_info.get(table_name, {})
        sentinel_val = sentinel_info.get('supports_transformations_sentinel', '').lower()
        existing_val = ''
        
        # We need to check if the table had a value from feature-support BEFORE enrichment
        # source_feature_support tells us if it came from that source
        if info.source_feature_support:
            # The current supports_transformations could be from either source
            # If source_feature_support is True, the value came from feature-support originally
            existing_val = info.supports_transformations.lower() if info.supports_transformations else ''
        
        # Only compare when both sources have values
        if existing_val and sentinel_val:
            existing_norm = 'yes' if 'yes' in existing_val else 'no' if 'no' in existing_val else existing_val
            sentinel_norm = 'yes' if 'yes' in sentinel_val else 'no' if 'no' in sentinel_val else sentinel_val
            if existing_norm != sentinel_norm:
                dcr_mismatches.append({
                    'table': table_name,
                    'supports_transformations_feature_support': info.supports_transformations,
                    'supports_transformations_sentinel': sentinel_info.get('supports_transformations_sentinel', '')
                })
    
    # Write outputs
    if verbose:
        print("\nWriting outputs...")
    
    args.output.mkdir(parents=True, exist_ok=True)
    
    csv_path = args.output / 'tables_reference.csv'
    write_tables_csv(tables, csv_path)
    
    # Write column schemas CSV
    if all_table_columns:
        schemas_path = args.output / 'la_table_schemas.csv'
        write_la_table_schemas_csv(all_table_columns, schemas_path)
    elif verbose:
        print("No column schemas collected (use --fetch-details or remove --skip-details to collect them)")
    
    # Write transformation support mismatch report if there are any
    if dcr_mismatches:
        report_path = args.output / 'transformation_support_mismatch_report.md'
        with open(report_path, 'w', encoding='utf-8') as f:
            f.write("# Transformation Support Mismatch Report\n\n")
            f.write("This report identifies tables where transformation support information differs between sources:\n")
            f.write("- **Feature Support Page**: From [Azure Monitor Logs table feature support](https://learn.microsoft.com/azure/azure-monitor/reference/tables-features)\n")
            f.write("- **Sentinel Reference**: From [Sentinel Tables/Connectors Reference](https://learn.microsoft.com/azure/sentinel/data-connectors-reference)\n\n")
            f.write(f"**Total mismatches found: {len(dcr_mismatches)}**\n\n")
            f.write("| Table | Feature Support Page | Sentinel Reference |\n")
            f.write("|:------|:--------------------|:-------------------|\n")
            for m in sorted(dcr_mismatches, key=lambda x: x['table']):
                f.write(f"| {m['table']} | {m['supports_transformations_feature_support']} | {m['supports_transformations_sentinel']} |\n")
        if verbose:
            print(f"\nWrote transformation support mismatch report ({len(dcr_mismatches)} mismatches) to {report_path}")
    elif verbose:
        print("\nNo transformation support mismatches found.")
    
    if verbose:
        print("\nDone!")
    
    return 0


if __name__ == '__main__':
    sys.exit(main())
