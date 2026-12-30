"""Static input-column analysis for the mapper's already identified KQL sources."""

from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator


# Keep literal boundaries (including pipes and comments inside strings). Only
# column_ifexists and escaped identifiers interpret a string as a field name.
_TOKEN = re.compile(
    r"""//[^\n]*|/\*[\s\S]*?\*/|```[\s\S]*?```|h(?=@?['"])|"""
    r"""@'(?:''|[^'])*'|@"(?:""|[^"])*"|'(?:\\.|''|[^'\\])*'|"(?:\\.|""|[^"\\])*"|"""
    r"""(?:project|mv|make|parse|sample)-[a-z]+|\$?\w+|==|!=|=~|!~|>=|<=|\.\.|\S""", re.I
)
_KEYWORDS = set("""
    and or not in between has has_cs hasprefix hasprefix_cs hassuffix hassuffix_cs
    contains contains_cs startswith startswith_cs endswith endswith_cs matches regex
    like has_any has_all true false null by asc desc nulls first last on with of
    to typeof kind hint strategy shufflekey num_partitions distribution as limit
    step from default range broadcast shuffle native legacy
""".split())


@dataclass
class Group:
    opener: str
    body: list


def _tokens(query: str) -> list:
    # Logic Apps expressions may contain nested quotes inside KQL strings
    # or construct only part of an identifier. Neither is a static field.
    if "@{" in query:
        query = re.sub(r"\w*@\{[^{}]*\}\w*", "0", query)
    stack = [Group("", [])]
    for match in _TOKEN.finditer(query):
        token = match.group()
        if token.startswith(("//", "/*")):
            continue
        if token in ("(", "[", "{"):
            stack.append(Group(token, []))
        elif token in (")", "]", "}"):
            if len(stack) > 1:
                group = stack.pop()
                stack[-1].body.append(group)
        else:
            stack[-1].body.append(token)
    return stack[0].body


def _split(tokens: list, separator: str) -> Iterator[list]:
    start = 0
    for i, token in enumerate(tokens):
        if isinstance(token, str) and token.lower() == separator:
            yield tokens[start:i]
            start = i + 1
    yield tokens[start:]


def _literal(token) -> str:
    if isinstance(token, str) and token.startswith(("'", '"', "@'", '@"')):
        return token.lstrip("@")[1:-1]
    return ""


def _name(token) -> str:
    if isinstance(token, Group):
        if token.opener == "[" and len(token.body) == 1:
            return _literal(token.body[0])
    elif token.isidentifier():
        return token
    return ""


@dataclass
class Scope:
    # Once projected, a column has already been counted at its original
    # expression. Do not resolve names introduced by the pipeline a second time.
    tables: set[str] = field(default_factory=set)
    produced: set[str] = field(default_factory=set)
    union: bool = False

    def combine(self, other: Scope, union: bool) -> Scope:
        produced = self.produced | other.produced
        if union:
            # An empty datatable is often unioned in solely to supply a schema.
            # Its column names must not hide reads from the physical branch.
            if bool(self.tables) != bool(other.tables):
                produced = (self.produced if self.tables else other.produced).copy()
            elif self.tables:
                produced = self.produced & other.produced
        return Scope(self.tables | other.tables, produced, union)


