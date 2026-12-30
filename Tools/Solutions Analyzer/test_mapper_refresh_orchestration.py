import csv
import importlib.util
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


ANALYZER_DIR = Path(__file__).resolve().parent


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


mapper = load_module(
    "solution_analyzer_refresh_test_target",
    ANALYZER_DIR / "map_solutions_connectors_tables.py",
)


def write_cache(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "file_analysis_cache.json").write_text(
        json.dumps(
            {
                "asim-cache-entry": {"analysis_type": "asim", "value": "stale"},
                "parser-cache-entry": {"analysis_type": "parsers", "value": "stale"},
            }
        ),
        encoding="utf-8",
    )


def write_staged_success(output_dir: Path) -> None:
    with (output_dir / "asim_fields.csv").open(
        "w", encoding="utf-8-sig", newline=""
    ) as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=[
                "schema",
                "field_name",
                "field_class",
                "physical_type",
                "source",
                "description",
            ],
        )
        writer.writeheader()
        writer.writerow(
            {
                "schema": "RegistryEvent",
                "field_name": "ActingProcessEntityKey",
                "field_class": "Optional",
                "physical_type": "string",
                "source": "SchemaDoc",
                "description": (
                    "A stable, deterministic string identifier that uniquely "
                    "identifies the acting process within a single namespace."
                ),
            }
        )

    for output_name in (
        "asim_entity_fields.csv",
        "asim_logical_types.csv",
        "asim_vendors_products.csv",
    ):
        (output_dir / output_name).write_text("fresh\n", encoding="utf-8")
    (output_dir / "asim_fields_summary.md").write_text("fresh\n", encoding="utf-8")


def write_collector_fixture(repo_root: Path, script_dir: Path) -> Path:
    docs_dir = repo_root / "docs"
    docs_dir.mkdir()
    (docs_dir / "normalization-about-schemas.md").write_text(
        """## Activity/Event Schemas
| Schema | Schema Name for Tests | Version | Status |
| --- | --- | --- | --- |
| [Registry Event](normalization-schema-registry-event) | `RegistryEvent` | 1.0.0 | GA |

## Entity Schemas
| Schema | Description |
| --- | --- |
| [The Process entity](normalization-entity-process) | Process entity |

## Logical types
| Logical type | Physical type | Description |
| --- | --- | --- |
| **EntityKeyType** | string | Stable entity key. |
""",
        encoding="utf-8",
    )
    (docs_dir / "normalization-common-fields.md").write_text(
        """## Common fields
| Field | Class | Type | Description |
| --- | --- | --- | --- |
| **EventProduct** | Mandatory | String | Event product. |

## Vendors and products
| Vendor | Products |
| --- | --- |
| Example Vendor | Example Product |
""",
        encoding="utf-8",
    )
    (docs_dir / "normalization-entity-process.md").write_text(
        """## Process fields
| Field | Class | Type | Description |
| --- | --- | --- | --- |
| **ProcessEntityKey** | Optional | String | Stable process key. |
""",
        encoding="utf-8",
    )
    (docs_dir / "normalization-schema-registry-event.md").write_text(
        """## Schema details
### Common fields
| Field | Class | Type | Description |
| --- | --- | --- | --- |
| **EventProduct** | Mandatory | String | Event product. |

### Root keys
| Normalized key prefix | Other common representations |
| --- | --- |
| **HKEY_LOCAL_MACHINE** | HKLM |

### Value types
| Normalized key prefix | Other common representations |
| --- | --- |
| **Reg_Sz** | String |

### Entity correlation fields
| Field | Class | Type | Description |
| --- | --- | --- | --- |
| **ActingProcessEntityKey** | Optional | String | A stable, deterministic string identifier that uniquely identifies the acting process within a single namespace. |
""",
        encoding="utf-8",
    )
    (
        repo_root / "ASIM" / "dev" / "ASimTester" / "ASimTester.csv"
    ).write_text(
        "ColumnName,ColumnType,Class,Schema,LogicalType,ListOfValues,Aliased\n"
        "ActingProcessEntityKey,string,Optional,RegistryEvent,,,\n",
        encoding="utf-8",
    )
    (script_dir / "table_schemas.csv").write_text(
        "table_name,column_name,column_type\n"
        "ASimRegistryEventLogs,ActingProcessEntityKey,string\n",
        encoding="utf-8",
    )
    return docs_dir


