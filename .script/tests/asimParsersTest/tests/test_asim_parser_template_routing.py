import ast
import csv
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from azure.core.exceptions import HttpResponseError


MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "asim_parser_file_utils.py"
)
SPEC = importlib.util.spec_from_file_location(
    "asim_parser_file_utils", MODULE_PATH
)
PARSER_FILE_UTILS = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(PARSER_FILE_UTILS)

TEMPLATE_SPEC = importlib.util.spec_from_file_location(
    "asim_parser_template_verifier",
    MODULE_PATH.with_name("VerifyASimParserTemplate.py"),
)
TEMPLATE_VERIFIER = importlib.util.module_from_spec(TEMPLATE_SPEC)
TEMPLATE_SPEC.loader.exec_module(TEMPLATE_VERIFIER)

FILTERING_SPEC = importlib.util.spec_from_file_location(
    "asim_filtering_routing",
    MODULE_PATH.with_name("ASimFilteringTest.py"),
)
FILTERING_VALIDATOR = importlib.util.module_from_spec(FILTERING_SPEC)
FILTERING_SPEC.loader.exec_module(FILTERING_VALIDATOR)

FIXTURE_SPEC = importlib.util.spec_from_file_location(
    "asim_fixture_preparation",
    MODULE_PATH.parent / "ingestTimeParser" / "asim_fixture_preparation.py",
)
FIXTURE_PREPARATION = importlib.util.module_from_spec(FIXTURE_SPEC)
FIXTURE_SPEC.loader.exec_module(FIXTURE_PREPARATION)


class QueryTimeParserFileSelectionTests(unittest.TestCase):
    def test_pinned_pr_data_diff_is_independent_of_validator_checkout(self):
        with tempfile.TemporaryDirectory() as temporary:
            data_root = Path(temporary)
            parser = data_root / "Parsers" / "ASimDns" / "Parsers" / "ASimDnsContoso.yaml"
            parser.parent.mkdir(parents=True)

            def git(*arguments):
                return subprocess.check_output(
                    ["git", "-C", str(data_root), *arguments],
                    text=True, stderr=subprocess.PIPE,
                ).strip()

            git("init")
            git("config", "user.name", "ASIM tests")
            git("config", "user.email", "asim-tests@example.invalid")
            parser.write_text("ParserName: original\n", encoding="utf-8")
            git("add", ".")
            git("commit", "-m", "Trusted base")
            base_ref = "refs/remotes/origin/asim-trusted-base"
            git("update-ref", base_ref, "HEAD")
            parser.write_text("ParserName: approved-pr\n", encoding="utf-8")
            expected = ["Parsers/ASimDns/Parsers/ASimDnsContoso.yaml"]
            with patch.dict(os.environ, {
                "ASIM_PR_DATA_DIR": str(data_root),
                "ASIM_TRUSTED_BASE_REF": base_ref,
            }):
                self.assertEqual(expected, PARSER_FILE_UTILS.get_query_time_modified_files())
                self.assertEqual(
                    expected, TEMPLATE_VERIFIER.get_modified_files(str(MODULE_PATH.parent)),
                )
        for context in (
            {"ASIM_PR_DATA_DIR": "pr-data"},
            {"ASIM_TRUSTED_BASE_REF": base_ref},
        ):
            with patch.dict(os.environ, context, clear=True):
                with self.assertRaisesRegex(ValueError, "must be set together"):
                    PARSER_FILE_UTILS.get_query_time_modified_files()

    def test_mixed_changes_select_only_query_time_parser_files(self):
        changed_files = [
            "Parsers/ASimEmailEvent/Parsers/ASimEmailEventContoso.yaml",
            "Parsers/ASimEmailEvent/IngestTimeParsers/" +
            "ASimEmailEventProofpointPODMailLog.yaml",
            "Parsers/ASimEmailEvent/IngestTimeParsers/notes.txt",
        ]

        self.assertEqual(
            PARSER_FILE_UTILS.filter_query_time_parser_files(changed_files),
            ["Parsers/ASimEmailEvent/Parsers/ASimEmailEventContoso.yaml"],
        )

    def test_ingestion_time_parser_only_changes_select_no_files(self):
        changed_files = [
            "Parsers\\ASimEmailEvent\\IngestTimeParsers\\" +
            "ASimEmailEventProofpointPODMailLog.yaml",
        ]

        self.assertEqual(
            PARSER_FILE_UTILS.filter_query_time_parser_files(changed_files),
            [],
        )

    def test_query_time_parser_changes_remain_selected(self):
        changed_files = [
            "Parsers/ASimDns/Parsers/ASimDnsContoso.yaml",
            "Parsers/ASimDns/Parsers/vimDnsContoso.yaml",
            "Parsers/ASimDns/Parsers/ASimDnsContoso.yml",
        ]

        self.assertEqual(
            PARSER_FILE_UTILS.filter_query_time_parser_files(changed_files),
            [
                "Parsers/ASimDns/Parsers/ASimDnsContoso.yaml",
                "Parsers/ASimDns/Parsers/vimDnsContoso.yaml",
            ],
        )


class QueryTimeUnionParserClassificationTests(unittest.TestCase):
    def test_only_exact_audit_event_aws_wrappers_are_additional_unifiers(self):
        for prefix in ("ASim", "vim"):
            self.assertTrue(PARSER_FILE_UTILS.is_union_parser(
                f"{prefix}AuditEventAWSCloudTrail.yaml", "AuditEvent"
            ))
        for filename, schema in (
            ("ASimAuditEventAWSCloudTrail.yaml", "Dns"),
            ("ASimAuditEventAWSCloudTrailChild.yaml", "AuditEvent"),
            ("vimAuditEventAWSCloudTrail.yaml", "Dns"),
            ("vimAuditEventAWSCloudTrailChild.yaml", "AuditEvent"),
        ):
            with self.subTest(filename=filename, schema=schema):
                self.assertFalse(PARSER_FILE_UTILS.is_union_parser(filename, schema))

    def test_only_exact_user_management_aws_parser_has_classification_exception(self):
        self.assertTrue(PARSER_FILE_UTILS.is_union_parser(
            "ASimUserManagementAWSCloudTrail.yaml", "UserManagement"
        ))
        for filename, schema in (
            ("ASimUserManagementAWSCloudTrail.yaml", "AuditEvent"),
            ("ASimUserManagementAWSCloudTrailChild.yaml", "UserManagement"),
            ("vimUserManagementAWSCloudTrail.yaml", "UserManagement"),
        ):
            with self.subTest(filename=filename, schema=schema):
                self.assertFalse(PARSER_FILE_UTILS.is_union_parser(filename, schema))

    def test_aws_ec2_source_children_are_not_unifiers(self):
        parser_dir = (
            MODULE_PATH.parents[3] / "Parsers" / "ASimAuditEvent" / "Parsers"
        )
        children = sorted(parser_dir.glob("*AuditEventAWSCloudTrailEC2*.yaml"))
        self.assertTrue(children, "AWS CloudTrail EC2 source parsers are required")
        for child in children:
            with self.subTest(parser=child.name):
                self.assertFalse(
                    PARSER_FILE_UTILS.is_union_parser(child.name, "AuditEvent")
                )

    def test_existing_unifier_and_source_classifications_are_preserved(self):
        for schema in ("AuditEvent", "Dns", "ProcessEvent", "UserManagement"):
            for prefix in ("ASim", "im"):
                with self.subTest(schema=schema, prefix=prefix):
                    self.assertTrue(PARSER_FILE_UTILS.is_union_parser(
                        f"{prefix}{schema}.yaml", schema
                    ))
            self.assertFalse(PARSER_FILE_UTILS.is_union_parser(
                f"ASim{schema}Contoso.yaml", schema
            ))
        for filename in (
            "ASimProcessEventCreate.yaml",
            "ASimProcessEventTerminate.yaml",
            "imProcessCreate.yaml",
            "imProcessTerminate.yaml",
        ):
            with self.subTest(parser=filename):
                self.assertTrue(
                    PARSER_FILE_UTILS.is_union_parser(filename, "ProcessEvent")
                )
        for schema in (None, ""):
            with self.subTest(schema=schema):
                self.assertFalse(PARSER_FILE_UTILS.is_union_parser(
                    "ASimAuditEventAWSCloudTrail.yaml", schema
                ))


class ParentParserRoutingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def write_parser(self, name, children=(), **properties):
        document = {
            "ParserName": name,
            "EquivalentBuiltInParser": "_" + name,
            "Normalization": {"Schema": "AuditEvent"},
            "ParserQuery": "union " + ", ".join(child + "()" for child in children),
            "Parsers": ["_" + child for child in children],
            **properties,
        }
        path = self.directory / (name + ".yaml")
        path.write_text(TEMPLATE_VERIFIER.yaml.safe_dump(document), encoding="utf-8")
        return document, path

    def resolve(self, parser, path, file_type="ASim"):
        return TEMPLATE_VERIFIER.get_parent_parser(
            parser, str(path), "AuditEvent", file_type
        )

    def test_template_runner_reads_pr_parsers_parents_and_sample_directory(self):
        data_root = self.directory
        self.directory = data_root / "Parsers" / "ASimAuditEvent" / "Parsers"
        self.directory.mkdir(parents=True)
        for prefix, root in (("ASim", "ASimAuditEvent"), ("vim", "imAuditEvent")):
            self.write_parser(root, [prefix + "AuditEventContoso"])
            self.write_parser(prefix + "AuditEventContoso")
        with (
            patch.dict(os.environ, {"ASIM_PR_DATA_DIR": str(data_root)}),
            patch.object(
                TEMPLATE_VERIFIER, "get_modified_files",
                return_value=["Parsers/ASimAuditEvent/Parsers/ASimAuditEventContoso.yaml"],
            ),
            patch.object(
                TEMPLATE_VERIFIER, "extract_and_check_properties", return_value=[],
            ) as validate,
            patch.object(TEMPLATE_VERIFIER, "print_results_table"),
            patch("sys.stdout", io.StringIO()),
        ):
            TEMPLATE_VERIFIER.run()
        self.assertEqual(2, validate.call_count)
        for call, prefix, root in zip(
            validate.call_args_list, ("ASim", "vim"), ("ASimAuditEvent", "imAuditEvent"),
        ):
            self.assertEqual(prefix + "AuditEventContoso", call.args[0]["ParserName"])
            self.assertEqual(root, call.args[1]["ParserName"])
            self.assertEqual(data_root / "Sample Data" / "ASIM", Path(call.args[3]))

    def test_missing_null_and_empty_parent_keep_schema_unifier_defaults(self):
        for file_type, prefix, root in (
            ("ASim", "ASim", "ASimAuditEvent"),
            ("vim", "vim", "imAuditEvent"),
        ):
            child_name = prefix + "AuditEventContoso"
            self.write_parser(root, [child_name])
            for properties in ({}, {"ParentParser": None}, {"ParentParser": ""}):
                with self.subTest(file_type=file_type, properties=properties):
                    parser, path = self.write_parser(child_name, **properties)
                    parent, _ = self.resolve(parser, path, file_type)
                    self.assertEqual(parent["ParserName"], root)

    def test_explicit_parent_resolves_each_variant_and_checks_ancestors(self):
        for file_type, prefix, root in (
            ("ASim", "ASim", "ASimAuditEvent"),
            ("vim", "vim", "imAuditEvent"),
        ):
            with self.subTest(file_type=file_type):
                parent_name = prefix + "AuditEventContoso"
                child_name = parent_name + "Child"
                self.write_parser(root, [parent_name])
                self.write_parser(parent_name, [child_name])
                parser, path = self.write_parser(child_name, ParentParser=parent_name)
                parent, _ = self.resolve(parser, path, file_type)
                self.assertEqual(parent["ParserName"], parent_name)
                self.write_parser(root)
                with self.assertRaisesRegex(ValueError, "must be registered"):
                    self.resolve(parser, path, file_type)

    def test_invalid_missing_mismatched_and_cross_schema_parents_fail(self):
        name = "ASimAuditEventContosoChild"
        for parent_name in ("../outside", "vimAuditEventContoso", 42, []):
            with self.subTest(parent_name=parent_name):
                parser, path = self.write_parser(name, ParentParser=parent_name)
                with self.assertRaises(ValueError):
                    self.resolve(parser, path)
        parent_name = "ASimAuditEventContoso"
        parser, path = self.write_parser(name, ParentParser=parent_name)
        with patch.object(TEMPLATE_VERIFIER, "read_local_yaml", return_value=None):
            with self.assertRaisesRegex(ValueError, "missing"):
                self.resolve(parser, path)
        self.write_parser(parent_name, [name], ParserName="ASimAuditEventWrong")
        with self.assertRaisesRegex(ValueError, "mismatched ParserName"):
            self.resolve(parser, path)
        self.write_parser(parent_name, [name], Normalization={"Schema": "Dns"})
        with self.assertRaisesRegex(ValueError, "must use schema"):
            self.resolve(parser, path)

    def test_self_parent_and_indirect_cycles_fail(self):
        name = "ASimAuditEventContosoChild"
        parser, path = self.write_parser(name, [name], ParentParser=name)
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.resolve(parser, path)
        parent_name = "ASimAuditEventContoso"
        parser, path = self.write_parser(name, [parent_name], ParentParser=parent_name)
        self.write_parser(parent_name, [name], ParentParser=name)
        with self.assertRaisesRegex(ValueError, "cycle"):
            self.resolve(parser, path)

    def test_both_membership_checks_remain_required(self):
        name = "ASimAuditEventContoso"
        parser, path = self.write_parser(name, ParentParser="ASimAuditEvent")
        for properties in (
            {"ParserQuery": name + "Other()"},
            {"Parsers": []},
        ):
            with self.subTest(properties=properties):
                self.write_parser("ASimAuditEvent", [name], **properties)
                with self.assertRaisesRegex(ValueError, "must be registered"):
                    self.resolve(parser, path)

    def test_current_aws_cloudtrail_templates_pass_without_exclusions(self):
        root = MODULE_PATH.parents[3]
        parsers = root / "Parsers" / "ASimAuditEvent" / "Parsers"
        sample_dir = root / "Sample Data" / "ASIM"
        if (
            not any(parsers.glob("ASimAuditEventAWSCloudTrailEC2*.yaml"))
            or not (sample_dir / "AWS_CloudTrail_AuditEvent_IngestedLogs.csv").is_file()
        ):
            self.skipTest("AWSCloudTrail EC2 companion parsers and sample fixture are required.")
        paths = sorted(parsers.glob("*AWSCloudTrail*.yaml"))
        for path in paths:
            with self.subTest(parser=path.name):
                parser = TEMPLATE_VERIFIER.yaml.safe_load(path.read_text(encoding="utf-8"))
                file_type = "vim" if path.name.startswith("vim") else "ASim"
                parent, _ = self.resolve(parser, path, file_type)
                results = TEMPLATE_VERIFIER.extract_and_check_properties(
                    parser, parent, file_type, str(sample_dir)
                )
                self.assertFalse(
                    [result for result in results if "Fail" in result[-1]],
                    results,
                )

    def test_registry_legacy_root_names_resolve_only_at_the_schema_root(self):
        for file_type, prefix, root, public_name in (
            ("ASim", "ASim", "ASimRegistryEvent", "ASimRegistry"),
            ("vim", "vim", "imRegistryEvent", "imRegistry"),
        ):
            name = prefix + "RegistryEventContoso"
            self.write_parser(
                root, [name], ParserName=public_name,
                Normalization={"Schema": "RegistryEvent"},
            )
            for parent_name in (None, "", root, public_name):
                with self.subTest(file_type=file_type, parent=parent_name):
                    parser, path = self.write_parser(
                        name, ParentParser=parent_name,
                        Normalization={"Schema": "RegistryEvent"},
                    )
                    parent, parent_path = TEMPLATE_VERIFIER.get_parent_parser(
                        parser, str(path), "RegistryEvent", file_type
                    )
                    self.assertEqual(public_name, parent["ParserName"])
                    self.assertEqual(root + ".yaml", Path(parent_path).name)
            self.write_parser(
                root, [name], ParserName=public_name + "Wrong",
                Normalization={"Schema": "RegistryEvent"},
            )
            with self.assertRaisesRegex(ValueError, "mismatched ParserName"):
                TEMPLATE_VERIFIER.get_parent_parser(parser, str(path), "RegistryEvent", file_type)
            parent["ParentParser"] = public_name
            with self.assertRaisesRegex(ValueError, "cycle"):
                TEMPLATE_VERIFIER.get_parent_parser(parent, str(parent_path), "RegistryEvent", file_type)

    def test_synthetic_fixture_covers_each_child_without_overlapping_routes(self):
        root = MODULE_PATH.parents[3]
        fixture = root / "Sample Data" / "ASIM" / "AWS_CloudTrail_AuditEvent_IngestedLogs.csv"
        parsers = root / "Parsers" / "ASimAuditEvent" / "Parsers"
        paths = sorted(parsers.glob("ASimAuditEventAWSCloudTrailEC2*.yaml"))
        if not fixture.is_file() or not paths:
            self.skipTest("AWSCloudTrail EC2 companion parsers and sample fixture are required.")
        with fixture.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        catalogs = {}
        for path in paths:
            query = TEMPLATE_VERIFIER.yaml.safe_load(
                path.read_text(encoding="utf-8")
            )["ParserQuery"]
            catalogs[path.stem] = set(re.findall(
                r'^\s*"([^"]+)", "[^"]+", "[^"]+"', query, re.MULTILINE
            ))
        self.assertEqual(len(rows), 2 * len(catalogs))
        self.assertEqual(len({row["AwsEventId"] for row in rows}), len(rows))
        for name, events in catalogs.items():
            matching = [row for row in rows if row["EventName"] in events]
            self.assertEqual(len(matching), 2, name)
            self.assertEqual({bool(row["ErrorCode"]) for row in matching}, {False, True})
        for row in rows:
            self.assertEqual(row["Type"], "AWSCloudTrail")
            self.assertEqual(row["EventSource"], "ec2.amazonaws.com")
            self.assertEqual(sum(row["EventName"] in events for events in catalogs.values()), 1)
            self.assertTrue(json.loads(row["RequestParameters"]))
            self.assertIsInstance(json.loads(row["ResponseElements"]), dict)


