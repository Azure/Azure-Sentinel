import csv
import contextlib
import io
import json
import re
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import upload_to_kusto as uploader


def inventory(files):
    return {table: [[name, "string"] for name in info["columns"]] for table, info in files.items()}


def result(rows):
    class Rows(list):
        columns = [SimpleNamespace(column_name=name) for name in rows[0]] if rows else []

    return SimpleNamespace(primary_results=[Rows([list(row.values()) for row in rows])],
                           get_exceptions=lambda: [])


class OfflineCluster:
    """In-memory transport for the subset of ADX operations used by refresh."""

    def __init__(self, files):
        self._mgmt_endpoint = "https://offline.test/v1/rest/mgmt"
        self._query_endpoint = "https://offline.test/v2/rest/query"
        self.schemas = inventory(files)
        self.data = {table: [tuple("old" for _ in columns)] for table, columns in self.schemas.items()}
        self.mappings = {}
        self.replaced = []
        self.failures = []
        self.fail_after = None
        self.table_mappings = {t: [{"Name": "legacy", "Kind": "CSV", "Mapping": "unchanged"}]
                               for t in self.schemas}

    def execute_mgmt(self, database, command):
        parts = command.split()
        table = parts[2]
        if command.startswith(".show table "):
            if command.endswith(" details"):
                return result([dict.fromkeys(("TableId", "Folder", "DocString", "RetentionPolicy", "CachingPolicy",
                                               "ShardingPolicy", "MergePolicy", "StreamingIngestionPolicy",
                                               "IngestionBatchingPolicy", "RowOrderPolicy"), "original")])
            if command.endswith(" ingestion mappings"):
                return result(self.table_mappings[table])
        elif command.startswith(".create table sa_refresh_"):
            if " ingestion csv mapping " in command:
                name, mapping = command.split("'")[1::2]
                self.mappings[name] = json.loads(mapping)
            else:
                self.schemas[table] = [[c, "string"] for c in re.findall(r"\['(\w+)'\]:string", command)]
        elif command.startswith(".show ingestion failures"):
            return result(self.failures)
        elif command.startswith(".set-or-replace "):
            _, target, _, stage = parts
            assert self.schemas[target] == self.schemas[stage]
            self.replaced.append(target)
            self.data[target] = self.data[stage]
            if len(self.replaced) == self.fail_after:
                raise TimeoutError("uncertain replacement")
        elif command.startswith(".drop table sa_refresh_"):
            del self.schemas[table], self.data[table]
        elif command.startswith(".show tables |"):
            return result([{"TableName": key} for key in self.schemas if key.startswith("sa_refresh_")])
        else:
            raise AssertionError(command)
        return result([])

    def execute_query(self, database, query):
        if query == "print Endpoint=current_cluster_endpoint(), Db=current_database()":
            return result([{"Endpoint": "offline.test", "Db": database}])
        table, *ops = query.split(" | ")
        columns = self.schemas[table]
        if ops == ["getschema"]:
            return result([{"ColumnName": name, "ColumnType": kind} for name, kind in columns])
        if ops[-1] != "count":
            raise AssertionError(query)
        rows = self.data[table]
        if len(ops) == 2:
            names = [col for col, _ in columns]
            conditions = [(names.index(col), json.loads(value)) for col, value in
                          re.findall(r"""\['(\w+)'\] == ("(?:\\.|[^"\\])*")""", ops[0])]
            assert conditions
            rows = [row for row in rows if all(row[i] == value for i, value in conditions)]
        return result([{"Count": len(rows)}])

    def ingest_from_file(self, path, ingestion_properties):
        props = ingestion_properties
        mapping = self.mappings[props.ingestion_mapping_reference]
        with Path(path).open(encoding="utf-8-sig", newline="") as stream:
            rows = csv.reader(stream, strict=True)
            if props.ignore_first_record:
                assert next(rows) == [item["Column"] for item in mapping]
            positions = [int(item["Properties"]["Ordinal"]) for item in mapping]
            self.data[props.table] = [tuple(row[i] for i in positions) for row in rows]


