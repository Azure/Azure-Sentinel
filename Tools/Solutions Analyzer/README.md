# Azure Sentinel Solutions Analyzer

This directory contains seven complementary tools for analyzing Microsoft Sentinel Solutions:

| Script | Purpose | Key Output |
|--------|---------|------------|
| [`collect_table_info.py`](script-docs/collect_table_info.md) | Fetch table metadata from Azure Monitor docs | `tables_reference.csv`, `la_table_schemas.csv` |
| [`collect_asim_fields.py`](script-docs/collect_asim_fields.md) | Collect ASIM field definitions from docs, tester, and physical tables | `asim_fields.csv`, `asim_entity_fields.csv`, `asim_logical_types.csv` |
| [`map_solutions_connectors_tables.py`](script-docs/map_solutions_connectors_tables.md) | Map connectors and content items to tables | `connectors.csv`, `tables.csv`, `solutions.csv`, `content_items.csv`, `content_tables_mapping.csv`, `content_dependencies.csv`, `parsers.csv`, `asim_parsers.csv`, `solution_dependencies.csv`, `table_schemas.csv` |
| [`generate_connector_docs.py`](script-docs/generate_connector_docs.md) | Generate markdown and HTML documentation | Markdown docs directory + `index.html`, HTML entity pages, `artifact_doc_links.csv` |
| [`generate_interactive_docs.py`](script-docs/generate_interactive_docs.md) | Generate interactive HTML index and HTML entity pages | `index.html`, `css/`, `js/`, HTML entity pages |
| [`generate_asim_browser.py`](script-docs/generate_asim_browser.md) | Generate interactive ASIM Schema Browser | `asim-browser.html` |
| [`upload_to_kusto.py`](script-docs/upload_to_kusto.md) | Upload CSV files to Azure Data Explorer (Kusto) | *(uploads to Kusto cluster)* |

## Prerequisites

### Clone the Azure-Sentinel Repository