class QueryTimeParserExecutionRoutingTests(unittest.TestCase):
    query_time_files = [
        "Parsers/ASimDns/Parsers/ASimDnsContoso.yaml",
        "Parsers/ASimDns/Parsers/vimDnsContoso.yaml",
        "Parsers\\ASimDns\\Parsers\\ASimDnsWindows.yaml",
        "Parsers/ASimDns/Parsers/ASimDnsIngestTimeParsersContoso.yaml",
        "Parsers/ASimDns/IngestTimeParsersArchive/ASimDnsContoso.yaml",
    ]
    ingestion_time_files = [
        "Parsers/ASimDns/IngestTimeParsers/ASimDnsContoso.yaml",
        "Parsers\\ASimEmailEvent\\IngestTimeParsers\\ASimEmailEventContoso.yaml",
        "Parsers/ASimAuditEvent/IngestTimeParsers/Nested/ASimAuditEventContoso.yaml",
    ]
    selection_cases = [
        (
            query_time_files + ingestion_time_files + [
                "Parsers/ASimDns/Parsers/notes.txt",
                "Parsers/ASimDns/Parsers/ASimDnsContoso.yml",
            ],
            query_time_files,
        ),
        (ingestion_time_files, []),
        (query_time_files, query_time_files),
    ]

    def test_sample_ingestion_selects_only_query_time_parsers(self):
        script_path = MODULE_PATH.with_name("ingestASimSampleData.py")
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        selection = next(
            node for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "parser_yaml_files"
                for target in node.targets
            )
        )
        helper_aliases = [
            node for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "filter_query_time_parser_files"
                for target in node.targets
            )
        ]
        code = compile(
            ast.Module(body=helper_aliases + [selection], type_ignores=[]),
            str(script_path),
            "exec",
        )
        for changed_files, expected in self.selection_cases:
            with self.subTest(changed_files=changed_files):
                namespace = {
                    "modified_files": changed_files,
                    "parser_file_utils": PARSER_FILE_UTILS,
                }
                exec(code, namespace)
                self.assertEqual(namespace["parser_yaml_files"], expected)

    def test_filtering_main_selects_only_query_time_parsers(self):
        for changed_files, expected in self.selection_cases:
            with self.subTest(changed_files=changed_files):
                git_results = [
                    SimpleNamespace(stdout="upstream\n"),
                    SimpleNamespace(stdout=""),
                    SimpleNamespace(stdout="\n".join(changed_files)),
                ]
                with (
                    patch.object(FILTERING_VALIDATOR, "attempt_to_connect"),
                    patch.object(
                        FILTERING_VALIDATOR.subprocess, "run",
                        side_effect=git_results,
                    ),
                    patch.object(FILTERING_VALIDATOR, "FilteringTest") as test,
                    patch.object(FILTERING_VALIDATOR.unittest, "TestSuite"),
                    patch.object(
                        FILTERING_VALIDATOR.unittest, "TextTestRunner",
                    ) as runner,
                    patch.object(FILTERING_VALIDATOR.sys, "stdout", io.StringIO()),
                ):
                    runner.return_value.run.return_value.wasSuccessful.return_value = True
                    FILTERING_VALIDATOR.main()
                self.assertEqual(
                    [call.args[1] for call in test.call_args_list],
                    expected,
                )

    def test_filtering_skips_aws_wrappers_but_runs_leaf_parsers(self):
        leaf = "Parsers/ASimAuditEvent/Parsers/vimAuditEventAWSCloudTrailEC2.yaml"
        with (
            patch.object(FILTERING_VALIDATOR, "WORKSPACE_ID", "unit-test-workspace"),
            patch.object(FILTERING_VALIDATOR, "attempt_to_connect"),
            patch.object(
                FILTERING_VALIDATOR.parser_file_utils,
                "get_query_time_modified_files",
                return_value=[
                    "Parsers/ASimAuditEvent/Parsers/ASimAuditEventAWSCloudTrail.yaml",
                    "Parsers/ASimAuditEvent/Parsers/vimAuditEventAWSCloudTrail.yaml",
                    leaf,
                ],
            ),
            patch.object(FILTERING_VALIDATOR, "FilteringTest") as test,
            patch.object(FILTERING_VALIDATOR.unittest, "TestSuite"),
            patch.object(FILTERING_VALIDATOR.unittest, "TextTestRunner") as runner,
            patch("sys.stdout", io.StringIO()),
        ):
            runner.return_value.run.return_value.wasSuccessful.return_value = True
            FILTERING_VALIDATOR.main()
        test.assert_called_once_with("tests_main_func", leaf)

    def test_filtering_stops_when_local_change_discovery_fails(self):
        output = io.StringIO()
        with (
            patch.object(FILTERING_VALIDATOR, "WORKSPACE_ID", "unit-test-workspace"),
            patch.object(FILTERING_VALIDATOR, "attempt_to_connect"),
            patch.object(
                FILTERING_VALIDATOR.parser_file_utils,
                "get_query_time_modified_files",
                return_value=None,
            ),
            patch.object(
                FILTERING_VALIDATOR.subprocess, "run",
                side_effect=[
                    SimpleNamespace(stdout="upstream\n"),
                    SimpleNamespace(stdout=""),
                    subprocess.CalledProcessError(1, "git diff"),
                ],
            ),
            patch.object(FILTERING_VALIDATOR, "FilteringTest") as test,
            patch.object(FILTERING_VALIDATOR.sys, "stdout", output),
        ):
            with self.assertRaises(SystemExit) as error:
                FILTERING_VALIDATOR.main()
        self.assertEqual(1, error.exception.code)
        self.assertIn("::error::An error occurred while executing the command", output.getvalue())
        test.assert_not_called()

    def test_filtering_reads_pr_data_without_fetching_upstream(self):
        data_dir = str(Path("approved PR data").resolve())
        parser_path = "Parsers/ASimDns/Parsers/vimDnsContoso.yaml"
        with (
            patch.dict(os.environ, {"ASIM_PR_DATA_DIR": data_dir}),
            patch.object(FILTERING_VALIDATOR, "WORKSPACE_ID", "unit-test-workspace"),
            patch.object(FILTERING_VALIDATOR, "attempt_to_connect"),
            patch.object(
                FILTERING_VALIDATOR.parser_file_utils,
                "get_query_time_modified_files",
                return_value=[parser_path],
            ),
            patch.object(FILTERING_VALIDATOR.subprocess, "run") as git,
            patch.object(FILTERING_VALIDATOR, "FilteringTest") as test,
            patch.object(FILTERING_VALIDATOR.unittest, "TestSuite"),
            patch.object(FILTERING_VALIDATOR.unittest, "TextTestRunner") as runner,
            patch.object(FILTERING_VALIDATOR.sys, "stdout", io.StringIO()),
        ):
            runner.return_value.run.return_value.wasSuccessful.return_value = True
            FILTERING_VALIDATOR.main()
        git.assert_not_called()
        self.assertEqual(os.path.join(data_dir, parser_path), test.call_args.args[1])

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
    def test_workflow_schema_data_runner_selects_only_query_time_parsers(self):
        repo_root = MODULE_PATH.parents[3]
        workflow_path = (
            repo_root / ".github" / "workflows" / "runAsimSchemaAndDataTesters.yaml"
        )
        workflow = TEMPLATE_VERIFIER.yaml.safe_load(
            workflow_path.read_text(encoding="utf-8")
        )
        script_step = next(
            step
            for step in workflow["jobs"]["Run-ASim-Schema-Data-tests"]["steps"]
            if "inlineScript" in step.get("with", {})
        )
        self.assertIn(
            '.script/tests/asimParsersTest/runAsimTesters.ps1',
            script_step["with"]["inlineScript"],
        )
        self.assertIn("& $filePath", script_step["with"]["inlineScript"])
        script_path = str(MODULE_PATH.with_name("runAsimTesters.ps1")).replace("'", "''")
        command = r"""
$ErrorActionPreference = 'Stop'
$tokens = $null
$errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    '__SCRIPT_PATH__', [ref]$tokens, [ref]$errors
)
if ($errors.Count) { throw ($errors | Out-String) }
$runFunction = $ast.Find({
    param($node)
    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
        $node.Name -eq 'run'
}, $true)
Invoke-Expression $runFunction.Extent.Text
$global:statusLines = @([Console]::In.ReadToEnd() | ConvertFrom-Json)
$global:selected = @()
$global:testErrors = @()
function Invoke-Expression([string]$Command) {
    if ($Command -eq 'git remote') { return 'upstream' }
    if ($Command -eq 'git fetch upstream') { return }
    if ($Command.StartsWith('git diff --name-status ')) {
        return $global:statusLines
    }
    throw "Unexpected command: $Command"
}
function git {
    if (($args -join ' ') -ne '-C approved-pr-data diff --name-status refs/remotes/origin/asim-trusted-base Parsers/') {
        throw "Unexpected git arguments: $args"
    }
    $global:LASTEXITCODE = 0
    return $global:statusLines
}
function testSchema([string]$ParserFile) {
    $global:selected += $ParserFile
}
run
[Console]::Out.WriteLine(
    'SELECTED_JSON=' + (ConvertTo-Json -InputObject @($global:selected) -Compress)
)
""".replace("__SCRIPT_PATH__", script_path)
        status_cases = [
            ([f"M\t{path}" for path in changed], expected)
            for changed, expected in self.selection_cases
        ]
        status_cases.append((
            [
                "R100\tParsers/ASimDns/Parsers/Old.yaml\t"
                "Parsers/ASimDns/IngestTimeParsers/New.yaml",
                "R100\tParsers/ASimDns/IngestTimeParsers/Old.yaml\t",
                "Parsers/ASimDns/Parsers/New.yaml",
            ],
            ["Parsers/ASimDns/Parsers/New.yaml"],
        ))
        for statuses, expected, use_pr_data in (
            (statuses, expected, use_pr_data)
            for statuses, expected in status_cases
            for use_pr_data in (False, True)
        ):
            with self.subTest(statuses=statuses, use_pr_data=use_pr_data):
                environment = {
                    key: value for key, value in os.environ.items()
                    if key not in {"ASIM_PR_DATA_DIR", "ASIM_TRUSTED_BASE_REF"}
                }
                if use_pr_data:
                    environment.update(
                        ASIM_PR_DATA_DIR="approved-pr-data",
                        ASIM_TRUSTED_BASE_REF="refs/remotes/origin/asim-trusted-base",
                    )
                result = subprocess.run(
                    ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                    input=json.dumps(statuses),
                    env=environment,
                    text=True,
                    capture_output=True,
                    check=True,
                )
                selected = next(
                    line.removeprefix("SELECTED_JSON=")
                    for line in result.stdout.splitlines()
                    if line.startswith("SELECTED_JSON=")
                )
                self.assertEqual(json.loads(selected), expected)


class SampleSchemaInferenceTests(unittest.TestCase):
    def setUp(self):
        script_path = MODULE_PATH.with_name("ingestASimSampleData.py")
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        nodes = [
            node for node in tree.body
            if (
                isinstance(node, ast.FunctionDef)
                and node.name in {"infer_schema_from_data", "convert_schema_csv_to_json"}
            ) or (
                isinstance(node, ast.Assign)
                and any(
                    isinstance(target, ast.Name) and target.id == "reserved_columns"
                    for target in node.targets
                )
            )
        ]
        namespace = {"csv": csv}
        exec(
            compile(
                ast.Module(body=nodes, type_ignores=[]),
                str(script_path),
                "exec",
            ),
            namespace,
        )
        self.infer_schema = namespace["infer_schema_from_data"]
        self.convert_schema = namespace["convert_schema_csv_to_json"]

    def test_inferred_schema_preserves_source_id_and_excludes_platform_columns(self):
        self.assertEqual(
            [
                {"name": "id", "type": "string"},
                {"name": "TimeGenerated", "type": "datetime"},
            ],
            self.infer_schema([{
                "id": "synthetic-source-id",
                "Type": "Synthetic_CL",
                "TenantId": "synthetic-tenant",
            }], []),
        )

    def test_declared_schema_preserves_source_id_and_excludes_platform_columns(self):
        with tempfile.TemporaryDirectory() as directory:
            schema_path = Path(directory) / "Synthetic_CL_Schema.csv"
            schema_path.write_text(
                "ColumnName,ColumnType\nid,string\nType,string\nTenantId,string\nTimeGenerated,datetime\n",
                encoding="utf-8",
            )
            with patch("sys.stdout", io.StringIO()):
                schema = self.convert_schema(schema_path)
        self.assertEqual(
            [
                {"name": "id", "type": "string"},
                {"name": "TimeGenerated", "type": "datetime"},
            ],
            schema,
        )

    def test_plain_time_generated_header_is_datetime(self):
        rows = [{"TimeGenerated": "2026-01-01T00:00:00Z", "Message": "sample"}]
        self.assertEqual(
            [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "Message", "type": "string"},
            ],
            self.infer_schema(rows, []),
        )

    def test_missing_time_generated_is_appended_as_datetime(self):
        self.assertEqual(
            [
                {"name": "Message", "type": "string"},
                {"name": "TimeGenerated", "type": "datetime"},
            ],
            self.infer_schema([{"Message": "sample"}], []),
        )

    def test_other_columns_keep_existing_inference(self):
        rows = [{
            "TimeGenerated": "2026-01-01T00:00:00Z",
            "EventTime": "2026-01-01T00:00:00Z",
            "UnmarkedTime": "2026-01-01T00:00:00Z",
            "Enabled": True,
            "Count": 2,
            "Duration": 1.5,
            "Type": "Synthetic_CL",
        }]
        self.assertEqual(
            [
                {"name": "TimeGenerated", "type": "datetime"},
                {"name": "EventTime", "type": "datetime"},
                {"name": "UnmarkedTime", "type": "string"},
                {"name": "Enabled", "type": "boolean"},
                {"name": "Count", "type": "int"},
                {"name": "Duration", "type": "real"},
            ],
            self.infer_schema(rows, ["TimeGenerated", "EventTime"]),
        )


