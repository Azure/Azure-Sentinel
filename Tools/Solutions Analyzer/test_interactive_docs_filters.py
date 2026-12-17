import csv
import importlib.util
import tempfile
import unittest
from pathlib import Path
from typing import Dict, List


ANALYZER_DIR = Path(__file__).resolve().parent


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


interactive = load_module(
    "solution_analyzer_interactive_filters_test_target",
    ANALYZER_DIR / "generate_interactive_docs.py",
)
asim_browser = load_module(
    "solution_analyzer_asim_browser_test_target",
    ANALYZER_DIR / "generate_asim_browser.py",
)


def write_csv(
    path: Path, fieldnames: List[str], rows: List[Dict[str, str]]
) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


class InteractiveFilterTests(unittest.TestCase):
    def test_content_and_asim_subtabs_default_to_all_and_preserve_raw_types(self):
        content_items = {
            "Hybrid": [
                {
                    "content_type": "custom_detection",
                    "content_name": "Converted detection",
                    "content_description": "A converted detection",
                },
                {
                    "content_type": "defender_workbook",
                    "content_name": "Defender workbook",
                    "content_description": "A Defender workbook",
                },
            ]
        }
        content_data = interactive.build_content_table_data(content_items)
        asim_data = [
            {
                "name": "ASimAuthentication",
                "schema": "Authentication",
                "type": "Unifying",
                "product": "",
                "version": "1.0.0",
                "solutions": "",
                "tables": "Authentication_CL",
                "references": "https://learn.example/authentication",
            },
            {
                "name": "ASimDns",
                "schema": "Dns",
                "type": "Unifying",
                "product": "",
                "version": "1.0.0",
                "solutions": "",
                "tables": "DnsEvents",
                "references": "",
            },
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            fields_csv = Path(temp_dir) / "asim_fields.csv"
            write_csv(
                fields_csv,
                [
                    "schema", "schema_type", "field_name", "field_class",
                    "physical_type", "logical_type", "entity", "role",
                    "refers_to", "description", "example", "source", "doc_url",
                ],
                [{
                    "schema": "Authentication",
                    "schema_type": "event",
                    "field_name": "ActorUsername",
                    "field_class": "Mandatory",
                    "physical_type": "string",
                    "logical_type": "Username",
                    "entity": "user",
                    "role": "actor",
                    "description": "The username of the actor.",
                    "example": "alice",
                    "source": "SchemaDoc",
                    "doc_url": "https://learn.example/authentication",
                }],
            )
            output = Path(temp_dir) / "index.html"
            interactive._write_index_html(
                output, [], [], [], content_data, [], asim_data, fields_csv
            )
            html = output.read_text(encoding="utf-8")

        self.assertIn('data-table-id="content-table"', html)
        self.assertIn(
            'data-table-ids="asim-fields-table,asim-table"',
            html,
        )
        self.assertIn(
            'class="nav-link active" type="button" data-filter-value="" '
            'aria-pressed="true"',
            html,
        )
        self.assertIn(
            'data-filter-value="custom_detection" aria-pressed="false">'
            "ISOC Customer Detections</button>",
            html,
        )
        self.assertIn(
            'data-filter-value="defender_workbook" aria-pressed="false">'
            "ISOC Workbooks</button>",
            html,
        )
        self.assertIn('data-content-type="custom_detection"', html)
        self.assertIn('data-asim-schema="Authentication"', html)
        self.assertIn('data-filter-value="Dns"', html)
        self.assertIn(
            'data-count-view="fields" role="group" '
            'aria-label="Filter ASIM fields and parsers by schema"',
            html,
        )
        self.assertIn(
            'data-filter-value="" aria-pressed="true" '
            'data-count-fields="1" data-count-parsers="2">',
            html,
        )
        self.assertIn(
            'data-filter-value="Authentication" aria-pressed="false" '
            'data-count-fields="1" data-count-parsers="1">',
            html,
        )
        self.assertIn(
            'data-filter-value="Dns" aria-pressed="false" '
            'data-count-fields="0" data-count-parsers="1">',
            html,
        )
        self.assertIn(
            'data-asim-count-view="fields">1</span>',
            html,
        )
        self.assertIn(
            'data-asim-count-view="parsers">2</span>',
            html,
        )
        self.assertIn('id="asim-fields-view-tab"', html)
        self.assertIn('id="asim-parsers-view-tab"', html)
        self.assertIn('id="asim-fields-table"', html)
        self.assertIn('id="asim-table"', html)
        self.assertIn('data-asim-schema-reference="Authentication"', html)
        self.assertIn("The username of the actor.", html)
        self.assertNotIn('href="asim-browser.html"', html)

    def test_content_type_tabs_use_plural_display_labels_without_renaming_types(self):
        expected = {
            "analytic_rule": "Analytic Rules",
            "custom_detection": "ISOC Customer Detections",
            "hunting_query": "Hunting Queries",
            "workbook": "Workbooks",
            "defender_workbook": "ISOC Workbooks",
            "playbook": "Playbooks",
            "parser": "Parsers",
            "watchlist": "Watchlists",
            "summary_rule": "Summary Rules",
        }
        for raw_type, label in expected.items():
            self.assertEqual(
                interactive.format_content_type_plural(raw_type),
                label,
            )
            self.assertIn(raw_type, interactive.CONTENT_TYPE_PLURAL_DISPLAY)

    def test_subfilters_compose_and_are_cleared_with_table_filters(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "app.js"
            interactive._write_js(path)
            script = path.read_text(encoding="utf-8")

        self.assertIn("$.fn.dataTable.ext.search.push", script)
        self.assertIn("row.getAttribute(filter.attribute) === filter.value", script)
        self.assertIn("var hasFilter = !!api.search();", script)
        self.assertNotIn("hasSubfilter(tableId)", script)
        self.assertIn("updateSubfilterCounts(asimGroup);", script)
        self.assertIn("updateAsimViewCounts(group, value);", script)
        self.assertIn("resetSubfilter(tableId);", script)
        self.assertIn("table.draw();", script)
        self.assertIn('$(this).closest(\'.subfilter-tabs\')', script)
        self.assertIn("tableIdsForGroup(group).forEach", script)
        self.assertIn("$(e.target).closest('#mainTabs').length", script)

        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "style.css"
            interactive._write_css(path)
            css = path.read_text(encoding="utf-8")

        self.assertIn("overflow: visible;", css)
        self.assertIn("white-space: normal;", css)
        self.assertNotIn("overflow-x: auto;", css.split("/* Embedded ASIM", 1)[0])


class AsimSchemaReferenceTests(unittest.TestCase):
    def test_browser_surfaces_canonical_schema_entity_and_logical_references(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            write_csv(
                root / "asim_fields.csv",
                [
                    "schema", "schema_type", "field_name", "field_class",
                    "physical_type", "logical_type", "entity", "role",
                    "refers_to", "description", "example", "source", "doc_url",
                ],
                [{
                    "schema": "Authentication",
                    "schema_type": "event",
                    "field_name": "EventVendor",
                    "field_class": "Mandatory",
                    "physical_type": "string",
                    "logical_type": "",
                    "entity": "",
                    "role": "",
                    "refers_to": "",
                    "description": "The event vendor.",
                    "example": "Example",
                    "source": "CommonFields",
                    "doc_url": "https://learn.example/common-fields",
                }, {
                    "schema": "Authentication",
                    "schema_type": "event",
                    "field_name": "ActorUsername",
                    "field_class": "Mandatory",
                    "physical_type": "string",
                    "logical_type": "Username",
                    "entity": "user",
                    "role": "actor",
                    "refers_to": "",
                    "description": "The username of the actor.",
                    "example": "alice",
                    "source": "SchemaDoc",
                    "doc_url": "https://learn.example/authentication",
                }],
            )
            write_csv(
                root / "asim_parsers.csv",
                [
                    "schema", "parser_type", "parser_name", "parser_version",
                    "product_name", "tables", "associated_solutions", "references",
                ],
                [{
                    "schema": "Authentication",
                    "parser_type": "source",
                    "parser_name": "ASimAuthenticationExample",
                    "parser_version": "1.0.0",
                    "product_name": "Example",
                    "tables": "Example_CL",
                    "associated_solutions": "Example solution",
                    "references": "",
                }, {
                    "schema": "EmailEvent",
                    "parser_type": "source",
                    "parser_name": "ASimEmailEventExample",
                    "parser_version": "1.0.0",
                    "product_name": "Example",
                    "tables": "EmailEvents",
                    "associated_solutions": "",
                    "references": (
                        "[ASIM Email Event Schema]"
                        "(https://learn.example/email-event);"
                    ),
                }],
            )
            write_csv(
                root / "asim_entity_fields.csv",
                ["entity", "doc_url"],
                [{
                    "entity": "User",
                    "doc_url": "https://learn.example/entity-user",
                }],
            )
            write_csv(
                root / "asim_logical_types.csv",
                ["name", "description", "doc_url"],
                [{
                    "name": "Username",
                    "description": "A username.",
                    "doc_url": "https://learn.example/type-username",
                }],
            )

            output = asim_browser.generate_asim_browser(
                fields_csv=root / "asim_fields.csv",
                parsers_csv=root / "asim_parsers.csv",
                output_dir=root,
                docs_base_path="docs/",
                index_url="index.html#asim",
                link_extension=".html",
            )
            html = output.read_text(encoding="utf-8")

        self.assertIn("Event schema", html)
        self.assertIn(
            '<a href="https://learn.example/authentication">'
            "Official Microsoft Learn reference</a>",
            html,
        )
        self.assertIn(
            '<a href="https://learn.example/entity-user">User</a>',
            html,
        )
        self.assertIn(
            '<a href="https://learn.example/type-username">Username</a>',
            html,
        )
        self.assertIn("The username of the actor.", html)
        self.assertIn('href="index.html#asim"', html)
        self.assertIn('id="emailevent-pane"', html)
        self.assertIn(
            'href="https://learn.example/email-event">'
            "Official Microsoft Learn reference</a>",
            html,
        )
        self.assertIn(
            "No schema field metadata is available in the current ASIM fields dataset.",
            html,
        )


if __name__ == "__main__":
    unittest.main()
