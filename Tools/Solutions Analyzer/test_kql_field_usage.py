import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import generate_connector_docs as docs
import generate_interactive_docs as html_docs
import map_solutions_connectors_tables as mapper
from kql_field_usage import analyze_fields, read_artifacts, write_fields


class FieldUsageTests(unittest.TestCase):
    def test_single_query_survives_cleanup_and_repeated_cache_hits(self):
        root = Path(__file__).resolve().parents[2]
        cases = [
            (root / "Solutions" / "ContrastADR" / "Analytic Rules" / "Contrast_ADR_Confirmed_EDR.yaml",
             "ContrastADR", "contrastadrattackevents_cl", "host_hostname"),
            (root / "Detections" / "Anomalies" / "SignInAnomaly.yaml",
             "", "signinlogs", "NetworkLocationDetails"),
        ]
        with patch.object(mapper, "_file_analysis_cache", {}):
            for path, owner, table, expected in cases:
                for mode in ("cold", "warm", "repeat", "damaged"):
                    with self.subTest(path=path.name, mode=mode):
                        if mode == "damaged":
                            mapper.get_cached_analysis(path, "standalone").pop("content_query")
                        item = mapper.extract_content_item_from_yaml(path, "analytic_rule", owner, owner)
                        queries = mapper._retain_content_queries(item)
                        item["_field_tables"] = mapper.extract_tables_from_content_query(
                            queries[0], set(), {}
                        )
                        item.pop("content_query")
                        mapper.analyze_artifact_fields([], [item], [])
                        self.assertIn(expected, item["_table_fields"][table])
                        cached = mapper.get_cached_analysis(path, "standalone")
                        self.assertEqual(cached["content_query"], queries[0])

    def test_join_scopes_and_query_boundaries(self):
        queries = [
            """
            let threshold = 2;
            let events = materialize(A_CL | where Amount > threshold
                | extend User=tostring(Payload.user), Key=tolower(Id));
            events | join kind=inner (B_CL | where Enabled | project Ref, Label=Name)
                on $left.Key == $right.Ref
            | summarize total=sum(Amount) by User, Label
            | where total > threshold
            """,
            """B_CL | project threshold, ['display name'], Payload['key']""",
            """A_CL | where Id == 'not // a | column' /* | project Ignore */ | project Another, Id""",
        ]
        self.assertEqual(analyze_fields(queries, ["A_CL", "B_CL"], {}), {
            "a_cl": ["Amount", "Another", "Id", "Payload"],
            "b_cl": ["display name", "Enabled", "Name", "Payload", "Ref", "threshold"],
        })

    def test_shared_join_key_and_union_columns(self):
        schemas = {"a": {"Id", "LeftOnly", "Shared"}, "b": {"Id", "RightOnly", "Shared"}}
        self.assertEqual(analyze_fields(
            ["A | join (B) on Id | project Shared, LeftOnly, RightOnly, Unknown"],
            schemas, schemas,
        ), {"a": ["Id", "LeftOnly"], "b": ["Id", "RightOnly"]})
        self.assertEqual(analyze_fields(
            ["union withsource=Source (A | where LeftOnly), (B | where RightOnly)"
             " | summarize count() by Shared, Source, Unknown"], schemas, schemas,
        ), {"a": ["LeftOnly", "Shared"], "b": ["RightOnly", "Shared"]})

    def test_local_functions_parse_and_optional_fields(self):
        query = """
        let read = (T:(*), disabled:bool=false) {
            T | where not(disabled)
            | parse Message with 'start=' parsed:string ';' *
            | extend detail = column_ifexists('Extra', parsed)
            | project-away *_s, Prefix*
            | summarize arg_max(TimeGenerated, *) by Id
            | project detail, Other=columnifexists("Other_s", ""), parsed
        };
        union read(A_CL), read(B_CL)
        """
        fields = ["Extra", "Id", "Message", "Other_s", "TimeGenerated"]
        self.assertEqual(analyze_fields([query], ["A_CL", "B_CL"], {}),
                         {"a_cl": fields, "b_cl": fields})

    def test_late_parser_expansion_and_parameters(self):
        parser = dict(parser_name="Saved", tables="Raw_CL", _field_params=["lookback"],
                      _field_queries=["Raw_CL | where TimeGenerated > ago(lookback) | project User=User_s"])
        item = dict(_field_tables=["Saved"], _content_queries=["Saved | where User != ''"])
        mapper.analyze_artifact_fields([parser, parser.copy()], [item], [], {"Saved": {"Raw_CL"}})
        self.assertEqual(item["_table_fields"], {"raw_cl": ["TimeGenerated", "User_s"]})

    def test_logic_app_expressions_are_not_fields(self):
        query = """SecurityAlert
        | where Entities has '@{items('For_each_-_Hosts')?['HostName']}'
        | where @{body('Parameters')?['type']}_s == "value"
        | summarize Count=count() by AlertName"""
        self.assertEqual(analyze_fields([query], ["SecurityAlert"], {}),
                         {"securityalert": ["AlertName", "Entities"]})

    def test_generated_columns_are_not_physical_reads(self):
        query = """
        let labels = union isfuzzy=true (datatable(Id:string, Severity:string)[]), (_GetWatchlist("x"));
        A | summarize count(), arg_max(TimeGenerated, *) by Id
        | where count_ > 1
        | join (A | project Id) on $left.Id == $right.Id
        | project-away Id1
        | lookup (labels) on Id
        | project Severity, Message
        """
        self.assertEqual(analyze_fields([query], ["A"], {}), {"a": ["Id", "Message", "TimeGenerated"]})

    def test_merged_parser_reads_use_inputs_not_output_aliases(self):
        parsers = [
            {"parser_name": name, "tables": "Events_CL",
             "_field_queries": [f"let {name}=() {{ Events_CL | project User={column} }};"]}
            for name, column in (("First", "User_s"), ("Second", "Account_s"))
        ]
        query = "First | join (Second) on User"
        tables, _, sources = mapper.extract_tables_from_content_query(
            query, {"First", "Second"}, {"first": {"Events_CL"}, "second": {"Events_CL"}},
            return_rejected=True, return_parser_map=True,
        )
        item = {"_field_tables": tables, "_content_queries": [query, "Events_CL | where Enabled_b"],
                "_field_sources": list(sources.items())}
        mapper.analyze_artifact_fields(parsers, [item], [])
        self.assertEqual(item["_table_fields"], {"events_cl": ["Account_s", "Enabled_b", "User_s"]})

    def test_real_parsers_cold_old_cache_warm_and_csv_roundtrip(self):
        root = Path(__file__).resolve().parents[2]
        legacy = root / "Parsers" / "AADUserInfo" / "AADUserInfo.txt"
        asim = root / "Parsers" / "ASimAuthentication" / "Parsers" / "ASimAuthenticationAADSigninLogs.yaml"
        with tempfile.TemporaryDirectory() as tmp, patch.object(mapper, "_file_analysis_cache", {}):
            output = Path(tmp)
            for mode in ("cold", "legacy", "warm"):
                if mode == "legacy":
                    for entry in mapper._file_analysis_cache.values():
                        entry["result"].pop("_field_queries")
                records = [
                    mapper._extract_parser_record(legacy, root, "", "", set()),
                    mapper._process_asim_parser_file(asim, "Authentication", root),
                ]
                mapper.analyze_artifact_fields(records, [], [])
                aad = records[0]["_table_fields"]["aaduserinfo_cl"]
                self.assertIn("TimeGenerated", aad)
                self.assertIn("DisplayName_s", aad)
                self.assertNotIn("DisplayName", aad)
                signin = records[1]["_table_fields"]["signinlogs"]
                self.assertIn("DeviceDetail", signin)
                self.assertNotIn("displayName", signin)
                self.assertNotIn("SrcHostname", signin)
                if mode == "cold":
                    baseline = (aad, signin)
                self.assertEqual((aad, signin), baseline)
            for record, name, writer, render in (
                (records[0], "parsers.csv", mapper.write_parsers_csv, docs.generate_parser_pages),
                (records[1], "asim_parsers.csv", mapper.write_asim_parsers_csv, docs.generate_asim_parser_pages),
            ):
                path = output / name
                writer([record], path)
                self.assertNotIn("_table_fields", next(read_artifacts(path)))
                write_fields(path, [record])
                render(list(read_artifacts(path)), output)
                self.assertNotIn("_field_queries", path.read_text(encoding="utf-8"))
                with path.open("a", encoding="utf-8") as f:
                    f.write("\n")
                self.assertNotIn("_table_fields", next(read_artifacts(path)))
            for directory, expected in (("parsers", aad), ("asim", signin)):
                page = next((output / directory).glob("*.md")).read_text(encoding="utf-8")
                self.assertIn(", ".join(expected), page)

    def test_content_html_fields_and_source(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, SA_HTML_WORKERS="1"):
            root = Path(tmp)
            md, html = root / "docs", root / "html"
            md.mkdir()
            items = []
            for kind, content_type in (("converted", "custom_detection"), ("native", "defender_workbook")):
                items.append(dict(
                    solution_name="Example", solution_folder="Example", content_name=kind,
                    content_type=content_type, content_file=kind + ".yaml", provenance_kind=kind,
                    source_content_path="Analytic Rules/Rule A.yaml" if kind == "converted" else "",
                    repository_state="present", catalog_evidence="not queried",
                    content_filter_fields='A_CL.FirstField matchesregex "one|two" | A_CL.SecondField == "a\n b"',
                    _content_queries=["A_CL | project FirstField", "B_CL | project OtherField",
                                      "A_CL | project FirstField, SecondField"],
                    _field_tables=["A_CL", "B_CL"],
                ))
            mapper.analyze_artifact_fields([], items, [])
            path = root / "content_items.csv"
            with path.open("w", encoding="utf-8", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=mapper.CONTENT_ITEMS_FIELDNAMES, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(items)
            write_fields(path, items)
            mapping = {docs.get_content_item_key(i): [("A_CL", "read"), ("B_CL", "read")] for i in items}
            docs.generate_content_item_pages({"Example": list(read_artifacts(path))}, mapping, md)
            html_docs._generate_html_pages(md, html, "index.html")
            for kind in ("converted", "native"):
                page = next((md / "content").glob(f"*{kind}*.md"))
                markdown = page.read_text(encoding="utf-8")
                rendered = page.with_suffix(".html").read_text(encoding="utf-8")
                self.assertIn("a-cl.md) | FirstField, SecondField |", markdown)
                self.assertIn("b-cl.md) | OtherField |", markdown)
                self.assertIn("FirstField, SecondField", rendered)
                self.assertIn(">Fields Used</th>", rendered)
                self.assertIn("one&#124;two", markdown)
                self.assertIn('SecondField == "a b"', markdown)
                self.assertIn(">A_CL</code>", rendered)
                self.assertIn("View on GitHub", rendered)
                self.assertEqual("| **Source** |" in markdown, kind == "converted")
                self.assertEqual("Analytic%20Rules/Rule%20A.yaml" in rendered, kind == "converted")
                for text in (markdown, rendered):
                    self.assertNotIn("Content Provenance", text)
                    self.assertNotIn("Evidence State", text)
                    self.assertNotIn("not queried", text)