class SampleFixtureIngestionTests(unittest.TestCase):
    def run_ingestion(
        self,
        fixtures,
        tables,
        table_type="builtin",
        upload_results=None,
        delete_dcr=None,
        api_responses=None,
        parser_files=None,
        overrides=None,
    ):
        script_path = MODULE_PATH.with_name("ingestASimSampleData.py")
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        initialization = next(
            node for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "ingested_fixtures"
                for target in node.targets
            )
        )
        ingestion_loop = next(node for node in tree.body if isinstance(node, ast.For))
        code = compile(
            ast.Module(body=[initialization, ingestion_loop], type_ignores=[]),
            str(script_path),
            "exec",
        )
        parser = {
            "ParserQuery": "AWSCloudTrail | where true",
            "Normalization": {"Schema": "AuditEvent"},
            "EquivalentBuiltInParser": "_ASim_AuditEvent_Contoso",
        }

        def open_file(path, mode="r", **kwargs):
            if str(path).endswith(".yaml"):
                return io.StringIO(TEMPLATE_VERIFIER.yaml.safe_dump(parser))
            return io.BytesIO(b"synthetic fixture" if mode == "rb" else b"")

        response = SimpleNamespace(
            status_code=200,
            text=json.dumps({"properties": {"immutableId": "synthetic-dcr"}}),
        )
        delete_dcr = delete_dcr or Mock()
        namespace = {
            "os": os,
            "json": json,
            "re": re,
            "yaml": TEMPLATE_VERIFIER.yaml,
            "current_directory": str(MODULE_PATH.parent),
            "parser_yaml_files": parser_files if parser_files is not None else [
                f"Parsers/ASimAuditEvent/Parsers/ASimAuditEventContoso{index}.yaml"
                for index in range(len(fixtures))
            ],
            "extract_schema_name": PARSER_FILE_UTILS.extract_schema_name,
            "is_union_parser": PARSER_FILE_UTILS.is_union_parser,
            "is_empty_parser": PARSER_FILE_UTILS.is_empty_parser,
            "extract_event_vendor_product": Mock(return_value=("AWS", "CloudTrail", "AuditEvent")),
            "resolve_sample_data_path": Mock(side_effect=fixtures),
            "convert_data_csv_to_json": Mock(side_effect=[
                ([{"id": index}], table, []) for index, table in enumerate(tables)
            ]),
            "rebase_time_generated": Mock(side_effect=lambda rows: rows),
            "check_for_custom_table": Mock(return_value=(True, table_type)),
            "get_schema_for_builtin": Mock(return_value=[]),
            "infer_schema_from_data": Mock(return_value=[]),
            "convert_data_type": Mock(side_effect=lambda schema, rows: rows),
            "prepare_custom_table_data": Mock(return_value=([], [{"id": 0}])),
            "ensure_custom_table": Mock(),
            "create_table": Mock(return_value=({}, "table-url", "PUT")),
            "get_table_status": Mock(),
            "create_dcr": Mock(return_value=({}, "dcr-url", "PUT", "synthetic-stream")),
            "hit_api": Mock(side_effect=api_responses, return_value=response),
            "delete_dcr": delete_dcr,
            "_response_payload": lambda value: json.loads(value.text),
            "log_arm_response": Mock(),
            "senddtosentinel": Mock(
                side_effect=upload_results if upload_results is not None else None,
                return_value=True,
            ),
            "dcr_directory": [],
            "prnumber": "15531",
        }
        namespace.update(overrides or {})
        with (
            patch("builtins.open", side_effect=open_file),
            patch("sys.stdout", io.StringIO()),
        ):
            exec(code, namespace)
        return namespace

    def test_aws_union_wrappers_never_resolve_source_fixtures(self):
        result = self.run_ingestion([], [], parser_files=[
            f"Parsers/ASimAuditEvent/Parsers/{prefix}AuditEventAWSCloudTrail.yaml"
            for prefix in ("ASim", "vim")
        ])
        result["resolve_sample_data_path"].assert_not_called()
        result["create_dcr"].assert_not_called()
        result["senddtosentinel"].assert_not_called()

    def test_parser_and_fixture_lookup_use_separate_pr_data_root(self):
        data_dir = str(Path("approved PR data").resolve())
        with patch.dict(os.environ, {"ASIM_PR_DATA_DIR": data_dir}):
            result = self.run_ingestion(
                [Path("fixtures/shared.csv")], ["Synthetic_CL"],
            )
        self.assertEqual(
            os.path.join(
                data_dir, "Parsers/ASimAuditEvent/Parsers/ASimAuditEventContoso0.yaml",
            ),
            result["asim_parser_path"],
        )
        self.assertEqual(
            os.path.join(data_dir, "Sample Data", "ASIM"), result["sample_data_dir"],
        )

    def test_shared_fixture_is_ingested_once_for_all_changed_parsers(self):
        for table_type in ("builtin", "custom_log"):
            with self.subTest(table_type=table_type):
                fixtures = [Path("fixtures/shared.csv")] * 34
                fixtures[1] = Path("fixtures/subdirectory/../shared.csv")
                result = self.run_ingestion(
                    fixtures, ["Synthetic_CL"] * len(fixtures), table_type
                )
                result["senddtosentinel"].assert_called_once()
                result["create_dcr"].assert_called_once()
                result["rebase_time_generated"].assert_called_once()
                result["delete_dcr"].assert_called_once_with(
                    "dcr-url", "Synthetic_CL"
                )

    def test_distinct_fixtures_and_destinations_are_not_deduplicated(self):
        for fixtures, tables in (
            ([Path("fixtures/first.csv"), Path("fixtures/second.csv")],
             ["Synthetic_CL", "Synthetic_CL"]),
            ([Path("fixtures/shared.csv")] * 2,
             ["First_CL", "Second_CL"]),
        ):
            for table_type in ("builtin", "custom_log"):
                with self.subTest(fixtures=fixtures, tables=tables, table_type=table_type):
                    result = self.run_ingestion(fixtures, tables, table_type)
                    self.assertEqual(result["senddtosentinel"].call_count, 2)
                    self.assertEqual(result["create_dcr"].call_count, 2)
                    self.assertEqual(result["delete_dcr"].call_count, 2)

    def test_failed_upload_does_not_mark_fixture_as_ingested(self):
        for table_type in ("builtin", "custom_log"):
            with self.subTest(table_type=table_type):
                result = self.run_ingestion(
                    [Path("fixtures/shared.csv")] * 3,
                    ["Synthetic_CL"] * 3,
                    table_type,
                    upload_results=[False, True],
                )
                self.assertEqual(result["senddtosentinel"].call_count, 2)
                self.assertEqual(result["create_dcr"].call_count, 2)
                self.assertEqual(result["delete_dcr"].call_count, 2)

    def test_upload_exception_still_deletes_created_dcr(self):
        delete_dcr = Mock()

        with self.assertRaisesRegex(RuntimeError, "upload failed"):
            self.run_ingestion(
                [Path("fixtures/shared.csv")],
                ["Synthetic_CL"],
                upload_results=RuntimeError("upload failed"),
                delete_dcr=delete_dcr,
            )

        delete_dcr.assert_called_once_with("dcr-url", "Synthetic_CL")

    def test_guid_error_retries_for_wrapped_and_legacy_responses(self):
        message = (
            "Types of transform output columns do not match the ones defined by the "
            "output stream: AwsEventId [produced:'String', output:'Guid'], "
            "AwsRequestId [produced:'String', output:'Guid'], "
            "SharedEventId [produced:'String', output:'Guid']"
        )
        success = SimpleNamespace(
            status_code=200,
            text=json.dumps({"properties": {"immutableId": "synthetic-dcr"}}),
        )
        guid_detail = {
            "code": "InvalidTransformOutput",
            "target": "properties.dataFlows[0]",
            "message": message,
        }
        other_detail = {
            "code": "InvalidStream",
            "message": "IgnoredId [produced:'String', output:'Guid']",
        }
        for code, details in (
            ("InvalidPayload", [guid_detail]),
            ("InvalidTransformOutput", [guid_detail]),
            ("InvalidTransformOutput", [{"message": message}]),
            ("InvalidPayload", [other_detail, guid_detail]),
            ("InvalidPayload", [None, guid_detail]),
            ("InvalidTransformOutput", [None, guid_detail]),
            ("InvalidPayload", [
                guid_detail, {**other_detail, "code": "InvalidTransformOutput"},
            ]),
        ):
            with self.subTest(code=code, details=details):
                error = SimpleNamespace(status_code=400, text=json.dumps({
                    "error": {
                        "code": code,
                        "message": "Data collection rule is invalid",
                        "details": details,
                    },
                }))
                result = self.run_ingestion(
                    [Path("fixtures/shared.csv")], ["AWSCloudTrail"],
                    api_responses=[error, success],
                )
                self.assertEqual(
                    ["AwsEventId", "AwsRequestId", "SharedEventId"],
                    result["guid_columns"],
                )
                self.assertEqual(2, result["hit_api"].call_count)
                self.assertEqual(2, result["create_dcr"].call_count)
                self.assertEqual(2, result["get_schema_for_builtin"].call_count)
                result["senddtosentinel"].assert_called_once()

    def test_unrelated_wrapper_errors_and_non_400_responses_do_not_retry(self):
        transform_error = {"code": "InvalidTransformOutput"}
        for status, error in (
            (400, {"code": "InvalidPayload", "details": [{
                "code": "InvalidStream", "message": "InvalidTransformOutput",
            }]}),
            (400, {"code": "InvalidPayload", "message": "InvalidTransformOutput"}),
            (400, {"code": "InvalidPayload", "details": [None],
                   "message": "InvalidTransformOutput"}),
            (400, {"code": "InvalidPayload", "details": "InvalidTransformOutput"}),
            (400, {"code": "OtherError", "details": [transform_error]}),
            (400, {"code": "InvalidWrapper", "details": [transform_error]}),
            (403, {"code": "InvalidPayload", "details": [transform_error]}),
        ):
            with self.subTest(status=status, error=error):
                response = SimpleNamespace(
                    status_code=status, text=json.dumps({"error": error}),
                )
                api_responses = Mock(return_value=response)
                delete_dcr = Mock()
                with self.assertRaisesRegex(RuntimeError, f"DCR creation failed.*HTTP {status}"):
                    self.run_ingestion(
                        [Path("fixtures/shared.csv")], ["AWSCloudTrail"],
                        api_responses=api_responses,
                        upload_results=AssertionError("Unexpected upload"),
                        delete_dcr=delete_dcr,
                    )
                api_responses.assert_called_once()
                delete_dcr.assert_not_called()