class MapperRefreshOrchestrationTests(unittest.TestCase):
    def _create_worktree_layout(self, temp_dir: str) -> tuple[Path, Path, Path]:
        repo_root = Path(temp_dir) / "repo"
        script_dir = repo_root / "Tools" / "Solutions Analyzer"
        tester_path = repo_root / "ASIM" / "dev" / "ASimTester" / "ASimTester.csv"
        script_dir.mkdir(parents=True)
        tester_path.parent.mkdir(parents=True)
        tester_path.write_text("tester\n", encoding="utf-8")
        (script_dir / "table_schemas.csv").write_text("schemas\n", encoding="utf-8")
        (script_dir / "collect_asim_fields.py").write_text("", encoding="utf-8")

        stale = "schema,field_name,field_class,physical_type,source,description\n"
        stale += "RegistryEvent,ActingProcessEntityKey,,string,PhysicalTableOnly,\n"
        (script_dir / "asim_fields.csv").write_text(stale, encoding="utf-8")
        for output_name in (
            "asim_entity_fields.csv",
            "asim_logical_types.csv",
            "asim_vendors_products.csv",
            "asim_extraction_failures.csv",
            "asim_fields_summary.md",
        ):
            (script_dir / output_name).write_text("stale\n", encoding="utf-8")

        mapper_file = script_dir / "map_solutions_connectors_tables.py"
        mapper_file.write_text("", encoding="utf-8")
        return repo_root, script_dir, mapper_file

    def test_full_and_asim_refresh_publish_fresh_field_metadata(self):
        for refresh in ("all", "asim"):
            with self.subTest(refresh=refresh), tempfile.TemporaryDirectory() as temp_dir:
                repo_root, script_dir, mapper_file = self._create_worktree_layout(
                    temp_dir
                )
                cache_dir = script_dir / ".cache"
                write_cache(cache_dir)
                calls = []

                def run_collector(_script_path, args, _label):
                    calls.append(args)
                    staged_dir = Path(args[args.index("--output") + 1])
                    write_staged_success(staged_dir)

                with (
                    patch.object(mapper, "__file__", str(mapper_file)),
                    patch.object(
                        mapper,
                        "_run_subprocess_with_streaming",
                        side_effect=run_collector,
                    ) as subprocess_runner,
                    patch.object(mapper, "_run_collect_table_info") as table_collector,
                ):
                    mapper.ASIM_FIELD_NAMES.add("StaleField")
                    mapper._VALID_COLUMNS_LOADED = True
                    mapper.init_cache(cache_dir, refresh)

                    with (script_dir / "asim_fields.csv").open(
                        "r", encoding="utf-8-sig", newline=""
                    ) as handle:
                        rows = list(csv.DictReader(handle))

                    self.assertEqual(len(rows), 1)
                    self.assertEqual(rows[0]["schema"], "RegistryEvent")
                    self.assertEqual(rows[0]["field_name"], "ActingProcessEntityKey")
                    self.assertEqual(rows[0]["source"], "SchemaDoc")
                    self.assertEqual(rows[0]["field_class"], "Optional")
                    self.assertEqual(rows[0]["physical_type"], "string")
                    self.assertIn("stable, deterministic", rows[0]["description"])

                    self.assertEqual(subprocess_runner.call_count, 1)
                    args = calls[0]
                    self.assertIn("--refresh-cache", args)
                    self.assertEqual(
                        Path(args[args.index("--cache-dir") + 1]), cache_dir
                    )
                    self.assertEqual(
                        Path(args[args.index("--tester-path") + 1]),
                        repo_root / "ASIM" / "dev" / "ASimTester" / "ASimTester.csv",
                    )
                    self.assertEqual(
                        Path(args[args.index("--table-schemas-path") + 1]),
                        script_dir / "table_schemas.csv",
                    )
                    self.assertTrue(
                        (script_dir / "asim_entity_fields.csv")
                        .read_text(encoding="utf-8")
                        .startswith("fresh")
                    )
                    self.assertFalse(
                        (script_dir / "asim_extraction_failures.csv").exists()
                    )

                    self.assertFalse(mapper._VALID_COLUMNS_LOADED)
                    self.assertNotIn("StaleField", mapper.ASIM_FIELD_NAMES)
                    mapper._load_valid_columns()
                    self.assertIn(
                        "ActingProcessEntityKey",
                        mapper.ASIM_FIELD_NAMES,
                    )

                    if refresh == "all":
                        table_collector.assert_called_once_with(cache_dir)
                    else:
                        table_collector.assert_not_called()

    def test_unrelated_and_offline_refreshes_reuse_asim_field_outputs(self):
        for refresh in ("", "parsers", "learn_docs", "all-offline"):
            with self.subTest(refresh=refresh), tempfile.TemporaryDirectory() as temp_dir:
                _, script_dir, mapper_file = self._create_worktree_layout(temp_dir)
                cache_dir = script_dir / ".cache"
                write_cache(cache_dir)
                original_fields = (script_dir / "asim_fields.csv").read_bytes()

                with (
                    patch.object(mapper, "__file__", str(mapper_file)),
                    patch.object(
                        mapper, "_run_collect_asim_fields"
                    ) as asim_collector,
                    patch.object(mapper, "_run_collect_table_info") as table_collector,
                ):
                    mapper.init_cache(cache_dir, refresh)

                asim_collector.assert_not_called()
                table_collector.assert_not_called()
                self.assertEqual(
                    (script_dir / "asim_fields.csv").read_bytes(), original_fields
                )
                if refresh == "all-offline":
                    self.assertIn("asim", mapper._force_refresh_types)
                    self.assertNotIn(
                        "asim-cache-entry", mapper._file_analysis_cache
                    )
                elif refresh == "":
                    self.assertIn("asim-cache-entry", mapper._file_analysis_cache)

    def test_failed_collector_does_not_publish_partial_outputs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            _, script_dir, mapper_file = self._create_worktree_layout(temp_dir)
            before = {
                path.name: path.read_bytes()
                for path in script_dir.iterdir()
                if path.name.startswith("asim_")
            }

            def fail_after_writing(_script_path, args, _label):
                staged_dir = Path(args[args.index("--output") + 1])
                (staged_dir / "asim_fields.csv").write_text(
                    "partial\n", encoding="utf-8"
                )
                raise RuntimeError("collector failed")

            with (
                patch.object(mapper, "__file__", str(mapper_file)),
                patch.object(
                    mapper,
                    "_run_subprocess_with_streaming",
                    side_effect=fail_after_writing,
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "collector failed"):
                    mapper._run_collect_asim_fields(script_dir / ".cache")

            after = {
                path.name: path.read_bytes()
                for path in script_dir.iterdir()
                if path.name.startswith("asim_")
            }
            self.assertEqual(after, before)

    def test_success_without_complete_asim_dataset_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            _, script_dir, mapper_file = self._create_worktree_layout(temp_dir)
            original = (script_dir / "asim_fields.csv").read_bytes()

            def write_partial(_script_path, args, _label):
                staged_dir = Path(args[args.index("--output") + 1])
                (staged_dir / "asim_fields.csv").write_text(
                    "schema,field_name,field_class,physical_type,source,description\n"
                    "RegistryEvent,ActingProcessEntityKey,Optional,string,SchemaDoc,new\n",
                    encoding="utf-8",
                )

            with (
                patch.object(mapper, "__file__", str(mapper_file)),
                patch.object(
                    mapper, "_run_subprocess_with_streaming", side_effect=write_partial
                ),
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "without required ASIM outputs"
                ):
                    mapper._run_collect_asim_fields(script_dir / ".cache")

            self.assertEqual(
                (script_dir / "asim_fields.csv").read_bytes(), original
            )

    def test_real_collector_fixture_replaces_registry_metadata(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            repo_root, script_dir, mapper_file = self._create_worktree_layout(
                temp_dir
            )
            docs_dir = write_collector_fixture(repo_root, script_dir)
            original_runner = mapper._run_subprocess_with_streaming

            def run_real_collector(_script_path, args, label):
                original_runner(
                    ANALYZER_DIR / "collect_asim_fields.py",
                    args + ["--docs-path", str(docs_dir), "--quiet"],
                    label,
                )

            with (
                patch.object(mapper, "__file__", str(mapper_file)),
                patch.object(
                    mapper,
                    "_run_subprocess_with_streaming",
                    side_effect=run_real_collector,
                ),
            ):
                mapper._run_collect_asim_fields(script_dir / ".cache")

            with (script_dir / "asim_fields.csv").open(
                "r", encoding="utf-8-sig", newline=""
            ) as handle:
                rows = {
                    (row["schema"], row["field_name"]): row
                    for row in csv.DictReader(handle)
                }

            correlation = rows[
                ("RegistryEvent", "ActingProcessEntityKey")
            ]
            self.assertEqual(correlation["source"], "SchemaDoc")
            self.assertEqual(correlation["field_class"], "Optional")
            self.assertEqual(correlation["physical_type"], "string")
            self.assertIn("stable, deterministic", correlation["description"])

    def test_subprocess_nonzero_exit_is_not_reported_as_success(self):
        process = Mock()
        process.stdout = io.StringIO("collector diagnostic\n")
        process.returncode = 7
        process.wait.return_value = 7

        with patch.object(mapper.subprocess, "Popen", return_value=process):
            with self.assertRaisesRegex(RuntimeError, "exit code: 7"):
                mapper._run_subprocess_with_streaming(
                    Path("collect.py"), [], "collect.py"
                )


if __name__ == "__main__":
    unittest.main()
