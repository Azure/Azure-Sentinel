"""Pure contracts and validation for reviewed workbook browser qualification."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, NoReturn
from urllib.parse import parse_qsl, urlsplit

REQUIRED_CHECK_KINDS = frozenset({
    "pickers", "dependent-refresh", "filters", "drill-down", "reload", "layout", "conditional-visibility",
})
OPTIONAL_CHECK_KINDS = frozenset({"data", "tabs", "reset"})
PORTAL_HOSTS = frozenset({"security.microsoft.com", "portal.azure.com"})
SUPPORTED_BROWSER_CHANNELS: tuple[str, ...] = ("chromium", "msedge", "chrome")


class BrowserQualificationError(ValueError):
    """Sanitized failure: browser exceptions can contain credentials and URLs."""


def _fail(message: str) -> NoReturn:
    raise BrowserQualificationError(message) from None


def observation_digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def build_browser_adapter_options(
    *,
    browser_channel: str = "chromium",
    headless: bool = True,
    save_screenshots: bool = False,
) -> dict[str, Any]:
    """Build validated browser execution options for the workbook_browser.py adapter.

    Screenshots are disabled by default; when explicitly opted in, callers must
    write them only inside an isolated private, Git-ignored, owner-only (0o700)
    per-run diagnostics directory outside ``Solutions/<Solution>/Evidence/screenshots/``.
    """
    channel = str(browser_channel or "chromium").strip().lower()
    if channel not in SUPPORTED_BROWSER_CHANNELS:
        raise ValueError(
            f"unsupported browser channel {browser_channel!r}; expected one of {SUPPORTED_BROWSER_CHANNELS}"
        )
    return {
        "browserChannel": channel,
        "headless": bool(headless),
        "saveScreenshots": bool(save_screenshots),
        "screenshotStoragePolicy": (
            "private-untracked-owner-only" if save_screenshots else "disabled-by-default"
        ),
    }


def _keys(value: Any, required: set[str], optional: set[str] | None = None) -> None:
    if not isinstance(value, dict) or not required <= value.keys() or value.keys() - required - (optional or set()):
        _fail("browser configuration has missing or unsupported fields")


def _selector(value: Any) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > 1024:
        _fail("an exact reviewed DOM selector is required")


def _assertion(value: Any) -> None:
    _keys(value, {"selector", "kind"}, {"expected", "attribute", "bounds"})
    _selector(value["selector"])
    kind = value["kind"]
    if kind in {"text", "attribute", "value"}:
        if not isinstance(value.get("expected"), str) or len(value["expected"]) > 4096:
            _fail("DOM text, attribute and value assertions need exact expected strings")
        if kind == "attribute":
            if not isinstance(value.get("attribute"), str) or not re.fullmatch(r"[A-Za-z_][\w:.-]*", value["attribute"]):
                _fail("attribute assertion needs an exact attribute name")
        elif "attribute" in value:
            _fail("attribute name is only permitted for attribute assertions")
        if "bounds" in value:
            _fail("bounds are only permitted for layout assertions")
    elif kind == "count":
        if set(value) != {"selector", "kind", "expected"} or type(value["expected"]) is not int or not 0 <= value["expected"] <= 10000:
            _fail("count assertions require an exact bounded nonnegative integer")
    elif kind == "texts":
        if (
            set(value) != {"selector", "kind", "expected"}
            or not isinstance(value["expected"], list) or not 1 <= len(value["expected"]) <= 100
            or any(not isinstance(text, str) or len(text) > 4096 for text in value["expected"])
        ):
            _fail("texts assertions require a bounded ordered list of exact strings")
    elif kind in {"visible", "hidden"}:
        if set(value) != {"selector", "kind"}:
            _fail("visibility assertions do not accept expected values")
    elif kind == "layout":
        if set(value) != {"selector", "kind", "bounds"}:
            _fail("layout assertion requires reviewed bounds")
        _keys(value["bounds"], {"x", "y", "width", "height"})
        for axis, bounds in value["bounds"].items():
            if (
                not isinstance(bounds, list) or len(bounds) != 2
                or any(isinstance(n, bool) or not isinstance(n, (int, float)) or not -100000 <= n <= 100000 for n in bounds)
                or bounds[0] > bounds[1]
                or axis in {"width", "height"} and bounds[0] <= 0
            ):
                _fail("layout bounds must be finite ordered ranges with positive dimensions")
    else:
        _fail("unsupported DOM assertion kind")


def _assertions(values: Any) -> None:
    if not isinstance(values, list) or not 1 <= len(values) <= 50:
        _fail("each browser check needs a bounded, nonempty assertion list")
    for value in values:
        _assertion(value)


def _url(value: Any, origin: str | None) -> None:
    if not isinstance(value, str):
        _fail("reviewed browser URL is required")
    try:
        parsed = urlsplit(value)
        parsed.port
    except ValueError:
        _fail("browser URL is malformed")
    if (
        (parsed.scheme + "://" + parsed.netloc != origin if origin else parsed.scheme != "https" or not parsed.hostname)
        or parsed.username or parsed.password
        or "*" in value
        or "\\" in value or any(character.isspace() or ord(character) < 32 for character in value)
        or any(key.casefold().replace("_", "").replace("-", "") in {
            "accesstoken", "refreshtoken", "idtoken", "token", "code", "sig",
            "signature", "clientsecret", "authorization", "cookie", "apikey",
        } for key, _ in parse_qsl(parsed.query) + parse_qsl(parsed.fragment.split("?", 1)[-1]))
    ):
        _fail("browser URLs must be exact approved URLs without credentials or signatures")


def validate_portal_url(value: Any) -> str:
    """Return the exact supported portal host, never infer tenant scope from URLs."""
    _url(value, None)
    parsed = urlsplit(value)
    if (
        parsed.hostname not in PORTAL_HOSTS
        or parsed.netloc not in {parsed.hostname, f"{parsed.hostname}:443"}
        or not parsed.path.strip("/") and not parsed.fragment.strip("/")
    ):
        _fail("workbook URL must use the exact Defender portal or Azure portal HTTPS host")
    return parsed.hostname


def validate_browser_config(plan: dict[str, Any], config: dict[str, Any]) -> None:
    """Validate the versioned, hash-bound contract without importing Playwright."""
    _keys(
        config,
        {
            "schemaVersion", "storageStateSha256", "readiness", "sessionAssertions",
            "guards", "network", "timeoutMs", "familyTimeoutSeconds", "settleMs", "viewport",
        },
        {"workbookFrame"},
    )
    if config["schemaVersion"] != "1.0.0" or not re.fullmatch(r"[0-9a-f]{64}", str(config["storageStateSha256"])):
        _fail("browser configuration version or private session hash is invalid")
    for key, low, high in (("timeoutMs", 100, 30000), ("familyTimeoutSeconds", 1, 600), ("settleMs", 100, 5000)):
        if type(config[key]) is not int or not low <= config[key] <= high:
            _fail("browser timeouts must be explicitly bounded integers")
    _keys(config["viewport"], {"width", "height"})
    if any(type(value) is not int or not 320 <= value <= 4096 for value in config["viewport"].values()):
        _fail("browser viewport must have bounded reviewed dimensions")
    _keys(config["readiness"], {"tenantId", "contentId", "instanceId", "ready"}, {"workspaceResourceId", "workspaceCustomerId"})
    identities = {
        "tenantId": plan["target"]["tenantId"], "contentId": plan["contentId"],
        "instanceId": plan["instanceId"], "ready": "true",
    }
    selectors = {"tenantId": "tenant", "contentId": "workbook", "instanceId": "workbook", "ready": "ready"}
    for key in ("workspaceResourceId", "workspaceCustomerId"):
        if key in config["readiness"]:
            if not isinstance(plan["target"].get(key), str) or not plan["target"][key]:
                _fail("workspace readiness requires an exact locked target identity")
            identities[key] = plan["target"][key]
            selectors[key] = "workspace"
    url_value = plan.get("url")
    if not isinstance(url_value, str):
        _fail("reviewed browser URL is required")
    try:
        origin_parts = urlsplit(url_value)
        origin_parts.port
    except ValueError:
        _fail("browser URL is malformed")
    is_local = origin_parts.hostname in {"127.0.0.1", "localhost"}
    if is_local:
        if origin_parts.scheme not in {"http", "https"}:
            _fail("browser URLs must be exact approved URLs without credentials or signatures")
        _url(url_value, f"{origin_parts.scheme}://{origin_parts.netloc}")
    else:
        validate_portal_url(url_value)
    if (
        origin_parts.hostname == "portal.azure.com" or plan["target"].get("workspaceResourceId")
    ) and "workspaceResourceId" not in identities:
        _fail("workspace-scoped browser testing requires observed exact workspace resource identity")
    for key, expected in identities.items():
        assertion = config["readiness"][key]
        _assertion(assertion)
        if (
            assertion["kind"] not in {"text", "attribute"}
            or assertion["expected"] != expected
            or assertion["selector"] != plan["readinessSelectors"].get(selectors[key])
        ):
            _fail("browser readiness must observe both exact identities, tenant, and ready state")
    if config["readiness"]["contentId"] == config["readiness"]["instanceId"]:
        _fail("canonical and installed workbook identities need independent observations")
    _assertions(config["sessionAssertions"])
    if not any(a["kind"] in {"text", "attribute"} and a.get("expected") for a in config["sessionAssertions"]):
        _fail("session readiness requires a positive visible authenticated-session assertion")
    _keys(config["guards"], {"queryErrors", "prohibitedControls", "signedOut"})
    for selectors_list in config["guards"].values():
        if not isinstance(selectors_list, list) or not 1 <= len(selectors_list) <= 50:
            _fail("reviewed query, edit and signed-out guards are mandatory")
        for selector in selectors_list:
            _selector(selector)
    _keys(config["network"], {"requests", "navigationUrls"})
    network = config["network"]
    origin = origin_parts.scheme + "://" + origin_parts.netloc
    if not isinstance(network["navigationUrls"], list) or not 1 <= len(network["navigationUrls"]) <= 25:
        _fail("exact reviewed navigation URL allowlist is required")
    for url in network["navigationUrls"]:
        _url(url, origin)
    if plan["url"] not in network["navigationUrls"]:
        _fail("initial workbook URL is not approved for navigation")
    if not isinstance(network["requests"], list) or not 1 <= len(network["requests"]) <= 100:
        _fail("exact reviewed background request allowlist is required")
    for rule in network["requests"]:
        _keys(rule, {"url", "methods", "purpose"})
        _url(rule["url"], origin if is_local else None)
        if not isinstance(rule["methods"], list) or not rule["methods"] or set(rule["methods"]) - {"GET", "HEAD", "POST"}:
            _fail("only specifically reviewed GET, HEAD or read-query POST requests are permitted")
        if rule["purpose"] not in {"asset", "read-query"} or "POST" in rule["methods"] and rule["purpose"] != "read-query":
            _fail("POST requires an explicit reviewed read-query classification")
    if not any(rule["url"] == plan["url"] and "GET" in rule["methods"] for rule in network["requests"]):
        _fail("initial document request is not approved")
    if "workbookFrame" in config:
        frame_cfg = config["workbookFrame"]
        _keys(frame_cfg, set(), {"url", "selector", "sessionInShell"})
        if not ("url" in frame_cfg or "selector" in frame_cfg):
            _fail("workbook iframe configuration requires an exact reviewed url or selector")
        if "selector" in frame_cfg:
            _selector(frame_cfg["selector"])
        if "url" in frame_cfg:
            _url(frame_cfg["url"], origin if is_local else None)
            if not is_local:
                allowed_frame_hosts = PORTAL_HOSTS | {
                    urlsplit(rule["url"]).hostname for rule in network["requests"]
                }
                if urlsplit(frame_cfg["url"]).hostname not in allowed_frame_hosts:
                    _fail("workbook iframe URL host must be an approved portal host or in the reviewed request allowlist")
        if "sessionInShell" in frame_cfg and type(frame_cfg["sessionInShell"]) is not bool:
            _fail("workbook iframe sessionInShell must be a boolean")
    if not plan.get("backgroundActivityReview", "").strip() or plan.get("saveEditAllowed") is not False:
        _fail("non-edit and background activity review are required")
    if not isinstance(plan["steps"], list) or not 7 <= len(plan["steps"]) <= 50:
        _fail("browser steps must be bounded and complete")
    if any(
        not isinstance(step, dict) or not isinstance(step.get("id"), str)
        or not step["id"].strip() or len(step["id"]) > 200
        or not isinstance(step.get("kind"), str)
        for step in plan["steps"]
    ):
        _fail("browser check identities and kinds must be explicit bounded strings")
    kinds = {step.get("kind") for step in plan["steps"]}
    if (
        not REQUIRED_CHECK_KINDS <= kinds or kinds - REQUIRED_CHECK_KINDS - OPTIONAL_CHECK_KINDS
        or len({step.get("id") for step in plan["steps"]}) != len(plan["steps"])
    ):
        _fail("browser check kinds and identities must be complete and unique")
    for step in plan["steps"]:
        _keys(step, {"id", "kind", "action", "assertions"}, {
            "before", "selector", "value", "expectedUrl", "selectMode", "optionSelector",
        })
        _assertions(step["assertions"])
        if not any(a["kind"] in {"text", "attribute", "value", "layout", "texts", "count"} for a in step["assertions"]):
            _fail("every step must assert visible panel content or layout")
        if "before" in step:
            _assertions(step["before"])
        action = step["action"]
        if action not in {"observe", "select", "reload", "drill-down", "click"}:
            _fail("unsupported browser action")
        if action in {"select", "drill-down", "click"}:
            _selector(step.get("selector"))
        if action == "select":
            if not isinstance(step.get("value"), str) or not step["value"]:
                _fail("select action requires an exact reviewed option value")
            mode = step.get("selectMode", "native")
            if mode not in {"native", "option"}:
                _fail("select mode must be native or an exact reviewed option locator")
            if mode == "option":
                _selector(step.get("optionSelector"))
            elif "optionSelector" in step:
                _fail("native selections do not accept an option locator")
            select_kinds = {"value"} if mode == "native" else {"text", "attribute", "value"}
            if not any(a["selector"] == step["selector"] and a["kind"] in select_kinds and a["expected"] == step["value"] for a in step["assertions"]):
                _fail("selection must be independently observed after the action")
        elif {"value", "selectMode", "optionSelector"} & step.keys():
            _fail("only select actions accept an option value")
        if action == "drill-down":
            if step.get("expectedUrl") not in network["navigationUrls"]:
                _fail("drill-down needs an exact reviewed destination URL")
        elif "expectedUrl" in step:
            _fail("only drill-down accepts a destination URL")
        if action not in {"select", "drill-down", "click"} and "selector" in step:
            _fail("observation and reload do not accept action selectors")
        if step["kind"] in {"pickers", "filters", "dependent-refresh"} and action != "select":
            _fail("picker, filter and dependent refresh checks must exercise selection")
        if step["kind"] == "reload" and action != "reload" or step["kind"] == "drill-down" and action != "drill-down":
            _fail("reload and drill-down checks must exercise their reviewed action")
        if step["kind"] == "layout" and not any(a["kind"] == "layout" for a in step["assertions"]):
            _fail("layout check requires measured visible panel bounds")
        if step["kind"] == "conditional-visibility" and not any(a["kind"] in {"visible", "hidden"} for a in step["assertions"]):
            _fail("conditional visibility check needs an explicit visibility assertion")
        if action == "click" and step["kind"] not in {"tabs", "reset", "conditional-visibility"}:
            _fail("click is limited to reviewed tab, reset or conditional-visibility checks")
        if step["kind"] == "tabs" and action != "click":
            _fail("tabs must exercise a reviewed tab control")
        if step["kind"] == "tabs" and not any(
            a["selector"] == step["selector"] and a["kind"] == "attribute"
            and a.get("attribute") == "aria-selected" and a.get("expected") == "true"
            for a in step["assertions"]
        ):
            _fail("tabs require an independently observed selected tab state")
        if step["kind"] in {"tabs", "reset"} and not any(
            a["selector"] != step["selector"] and a["kind"] in {"text", "attribute", "texts", "count", "layout"}
            for a in step["assertions"]
        ):
            _fail("tab and reset checks must also observe the resulting panel content or layout")
        if step["kind"] == "data" and not any(a["kind"] in {"text", "texts", "count"} for a in step["assertions"]):
            _fail("data checks require exact rendered text, rows or counts")
        if step["kind"] == "reset" and (
            action not in {"select", "click"}
            or not any(
                before["kind"] in {"text", "attribute", "value", "texts", "count"}
                and any(
                    after["selector"] == before["selector"] and after["kind"] == before["kind"]
                    and after.get("attribute") == before.get("attribute")
                    and after.get("expected") != before.get("expected")
                    for after in step["assertions"]
                )
                for before in step.get("before", [])
            )
        ):
            _fail("reset must exercise a reviewed control and prove a changed value returns to its expected baseline")
        if step["kind"] == "dependent-refresh":
            if not any(
                before["kind"] in {"text", "attribute", "value"}
                and before["selector"] != step["selector"]
                and any(
                    after["selector"] == before["selector"] and after["kind"] == before["kind"]
                    and after.get("attribute") == before.get("attribute")
                    and after.get("expected") != before.get("expected")
                    for after in step["assertions"]
                )
                for before in step.get("before", [])
            ):
                _fail("dependent refresh must prove an observed panel changed, not just a picker")


def prepare_private_browser_evidence(solution: str | Path, *, subprocess_run: Any = None) -> None:
    from solution_manager.core.artifacts import report_directory

    runner = subprocess_run or subprocess.run
    directory = report_directory(solution, create=True)
    if not hasattr(os, "getuid"):
        _fail("private browser evidence verification requires a supported POSIX host")
    if any(part.is_symlink() for part in (directory, *directory.parents)):
        _fail("browser evidence directory must not use symbolic links")
    try:
        ignored = runner(
            ["git", "-C", str(directory), "check-ignore", "--quiet", str(directory / "browser-evidence.json")],
            capture_output=True, timeout=5,
        )
        tracked = runner(
            ["git", "-C", str(directory), "ls-files", "--", str(directory)],
            capture_output=True, timeout=5,
        )
        if ignored.returncode != 0 or tracked.returncode != 0 or tracked.stdout:
            _fail("browser evidence must be Git-ignored and untracked before execution")
        directory.chmod(0o700)
    except (OSError, subprocess.SubprocessError):
        _fail("private local browser evidence destination cannot be verified")


def validate_browser_step_proofs(step: dict[str, Any], actual: dict[str, Any]) -> None:
    for field, expected in (("assertions", step["assertions"]), ("beforeAssertions", step.get("before", []))):
        proofs = actual.get(field)
        if not isinstance(proofs, list) or len(proofs) != len(expected):
            _fail("browser capture has incomplete DOM observation proofs")
        for assertion, proof in zip(expected, proofs, strict=True):
            if (
                not isinstance(proof, dict) or proof.get("kind") != assertion["kind"]
                or proof.get("assertionSha256") != observation_digest(assertion)
            ):
                _fail("browser capture DOM proofs differ from reviewed assertions")
            if assertion["kind"] == "layout":
                observed = proof.get("measurement")
                if (
                    not isinstance(observed, dict) or set(observed) != {"x", "y", "width", "height"}
                    or any(type(n) not in (int, float) for n in observed.values())
                    or any(not bounds[0] <= observed[axis] <= bounds[1] for axis, bounds in assertion["bounds"].items())
                ):
                    _fail("browser capture is missing reviewed visible panel measurements")
            else:
                observed = assertion.get("expected") if assertion["kind"] in {"text", "attribute", "value", "count", "texts"} else assertion["kind"] == "visible"
            if proof.get("actualSha256") != observation_digest(observed):
                _fail("browser capture DOM observations did not match the exact expectations")