class _Query:
    def __init__(self, tables, schemas, fields, parameters, other_sources):
        self.tables = tables
        self.schemas = schemas
        self.fields = fields
        self.other_sources = other_sources
        self.bindings = {p: Scope() for p in parameters}
        self.functions = {}

    def read(self, name: str, scope: Scope) -> None:
        if not name or name in scope.produced or name in self.bindings:
            return
        sources = scope.tables
        if len(sources) > 1:
            # A shared union column reads every matching branch. An unqualified
            # join column with more than one possible owner is ambiguous.
            sources = {t for t in sources if name in self.schemas.get(t, ())}
            if not scope.union and (len(sources) != 1 or any(t not in self.schemas for t in scope.tables)):
                return
        for table in sources:
            self.fields[table].add(name)

    def expression(self, tokens: list, scope: Scope) -> None:
        for i, token in enumerate(tokens):
            prev = tokens[i - 1] if i else ""
            after = tokens[i + 1] if i + 1 < len(tokens) else ""
            if prev in (".", ":") or after == "=":
                continue
            if token in ("h", "H") and _literal(after):
                continue
            if isinstance(token, Group) and token.opener == "(":
                function = prev.lower() if isinstance(prev, str) else ""
                if function in ("datetime", "timespan", "dynamic", "guid", "typeof"):
                    continue
                if function in ("column_ifexists", "columnifexists") and token.body:
                    self.read(_literal(token.body[0]), scope)
                if "|" in token.body:
                    self.pipeline(token.body)
                else:
                    self.expression(token.body, scope)
                continue
            if isinstance(after, Group) and after.opener == "(":
                continue
            if isinstance(token, Group) and i and (isinstance(prev, Group)
                    or (_name(prev) and prev.lower() not in _KEYWORDS)):
                # A dynamic property selector, not a bracket-quoted column.
                continue
            name = _name(token)
            if isinstance(token, Group) or name.lower() not in _KEYWORDS:
                self.read(name, scope)

    def source(self, tokens: list) -> Scope:
        if not tokens:
            return Scope()
        head = tokens[0]
        if isinstance(head, Group) and head.opener == "(":
            return self.pipeline(head.body)
        name = _name(head)
        if name in self.functions:
            args = []
            if len(tokens) > 1 and isinstance(tokens[1], Group):
                args = [self.pipeline(arg) for arg in _split(tokens[1].body, ",")]
            return self.call(name, args)
        if name in self.bindings:
            bound = self.bindings[name]
            return Scope(bound.tables.copy(), bound.produced.copy(), bound.union)
        if name.lower() in ("materialize", "toscalar", "datatable") and len(tokens) > 1:
            group = tokens[1]
            if isinstance(group, Group):
                if name.lower() == "datatable":
                    return Scope(produced={_name(c[0]) for c in _split(group.body, ",") if c})
                return self.pipeline(group.body)
        if name.lower() in self.tables:
            return Scope({name.lower()})
        if name and self.other_sources is not None:
            self.other_sources.add(name)
        return Scope()

    def call(self, name: str, args: list[Scope]) -> Scope:
        # Local KQL functions can be invoked with different tables per call.
        # Keep their parameters and nested lets out of the caller's scope.
        outer, functions = self.bindings, self.functions
        self.bindings, self.functions = outer.copy(), functions.copy()
        params, body = self.functions.pop(name)
        for i, param in enumerate(params):
            self.bindings[param] = args[i] if i < len(args) else Scope()
        result = self.statements(body)
        self.bindings, self.functions = outer, functions
        return result

    def pipeline(self, tokens: list) -> Scope:
        stages = iter(_split(tokens, "|"))
        first = next(stages)
        if first and _name(first[0]).lower() == "union":
            scope = self.union(first[1:], Scope())
        else:
            scope = self.source(first)
        for stage in stages:
            if not stage:
                continue
            op, args = str(stage[0]).lower(), stage[1:]
            if op == "union":
                scope = self.union(args, scope)
            elif op == "invoke" and args and _name(args[0]) in self.functions:
                scope = self.call(_name(args[0]), [scope])
            elif op == "invoke" and args:
                resolver = re.fullmatch(r"_ASIM_Resolve(Dvc|Src|Dst)?FQDN", _name(args[0]), re.I)
                if resolver and len(args) > 1 and isinstance(args[1], Group) and args[1].body:
                    self.read(_literal(args[1].body[0]), scope)
                    prefix = resolver.group(1) or ""
                    scope.produced.update(prefix + suffix for suffix in ("Hostname", "Domain", "DomainType", "FQDN"))
            elif op in ("join", "lookup"):
                parts = list(_split(args, "on"))
                if not parts[0] or len(parts) != 2:
                    continue
                right = self.source(parts[0][-1:])
                join_keys = {"$left": set(), "$right": set()}
                for key in _split(parts[1], ","):
                    if len(key) == 1:
                        name = _name(key[0])
                        self.read(name, scope)
                        self.read(name, right)
                        join_keys["$left"].add(name)
                        join_keys["$right"].add(name)
                    for i, part in enumerate(key[:-2]):
                        if part in ("$left", "$right") and key[i + 1] == ".":
                            name = _name(key[i + 2])
                            self.read(name, scope if part == "$left" else right)
                            join_keys[part].add(name)
                scope = scope.combine(right, False)
                if op == "join":
                    for name in join_keys["$left"] & join_keys["$right"]:
                        if name and not any(name + "1" in self.schemas.get(t, ()) for t in scope.tables):
                            scope.produced.add(name + "1")
            elif op in ("parse", "parse-where"):
                parts = list(_split(args, "with"))
                self.expression(parts[0], scope)
                if len(parts) > 1:
                    scope.produced.update(_name(t) for t in parts[1])
            elif op in ("extend", "project", "project-rename", "summarize", "distinct",
                        "serialize", "mv-expand", "make-series"):
                outputs = set()
                keep_inputs = op not in ("project", "summarize", "distinct", "make-series")
                for segment in _split(args, "by"):
                    for expr in _split(segment, ","):
                        if not expr:
                            continue
                        if len(expr) > 1 and expr[1] == "=":
                            outputs.add(_name(expr[0]))
                            expr = expr[2:]
                        elif len(expr) == 1:
                            outputs.add(_name(expr[0]))
                        elif op == "summarize" and _name(expr[0]).lower() == "count":
                            outputs.add("count_")
                        self.expression(expr, scope)
                        if expr == ["*"] or (len(expr) == 2 and isinstance(expr[1], Group)
                                and _name(expr[0]).lower() in ("arg_max", "arg_min")
                                and "*" in expr[1].body):
                            keep_inputs = True
                scope = Scope(scope.tables if keep_inputs else set(), scope.produced | outputs, scope.union)
            elif op in ("project-away", "project-keep", "project-reorder"):
                for expr in _split(args, ","):
                    if "*" not in expr:
                        self.expression(expr, scope)
            elif op in ("where", "filter", "sort", "order", "top", "evaluate", "partition", "sample-distinct"):
                self.expression(args, scope)
            elif op == "as" and args:
                self.bindings[_name(args[-1])] = scope
            elif op == "count":
                scope = Scope(produced={"Count"})
        return scope

    def union(self, args: list, scope: Scope) -> Scope:
        generated = set()
        for branch in _split(args, ","):
            while len(branch) >= 3 and branch[1] == "=":
                if str(branch[0]).lower() == "withsource":
                    generated.add(_name(branch[2]))
                branch = branch[3:]
            scope = scope.combine(self.pipeline(branch), True)
        scope.produced.update(generated)
        return scope

    def statements(self, tokens: list, *, parser_definition: bool = False) -> Scope:
        result = Scope()
        final_function = None
        for statement in _split(tokens, ";"):
            if not statement:
                continue
            final_function = None
            if len(statement) >= 4 and str(statement[0]).lower() == "let" and statement[2] == "=":
                name, rhs = _name(statement[1]), statement[3:]
                if isinstance(rhs[-1], Group) and rhs[-1].opener == "{":
                    params = []
                    if isinstance(rhs[0], Group) and rhs[0].opener == "(":
                        params = [_name(p[0]) for p in _split(rhs[0].body, ",") if p]
                    self.functions[name] = params, rhs[-1].body
                    final_function = name
                    continue
                else:
                    result = self.pipeline(rhs)
                self.bindings[name] = result
            else:
                result = self.pipeline(statement)
        # Some saved parser files contain just the named function definition.
        if parser_definition and final_function:
            return self.call(final_function, [])
        return result


