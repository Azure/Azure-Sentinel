# Connector Documentation Generator

**Script:** `generate_connector_docs.py`

## Table of Contents

- [Overview](#overview)
- [Output](#output)
- [Prerequisites](#prerequisites)
- [Running the Script](#running-the-script)
- [Command Line Options](#command-line-options)
- [Output Structure](#output-structure)
- [Interactive HTML Index](#interactive-html-index)
- [AI-Rendered Setup Instructions and Permissions](#ai-rendered-setup-instructions-and-permissions)
- [Additional Documentation Sources](#additional-documentation-sources)
- [Documentation Overrides and Additional Information](#documentation-overrides-and-additional-information)
- [Usage in Pipeline](#usage-in-pipeline)

## Overview

Generates browsable Markdown and HTML documentation from the mapper's CSVs, local field maps and collected reference data.


The script generates the **Microsoft Sentinel Data Connector Reference** in the specified output directory:

- **[Solutions Index](../connector-docs/solutions-index.md)** - All solutions organized alphabetically (with and without connectors)
- **[Connectors Index](../connector-docs/connectors-index.md)** - All unique connectors with metadata
- **[Tables Index](../connector-docs/tables-index.md)** - 
   - All tables ingested by connectors
   - All tables referenced by content items
   - **All tables from Azure Monitor reference** (`tables_reference.csv`), even if not used by any solution.
   - "Discovered Via" column showing the **single primary** discovery source per table, chosen by priority order: **Connector > Content > Docs > Schema**. "Docs" combines all documentation-based sources (Azure Monitor Tables Reference, Defender XDR Advanced Hunting Schema, Sentinel Tables and Connectors Reference, Azure Monitor Tables Feature Support, Azure Monitor Logs Ingestion API).
   - The Tables Index includes an inline explanation of the discovery sources and their priority hierarchy.
   - 📖 icon for tables with schema information
   - 🔶 icon for Custom Log V1 (CLv1) tables with type-suffixed columns
- **[Content Index](../connector-docs/content/content-index.md)** - All content items organized by type, including Defender custom detections and Defender workbooks
- **[Parsers Index](../connector-docs/parsers/parsers-index.md)** - All non-ASIM parsers organized by solution
- **[ASIM Index](../connector-docs/asim/asim-index.md)** - All ASIM parsers organized by schema. Unifying parsers are deduplicated to the `ASim` (parameter-less) variant; the paired `im`/`vim` (filtering) variant is documented on the parser's own page.
- **[Collection Methods Index](../connector-docs/collection-methods/collection-methods-index.md)** - Connectors grouped by data collection method
- **[Statistics](../connector-docs/statistics.md)** - Comprehensive statistics and metrics
- **[Interactive Index](../connector-docs/index.html)** - HTML page with DataTables.js for filtering, sorting, and searching across all entity types
- **ASIM Schemas in the [Interactive Index](../connector-docs/index.html#asim)** - Embedded schema fields, canonical entity/logical-type references, and parser coverage
- **`artifact_doc_links.csv`** (in `Tools/Solutions Analyzer/` by default) - Per-artifact relative markdown and HTML links for deep-link integrations
- **Individual Solution Pages** - Detailed pages for each solution with connector and table information (in [`solutions/`](../connector-docs/solutions/) directory)
- **Individual Connector Pages** - Detailed pages for each connector with usage information (in [`connectors/`](../connector-docs/connectors/) directory)
- **Individual Table Pages** - Detailed pages for each table with metadata (in [`tables/`](../connector-docs/tables/) directory)
- **Individual Content Item Pages** - Detailed pages for each content item (in [`content/`](../connector-docs/content/) directory)
- **Individual Parser Pages** - Detailed pages for each parser (in [`parsers/`](../connector-docs/parsers/) and [`asim/`](../connector-docs/asim/) directories). Each ASIM unifying parser page lists both its parameter-less `ASim` variant and its filtering `im`/`vim` variant in the Parser Information table.

Ordinary workbook pages include legacy catalog title, provider, version, dependency, image, and preview metadata when available. Exact duplicate copies retained under solutions link every alternative top-level GitHub location; nonidentical companions with exact query parity are linked as **Query-equivalent, nonidentical companion** records with explicit evidence and reciprocal source links. Descriptions appear in both the workbook content index and solution workbook tables, with related-catalog descriptions identified as such. Table lookups use the source file identity rather than a synthetic display solution, so GitHub-only workbook pages preserve their extracted `Tables Used` mappings without leaking mappings between same-name or empty-ID items.

See the [connector-docs README](../connector-docs/README.md) for full documentation.

## Prerequisites

### 1. Clone the Azure-Sentinel Repository

This script reads solution and connector files from the [Azure-Sentinel GitHub repository](https://github.com/Azure/Azure-Sentinel):

```bash
# Clone the repository
git clone https://github.com/Azure/Azure-Sentinel.git

# Or if you already have it, update to latest
cd Azure-Sentinel
git pull origin master
```

### 2. Python Environment

- Python 3.7 or higher

### 3. Input CSV Files

The script requires CSV files generated by the other scripts:
- `solutions_connectors_tables_mapping.csv` from `map_solutions_connectors_tables.py`
- `connectors.csv` from `map_solutions_connectors_tables.py`
- `solutions.csv` from `map_solutions_connectors_tables.py`
- `tables.csv` from `map_solutions_connectors_tables.py`
- `content_items.csv` from `map_solutions_connectors_tables.py`
- `content_tables_mapping.csv` from `map_solutions_connectors_tables.py`
- `parsers.csv` from `map_solutions_connectors_tables.py`
- `asim_parsers.csv` from `map_solutions_connectors_tables.py`
- `asim_fields.csv`, `asim_entity_fields.csv`, and `asim_logical_types.csv` from `collect_asim_fields.py`
- `tables_reference.csv` from `collect_table_info.py`

For **Fields Used**, keep the mapper's `.cache/content_items.csv.fields.json`, `.cache/parsers.csv.fields.json` and `.cache/asim_parsers.csv.fields.json` next to their respective CSVs. Each cache file is checked against its CSV digest. Published CSVs do not include this local analysis. If the field column is missing, rerun the mapper and generate documentation from its outputs before copying or reformatting CSVs.

## Running the Script

From `Tools/Solutions Analyzer`, set `SITE_ROOT` to a directory outside the checkout. To use existing collected reference data and generate both Markdown and HTML:

```bash
python map_solutions_connectors_tables.py
python generate_connector_docs.py --skip-input-generation --output-dir "$SITE_ROOT" --html-output-dir "$SITE_ROOT"
```

The script automatically calls `map_solutions_connectors_tables.py` and `collect_table_info.py` before generating documentation, unless `--skip-input-generation` is specified.

## Command Line Options

| Option | Default | Description |
|--------|---------|-------------|
| `--input` | `solutions_connectors_tables_mapping.csv` | Path to connector mapping CSV |
| `--connectors-csv` | `connectors.csv` | Path to connectors CSV file with collection methods |
| `--tables-csv` | `tables_reference.csv` | Path to tables reference CSV from Azure Monitor docs |
| `--tables-overrides-csv` | `tables.csv` | Path to tables CSV with solution-specific overrides |
| `--output-dir` | `connector-docs/` | Output directory for documentation |
| `--solutions-dir` | `../../Solutions` | Path to Solutions directory for reading ReleaseNotes.md and connector documentation files |
| `--solutions` | All | Generate docs only for specific solutions |
| `--content-items-csv` | `content_items.csv` | Path to content items CSV file |
| `--content-tables-csv` | `content_tables_mapping.csv` | Path to content-to-tables mapping CSV file |
| `--solutions-csv` | `solutions.csv` | Path to solutions CSV file with logo/description |
| `--overrides-csv` | `solution_analyzer_overrides.csv` | Path to overrides CSV file for additional_information and other doc-only fields |
| `--asim-parsers-csv` | `asim_parsers.csv` | Path to ASIM parsers CSV file |
| `--asim-fields-csv` | `asim_fields.csv` | Path to ASIM schema fields CSV; sibling entity/logical-type files are used by the schema browser |
| `--parsers-csv` | `parsers.csv` | Path to parsers CSV file |
| `--solution-dependencies-csv` | `solution_dependencies.csv` | Path to solution dependencies CSV file |
| `--table-schemas-csv` | `table_schemas.csv` | Path to table schemas CSV file with column definitions |
| `--skip-input-generation` | `False` | Skip running input CSV generation scripts |
| `--html-output-dir` | Same as `--output-dir` | Output directory for interactive index.html, css/, js/. When set with a relative `--html-docs-path`, also generates HTML entity pages alongside the markdown docs. |
| `--html-docs-path` | `''` (empty) | Relative or absolute URL path from index.html to the docs directory (e.g. `Solutions Docs/`). Must end with `/` if non-empty. When relative and `--html-output-dir` is set, HTML entity pages are generated and index.html links use `.html` extension. |
| `--html-index-url` | `''` (empty) | Absolute URL for index.html used in HTML entity page navbars and static markdown navigation bars (e.g. `https://oshezaf.github.io/sentinelninja/index.html`). Falls back to a relative path from the entity page if not provided. |
| `--artifact-links-csv` | `artifact_doc_links.csv` | Path for generated CSV containing relative markdown/html links for documentation artifacts. |

## Output Structure

The generated documentation is organized as:

```
connector-docs/
├── README.md                    # Documentation guide
├── statistics.md                # Comprehensive statistics and metrics
├── solutions-index.md           # Alphabetical list of all solutions
├── connectors-index.md          # Alphabetical list of all connectors
├── tables-index.md              # Alphabetical list of all tables with transformation/API support
├── collection-methods/          # Collection method documentation
│   ├── collection-methods-index.md  # Connectors by collection method
│   ├── ama.md                   # Azure Monitor Agent connectors
│   ├── mma.md                   # Log Analytics Agent (legacy) connectors
│   ├── azure-diagnostics.md    # Azure Diagnostics connectors
│   ├── ccf.md                   # Codeless Connector Framework connectors
│   ├── ccf-push.md              # CCF Push mode connectors
│   ├── azure-function.md       # Azure Function-based connectors
│   ├── native.md                # Native Microsoft integrations
│   ├── rest-api.md              # REST API/webhook connectors
│   ├── unknown.md               # Connectors with unknown method
│   ├── log-ingestion-api.md     # Connectors using Log Ingestion API
│   ├── http-data-collector-api.md # Connectors using HTTP Data Collector API
│   └── undetermined.md             # Connectors with undetermined API (mixed signals)
├── content/                     # Content item documentation
│   ├── content-index.md         # Main content index with type summary table
│   ├── analytic-rules.md        # Analytics rules main index
│   ├── analytic-rules-a.md      # Analytics rules starting with A
│   ├── analytic-rules-b.md      # Analytics rules starting with B
│   ├── ...                      # Letter sub-pages (a-z, other)
│   ├── hunting-queries.md       # Hunting queries index
│   ├── playbooks.md             # Playbooks index
│   ├── workbooks.md             # Workbooks index
│   ├── defender-custom-detections.md # Defender XDR detections index
│   ├── defender-workbooks.md    # Defender XDR workbooks index
│   ├── watchlists.md            # Watchlists index
│   ├── summary-rules.md         # Summary rules index
│   └── {solution}-{name}-*.md   # Individual content item pages
├── parsers/                     # Parser documentation
│   ├── parsers-index.md         # All parsers organized by solution
│   └── {parser-name}.md         # Individual parser pages
├── asim/                        # ASIM parser documentation
│   ├── asim-index.md            # ASIM parsers organized by schema
│   ├── asim-products-index.md   # ASIM parsers organized by product
│   └── {parser-name}.md         # Individual ASIM parser pages
├── logic-apps/                  # Logic Apps connectors / built-in actions
│   ├── logic-apps-index.md      # Index of all managed/custom connectors and built-in action types referenced by playbooks, with playbook count, solution count, and a Microsoft Learn link when available
│   ├── managed-{name}.md        # Per-managed-connector page listing every playbook + solution that uses it
│   ├── custom-{name}.md         # Per-custom-connector page
│   └── builtin-{name}.md        # Per-built-in-action page (Http, Function, Workflow, ApiManagement)
├── solutions/                   # Individual solution pages
│   ├── 1password.md
│   ├── aws-cloudfront.md
│   └── ...
├── connectors/                  # Individual connector pages
│   ├── 1passwordeventreporter.md
│   ├── awscloudfront.md
│   └── ...
├── tables/                      # Individual table pages
│   ├── securityevent.md
│   ├── syslog.md
│   └── ...
├── index.html                   # Interactive HTML index (DataTables.js)
├── asim-browser.html            # Legacy standalone ASIM browser compatibility
├── css/
│   └── style.css                # Custom styles for interactive index
└── js/
    └── app.js                   # DataTables initialization and tab logic
```

In addition to the documentation tree, the script writes `artifact_doc_links.csv` (default location: `Tools/Solutions Analyzer/artifact_doc_links.csv`) with one row per generated markdown artifact and relative markdown/html link targets.

### Generated Content

**Solution Pages** include:
- Solution title with ASIM badge, deprecated icon (🚫), and/or unpublished icon (⚠️)
- **Solution logo** from Solution JSON (displayed at top of page)
- **Rich description** extracted from `createUiDefinition.json`
- **Solution Information** section with metadata (publisher, support tier, categories, version, author, first/last published dates, deprecation date if applicable, dependencies)
- **Azure Marketplace** row (combined): when the solution is published to the marketplace, the property table includes a combined row with the marketplace URL and uses **"Rating:"** and **"Popularity:"** labels for the rating average/count and popularity score (sourced from the `mp_*` columns of `solutions.csv`)
- **Content item counts** are split between **"in solution"** (listed in the Solution JSON) and **"discovered"** (found in the solution folder but not in the Solution JSON), shown both in the solution properties and on the statistics page
- **Additional Information** section (from overrides, if configured)
- **Dependencies** section listing explicit (required) and ASIM-based (optional) dependency solutions (from `solution_dependencies.csv`)
- **Supported Products** section for solutions using ASIM parsers
- **Data Connectors** section with connector details, plus dependency connectors marked with "(dependency on solution X)"
- **Tables Used** section showing tables from content items and dependency connectors (with ASIM parsers separated, dependency connectors marked with "(dependency)")
- **Content Items** section organized by type (analytics rules, Defender custom detections, hunting queries, workbooks, Defender workbooks, playbooks, parsers, watchlists, summary rules) with ⚠️ indicators for items not in Solution JSON
- **Additional Documentation** from README.md files in the solution directory
- **Release Notes** from `ReleaseNotes.md` (if present in solution directory)

**Connector Pages** include:
- Connector title with status icons (deprecated, unpublished, discovered)
- **Solution logo** from Solution JSON (displayed at top of page)
- **Metadata table** with connector ID, publisher, solutions, collection method, connector definition files, companion DCR definition files (when present), CCF configuration link and capabilities (for CCF/CCF Push connectors), ingestion API (for API-based connectors), Custom Log V1 (CLv1) indicator, deprecation date (for deprecated connectors), and a combined **Azure Marketplace** row using **"Rating:"** and **"Popularity:"** labels (from the `mp_*` columns) when the parent solution is published
- **Description** from connector definition
- **Additional Information** section (from overrides, if configured)
- **Tables Ingested** section with transformation, ingestion API, lake-only support, and selection criteria
- **Permissions** section (AI-rendered from connector UI definitions)
- **Setup Instructions** section (AI-rendered from connector UI definitions with disclaimer)
- **Additional Documentation** from README.md files associated with the connector

**Table Pages** include:
- **Table description** from Azure Monitor documentation
- **Metadata table** with category, basic logs eligibility, transformation support, ingestion API, lake-only ingestion, search job support, plan, Custom Log V1 (CLv1) indicator, and documentation links
- **Documentation References** are listed individually with specific names and links per applicable source: Azure Monitor Tables Reference, Defender XDR Advanced Hunting Schema, Sentinel Tables and Connectors Reference, Azure Monitor Tables Feature Support, Azure Monitor Logs Ingestion API. Tables discovered via docs-only sources show the relevant doc link.
- **Schema** section with column definitions (name, type, description, source) from `table_schemas.csv`. Columns are deduplicated across sources; Description and Source columns are shown only when relevant data exists. Source attribution with links is shown at the top of the section
- **Schema References** section with links to official Microsoft Learn documentation pages providing field/column information. Specific schema documentation pages are provided for certain tables (e.g., SecurityAlert, DNS tables via AMA), along with the general data source schema reference for all other tables.
- **Additional Information** section (from overrides, if configured)
- **Solutions** section listing all solutions using this table
- **Connectors** section listing connectors ingesting this table with selection criteria
- **Content Items Using This Table** section organized by content type and solution
- **Parsers Using This Table** section with ASIM and non-ASIM parsers and selection criteria
- **Resource Types** section (for Azure resource tables)
- **Selection Criteria Summary** section with statistics by criteria and grouped field values (DeviceProduct/DeviceVendor, etc.)
- **Retention** section with default and maximum retention periods

**Content Item Pages** include:
- Content item title with ASIM badge if applicable
- **Status banner** for retired/deprecated items
- **Description** from YAML/JSON definition
- **Metadata table** with type, solution, ID, severity, status, kind, tactics, techniques, required connectors, and a repository link. For Defender custom detections and workbooks, **GitHub** links to the current item and **Source** identifies the original artifact only for conversions with a known path or ID. Evidence State is not displayed; the underlying mapper evidence remains available.
- **ASIM Parsers Used** section (if applicable)
- **Tables Used** section with transformation/ingestion API support, selection criteria and **Fields Used**. The comma-separated list contains distinct referenced inputs per table across the item's queries, not just filter columns. Selection criteria escape regex pipes and flatten embedded line breaks to keep each table row intact.
- **Associated Connectors** section (for Standalone/GitHub Only items)
- **Additional Documentation** from playbook README.md files (for playbooks only)

**Parser Pages** include:
- Parser name with discovered indicator (⚠️) if applicable
- **Description** from YAML definition
- **Parser Information** section with title, location, solution, version, last updated, category, file type, and source link
- **Source Tables** section with transformation/ingestion API support, selection criteria and **Fields Used**

**ASIM Parser Pages** include:
- Parser title with ASIM badge
- **Parser Information** section with parser name, built-in parser alias, schema, schema version, parser type, product, parser version with changelog link, last updated, unifying parser link, and source file link
- **Description** from parser definition
- **Products** section with sub-parser list and product mapping (for union parsers)
- **Source Tables** section with transformation/ingestion API support, selection criteria and **Fields Used**
- **Parameters** section with parameter names, types, and defaults
- **Associated Connectors** section with connector-solution mappings (for source parsers)
- **References** section with documentation links

Markdown and HTML use the same [mapper field analysis](map_solutions_connectors_tables.md#input-fields-by-table). An empty cell means no explicit field could be resolved. If a local field sidecar is missing or its CSV digest no longer matches, pages retain the previous layout without this column. Regenerate the mapper inputs to restore field lists.

**Collection Method Pages** include:
- Method name and description
- **Documentation** link to Microsoft Learn
- **Statistics** with connector and solution counts
- **Connectors Using This Method** table with connector title, solution, and support tier

**Ingestion API Pages** (under `methods/` directory) include:
- API name and description (Log Ingestion API, HTTP Data Collector API, Both)
- **Documentation** links to Microsoft Learn
- **Statistics** with total/active/deprecated/unpublished counts
- **By Collection Method** breakdown showing which collection methods use this API
- **Connectors Using This API** table with connector title, collection method, publisher, tables, and solution

**Statistics Page** includes:
- **Terminology** section with definitions for key concepts (Published, Deprecated, Discovered, Standalone, GitHub Only, etc.)
- **Solutions** section with statistics by publication status, support tier, and content
- **Connectors** section with statistics by collection method, deprecation status, and support tier cross-tabulation
- **Ingestion API** subsection with API summary and by-collection-method breakdown for API-based connectors
- **CCF Capabilities** subsection with connector kind distribution, authentication methods, and request features for CCF/CCF Push/CCF Legacy connectors
- **Tables** section with a unified **Discovery Sources** table:
  - **Discovered Via** column showing the count of tables whose single primary source is each value (priority: Connector > Content > per-doc-source > Schema)
  - **Total** column showing how many tables have each source regardless of priority (a table can appear in multiple sources)
  - Documentation sources listed individually with links: Azure Monitor Tables Reference, Defender XDR Advanced Hunting Schema, Sentinel Tables and Connectors Reference, Azure Monitor Tables Feature Support, Azure Monitor Logs Ingestion API
  - **Schema Sources** subsection: breakdown of `table_schemas.csv` rows by origin (DCR, Azure Monitor docs, connector definitions, KQL validation)
  - Additional breakdowns by category and usage
- **Content Items** section with statistics by type and source classification
- **ASIM Parsers** section with statistics by schema and type
- **Non-ASIM Parsers** section with statistics by location
- **Dependencies** section with dependency counts by type (explicit/ASIM), ASIM dependencies per schema, and most depended-upon solutions

**Index Pages** provide:
- "Browse by" navigation between all index pages (solutions, connectors, tables, content, parsers, ASIM, collection methods, statistics)
- Alphabetical navigation with letter sub-pages for large indexes
- Quick statistics (counts, percentages)
- Deprecated connectors section (in connectors index)
- Deprecated solutions marked with 🚫 icon (in solutions index)
- Cross-references between solutions, connectors, tables, content, and parsers

> **Solutions-index completeness safety net:** the solutions index is grouped from `solutions_connectors_tables_mapping.csv`, so a solution that produced **no** mapping rows would otherwise be dropped from the index even though its detail page is generated. After grouping, the generator seeds `by_solution` from the **union** of the mapping CSV and `solutions.csv`: any solution present in `solutions.csv` but missing from the mapping CSV is added with an empty-connector placeholder row (empty `connector_id`, so it adds no phantom connector). This guarantees every solution remains linked from `solutions-index.md`. The same seeding is applied in `generate_interactive_docs.py` for `index.html`.


## Interactive HTML Index

**Script:** `generate_interactive_docs.py`

The documentation generator also produces an interactive HTML index page (`index.html`) that provides filterable, sortable tables for all entity types using [DataTables.js](https://datatables.net/). This page is generated automatically as part of `generate_connector_docs.py` and can also be run standalone.

The interactive index is implemented in a separate module (`generate_interactive_docs.py`) that is called by the main documentation generator.

### Tabs

The interactive index has six tabs, each with per-column dropdown filters, global search, click-to-filter, and a "Clear All Filters" notification bar. Content has data-driven content-type subtabs (including hybrid Defender types) and ASIM has data-driven schema subtabs. Both default to **All** and compose with existing searches:

| Tab | Columns | Summary Card |
|-----|---------|-------------|
| **Solutions** | Logo, Solution, Status, Publisher, Support Tier, Connectors, Tables, Content Items | Active Solutions count |
| **Connectors** | Logo, Connector, Status, Publisher, Collection Method, Ingestion API, Solution, Tables | Active Connectors count |
| **Tables** | Table, Discovered Via, Category, Solutions, Connectors, Azure Monitor, Defender XDR | Total Tables count |
| **Content** | Name, Type, Source, Solution, Description | Total Content Items count |
| **Parsers** | Parser, Source, Solution, Tables | Total Parsers count |
| **ASIM** | Parser, Schema, Type, Product, Version, Solutions | Total ASIM Parsers count |

### Icons and Legends

Each tab includes a legend explaining the icons used:

- **Status badges**: Active (green), Deprecated (red), Unpublished (orange)
- 🔶 Custom Logs v1 (classic) — tables/connectors using the legacy CLv1 schema
- 📖 Table schema available
- 🔍 Discovered (not listed in solution JSON)
- 📦 In solution package / 📄 Standalone / 🔗 GitHub only — content source indicators

### Features

- **Per-column filters**: Dropdown filters on each column (except logo/count columns)
- **Click-to-filter**: Click any cell value to filter that column
- **Global search**: Full-text search across all columns
- **Clear All Filters**: Yellow notification bar appears when filters are active
- **Entity links**: All entity names link to their individual markdown documentation pages
- **Collection method links**: Method names link to their method index pages
- **Solution logos**: Displayed in Solutions and Connectors tabs
- **Navigation bar**: Links to 📖 Docs (static markdown index) and 📊 Statistics page
- **Tab hash linking**: URL hash fragments (e.g. `index.html#connectors`) activate the corresponding tab on page load, hash change, and back/forward navigation (bfcache)
- **Heading anchors**: HTML entity pages have `id` attributes on all headings, enabling in-page anchor links (e.g. `statistics.html#connectors`)

### Standalone Usage

```bash
python generate_interactive_docs.py \
    --output-dir <docs-directory> \
    --input solutions_connectors_tables_mapping.csv \
    --connectors-csv connectors.csv \
    --solutions-csv solutions.csv \
    --content-items-csv content_items.csv \
    --tables-csv tables_reference.csv \
    --tables-overrides-csv tables.csv \
    --content-tables-csv content_tables_mapping.csv \
    --table-schemas-csv table_schemas.csv \
    --parsers-csv parsers.csv \
    --asim-parsers-csv asim_parsers.csv
```

To place `index.html` at a different location from the docs (e.g. for GitHub Pages which publishes from root):

```bash
python generate_interactive_docs.py \
    --output-dir <docs-directory> \
    --html-output-dir <repo-root> \
    --html-docs-path "Solutions Docs/" \
    --html-index-url "https://<user>.github.io/<repo>/index.html" \
    ...
```

This writes `index.html`, `asim-browser.html` (legacy compatibility), `css/`, `js/`, and `.nojekyll` to `<repo-root>`. The primary schema experience is embedded directly in `index.html#asim`. Because `--html-docs-path` is a relative path (not an absolute URL), the generator also converts every `.md` file under the docs directory to a styled `.html` page and updates `index.html` links to point to the `.html` versions. A `page.css` stylesheet is written to `<repo-root>/css/` for the entity pages. Each HTML entity page includes navigation back to the primary ASIM view at `index.html#asim`. Links from static Markdown pages use the equivalent `--html-index-url` route and preserve the generated Markdown alongside the HTML copies.

> **Note:** The `.nojekyll` file disables Jekyll processing on GitHub Pages. This is required because generated connector docs contain `{{` sequences from Azure deployment template URIs, which Jekyll's Liquid engine misinterprets as template variables. Without `.nojekyll`, the GitHub Pages build will fail with Liquid syntax errors.

### Synchronization with Static Indexes

The interactive HTML index and static markdown indexes (solutions-index.md, connectors-index.md, tables-index.md, content-index.md, parsers-index.md, asim-index.md) should present the same data with the same filtering rules. When modifying either, ensure the following stay in sync:

- Data filtering/inclusion rules (which entities to show, discovered vs. in-solution)
- Status classification logic (Active/Deprecated/Unpublished)
- Icon usage and legend entries
- Link generation (entity links, collection method links, content source)
- Special-case handling (placeholder names, "GitHub Only" non-clickable, Standalone non-linked)

## AI-Rendered Setup Instructions and Permissions

The "Setup Instructions" and "Permissions" sections in the generated connector documentation are **automatically rendered from connector UI definition files**. These sections interpret the UI-centric JSON structures that define the Azure Portal configuration interface and convert them into readable documentation.

### ⚠️ Important Disclaimer

**These AI-rendered instructions and permissions may not be fully accurate.** They are generated by interpreting UI definition metadata and should always be verified against the actual Microsoft Sentinel portal before implementation. The content provides a helpful starting point but is not a substitute for official documentation or hands-on portal verification.

### How It Works

The rendering process involves several steps:

1. **JSON Parsing**: The script extracts `instructionSteps` and `permissions` objects from connector definition files in the Solutions directory
2. **UI Type Detection**: Each instruction step has a `type` property (e.g., `DataConnectorsGrid`, `ContextPane`, `GCPGrid`) that determines how it should be interpreted
3. **Permissions Schema Parsing**: Permission objects are rendered according to the Microsoft Sentinel permissions schema, including:
   - **resourceProvider**: Azure resource provider permissions with scope, required actions (read/write/delete/action)
   - **customs**: Custom prerequisites with names and descriptions
   - **licenses**: Required Microsoft 365 licenses with friendly names
   - **tenant**: Azure AD tenant permissions with required roles
4. **AI-Powered Rendering**: Specialized handlers for each UI type convert the JSON structure into descriptive markdown:
   - Form fields (textboxes, dropdowns) are described with their purposes and validation requirements
   - Management grids and data selectors are explained with their configuration options
   - Portal-only interfaces are identified and marked with clear indicators
   - Permission requirements are formatted with clear scope and action descriptions
5. **Markdown Formatting**: The rendered content is formatted with emoji indicators, step numbers, and disclaimers

### UI Types Supported

The script includes specialized handlers for connector UI configuration types based on the [official Microsoft Sentinel data connector UI definitions reference](https://learn.microsoft.com/en-us/azure/sentinel/data-connector-ui-definitions-reference#instructionsteps):

**Standard Instruction Types:**

- **OAuthForm**: OAuth authentication forms with client credentials
- **Textbox**: Input fields for text, passwords, numbers, and email addresses
- **Dropdown**: Selection lists with single or multi-select options
- **Markdown**: Formatted text content with links and formatting
- **CopyableLabel**: Text fields with copy-to-clipboard functionality
- **InfoMessage**: Inline information messages with contextual help
- **ConnectionToggleButton**: Connect/disconnect toggle controls
- **InstructionStepsGroup**: Collapsible groups of nested instructions
- **InstallAgent**: Links to Azure portal sections for agent installation (18 link types supported)

**UI-Centric Configuration Types:**

- **DataConnectorsGrid**: Interactive data connector management interface with enable/disable controls
- **ContextPane**: Sidebar configuration panels with detailed settings
- **GCPGrid** / **GCPContextPane**: Google Cloud Platform specific configuration interfaces
- **AADDataTypes**: Azure Active Directory data type selectors
- **MCasDataTypes**: Microsoft Defender for Cloud Apps data type selectors  
- **OfficeDataTypes**: Microsoft 365 data type selectors

Instructions for 74 connectors using these UI-centric configuration interfaces have been enhanced with AI-rendered setup guidance.

### Example Output

Instructions are formatted with:

- 📋 Portal-only interfaces clearly marked
- 📝 Form fields with descriptions and placeholders
- ⚠️ Disclaimers about AI generation and accuracy
- 🔗 Links to GitHub connector definition files

## Additional Documentation Sources

The documentation generator enriches pages with content from markdown files in the Solutions directory:

### Release Notes (Solution Pages)

The script looks for `ReleaseNotes.md` in each solution's root directory (e.g., `Solutions/{SolutionName}/ReleaseNotes.md`). If found, the release notes are included in the solution documentation page under a "Release Notes" section. This typically includes a version history table with dates and change descriptions.

### Connector Documentation Files (Connector Pages)

The script attempts to find and include markdown documentation associated with each connector. The association rules are:

1. **Dedicated subfolder**: If the connector has a dedicated subfolder in the Data Connectors directory with `.md` files (e.g., `Data Connectors/ConnectorName/*.md`), the README.md is preferred, otherwise the first `.md` file found is used.

2. **Filename-based association**: Any `.md` file with a name matching the connector ID (e.g., `ConnectorName.md` or `ConnectorName_README.md`).

3. **Single connector fallback**: If a solution has only one connector and there are `.md` files directly in the Data Connectors folder, README.md is preferred, otherwise the first `.md` file is used.

The documentation content is included in an "Additional Documentation" section with a link to the source file in GitHub.

> **Note**: The generator searches for all markdown files (`.md`) in the `Data Connectors` folder and its subfolders, following various naming conventions used across solutions.

### Schema Reference Documentation Links

Table pages automatically include a "Schema References" section with official Microsoft Learn documentation for field/column information. This section provides:

- **Specific schema documentation** for known tables (e.g., SecurityAlert, DNS tables via AMA) when applicable
- **General data source schema reference** as a fallback for all other tables
- Direct links to authoritative Microsoft documentation for field definitions and data types

The schema references are configured in the `TABLE_SCHEMA_REFERENCES` mapping in `generate_connector_docs.py` and currently include:

| Table(s) | Reference | URL |
|----------|-----------|-----|
| (General) | Data Source Schema Reference | https://learn.microsoft.com/en-us/azure/sentinel/data-source-schema-reference |
| SecurityAlert | Security Alert Schema | https://learn.microsoft.com/en-us/azure/sentinel/security-alert-schema |
| DnsEvents, DnsInventory, AMA_DNS | DNS AMA Fields Reference | https://learn.microsoft.com/en-us/azure/sentinel/dns-ama-fields |

To add or modify schema references for additional tables, update the `TABLE_SCHEMA_REFERENCES` dictionary in `generate_connector_docs.py` with the table name as key and the Microsoft Learn URL as value.

## Documentation Overrides and Additional Information

The `--overrides-csv` option allows you to add curated documentation links to table, connector, and solution pages through an "Additional Information" section.

### Override File Format

The override CSV uses the same format as the main override system (see [main README](../README.md)):

```csv
Entity,Pattern,Field,Value
table,CommonSecurityLog,additional_information,"[CEF Field Mapping Reference](https://learn.microsoft.com/en-us/azure/sentinel/cef-syslog-ama-overview#cef-field-mapping)"
connector,CEF,additional_information,"[Get CEF-formatted logs from your device](https://learn.microsoft.com/en-us/azure/sentinel/connect-cef-ama)"
```

### Supported Entities

- **table**: Adds Additional Information section to table pages (after the attributes table)
- **connector**: Adds Additional Information section to connector pages (before Additional Documentation)
- **solution**: Adds Additional Information section to solution pages (before Additional Documentation)

### Field Format

The `additional_information` field value should be valid markdown, typically links to Microsoft Learn documentation:

```csv
table,SecurityEvent,additional_information,"[Windows Security Event ID Reference](https://learn.microsoft.com/en-us/windows-server/identity/ad-ds/plan/appendix-l--events-to-monitor)"
```

The pattern field supports regex matching (case-insensitive), allowing wildcards like `SecurityEvent|WindowsEvent|Event` to apply the same override to multiple entities.

### Default Overrides

The default `solution_analyzer_overrides.csv` includes 21 curated documentation links for key tables and connectors:

- **Tables**: CommonSecurityLog, Syslog, SecurityAlert, SecurityEvent, WindowsEvent, Event, ASimDnsActivityLogs, DnsEvents, MicrosoftPurviewInformationProtection, SigninLogs, AuditLogs, OfficeActivity
- **Connectors**: CEF, CefAma, Syslog, SyslogAma, SecurityEvents, WindowsSecurityEvents, DNS, AzureActiveDirectory, Office365

## Usage in Pipeline

The recommended order of script execution:

1. **`compare_connector_catalogs.py`** - Generate comparison data between solution and standalone connectors
2. **`collect_table_info.py`** - Generate `tables_reference.csv` with Azure Monitor metadata
3. **`map_solutions_connectors_tables.py`** - Generate mappings and the local field maps using `tables_reference.csv` and table schemas.
4. **`generate_connector_docs.py`** - Generate documentation from the same snapshot. For a split site root and entity directory, follow the [publication layout](../README.md#recommended-order).

By default, `generate_connector_docs.py` handles steps 1-3 automatically unless `--skip-input-generation` is specified.