class LegacyCluster(OfflineCluster):
    def __init__(self, files):
        super().__init__(files)
        targets = dict(uploader.SOLUTION_ANALYZER_FILES)
        self.items, self.edges = targets[uploader.ITEMS], targets[uploader.EDGES]
        for data in (self.schemas, self.data, self.table_mappings):
            del data[self.edges]
        self.schemas[self.items] = self.schemas[self.items][:29]
        self.data[self.items] = [row[:29] for row in self.data[self.items]]
        self.ddl = []
        self.fault = None

    def execute_mgmt(self, database, command):
        if command.startswith(".show tables ("):
            return result([{"TableName": t, "ExtentId": t, "RowCount": len(rows)}
                           for t, rows in self.data.items() if rows])
        if command.startswith(".show tables |") and "sa_refresh_" not in command:
            return result([{"TableName": t} for t in self.schemas])
        if not command.startswith((".alter-merge table solution_", ".create table solution_")):
            return super().execute_mgmt(database, command)
        self.ddl.append(command)
        table = command.split()[2]
        if " ingestion csv mapping " in command:
            name, mapping = command.split("'")[1::2]
            old_format = [{"Name": col["Column"], "DataType": "string",
                           "Ordinal": int(col["Properties"]["Ordinal"]), "ConstValue": None}
                          for col in json.loads(mapping)]
            if self.fault == "ordinal":
                old_format[-1]["Ordinal"] = 0
            self.table_mappings[table].append({"Name": name, "Kind": "CSV", "Mapping": json.dumps(old_format)})
        else:
            extra = [[c, "string"] for c in re.findall(r"\['(\w+)'\]:string", command)]
            self.schemas.setdefault(table, []).extend(extra)
            self.data[table] = [row + ("",) * len(extra) for row in self.data.get(table, [])]
            self.table_mappings.setdefault(table, [])
        if self.fault == "timeout":
            raise TimeoutError("uncertain DDL")
        if self.fault == "partial":
            return SimpleNamespace(get_exceptions=lambda: ["deferred ADX failure"])
        if self.fault == "changed":
            self.data[self.items].clear()
        return result([])