def analyze_fields(queries: Iterable[str], tables: Iterable[str], schemas: dict[str, set[str]],
                   parameters: Iterable[str] = (), *, parser_definition: bool = False,
                   other_sources: set[str] | None = None) -> dict[str, list[str]]:
    """Analyze each query independently; only merge actual reads at the artifact boundary."""
    names = {t.lower() for t in tables if t}
    fields = defaultdict(set)
    if names:
        for query in queries:
            if isinstance(query, str) and query:
                _Query(names, schemas, fields, parameters, other_sources).statements(
                    _tokens(query), parser_definition=parser_definition
                )
    return {table: sorted(columns, key=lambda c: (c.lower(), c)) for table, columns in fields.items()}


def _sidecar(path: Path) -> Path:
    return path.parent / ".cache" / (path.name + ".fields.json")


def write_fields(path: Path, rows: Iterable[dict]) -> None:
    """Bind ordered local field maps to the exact CSV snapshot, including duplicate names."""
    if not rows:
        return
    target = _sidecar(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {"csv_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
               "fields": [row.get("_table_fields", {}) for row in rows]}
    target.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")


def read_artifacts(path: Path) -> Iterator[dict]:
    target = _sidecar(path)
    fields = []
    if target.exists():
        payload = json.loads(target.read_text(encoding="utf-8"))
        if payload["csv_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest():
            fields = payload["fields"]
        else:
            print(f"Warning: ignoring outdated field analysis for {path.name}; rerun the mapper.")
    with path.open(encoding="utf-8", newline="") as stream:
        for i, row in enumerate(csv.DictReader(stream)):
            if fields:
                row["_table_fields"] = fields[i]
            yield row
