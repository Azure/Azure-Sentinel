# Microsoft Sentinel Solutions Documentation

> **📍 Documentation Moved**
>
> The generated documentation for Microsoft Sentinel Solutions, Connectors, and Tables has been moved to a separate repository to reduce the size of the Azure-Sentinel repo.

## 🔗 Full Documentation

**Repository:** [github.com/oshezaf/sentinelninja](https://github.com/oshezaf/sentinelninja/tree/main/Solutions%20Docs)

| Index | Description | Direct Link |
|:------|:------------|:------------|
| **Solutions** | Solutions with connector and content details | [View Solutions](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/solutions-index.md) |
| **Connectors** | Connectors with collection methods and tables | [View Connectors](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/connectors-index.md) |
| **Tables** | Tables with Azure Monitor schema | [View Tables](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/tables-index.md) |
| **Content** | Content items (analytics, hunting, playbooks) | [View Content](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/content/content-index.md) |
| **Parsers** | Solution and legacy parsers | [View Parsers](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/parsers/parsers-index.md) |
| **ASIM** | ASIM parsers by schema | [View ASIM Parsers](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/asim/asim-index.md) |
| **ASIM Products** | ASIM parsers by product | [View ASIM Products](https://github.com/oshezaf/sentinelninja/blob/main/Solutions%20Docs/asim/asim-products-index.md) |

## Generate Locally

On content and parser pages, **Fields Used** lists the source columns referenced per table. See [AADUserInfo](https://oshezaf.github.io/sentinelninja/Solutions%20Docs/parsers/aaduserinfo.html) for an example. For converted Defender content, **Source** links to the original and **GitHub** links to the current artifact.

Set `SITE_ROOT` to an external output directory. Run both commands from the same checkout: the CSV download alone does not include the mapper's local field maps.

```bash
cd "Tools/Solutions Analyzer"

python map_solutions_connectors_tables.py
python generate_connector_docs.py --skip-input-generation --output-dir "$SITE_ROOT" --html-output-dir "$SITE_ROOT"
```

See the [main README](../README.md) for full documentation on the analysis tools.