class SampleSourceSchemaPreflightTests(unittest.TestCase):
    def setUp(self):
        script_path = MODULE_PATH.with_name("ingestASimSampleData.py")
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        self.ingestion_tree = tree
        names = {
            "prepare_custom_table_data", "validate_source_schema", "ensure_custom_table",
            "convert_schema_csv_to_json", "convert_data_csv_to_json",
            "infer_schema_from_data", "convert_data_type", "_response_payload",
        }
        nodes = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name in names
            or isinstance(node, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "reserved_columns"
                for target in node.targets
            )
        ]
        self.api = Mock()
        self.namespace = {
            "Path": Path, "csv": csv, "json": json,
            "fixture_preparation": FIXTURE_PREPARATION,
            "validate_table_name": lambda table: table,
            "create_table": Mock(return_value=({}, "table-url", "PUT")),
            "hit_api": self.api,
            "log_arm_response": Mock(),
            "get_table_status": Mock(),
        }
        exec(compile(
            ast.Module(body=nodes, type_ignores=[]), str(script_path), "exec",
        ), self.namespace)
        self.repo_root = MODULE_PATH.parents[3]
        self.sample_dir = self.repo_root / "Sample Data" / "ASIM"
        fixture_path = self.sample_dir / "Okta_Okta_Authentication_OktaV2_CL_IngestedLogs.csv"
        self.rows, self.table, self.datetime_keys = (
            self.namespace["convert_data_csv_to_json"](fixture_path)
        )
        self.schema, self.rows = self.namespace["prepare_custom_table_data"](
            self.sample_dir, self.repo_root, self.table, self.rows, self.datetime_keys,
        )
        self.ensure_table = self.namespace["ensure_custom_table"]

    def table_response(self, columns=None, *, status=200, standard_columns=None):
        return SimpleNamespace(
            status_code=status,
            text=json.dumps({"properties": {"schema": {
                "columns": self.schema if columns is None else columns,
                "standardColumns": standard_columns or [],
            }}}),
        )

    def test_okta_rawdata_only_table_names_missing_structured_source_fields(self):
        self.api.return_value = self.table_response([
            {"name": name, "type": column_type}
            for name, column_type in (
                ("RawData", "string"), ("TenantId", "string"),
                ("TimeGenerated", "datetime"), ("Type", "string"),
                ("_ResourceId", "string"),
            )
        ])
        with self.assertRaises(RuntimeError) as failure:
            self.ensure_table(self.schema, self.table)
        message = str(failure.exception)
        for field in ("OktaV2_CL", "EventOriginalType", "ActorUsername", "OriginalOutcomeResult"):
            self.assertIn(field, message)
        self.assertIn("missing columns:", message)
        self.api.assert_called_once_with("table-url", {}, "GET")

    def test_compatible_okta_reuse_accepts_type_aliases_and_extra_platform_columns(self):
        columns = [
            {
                **column,
                "type": "bool" if column["type"] == "boolean" else column["type"].upper(),
            }
            for column in self.schema if column["name"] != "TimeGenerated"
        ]
        self.api.return_value = self.table_response(columns, standard_columns=[
            {"name": "TimeGenerated", "type": "datetime"},
            {"name": "TenantId", "type": "string"},
            {"name": "Type", "type": "string"},
            {"name": "_ResourceId", "type": "string"},
        ])
        with patch("sys.stdout", io.StringIO()):
            self.ensure_table(self.schema, self.table)
        self.api.assert_called_once_with("table-url", {}, "GET")
        self.namespace["get_table_status"].assert_not_called()

    def test_incompatible_source_type_is_named_without_coercion(self):
        columns = [
            {**column, "type": "dynamic"} if column["name"] == "EventOriginalType"
            else column for column in self.schema
        ]
        self.api.return_value = self.table_response(columns)
        with self.assertRaisesRegex(
            RuntimeError, r"EventOriginalType \(expected string, actual dynamic\)",
        ):
            self.ensure_table(self.schema, self.table)
        self.api.assert_called_once_with("table-url", {}, "GET")

    def test_failed_preflight_stops_dcr_creation_upload_and_cleanup(self):
        self.api.return_value = self.table_response([
            {"name": "RawData", "type": "string"},
            {"name": "TimeGenerated", "type": "datetime"},
        ])
        create_dcr, upload, cleanup = Mock(), Mock(), Mock()
        with self.assertRaisesRegex(RuntimeError, "missing columns:"):
            SampleFixtureIngestionTests().run_ingestion(
                [Path("fixtures/okta.csv")], [self.table], "custom_log",
                overrides={
                    "prepare_custom_table_data": Mock(return_value=(self.schema, self.rows)),
                    "ensure_custom_table": self.ensure_table,
                    "create_dcr": create_dcr,
                    "senddtosentinel": upload,
                    "delete_dcr": cleanup,
                },
            )
        self.api.assert_called_once_with("table-url", {}, "GET")
        create_dcr.assert_not_called()
        upload.assert_not_called()
        cleanup.assert_not_called()

    def test_missing_table_keeps_creation_path_and_checks_created_schema(self):
        create_table = next(
            node for node in self.ingestion_tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "create_table"
        )
        self.namespace.update({
            "subscriptionId": "offline-subscription",
            "resourceGroupName": "offline-resource-group",
            "workspaceName": "offline-workspace",
        })
        exec(compile(
            ast.Module(body=[create_table], type_ignores=[]), "<create_table>", "exec",
        ), self.namespace)
        self.api.side_effect = [
            self.table_response(status=404),
            self.table_response(status=202),
            self.table_response(),
        ]
        with patch("sys.stdout", io.StringIO()):
            self.ensure_table(self.schema, self.table)
        self.assertEqual(["GET", "PUT", "GET"], [
            call.args[2] for call in self.api.call_args_list
        ])
        created_schema = self.api.call_args_list[1].args[1]["properties"]["schema"]
        self.assertEqual("OktaV2_CL", created_schema["name"])
        self.assertEqual(self.schema, created_schema["columns"])
        created_names = {column["name"] for column in created_schema["columns"]}
        self.assertTrue({
            "EventOriginalType", "ActorUsername", "OriginalOutcomeResult", "DebugData",
        }.issubset(created_names))
        self.assertNotIn("DebugData", self.rows[0])
        self.namespace["get_table_status"].assert_called_once_with(self.table)

    def test_created_table_must_match_schema_before_ingestion(self):
        self.api.side_effect = [
            self.table_response(status=404),
            self.table_response(status=202),
            self.table_response([{"name": "TimeGenerated", "type": "datetime"}]),
        ]
        with self.assertRaisesRegex(RuntimeError, "missing columns:"):
            self.ensure_table(self.schema, self.table)
        self.assertEqual(["GET", "PUT", "GET"], [
            call.args[2] for call in self.api.call_args_list
        ])

    def test_uninspectable_or_malformed_existing_schema_never_writes(self):
        for response in (
            self.table_response(status=403), self.table_response(status=500),
            SimpleNamespace(status_code=200, text="{}"),
            SimpleNamespace(status_code=200, text='{"properties": null}'),
            self.table_response([]),
            self.table_response([{"name": "EventOriginalType"}]),
            self.table_response(self.schema + [self.schema[0]]),
        ):
            with self.subTest(response=response):
                self.api.reset_mock()
                self.api.return_value = response
                with self.assertRaisesRegex(RuntimeError, "Source schema preflight"):
                    self.ensure_table(self.schema, self.table)
                self.api.assert_called_once_with("table-url", {}, "GET")

    def test_okta_schema_comes_from_repository_not_sparse_fixture_inference(self):
        types = {column["name"]: column["type"] for column in self.schema}
        self.assertEqual("string", types["EventOriginalType"])
        self.assertEqual("dynamic", types["DebugData"])
        self.assertEqual("boolean", types["SecurityContextIsProxy"])
        self.assertNotIn("DebugData", self.rows[0])
        self.assertEqual("user.session.start", self.rows[0]["EventOriginalType"])

    def test_repository_schema_converts_structured_fixture_values(self):
        rows = [{
            **self.rows[0],
            "DebugData": '{"requestId": "synthetic"}',
            "SecurityContextIsProxy": "false",
            "AuthenticationContextAuthenticationStep": "2",
        }]
        _, converted = self.namespace["prepare_custom_table_data"](
            self.sample_dir, self.repo_root, self.table, rows, self.datetime_keys,
        )
        self.assertEqual({"requestId": "synthetic"}, converted[0]["DebugData"])
        self.assertIs(False, converted[0]["SecurityContextIsProxy"])
        self.assertEqual(2, converted[0]["AuthenticationContextAuthenticationStep"])

    def test_declared_csv_keeps_priority_and_legacy_inference_remains_supported(self):
        prepare = self.namespace["prepare_custom_table_data"]
        rows = [{"Message": 123, "TimeGenerated": "2026-01-01T00:00:00Z"}]
        with tempfile.TemporaryDirectory() as temporary, patch("sys.stdout", io.StringIO()):
            root = Path(temporary)
            schema, _ = prepare(root, root, "Synthetic_CL", rows, [])
            self.assertEqual("int", schema[0]["type"])
            (root / "Synthetic_CL_Schema.csv").write_text(
                "ColumnName,ColumnType\nMessage,string\nTimeGenerated,datetime\n",
                encoding="utf-8",
            )
            schema, converted = prepare(root, root, "Synthetic_CL", rows, [])
            self.assertEqual("string", schema[0]["type"])
            self.assertEqual("123", converted[0]["Message"])
            schema, _ = prepare(
                root, self.repo_root, "OktaV2_CL", self.rows, self.datetime_keys,
            )
            (root / "OktaV2_CL_Schema.csv").write_text(
                "ColumnName,ColumnType\nTimeGenerated,datetime\n",
                encoding="utf-8",
            )
            csv_schema, _ = prepare(root, self.repo_root, "OktaV2_CL", self.rows, [])
            self.assertGreater(len(schema), len(csv_schema))