def fixture_approval(cluster, files):
    target = "https://offline.test"
    proposal = uploader.inspect_migration(cluster, target, "test", files)
    return {"cluster": target, "database": "test", "plan_sha256": proposal["plan_sha256"],
            "user_authorized": True, "dashboard_compatible": True, "exclusive_window": True,
            "backup_verified": True, "absence_confirmed": True, "backup_reference": "synthetic",
            "backup_utc": "2020-01-01T00:00:00Z"}


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, _ in uploader.SOLUTION_ANALYZER_FILES:
            header = uploader.CONTENT_HEADERS.get(name, ["id", "description"])
            with (self.root / name).open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(header)
                writer.writerow(["line\nbreak" if col == "description" else col for col in header])
        self.files = uploader.inspect_snapshot(self.root)

    def test_preview_is_additive_and_only_for_reviewed_shapes(self):
        schemas = inventory(self.files)
        self.assertEqual(uploader.migration_plan(self.files, schemas), [])
        targets = dict(uploader.SOLUTION_ANALYZER_FILES)
        items, edges = targets[uploader.ITEMS], targets[uploader.EDGES]
        schemas[items] = schemas[items][:29]
        schemas[edges] = None
        alter, versioned, create, mapping = uploader.migration_plan(self.files, schemas)
        self.assertTrue(alter.startswith(f".alter-merge table {items} "))
        self.assertEqual(re.findall(r"\['(\w+)'\]:string", alter), self.files[items]["columns"][29:])
        self.assertIn(f"'{items}_csv_v2'", versioned)
        self.assertTrue(create.startswith(f".create table {edges} "))
        self.assertEqual(len(json.loads(mapping.split("'")[3])), 15)
        for name in (items, targets["tables.csv"]):
            for change in (lambda cols: cols.reverse(), lambda cols: cols[0].__setitem__(1, "long")):
                drift = deepcopy(schemas)
                change(drift[name])
                with self.assertRaises(ValueError):
                    uploader.migration_plan(self.files, drift)
        del schemas[edges]
        with self.assertRaises(ValueError):
            uploader.migration_plan(self.files, schemas)

    def test_bad_record_or_header_stops_snapshot(self):
        for text in ("a,a\n1,2", "a,b\n1", "a,b\n1,2,3", "a,b\n", 'a,b\n"bad,2', "a,b\n,"):
            with self.subTest(text=text), self.assertRaises((ValueError, csv.Error)):
                (self.root / "tables.csv").write_text(text, encoding="utf-8")
                uploader.inspect_snapshot(self.root)

    def test_supervised_migration_then_data_only_refresh(self):
        cluster = LegacyCluster(self.files)
        approval = fixture_approval(cluster, self.files)
        journal = self.root / "journal"
        original = deepcopy(cluster.data)
        digest = uploader.apply_migration(cluster, "https://offline.test", "test", self.files, approval, journal)
        self.assertEqual(len(journal.read_text().splitlines()), 8)
        for table, rows in original.items():
            self.assertEqual([row[:len(rows[0])] for row in cluster.data[table]], rows)
        self.assertEqual(cluster.data[cluster.edges], [])
        before = uploader.preflight(cluster, "test", self.files)
        uploader.refresh_snapshot(cluster, cluster, "test", self.files, before, Mock())
        after = uploader.preflight(cluster, "test", self.files)
        uploader.verify_content_mappings(after)
        self.assertEqual(digest, uploader.contract_digest("https://offline.test", "test", self.files, after))
        with self.assertRaisesRegex(RuntimeError, "reconcile"):
            uploader.apply_migration(cluster, "https://offline.test", "test", self.files, approval, self.root / "new")
        self.assertEqual(len(cluster.ddl), 4)

    def test_unapproved_stale_or_wrong_endpoint_never_writes(self):
        for problem in ("endpoint", "approval", "drift", "journal"):
            cluster = LegacyCluster(self.files)
            approval = fixture_approval(cluster, self.files)
            journal = self.root / problem
            if problem == "endpoint":
                cluster._mgmt_endpoint = "https://another.test/v1/rest/mgmt"
            elif problem == "approval":
                approval["user_authorized"] = False
            elif problem == "drift":
                cluster.table_mappings[cluster.items].clear()
            else:
                journal.touch()
            with self.assertRaises((RuntimeError, ValueError, FileExistsError)):
                uploader.apply_migration(cluster, "https://offline.test", "test", self.files, approval, journal)
            self.assertEqual(cluster.ddl, [])

    def test_migration_stops_on_first_uncertain_step(self):
        for fault in ("timeout", "partial", "changed", "ordinal"):
            cluster = LegacyCluster(self.files)
            approval = fixture_approval(cluster, self.files)
            cluster.fault = fault
            journal = self.root / fault
            with self.assertRaises((RuntimeError, TimeoutError)):
                uploader.apply_migration(cluster, "https://offline.test", "test", self.files, approval, journal)
            self.assertEqual(len(cluster.ddl), 2 if fault == "ordinal" else 1)
            self.assertEqual(json.loads(journal.read_text().splitlines()[-1])["outcome"], "in_flight")

    def test_missing_or_unrelated_dependencies_fail(self):
        path = self.root / uploader.EDGES
        header, row = path.read_text(encoding="utf-8-sig").splitlines()
        for replacement in (header.replace("content_id", "other") + "\n" + row,
                            header + "\n" + row.replace("solution_name", "other")):
            path.write_text(replacement + "\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                uploader.inspect_snapshot(self.root)
        path.unlink()
        with self.assertRaises(FileNotFoundError):
            uploader.inspect_snapshot(self.root)

    def test_local_cli_plan_never_authenticates_or_writes(self):
        cluster = LegacyCluster(self.files)
        schemas = {**cluster.schemas, cluster.edges: None}
        path = self.root / "inventory.json"
        path.write_text(json.dumps(schemas), encoding="utf-8")
        argv = ["upload_to_kusto.py", "-c", "https://offline.test", "-d", "test",
                "--solution-analyzer", "--source-dir", str(self.root), "--schema-plan", str(path)]
        output = io.StringIO()
        with patch.object(uploader, "get_azure_cli_token") as auth, patch.object(uploader, "KustoClient") as client:
            with patch("sys.argv", argv + ["--dry-run"]), contextlib.redirect_stdout(output):
                uploader.main()
            self.assertEqual(output.getvalue().splitlines()[-4:], uploader.migration_plan(self.files, schemas))
            with patch("sys.argv", argv), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                uploader.main()
            auth.assert_not_called()
            client.assert_not_called()

    def test_success_replaces_only_after_staging_and_cleans_up(self):
        cluster = OfflineCluster(self.files)
        before = uploader.preflight(cluster, "test", self.files)
        uploader.refresh_snapshot(cluster, cluster, "test", self.files, before, Mock())
        self.assertEqual(set(cluster.replaced), set(self.files))
        self.assertEqual(set(cluster.data), set(self.files))
        self.assertEqual(cluster.data["solution_analyzer_tables_lookup"], [("id", "line\nbreak")])

    def test_failed_stage_or_uncertain_replacement_preserves_evidence(self):
        for failure in ("stage", "uncertain", "drift"):
            cluster = OfflineCluster(self.files)
            before = uploader.preflight(cluster, "test", self.files)
            if failure == "stage":
                cluster.failures.append({"Table": "stage"})
            elif failure == "drift":
                cluster.schemas["solution_analyzer_tables_lookup"].reverse()
            else:
                cluster.fail_after = 2
            records = []
            with self.assertRaises((RuntimeError, TimeoutError)):
                uploader.refresh_snapshot(cluster, cluster, "test", self.files, before,
                                          lambda state: records.append(deepcopy(state)))
            self.assertEqual(len(cluster.data), 30)
            if failure == "uncertain":
                self.assertEqual(records[-1]["verified"], cluster.replaced[:1])
                self.assertEqual(records[-1]["in_flight"], cluster.replaced[1])
            else:
                self.assertFalse(cluster.replaced)

    def test_incomplete_download_never_authenticates(self):
        with patch.object(uploader, "requests") as requests, patch.object(uploader, "get_azure_cli_token") as auth:
            requests.get.return_value.json.return_value = {"sha": "a" * 40}
            requests.get.side_effect = [requests.get.return_value, OSError("missing")]
            with self.assertRaises(OSError):
                uploader.run(SimpleNamespace(cluster="test", database="test", solution_analyzer=True,
                                             source_dir=None, raw_base_url=uploader.DEFAULT_GITHUB_RAW_BASE),
                             self.root)
            self.assertIn("a" * 40, requests.get.call_args.args[0])
            auth.assert_not_called()


if __name__ == "__main__":
    unittest.main()
