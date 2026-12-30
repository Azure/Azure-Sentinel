import ast
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path


ANALYZER_DIR = Path(__file__).resolve().parent
REPO_ROOT = ANALYZER_DIR.parents[1]


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


analyzer = load_module(
    "solution_analyzer_hybrid_test_target",
    ANALYZER_DIR / "map_solutions_connectors_tables.py",
)
docs = load_module(
    "solution_analyzer_hybrid_docs",
    ANALYZER_DIR / "generate_connector_docs.py",
)


def custom_detection_yaml(*, content_id: str, source: bool = True) -> str:
    provenance = ""
    if source:
        provenance = """
contentProvenance:
  source:
    kind: AnalyticsRule
    id: source-rule-id
    path: Analytic Rules/Rule.yaml
"""
    return f"""kind: CustomDetection
version: 1.2.3
schemaVersion: 1.0.0
resourceType: Microsoft.Security/detectionRules
apiVersion: 2026-06-01-preview
requiredDataConnectors:
- connectorId: ExampleConnector
  dataTypes:
  - ExampleTable_CL
contentProvenance:
  requiredWorkloads:
  - workload: sentinel
    dataTypes:
    - ExampleTable_CL
  requiredDataConnectors:
  - connectorId: ExampleConnector
    dataTypes:
    - ExampleTable_CL
{provenance.split("contentProvenance:", 1)[1] if provenance else "  conversion:\n    status: native"}
properties:
  id: {content_id}
  displayName: Nested custom detection
  status: disabled
  queryCondition:
    queryText: |
      ExampleTable_CL
      | where EventType == "Example"
  detectionAction:
    alertTemplate:
      severity: high
      description: Detects an example
      tactics:
      - tactic: Discovery
        techniques:
        - technique: T1010
"""


