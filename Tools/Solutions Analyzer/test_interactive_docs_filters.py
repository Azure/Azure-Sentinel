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
            },
            {
                "name": "ASimDns",
                "schema": "Dns",
                "type": "Unifying",
                "product": "",
                "version": "1.0.0",
                "solutions": "",
            },
        ]

        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir) / "index.html"
            interactive._write_index_html(
                output, [], [], [], content_data, [], asim_data
            )
            html = output.read_text(encoding="utf-8")

        for table_id in ("content-table", "asim-table"):
            group = f'data-table-id="{table_id}"'
            self.assertIn(group, html)
            self.assertIn(
                'class="nav-link active" type="button" data-filter-value="" '
                'aria-pressed="true"',
                html,
            )
        self.assertIn(
            'data-filter-value="custom_detection" aria-pressed="false">'
            "Defender Custom Detection</button>",
            html,
        )
        self.assertIn(
            'data-filter-value="defender_workbook" aria-pressed="false">'
            "Defender Workbook</button>",
            html,
        )
        self.assertIn('data-content-type="custom_detection"', html)
        self.assertIn('data-asim-schema="Authentication"', html)
        self.assertIn('data-filter-value="Dns"', html)
        self.assertIn(
            'data-filter-href="asim-browser.html#authentication"', html
        )
        self.assertIn(
            'data-subfilter-doc-link>📖 Schema fields and definitions</a>',
            html,
        )

    def test_subfilters_compose_and_are_cleared_with_table_filters(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "app.js"
            interactive._write_js(path)
            script = path.read_text(encoding="utf-8")

        self.assertIn("$.fn.dataTable.ext.search.push", script)
        self.assertIn("row.getAttribute(filter.attribute) === filter.value", script)
        self.assertIn("var hasFilter = !!api.search() || hasSubfilter(tableId);", script)
        self.assertIn("resetSubfilter(tableId);", script)
        self.assertIn("table.draw();", script)
        self.assertIn('$(this).closest(\'.subfilter-tabs\')', script)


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