class SampleDcrCleanupTests(unittest.TestCase):
    def setUp(self):
        script_path = MODULE_PATH.with_name("ingestASimSampleData.py")
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        delete_dcr = next(
            node
            for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "delete_dcr"
        )
        self.hit_api = Mock(
            return_value=SimpleNamespace(status_code=204, text="")
        )
        self.log_arm_response = Mock()
        namespace = {
            "hit_api": self.hit_api,
            "log_arm_response": self.log_arm_response,
        }
        exec(
            compile(
                ast.Module(body=[delete_dcr], type_ignores=[]),
                str(script_path),
                "exec",
            ),
            namespace,
        )
        self.delete_dcr = namespace["delete_dcr"]

    def test_dcr_cleanup_uses_created_resource_url(self):
        resource_url = (
            "https://management.azure.com/subscriptions/sub/resourceGroups/"
            "rg/providers/Microsoft.Insights/dataCollectionRules/dcr"
            "?api-version=2022-06-01"
        )

        with patch("sys.stdout", io.StringIO()):
            self.delete_dcr(resource_url, "Contoso_CL")

        url, request, method = self.hit_api.call_args.args
        self.assertEqual(resource_url, url)
        self.assertEqual({}, request)
        self.assertEqual("DELETE", method)
        self.log_arm_response.assert_called_once_with(
            "DCR cleanup", "Contoso_CL", self.hit_api.return_value
        )

    def test_dcr_cleanup_failure_is_not_silenced(self):
        self.hit_api.return_value = SimpleNamespace(
            status_code=500, text=""
        )

        with (
            patch("sys.stdout", io.StringIO()),
            self.assertRaisesRegex(RuntimeError, "cleanup failed"),
        ):
            self.delete_dcr("dcr-url", "Contoso_CL")


class SampleUploadDiagnosticsTests(unittest.TestCase):
    def setUp(self):
        script_path = MODULE_PATH.with_name("ingestASimSampleData.py")
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        functions = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == "senddtosentinel"
        ]
        self.client = Mock()
        self.namespace = {
            "time": Mock(),
            "DefaultAzureCredential": Mock(),
            "LogsIngestionClient": Mock(return_value=self.client),
            "HttpResponseError": HttpResponseError,
            "endpoint_uri": "https://example.ingest.monitor.azure.com",
        }
        exec(compile(
            ast.Module(body=functions, type_ignores=[]), str(script_path), "exec",
        ), self.namespace)

    def test_upload_error_includes_status_and_preserves_service_message(self):
        error = HttpResponseError(
            message="(OperationFailed) Unable to verify permissions, please try again later."
        )
        error.status_code = 403
        self.client.upload.side_effect = error
        output = io.StringIO()
        with patch("sys.stdout", output):
            result = self.namespace["senddtosentinel"]("dcr-id", [{}], "Custom-s", 1)
        self.assertFalse(result)
        self.client.upload.assert_called_once()
        self.assertIn("HTTP 403", output.getvalue())
        self.assertIn("OperationFailed", output.getvalue())
        self.assertIn(str(error), output.getvalue())


