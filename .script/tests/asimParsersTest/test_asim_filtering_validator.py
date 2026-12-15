import ast
import importlib.util
import os
import re
import json
import unittest
from datetime import datetime, timedelta, timezone
from itertools import permutations
from types import SimpleNamespace
from unittest.mock import Mock, patch


SCRIPT_PATH = os.path.join(os.path.dirname(__file__), "ASimFilteringTest.py")
SPEC = importlib.util.spec_from_file_location("asim_filtering_validator", SCRIPT_PATH)
validator = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(validator)

EXPECTED_EMAIL_EVENT_PARAMETERS = {
    "disabled": "",
    "starttime": "EventStartTime",
    "endtime": "EventEndTime",
    "ipaddr_has_any_prefix": "IpAddr",
    "emailfromaddress_has_any": "EmailFromAddress",
    "emailrecipient_has_any": (
        "EmailToRecipients",
        "EmailCCRecipients",
        "EmailBCCRecipients",
    ),
    "emailsubject_has_any": "EmailSubject",
    "emaildirection_in": "EmailDirection",
    "emaildeliverylocation_in": "EmailDeliveryLocation",
    "eventresult": "EventResult",
    "pack": "",
}


def response(rows):
    return SimpleNamespace(tables=[SimpleNamespace(rows=rows)])


def snapshot_response(query, evaluate):
    """Evaluate tagged KQL branches against one synthetic request snapshot."""
    if "\nunion " not in query:
        return evaluate(query)
    baseline = re.search(r"let baseline = materialize\((.*?)\);\n", query)
    if baseline is None:
        raise AssertionError("Comparison query must materialize its baseline")
    branches = re.findall(
        r"\((.*?) \| project comparison_side='([^']+)', [^\n]*\)",
        query.split("\nunion ", 1)[1],
        re.DOTALL,
    )
    if not branches:
        raise AssertionError("Comparison query must tag its result branches")
    rows = []
    for branch, side in branches:
        branch = re.sub(r"\bbaseline\b", lambda match: baseline.group(1), branch)
        rows.extend([side, *row] for row in evaluate(branch).tables[0].rows)
    return response(rows)


class IdentityComparedRow:
    """Model SDK rows that iterate over values but retain object equality."""

    def __init__(self, values):
        self.values = values

    def __iter__(self):
        return iter(self.values)

    def __repr__(self):
        return repr(self.values)


def tagged_response(**branches):
    return response([
        IdentityComparedRow([side, *row])
        for side, rows in branches.items() for row in rows
    ])


def filtered_rows_for_query(query, parameter_name, rows):
    parameter_match = re.search(rf"{parameter_name}=dynamic\(\[([^\]]*)\]\)", query)
    if parameter_match is None and "| where" in query:
        parameter_match = re.search(r"dynamic\(\[([^\]]*)\]\)", query.split("query() | where", 1)[1])
    if parameter_match is None:
        return rows
    values = re.findall(r"@'([^']*)'", parameter_match.group(1))
    if validator.DUMMY_VALUE.strip("'") in query:
        return []
    matches = []
    for row in rows:
        output_value = str(row[0]).casefold()
        normalized_values = [value.casefold() for value in values]
        if parameter_name.endswith("_has_any_prefix"):
            matched = any(output_value.startswith(value) for value in normalized_values)
        elif parameter_name.endswith("_has_any"):
            matched = any(value in output_value for value in normalized_values)
        else:
            matched = output_value in normalized_values
        if matched:
            matches.append(row)
    return matches


