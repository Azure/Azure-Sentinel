"""Optional connected workspace pilot. Validate the serialized notebook, not just provenance."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
import re
import sys

from . import workbook
from .strict_json import load_json as _load_json

# This exception is a single reviewed join, not a general mixed-table permission.
DRIFT_PANEL = "xdr_ah_cloud_posture_drift_control_plane"
DRIFT_SHA256 = "76959b684df4206add6ee52a2635004e6a7e8977ed5655299b6be543244268e5"
ITEM_PATH = re.compile(r"/items/\d+(?:/content/items/\d+)*")


def selector():
    version = "KqlParameterItem/1.0"
    return {"type": 9, "name": "Workspace selector", "content": {
        "version": version, "parameters": [{
            "version": version, "id": "workspace", "name": "Workspace", "type": 5,
            "isRequired": False, "isGlobal": True, "queryType": "connectedWorkspaces",
            "query": "{}",
        }]}}


def wrap(query):
    return json.dumps({"__advancedHuntingSettings": True, "query": query,
                       "selectedWorkspaceIds": ["{Workspace}"]}, separators=(",", ":"))


def _eligible(item, raw):
    if item.get("name") == DRIFT_PANEL:
        return (workbook.query_hash(raw) == DRIFT_SHA256
                and item.get("conditionalVisibility") == {
                    "parameterName": "ShowAzureActivityDrift", "comparison": "isEqualTo", "value": "true"})
    # Only flat, single-input pipelines are supported. Mask literals, but keep
    # brackets, braces and parameter tokens visible even for quoted sources.
    code = workbook._stripped_code(raw, preserve_tokens=True)
    if re.search(r"[;{}\[\]]|\b(?:join|union|lookup|invoke|toscalar|totable|materialize|"
                 r"workspace|cluster|database|table|externaldata|partition|fork|make-graph|"
                 r"in|has_any|has_all)\b", code, re.I):
        return False
    source, *steps = code.split("|")
    return (source.strip() == "AzureActivity"
            and not (workbook._bare_source_identifiers(code) - {"AzureActivity"})
            and all(step.count("(") == step.count(")")
                    and re.match(r"^\s*(?:where|filter|extend|project(?:-away|-keep|-rename|-reorder)?|"
                             r"summarize|count|take|limit|top|sort|order|distinct|render|serialize)"
                             r"(?:\s|$)", step, re.I) for step in steps))


def checked_wrap(query, item):
    if not _eligible(item, query):
        raise ValueError("Invalid or ambiguous AzureActivity workspace scope.")
    return wrap(query)


def require_available(document):
    for path, node in workbook.walk(document["items"], "/items"):
        if (str(node.get("queryType")).casefold() == "connectedworkspaces"
                or ("/parameters/" in path and any(
                    str(node.get(key)).casefold() == "workspace" for key in ("name", "id")))):
            raise ValueError("Existing Workspace parameter conflicts with workspaceScope.")


def scope_native(document, panels):
    """Return a draft only; caller must obtain fresh review for the changed payload."""
    if (not isinstance(document, dict) or document.get("version") != "Notebook/1.0"
            or not isinstance(document.get("items"), list)):
        raise ValueError("Expected Notebook/1.0 items.")
    if (not isinstance(panels, list) or not panels
            or any(not isinstance(name, str) or not name.strip() for name in panels)
            or len(set(panels)) != len(panels)):
        raise ValueError("Provide distinct nonempty panel names.")
    if "contentProvenance" in document and (
            not isinstance(document["contentProvenance"], dict)
            or document["contentProvenance"].get("format") != "public-workbook-v1"):
        raise ValueError("Use a raw notebook or public workbook, never rewrite private review evidence.")
    require_available(document)
    # Never activate an existing orphan wrapper on an unselected panel.
    validate(document)
    draft = deepcopy(document)
    nodes = dict(workbook.walk(draft["items"], "/items"))
    for name in panels:
        matches = [item for path, item in nodes.items()
                   if ITEM_PATH.fullmatch(path) and item.get("name") == name]
        if len(matches) != 1 or matches[0].get("type") != 3:
            raise ValueError(f"Expected one query panel named {name!r}.")
        node = matches[0].get("content")
        if (not isinstance(node, dict) or node.get("queryType") != workbook.AH
                or not isinstance(node.get("query"), str) or node["query"].lstrip().startswith("{")):
            raise ValueError(f"Expected an unwrapped advancedHunting panel: {name!r}.")
        node["query"] = checked_wrap(node["query"], matches[0])
    draft["items"].insert(0, selector())
    validate(draft)
    return draft


def validate(document):
    if any(key in document for key in ("selectedWorkspaceIds", "__advancedHuntingSettings")):
        raise ValueError("Workspace settings cannot be set on the notebook.")
    nodes = dict(workbook.walk(document["items"], "/items"))
    selectors, names, scoped = [], [], []
    for path, node in nodes.items():
        if str(node.get("queryType")).casefold() == "connectedworkspaces":
            selectors.append(path)
        if re.search(r"/parameters/\d+$", path) and any(
                str(node.get(key)).casefold() == "workspace" for key in ("name", "id")):
            names.append(path)
        if any(key.casefold() in ("selectedworkspaceids", "__advancedhuntingsettings")
               for key in node):
            raise ValueError("Workspace settings must be inside a serialized AH query.")
    for surface in workbook.query_surfaces(document):
        node = surface["node"]
        query = node.get("query")
        if not isinstance(query, str):
            continue
        if not query.lstrip().startswith("{"):
            if re.search(r'"(?:__advancedHuntingSettings|selectedWorkspaceIds)"\s*:', query):
                raise ValueError("Malformed workspace wrapper.")
            if selectors and "Workspace" in workbook.references(query):
                raise ValueError("Workspace is reserved for the scoped AH wrapper.")
            continue
        if surface["queryType"] != workbook.AH:
            if "__advancedHuntingSettings" in query or "selectedWorkspaceIds" in query:
                raise ValueError("Workspace wrapper requires advancedHunting.")
            continue
        settings = _load_json(query)
        raw = workbook._raw_query(query, workbook.AH)
        if selectors and "Workspace" in workbook.references(raw):
            raise ValueError("Workspace is reserved for the scoped AH wrapper.")
        if "selectedWorkspaceIds" not in settings:
            continue
        path = surface["path"]
        item_path = path.removesuffix("/content/query")
        item = nodes.get(item_path, {})
        if (settings["selectedWorkspaceIds"] != ["{Workspace}"]
                or not ITEM_PATH.fullmatch(item_path) or surface["parameter"] or item.get("type") != 3
                or node.get("queryType") != workbook.AH
                or (workbook.SCOPE_KEYS | {"resourceContextFromParameter"}) & (node.keys() | item.keys())
                or not _eligible(item, raw)):
            raise ValueError(f"Invalid or ambiguous AzureActivity workspace scope at {path}.")
        if item.get("name") == DRIFT_PANEL:
            toggles = [(p, n) for p, n in nodes.items() if re.search(r"/parameters/\d+$", p)
                       and n.get("name") == "ShowAzureActivityDrift"]
            if len(toggles) != 1:
                raise ValueError("Expected exactly one ShowAzureActivityDrift parameter.")
            toggle_path, toggle = toggles[0]
            if (not re.fullmatch(r"/items/\d+/content/parameters/\d+", toggle_path)
                    or nodes[toggle_path.split("/content/")[0]].get("type") != 9
                    or toggle.get("isGlobal") is not True or toggle.get("value") != "false"):
                raise ValueError("ShowAzureActivityDrift must be global and default to off.")
        scoped.append(path)
    if selectors or scoped:
        if not scoped or len(selectors) != 1 or names != selectors:
            raise ValueError("Scoped panels require exactly one unambiguous Workspace selector.")
        path = selectors[0]
        if (not re.fullmatch(r"/items/\d+/content/parameters/\d+", path)
                or nodes[path.split("/content/")[0]].get("type") != 9
                or nodes[path.split("/parameters/")[0]].get("version") != "KqlParameterItem/1.0"
                or nodes[path] != selector()["content"]["parameters"][0]
                or nodes[path].get("isGlobal") is not True
                or nodes[path].get("isRequired") is not False):
            raise ValueError("Workspace selector must be global, optional and single-select.")
        if sum(n.get("name") == DRIFT_PANEL for n in nodes.values()) > 1:
            raise ValueError("Ambiguous drift panel identity.")


def main():
    parser = argparse.ArgumentParser(description="Emit an offline scoped notebook draft to stdout only.")
    parser.add_argument("--input", type=Path)
    parser.add_argument("--panel", action="append", help="Exact native AH item name; repeat for multiple panels.")
    parser.add_argument("--validate-stdin", action="store_true", help="Validate package input without editing.")
    args = parser.parse_args()
    try:
        if args.validate_stdin:
            if args.input or args.panel:
                parser.error("Validation does not generate a draft.")
            validate(_load_json(sys.stdin.read()))
            print(json.dumps({"errors": []}))
        else:
            if not args.input or not args.panel:
                parser.error("Generation requires --input and --panel.")
            draft = scope_native(_load_json(args.input.read_text(encoding="utf-8-sig")), args.panel)
            print(json.dumps(draft, indent=2, allow_nan=False))
    except (OSError, ValueError, TypeError, KeyError) as exc:
        print(json.dumps({"errors": [str(exc)]}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