class LegacyKqlSecurityTests(unittest.TestCase):
    def parser_document(self, parser_query="Contoso_CL | take 1"):
        return {
            "Parser": {"Version": "1.0.0"},
            "Normalization": {"Schema": "Authentication"},
            "ParserName": "ASimAuthenticationContoso",
            "EquivalentBuiltInParser": "_ASim_Authentication_Contoso",
            "ParserParams": [
                {
                    "Name": "disabled",
                    "Type": "bool",
                    "Default": False,
                },
                {
                    "Name": "eventtype_in",
                    "Type": "dynamic",
                    "Default": "dynamic([])",
                },
            ],
            "ParserQuery": parser_query,
        }

    def test_rejects_privileged_query_time_kql(self):
        queries = (
            "workspace('workspace-id').SecurityEvent | take 1",
            (
                "cluster('https://example.kusto.windows.net')"
                ".database('db').Table | take 1"
            ),
            (
                "externaldata(Value:string)"
                "['https://example.test/data.csv']"
            ),
            "Contoso_CL | evaluate bag_unpack(Payload)",
            ".show tables",
        )
        for parser_query in queries:
            with self.subTest(parser_query=parser_query):
                with self.assertRaisesRegex(
                    ValueError, "disallowed KQL construct"
                ):
                    PARSER_FILE_UTILS.validate_query_time_parser_document(
                        self.parser_document(parser_query)
                    )

    def test_ignores_dangerous_words_in_comments_and_strings(self):
        PARSER_FILE_UTILS.validate_query_time_parser_document(
            self.parser_document(
                "Contoso_CL\n"
                "| extend Note = 'workspace(''other'')'\n"
                "// evaluate externaldata('ignored')\n"
                "| take 1"
            )
        )

    def test_rejects_unsafe_execution_metadata(self):
        cases = (
            ("Normalization", {"Schema": "Auth'); workspace('x')"}),
            ("ParserName", "Parser); cluster('x')"),
            (
                "ParserParams",
                [
                    {
                        "Name": "disabled); evaluate python()",
                        "Type": "bool",
                        "Default": False,
                    }
                ],
            ),
        )
        for field, value in cases:
            with self.subTest(field=field):
                document = self.parser_document()
                document[field] = value
                with self.assertRaises(ValueError):
                    PARSER_FILE_UTILS.validate_query_time_parser_document(
                        document
                    )

    def test_legacy_runners_call_trusted_document_validator(self):
        run_testers = (
            MODULE_PATH.with_name("runAsimTesters.ps1")
            .read_text(encoding="utf-8")
        )
        filtering = (
            MODULE_PATH.with_name("ASimFilteringTest.py")
            .read_text(encoding="utf-8")
        )

        self.assertIn("assertSafeParserDocument", run_testers)
        self.assertIn(
            '.Replace("\'", "\'\'")',
            run_testers,
        )
        self.assertIn(
            "validate_query_time_parser_document(parser, parser_path)",
            filtering,
        )

    def test_validator_cli_rejects_unsafe_document(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "parser.json"
            path.write_text(
                json.dumps(self.parser_document()),
                encoding="utf-8",
            )
            safe = subprocess.run(
                [
                    os.sys.executable,
                    str(MODULE_PATH),
                    "validate-query-document",
                    str(path),
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(0, safe.returncode, safe.stderr)

            path.write_text(
                json.dumps(
                    self.parser_document(
                        "workspace('other').Table | take 1"
                    )
                ),
                encoding="utf-8",
            )
            unsafe = subprocess.run(
                [
                    os.sys.executable,
                    str(MODULE_PATH),
                    "validate-query-document",
                    str(path),
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(1, unsafe.returncode)
            self.assertIn(
                "disallowed KQL construct", unsafe.stderr
            )


class SampleTableNameSecurityTests(unittest.TestCase):
    def setUp(self):
        script_path = MODULE_PATH.with_name("ingestASimSampleData.py")
        tree = ast.parse(script_path.read_text(encoding="utf-8"))
        function_names = {
            "validate_table_name",
            "_response_payload",
            "log_arm_response",
            "convert_data_csv_to_json",
            "check_for_custom_table",
            "create_table",
            "create_dcr",
        }
        functions = [
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name in function_names
        ]
        built_in_tables = next(
            ast.literal_eval(node.value)
            for node in tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name)
                and target.id == "lia_supported_builtin_table"
                for target in node.targets
            )
        )
        namespace = {
            "csv": csv,
            "json": json,
            "re": re,
            "CUSTOM_LOG_TABLE_RE": re.compile(
                r"^[A-Za-z][A-Za-z0-9_]{0,60}_CL$"
            ),
            "lia_supported_builtin_table": built_in_tables,
            "subscriptionId": "subscription",
            "resourceGroupName": "resource-group",
            "workspaceName": "workspace",
            "workspace_id": "workspace-id",
            "dataCollectionEndpointname": "dce",
            "prnumber": "123",
        }
        exec(
            compile(
                ast.Module(body=functions, type_ignores=[]),
                str(script_path),
                "exec",
            ),
            namespace,
        )
        self.functions = namespace

    def write_fixture(self, types):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        path = Path(temporary.name) / "fixture.csv"
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(
                stream, fieldnames=["Type", "TimeGenerated"]
            )
            writer.writeheader()
            for table_name in types:
                writer.writerow(
                    {
                        "Type": table_name,
                        "TimeGenerated": "2026-01-01T00:00:00Z",
                    }
                )
        return path

    def test_accepts_allowlisted_builtin_and_strict_custom_table(self):
        validate = self.functions["validate_table_name"]

        self.assertEqual("AWSCloudTrail", validate("AWSCloudTrail"))
        self.assertEqual(
            "AZFWIdpsSignature", validate("AZFWIdpsSignature")
        )
        self.assertEqual("Contoso_CL", validate("Contoso_CL"))

    def test_rejects_table_name_path_and_url_manipulation(self):
        validate = self.functions["validate_table_name"]

        for value in (
            "../../Contoso_CL",
            "Contoso/Other_CL",
            "Contoso_CL?api-version=2022-10-01",
            "Contoso-Logs_CL",
            "Contoso_CL/../Other_CL",
            " Contoso_CL",
            "A" * 62 + "_CL",
        ):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    validate(value)

    def test_fixture_requires_one_valid_type(self):
        convert = self.functions["convert_data_csv_to_json"]

        with self.assertRaisesRegex(ValueError, "exactly one Type"):
            convert(self.write_fixture(["First_CL", "Second_CL"]))
        with self.assertRaises(ValueError):
            convert(self.write_fixture(["../../Contoso_CL"]))

    def test_arm_builders_validate_table_before_building_url(self):
        for function_name, args in (
            ("create_table", ("[]", "../../Contoso_CL")),
            ("create_dcr", ("[]", "../../Contoso_CL", "Custom")),
        ):
            with self.subTest(function=function_name):
                with self.assertRaises(ValueError):
                    self.functions[function_name](*args)

    def test_arm_logging_omits_raw_response_message(self):
        output = io.StringIO()
        response = SimpleNamespace(
            status_code=400,
            text=json.dumps(
                {
                    "error": {
                        "code": "InvalidPayload",
                        "message": "untrusted response content",
                    }
                }
            ),
        )

        with patch("sys.stdout", output):
            self.functions["log_arm_response"](
                "DCR creation", "Contoso_CL", response
            )

        self.assertIn("InvalidPayload", output.getvalue())
        self.assertNotIn("untrusted response content", output.getvalue())


class SourceControlParameterTests(unittest.TestCase):
    def validate(self, parameters, parent_parameters=None):
        return TEMPLATE_VERIFIER.validate_vim_parser_params(
            {"ParserParams": parameters},
            {"ParserParams": parent_parameters or [{"Name": "starttime"}, {"Name": "pack"}]},
        )

    def test_cutoff_is_optional_and_does_not_change_existing_filter_requirements(self):
        cutoff = {"Name": "cutofftime", "Type": "datetime", "Default": "datetime(null)"}
        start = {"Name": "starttime"}
        for parameters in ([start], [start, cutoff], [start, {"Name": "disabled"}, cutoff]):
            self.assertEqual("Pass", self.validate(parameters)[-1])
        self.assertIn("missing: starttime", self.validate([cutoff])[0])
        self.assertIn("unsupported: arbitrary", self.validate([start, {"Name": "arbitrary"}])[0])
        self.assertIn("unsupported: CutoffTime", self.validate([start, {"Name": "CutoffTime"}])[0])
        self.assertEqual(
            "Pass",
            self.validate([start], [start, cutoff, {"Name": "pack"}])[-1],
        )

    def test_cutoff_contract_rejects_wrong_types_defaults_and_duplicates(self):
        cutoff = {"Name": "cutofftime", "Type": "datetime", "Default": "datetime(null)"}
        for declarations in (
            [cutoff | {"Type": "string"}],
            [cutoff | {"Default": "now()"}],
            [cutoff | {"Default": None}],
            [{"Name": "cutofftime", "Type": "datetime"}],
            [{"Name": "cutofftime", "Default": "datetime(null)"}],
            [cutoff, cutoff],
        ):
            with self.subTest(declarations=declarations):
                result = self.validate([{"Name": "starttime"}, *declarations])
                self.assertIn("cutofftime must be declared once as datetime", result[0])
                self.assertIn("Fail", result[-1])


class CutoffFilteringTests(unittest.TestCase):
    cutoff = {"Name": "cutofftime", "Type": "datetime", "Default": "datetime(null)"}

    def test_cutoff_dispatch_preserves_schema_parameters_and_rejects_unknown_parameters(self):
        for parameter, valid in ((self.cutoff, True), ({"Name": "unknown"}, False)):
            with self.subTest(parameter=parameter):
                parser = {
                    "ParserParams": [{"Name": "disabled", "Type": "bool", "Default": False}, parameter],
                    "ParserQuery": "Synthetic_CL",
                    "Normalization": {"Schema": "Dns"},
                }
                case = FILTERING_VALIDATOR.FilteringTest(parser_file_path="synthetic.yaml")
                with (
                    patch.object(FILTERING_VALIDATOR.os.path, "exists", return_value=True),
                    patch.object(FILTERING_VALIDATOR, "get_parser", return_value=parser),
                    patch.object(FILTERING_VALIDATOR, "create_query_definition_string", return_value="definition"),
                    patch.object(case, "check_data_in_workspace"),
                    patch.object(case, "get_columns_of_parser_answer", return_value={"TimeGenerated"}),
                    patch.object(case, "send_param_to_test") as schema_test,
                    patch.object(case, "cutofftime_test") as cutoff_test,
                    patch.object(case, "legacy_eventtype_compatibility_test"),
                ):
                    if valid:
                        case.tests_main_func()
                        cutoff_test.assert_called_once_with(self.cutoff, "definition")
                    else:
                        with self.assertRaisesRegex(AssertionError, "No such parameter"):
                            case.tests_main_func()
                        cutoff_test.assert_not_called()
                    self.assertEqual("disabled", schema_test.call_args.args[0]["Name"])
                    schema_test.assert_called_once()

    def test_cutoff_boundaries_accept_only_exact_historical_results(self):
        good_rows = [
            ["null", 3, 3, 0],
            ["before_first", 0, 0, 0],
            ["at_first", 0, 0, 0],
            ["at_last", 2, 2, 0],
            ["after_last", 3, 3, 0],
            ["future", 3, 3, 0],
        ]
        for scenario, actual, expected, outside in (
            (None, None, None, None),
            ("null", 0, 3, 0),
            ("null", 0, 0, 0),
            ("at_first", 1, 0, 1),
            ("at_last", 0, 2, 0),
            ("at_last", 2, 2, 1),
            ("future", 0, 3, 0),
        ):
            with self.subTest(scenario=scenario, actual=actual, outside=outside):
                rows = [
                    row if row[0] != scenario else [scenario, actual, expected, outside]
                    for row in good_rows
                ]
                case = FILTERING_VALIDATOR.FilteringTest()
                with patch.object(case, "send_query", return_value=SimpleNamespace(
                    tables=[SimpleNamespace(rows=rows)]
                )) as send:
                    if scenario is None:
                        case.cutofftime_test(self.cutoff, "definition\n")
                    else:
                        with self.assertRaises(AssertionError):
                            case.cutofftime_test(self.cutoff, "definition\n")
                query = send.call_args.args[0]
                self.assertIn("materialize(query())", query)
                self.assertIn("query(cutofftime=(datetime(null)))", query)
                self.assertIn("TimeGenerated < (first_timestamp)", query)
                self.assertIn("TimeGenerated >= (last_timestamp)", query)
                self.assertIn("first_timestamp - 1ms", query)
                self.assertIn("last_timestamp + 1ms", query)
                self.assertIn("query(cutofftime=(now() + 1h))", query)
                send.assert_called_once()

    def test_cutoff_contract_is_checked_before_querying(self):
        for declaration in (
            self.cutoff | {"Type": "string"},
            self.cutoff | {"Default": "now()"},
        ):
            with self.subTest(declaration=declaration):
                case = FILTERING_VALIDATOR.FilteringTest()
                with patch.object(case, "send_query") as send:
                    with self.assertRaises(AssertionError):
                        case.cutofftime_test(declaration, "definition\n")
                send.assert_not_called()


class SampleFixtureSelectionTests(unittest.TestCase):
    def setUp(self):
        temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(temporary_directory.cleanup)
        self.sample_dir = Path(temporary_directory.name)

    def fixture(self, table=None, types=None):
        suffix = f"_{table}" if table else ""
        path = self.sample_dir / f"Proofpoint_TAP_EmailEvent{suffix}_IngestedLogs.csv"
        with path.open("w", newline="", encoding="utf-8") as sample_file:
            writer = csv.DictWriter(sample_file, fieldnames=["Type", "id"])
            writer.writeheader()
            for fixture_type in types if types is not None else [table]:
                writer.writerow({"Type": fixture_type, "id": "synthetic-id"})
        return path

    def resolve(self, query):
        return PARSER_FILE_UTILS.resolve_sample_data_path(
            self.sample_dir, "Proofpoint", "TAP", "EmailEvent", query
        )

    def template_results(self, **properties):
        parser_dir = (
            MODULE_PATH.parents[3]
            / "Parsers" / "ASimEmailEvent" / "Parsers"
        )
        parser = TEMPLATE_VERIFIER.read_local_yaml(
            parser_dir / "ASimEmailEventProofpointTAPClicksPermitted.yaml"
        )
        parser.update(properties)
        union = TEMPLATE_VERIFIER.read_local_yaml(parser_dir / "ASimEmailEvent.yaml")
        return TEMPLATE_VERIFIER.extract_and_check_properties(
            parser, union, "ASim", str(self.sample_dir)
        )

    def test_only_named_aws_wrappers_skip_fixture_lookup(self):
        for name, status in (
            ("ASimAuditEventAWSCloudTrail", "Skipped"),
            ("ASimUserManagementAWSCloudTrail", "Skipped"),
            ("ASimAuthenticationAWSCloudTrail", "Fail"),
            ("ASimAuditEventAWSCloudTrailChild", "Fail"),
        ):
            with self.subTest(parser=name), patch.object(
                TEMPLATE_VERIFIER, "resolve_sample_data_path",
                side_effect=FileNotFoundError("Required fixture is missing"),
            ) as resolve:
                results = self.template_results(ParserName=name)
                self.assertIn(status, results[-1][2])
                self.assertEqual(status == "Fail", resolve.called)
                self.assertTrue(any("Fail" in result[2] for result in results[:-1]))

    def test_only_switches_the_source_that_mismatches_the_legacy_fixture(self):
        legacy = self.fixture(types=["ProofPointTAPClicksPermittedV2_CL"])
        legacy_contents = legacy.read_bytes()
        sources = [
            "ProofPointTAPClicksBlockedV2_CL",
            "ProofPointTAPClicksPermittedV2_CL",
        ]
        fixtures = {source: self.fixture(source) for source in sources}
        for source in sources:
            for query in (
                f"let parser = () {{\n{source}\n| where true\n}};\nparser()",
                f"let parser = () {{ {source} | where true }}; parser()",
            ):
                with self.subTest(source=source, query=query):
                    expected = (
                        legacy if source == "ProofPointTAPClicksPermittedV2_CL"
                        else fixtures[source]
                    )
                    self.assertEqual(self.resolve(query), expected)
        self.assertEqual(legacy.read_bytes(), legacy_contents)

    def test_matching_legacy_is_kept_even_if_source_specific_data_is_invalid(self):
        source = "ProofPointTAPClicksPermittedV2_CL"
        legacy = self.fixture(types=[source])
        self.fixture(source, types=["Wrong_CL"])
        self.assertEqual(self.resolve(f"{source} | where true"), legacy)

    def test_source_specific_is_used_for_empty_or_mixed_legacy_types(self):
        source = "ProofPointTAPClicksBlockedV2_CL"
        selected = self.fixture(source)
        for types in ([], [""], [source, "Other_CL"]):
            with self.subTest(types=types):
                self.fixture(types=types)
                self.assertEqual(self.resolve(f"{source} | where true"), selected)

    def test_source_specific_fixture_does_not_require_a_legacy_fixture(self):
        source = "ProofPointTAPClicksBlockedV2_CL"
        selected = self.fixture(source)
        self.assertEqual(self.resolve(f"{source} | where true"), selected)

    def test_template_and_ingestion_accept_a_source_specific_only_fixture(self):
        source = "ProofPointTAPClicksPermittedV2_CL"
        selected = self.fixture(source)
        self.assertEqual(self.resolve(f"{source} | where true"), selected)
        self.assertTrue(all(result[2] == "Pass" for result in self.template_results()))

    def test_template_and_ingestion_keep_matching_legacy_data(self):
        source = "ProofPointTAPClicksPermittedV2_CL"
        legacy = self.fixture(types=[source])
        self.fixture(source, types=["Wrong_CL"])
        self.assertEqual(self.resolve(f"{source} | where true"), legacy)
        self.assertTrue(all(result[2] == "Pass" for result in self.template_results()))

    def test_template_reports_fixture_resolution_errors_as_validation_failures(self):
        source = "ProofPointTAPClicksPermittedV2_CL"
        self.fixture(source, types=["Wrong_CL"])
        with self.assertRaises(ValueError):
            self.resolve(f"{source} | where true")
        sample_result = self.template_results()[-1]
        self.assertIn("Fail", sample_result[2])
        self.assertIn("must contain only Type", sample_result[1])

    def test_preserves_legacy_fallback_without_a_matching_source_specific_file(self):
        legacy = self.fixture(types=["ProofPointTAPClicksPermittedV2_CL"])
        self.fixture("ProofPointTAPClicksBlockedV2_CL")
        self.assertEqual(
            self.resolve("ProofPointTAPClicksPermittedV2_CL | where true"),
            legacy,
        )

    def test_does_not_select_fixtures_from_comments_or_string_values(self):
        legacy = self.fixture(types=["Other_CL"])
        self.fixture("ProofPointTAPClicksBlockedV2_CL")
        decoy = "ProofPointTAPClicksBlockedV2_CL | where true"
        for decoration in (
            f"// {decoy}",
            f"/*\n{decoy}\n*/",
            f'let description = "{decoy}";',
            f'let description = @"\n{decoy}\n";',
            f"let description = @'\n{decoy}\n';",
            f"let description = ```\n{decoy}\n```;",
        ):
            with self.subTest(decoration=decoration):
                self.assertEqual(
                    self.resolve(decoration + "\nOther_CL | where true"), legacy
                )

    def test_invalid_source_specific_type_does_not_fall_back_to_legacy(self):
        self.fixture(types=["ProofPointTAPClicksPermittedV2_CL"])
        blocked = "ProofPointTAPClicksBlockedV2_CL"
        for types in (
            ["ProofPointTAPClicksPermittedV2_CL"],
            [blocked, "ProofPointTAPClicksPermittedV2_CL"],
            [],
        ):
            with self.subTest(types=types):
                self.fixture(blocked, types=types)
                with self.assertRaisesRegex(ValueError, "must contain only Type"):
                    self.resolve(f"{blocked} | where true")

    def test_multiple_matching_source_specific_fixtures_are_rejected(self):
        self.fixture(types=["Other_CL"])
        self.fixture("First_CL")
        self.fixture("Second_CL")
        with self.assertRaisesRegex(ValueError, "Multiple source-specific"):
            self.resolve(
                "let first = First_CL | where true;\n"
                "let second = Second_CL | where true;\nfirst"
            )

    def test_union_source_specific_routing_accounts_for_all_operands(self):
        self.fixture(types=["Other_CL"])
        self.fixture("First_CL")
        self.fixture("Second_CL")
        for query in (
            "union isfuzzy=true\nFirst_CL,\nSecond_CL | where true",
            "union isfuzzy=true First_CL, Second_CL | where true",
            "First_CL | union Second_CL | where true",
            "union kind=outer withsource=Source First_CL, Second_CL | where true",
        ):
            with self.subTest(query=query):
                with self.assertRaisesRegex(ValueError, "Multiple source-specific"):
                    self.resolve(query)

    def test_fuzzy_union_with_one_matching_fixture_preserves_legacy_priority(self):
        selected = self.fixture("Second_CL")
        for query in (
            "union isfuzzy=true\nFirst_CL,\nSecond_CL | where true",
            "union isfuzzy=true First_CL, Second_CL | where true",
        ):
            for legacy_type in ("Second_CL", "Other_CL"):
                with self.subTest(query=query, legacy_type=legacy_type):
                    legacy = self.fixture(types=[legacy_type])
                    expected = legacy if legacy_type == "Second_CL" else selected
                    self.assertEqual(self.resolve(query), expected)

    def test_matching_legacy_is_preserved_with_an_unresolved_union(self):
        source = "First_CL"
        legacy = self.fixture(types=[source])
        self.fixture(source)
        query = (
            f"let current = {source} | where true;\n"
            "union current, table('Older_CL') | where true"
        )
        self.assertEqual(self.resolve(query), legacy)

    def test_version_union_keeps_matching_legacy_even_with_multiple_fixtures(self):
        legacy = self.fixture(types=["First_CL"])
        self.fixture("First_CL")
        self.fixture("Second_CL")
        for query in (
            "union isfuzzy=true\nFirst_CL,\nSecond_CL | where true",
            "union isfuzzy=true First_CL, Second_CL | where true",
        ):
            with self.subTest(query=query):
                self.assertEqual(self.resolve(query), legacy)

    def test_unresolved_union_uses_legacy_when_pipeline_scan_has_no_match(self):
        legacy = self.fixture(types=["Other_CL"])
        self.fixture("First_CL")
        self.fixture("Second_CL")
        for query in (
            "union First_CL, table('Second_CL') | where true",
            "union hint.spread=2 First_CL, Second_CL | where true",
        ):
            with self.subTest(query=query):
                self.assertEqual(legacy, self.resolve(query))
        legacy.unlink()
        with self.assertRaises(FileNotFoundError):
            self.resolve("union First_CL, table('Second_CL') | where true")

    def test_unresolved_union_still_rejects_multiple_pipeline_fixtures(self):
        self.fixture(types=["Other_CL"])
        self.fixture("First_CL")
        self.fixture("Second_CL")
        with self.assertRaisesRegex(ValueError, "Multiple source-specific"):
            self.resolve("union (First_CL | where true), (Second_CL | where true)")

    def test_union_without_source_specific_fixtures_preserves_legacy_behavior(self):
        legacy = self.fixture(types=["First_CL"])
        for query in (
            "union isfuzzy=true First_CL, Second_CL | where true",
            "union First_CL, table('Second_CL') | where true",
        ):
            with self.subTest(query=query):
                self.assertEqual(self.resolve(query), legacy)

    def test_union_of_one_literal_source_retains_matching_legacy_data(self):
        source = "First_CL"
        legacy = self.fixture(types=[source])
        self.fixture(source)
        self.assertEqual(
            self.resolve(f"union isfuzzy=true {source} | where true"), legacy
        )

    def test_missing_source_specific_and_legacy_fixtures_fail_explicitly(self):
        with self.assertRaises(FileNotFoundError):
            self.resolve("ProofPointTAPClicksBlockedV2_CL | where true")

    def test_local_function_union_resolves_the_actual_aws_parser(self):
        root = MODULE_PATH.parents[3]
        document = TEMPLATE_VERIFIER.read_local_yaml(
            root / "Parsers" / "ASimUserManagement" / "Parsers"
            / "vimUserManagementAWSCloudTrail.yaml"
        )
        self.assertEqual(
            root / "Sample Data" / "ASIM"
            / "AWS_CloudTrail_UserManagement_AWSCloudTrail_IngestedLogs.csv",
            PARSER_FILE_UTILS.resolve_sample_data_path(
                root / "Sample Data" / "ASIM", "AWS", "CloudTrail",
                "UserManagement", document["ParserQuery"],
            ),
        )

    def test_unresolved_union_pipeline_fallback_reports_usage_and_checks_type(self):
        query = (
            "let Events = First_CL | where true;\n"
            "union ParseFirst(Events), ParseSecond(Events) | project id"
        )
        self.fixture(types=["Other_CL"])
        self.fixture("First_CL", types=["Wrong_CL"])
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            with self.assertRaisesRegex(ValueError, "must contain only Type"):
                self.resolve(query)
            selected = self.fixture("First_CL")
            self.assertEqual(selected, self.resolve(query))
        self.assertIn("falling back to legacy pipeline-based", output.getvalue())

    def test_incomplete_union_resolution_uses_only_the_old_pipeline_scan(self):
        selected = self.fixture("First_CL")
        self.fixture("Second_CL")
        query = (
            "let Events = First_CL | where true;\n"
            "let OtherEvents = union Second_CL | where true;\n"
            "union ParseFirst(Events), ParseSecond(Events) | project id"
        )
        self.assertEqual(selected, self.resolve(query))

    def test_rejects_unsafe_fixture_name_components(self):
        cases = (
            ("../Proofpoint", "TAP", "EmailEvent", "EventVendor"),
            ("Proofpoint", "TAP/Other", "EmailEvent", "EventProduct"),
            ("Proofpoint", "TAP", "../EmailEvent", "Normalization.Schema"),
        )
        for event_vendor, event_product, schema, label in cases:
            with self.subTest(label=label):
                with self.assertRaisesRegex(ValueError, label):
                    PARSER_FILE_UTILS.resolve_sample_data_path(
                        self.sample_dir,
                        event_vendor,
                        event_product,
                        schema,
                        "Synthetic_CL | where true",
                    )

    def test_containment_guard_rejects_parent_path(self):
        with self.assertRaisesRegex(ValueError, "outside"):
            PARSER_FILE_UTILS._resolve_contained_path(
                self.sample_dir.resolve(),
                Path("..") / "outside.csv",
            )