The mapper and documentation generator scripts require the [Azure-Sentinel GitHub repository](https://github.com/Azure/Azure-Sentinel) to be cloned locally:

```bash
# Clone the repository
git clone https://github.com/Azure/Azure-Sentinel.git

# Navigate to the Tools directory
cd Azure-Sentinel/Tools/Solutions\ Analyzer

# Keep the repository updated
git pull origin master
```

### Python Environment

- Python 3.7 or higher
- Required packages vary by script (see individual documentation)

**Quick install for all scripts:**
```bash
pip install requests json5 pyyaml mistune
```

**Additional packages for Kusto upload:**
```bash
pip install azure-kusto-data azure-kusto-ingest azure-identity
```

## Quick Start

**Pre-generated CSV files are already available in this directory:**
- The information:
  - [`connectors.csv`](connectors.csv) - All connectors with metadata
  - [`solutions.csv`](solutions.csv) - All solutions with metadata
  - [`tables.csv`](tables.csv) - All tables with solution/connector references
  - [`content_items.csv`](content_items.csv) - All content items (analytics rules, hunting queries, playbooks, etc.) with metadata
  - [`content_dependencies.csv`](content_dependencies.csv) - Normalized content requirements and provenance relationships
  - [`parsers.csv`](parsers.csv) - All non-ASIM parsers with source tables, solution references, and discovered status
  - [`asim_parsers.csv`](asim_parsers.csv) - ASIM parsers with metadata, source tables, selection criteria, and sub-parser references
  - [`tables_reference.csv`](tables_reference.csv) - Comprehensive table metadata from Azure Monitor and Sentinel documentation
- ASIM fields:
  - [`asim_fields.csv`](asim_fields.csv) - ASIM schema field definitions merged from documentation, tester, and physical table schemas
  - [`asim_entity_fields.csv`](asim_entity_fields.csv) - ASIM entity (User, Device, Application) field definitions
  - [`asim_logical_types.csv`](asim_logical_types.csv) - ASIM logical type definitions with allowed values
  - [`asim_vendors_products.csv`](asim_vendors_products.csv) - Allowed EventVendor and EventProduct values
- Relationships:
  - [`content_tables_mapping.csv`](content_tables_mapping.csv) - Mapping of content items (analytics rules, playbooks, etc.) to tables with read/write indicators
  - [`playbook_connectors.csv`](playbook_connectors.csv) - Logic App connectors and built-in actions used by each playbook (managed, custom, and built-in APIs)
  - [`solution_dependencies.csv`](solution_dependencies.csv) - Mapping of solutions to their dependencies (explicit and optional ASIM-based)
  - [`table_schemas.csv`](table_schemas.csv) - Table column schemas from DCR definition files, Azure Monitor documentation, and KQL validation tables
  - [`solutions_connectors_tables_mapping_simplified.csv`](solutions_connectors_tables_mapping_simplified.csv) - Simplified mapping with key fields only
  - [`artifact_doc_links.csv`](artifact_doc_links.csv) - Relative markdown and HTML links for generated documentation artifacts (for deep-link integrations)
- The rest:
  - [`solutions_connectors_tables_issues_and_exceptions_report.csv`](solutions_connectors_tables_issues_and_exceptions_report.csv) - Issues and exceptions report
  - [`solutions_connectors_tables_mapping.csv`](solutions_connectors_tables_mapping.csv) - Mapping of connectors to tables to solutions with full metadata. Generated for backward compatibility.


**Pre-generated Reference Documentation (External Repository):**

> **Note:** The generated documentation has been moved to a separate repository to reduce the size of the Azure-Sentinel repo.
> 
> 🔗 **Interactive index (GitHub Pages):** [https://oshezaf.github.io/sentinelninja/](https://oshezaf.github.io/sentinelninja/)
>
> 🔗 **Markdown source:** [https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/README.md](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/README.md)

| Documentation | GitHub Pages (HTML) | GitHub (Markdown) |
|:--------------|:--------------------|:------------------|
| **Interactive Index** | [Browse All](https://oshezaf.github.io/sentinelninja/) | — |
| **Solutions Index** | [View Solutions](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/solutions-index.html) | [Markdown](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/solutions-index.md) |
| **Connectors Index** | [View Connectors](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/connectors-index.html) | [Markdown](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/connectors-index.md) |
| **Tables Index** | [View Tables](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/tables-index.html) | [Markdown](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/tables-index.md) |
| **Content Index** | [View Content Items](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/content/content-index.html) | [Markdown](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/content/content-index.md) |
| **Parsers Index** | [View Parsers](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/parsers/parsers-index.html) | [Markdown](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/parsers/parsers-index.md) |
| **ASIM Parsers Index** | [View ASIM Parsers](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/asim/asim-index.html) | [Markdown](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/asim/asim-index.md) |
| **ASIM Products Index** | [View ASIM supported products](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/asim/asim-products-index.html) | [Markdown](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/asim/asim-products-index.md) |
| **Statistics** | [View Statistics](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/statistics.html) | [Markdown](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/statistics.md) |
| **ASIM Schema Browser** | [Browse ASIM Schemas](https://oshezaf.github.io/sentinelninja/asim-browser.html) | — |

## Running the Scripts

### Fields Used on artifact pages

Content, parser and ASIM parser pages list the input columns read from each table, including columns used outside filters. For example, [AADUserInfo](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/parsers/aaduserinfo.html) lists `DisplayName_s`, not its output alias `DisplayName`. Multiple queries in one workbook contribute a single deduplicated list per table. **Selection Criteria** still describes filters. A blank field list means no explicit input was resolved, not that the query reads no data.

Run the mapper before generating these pages. It writes [local field maps](script-docs/map_solutions_connectors_tables.md#input-fields-by-table) under `.cache/` alongside the corresponding CSVs. The published CSVs alone do not contain the lists. Generate Markdown and HTML from the same local snapshot; do not publish the cache.

### Recommended Order

For a complete refresh of all data:

```bash
# 1. Collect table metadata from Azure Monitor docs
python collect_table_info.py

# 2. Generate connector/solution/table mappings (uses tables_reference.csv)
python map_solutions_connectors_tables.py

# 3. Generate documentation outside this checkout (Markdown, index and HTML pages)
python generate_connector_docs.py --skip-input-generation \
    --output-dir "$SITE_ROOT/Solutions Docs" \
    --html-output-dir "$SITE_ROOT" \
    --html-docs-path "Solutions Docs/" \
    --html-index-url "https://your-site.github.io/repo/index.html"
```

Set `SITE_ROOT` to the external site directory and replace the example index URL with the deployed URL. To reuse collected reference data, start at step 2. Alternatively, let the documentation generator run steps 1-2 automatically:

```bash
python generate_connector_docs.py \
    --output-dir "$SITE_ROOT/Solutions Docs" \
    --html-output-dir "$SITE_ROOT" \
    --html-docs-path "Solutions Docs/" \
    --html-index-url "https://your-site.github.io/repo/index.html"
```

For a local preview with Markdown and HTML in the same external directory:

```bash
python generate_connector_docs.py --skip-input-generation --output-dir "$SITE_ROOT" --html-output-dir "$SITE_ROOT"
```

To refresh and publish ASIM field data and the ASIM Schema Browser:

```bash
# Collect/refresh ASIM field definitions (depends on tables_reference.csv and table_schemas.csv)
python collect_asim_fields.py --refresh-cache

# Generate the interactive ASIM Schema Browser (asim-browser.html)
python generate_asim_browser.py --output-dir "$SITE_ROOT" --docs-base-path "Solutions Docs/" \
    --index-url "https://your-site.github.io/repo/index.html" --link-extension ".html"
```

Alternatively, `python map_solutions_connectors_tables.py --force-refresh asim` will automatically re-run `collect_asim_fields.py` with `--refresh-cache`.

## Data Flow

![Solutions Analyzer Data Flow](graphics/data-flow-diagram.svg)

The diagram shows how data flows through the Solutions Analyzer:

1. **Online Sources** (blue) - External documentation and APIs:
   - Azure Monitor docs provide table metadata (categories, transformation support, basic logs eligibility)
   - Microsoft Sentinel docs provide lake-only ingestion and DCR support status
   - Azure Marketplace API checks solution publication status

2. **Local Sources** (green) - Azure-Sentinel repository:
   - `Solutions/` folder with connectors, content items, and parsers
   - `Parsers/` folder with legacy (pre-Solutions) parsers
   - `Parsers/ASim*/` folders with ASIM normalization parsers
   - Top-level standalone content directories

3. **Scripts** (orange) - Python processing:
   - `collect_table_info.py` fetches and caches online table metadata
   - `collect_asim_fields.py` collects ASIM field definitions from documentation, tester, and physical table schemas
   - `map_solutions_connectors_tables.py` analyzes local sources and generates CSVs and local per-table field maps
   - `generate_connector_docs.py` produces markdown documentation
   - `generate_interactive_docs.py` produces interactive HTML index (`index.html`) and converts markdown pages to styled HTML entity pages
   - `generate_asim_browser.py` produces the interactive ASIM Schema Browser (`asim-browser.html`)

4. **Outputs** (purple) - Generated artifacts:
   - CSV files with structured data for analysis
   - Markdown documentation for browsing
   - Interactive HTML index with filterable, sortable DataTables.js tables
   - ASIM Schema Browser with per-schema field and parser tables
   - HTML entity pages served via GitHub Pages (also works locally via `file://`)

## Override System

All three scripts support an override system that allows you to modify field values based on pattern matching. The override file (`solution_analyzer_overrides.csv`) uses regex patterns to match entities and set field values.

**Data-related overrides** (used by `map_solutions_connectors_tables.py` and `collect_table_info.py`):
- Set `collection_method` to AMA for specific tables (e.g., Syslog, CommonSecurityLog)
- Assign `category` to tables based on naming patterns (e.g., all AWS* tables → AWS)
- Set `support_tier` for tables based on their associated solutions

**Synthetic connector overrides** (used by `map_solutions_connectors_tables.py`):
- Define connectors that have no discoverable definition files in the repository (e.g., SAP Docker agent)
- See [Synthetic Connector Overrides](script-docs/map_solutions_connectors_tables.md#synthetic-connector-overrides) for details

**Documentation-related overrides** (used by `generate_connector_docs.py`):
- Add `additional_information` sections with curated documentation links to table, connector, or solution pages

See the script documentation for details:
- [Override System - data fields](script-docs/map_solutions_connectors_tables.md#override-system) (canonical reference)
- [Override System - table info](script-docs/collect_table_info.md#override-system)
- [Documentation Overrides - additional_information](script-docs/generate_connector_docs.md#documentation-overrides-and-additional-information)
- [Filter-field attribution rules (`filter_field_resolution.yaml`)](script-docs/filter_field_resolution.md) — companion user-editable config that decides which table a shared-name KQL predicate is attributed to.

---

## Version History

### v9.17 - KQL input fields on artifact pages

**Table usage and content sources:**
- Show **Fields Used** per table on content, parser and ASIM parser pages without changing published CSV or Kusto schemas.
- Replace the Defender content provenance section with a **Source** link to the original item for conversions only. **GitHub** links to the current item. Remove Evidence State from content pages without removing the underlying evidence.

### v9.16 - Staged Kusto snapshot refresh

**Analyzer imports:**
- Validate all 15 CSVs before ingestion, preview the additive content schema rollout offline, and verify staged and live rows without dropping analyzer tables or replacing their mappings. See the [migration and recovery guide](script-docs/upload_to_kusto.md).

### v9.15 - Embedded ASIM schema browsing

**Primary ASIM navigation:**
- Move the restored ASIM schema fields, canonical entity/logical-type references, and Fields/Parsers subtabs into the existing interactive `index.html#asim` view. Schema selection defaults to **All**, composes with table search/filtering, keeps parser detail links in the primary analyzer, and retains `asim-browser.html` only as a legacy compatibility output.
- Make ASIM schema-tab and Fields/Parsers badges follow the active view and selected schema using the exact rendered table populations, while keeping supporting `Common` field definitions separate from standalone schema rows.

**Content type labels:**
- Use plural labels for all Content subtabs and display the two Defender-sourced categories as **ISOC Customer Detections** and **ISOC Workbooks**, while retaining the stable raw `custom_detection` / `defender_workbook` identifiers used by filtering and data contracts.

**Display list separators:**
- Normalize whitespace for known list-valued Markdown/HTML fields such as solution categories and MITRE tactics at render time, producing readable comma-space separators without changing the raw CSV/source values.

**ASIM forced refresh reliability:**
- Make explicit `asim` and `all` refreshes fail on collector errors, validate and stage the complete ASIM field-data output before replacing existing generated files, and preserve network-free `all-offline` behavior while still refreshing local ASIM parser inventory.

### v9.14 - Workbook counterparts and listing descriptions

**Workbook relationships and descriptions:**
- Link same-basename solution/top-level workbook companions when their extracted query sequences match exactly but their full parsed JSON differs, with reciprocal, explicitly nonidentical relationship evidence while preserving both records.
- Carry a supported description from the related legacy workbook catalog only when the relationship evidence is established and the solution workbook has no explicit description, and record the description source in `content_items.csv`.
- Render workbook descriptions in the content-type and solution workbook listing tables and label query-equivalent companion links without presenting them as exact JSON copies.

### v9.13 - Hybrid Sentinel and Defender content modeling

**Additive XDR inventory and evidence:**
- Inventory `custom_detection` and `defender_workbook` source artifacts with logical/instance identities, versions, tenant query/resource scope, recursive KQL extraction, conversion provenance, and explicit repository/manifest/package/catalog evidence states while preserving the original `content_items.csv` column-order prefix and `is_published` semantics.
- Emit `content_dependencies.csv` for normalized connector, data type, workload, workspace-function, and source-content edges; reconcile package installation payloads and content-template registrations without double-counting.
- Render Defender content types and evidence in static/interactive documentation and register the new CSV with the uploader contract. Adding columns and the new table still requires a deliberate additive server schema/mapping rollout; the existing strict weekly publication path must not be used to bypass that migration.

**Ordinary workbook identity and documentation:**
- Enrich legacy `Workbooks/` inventory from `WorkbooksMetadata.json` without replacing explicit workbook or solution metadata, and retain the complete catalog object in additive content-item output.
- Match only full parsed-JSON-identical ordinary workbooks across top-level and solution locations, retain every matching solution record, attach every alternative top-level GitHub source to those records, and keep renamed nonidentical, query-equivalent-only, and Defender-platform artifacts separate.
- Render legacy catalog metadata, alternative source links, and the correct table mappings on static workbook pages; source-file identity now remains stable when GitHub-only items receive synthetic display labels.

**Content and ASIM subnavigation:**
- Add data-driven second-level Content type and ASIM schema tabs, defaulting to **All** and composing with global, column, and click-to-filter state. Hybrid `custom_detection` and `defender_workbook` records remain visible when present.
- Generate and link the ASIM schema browser from the normal interactive-docs pipeline; restore canonical field, schema, entity, logical-type, and Microsoft Learn reference access from the CSV-backed browser and expose it from both HTML and Markdown navigation.

### v9.12 - Published documentation endpoints and schema compatibility

**Documentation collector recovery:**
- Fetch the Azure Monitor category, feature, and individual table references through Microsoft Learn's published Markdown endpoints, replacing the retired GitHub raw table URLs. Recover extensionless category links, multi-category memberships, and resolved column schemas; reject incomplete full-details catalogs instead of publishing partial table data.
- Fetch Defender XDR and Microsoft Sentinel references through Microsoft Learn's published Markdown endpoints instead of unavailable public GitHub raw sources. Validate Markdown response types before caching.
- Restore the Sentinel tables/connectors capability matrix and normalize escaped underscores in custom table names without shifting empty capability cells.
- Discover ASIM schemas from both legacy and current catalogs, preserving the canonical schema name, version, event/entity classification, and extensionless documentation links. Restore case-insensitive entity discovery and common-field references.
- Preserve alias targets when published Markdown renders same-page links as plain field names, excluding examples and conditional prose from extracted targets.

### v9.11 - Parser/table discovery, mapping accuracy, and consolidated table feature reference

**Unifying ASIM parser deduplication and dual-variant parser pages:**
- Unifying (union) parser deduplication now happens at **CSV generation** in `map_solutions_connectors_tables.py` (root cause), not just in the display layer: `asim_parsers.csv` no longer emits a separate row for the `im`/`vim` (filtering) variant of each unifying parser, keeping only the `ASim` (parameter-less) row. The dropped variant is preserved on the surviving `ASim` row via two new columns, `filtering_parser_name` and `filtering_equivalent_builtin`. Pairing is by `(schema, action)` so the irregular `RegistryEvent` and three-way `ProcessEvent` (base/Create/Terminate) cases pair correctly.
- The ASIM parser listings (interactive `index.html` ASIM tab and the static `asim/asim-index.md`) therefore list only the `ASim` variant per schema; the prior display-layer dedup filters are now defensive no-ops.
- Each ASIM parser detail page still reflects **both** variants in its Parser Information table — the parameter-less `ASim` parser and the filtering `im`/`vim` parser (workspace names and built-in function names) — now read directly from the new CSV columns instead of a substitution lookup.
- Source parser listings are unchanged (already a single `ASim` parser each); only unifying parsers were duplicated.
- Index summary and per-schema counts now report actual parser counts (e.g., "N source parsers and M unifying parsers") instead of the previous, now-inaccurate "parser pairs" wording.

**Categoryless Azure Monitor table detection (`tables_reference.csv`, `tables.csv`, table pages):**
- `collect_table_info.py` previously derived `source_azure_monitor` only from the Azure Monitor [tables-category](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables-category) page, which groups tables by category and therefore **omits tables published without a category** (e.g. `ApiManagementGatewayLlmLog`). Those tables were wrongly flagged `source_azure_monitor=No` with an empty `azure_monitor_doc_link`, which suppressed their Azure Monitor reference link and made the table page's "Schema References" section fall back to the generic data-source reference (the reported "incorrect schema link").
- The collector now also flags any table present in the Azure Monitor [tables-features](https://learn.microsoft.com/en-us/azure/azure-monitor/reference/tables-features) reference (`source_feature_support`) — which lists **every** Azure Monitor Logs table, including categoryless ones — but not yet marked `source_azure_monitor`, correcting the flag/link **in-memory before writing `tables_reference.csv`** so `map_solutions_connectors_tables.py` consumes the corrected values directly. Because that page is already fetched for feature-support enrichment, this needs no extra network call. This re-flagged 48 categoryless Azure Monitor tables (API Management LLM logs, Data Factory Airflow/SSIS logs, Entra Domain Services DNS audit tables, etc.), which also lets their `source_azure_monitor` collection-method fallback (Azure Diagnostics) and correct schema-reference link fire.
- The table page "Schema References" section now surfaces the table-specific Azure Monitor / Defender XDR reference page ahead of (and in place of) the generic fallback when a specific reference exists.

**Solution publication status uses authoritative solution metadata (solution pages, static index, statistics, interactive `index.html`):**
- Solution publication status is now derived from the solution's own marketplace metadata (`is_published` / `solution_is_published`) instead of the first connector's `is_published`. Previously a marketplace-published solution (e.g. `Agari`) was shown as **Unpublished** whenever one of its connectors happened to be unpublished. This applies to the static solution pages/index/statistics (`generate_connector_docs.py`) and the interactive `index.html` Solutions tab (`generate_interactive_docs.py`). Connector-level publication status (Connectors tab) is intentionally unchanged.

**Code review follow-ups (minor):**
- Corrected the `get_schema_references()` mapping comment to state exact table-name matching (prefix matching was never implemented).
- The categoryless Azure Monitor schema-reference fallback URL now includes the `/en-us/` locale segment, matching the other Microsoft Learn links.
- `connector_history.py` `find_connector_objects()` now mirrors the mapper for ARM-variable publishers (relabels them `Unknown (ARM variable)`) and retains `publisher` in the returned object; its docstring was clarified accordingly.

**Ingestion API pipe-escaping on connector pages (`connectors` pages):**
- Multi-value `ingestion_api` values (pipe-joined, e.g. `Log Ingestion API|Undetermined`) are now split into one Markdown link per API and joined with an escaped ` \| ` so they render correctly in the connector page table instead of breaking the Markdown table layout (`get_ingestion_api_link()` now escapes `|`, matching `get_collection_method_link()`), and the pipe-joined reason text is rendered with `; ` separators.

**Parser names no longer surface as phantom tables:**
- Content mappings that contain a known parser function name instead of a physical table now resolve that parser recursively to its underlying tables before the mapping and table CSVs are written. The rewritten mapping records the originating function in `source_parser`.
- The resolver preserves genuine tables that share a parser name, including `*_CL` custom logs, self-referential parsers, and tables documented by Azure Monitor or Defender XDR. Parser functions with no physical-table expansion are removed rather than emitted as empty phantom table pages.

**Table feature source migration (`collect_table_info.py`):**
- Switched the table feature source from the retired standalone articles to the consolidated [Azure Monitor Logs table feature support](https://learn.microsoft.com/azure/azure-monitor/reference/tables-features) reference. This single matrix (Basic / Aux / DCR / API columns) replaces `tables-feature-support` (transformations), `basic-logs-azure-tables` (Basic plan), and the Logs Ingestion API supported-tables list that was removed from the `logs-ingestion-api-overview` article.
- `supports_transformations`, `basic_logs_eligible`, and `ingestion_api_supported` are now resolved to a definitive `Yes`/`No` for every table, since the consolidated page lists all tables and treats a blank cell as "not supported" (previously the transformations page only listed supported tables, and the Ingestion API list depended on an article section that no longer exists).
- New: the reference's **Auxiliary / Lake** column now enriches `lake_only_supported` for tables not covered by the Sentinel connectors reference (Auxiliary and lake-only ingestion are the same capability), giving more complete lake-only coverage.
- Updated the `source` deep-links on generated table pages (feature-support and Ingestion API) to the consolidated reference, plus the data-flow diagram and script/CSV docs.

**Defender XDR schema parsing fix (`collect_table_info.py`):**
- Restored the `parse_defender_xdr_schema` function definition, whose `def` header had been dropped (leaving its body as unreachable dead code). The `parse_defender_xdr_schema` call therefore raised `NameError`, was swallowed by the surrounding `try/except`, and silently produced **zero** Defender XDR tables — so `source_defender_xdr` tables and their column schemas were missing from `tables_reference.csv` / `la_table_schemas.csv`. XDR tables (≈64) are collected again.

**Documentation coverage and repository cleanup:**
- Documented the previously-unlisted `playbook_connectors.csv` mapper output in the `map_solutions_connectors_tables.py` output list, the CSV reference index, and the README pre-generated files section.
- Removed three research-only generated artifacts and their generation code: `connector_table_ingestion.csv` (from `map_solutions_connectors_tables.py`) and `asim_extraction_failures.csv` / `asim_fields_summary.md` (from `collect_asim_fields.py`, along with the now-obsolete `--no-report` flag).
- Removed the ad-hoc `automation/daily-solution-analyzer-upload-function/` Function App and the stale, unreferenced `solutions_with_connectors.csv` from the repository.

### v9.10 - Schema reference documentation links for table pages

**Schema references section added to table documentation:**
- Each generated table page now includes a "Schema References" section with official Microsoft Learn documentation links for field/column information.
- **Specific schema documentation** is provided for well-documented tables (e.g., SecurityAlert for security alerts, DnsEvents/DnsInventory for DNS via AMA) with dedicated reference pages.
- **General data source schema reference** is provided for all other tables as a fallback.
- The mapping is configurable via the `TABLE_SCHEMA_REFERENCES` dictionary in `generate_connector_docs.py`, allowing easy addition of new table-specific references.
- Current mappings include:
  - `SecurityAlert` → [Security Alert Schema](https://learn.microsoft.com/en-us/azure/sentinel/security-alert-schema)
  - `DnsEvents`, `DnsInventory`, `AMA_DNS` → [DNS AMA Fields Reference](https://learn.microsoft.com/en-us/azure/sentinel/dns-ama-fields)
  - All other tables → [Data Source Schema Reference](https://learn.microsoft.com/en-us/azure/sentinel/data-source-schema-reference) (general reference)
- Schema References section appears in the Table of Contents for easy navigation.

### v9.9 - In-solution override flag for misclassified published connectors

**Internal Sentinel table suppression for connector mappings:**
- `map_solutions_connectors_tables.py` now suppresses connector→table mapping edges for tables classified as internal in `tables_reference.csv` (`category` includes `Internal` or `collection_method` is `Internal`).
- This prevents false ingestion attribution caused by connector status/health queries that reference internal Sentinel tables (for example `SecurityAlert`, `SecurityIncident`) without actually ingesting into them.
- TI tables remain intentionally allowlisted for connector attribution: `ThreatIntelIndicators`, `ThreatIntelObjects`, and legacy `ThreatIntelligenceIndicator`.
- Suppressed edges are logged in `solutions_connectors_tables_issues_and_exceptions_report.csv` with reason `internal_table_excluded`.

**Connectors with all tables filtered out no longer drop their solution from the index (`solutions_connectors_tables_mapping.csv`, `solutions-index.md`, `index.html`):**
- The mapper now **always** emits a placeholder mapping row when a connector produces zero table rows, regardless of *why* (no table tokens, parser-only tokens, failed table-name validation, or a `reported_table_exclusions` override). Previously only the `no_table_definitions` case kept a row; the other three drop reasons (`table_detection_failed`, `parser_tables_only`, `partial_parser_tables`) discarded the connector entirely. When such a connector was a solution's **only** connector, the whole solution vanished from the mapping CSV and therefore from `solutions-index.md` — even though its detail page was still generated. This regressed SlashNext, whose sole Function App connector (`SlashNextFunctionApp`) only references `AzureDiagnostics`/`AzureMetrics` health tables that the v9.9 `reported_table_exclusions` override drops.
- Both doc generators now **seed the index from the union of the mapping CSV and `solutions.csv`** as a safety net: any solution present in `solutions.csv` but absent from the mapping CSV is added with an empty-connector placeholder row so it can never be silently dropped from `solutions-index.md` (`generate_connector_docs.py`) or the interactive `index.html` (`generate_interactive_docs.py`). The placeholder carries an empty `connector_id`, so it adds no phantom connector to the connectors index.

**Marketplace double-prefix publish-status fix (`solutions.csv`):**
- `check_marketplace_availability()` now builds the marketplace legacy ID via `_build_legacy_id()`, which uses `offerId` as-is when it is already prefixed with `<publisherId>.` instead of blindly forming `<publisherId>.<offerId>`. Some `SolutionMetadata.json` files store the full legacy ID in `offerId` (e.g. `azuresentinel` + `azuresentinel.trendmicrocas`, `squadratechnologies` + `squadratechnologies.secrmmsentinel`). The previous logic produced a double-prefixed ID (e.g. `azuresentinel.azuresentinel.trendmicrocas`) that 404s, so those published solutions (Trend Micro Cloud App Security, Squadra Technologies SecRmm) were wrongly reported as `mp_is_published=false`. The marketplace cache key uses the same helper so cache hits match the API ID.

**Marketplace filter-query fallback for republished offers (`solutions.csv`):**
- When the direct legacy-ID lookup 404s, `check_marketplace_availability()` now retries via a catalog `$filter` query keyed by `offerId` (new helper `_query_marketplace_by_offer_id()`), mirroring the official packaging flow in `.script/package-automation/catalogAPI.ps1`. The filter is scoped to Sentinel offers (`categoryIds` eq `AzureSentinelSolution` or `keywords` contains the Sentinel keyword GUID) and matches `offerId` exactly. This recovers solutions that were **republished under a different `publisherId`** than the one stored in `SolutionMetadata.json` (e.g. Zscaler Internet Access: `zscaler.zscaler_zia` → live `zscaler1579058425289.zscaler_zia`), so they are no longer mis-reported as `mp_is_published=false` and no longer need a per-solution `is_published=true` override. The fallback only *adds* recovery on a 404 — it never flips a published solution to unpublished. Solutions whose **`offerId` itself changed** in the marketplace (not just the publisher) are still reported unpublished and require a `SolutionMetadata.json` `offerId` correction.

**Marketplace lookup-key overrides for renamed offers / metadata-less folders (`solutions.csv`):**
- `Solution`-scoped `solution_publisher_id` and `solution_offer_id` overrides are now applied to each solution **before** the marketplace availability check, redirecting *what* the public catalog API looks up rather than hard-coding the published verdict. This is the preferred fix when a solution ships under a different marketplace offer than its repo `SolutionMetadata.json` records — a renamed/re-published offer, a publisher hand-off, or a repo folder that carries no `SolutionMetadata.json` at all (e.g. Farsight DNSDB → `domaintoolsllc….farsight-dnsdb`, Synack → `synackinc….synack-sentinel-integration`). Because the published flag is then derived from the live public catalog, it self-corrects on future marketplace changes instead of being frozen by a blanket `is_published=true` override. The mapper still consults **only** the public marketplace catalog and never the authenticated Content Hub APIs. The standard solution-override pass continues to run later in the pipeline; this earlier pass narrowly targets the two lookup-key fields so marketplace status is resolved against the corrected offer id.

**Removed all blanket `is_published=true` solution overrides (data only):**
- Eliminated the ~430 `Solution,…,is_published,true` override rows from `solution_analyzer_overrides.csv`. The combination of `_build_legacy_id()` (double-prefix fix), the `offerId` filter-query fallback, and the pre-check lookup-key redirects now resolves published status directly from the live public catalog for the vast majority of these solutions, so the blanket overrides were redundant. The remaining mismatches were verified against the public marketplace catalog and replaced with 11 `solution_publisher_id` / `solution_offer_id` lookup-redirect override pairs (Barracuda WAF, BitSight, Farsight DNSDB, Intel471, Lumen Defender Threat Feed, SailPointIdentityNow, SecurityScorecard Cybersecurity Ratings, Semperis Directory Services Protector, Synack, Egress Iris, OneIdentity). Solutions confirmed genuinely unpublished/superseded in the catalog now report `is_published=false` from live data rather than being masked. Net effect: connector/solution publish status is fully marketplace-authoritative and self-correcting, with no frozen verdicts.


- Added a computed `category_primary` column that maps each table to a closed reporting taxonomy — `Cloud`, `Endpoint`, `Syslog/CEF`, `3rd Party (SaaS)`, `Defender`, `ASIM`, `Internal`, `Unknown` — alongside the raw `category` string (kept unchanged for traceability). Two diagnostic columns mirror the `collection_method` family: `category_source` (provenance) and `category_candidates` (all distinct taxonomy values produced, ordered by precedence).
- Resolution combines **strong** signals (ASIM name prefix, `source_defender_xdr`, mapped doc-category tokens such as `AWS`/`GCP`/`Crowdstrike`/`Entra`/`MDE`/`Normalized`/`Syslog/CEF`) using a deterministic combo precedence (`Internal` > `Defender` > `ASIM` > `Endpoint` > `Syslog/CEF` > `3rd Party (SaaS)` > `Cloud` > `Unknown`), so combos like SigninLogs resolve to `Cloud` rather than `Defender`. **Weak** fallbacks (cross-derive from `collection_method`, `resource_types` → `Cloud`, and `_CL` chains) fire only when no strong signal exists.
- `_CL` custom-log tables are categorized via their feeding connectors' vendor/product (→ `3rd Party (SaaS)`) or, absent that, the feeding **solution's publisher tier** (partner/community/developer → `3rd Party (SaaS)`; Microsoft → `Cloud`). Solution-private storage tables are forced to `Internal`. `category_primary` is overridable via `Entity=Table, Field=category_primary` rows in `solution_analyzer_overrides.csv`.

**`solution_categories` fix (`solutions.csv`):**
- The `solution_categories` column now lists the actual domain/vertical **values** from `SolutionMetadata.json` (e.g. `Security - Threat Protection`) instead of the JSON key names (`domains`, `verticals`).

**ARM-expression table-name filter (`tables.csv`):**
- `is_true_table_name()` now rejects ARM-template expressions captured as literal table names (strings starting with `[` or containing `parameters(`/`variables(`), so placeholders like `[parameters('PlaybookName')]_CL` and `[variables('Sentinel_LogName')]_CL` no longer leak into `tables.csv` as bogus `_CL` rows. Previously these passed the `_CL`-suffix check and were emitted as real tables.

**Connector table-source precedence and DCR normalization fixes (`connectors.csv`, `solutions_connectors_tables_mapping.csv`):**
- Companion files are now authoritative for table mapping: `*_Table.json` / `*_DCR.json` are applied first, query analysis runs only when companion files are absent, and `dataTypes` is now a fallback source (instead of Priority 0). This avoids over-trusting UI declarations when explicit DCR/table companion files are present.
- DCR extraction now treats `outputStream` as authoritative destination-table signal and uses `streams` only as fallback when `outputStream` is missing. This prevents input stream declarations from being misreported as extra ingested tables (for example Zscaler `nss_*` helper streams alongside `CommonSecurityLog`).
- `dataTypes` fallback extraction now expands placeholders (for example `{{graphQueriesTableName}}`) before resolving table tokens, improving coverage for connectors that parameterize table names in the UI config.

**Override-driven "discovered" corrections (data only):**
- Added `not_in_solution_json=false` overrides for three published connectors that the mapper flags as "discovered" because of source-side gaps in their solutions: `MailGuard365` (solution has no `Solution_*.json` data file), `CiscoMerakiNativePoller` (absent from the `Data Connectors` list in `Solution_CiscoMeraki.json`), and `Pathlock_TDnR` (legacy root `Pathlock_TDnR.json` collides with the CCP definition in `Pathlock_TDnR_PUSH_CCP/` that the solution actually references). The overrides are an interim accuracy fix; the underlying solutions still need upstream correction (tracked in the reports folder).
- Documented `not_in_solution_json` as an overridable connector field in the override-system reference.

### v9.8 - Artifact deep-links, connector/table accuracy, Learn deep-links, and faster HTML generation

**New artifact deep-link CSV + Kusto upload:**
- `generate_connector_docs.py` now emits `artifact_doc_links.csv` (one row per generated page, with markdown/HTML relative and site-relative link paths for external deep-linking). `upload_to_kusto.py` uploads it to `solution_analyzer_artifact_doc_links` in `--solution-analyzer` mode.

**Connector discovery & publishing accuracy (mapper):**
- Skip full *solution-package* ARM templates in `Data Connectors` folders (detected by a `contentPackages` resource), removing phantom connectors such as `OktaSingleSignOn(usingAzureFunctions)`. Reason: `solution_package_template_skipped`.
- Treat companion `*_Table.json` / `*_DCR.json` files as ground truth for ingested tables and skip query analysis when present — e.g. Okta `OktaSSOv2` now maps only to `OktaV2_CL` instead of also picking up legacy `Okta_CL`.
- Treat the solution definition (`Solution_*.json`) as authoritative for publishing: connectors found only by folder scan are retained but marked `is_published=false` (reason `connector_not_in_solution_definition`) instead of dropped, removing orphaned leftovers like Okta `OktaSSO_Polling` from the published count. URL-encoded file names are now decoded before matching, so connectors with spaces/parentheses (`CEF AMA.json`, `Windows Firewall.json`, etc.) are no longer misflagged.
- Adopt non-standard solution definition file names via a shape-based fallback (`Solutions_AzureDataLake.json`, `CTM360.json`, `OpenSystems_Solution_Input.json`, `Solutions_PrancerLogIntegration.json`), so their connectors are correctly recognised as In-Solution.
- The canonical `connectors.csv` record is now flagged `not_in_solution_json=false` whenever the connector is documented in **any** source file (fixes false "discovered" labels on `1Password`, `Onapsis`, `SAPLogServ`, `Pathlock_TDnR`, `ThreatIntelligenceUploadIndicatorsAPI`).
- Deduplicate intra-file azuredeploy phantom connectors (e.g. Cisco Meraki's literal + generated rows collapse to one; reason `azuredeploy_duplicate_skipped`).
- Fix issues-report crash on unparseable connector JSON (`connector_file` → `relevant_file` key).

**Microsoft Learn deep-links on connector pages:**
- The mapper fetches the canonical [`data-connectors-reference`](https://learn.microsoft.com/azure/sentinel/data-connectors-reference) page once per run (cached), extracts its anchors, and matches each connector by display-name slug, adding a `learn_doc_url` column to `connectors.csv` rendered as a "Microsoft Learn" row on connector pages. Expanded slug/anchor heuristics (Learn-anchor slugify flavour, qualifier-suffix iteration, `[Deprecated]`/`[Recommended]`/`[Preview]` stripping, trailing `-v\d+` handling) lift the match rate from 266/615 (43%) to 360/615 (59%).

**Connector detail pages show companion DCR files:**
- New `dcr_definition_files` column on `connectors.csv` (from `*_DCR.json` / `dcr.json` companions) renders a dedicated **DCR Definition Files** row. DCR URL association now also accepts entries exposing the id as `id` (fixes missing DCR links for CCF connectors such as Dragos).

**Collection-method classification fix:**
- Generic `Azure Function` is dropped from `collection_method` when a connector is also classified as `Azure Function (TI Upload API)`, removing noisy composite labels like `Azure Function (TI Upload API)|Azure Function`.

**ASIM badge sizing fix:**
- ASIM badge/icon `<img>` tags now use inline `style` sizing instead of the `height` attribute, so the published site's `img { height: auto }` rule no longer renders badges at native (page-filling) size.

**ASIM/table collectors - fix 404 after Sentinel docs repo migration:**
- `collect_asim_fields.py` and `collect_table_info.py` now fetch Sentinel docs from `MicrosoftDocs/defender-docs` (`public` branch) instead of the retired `MicrosoftDocs/azure-docs` path, restoring ASIM and table-reference collection (2045 schema fields, 53 entity fields, 22 logical types, 18 vendors / 46 products).

**Markdown → HTML conversion is ~8× faster:**
- `_generate_html_pages` in `generate_interactive_docs.py` parallelises per-file conversion across CPU cores (`ProcessPoolExecutor`) and prefers [`mistune`](https://pypi.org/project/mistune/) v3 (falling back to Python-Markdown), cutting the HTML stage from ~520 s to ~64 s on the current corpus. Worker count defaults to `min(cpu_count, 8)`, overridable via `SA_HTML_WORKERS`. New optional install: `pip install mistune`.

**Script documentation updates:**
- Updated script docs and per-CSV reference pages for the new CSV output, uploader table, solution-package-template skip, DCR/Table companion-file table-source priority, definition-file-authoritative publishing, non-standard definition-file fallback, canonical attribution rule, and intra-file azuredeploy deduplication.

### v9.7 - Logic Apps Index, Filter-Field Coverage, and Collection-Method Refinements

**Logic Apps connector index:**
- New top-level Logic Apps section (`logic-apps/logic-apps-index.md` plus per-connector pages) listing every managed connector, custom connector, and built-in action type referenced by playbooks across all solutions, with playbook count, solution count, and links to the corresponding Microsoft Learn page when one exists.
- Each per-connector page lists every playbook using the connector and the solution it belongs to.
- Connector / action names rendered on playbook content pages and on the Statistics page link to the corresponding Logic Apps page. A "🔌 Logic Apps" entry is added to the markdown navigation strip and the interactive `index.html` navbar.
- Microsoft Learn URLs for managed connectors are resolved dynamically and cached in `.cache/connector_learn_urls.json`.

**Built-in Logic App action telemetry:**
- The mapper now records `Http`, `Function`, `Workflow`, and `ApiManagement` actions as `api_kind=builtin` rows in `playbook_connectors.csv`, alongside the existing managed/custom rows. A new `parameters` column captures each action's parameter block (method, uri, body, path, headers, queries).

**Schema-driven filter-field extraction:**
- The `filter_fields` / `content_filter_fields` columns now capture selection-criteria predicates well beyond the original whitelist of column names. A schema-driven pass extracts any where-predicate whose field is either a documented column of a referenced table (looked up against the Azure Monitor / Defender XDR docs and ASIM field catalogs) or a column defined earlier in the same query via `| extend`. Applies uniformly to connectors, parsers, ASIM parsers, and content items.
- When a connector's query is just a vendor parser-function call (e.g. `ClarotyEvent`, `CiscoSEGEvent`, `IllumioCoreEvent`), the connector now inherits the parser's selection-criteria predicates onto its own `filter_fields` instead of appearing as unfiltered.
- CCF v3 (`connectorDefinition` envelopes and ARM templates) and both `connectivityCriteria` / `connectivityCriterias` spellings are now read by the query extractor, so CCF v3 connectors produce `filter_fields` like other generations.
- Deprecated connectors are no longer dropped from `associate_connectors_to_items`; they still appear in `associated_connectors` of any parser or content item whose selection criteria they satisfy.

**Per-CSV reference documentation:**
- New `script-docs/csv/` folder with one reference page per CSV file — what each file contains, how it's produced, use cases, full column reference, and links to related CSVs. See [`script-docs/csv/README.md`](script-docs/csv/README.md).

**Table-level `collection_method` resolution:**
- Tables now inherit a `collection_method` from their feeding connectors when there is exactly one distinct informative method across all connectors that ingest the table. Intrinsic values from `tables_reference.csv`, the `source_defender_xdr=Yes` flag (→ `Defender`), and the `Azure Resources` category (→ `Azure Diagnostics`) still take precedence.
- ASIM tables (any table whose name starts with `ASim`) short-circuit to `Various`, since ASIM is a normalization layer that aggregates events from many heterogeneous sources.
- When a table is fed by both published (marketplace) and unpublished connectors with different methods, only the published connectors' methods are considered for inference.
- Connector `collection_method` values are split on `|` before set comparison, so a connector that declares e.g. `CCF|Azure Function` no longer blocks back-propagation.
- When feeding connectors disagree but the disagreement is a known generation overlap, ordered precedence rules collapse to a single winner: `{AMA, MMA} → AMA`, `{CCF, CCF (Legacy)} → CCF`, `{Azure Function, CCF} → CCF`.
- Tables in the Entra / Intune / Graph categories, or whose `resource_types` indicate a tenant-scoped diagnostic setting, are now classified as `Azure Diagnostics` and override any connector-inferred `Native` — fixing tables fed by `AzureActiveDirectory` / Entra connectors that were previously misclassified `Native`.
- `SecurityAlert` and `SecurityIncident` are now explicitly classified as `Internal` (they are populated by Sentinel itself; the `MicrosoftThreatProtection` connector's ARM `dataTypes` block erroneously claims them).

**New diagnostic columns in `tables.csv`:**
- `collection_method_source` — how the value was resolved (`asim_table`, `tables_reference`, `source_defender_xdr`, `category=Azure Resources`, `connector`, `connector_published_only`, `connector_precedence(...)`, `tenant_diagnostics(...)`).
- `collection_method_candidates` — the distinct atomized methods seen across feeding connectors.
- `feeding_connector_ids` — every connector that ingests the table, for traceability.

**Diagnostic CSVs consolidated:**
- The standalone `table_method_conflicts.csv` and `table_method_ambiguities.csv` outputs (and their CLI flags) have been removed. Both classes of finding now appear as rows in `solutions_connectors_tables_issues_and_exceptions_report.csv` with `reason=table_method_conflict` or `reason=table_method_ambiguity`; the `details` column carries the per-method connector breakdown.

**Connector collection-method classification fixes:**
- The pattern previously labelled `REST Pull API` is renamed to `REST Push API`. The connectors it identifies push into Sentinel via the Azure Monitor HTTP Data Collector API or the Logs Ingestion API (DCR/DCE), not pull. CCF `RestApiPoller` (genuinely pull) remains classified as `CCF`.
- The sibling-ARM-template scan no longer adds `Azure Function` to a connector that already classifies as `CCF` / `CCF Push` / `CCF (Legacy)`. CCF v2's ARM-template Function App is the codeless-platform poller runner — internal orchestration, not a customer-facing collection mechanism. API and per-table attribution from the ARM scan are still recorded.

**User-editable filter-field attribution (`filter_field_resolution.yaml`):**
- The dispatch table that decides which Sentinel table a KQL where-predicate is attributed to (when a column name is shared across multiple tables — e.g. `EventID` on `Event` / `SecurityEvent` / `WindowsEvent`, `ResourceProvider` on `AzureActivity` / `AzureDiagnostics`) is now an external YAML config instead of being hard-coded in Python.
- Supports five rule types — `direct`, `gated`, `priority`, `any_of` (with optional `prefer_local`), and `prefix` (via named `prefix_groups`) — plus an optional `skip_flag` for context-dependent suppression (e.g. skipping `EventVendor` / `EventProduct` inside ASIM parsers).
- Editing the YAML changes filter-field attribution on the next mapper run with no code changes and no cache invalidation needed. Full reference: [`script-docs/filter_field_resolution.md`](script-docs/filter_field_resolution.md).
- Connector and table `collection_method` overrides previously hard-coded in Python have been migrated to `solution_analyzer_overrides.csv`, giving a single editable source of truth alongside the existing per-entity overrides.

### v9.6 - ASIM Field Collection & Schema Browser

**ASIM Field Collection:**
- New `collect_asim_fields.py` script collecting ASIM field definitions from three sources: Microsoft Learn documentation, ASimTester.csv, and physical table schemas (`table_schemas.csv`)
- Merges fields by `(schema, field_name)` key with deduplication — tester/physical columns only populated when values differ from documentation
- New output CSVs: `asim_fields.csv` (2445 fields across 13 schemas), `asim_entity_fields.csv`, `asim_logical_types.csv`, `asim_vendors_products.csv`
- `--force-refresh=asim` (or `all`) now automatically re-runs `collect_asim_fields.py` with `--refresh-cache`, mirroring the existing `tables` → `collect_table_info.py` pattern

**ASIM Schema Browser:**
- New `generate_asim_browser.py` script producing an interactive ASIM Schema Browser (`asim-browser.html`)
- Browser has primary tabs for each ASIM schema, with sub-tabs for Fields (interactive DataTable) and Parsers
- Visual style matches the main `index.html` interactive index, with links to entity documentation pages

### v9.5 - Extended Marketplace Data & Content Count Split

**Extended Marketplace Data Collection:**
- Expanded Azure Marketplace API integration from 2 fields (`is_published`, `marketplace_url`) to 19 `mp_*` fields in `solutions.csv`
- New fields include: display name, summary, publisher name, preview/stop-sell status, creation/modification dates, categories, keywords, popularity score, user ratings, pricing model, and Microsoft product flag
- Cache format changed from CSV (`marketplace_availability.csv`) to JSON (`marketplace_data.json`) with automatic migration of old cache
- Added marketplace URL row to solution documentation pages
- Combined marketplace row in connector and solution property tables uses "Rating:" and "Popularity:" labels for clarity

**Content Item Count Splitting:**
- Solution pages, statistics page, and interactive index now show separate counts for "in solution" vs "discovered" content items
- CLv1 identification footnote includes accuracy caveat (CLv1 prefixes are allowed for CLv2)
- Standardized discovered connector footnote format across all pages

### v9.4 - Interactive HTML Index

**Interactive HTML Index:**
- New `index.html` with DataTables.js providing filterable, sortable, searchable tables
- Six tabs: Solutions, Connectors, Tables, Content, Parsers, ASIM Parsers
- Per-column dropdown filters, click-to-filter, global search, and "Clear All Filters" notification bar
- Summary cards showing active/total counts for each entity type
- Entity names link to their individual documentation pages
- Collection method names link to method index pages
- Solution logos displayed in Solutions and Connectors tabs
- Navigation bar with links to static docs and statistics page
- Status badges (Active/Deprecated/Unpublished), icons for CLv1 (🔶), schema (📖), discovered (🔍)
- Content source indicators: 📦 Solution, 📄 Standalone, 🔗 GitHub Only
- Standalone content sources show solution name as plain text (not linked), matching static indexes
- Connectors tab includes all connectors (in-solution + discovered), matching connectors-index.md
- Per-tab icon legends explaining all visual indicators
- Can be run standalone or as part of `generate_connector_docs.py`
- Supports `--html-output-dir` and `--html-docs-path` for placing index.html separately from docs (e.g. repo root for GitHub Pages)
- Static markdown navigation bar (`write_browse_section`) automatically adjusts 🔍 Interactive link based on `--html-docs-path` or `--html-index-url`
- Generates `.nojekyll` alongside `index.html` to prevent GitHub Pages from running Jekyll (which breaks on `{{` in Azure deployment templates)

**HTML Entity Pages:**
- When `--html-output-dir` is set with a relative `--html-docs-path`, the generator converts every markdown entity page to a styled HTML page alongside the `.md` file
- Uses Python `markdown` library with tables, fenced code, sane lists, and toc extensions
- The `toc` extension automatically generates `id` attributes on all headings, enabling in-page anchor links (e.g. `statistics.html#connectors`)
- HTML pages share a consistent visual style (navbar, typography, responsive layout) via a shared `page.css` stylesheet
- Internal `.md` links within pages are automatically rewritten to `.html`
- Each HTML page includes a navbar linking back to the interactive index using relative paths (works both locally via `file://` and on GitHub Pages)
- Browse-bar links to static index pages (e.g. `solutions-index.html`) are rewritten to `index.html#tab` links
- `index.html` links automatically use `.html` extension when HTML entity pages are generated
- Eliminates dependency on GitHub blob view for reading entity pages — everything is served from GitHub Pages

### v9.3 - Solution Deprecation & Deprecation Dates

**Solution-Level Deprecation Detection:**
- New `is_deprecated` column in `solutions.csv` detecting solution-level deprecation from the Solution JSON `Description` field
- Detection patterns: "this integration/solution is (considered) deprecated", "this integration/solution has been deprecated"
- Deprecated solutions shown with 🚫 icon on solution pages and solutions index, with deprecation footnote
- Currently detects 4 deprecated Mimecast legacy solutions (MimecastAudit, MimecastSEG, MimecastTIRegional, MimecastTTP), all replaced by the unified Mimecast solution

**Deprecation Dates:**
- New `deprecation_date` column in both `connectors.csv` and `solutions.csv`
- Dates extracted from artifact descriptions near deprecation/retirement keywords (supports "Aug 31, 2024", "2024-08-31", markdown bold `**date**` formats)
- Deprecation date shown in connector and solution property tables in generated docs
- Both fields are overridable via the override CSV for artifacts without publicly-extractable dates

**Enhanced Connector Deprecation Detection:**
- Connector `is_deprecated` now also checks `availability.status` in the connector JSON definition (status 0 = deprecated), in addition to the existing `[DEPRECATED]` title check
- Connectors belonging to deprecated solutions now inherit the solution's deprecated status


### v9.2 - Ingestion API & Custom Log V1 Detection

**Ingestion API Detection:**
- New `ingestion_api` and `ingestion_api_reason` columns in `connectors.csv` identifying whether API-based connectors use the Log Ingestion API or HTTP Data Collector API
- Detection rules:
  1. CCF Push connectors → always Log Ingestion API (DCR-based, solution code pushes data)
  2. Azure Function connectors → Python code scanning for API-specific patterns (e.g., `LogsIngestionClient` vs `SharedKey`/`build_signature`)
  3. REST API / Custom Log connectors → JSON definition scanning for workspace key patterns (`sharedKeys`, `WorkspaceId`, `PrimaryKey`)
  4. Fallback → table column suffix heuristic (>40% type-suffix columns `_s`/`_d`/`_b` indicates HTTP Data Collector API)
  - CCF and CCF (Legacy) are excluded — their ingestion is platform-managed (Sentinel PaaS), not configurable by the connector author
- Doc generator:
  - Connector properties table includes "Ingestion API" row with link to API page
  - New "Ingestion API by Collection Method" table on methods-index.md
  - New per-API index pages (Log Ingestion API, HTTP Data Collector API, Undetermined) under methods/ with description, documentation links, statistics, and connector listings
  - New "Ingestion API" subsection on statistics page with summary and by-collection-method breakdown

**Custom Log V1 (CLv1) Detection:**
- New `is_clv1` column in both `tables.csv` and `connectors.csv` identifying tables using the legacy Custom Log V1 schema format
- Two detection rules:
  1. Column suffix heuristic — tables where >40% of non-standard columns end with type suffixes (`_s`, `_d`, `_b`, `_t`, `_g`)
  2. Connector-based inference — `_CL` tables from connectors using HTTP Data Collector API
- A connector is marked CLv1 if any of its tables are CLv1
- Doc generator:
  - 🔶 icon shown next to CLv1 tables and connectors in all index pages, solution pages, and method pages
  - CLv1 attribute shown in table and connector properties pages
  - Footnote legend explaining the CLv1 icon added to relevant pages

**Connector Association Improvements:**
- Added `Resource` filter field for AzureDiagnostics/AzureMetrics/AzureActivity tables (identifies specific Azure resource instances, similar to `ResourceProvider`)
- Added cross-field override: `CATEGORY_TO_RESOURCE_TYPE` mapping for AzureDiagnostics, allowing Category-only parsers to match ResourceType-filtered connectors (e.g., `ASimNetworkSessionAzureFirewall` now correctly associates with Azure Firewall)
- Fixed `Table(Qualifier)` pattern in `dataTypes.name` extraction: connectors with names like `Event(ThreatIntelligenceIndicator)` now correctly extract the inner qualifier as the table name when no query is available

**Table Detection Improvements:**
- Added `project-keep` and `project-reorder` to pipe block commands, preventing false table detections from wildcard field patterns like `Event*` in `project-keep` statements

### v9.1 - Connector Discovery

**Connector Discovery - mainTemplate Fallback and Synthetic Connectors:**
- New mainTemplate.json fallback: discovers connectors defined only as ARM `dataConnectorDefinitions` resources (not as standalone JSON files), resolving ARM variable references in ID/publisher fields
- New synthetic connector override system: allows manually defining connectors with no discoverable definition files (e.g., SAP Docker agent) via `synthetic_connector` entries in the override CSV
- Title-based deduplication prevents duplicates when the same connector appears in both Data Connectors files and mainTemplate.json
- Both mainTemplate and synthetic connectors are classified as "In Solutions" (not "Discovered"), since they are formally part of their solution's package
- Discovers 4 new connectors: Microsoft Dataverse, Microsoft Power Automate, Microsoft Power Platform Admin Activity (from mainTemplate), and Microsoft Sentinel for SAP (synthetic override)

### v9.0 - Discovery Source Prioritization and Table Schema Discovery

**Tables Index - Single Discovery Source:**
- "Discovered Via" column now shows a single primary discovery source per table instead of all sources
- Priority order: Connector > Content > Docs > Schema
- "Docs" combines all documentation-based sources (Azure Monitor, Defender XDR, Sentinel Tables Doc, Feature Support Doc, Ingestion API Doc)
- Tables index includes an explanation of the discovery sources and their priority hierarchy
- Tables from standalone content items (e.g., GitHub-only playbooks without a solution) now correctly discovered as "Content"
- Tables discovered only via `table_schemas.csv` now included in the index with "Schema" as discovery source
- 📖 icon on tables index for tables with schema information

**Table Pages - Documentation References:**
- Table pages now show all applicable documentation references with specific names and links:
  - Azure Monitor Tables Reference, Defender XDR Advanced Hunting Schema, Sentinel Tables and Connectors Reference, Azure Monitor Tables Feature Support, Azure Monitor Logs Ingestion API
- Replaces the previous generic "Azure Monitor Docs" / "Defender XDR Docs" labels
- Tables discovered via docs-only sources (e.g., Feature Support) now show the relevant doc link

**Statistics Page - Detailed Discovery Breakdowns:**
- Tables section with unified Discovery Sources table:
  - **Discovered Via** column: single primary discovery source per table by priority (Connector > Content > per-doc-source > Schema)
  - **Total** column: how many tables have each source regardless of priority, since a table can appear in multiple sources
  - Doc sources shown individually with links: Azure Monitor Tables Reference, Defender XDR Advanced Hunting Schema, Sentinel Tables and Connectors Reference, Azure Monitor Tables Feature Support, Azure Monitor Logs Ingestion API
  - **Schema Sources** subsection: breakdown by origin (Azure Monitor docs, DCR, connector definitions, KQL validation)

### v8.0 - Solution Dependencies, CCF Legacy, Capabilities Statistics, and Table Schemas

**Table Schemas from DCR Definitions, ARM Table Definitions, and Azure Monitor Documentation:**
- New `table_schemas.csv` output file combining column schemas from four sources:
  - **DCR files** (`*_DCR.json`): stream declarations for CCP/CCF connectors with column name, type, stream name, transform KQL, connector ID, solution name. Only passthrough streams (no transform, or trivial `source` transform) emit schema rows so vendor-specific input columns are not attributed to ASIM output tables.
  - **Azure Monitor docs**: column schemas from rendered learn.microsoft.com table reference pages with column name, type, description
  - **ARM table definition files** in `Solutions/*/Data Connectors/` directories (`type: Microsoft.OperationalInsights/workspaces/tables`): extracts `properties.schema.columns` (name, type, description). Source labeled as "Connector definition" with GitHub URL.
  - **KQL validation tables** (`.script/tests/KqlvalidationsTests/CustomTables/`): table schemas used for CI query validation, only for `_CL` custom log tables not already covered by the other sources
- New `la_table_schemas.csv` intermediate file generated by `collect_table_info.py` containing documentation-sourced column schemas
- New `source` and `description` columns in `table_schemas.csv` to distinguish data origin
- New `source_url` column in `table_schemas.csv` with link to the source file (GitHub for DCR/KQL validation, learn.microsoft.com for docs)
- Doc generator: new **Schema** section on table pages showing column definitions (name, type, description, source) from `table_schemas.csv`
- Doc generator: schema source attribution with clickable links shown at top of Schema section
- Doc generator: table names in tables index no longer wrapped in backticks for cleaner display
- Doc generator: tables that exist only in `table_schemas.csv` now get their own documentation pages with schema information

**Solution Dependencies:**
- New `solution_dependencies.csv` mapping file tracking both explicit and ASIM-based dependencies between solutions
- Explicit dependencies extracted from `dependentDomainSolutionIds` in solution definitions
- ASIM-based dependencies (optional): solutions using ASIM parsers list all solutions whose connectors can feed those parsers as potential dependencies
- Doc generator: new **Dependencies** section on solution pages listing dependency solutions with type and details
- Doc generator: dependency connectors appended to the connectors list with "(dependency on solution X)" suffix
- Doc generator: dependency tables included in the tables section with "(dependency)" suffix on connector names
- Uploader: new CSV included in `--solution-analyzer` mode

**CCF (Legacy) Collection Method:**
- New `CCF (Legacy)` collection method for connectors with embedded `pollingConfig` in their primary ARM template and no separate CCF config file
- Capabilities (auth type, paging, POST) extracted from embedded `pollingConfig` for legacy CCF connectors
- Improved `find_ccf_config_file()` detection: now finds `connectors.json` (Bitwarden-style) and searches sibling `*_ccp/` subdirectories (GCP-style)

**CCF Capabilities Statistics:**
- New **CCF Capabilities** subsection on the statistics page with breakdown of connector kind, authentication methods, and request features across all CCF/CCF Push/CCF Legacy connectors
- New `Nested` capability: detects `stepType: Nested` in CCF config files
- Improved `MvExpand` detection: now uses `nestedTransformName` containing `MvExpandTransformer` instead of text-based search

**Custom Log Table Rules (collect_table_info.py):**
- All `_CL` tables now correctly marked as supporting Ingestion API
- `_CL` tables with lake-only support now also marked as supporting transformations

**Bug Fixes:**
- Fixed empty Product column in ASIM union parser pages (e.g., `imDns`): sub-parsers listed with `_Im_` prefix now correctly resolve product names and page links from `_ASim_` source parser data
- Excluded empty parsers (e.g., `_Im_Dns_Empty`, `_Im_AlertEvent_Empty`) from the Products table on union parser pages
- Fixed broken links to sub-parser pages on union parser pages: `_Im_` prefixed sub-parsers now correctly link to their `_ASim_` parser page files

### v7.9.1 - CCF Push and CCF Capabilities

**CCF Push Collection Method:**
- New collection method `CCF Push` for connectors using CCF in push mode (partner pushes data via DCR/DCE)
- `DeployPushConnectorButton` + `HasDataConnectors` pattern now classified as "CCF Push" instead of "CCF"
- Separate documentation page and metadata for CCF Push in generated docs

**CCF Configuration and Capabilities:**
- New `ccf_config_file` column in `connectors.csv`: GitHub URL to the CCF configuration file (polling/poller/push config)
- New `ccf_capabilities` column in `connectors.csv`: semicolon-separated capabilities extracted from the config JSON
- Capabilities include: connector kind (GCP, Push, etc.), auth type (APIKey, OAuth2, Basic, JwtToken), Paging, POST, MvExpand
- Connector detail pages in generated docs now display **CCF Configuration** link and **CCF Capabilities** for CCF/CCF Push connectors

### v7.9 - Kusto Uploader

**New Tool: `upload_to_kusto.py`**
- Upload CSV files to Azure Data Explorer (Kusto) clusters
- **Solution Analyzer mode** (`--solution-analyzer`): uploads all 12 Solution Analyzer CSVs with predefined table names
- **Custom CSV mode**: upload any CSV files with automatic schema detection
- **Local source directory** (`--source-dir`): read Solution Analyzer CSVs from a local folder instead of downloading from GitHub
- **Dry run mode** (`--dry-run`): preview operations before executing
- Uses Azure CLI authentication and Kusto queued ingestion
- All columns created as `string` type with automatic CSV mapping

### v7.8 - Lake-Only Ingestion, Collection Methods Index, and Enhanced Documentation

**Lake-Only Ingestion Support:**
- New data source: [Sentinel Tables/Connectors Reference](https://learn.microsoft.com/azure/sentinel/data-connectors-reference) provides lake-only ingestion status for ~474 tables
- New `lake_only_supported` field in `tables_reference.csv` and `tables.csv`
- New `source_sentinel_tables` field tracks data source for each table
- **Tables Ingested** sections on connector pages now include **Lake-Only** column
- Individual table pages display **Lake-Only Ingestion** property in attributes table

**Transformation Support Enrichment:**
- `supports_transformations` is now enriched from Sentinel reference when feature-support page has no data
- Mismatch validation generates `transformation_support_mismatch_report.md` when sources disagree
- Removed redundant `supports_dcr` field (consolidated into `supports_transformations`)

**Collection Methods Index:**
- New `methods-index.md` page with all collection methods organized by category
- Individual method pages with descriptions, documentation links, and connector lists
- Collection method column in connector indexes now links to method detail pages
- Method metadata includes official Microsoft documentation references

**Connector Documentation Overrides:**
- Connector pages now support `additional_information` overrides (previously only tables)
- Added 20+ curated documentation links for major vendors (Palo Alto, Fortinet, Cisco, Zscaler, AWS, F5, etc.)
- Solution pages also support `additional_information` overrides

**Device Configuration Overrides:**
- Added 19 new device configuration overrides for Custom Logs via AMA products
- Covers Apache, Tomcat, Cisco Meraki, JBoss, Juniper, MarkLogic, MongoDB, NGINX, Oracle WebLogic, PostgreSQL, SecurityBridge, Squid Proxy, Ubiquiti, VMware vCenter, Zscaler Private Access

**Cache and Performance:**
- New `--force-refresh` parameter for mapper script with selective refresh by analysis type
- Supported types: `asim`, `parsers`, `solutions`, `standalone`, `marketplace`, `tables`
- Use `all` for full refresh or `all-offline` for offline-only types
- Logging added in `.logs/` folder

**Documentation Improvements:**
- Script docs updated with Data Source column showing where each field is derived
- Updated examples and command-line options documentation
- Added `content_items.csv` to pre-generated files list in README

### v7.7 - Connector Association for ASIM Parsers and Standalone Content

**Connector Association:**
- ASIM parsers and standalone/GitHub Only content items are now associated with connectors based on:
  1. **Shared tables**: The connector and parser/content must use the same table(s)
  2. **Filter field matching**: Connector filter values must be a subset of (or equal to) the parser/content filter values

**New CSV Fields:**
- `asim_parsers.csv`: Added `associated_connectors`, `associated_solutions` - Connectors providing data for each parser
- `content_items.csv`: Added `associated_connectors`, `associated_solutions` - Connectors for standalone/GitHub Only items

**Documentation Enhancements:**
- **ASIM Parser Pages**: New "Associated Connectors" section showing connectors that provide relevant data
- **Standalone Content Pages**: New "Associated Connectors" section for items not part of a solution
- Links to connector pages and related solution pages for easy navigation


### v7.6 - Extended Filter Fields

**New Filter Fields Added:**
- `EventType` (ASIM tables) - ASIM normalized event type
- `ResourceProvider` (AzureActivity) - Azure resource provider
- `ActionType` (DeviceEvents, DeviceFileEvents, DeviceProcessEvents, etc.) - Microsoft Defender XDR action type
- `OperationName` (AuditLogs, AzureActivity, OfficeActivity, SigninLogs) - Azure/M365 operation name
- `OfficeWorkload` (OfficeActivity) - Office 365 workload type (Exchange, SharePoint, etc.)
- `RecordType` (OfficeActivity) - Office 365 record type (numeric)

- **RecordType** supports numeric matching like EventID (equality and in operators only)
- **ActionType** covers MDE/XDR tables for Defender content detection
- **OperationName** captures Azure Activity, Audit Logs, and Office Activity operations
- Total supported filter fields increased from 15 to 22

### v7.5 - Statistics Page and Filter Fields Enhancements

**Unified Statistics Page:**
- New `statistics.md` page consolidates statistics from all index pages
- Accessible via 📊 icon in navigation bar on all pages
- Detailed breakdowns by content type, solution, and source

**Filter Fields Detection:**
- Analyzes KQL queries to extract filter field conditions that identify data sources
- Generates `filter_fields` column in CSV outputs with structured format: `Table.Field operator "value"`

*Supported Filter Fields:*
- `DeviceVendor` (CommonSecurityLog) - CEF vendor identifier
- `DeviceProduct` (CommonSecurityLog) - CEF product identifier
- `DeviceEventClassID` (CommonSecurityLog) - CEF event class
- `EventVendor` (ASIM tables) - Normalized vendor field
- `EventProduct` (ASIM tables) - Normalized product field
- `EventType` (ASIM tables) - Normalized event type
- `ResourceType` (AzureDiagnostics) - Azure resource type
- `Category` (AzureDiagnostics) - Diagnostic category
- `ResourceProvider` (AzureActivity) - Azure resource provider
- `EventID` (WindowsEvent/SecurityEvent/Event) - Windows event ID
- `Source` (Event) - Windows Event Log source
- `Provider` (WindowsEvent) - Windows event provider
- `Facility` (Syslog) - Syslog facility
- `ProcessName` (Syslog) - Syslog process name
- `ProcessID` (Syslog) - Syslog process ID
- `SyslogMessage` (Syslog) - Syslog message content
- `EventName` (AWSCloudTrail) - AWS API event name
- `ActionType` (DeviceEvents/DeviceFileEvents/etc.) - MDE/XDR action type
- `OperationName` (AuditLogs/AzureActivity/OfficeActivity/SigninLogs) - Operation name
- `OfficeWorkload` (OfficeActivity) - Office 365 workload
- `RecordType` (OfficeActivity) - Office 365 record type

*Supported Operators:*
- **Equality**: `==`, `=~` (case-insensitive), `!=`
- **In operators**: `in`, `in~` (case-insensitive), `!in`
- **String operators**: `has`, `has_any`, `has_all`, `contains`, `startswith`, `endswith`
- **Negative string operators**: `!has`, `!contains`, `!startswith`, `!endswith`
- **Case-sensitive variants**: `has_cs`, `contains_cs`, `startswith_cs`, `endswith_cs`

*Detection Features:*
- Table-aware field mapping (e.g., `EventID` mapped to WindowsEvent/SecurityEvent based on query context)
- Skips fields in `extend`/`project` statements (computed values, not filters)
- Variable resolution for `let` statement lists (e.g., `let EventList = dynamic([...])`)
- Operator folding: multiple `==` values combined into single `in` operator
- Case-sensitivity deduplication: `=~` subsumes `==` for same value

*CSV Fields Generated:*
- `connectors.csv`: `filter_fields`, `event_vendor`, `event_product`, `event_vendor_product_by_table`
- `content_items.csv`: `content_filter_fields`, `content_event_vendor`, `content_event_product`
- `parsers.csv` / `asim_parsers.csv`: `filter_fields`

**Field-Specific Selection Criteria Tables:**
- Added breakdown tables in the Selection Criteria Summary section for each filter field
- Splits compound criteria (e.g., `field in ("a","b")`) into individual values for accurate counting
- Paired field tables for commonly used together fields:
  - **DeviceProduct / DeviceVendor**: Shows product-vendor combinations
  - **EventProduct / EventVendor**: Shows event product-vendor combinations
  - **Facility / ProcessName**: Shows facility-process combinations
- Individual field tables for all other fields (e.g., DeviceEventClassID, SyslogMessage, EventID)
- Displays just the value for `==` operators, operator + value for others (e.g., `has RPZ`, `!= health`)

**Selection Criteria Display Improvements:**
- Smart content items section: when all items share the same selection criteria, displayed in header instead of column
- Parser filter fields merged into content page tables for complete context
- Operator normalization in display: case-insensitive operators (`=~`, `in~`) consolidated with case-sensitive equivalents

### v7.4 - Field Standardization

**solution_folder Field Standardization:**
- `solution_folder` now consistently contains just the folder name (e.g., `1Password`) across all CSV files
- New `solution_github_url` field contains the full GitHub URL (e.g., `https://github.com/Azure/Azure-Sentinel/blob/master/Solutions/1Password`)
- This change ensures consistent cross-referencing between CSV files and enables reliable path construction in scripts

**Affected CSV Files:**
- `solutions_connectors_tables_mapping.csv` - Added `solution_github_url` field
- `solutions.csv` - Added `solution_github_url` field
- `content_items.csv` - Added `solution_github_url` field
- `content_tables_mapping.csv` - Added `solution_github_url` field
- `parsers.csv` - Added `solution_github_url` field
- Issues report - Added `solution_github_url` field

**Bug Fixes:**
- Fixed false positive table extraction from KQL string literals (e.g., `"USAGE"`, `"alert"` inside quoted strings are no longer extracted as tables)

### v7.3 - Standalone Content Items


**Standalone Content Collection:**
- Collects content items from top-level repository directories (not part of Solutions):
  - `Detections/` - Analytic rules (YAML)
  - `Hunting Queries/` - Hunting queries (YAML)
  - `Workbooks/` - Workbooks (JSON)
  - `Playbooks/` - Playbooks (folders with azuredeploy.json)
  - `Summary rules/` - Summary rules (YAML)
  - `Watchlists/` - Watchlists (folders with watchlist.json)
- Added 1,709 standalone content items to documentation

**Content Source Classification:**
- New `content_source` column classifies content items by origin:
  - **Solution**: Content from Solutions/ folder (74% of items)
  - **Standalone**: Top-level content with YAML metadata section (6.6% of items)
  - **GitHub Only**: Top-level content without metadata (19.3% of items)
- Statistics output now includes Content Source Distribution breakdown

**YAML Metadata Extraction:**
- Extracts `metadata` section from YAML files to determine Standalone vs GitHub Only classification
- New columns: `metadata_source_kind`, `metadata_author`, `metadata_support_tier`, `metadata_categories`
- `content_github_url`: Direct GitHub URL for standalone content items

**Stub File Detection:**
- Automatically skips stub files (content that has been moved to Solutions)
- Detects patterns like "moved to new location", "content migration", "file has been moved"

### v7.2 - Parser Documentation and Table Integration

**New Parser Documentation:**
- **Parser Index Page** (`parsers/parsers-index.md`): Browse all 570 parsers organized by solution with quick statistics
- **Individual Parser Pages**: Dedicated documentation pages for each parser with:
  - Source tables extracted from parser queries
  - GitHub source file links
  - Solution references and product information
  - Parser type (ASIM vs non-ASIM)
- **ASIM Products Index** (`asim/asim-products-index.md`): View ASIM parsers organized by product/vendor
- **Parsers CSV** (`parsers.csv`): Complete parser catalog with 570 entries including solution parsers and 35 legacy parsers
- Parsers marked as "discovered" when found in solution folders but not listed in Solution JSON

**Parser-Table Integration:**
- Table pages now include **Parsers** section showing all parsers using that table
- Both ASIM and non-ASIM parsers are listed on table pages
- Fixed GitHub URL encoding for paths containing spaces

**Improved Parser-to-Table Resolution:**
- Fixed table extraction from solution-specific parsers (not just ASIM parsers)
- Added support for legacy parsers in the top-level `/Parsers/*` directories (pre-Solutions parsers)
- Parser expansion now works for union parsers that reference sub-parsers
- Fixed parser name normalization to handle file extensions (.kql, .yaml, etc.)
- Added support for both "Parsers" and "Parser" folder naming conventions in solutions

**Coverage Improvements:**
- Analytic rules with detected tables: 99.7% (up from ~65%)
- Hunting queries with detected tables: 98.5%
- Content-table mappings nearly doubled through proper parser expansion

### v7.1 - Azure Marketplace Availability

**Marketplace Publication Status:**
- Added Azure Marketplace availability checking for all solutions
- Solutions not yet published on Azure Marketplace are marked with ⚠️ (unpublished) icon
- Deprecated connectors are marked with 🚫 icon
- Statistics now show published/unpublished breakdown
- Marketplace results are cached locally in `.cache/marketplace_availability.csv` for fast subsequent runs

**New CSV Fields:**
- `is_published`: Boolean indicating if solution is available on Azure Marketplace (in all CSVs)
- `marketplace_url`: Direct URL to Azure Marketplace listing (in solutions.csv)

**New/Changed Command Line Arguments for map_solutions_connectors_tables.py:**
- Marketplace checking is now **enabled by default** (uses cached results for speed)
- `--skip-marketplace`: Skip marketplace availability checking
- `--refresh-marketplace`: Force refresh of marketplace cache, ignoring cached results

**Documentation Improvements:**
- Unpublished solutions show ⚠️ icon in titles and table cells with explanatory footnote
- Deprecated connectors show 🚫 icon in titles and table cells with explanatory footnote
- Quick Statistics table now shows published/unpublished counts separately

### v7.0 - ASIM Parser Documentation

**New ASIM Parser Analysis and Documentation:**
- Added comprehensive ASIM parser extraction from `/Parsers/ASim*/Parsers` directories
- New `asim_parsers.csv` file containing all parser metadata:
  - Parser name, equivalent built-in name, schema, version
  - Parser type (union, source, empty), product name, description
  - Source tables extracted from parser queries
  - Sub-parser references for union parsers
  - Parser parameters, references, and source file links

**ASIM Documentation Generation:**
- New **ASIM Index** page (`asim/asim-index.md`) grouped by schema (Dns, NetworkSession, Authentication, etc.)
- Individual parser documentation pages with:
  - Parser metadata (name, built-in alias, schema, version)
  - Parser type indicators (📦 Union, 🔌 Source, ⬜ Empty)
  - Source tables with links to table documentation
  - Sub-parser references with navigation links
  - Parameter documentation
  - GitHub source file links

**New Command Line Arguments:**
- `--asim-parsers-csv` for map_solutions_connectors_tables.py
- `--asim-parsers-csv` for generate_connector_docs.py

### v6.0 - Solution Logos, Descriptions, and Enhanced Metadata

**The solution documentation now includes information from the `Data/Solution_*.json` files in addition to `SolutionMetadata.json`:**
- **Solution logos** now appear on solution pages and in the solutions index for visual identification
- **Solution descriptions**, **Dependencies** and **Author Information** are included in each solution page.
- **Official solution names** from Solution JSON are used (may differ from folder names)
- **Summary rules** now supported as a new content type

Items found by scanning but not listed in Solution JSON are marked with ⚠️ in documentation

**New CSV Fields in solutions.csv:**
- `solution_logo_url`: URL to the solution's logo image
- `solution_description`: Full solution description
- `solution_version`: Version from Solution JSON
- `solution_author_name`: Author name from Solution JSON
- `solution_dependencies`: Semicolon-separated list of dependent solution IDs 

**Bug Fixes:**
- Content item filenames use hash-based uniqueness to prevent collisions
- Fixed Solution JSON key variant handling (e.g., `AnalyticsRules` vs `Analytic Rules`)
- Excluded Images, Templates, and Training folders from content scanning

### v5.2 - Bug Fixes and Improvements

- Fixed `sanitize_filename()` to handle Windows-invalid characters (`: * ? " < > |`), enabling ~20 previously-missing content files
- Fixed content item filename collisions by including solution name and adding collision detection
- Fixed table page case-insensitive filename collisions on Windows
- Improved index page statistics with accurate table counts and content item metrics

### v5.1 - Documentation Overrides and Additional Information

**Documentation-Only Overrides:**
- Added support for `additional_information` field in override CSV for curated documentation links
- Tables, connectors, and solution pages now display Additional Information sections with links to Microsoft Learn documentation
- DOC_OVERRIDES dictionary supports table, connector, and solution entity types with regex pattern matching

### v5.0

**Content Item Documentation:**
- Added individual documentation pages for each content item (analytics rules, hunting queries, playbooks, workbooks, etc.)
- Each content item page includes: description, type, solution link, severity, tactics, techniques, tables used, and source file link
- New Content Index page (`content-index.md`) provides overview with links to type-specific indexes
- Type-specific index pages: `analytic-rules.md`, `hunting-queries.md`, `playbooks.md`, `workbooks.md`, `parsers.md`, `watchlists.md`
- Analytic rules (2000+ items) have letter-based sub-pages (`analytic-rules-a.md`, etc.) for better navigation
- Other content types use per-letter sections within a single page with proper anchor links
- All content item references across solution and table pages now link to their dedicated documentation pages

**Content Item Table Extraction:**
- Added table extraction from solution content items (analytics rules, hunting queries, playbooks, workbooks, watchlists, summary rules)
- Extracts tables from KQL queries in YAML files (Detections, Hunting Queries) and JSON files (Playbooks, Workbooks)
- Solution pages now show tables used by each content item type
- Playbook tables show read/write usage indicators: `(read)`, `(write)`, `(read/write)`
- Solution README.md files are now included in solution documentation pages
- **Internal Use Tables**: Custom tables (_CL suffix) that are written by playbooks AND read by non-playbook content (analytics, hunting, workbooks) are marked as "Internal Use Tables"

**Table Index Improvements:**
- Tables index now includes ALL tables from Azure Monitor reference (`tables_reference.csv`), even if not used by any solution or connector
- Index shows 1900+ tables (800+ ingested by connectors, 1000+ referenced by content only)
- Tables can have empty solutions/connectors columns if they exist in Azure Monitor but aren't used by any Sentinel solution

**Documentation Formatting:**
- Content item table lists now use line breaks (`<br>`) instead of commas for better readability
- Solutions/connectors lists in table documentation pages now use bullet points
- Playbook tables display usage indicators showing if tables are read from, written to, or both
- Navigation on all pages now includes Content Index link

### v4.2

- Added **override system** for customizing output field values
  - Override file uses CSV format with Entity, Pattern, Field, Value columns
  - Supports regex pattern matching (case insensitive, full match) including negative lookbehind
  - Can override fields in tables, connectors, or solutions data
  - Example use cases: set collection_method to AMA for specific tables, categorize tables by naming pattern
  - Added `--overrides-csv` command line argument to both `map_solutions_connectors_tables.py` and `collect_table_info.py`
  - Both scripts share the same override file (`solution_analyzer_overrides.csv`) for consistent categorization
- Added `support_tier` and `collection_method` columns to `tables.csv` and `tables_reference.csv`
  - `support_tier` derived from associated solutions
  - `collection_method` determined from resource_types (virtualmachines → AMA) and overrides
- Changed `--fetch-details` to `--skip-details` in `collect_table_info.py` (details fetched by default)
- Split documentation into separate files per script in `script-docs/` directory
- Added detailed prerequisites section with repository cloning instructions

### v4.1

- Added additional documentation sources for generated documentation:
  - Solution pages now include Release Notes from `ReleaseNotes.md` files in solution directories
  - Connector pages now include associated markdown documentation (any `.md` file) when available
- Improved connector documentation file association with multiple strategies:
  - Dedicated subfolder: Any `.md` file in connector's subfolder (prefers README.md)
  - Filename match: `.md` files containing connector name in the filename
  - Single-connector fallback: Any `.md` file when solution has only one connector
- Added `--solutions-dir` command line argument for configurable solution directory path
- Improved collection method detection priority:
  - Fixed WindowsFirewall to correctly detect as MMA (special case)
  - Fixed OktaSSOv2 to correctly detect as CCF (content patterns now higher priority)
  - Fixed Azure `_CCP` connectors to correctly detect as Azure Diagnostics
  - Separated CCF detection into content patterns (high priority) and name patterns (lower)
  - Azure Diagnostics patterns now checked before CCF name-based patterns

### v4.0

- Added comprehensive collection method detection for connectors
  - Analyzes connector ID, title, description, JSON content, and filename patterns
  - Detects: Codeless Connector Framework (CCF/CCP), Azure Function, Azure Monitor Agent (AMA), Log Analytics Agent (MMA), Azure Diagnostics, REST API, Native integrations
  - Includes detection reason explaining how method was determined
- Added new CSV outputs for better data organization:
  - `connectors.csv` - All connectors keyed by connector_id with collection method
  - `solutions.csv` - All solutions keyed by solution_name with metadata
  - `tables.csv` - All tables keyed by table_name with solution/connector counts
  - `solutions_connectors_tables_mapping_simplified.csv` - Simplified mapping with key fields only
- Collection method information available in `connectors.csv` and connector documentation
- Enhanced `generate_connector_docs.py` to display collection method in connector index and pages
- Added support for multiple Data Connectors folder naming conventions:
  - `Data Connectors` (standard, with space)
  - `DataConnectors` (no space) - adds solutions such as Alibaba Cloud, CyberArkEPM, IronNet IronDefense, MarkLogicAudit, Open Systems, PDNS Block Data Connector, SlashNext
  - `Data Connector` (singular) - adds IoTOTThreatMonitoringwithDefenderforIoT
- Added handling for ARM template variable references in connector `id` field
  - Connectors with `[variables(...)]` in id now generate ID from title
  - Adds connectors such as 1Password, CiscoMeraki, Cortex XDR, CustomLogsAma, GCP Audit Logs, Okta SSO
- Added `connector_id_generated` column to track when connector ID was auto-generated from title
- Added connectors with `no_table_definitions` to output with empty table field (previously excluded)
  - Adds connectors such as Azure Resource Graph, Microsoft 365 Assets, Microsoft Entra ID Assets
- Added `collect_table_info.py` script to collect comprehensive table metadata from Azure Monitor documentation
  - Fetches from Azure Monitor Logs reference, Defender XDR schema, feature support, and ingestion API pages
  - Includes transformation support, basic logs eligibility, retention info, and documentation links
  - Uses file-based caching with configurable TTL (default: 1 week)
- Enhanced `generate_connector_docs.py` with table reference integration:
  - Now automatically calls input generation scripts before documentation generation
  - Added `--tables-csv` argument for tables reference CSV path
  - Added `--connectors-csv` argument for connectors CSV path (collection method)
  - Added `--skip-input-generation` flag to use existing CSV files
  - Tables index now shows transformation and ingestion API support columns
  - Individual table pages generated for ALL tables (not just multi-solution tables)
  - Table pages include enriched metadata: description, category, basic logs eligibility, transformation support, ingestion API support, retention info, and documentation links
  - Connector pages now show transformation and ingestion API support for each table

### v3.0

- Added `connector_instruction_steps` and `connector_permissions` fields to CSV output
- Added AI-rendered connector setup instructions from UI definitions
- Added individual table detail pages for tables with multiple solutions or connectors
- Improved tables index with limited inline display and clickable "+X more" links

### v2.0

- Added parser resolution and context-aware table detection
- Enhanced JSON parsing tolerance for malformed connector definitions
- Flattened metadata extraction from nested solution structures
- Added GitHub URLs for all file references
- Improved error handling and validation

### v1.0

- Initial release with basic table detection from connector JSON files
- CSV output with solution, connector, and table mappings
- Issues and exceptions reporting