class EmailEventFilteringValidatorTests(unittest.TestCase):
    def make_test(self, query_responses):
        test = validator.FilteringTest()
        test.send_query = Mock(side_effect=query_responses)
        return test

    def test_email_event_catalog_maps_all_standard_parameters(self):
        self.assertEqual(
            validator.all_schemas_parameters["EmailEvent"],
            EXPECTED_EMAIL_EVENT_PARAMETERS,
        )

    def test_legacy_asim_tester_catalog_matches_shared_validator(self):
        legacy_path = os.path.join(
            os.path.dirname(__file__),
            "..",
            "..",
            "..",
            "ASIM",
            "dev",
            "ASimTester",
            "filteringTest",
            "ASimFilteringTest.py",
        )
        with open(legacy_path, encoding="utf-8") as legacy_file:
            syntax_tree = ast.parse(legacy_file.read())
        mapping_assignment = next(
            node
            for node in syntax_tree.body
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == "all_schemas_parameters"
                for target in node.targets
            )
        )
        legacy_mapping = ast.literal_eval(mapping_assignment.value)
        self.assertEqual(legacy_mapping["EmailEvent"], EXPECTED_EMAIL_EVENT_PARAMETERS)

    def test_email_event_catalog_covers_the_unifier_parser_parameters(self):
        parser_path = os.path.join(
            os.path.dirname(__file__),
            "..",
            "..",
            "..",
            "Parsers",
            "ASimEmailEvent",
            "Parsers",
            "imEmailEvent.yaml",
        )
        parser = validator.get_parser(parser_path)
        self.assertLessEqual(
            {param["Name"] for param in parser["ParserParams"]},
            set(validator.all_schemas_parameters["EmailEvent"]),
        )
        self.assertIn("disabled", validator.all_schemas_parameters["EmailEvent"])

    def test_email_event_defaults_and_pack_control_preserve_rows(self):
        test = self.make_test(
            [
                tagged_response(baseline=[[7]], actual=[[7]]),
                tagged_response(baseline=[[7]], actual=[[7]]),
            ]
        )
        test.email_event_default_test(
            [
                {"Name": "ipaddr_has_any_prefix", "Type": "dynamic", "Default": "dynamic([])"},
                {"Name": "eventresult", "Type": "string", "Default": "*"},
            ],
            "let query=(ipaddr_has_any_prefix:dynamic=dynamic([]),eventresult:string='*') { Logs };\n",
        )
        test.pack_test("let query(pack:bool=false) { Logs };\n")
        self.assertIn("query(ipaddr_has_any_prefix=dynamic([]), eventresult='*')", test.send_query.call_args_list[0].args[0])
        self.assertIn("query(pack=true)", test.send_query.call_args_list[1].args[0])

    def test_existing_schema_mappings_and_disabled_control_remain_supported(self):
        self.assertEqual(
            validator.all_schemas_parameters["Authentication"]["eventtype_in"],
            "EventType",
        )
        self.assertEqual(
            validator.all_schemas_parameters["NetworkSession"]["srcipaddr_has_any_prefix"],
            "SrcIpAddr",
        )
        test = self.make_test([response([[0]]), response([[5]])])
        test.disabled_test("let query(disabled:bool=false) { Logs };\n")
        self.assertIn("query(disabled=true)", test.send_query.call_args_list[0].args[0])
        self.assertIn("query(disabled=false)", test.send_query.call_args_list[1].args[0])

    def test_datetime_contracts_use_inclusive_native_multisets_with_divergent_clocks(self):
        first_raw = datetime(2026, 10, 21, tzinfo=timezone.utc)
        first_event = datetime(2001, 1, 1, tzinfo=timezone.utc)
        events = [
            {"TimeGenerated": first_raw + timedelta(days=offset),
             "EventStartTime": first_event + timedelta(days=offset),
             "EventEndTime": first_event + timedelta(days=offset, hours=1)}
            for offset in (0, 1, 1, 2)
        ]
        for schema in ("NetworkSession", "ProcessEvent", "EmailEvent"):
            for parameter in ("starttime", "endtime"):
                for defect in (None, "exclusive", "wrong-clock", "duplicates"):
                    with self.subTest(schema=schema, parameter=parameter, defect=defect):
                        column = validator.all_schemas_parameters[schema][parameter]
                        contract = (("EventStartTime" if parameter == "starttime" else "EventEndTime")
                                    if schema == "EmailEvent" else "TimeGenerated")
                        timestamps = sorted({event[column] for event in events})
                        grouped = [[value, sum(event[column] == value for event in events)]
                                   for value in timestamps]
                        bound_values = {
                            "datetime(null)": None,
                            "first_timestamp - 1ms": timestamps[0] - timedelta(milliseconds=1),
                            "first_timestamp": timestamps[0],
                            "midpoint": timestamps[1],
                            "last_timestamp": timestamps[-1],
                            "last_timestamp + 1ms": timestamps[-1] + timedelta(milliseconds=1),
                        }

                        def send_query(query):
                            if "| project mid_point" in query:
                                for function in ("min", "max", "count_distinct"):
                                    self.assertIn(f"{function}({column})", query)
                                return response([[timestamps[1], 3, 172800000000]])
                            if "union " not in query:
                                self.assertIn(f"project {column}", query)
                                return response(grouped)
                            operator = ">=" if parameter == "starttime" else "<="
                            actual_branches = re.findall(
                                rf"query\({parameter}=\((.*?)\)\) .*?scenario='([^']+)', comparison_side='actual'",
                                query,
                            )
                            expected_branches = re.findall(
                                r"baseline \| where .*? or (\w+) (>=|<=) \((.*?)\) \| summarize"
                                r".*?scenario='([^']+)', comparison_side='expected'", query,
                            )
                            self.assertEqual(len(actual_branches), 6)
                            self.assertEqual(len(expected_branches), 6)
                            branches = [(scenario, "actual", contract, operator, expression)
                                        for expression, scenario in actual_branches]
                            branches.extend((scenario, "expected", clock, comparison, expression)
                                            for clock, comparison, expression, scenario in expected_branches)
                            result = []
                            for scenario, kind, clock, comparison, expression in branches:
                                bound = bound_values[expression]
                                if kind == "actual" and defect == "wrong-clock":
                                    clock = "TimeGenerated" if schema == "EmailEvent" else "EventStartTime"
                                matches = []
                                for event in events:
                                    value = event[clock]
                                    matched = (bound is None or
                                               (value >= bound if comparison == ">=" else value <= bound))
                                    if kind == "actual" and defect == "exclusive" and bound == value:
                                        matched = False
                                    if matched:
                                        matches.append(event)
                                if kind == "actual" and defect == "duplicates" and matches:
                                    matches = matches[:-1]
                                result.extend([
                                    [scenario, kind, value,
                                     sum(event[column] == value for event in matches)]
                                    for value in timestamps
                                    if any(event[column] == value for event in matches)
                                ])
                            return response(result)

                        test = self.make_test([])
                        test.send_query.side_effect = send_query
                        args = ({"Name": parameter, "Type": "datetime"}, "", column)
                        if defect is None:
                            test.datetime_test(*args)
                        else:
                            with self.assertRaises(AssertionError):
                                test.datetime_test(*args)
                        if defect is None:
                            self.assertEqual(column, contract)
                            self.assertEqual(test.send_query.call_count, 3)

    def test_datetime_filter_reports_an_untestable_mapped_timestamp_range(self):
        for distinct_timestamps, microseconds in ((0, None), (1, 0), (2, 1)):
            with self.subTest(distinct=distinct_timestamps, microseconds=microseconds):
                test = self.make_test(
                    [
                        response([["2026-10-21T00:00:00Z"], ["2026-10-21T00:00:00Z"]]),
                        response([["2026-10-21T00:00:00Z", distinct_timestamps, microseconds]]),
                    ]
                )
                with patch.object(validator, "print_and_flush") as report:
                    test.datetime_test(
                        {"Name": "starttime", "Type": "datetime"},
                        "let query(starttime:datetime=datetime(null)) { Logs };\n",
                        "EventStartTime",
                    )
                self.assertEqual(test.send_query.call_count, 2)
                self.assertIn("EventStartTime", report.call_args.args[0])
        test = self.make_test([tagged_response(baseline=[[3]], actual=[[3]]), response([[0]])])
        with patch.object(validator, "print_and_flush") as report:
            test.send_param_to_test(
                {"Name": "starttime", "Type": "datetime", "Default": "datetime(null)"},
                "", {"EventStartTime"}, "TimeGenerated",
            )
        self.assertIn("unavailable", report.call_args.args[0])
        self.assertIn("query(starttime=datetime(null))", test.send_query.call_args_list[0].args[0])
        self.assertIn("9999-12-31", test.send_query.call_args_list[1].args[0])

    def test_username_substrings_are_selective_regardless_of_case_and_row_order(self):
        usernames = (
            "contoso.user@CONTOSO.local",
            "host-403115$@CONTOSO.local",
            "contoadmin@CONTOSO.local",
            "contoadmin@CONTO-DMZ.Local",
        )
        test = self.make_test([])
        for ordering in permutations(usernames):
            with self.subTest(ordering=ordering):
                rows = [[username, 1] for username in ordering]
                selected = test.get_substrings_list(rows, 2, ".")
                self.assertGreater(len(selected), 0)
                for substring in selected:
                    matches = [
                        value for value in ordering
                        if substring.casefold() in value.casefold()
                    ]
                    self.assertGreater(len(matches), 0)
                    self.assertLess(len(matches), len(ordering))

    def test_substring_selection_does_not_reuse_a_case_variant(self):
        value = "first@corp.test"
        self.assertEqual(
            validator.get_substring_or_default(
                value, "TEST", [[value], ["second@other.example"]], ["test"]
            ),
            value,
        )

    def test_substring_list_does_not_duplicate_case_variants_without_delimiters(self):
        test = self.make_test([])
        selected = test.get_substrings_list([["ADMIN"], ["admin"], ["operator"]], 2, ".")
        self.assertEqual(selected, ["ADMIN", "operator"])

    def test_sparse_maillog_filter_checks_match_and_absent_values(self):
        test = self.make_test(
            [
                response([["Delivered", 4]]),
                tagged_response(expected=[["Delivered", 4]], actual=[["Delivered", 4]]),
                response([]),
            ]
        )
        test.scalar_test(
            {"Name": "eventresult", "Type": "string"},
            "let query(eventresult:string='*') { MailLog };\n",
            "EventResult",
        )
        self.assertIn("query(eventresult='Delivered')", test.send_query.call_args_list[1].args[0])
        self.assertIn("!not_REAL_vAlUe", test.send_query.call_args_list[2].args[0])

    def test_sparse_dynamic_filter_checks_match_empty_and_absent_values(self):
        test = self.make_test(
            [
                response([["Inbound", 2]]),
                tagged_response(baseline=[[2]], actual=[[2]]),
                tagged_response(baseline=[["Inbound", 2]], actual=[["Inbound", 2]],
                                actual_expected=[["Inbound", 2]]),
                response([]),
            ]
        )
        test.dynamic_test(
            {"Name": "emaildirection_in", "Type": "dynamic", "Default": "dynamic([])"},
            "let query(emaildirection_in:dynamic=dynamic([])) { MailLog };\n",
            "EmailDirection",
        )
        self.assertIn("emaildirection_in=dynamic([])", test.send_query.call_args_list[1].args[0])
        self.assertIn("emaildirection_in=dynamic", test.send_query.call_args_list[3].args[0])

    def test_message_sender_and_subject_has_any_filters(self):
        cases = [
            ("emailfromaddress_has_any", "EmailFromAddress", "alice@alpha.test", "bob@beta.test"),
            ("emailsubject_has_any", "EmailSubject", "Invoice 1042", "Reset access"),
        ]
        for parameter_name, column_name, first_value, second_value in cases:
            with self.subTest(parameter=parameter_name):
                baseline_rows = [[first_value, 2], [second_value, 1]]
                test = self.make_test([])

                def send_query(query):
                    if "| count" in query:
                        return response([[3]])
                    if f"query() | summarize count() by {column_name}" in query:
                        return response(baseline_rows)
                    return response(filtered_rows_for_query(query, parameter_name, baseline_rows))

                test.send_query.side_effect = lambda query: snapshot_response(query, send_query)
                test.dynamic_test(
                    {"Name": parameter_name, "Type": "dynamic", "Default": "dynamic([])"},
                    f"let query({parameter_name}:dynamic=dynamic([])) {{ Message }};\n",
                    column_name,
                )
                self.assertTrue(
                    any(f"{parameter_name}=dynamic([" in call.args[0] for call in test.send_query.call_args_list)
                )

    def test_ip_prefix_filter_uses_distinct_network_prefixes(self):
        test = self.make_test([])

        def send_query(query):
            if "| count" in query:
                return response([[4]])
            if "query() | summarize count() by IpAddr" in query:
                rows = [["192.0.2.10", 2], ["198.51.100.3", 2]]
                return response(rows)
            return response(
                filtered_rows_for_query(
                    query,
                    "ipaddr_has_any_prefix",
                    [["192.0.2.10", 2], ["198.51.100.3", 2]],
                )
            )

        test.send_query.side_effect = lambda query: snapshot_response(query, send_query)
        test.dynamic_test(
            {"Name": "ipaddr_has_any_prefix", "Type": "dynamic", "Default": "dynamic([])"},
            "let query(ipaddr_has_any_prefix:dynamic=dynamic([])) { Message };\n",
            "IpAddr",
        )
        self.assertTrue(
            any("192.0.2." in call.args[0] or "198.51.100." in call.args[0]
                for call in test.send_query.call_args_list)
        )

    def test_unavailable_column_still_checks_empty_and_absent_filters(self):
        test = self.make_test([tagged_response(baseline=[[5]], actual=[[5]]), response([[0]])])
        test.unavailable_column_test(
            {"Name": "emaildirection_in", "Type": "dynamic", "Default": "dynamic([])"},
            "let query(emaildirection_in:dynamic=dynamic([])) { MailLog };\n",
        )
        self.assertIn("query(emaildirection_in=dynamic([]))", test.send_query.call_args_list[0].args[0])
        self.assertIn("!not_REAL_vAlUe", test.send_query.call_args_list[1].args[0])

    def validator_classes(self):
        legacy_path = os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "ASIM", "dev",
            "ASimTester", "filteringTest", "ASimFilteringTest.py"
        )
        with open(legacy_path, encoding="utf-8") as legacy_file:
            tree = ast.parse(legacy_file.read())
        # Load the legacy implementation without its CLI/authentication side effects.
        definitions = [node for node in tree.body
                       if isinstance(node, (ast.FunctionDef, ast.ClassDef))
                       or (isinstance(node, ast.Assign)
                           and any(isinstance(target, ast.Name)
                                   and target.id == "all_schemas_parameters"
                                   for target in node.targets))]
        namespace = dict(vars(validator))
        exec(compile(ast.Module(body=definitions, type_ignores=[]), legacy_path, "exec"), namespace)
        return (validator.FilteringTest, namespace["FilteringTest"])

    def test_dynamic_snapshot_uses_current_baseline_not_stale_discovery_counts(self):
        for test_class in self.validator_classes():
            for parameter, column, values in (
                ("targetfilepath_has_any", "TargetFilePath", ["/"]),
                ("emaildirection_in", "EmailDirection", ["Inbound"]),
                ("srcipaddr_has_any_prefix", "SrcIpAddr", ["192.0.2."]),
                ("ipaddr_has_any_prefix", "IpAddr", ["192.0.2."]),
            ):
                with self.subTest(validator=test_class, parameter=parameter):
                    test = test_class()
                    value = "/etc/a" if values == ["/"] else "Inbound" if column == "EmailDirection" else "192.0.2.1"

                    def send_query(query):
                        def evaluate(branch):
                            return response([] if "!not_REAL_vAlUe" in branch else [[value, 15]])
                        return snapshot_response(query, evaluate)

                    test.send_query = Mock(side_effect=send_query)
                    test.dynamic_tests_helper(
                        parameter, "", [[value, 14]], column, values, "regression"
                    )
                    self.assertEqual(test.send_query.call_count, 2)
                    comparison, absent = [call.args[0] for call in test.send_query.call_args_list]
                    self.assertEqual(comparison.count("let baseline = materialize(query());"), 1)
                    self.assertIn(f"query({parameter}=dynamic([", comparison)
                    self.assertIn("comparison_side='baseline'", comparison)
                    if test.filter_is_single_column(parameter):
                        self.assertIn("comparison_side='actual_expected'", comparison)
                    self.assertIn("!not_REAL_vAlUe", absent)

    def test_default_count_comparisons_share_one_snapshot(self):
        for test_class in self.validator_classes():
            for case in ("email-defaults", "pack", "unavailable", "recipient-empty"):
                for defect in (None, "changed", "missing-response"):
                    with self.subTest(validator=test_class, case=case, defect=defect):
                        test = test_class()

                        def send_query(query):
                            if defect == "missing-response":
                                return response([])
                            count = 99 if test.send_query.call_count == 1 else 90

                            def evaluate(branch):
                                if "!not_REAL_vAlUe" in branch:
                                    return response([[0]])
                                is_actual = bool(re.search(r"query\((?!\))", branch)) and "query(pack=false)" not in branch
                                return response([[count - (defect == "changed" and is_actual)]])
                            return snapshot_response(query, evaluate)

                        test.send_query = Mock(side_effect=send_query)
                        if case == "email-defaults":
                            run = lambda: test.email_event_default_test(
                                [{"Name": "eventresult", "Type": "string", "Default": "*"}], ""
                            )
                        elif case == "pack":
                            run = lambda: test.pack_test("")
                        elif case == "unavailable":
                            run = lambda: test.unavailable_column_test(
                                {"Name": "eventresult", "Type": "string", "Default": "*"}, ""
                            )
                        else:
                            run = lambda: test.email_recipient_test(
                                "emailrecipient_has_any", "", ("EmailToRecipients",), set()
                            )
                        if defect is None:
                            run()
                            self.assertEqual(test.send_query.call_count,
                                             2 if case in ("unavailable", "recipient-empty") else 1)
                            comparison = test.send_query.call_args_list[0].args[0]
                            self.assertIn("let baseline = materialize(", comparison)
                            self.assertIn("comparison_side='actual'", comparison)
                            self.assertIn("comparison_side='baseline'", comparison)
                        else:
                            with self.assertRaises(AssertionError):
                                run()

    def test_snapshot_comparison_provider_errors_are_not_hidden(self):
        for test_class in self.validator_classes():
            with self.subTest(validator=test_class):
                test = test_class()
                test.send_query = Mock(side_effect=RuntimeError("query provider failed"))
                with self.assertRaisesRegex(RuntimeError, "query provider failed"):
                    test.get_response_for_query_with_parameters(
                        "targetfilepath_has_any", "", "TargetFilePath", ["/"]
                    )
                self.assertEqual(test.send_query.call_count, 1)

    def test_dynamic_union_comparisons_share_one_snapshot(self):
        for test_class in self.validator_classes():
            for parameter in ("emailsubject_has_any", "hostname_has_any"):
                with self.subTest(validator=test_class, parameter=parameter):
                    test = test_class()

                    def send_query(query):
                        count = 15 + test.send_query.call_count

                        def evaluate(branch):
                            if "!not_REAL_vAlUe" in branch:
                                return response([])
                            rows = [["alpha", count], ["beta", count]]
                            return response(filtered_rows_for_query(branch, parameter, rows))
                        return snapshot_response(query, evaluate)

                    test.send_query = Mock(side_effect=send_query)
                    test.dynamic_tests_helper(
                        parameter, "", [["alpha", 14], ["beta", 14]], "Value",
                        ["alpha", "beta"], "regression",
                    )
                    self.assertEqual(test.send_query.call_count, 2)
                    comparison = test.send_query.call_args_list[0].args[0]
                    for literal in ("@'alpha'", "@'beta'", "@'alpha',@'beta'"):
                        self.assertIn(f"query({parameter}=dynamic([{literal}]))", comparison)
                    for side in ("first", "second", "actual", "baseline"):
                        self.assertIn(f"comparison_side='{side}'", comparison)

    def test_has_all_comparisons_use_their_own_snapshot_baselines(self):
        for test_class in self.validator_classes():
            with self.subTest(validator=test_class):
                test = test_class()

                def send_query(query):
                    count = 15 + test.send_query.call_count

                    def evaluate(branch):
                        return response([] if "!not_REAL_vAlUe" in branch else [["alpha-beta", count]])
                    return snapshot_response(query, evaluate)

                test.send_query = Mock(side_effect=send_query)
                test.has_all_test("value_has_all", "", [["alpha-beta", 14]], "Value")
                self.assertEqual(test.send_query.call_count, 3)
                for call in test.send_query.call_args_list[:2]:
                    self.assertIn("baseline | where Value has_all (dynamic([", call.args[0])
                    self.assertIn("query(value_has_all=dynamic([", call.args[0])
                    self.assertIn("comparison_side='baseline'", call.args[0])

    def test_dynamic_snapshot_preserves_native_and_baseline_failure_checks(self):
        for test_class in self.validator_classes():
            for defect in ("excessive", "missing", "ignored", "value", "duplicate", "outside-baseline"):
                with self.subTest(validator=test_class, defect=defect):
                    test = test_class()

                    def send_query(query):
                        def evaluate(branch):
                            if "query() | summarize" in branch:
                                return response([["/etc/a", 15], ["/var/b", 2]])
                            matches = [["/etc/a", 15]]
                            if "query(targetfilepath_has_any=" in branch:
                                if defect == "excessive":
                                    matches = [["/etc/a", 16]]
                                elif defect == "missing":
                                    matches = [["/etc/a", 14]]
                                elif defect == "ignored":
                                    matches.append(["/var/b", 2])
                                elif defect == "value":
                                    matches = [["/etc/other", 15]]
                                elif defect == "duplicate":
                                    matches *= 2
                            if defect == "outside-baseline":
                                matches = [["/etc/a", 16]]
                            return response(matches)
                        return snapshot_response(query, evaluate)

                    test.send_query = Mock(side_effect=send_query)
                    with self.assertRaises(AssertionError):
                        test.dynamic_tests_helper(
                            "targetfilepath_has_any", "", [["/etc/a", 14]], "TargetFilePath",
                            ["etc"], "regression",
                        )
                    self.assertEqual(test.send_query.call_count, 1)

    def test_scalar_default_and_positive_comparisons_each_share_one_snapshot(self):
        for test_class in self.validator_classes():
            for defect in (None, "default", "positive", "missing-baseline"):
                with self.subTest(validator=test_class, defect=defect):
                    test = test_class()

                    def send_query(query):
                        count = 14 + test.send_query.call_count

                        def evaluate(branch):
                            if "!not_REAL_vAlUe" in branch:
                                return response([])
                            if defect == "missing-baseline" and "query() | summarize" in branch:
                                return response([])
                            is_defective = (
                                defect == "default" and "query(eventresult='*')" in branch
                                or defect == "positive" and "query(eventresult='Success')" in branch
                            )
                            return response([["Success", count - bool(is_defective)]])
                        # Discovery remains populated even when a later baseline is empty.
                        if "\nunion " not in query and "!not_REAL_vAlUe" not in query:
                            return response([["Success", 14]])
                        return snapshot_response(query, evaluate)

                    test.send_query = Mock(side_effect=send_query)
                    args = ({"Name": "eventresult", "Type": "string", "Default": "*"}, "", "EventResult")
                    if defect is None:
                        test.scalar_test(*args)
                        self.assertEqual(test.send_query.call_count, 4)
                        default_query, positive_query = [
                            call.args[0] for call in test.send_query.call_args_list[1:3]
                        ]
                        self.assertIn("query(eventresult='*')", default_query)
                        self.assertIn("comparison_side='baseline'", default_query)
                        self.assertIn("query(eventresult='Success')", positive_query)
                        self.assertIn("baseline | where EventResult == 'Success'", positive_query)
                    else:
                        with self.assertRaises(AssertionError):
                            test.scalar_test(*args)

    def test_dynamic_empty_default_comparison_shares_one_snapshot(self):
        for test_class in self.validator_classes():
            for changed in (False, True):
                with self.subTest(validator=test_class, changed=changed):
                    test = test_class()
                    test.dynamic_common_tests = Mock()

                    def send_query(query):
                        if "\nunion " not in query:
                            return response([["Inbound", 14]])

                        def evaluate(branch):
                            count = 99 - (changed and "query(emaildirection_in=" in branch)
                            return response([[count]])
                        return snapshot_response(query, evaluate)

                    test.send_query = Mock(side_effect=send_query)
                    args = ({"Name": "emaildirection_in", "Type": "dynamic",
                             "Default": "dynamic([])"}, "", "EmailDirection")
                    if changed:
                        with self.assertRaisesRegex(AssertionError, "Empty array"):
                            test.dynamic_test(*args)
                    else:
                        test.dynamic_test(*args)
                        self.assertEqual(test.send_query.call_count, 2)
                        comparison = test.send_query.call_args_list[1].args[0]
                        self.assertIn("comparison_side='baseline'", comparison)
                        self.assertIn("query(emaildirection_in=dynamic([]))", comparison)

    def test_recipient_positive_multisets_share_one_snapshot(self):
        for test_class in self.validator_classes():
            with self.subTest(validator=test_class):
                test = test_class()

                def send_query(query):
                    request = test.send_query.call_count

                    def evaluate(branch):
                        if "mv-expand" in branch:
                            return response([["alice@example.com"]])
                        if "pack_all()" in branch:
                            return response([[json.dumps({"id": request, "recipient": "alice@example.com"})]])
                        return response([[0 if "!not_REAL_vAlUe" in branch else 1]])
                    return snapshot_response(query, evaluate)

                test.send_query = Mock(side_effect=send_query)
                test.email_recipient_test(
                    "emailrecipient_has_any", "", ("EmailToRecipients",), {"EmailToRecipients"}
                )
                self.assertEqual(test.send_query.call_count, 4)
                comparisons = [call.args[0] for call in test.send_query.call_args_list
                               if "pack_all()" in call.args[0]]
                self.assertEqual(len(comparisons), 1)
                self.assertIn("baseline | where array_concat(", comparisons[0])
                self.assertIn("query(emailrecipient_has_any=dynamic([@'alice@example.com']))", comparisons[0])
                self.assertIn("comparison_side='expected'", comparisons[0])
                self.assertIn("comparison_side='actual'", comparisons[0])

    def test_recipient_filters_cover_each_array_and_reject_ignored_cc_bcc(self):
        columns = ("EmailToRecipients", "EmailCCRecipients", "EmailBCCRecipients")
        addresses = ("alice@alpha.test", "bob@beta.test", "carol@gamma.test")
        # The first row overlaps To/CC; the duplicate verifies multiset comparison.
        rows = [
            {"id": 1, "recipients": [addresses[0], addresses[1]]},
            {"id": 2, "recipients": [addresses[1]]},
            {"id": 3, "recipients": [addresses[2]]},
            {"id": 3, "recipients": [addresses[2]]},
        ]
        for test_class in self.validator_classes():
            for defect in (None, "cc", "bcc", "union", "duplicates"):
                with self.subTest(validator=test_class, defect=defect):
                    test = test_class()

                    def send_query(query):
                        for column, address in zip(columns, addresses):
                            if f"mv-expand recipient={column} " in query:
                                return response([[address]])
                        if "pack_all()" in query:
                            values = re.findall(r"@'([^']*)'", query)
                            filtered = "query(emailrecipient_has_any=" in query
                            if filtered and defect in ("cc", "bcc"):
                                ignored = addresses[1 if defect == "cc" else 2]
                                values = [value for value in values if value != ignored]
                            if filtered and defect == "union" and len(values) > 1:
                                values = values[:1]
                            matches = [row for row in rows if set(values) & set(row["recipients"])]
                            if filtered and defect == "duplicates" and addresses[2] in values:
                                matches = matches[:-1]
                            # Property ordering must not change row identity.
                            return response([[json.dumps(row, sort_keys="query() | where" in query)]
                                             for row in matches])
                        return response([[0 if "!not_REAL_vAlUe" in query else len(rows)]])

                    test.send_query = Mock(side_effect=lambda query: snapshot_response(query, send_query))
                    args = ("emailrecipient_has_any", "let query=() { Logs };\n", columns, set(columns))
                    if defect is None:
                        test.email_recipient_test(*args)
                        queries = "\n".join(call.args[0] for call in test.send_query.call_args_list)
                        for column in columns:
                            self.assertIn(f"mv-expand recipient={column}", queries)
                    else:
                        with self.assertRaisesRegex(AssertionError, "expected union"):
                            test.email_recipient_test(*args)

    def test_email_event_source_disabled_reaches_control_validation(self):
        for test_class in self.validator_classes():
            with self.subTest(validator=test_class):
                test = test_class()
                parser_path = os.path.join(os.path.dirname(__file__), "..", "..", "..",
                                           "Parsers", "ASimEmailEvent", "Parsers", "imEmailEvent.yaml")
                test.parser_file_path = parser_path
                test.check_required_fields = Mock()
                test.check_data_in_workspace = Mock()
                test.get_columns_of_parser_answer = Mock(return_value=set())
                test.email_event_default_test = Mock()
                test.legacy_eventtype_compatibility_test = Mock()
                test.send_query = Mock(side_effect=[response([[0]]), response([[5]])])
                parser = {
                    "Normalization": {"Schema": "EmailEvent"},
                    "ParserParams": [{"Name": "disabled", "Type": "bool", "Default": False}],
                }
                with patch.dict(test.tests_main_func.__globals__, {
                    "parser_file_path": parser_path,
                    "get_parser": Mock(return_value=parser),
                    "create_query_definition_string": Mock(return_value="let query=() { Logs };\n"),
                }):
                    test.tests_main_func()
                self.assertIn("query(disabled=true)", test.send_query.call_args_list[0].args[0])
                self.assertIn("query(disabled=false)", test.send_query.call_args_list[1].args[0])

    def test_recipient_filter_without_available_columns_checks_default_and_absent(self):
        for test_class in self.validator_classes():
            with self.subTest(validator=test_class):
                test = test_class()
                test.send_query = Mock(side_effect=[
                    tagged_response(baseline=[[3]], actual=[[3]]), response([[0]])
                ])
                test.email_recipient_test(
                    "emailrecipient_has_any", "let query=() { Logs };\n",
                    ("EmailToRecipients", "EmailCCRecipients", "EmailBCCRecipients"), set()
                )
                self.assertEqual(test.send_query.call_count, 2)
                self.assertIn("dynamic([])", test.send_query.call_args_list[0].args[0])
                self.assertIn("!not_REAL_vAlUe", test.send_query.call_args_list[1].args[0])

    def test_recipient_contract_receives_parser_metadata(self):
        for test_class in self.validator_classes():
            with self.subTest(validator=test_class):
                test = test_class()
                parser_path = os.path.join(
                    os.path.dirname(__file__), "..", "..", "..", "Parsers",
                    "ASimEmailEvent", "Parsers", "vimEmailEventProofpointTAPBlocked.yaml"
                )
                test.parser_file_path = parser_path
                test.check_required_fields = Mock()
                test.check_data_in_workspace = Mock()
                test.get_columns_of_parser_answer = Mock(return_value={"Dst"})
                test.email_event_default_test = Mock()
                test.legacy_eventtype_compatibility_test = Mock()
                test.email_recipient_test = Mock()
                parser = {
                    "ParserName": "vimEmailEventProofpointTAPBlocked",
                    "Normalization": {"Schema": "EmailEvent"},
                    "ParserParams": [{"Name": "emailrecipient_has_any", "Type": "dynamic",
                                      "Default": "dynamic([])"}],
                }
                with patch.dict(test.tests_main_func.__globals__, {
                    "parser_file_path": parser_path,
                    "get_parser": Mock(return_value=parser),
                    "create_query_definition_string": Mock(return_value="let query=() { Logs };\n"),
                }):
                    test.tests_main_func()
                self.assertEqual(
                    test.email_recipient_test.call_args.args[-1], parser["ParserName"]
                )

    def test_proofpoint_recipient_contract_checks_native_envelope_union_multisets(self):
        columns = EXPECTED_EMAIL_EVENT_PARAMETERS["emailrecipient_has_any"]
        header, cc, envelope, other = (
            "header@example.com", "cc@example.com",
            "envelope@example.com", "other@example.com",
        )
        # Faithful normalized output: singleton envelope is scalar; multiple are JSON.
        rows = [
            {"id": 1, "EmailToRecipients": [header], "EmailCCRecipients": [], "Dst": ""},
            {"id": 2, "EmailToRecipients": [], "EmailCCRecipients": [cc], "Dst": ""},
            {"id": 3, "EmailToRecipients": [], "EmailCCRecipients": [], "Dst": envelope},
            {"id": 3, "EmailToRecipients": [], "EmailCCRecipients": [], "Dst": envelope},
            {"id": 4, "EmailToRecipients": [header], "EmailCCRecipients": [],
             "Dst": json.dumps([envelope, other])},
            {"id": 5, "EmailToRecipients": [], "EmailCCRecipients": [], "Dst": ""},
            {"id": 6, "EmailToRecipients": None, "EmailCCRecipients": None, "Dst": ""},
            {"id": 7, "EmailToRecipients": [], "EmailCCRecipients": [], "Dst": header},
        ]
        # Canned native-query matches, not a Python substring approximation of has_any.
        header_matches = {header: {0, 4}, cc: {1}, envelope: set(), other: set()}
        envelope_matches = {header: {7}, cc: set(), envelope: {2, 3, 4}, other: {4}}
        envelope_expression = (
            'case(isempty(Dst), dynamic([]), gettype(parse_json(Dst)) == "array", '
            'parse_json(Dst), pack_array(Dst))'
        )
        for test_class in self.validator_classes():
            for parser_name in (
                "vimEmailEventProofpointTAPBlocked", "vimEmailEventProofpointTAPDelivered",
                "vimEmailEventProofpointTAPClicksBlocked", "vimEmailEventProofpointPODMessage",
                "vimEmailEventOther", None,
            ):
                uses_envelope = parser_name in (
                    "vimEmailEventProofpointTAPBlocked", "vimEmailEventProofpointTAPDelivered"
                )
                defects = (
                    (None, "ignore-envelope", "ignore-header", "union", "drop-duplicate",
                     "duplicate-overlap", "extra-row", "empty-filter", "absent-filter")
                    if uses_envelope else (None, "trust-unrelated-dst")
                )
                for defect in defects:
                    with self.subTest(validator=test_class, parser=parser_name, defect=defect):
                        test = test_class()

                        def send_query(query):
                            if "| mv-expand recipient=" in query:
                                if "recipient=EmailToRecipients " in query:
                                    return response([[header]])
                                if "recipient=EmailCCRecipients " in query:
                                    return response([[cc]])
                                self.assertIn(f"recipient={envelope_expression} ", query)
                                return response([[envelope], [other]])
                            if "pack_all()" in query:
                                actual = "query(emailrecipient_has_any=" in query
                                if not actual:
                                    self.assertIn(" has_any (dynamic([", query)
                                    self.assertNotIn(" contains ", query)
                                    self.assertEqual(envelope_expression in query, uses_envelope)
                                values = re.findall(r"@'([^']*)'", query)
                                if actual and defect == "union" and len(values) > 1:
                                    values = values[:1]
                                matched = set()
                                for value in values:
                                    if not (actual and defect == "ignore-header"):
                                        matched |= header_matches[value]
                                    if ((uses_envelope and not (actual and defect == "ignore-envelope"))
                                            or (actual and defect == "trust-unrelated-dst")):
                                        matched |= envelope_matches[value]
                                matches = [rows[index] for index in sorted(matched)]
                                if actual and defect == "drop-duplicate" and 3 in matched:
                                    matches.remove(rows[3])
                                if actual and defect == "duplicate-overlap" and 4 in matched:
                                    matches.append(rows[4])
                                if actual and defect == "extra-row":
                                    matches.append(rows[5])
                                return response([[json.dumps(row, sort_keys=not actual)]
                                                 for row in reversed(matches)])
                            if "!not_REAL_vAlUe" in query:
                                return response([[1 if defect == "absent-filter" else 0]])
                            if "query(emailrecipient_has_any=dynamic([]))" in query:
                                return response([[len(rows) - (defect == "empty-filter")]])
                            return response([[len(rows)]])

                        test.send_query = Mock(side_effect=lambda query: snapshot_response(query, send_query))
                        args = ("emailrecipient_has_any", "let query=() { Logs };\n",
                                columns, {"EmailToRecipients", "EmailCCRecipients", "Dst"},
                                parser_name)
                        with patch.dict(test.email_recipient_test.__globals__,
                                        {"print_and_flush": Mock(), "print": Mock()}):
                            if defect is None:
                                test.email_recipient_test(*args)
                            else:
                                with self.assertRaises(AssertionError):
                                    test.email_recipient_test(*args)
                        if defect is None:
                            queries = "\n".join(call.args[0] for call in test.send_query.call_args_list)
                            self.assertEqual(f"recipient={envelope_expression}" in queries, uses_envelope)
                            self.assertIn("dynamic([])", queries)
                            self.assertIn("!not_REAL_vAlUe", queries)

    def test_proofpoint_missing_or_empty_recipients_report_partial_coverage(self):
        for test_class in self.validator_classes():
            for available in (set(), {"EmailToRecipients"}, {"Dst"}, {"EmailToRecipients", "Dst"}):
                with self.subTest(validator=test_class, columns=available):
                    test = test_class()
                    # Empty/null header arrays and empty Dst yield no positive candidates.
                    def send_query(query):
                        if "| mv-expand" in query:
                            return response([])
                        return response([[0 if "!not_REAL_vAlUe" in query else 3]])

                    test.send_query = Mock(side_effect=lambda query: snapshot_response(query, send_query))
                    report = Mock()
                    with patch.dict(test.email_recipient_test.__globals__,
                                    {"print_and_flush": report, "print": report}):
                        test.email_recipient_test(
                            "emailrecipient_has_any", "let query=() { Logs };\n",
                            EXPECTED_EMAIL_EVENT_PARAMETERS["emailrecipient_has_any"],
                            available, "vimEmailEventProofpointTAPBlocked",
                        )
                    self.assertTrue(any("Dst" in str(call) and "partial" in str(call)
                                        for call in report.call_args_list))
                    queries = "\n".join(call.args[0] for call in test.send_query.call_args_list)
                    self.assertIn("query(emailrecipient_has_any=dynamic([]))", queries)
                    self.assertIn("!not_REAL_vAlUe", queries)

    def test_prefix_results_use_native_kql_for_embedded_ipv4_tokens(self):
        for test_class in self.validator_classes():
            with self.subTest(validator=test_class):
                test = test_class()
                rows = [["198.51.100.2;192.0.2.1", 2]]
                test.send_query = Mock(return_value=tagged_response(baseline=rows, actual=rows, actual_expected=rows))
                result, _ = test.get_response_for_query_with_parameters(
                    "response_has_any_prefix", "", "DnsResponseName", ["192.0.2."]
                )
                test.dynamic_response_matches_filter("response_has_any_prefix", result["actual"], ["192.0.2."])
                self.assertIn("has_any_ipv4_prefix(tostring(DnsResponseName)",
                              test.send_query.call_args_list[0].args[0])
                test.send_query = Mock(return_value=tagged_response(baseline=rows, actual=rows, actual_expected=[]))
                with self.assertRaisesRegex(AssertionError, "KQL IPv4-prefix"):
                    test.get_response_for_query_with_parameters(
                        "response_has_any_prefix", "", "DnsResponseName", ["203.0.113."]
                    )

    def test_prefix_results_compare_sdk_row_values_without_ordering(self):
        cases = [
            ("identical", [["198.51.100.10", 2]], [["198.51.100.10", 2]]),
            ("reordered",
             [["198.51.100.10", 2], ["198.51.100.20", 1]],
             [["198.51.100.20", 1], ["198.51.100.10", 2]]),
            ("empty", [], []),
            ("duplicates",
             [["198.51.100.10", 2], ["198.51.100.10", 2]],
             [["198.51.100.10", 2], ["198.51.100.10", 2]]),
        ]
        for test_class in self.validator_classes():
            for name, actual, expected in cases:
                with self.subTest(validator=test_class, case=name):
                    test = test_class()
                    test.send_query = Mock(return_value=tagged_response(
                        baseline=expected, actual=actual, actual_expected=expected,
                    ))
                    test.get_response_for_query_with_parameters(
                        "srcipaddr_has_any_prefix", "", "SrcIpAddr", ["198.51.100."]
                    )
                    self.assertEqual(test.send_query.call_count, 1)

    def test_prefix_results_reject_sdk_row_value_and_multiplicity_differences(self):
        cases = [
            ("address", [["198.51.100.10", 2]], [["198.51.100.20", 2]]),
            ("count", [["198.51.100.10", 2]], [["198.51.100.10", 3]]),
            ("missing", [], [["198.51.100.10", 2]]),
            ("extra", [["198.51.100.10", 2]], []),
            ("duplicate missing",
             [["198.51.100.10", 2]],
             [["198.51.100.10", 2], ["198.51.100.10", 2]]),
            ("duplicate extra",
             [["198.51.100.10", 2], ["198.51.100.10", 2]],
             [["198.51.100.10", 2]]),
        ]
        for test_class in self.validator_classes():
            for name, actual, expected in cases:
                with self.subTest(validator=test_class, case=name):
                    test = test_class()
                    test.send_query = Mock(return_value=tagged_response(
                        baseline=expected, actual=actual, actual_expected=expected,
                    ))
                    with self.assertRaisesRegex(AssertionError, "KQL IPv4-prefix"):
                        test.get_response_for_query_with_parameters(
                            "srcipaddr_has_any_prefix", "", "SrcIpAddr", ["198.51.100."]
                        )

    def test_multifield_aliases_do_not_reject_destination_only_matches(self):
        for test_class in self.validator_classes():
            with self.subTest(validator=test_class):
                test = test_class()
                test.send_query = Mock(return_value=tagged_response(
                    baseline=[["198.51.100.2", 1]], actual=[["198.51.100.2", 1]],
                ))
                result, _ = test.get_response_for_query_with_parameters(
                    "ipaddr_has_any_prefix", "", "IpAddr", ["192.0.2."]
                )
                test.dynamic_response_matches_filter("ipaddr_has_any_prefix", result["actual"], ["192.0.2."])
                self.assertEqual(test.send_query.call_count, 1)
                for parameter in ("hostname_has_any", "username_has_any", "hashes_has_any"):
                    test.dynamic_response_matches_filter(parameter, result["actual"], ["destination"])
                with self.assertRaisesRegex(AssertionError, "unrelated"):
                    test.dynamic_response_matches_filter(
                        "emailsubject_has_any", [["unrelated", 1]], ["invoice"]
                    )

    def test_prefix_candidates_are_individual_ipv4_values_not_response_lists(self):
        rows = [
            ["", 1], [None, 1], ["2001:db8::1;cname.example.test", 1],
            ["999.51.100.1,198.51.100.2;192.0.2.1,cname.test", 2],
            ["198.51.100.3", 1],
        ]
        for test_class in self.validator_classes():
            with self.subTest(validator=test_class):
                test = test_class()
                test.dynamic_tests_helper = Mock()
                test.has_any_prefix_test("response_has_any_prefix", "", rows, "DnsResponseName")
                groups = [call.args[4] for call in test.dynamic_tests_helper.call_args_list]
                self.assertEqual(groups, [
                    ["198.51.100.2", "192.0.2.1"],
                    ["198.51.100.", "192.0.2."],
                ])

    def test_commandline_ip_prefix_dispatch_uses_ipv4_candidates(self):
        for test_class in self.validator_classes():
            for value, expected in (
                ("curl https://198.51.100.2/path", ["198.51.100.2"]),
                ("curl https://[2001:db8::1]/path", []),
            ):
                with self.subTest(validator=test_class, value=value):
                    test = test_class()
                    test.send_query = Mock(return_value=response([[value, 104]]))
                    test.dynamic_tests_helper = Mock()
                    test.dynamic_test(
                        {"Name": "commandline_has_any_ip_prefix", "Type": "dynamic",
                         "Default": "dynamic(null)"},
                        "", "CommandLine",
                    )
                    self.assertEqual(test.dynamic_tests_helper.call_args_list[0].args[4], expected)
                    self.assertEqual(test.dynamic_tests_helper.call_args_list[1].args[4],
                                     ["198.51.100."] if expected else [])

    def test_dynamic_selectivity_uses_native_matches_not_input_count(self):
        cases = [
            ("srcipaddr_has_any_prefix", "SrcIpAddr",
             [["198.51.100.1", 3], ["198.51.100.2", 2], ["192.0.2.1", 3]],
             ["198.51.100.", "192.0.2."]),
            ("targetfilepath_has_any", "TargetFilePath",
             [["/etc/a", 4], ["/etc/b", 3], ["/var/c", 1]], ["/"]),
        ]
        for test_class in self.validator_classes():
            for parameter, column, rows, values in cases:
                for defect in (None, "dropped-count", "ignored"):
                    with self.subTest(validator=test_class, parameter=parameter, defect=defect):
                        test = test_class()

                        def send_query(query):
                            selected = re.findall(r"@?'([^']*)'", query)
                            if "!not_REAL_vAlUe" in query:
                                return response([])
                            if "query() | summarize" in query:
                                return response(rows)
                            matches = [list(row) for row in rows if any(
                                row[0].startswith(value) if parameter.endswith("_prefix")
                                else value in row[0] for value in selected
                            )]
                            if f"query({parameter}=" in query:
                                if defect == "dropped-count" and matches:
                                    matches[0][1] -= 1
                                elif defect == "ignored":
                                    matches = rows
                            return response(matches)

                        test.send_query = Mock(side_effect=lambda query: snapshot_response(query, send_query))
                        args = (parameter, "", rows, column, values, "regression")
                        if defect is None or (defect == "ignored" and values == ["/"]):
                            test.dynamic_tests_helper(*args)
                        else:
                            with self.assertRaises(AssertionError):
                                test.dynamic_tests_helper(*args)

    def test_multifield_reduction_can_retain_every_alias_and_empty_source(self):
        baseline = [["198.51.100.1", 4], ["192.0.2.1", 3], ["", 2]]
        first = [["198.51.100.1", 2], ["192.0.2.1", 1], ["", 1]]
        second = [["192.0.2.1", 1]]
        for test_class in self.validator_classes():
            for defect in (None, "lost", "extra"):
                with self.subTest(validator=test_class, defect=defect):
                    combined = [list(row) for row in first]
                    if defect == "lost":
                        combined[0][1] = 1
                    elif defect == "extra":
                        combined[2][1] = 2
                    test = test_class()
                    test.send_query = Mock(side_effect=[
                        tagged_response(baseline=baseline, first=first, second=second,
                                        actual=combined), response([]),
                    ])
                    report = Mock()
                    with patch.dict(test.dynamic_tests_helper.__globals__,
                                    {"print_and_flush": report, "print": report}):
                        args = ("ipaddr_has_any_prefix", "", baseline, "IpAddr",
                                ["198.51.100.", "192.0.2."], "regression")
                        if defect is None:
                            test.dynamic_tests_helper(*args)
                        else:
                            with self.assertRaisesRegex(AssertionError, "Union"):
                                test.dynamic_tests_helper(*args)
                    self.assertTrue(any("partial" in str(call) for call in report.call_args_list))
                    self.assertFalse(any("all baseline" in str(call) for call in report.call_args_list))

    def test_dns_and_commandline_ipv4_controls_run_without_malformed_positive_arguments(self):
        cases = [
            ("response_has_any_prefix", "DnsResponseName", [
                ["198.51.100.2;192.0.2.1,cname.test", 2],
                ["cname.test,198.51.100.3", 3],
                ["2001:db8::1", 1],
            ], [["198.51.100.2", "192.0.2.1"], ["198.51.100.3"], []]),
            ("commandline_has_any_ip_prefix", "CommandLine", [
                ["curl https://198.51.100.2/path", 104],
                ["ping 192.0.2.1", 2],
                ["echo no-address", 1],
            ], [["198.51.100.2"], ["192.0.2.1"], []]),
            ("response_has_any_prefix", "DnsResponseName",
             [["2001:db8::1;cname.test", 2]], [[]]),
        ]
        for test_class in self.validator_classes():
            for parameter, column, rows, addresses in cases:
                with self.subTest(validator=test_class, parameter=parameter, rows=rows):
                    test = test_class()

                    def send_query(query):
                        if "!not_REAL_vAlUe" in query:
                            return response([])
                        if "| count" in query:
                            return response([[sum(row[1] for row in rows)]])
                        if f"query() | summarize count() by {column}" in query:
                            return response(rows)
                        values = re.findall(r"@'([^']*)'", query)
                        for value in values:
                            self.assertRegex(value, r"^(?:[0-9]{1,3}\.){3}[0-9]{0,3}$")
                        if "| where" in query:
                            self.assertIn(f"has_any_ipv4_prefix(tostring({column})", query)
                        return response([row for row, tokens in zip(rows, addresses)
                                         if any(ip.startswith(value) for ip in tokens for value in values)])

                    test.send_query = Mock(side_effect=lambda query: snapshot_response(query, send_query))
                    report = Mock()
                    with patch.dict(test.dynamic_test.__globals__,
                                    {"print_and_flush": report, "print": report}):
                        test.dynamic_test(
                            {"Name": parameter, "Type": "dynamic", "Default": "dynamic([])"},
                            "", column,
                        )
                    queries = [call.args[0] for call in test.send_query.call_args_list]
                    self.assertTrue(any(f"query({parameter}=dynamic([]))" in query for query in queries))
                    self.assertTrue(any("!not_REAL_vAlUe" in query for query in queries))
                    if not any(addresses):
                        self.assertTrue(any("no values" in str(call) and "partial" in str(call)
                                            for call in report.call_args_list))

    def test_scalar_ipv4_and_process_terms_compare_all_matching_groups(self):
        cases = [
            ("response_has_ipv4", "DnsResponseName", "198.51.100.2",
             [["", 1], ["2001:db8::1", 1],
              ["198.51.100.2;192.0.2.1", 3], ["cname.test,198.51.100.2", 2]]),
            ("targetusername_has", "TargetUsername", "alice",
             [["", 1], ["alice@alpha.test", 3], ["CONTOSO\\alice", 2],
              ["malice@alpha.test", 1]]),
            ("actorusername_has", "ActorUsername", "alice",
             [["", 1], ["alice@alpha.test", 3], ["CONTOSO\\alice", 2],
              ["malice@alpha.test", 1]]),
            ("responsecodename", "DnsResponseCodeName", "NOERROR",
             [["", 1], ["NOERROR", 3], ["NXDOMAIN", 2]]),
        ]
        for test_class in self.validator_classes():
            for parameter, column, value, rows in cases:
                for defect in (None, "dropped", "overmatched"):
                    with self.subTest(validator=test_class, parameter=parameter, defect=defect):
                        test = test_class()
                        matches = (rows[2:] if parameter == "response_has_ipv4" else
                                   rows[1:3] if parameter.endswith("_has") else rows[1:2])

                        def send_query(query):
                            if "!not_REAL_vAlUe" in query:
                                return response([])
                            if f"query({parameter}='*')" in query or "query() | summarize" in query:
                                return response(rows)
                            if "| where" in query:
                                predicate = (f"has_ipv4(tostring({column}), '{value}')"
                                             if parameter == "response_has_ipv4"
                                             else f"{column} has '{value}'" if parameter.endswith("_has")
                                             else f"{column} == '{value}'")
                                self.assertIn(predicate, query)
                                return response(matches)
                            self.assertIn(f"query({parameter}='{value}')", query)
                            return response(matches if defect is None else
                                            matches[:-1] if defect == "dropped" else rows)

                        test.send_query = Mock(side_effect=lambda query: snapshot_response(query, send_query))
                        args = ({"Name": parameter, "Type": "string", "Default": "*"}, "", column)
                        if defect is None:
                            test.scalar_test(*args)
                        else:
                            with self.assertRaises(AssertionError):
                                test.scalar_test(*args)

    def test_missing_scalar_positive_values_keep_default_and_absent_checks(self):
        for test_class in self.validator_classes():
            for parameter, rows in (
                ("response_has_ipv4", [["2001:db8::1;cname.test", 2]]),
                ("responsecodename", [["", 2], [None, 1]]),
                ("srcipaddr", [["", 2]]),
            ):
                with self.subTest(validator=test_class, parameter=parameter):
                    test = test_class()
                    test.send_query = Mock(side_effect=[
                        response(rows), tagged_response(baseline=rows, actual=rows), response([]),
                    ])
                    report = Mock()
                    with patch.dict(test.scalar_test.__globals__,
                                    {"print": report, "print_and_flush": report}):
                        test.scalar_test(
                            {"Name": parameter, "Type": "string", "Default": "*"},
                            "", "Value",
                        )
                    self.assertEqual(test.send_query.call_count, 3)
                    self.assertIn(f"query({parameter}='*')", test.send_query.call_args_list[1].args[0])
                    self.assertIn("!not_REAL_vAlUe", test.send_query.call_args_list[2].args[0])
                    self.assertTrue(any("positive" in str(call) and "partial" in str(call)
                                        for call in report.call_args_list))

    def test_process_creation_and_termination_use_canonical_username_parameters(self):
        for test_class in self.validator_classes():
            mapping = test_class.tests_main_func.__globals__["all_schemas_parameters"]["ProcessEvent"]
            for parameter, column in (
                ("targetusername_has", "TargetUsername"),
                ("actorusername_has", "ActorUsername"),
            ):
                with self.subTest(validator=test_class, parameter=parameter):
                    test = test_class()
                    test.scalar_test = Mock()
                    test.send_param_to_test(
                        {"Name": parameter, "Type": "string", "Default": "*"}, "",
                        {"EventType", column}, mapping[parameter],
                    )
                    self.assertEqual(test.scalar_test.call_args.args[2], column)


if __name__ == "__main__":
    unittest.main()