class HybridContentModelTests(unittest.TestCase):
    def test_custom_detection_uses_nested_identity_query_status_and_provenance(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "Detection.yaml"
            path.write_text(
                custom_detection_yaml(
                    content_id="xdr-11111111-1111-1111-1111-111111111111"
                ),
                encoding="utf-8",
            )
            item = analyzer.extract_content_item_from_custom_detection(
                path, "Example", "Example"
            )

        self.assertIsNotNone(item)
        self.assertEqual(item["content_id"], "xdr-11111111-1111-1111-1111-111111111111")
        self.assertIn("ExampleTable_CL", item["content_query"])
        self.assertEqual(item["content_status"], "disabled")
        self.assertEqual(item["deployment_scope"], "tenant")
        self.assertEqual(item["provenance_kind"], "converted")
        self.assertEqual(item["source_content_id"], "source-rule-id")
        dependency_types = {edge["dependency_type"] for edge in item["_content_dependencies"]}
        self.assertEqual(
            dependency_types,
            {"data_connector", "data_type", "workload", "source_content"},
        )
        unresolved = analyzer.extract_content_dependencies(
            {"requiredDataConnectors": [{"dataTypes": ["Unresolved_CL"]}]}
        )
        self.assertTrue(
            any(
                edge["dependency_type"] == "data_connector"
                and edge["dependency_id"] == ""
                and "unresolved" in edge["dependency_evidence"]
                for edge in unresolved
            )
        )

    def test_native_detection_without_source_relation_is_not_fabricated_as_converted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "Native.yaml"
            path.write_text(
                custom_detection_yaml(
                    content_id="xdr-22222222-2222-2222-2222-222222222222",
                    source=False,
                ),
                encoding="utf-8",
            )
            item = analyzer.extract_content_item_from_custom_detection(
                path, "Example", "Example"
            )

        self.assertEqual(item["provenance_kind"], "native")
        self.assertEqual(item["source_content_id"], "")
        self.assertFalse(
            any(
                edge["dependency_type"] == "source_content"
                for edge in item["_content_dependencies"]
            )
        )
        self.assertEqual(
            analyzer._extract_content_provenance(
                {"kind": "CustomDetection"}
            )["provenance_kind"],
            "native",
        )

    def test_recursive_workbook_queries_and_workspace_function_edges(self):
        data = {
            "version": "Notebook/1.0",
            "items": [
                {
                    "type": 12,
                    "content": {
                        "items": [
                            {
                                "content": {
                                    "query": "DeviceEvents | take 1",
                                    "queryType": "advancedHunting",
                                }
                            }
                        ]
                    },
                },
                {
                    "content": {
                        "query": "EmailEvents | take 1",
                        "queryType": "advancedHunting",
                    }
                },
            ],
            "xdrMetadata": {
                "contentId": "workbook-content-id",
                "instanceId": "workbook-instance-id",
                "version": "2.0.0",
                "schemaVersion": "1.0.0",
                "displayName": "Example workbook",
            },
            "contentProvenance": {
                "source": {
                    "path": "Workbooks/Example.json",
                    "contentId": "sentinel-workbook",
                },
                "requiredWorkloads": [{"workload": "sentinel", "dataTypes": ["DeviceEvents"]}],
                "conversion": {
                    "queries": [
                        {"workspaceFunctions": ["ExampleFunction"]}
                    ]
                },
            },
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "Example.json"
            path.write_text(json.dumps(data), encoding="utf-8")
            item = analyzer.extract_content_item_from_workbook(
                path, "Example", "Example", "defender_workbook"
            )

        self.assertEqual(item["content_id"], "workbook-content-id")
        self.assertEqual(item["content_instance_id"], "workbook-instance-id")
        self.assertEqual(item["content_query_count"], 2)
        self.assertEqual(item["query_surface"], "advanced_hunting")
        self.assertEqual(item["source_content_path"], "Workbooks/Example.json")
        self.assertIn(
            "workspace_function",
            {edge["dependency_type"] for edge in item["_content_dependencies"]},
        )

        tables = []
        for query in item["_content_queries"]:
            query_tables, _ = analyzer.extract_tables_from_content_query(
                query, set(), {}, return_rejected=True
            )
            tables.extend(query_tables)
        self.assertEqual(set(tables), {"DeviceEvents", "EmailEvents"})

    def test_workbook_collection_preserves_list_metadata_without_crashing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "WorkbookMetadata.json"
            path.write_text(json.dumps([{"title": "Metadata"}]), encoding="utf-8")
            item = analyzer.extract_content_item_from_workbook(
                path, "Example", "Example"
            )
        self.assertIsNotNone(item)
        self.assertEqual(item["content_query_status"], "no_query")

    def test_manifest_aliases_path_selection_missing_and_catalog_state(self):
        content_id_a = "xdr-aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        content_id_b = "xdr-bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"
        missing = "XDR Detections/missing.yaml"

        with tempfile.TemporaryDirectory() as temp_dir:
            solution_dir = Path(temp_dir) / "Example"
            for subdir, content_id in (("a", content_id_a), ("b", content_id_b)):
                path = solution_dir / "XDR Detections" / subdir / "same.yaml"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(
                    custom_detection_yaml(content_id=content_id),
                    encoding="utf-8",
                )
            legacy_path = solution_dir / "Analytic Rules" / "nested" / "Legacy.yaml"
            legacy_path.parent.mkdir(parents=True, exist_ok=True)
            legacy_path.write_text(
                """id: legacy-rule
name: Legacy rule
description: Existing analytic rule
query: DeviceEvents | take 1
severity: Medium
status: Available
kind: Scheduled
""",
                encoding="utf-8",
            )

            issues = []
            items = analyzer.collect_content_items(
                solution_dir,
                "Example",
                "Example",
                {
                    "Custom Detections": [
                        "XDR Detections/a/same.yaml",
                        missing,
                    ],
                    "Analytic Rules": ["Analytic Rules/Legacy.yaml"],
                    "Future Content": ["Future/Unmodeled.yaml"],
                },
                issues,
            )

        by_path = {item["content_relative_path"]: item for item in items}
        self.assertEqual(
            by_path["XDR Detections/a/same.yaml"]["manifest_selection_state"],
            "selected",
        )
        self.assertEqual(
            by_path["XDR Detections/b/same.yaml"]["manifest_selection_state"],
            "found_not_selected",
        )
        self.assertTrue(all(item["catalog_state"] == "not_checked" for item in items))
        legacy = next(item for item in items if item["content_type"] == "analytic_rule")
        self.assertEqual(legacy["not_in_solution_json"], "false")
        self.assertEqual(legacy["manifest_selection_state"], "selected")
        self.assertEqual(legacy["content_id"], "legacy-rule")
        self.assertTrue(
            any(issue["reason"] == "manifest_unknown_content_kind" for issue in issues)
        )
        self.assertTrue(
            any(
                issue["reason"] == "manifest_content_missing"
                and issue["relevant_file"] == missing.lower()
                for issue in issues
            )
        )
        self.assertTrue(
            all(
                "custom_detection"
                in analyzer.get_manifest_content_paths({key: ["XDR Detections/a.yaml"]})
                for key in ("XDR Detections", "Custom Detections")
            )
        )

    def test_package_payload_registration_dedup_and_unknown_kind_diagnostics(self):
        content_id = "xdr-cccccccc-cccc-cccc-cccc-cccccccccccc"
        package = {
            "resources": [
                {
                    "type": "Microsoft.Resources/deployments",
                    "properties": {
                        "template": {
                            "resources": {
                                "rule": {
                                    "type": "Microsoft.Security/detectionRules@2026-06-01-preview",
                                    "properties": {"id": content_id},
                                }
                            }
                        }
                    },
                },
                {
                    "type": "Microsoft.OperationalInsights/workspaces/providers/contentTemplates",
                    "properties": {
                        "contentKind": "CustomDetection",
                        "contentId": content_id,
                        "version": "1.2.3",
                        "mainTemplate": {
                            "resources": {
                                "rule": {
                                    "type": "Microsoft.Security/detectionRules@2026-06-01-preview",
                                    "properties": {"id": content_id},
                                }
                            }
                        },
                    },
                },
                {
                    "type": "Microsoft.Resources/deployments",
                    "properties": {"contentKind": "FutureContent"},
                },
            ]
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "mainTemplate.json"
            path.write_text(json.dumps(package), encoding="utf-8")
            issues = []
            found, records = analyzer.collect_package_content_evidence(
                path,
                issues,
                solution_name="Example",
                solution_folder="Example",
            )
            item = {
                "content_id": content_id,
                "content_instance_id": "",
                "is_published": "false",
            }
            analyzer.apply_package_evidence(item, found, records)

        self.assertTrue(found)
        self.assertEqual(item["package_state"], "payload_and_registration")
        self.assertEqual(item["package_content_version"], "1.2.3")
        self.assertEqual(item["is_published"], "false")
        self.assertEqual(
            [issue["reason"] for issue in issues],
            ["package_unknown_content_kind"],
        )

    def test_csv_contracts_preserve_legacy_prefix_and_mapping(self):
        expected_legacy = [
            "content_id", "content_name", "content_type", "content_description",
            "content_file", "content_readme_file", "content_github_url",
            "content_severity", "content_status", "content_kind", "content_tactics",
            "content_techniques", "content_required_connectors",
            "content_query_status", "content_event_vendor", "content_event_product",
            "content_filter_fields", "associated_connectors", "associated_solutions",
            "content_source", "metadata_source_kind", "metadata_author",
            "metadata_support_tier", "metadata_categories", "not_in_solution_json",
            "solution_name", "solution_folder", "solution_github_url", "is_published",
        ]
        self.assertEqual(
            analyzer.CONTENT_ITEMS_FIELDNAMES[:len(expected_legacy)],
            expected_legacy,
        )
        self.assertEqual(
            analyzer.CONTENT_ITEMS_FIELDNAMES[-3:],
            [
                "legacy_workbook_metadata",
                "alternative_content_sources",
                "content_description_source",
            ],
        )
        self.assertEqual(
            analyzer.CONTENT_TABLES_MAPPING_FIELDNAMES,
            [
                "solution_name", "solution_folder", "solution_github_url",
                "content_type", "content_id", "content_name", "content_file",
                "table_name", "table_usage", "source_parser", "is_published",
            ],
        )
        upload_tree = ast.parse(
            (ANALYZER_DIR / "upload_to_kusto.py").read_text(encoding="utf-8")
        )
        files_assignment = next(
            node
            for node in upload_tree.body
            if isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "SOLUTION_ANALYZER_FILES"
        )
        uploader_contract = dict(ast.literal_eval(files_assignment.value))
        self.assertEqual(
            uploader_contract["content_items.csv"],
            "solution_analyzer_content_items_lookup",
        )
        self.assertEqual(
            uploader_contract["content_tables_mapping.csv"],
            "solution_analyzer_content_tables_mapping",
        )
        self.assertEqual(
            uploader_contract["content_dependencies.csv"],
            "solution_analyzer_content_dependencies",
        )

    def test_docs_accept_rows_without_optional_hybrid_fields(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            item = {
                "content_id": "legacy-id",
                "content_name": "Legacy content",
                "content_type": "workbook",
                "content_file": "Legacy.json",
                "solution_name": "Example",
                "solution_folder": "Example",
                "content_query_status": "no_query",
                "content_source": "Solution",
            }
            pages = docs.generate_content_item_pages(
                {"Example": [item]},
                {},
                output,
            )
            self.assertEqual(pages, 1)
            self.assertTrue(any((output / "content").glob("*.md")))

    def test_github_only_workbook_keeps_table_mapping_after_display_grouping(self):
        item = {
            "content_id": "",
            "content_name": "Legacy Workbook",
            "content_type": "workbook",
            "content_file": "Legacy.json",
            "solution_name": "GitHub Only",
            "solution_folder": "",
            "content_query_status": "has_query",
            "content_source": "GitHub Only",
        }
        mapping = {
            "content_id": "",
            "content_name": "Legacy Workbook",
            "content_type": "workbook",
            "content_file": "Legacy.json",
            "solution_name": "",
            "solution_folder": "",
        }
        self.assertEqual(
            docs.get_content_item_key(item),
            docs.get_content_item_key(mapping),
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            docs.generate_content_item_pages(
                {"GitHub Only": [item]},
                {docs.get_content_item_key(mapping): [("ExampleTable_CL", "read")]},
                output,
            )
            page = next((output / "content").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("## Tables Used", page)
        self.assertIn("ExampleTable_CL", page)

    def test_legacy_workbook_metadata_only_fills_missing_values(self):
        catalog = {
            "workbookKey": "ExampleWorkbook",
            "title": "Catalog title",
            "description": "Catalog description",
            "provider": "Catalog provider",
            "version": "2.0.0",
            "dataConnectorsDependencies": ["CatalogConnector"],
            "dataTypesDependencies": ["CatalogTable_CL"],
        }
        explicit = {
            "content_name": "Authored title",
            "content_description": "Authored description",
            "content_version": "3.0.0",
            "content_required_connectors": "AuthoredConnector",
            "metadata_author": "Authored provider",
            "_workbook_name_explicit": True,
        }
        analyzer.merge_legacy_workbook_metadata(explicit, catalog)
        self.assertEqual(explicit["content_name"], "Authored title")
        self.assertEqual(explicit["content_description"], "Authored description")
        self.assertEqual(explicit["content_version"], "3.0.0")
        self.assertEqual(explicit["content_required_connectors"], "AuthoredConnector")
        self.assertEqual(explicit["metadata_author"], "Authored provider")
        self.assertTrue(explicit["legacy_workbook_metadata"])

        missing = {
            "content_name": "Example.json",
            "content_file": "Example.json",
            "content_description": "",
            "content_version": "",
            "content_required_connectors": "",
            "metadata_author": "",
            "_workbook_name_explicit": False,
        }
        analyzer.merge_legacy_workbook_metadata(missing, catalog)
        self.assertEqual(missing["content_name"], "Catalog title")
        self.assertEqual(missing["content_description"], "Catalog description")
        self.assertEqual(
            missing["content_description_source"],
            "legacy_workbook_catalog",
        )
        self.assertEqual(missing["content_version"], "2.0.0")
        self.assertEqual(missing["content_required_connectors"], "CatalogConnector")
        self.assertEqual(missing["metadata_author"], "Catalog provider")

    def test_exact_renamed_workbook_copy_prefers_solution_and_preserves_source(self):
        workbook_a = {
            "version": "Notebook/1.0",
            "items": [{"content": {"query": "ExampleTable_CL | take 1"}}],
        }
        workbook_b = {
            "items": [{"content": {"query": "ExampleTable_CL | take 1"}}],
            "version": "Notebook/1.0",
        }
        solution = {
            "content_name": "CurrentName",
            "content_type": "workbook",
            "content_file": "CurrentName.json",
            "content_id": "",
            "content_source": "Solution",
            "solution_name": "Example Solution",
            "solution_folder": "Example Solution",
            "_workbook_normalized_json": analyzer.canonicalize_workbook_json(workbook_a),
            "_workbook_name_explicit": False,
        }
        top_level = {
            "content_name": "Catalog title",
            "content_type": "workbook",
            "content_file": "OldName.json",
            "content_id": "",
            "content_source": "GitHub Only",
            "solution_name": "",
            "solution_folder": "",
            "content_github_url": "https://github.example/Workbooks/OldName.json",
            "legacy_workbook_metadata": json.dumps({"title": "Catalog title", "provider": "Vendor"}),
            "_workbook_normalized_json": analyzer.canonicalize_workbook_json(workbook_b),
        }
        items = [solution, top_level]
        mappings = [
            {"content_type": "workbook", "content_id": "", "content_name": "CurrentName",
             "content_file": "CurrentName.json", "solution_name": "Example Solution",
             "solution_folder": "Example Solution", "table_name": "ExampleTable_CL"},
            {"content_type": "workbook", "content_id": "", "content_name": "Catalog title",
             "content_file": "OldName.json", "solution_name": "", "solution_folder": "",
             "table_name": "ExampleTable_CL"},
        ]

        stats = analyzer.deduplicate_ordinary_workbooks(items, mappings)

        self.assertEqual(items, [solution])
        self.assertEqual(stats["duplicate_top_level"], 1)
        self.assertEqual(len(mappings), 1)
        self.assertEqual(solution["content_name"], "Catalog title")
        self.assertEqual(json.loads(solution["legacy_workbook_metadata"])["provider"], "Vendor")
        self.assertEqual(
            json.loads(solution["alternative_content_sources"]),
            [{
                "evidence": "Full parsed JSON equality",
                "path": "Workbooks/OldName.json",
                "relationship": "exact_parsed_json",
                "url": "https://github.example/Workbooks/OldName.json",
            }],
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            docs.generate_content_item_pages(
                {"Example Solution": [solution]},
                {},
                output,
            )
            page = next((output / "content").glob("*.md")).read_text(encoding="utf-8")
        self.assertIn("## Workbook Catalog Metadata", page)
        self.assertIn("## Alternative Source Locations", page)
        self.assertIn("https://github.example/Workbooks/OldName.json", page)

    def test_exact_workbook_copy_is_attached_to_every_matching_solution(self):
        normalized = analyzer.canonicalize_workbook_json({
            "version": "Notebook/1.0",
            "items": [],
        })
        solution_a = {
            "content_type": "workbook", "content_source": "Solution",
            "content_id": "", "content_name": "A", "content_file": "A.json",
            "solution_name": "A", "solution_folder": "A",
            "_workbook_normalized_json": normalized,
        }
        solution_b = {
            "content_type": "workbook", "content_source": "Solution",
            "content_id": "", "content_name": "B", "content_file": "B.json",
            "solution_name": "B", "solution_folder": "B",
            "_workbook_normalized_json": normalized,
        }
        top_level = {
            "content_type": "workbook", "content_source": "GitHub Only",
            "content_id": "", "content_name": "Shared", "content_file": "Shared.json",
            "solution_name": "", "solution_folder": "",
            "content_github_url": "https://github.example/Workbooks/Shared.json",
            "_workbook_normalized_json": normalized,
        }
        items = [solution_a, solution_b, top_level]

        analyzer.deduplicate_ordinary_workbooks(items, [])

        self.assertEqual(items, [solution_a, solution_b])
        self.assertTrue(solution_a["alternative_content_sources"])
        self.assertTrue(solution_b["alternative_content_sources"])

    def test_query_equivalent_nonidentical_workbooks_and_defender_remain_distinct(self):
        query = "ExampleTable_CL | where Name == \"same\""
        top_level = {
            "content_type": "workbook", "content_source": "GitHub Only",
            "content_id": "", "content_name": "Top", "content_file": "Top.json",
            "solution_name": "", "solution_folder": "",
            "_workbook_normalized_json": analyzer.canonicalize_workbook_json({
                "version": "Notebook/1.0",
                "items": [{"query": query, "parameter": "top"}],
            }),
        }
        solution = {
            "content_type": "workbook", "content_source": "Solution",
            "content_id": "", "content_name": "Solution", "content_file": "Solution.json",
            "solution_name": "Solution", "solution_folder": "Solution",
            "_workbook_normalized_json": analyzer.canonicalize_workbook_json({
                "version": "Notebook/1.0",
                "items": [{"parameter": "solution", "query": query}],
            }),
        }
        defender = {
            "content_type": "defender_workbook", "content_source": "GitHub Only",
            "content_id": "defender-id", "content_name": "Defender",
            "content_file": "Defender.json", "solution_name": "", "solution_folder": "",
            "_workbook_normalized_json": analyzer.canonicalize_workbook_json({
                "version": "Notebook/1.0", "items": [],
            }),
        }
        items = [top_level, solution, defender]

        stats = analyzer.deduplicate_ordinary_workbooks(items, [])

        self.assertEqual(stats["duplicate_top_level"], 0)
        self.assertEqual(items, [top_level, solution, defender])

    def test_1password_query_equivalent_copy_is_linked_but_not_deduplicated(self):
        query = [
            "OnePasswordEventLogs_CL | where EventType == \"signin\"",
            "SigninLogs | take 10",
        ]
        solution = {
            "content_name": "1Password",
            "content_type": "workbook",
            "content_file": "1Password.json",
            "content_relative_path": "Workbooks/1Password.json",
            "content_id": "",
            "content_source": "Solution",
            "solution_name": "1Password",
            "solution_folder": "1Password",
            "content_description": "",
            "_content_queries": query,
            "_workbook_normalized_json": analyzer.canonicalize_workbook_json({
                "version": "Notebook/1.0",
                "items": [{"query": "\n".join(query)}],
                "parameterId": "solution-uuid",
            }),
        }
        top_level = {
            "content_name": "1Password Events Workbook",
            "content_type": "workbook",
            "content_file": "1Password.json",
            "content_id": "",
            "content_source": "GitHub Only",
            "solution_name": "",
            "solution_folder": "",
            "content_description": "Gain insights into 1Password events.",
            "legacy_workbook_metadata": json.dumps({
                "title": "1Password Events Workbook",
                "description": "Gain insights into 1Password events.",
            }),
            "content_github_url": "https://github.example/Workbooks/1Password.json",
            "_content_queries": query,
            "_workbook_normalized_json": analyzer.canonicalize_workbook_json({
                "version": "Notebook/1.0",
                "items": [{"query": "\n".join(query)}],
                "parameterId": "legacy-uuid",
            }),
        }
        items = [solution, top_level]

        stats = analyzer.deduplicate_ordinary_workbooks(items, [])

        self.assertEqual(items, [solution, top_level])
        self.assertEqual(stats["duplicate_top_level"], 0)
        self.assertEqual(stats["related_pairs"], 1)
        self.assertEqual(stats["propagated_descriptions"], 1)
        solution_sources = json.loads(solution["alternative_content_sources"])
        legacy_sources = json.loads(top_level["alternative_content_sources"])
        self.assertEqual(
            solution_sources[0]["relationship"],
            "query_equivalent_nonidentical",
        )
        self.assertIn("full parsed json differs", solution_sources[0]["evidence"].lower())
        self.assertEqual(
            legacy_sources[0]["path"],
            "Solutions/1Password/Workbooks/1Password.json",
        )
        self.assertEqual(
            solution["content_description"],
            "Gain insights into 1Password events.",
        )
        self.assertEqual(
            solution["content_description_source"],
            "related_legacy_workbook_catalog",
        )

        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            docs.generate_content_item_pages(
                {"1Password": [solution], "GitHub Only": [top_level]},
                {},
                output,
            )
            pages = [
                path.read_text(encoding="utf-8")
                for path in (output / "content").glob("*.md")
            ]
            docs.generate_content_type_index(
                "workbook", [solution, top_level], output
            )
            docs.generate_solution_page(
                "1Password",
                [{"solution_name": "1Password"}],
                output,
                content_items=[solution],
            )
            workbook_index = (output / "content" / "workbooks.md").read_text(
                encoding="utf-8"
            )
            solution_page = (output / "solutions" / "1password.md").read_text(
                encoding="utf-8"
            )

        self.assertTrue(
            any(
                "Query-equivalent, nonidentical companion" in page
                and "Workbooks/1Password.json" in page
                for page in pages
            )
        )
        self.assertTrue(
            any(
                "related legacy workbook catalog entry" in page
                for page in pages
            )
        )
        self.assertIn("| Name | Description | Source |", workbook_index)
        self.assertIn("Gain insights into 1Password events.", workbook_index)
        self.assertIn("| Name | Description | Tables Used |", solution_page)
        self.assertIn("Gain insights into 1Password events.", solution_page)

    def test_solution_categories_use_readable_display_separators(self):
        categories = "Security - Automation (SOAR),Security - Threat Protection"
        connector = {
            "solution_name": "ProofPointTap",
            "solution_categories": categories,
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            output = Path(temp_dir)
            docs.generate_solution_page(
                "ProofPointTap",
                [connector],
                output,
            )
            page = (output / "solutions" / "proofpointtap.md").read_text(
                encoding="utf-8"
            )

        self.assertIn(
            "| **Categories** | "
            "Security - Automation (SOAR), Security - Threat Protection |",
            page,
        )
        self.assertEqual(
            connector["solution_categories"],
            categories,
        )
        self.assertEqual(
            docs.format_tactics("Discovery,Credential Access"),
            "Discovery, Credential Access",
        )

    def test_related_workbook_does_not_replace_explicit_solution_description(self):
        query = ["ExampleTable_CL | take 1"]
        solution = {
            "content_name": "Example",
            "content_type": "workbook",
            "content_file": "Example.json",
            "content_source": "Solution",
            "solution_name": "Example",
            "solution_folder": "Example",
            "content_description": "Authored solution description",
            "content_description_source": "workbook_json",
            "_content_queries": query,
            "_workbook_normalized_json": "solution-json",
        }
        top_level = {
            "content_name": "Example",
            "content_type": "workbook",
            "content_file": "Example.json",
            "content_source": "GitHub Only",
            "solution_name": "",
            "solution_folder": "",
            "content_description": "Catalog description",
            "legacy_workbook_metadata": json.dumps({"description": "Catalog description"}),
            "_content_queries": query,
            "_workbook_normalized_json": "legacy-json",
        }

        analyzer.link_nonidentical_ordinary_workbook_counterparts(
            [solution, top_level]
        )

        self.assertEqual(
            solution["content_description"],
            "Authored solution description",
        )
        self.assertEqual(solution["content_description_source"], "workbook_json")


if __name__ == "__main__":
    unittest.main()
