"""Playwright visual/tile rendering and error verification helpers for Defender Workbooks."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import shutil
import struct
import subprocess
import time
from typing import Any, Callable, Iterable, Mapping
from urllib.parse import urlsplit

from solution_manager.qualification.workbook_browser import (
    BrowserQualificationError,
    PORTAL_HOSTS,
    REQUIRED_CHECK_KINDS,
    _validate_ui_capture,
    validate_browser_config,
    validate_browser_step_proofs,
    validate_portal_url,
)
from solution_manager.qualification.workbook_deployment import (
    _resolve_selected_workbook_files,
)

REQUIRED_UI_KINDS: tuple[str, ...] = (
    "open",
    "parameters",
    "tiles",
    "tabs",
    "conditional",
)

REQUIRED_CONNECTOR_UI_KINDS: tuple[str, ...] = (
    "open",
    "metadata",
    "logo",
    "instructions",
    "connectivity",
)

_FORBIDDEN_CONNECTOR_MUTATION_ACTIONS: frozenset[str] = frozenset(
    {
        "connect",
        "disconnect",
        "save",
        "delete",
        "enable",
        "disable",
        "deploy",
        "install",
        "update",
        "submit",
    }
)

WORKBOOK_ERROR_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bThis query (?:couldn['\u2019]t|could not) run\b[^\n]*", re.IGNORECASE),
    re.compile(r"\bPlease select resources to query\b[^\n]*", re.IGNORECASE),
    re.compile(r"\bPlease set:\s*[^\n]+", re.IGNORECASE),
    re.compile(r"[^\n=]+=\s*<unset>", re.IGNORECASE),
    re.compile(r"\bSyntaxError\b[^\n]*", re.IGNORECASE),
    re.compile(r"\bSemanticalError\b[^\n]*", re.IGNORECASE),
    re.compile(r"\bBadArgumentError\b[^\n]*", re.IGNORECASE),
    re.compile(r"\bQuery failed\b[^\n]*", re.IGNORECASE),
    re.compile(r"\bError loading data\b[^\n]*", re.IGNORECASE),
    re.compile(r"\bCould not run query\b[^\n]*", re.IGNORECASE),
    re.compile(r"\bFailed to resolve (?:table|column|scalar|entity)\b[^\n]*", re.IGNORECASE),
    re.compile(r"\bThe query could not be executed\b[^\n]*", re.IGNORECASE),
)

NO_DATA_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bThe query returned no results\.?", re.IGNORECASE),
    re.compile(r"\bNo results found\.?", re.IGNORECASE),
    re.compile(r"\bThere are no [^\n]+ events being feed within the selected workspaces\b[^\n]*", re.IGNORECASE),
)


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def count_no_data_panels(text_blocks: Iterable[str]) -> int:
    """Count occurrences of 'The query returned no results.' or similar empty-panel messages."""
    total = 0
    for block in text_blocks:
        text = str(block or "")
        for pattern in NO_DATA_PATTERNS:
            total += len(pattern.findall(text))
    return total


def extract_dom_workbook_errors(text_blocks: Iterable[str]) -> list[str]:
    """Extract distinct workbook query/panel errors from rendered DOM text blocks."""
    found: list[str] = []
    seen: set[str] = set()
    for block in text_blocks:
        text = str(block or "").strip()
        if not text:
            continue
        prev_line = ""
        for raw_line in text.splitlines():
            line = " ".join(raw_line.split()).strip()
            if not line:
                continue
            matched_error = ""
            for pattern in WORKBOOK_ERROR_PATTERNS:
                match = pattern.search(line)
                if match:
                    matched_error = " ".join(match.group(0).split()).strip()
                    break
            if matched_error:
                entry = (
                    f"{prev_line}: {matched_error}"
                    if prev_line
                    and len(prev_line) <= 60
                    and prev_line.lower() not in {"retry", "workbooks"}
                    else matched_error
                )
                if entry not in seen:
                    seen.add(entry)
                    found.append(entry)
            else:
                if any(ch.isalnum() for ch in line):
                    prev_line = line
    return found


def _resolve_az_context() -> tuple[str, str]:
    """Return (tenant_id, login_hint) from Azure CLI if available."""
    try:
        az_bin = shutil.which("az") or "az"
        completed = subprocess.run(
            [az_bin, "account", "show", "--output", "json"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            payload = json.loads(completed.stdout)
            tenant_id = str(payload.get("tenantId") or "").strip()
            user_name = str((payload.get("user") or {}).get("name") or "").strip()
            return tenant_id, user_name
    except Exception:
        # Fallback to empty context when Azure CLI is unavailable or not logged in.
        pass
    return "", ""


def _resolve_workbook_instance_id(wb_path: Path) -> tuple[str, str]:
    """Return (instance_id, display_name) from an XDR Workbook JSON file."""
    doc = json.loads(wb_path.read_text(encoding="utf-8"))
    xdr_meta = doc.get("xdrMetadata") if isinstance(doc.get("xdrMetadata"), Mapping) else {}
    prov = doc.get("contentProvenance") if isinstance(doc.get("contentProvenance"), Mapping) else {}
    instance_id = str(
        xdr_meta.get("instanceId")
        or prov.get("instanceId")
        or doc.get("instanceId")
        or doc.get("id")
        or xdr_meta.get("contentId")
        or prov.get("contentId")
        or ""
    ).strip()
    display_name = str(
        xdr_meta.get("displayName")
        or prov.get("workbookName")
        or doc.get("displayName")
        or doc.get("name")
        or wb_path.stem
    ).strip()
    return instance_id, display_name


def _extract_workbook_ui_expectations(wb_path: Path) -> dict[str, Any]:
    """Extract expected UI parameters, query panel titles, and conditional rules from a workbook JSON file."""
    try:
        doc = json.loads(wb_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return {"parameters": [], "queryTitles": [], "conditionalRules": [], "totalQueries": 0}

    parameters: list[str] = []
    query_titles: list[str] = []
    conditional_rules: list[Any] = []
    total_queries = 0

    def _walk(items: Any) -> None:
        nonlocal total_queries
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, Mapping):
                continue
            if item.get("conditionalVisibility") is not None:
                conditional_rules.append(item.get("conditionalVisibility"))
            if isinstance(item.get("conditionalVisibilities"), list):
                conditional_rules.extend(item.get("conditionalVisibilities"))
            content = item.get("content") if isinstance(item.get("content"), Mapping) else {}
            item_type = item.get("type")
            if item_type == 9 and isinstance(content.get("parameters"), list):
                for param in content.get("parameters"):
                    if not isinstance(param, Mapping) or param.get("isHiddenWhenLocked") is True:
                        continue
                    param_label = " ".join(str(param.get("label") or param.get("name") or "").split()).strip()
                    if param_label and param_label not in parameters:
                        parameters.append(param_label)
            elif item_type == 3:
                total_queries += 1
                title = " ".join(str(content.get("title") or content.get("chartTitle") or "").split()).strip()
                if title and title not in query_titles:
                    query_titles.append(title)
            if isinstance(content.get("items"), list):
                _walk(content.get("items"))

    _walk(doc.get("items"))
    return {
        "parameters": parameters,
        "queryTitles": query_titles,
        "conditionalRules": conditional_rules,
        "totalQueries": total_queries,
    }


def _count_visible_query_panels(wb_path: Path, rendered_text: str) -> int:
    """Return the count of workbook query panels (type == 3) visible in rendered_text."""
    expectations = _extract_workbook_ui_expectations(wb_path)
    titles = [t.lower() for t in expectations["queryTitles"]]
    total_queries = int(expectations["totalQueries"] or 0)
    normalized_text = " ".join(str(rendered_text or "").split()).lower()
    if titles and normalized_text:
        visible_titled = sum(1 for title in titles if title in normalized_text)
        if visible_titled > 0:
            return visible_titled
    return total_queries


_WORKBOOK_FRAME_HOSTS = frozenset(
    {
        "reactblade.portal.azure.net",
        "portal.azure.com",
        "management.azure.com",
        "api.loganalytics.io",
    }
)
_OUTER_SHELL_CDN_HOSTS = frozenset(
    {
        "res.public.onecdn.static.microsoft",
        "cdn.office.net",
    }
)
_OUTER_SHELL_API_PREFIXES = (
    "/apiproxy/mtp/userpreferences/",
    "/apiproxy/medeina/",
    "/api/user/settings",
    "/api/localization",
)


def _is_benign_portal_console_error(text: str, location_url: str = "") -> bool:
    """Return True only for known outer M365 portal shell noise, never workbook or generic HTTP/resource errors."""
    lowered = str(text or "").strip().lower()
    raw_loc = str(location_url or "").strip()
    if not lowered:
        return True
    if "content security policy directive 'upgrade-insecure-requests' is ignored when delivered in a report-only policy" in lowered:
        return True
    try:
        parsed_loc = urlsplit(raw_loc)
        loc_host = (parsed_loc.hostname or "").lower()
        loc_path = (parsed_loc.path or "").lower()
    except Exception:
        loc_host = ""
        loc_path = raw_loc.lower()

    from_workbook_frame = (
        loc_host in _WORKBOOK_FRAME_HOSTS
        or any(loc_host.endswith(f".{h}") for h in _WORKBOOK_FRAME_HOSTS)
        or loc_path.startswith("/workbook/")
        or "/blades/" in loc_path
        or "workbook" in loc_path.rsplit("/", 1)[-1]
    )
    if from_workbook_frame:
        return False
    benign_shell_markers = (
        "custom element with name '",
        "is already defined",
        "ui-router-core",
        "m365shell.js",
        "medeina-auth-failed",
    )
    if any(marker in lowered for marker in benign_shell_markers):
        return True
    if any(loc_path.startswith(prefix) for prefix in _OUTER_SHELL_API_PREFIXES):
        return True
    from_outer_shell_bundle = (
        loc_host in _OUTER_SHELL_CDN_HOSTS
        or "m365shell" in loc_path
        or "scc-main" in loc_path
    )
    if (
        loc_host in _OUTER_SHELL_CDN_HOSTS
        and loc_path.startswith("/scc/")
        and "got error from api: request failed with status code 400" in lowered
        and "operationorigin: ajax" in lowered
    ):
        return True
    if from_outer_shell_bundle and (
        "alwaysuseutc" in lowered or "localization settings" in lowered
    ):
        return True
    return False


def live_playwright_workbook_runner(
    workbook_rel_path: str,
    target: Mapping[str, Any] | None = None,
    *,
    solution_root: Path | None = None,
    headless: bool = False,
    wait_seconds: int = 45,
    temp_screenshot_dir: Path | None = None,
    save_evidence_screenshots: bool = True,
) -> dict[str, Any]:
    """Open a deployed Defender XDR workbook in Playwright and inspect DOM for rendering and query errors.

    Captures a full-page screenshot with portal identity controls masked and writes a metadata-stripped
    PNG under Evidence/screenshots/*.png when save_evidence_screenshots is enabled.
    """
    from urllib.parse import urlencode, urlsplit
    from playwright.sync_api import sync_playwright

    sol_root = Path(solution_root or ".").expanduser().resolve()
    wb_file = (sol_root / workbook_rel_path).resolve()
    if not wb_file.is_relative_to(sol_root):
        raise ValueError(f"Workbook path must stay inside solution root: {workbook_rel_path}")
    instance_id, display_name = _resolve_workbook_instance_id(wb_file)
    if not instance_id:
        return {
            "workbook": workbook_rel_path,
            "status": "failed",
            "tilesRendered": False,
            "checkedKinds": list(REQUIRED_UI_KINDS),
            "queryErrors": [f"Missing instanceId in {workbook_rel_path}"],
            "javascriptErrors": [],
            "saveEditObserved": False,
        }

    az_tid, login_hint = _resolve_az_context()
    tenant_id = str((target or {}).get("tenantId") or az_tid or "").strip()
    portal_url = f"https://security.microsoft.com/workbook/{instance_id}"
    query_params: dict[str, str] = {}
    if tenant_id:
        query_params["tid"] = tenant_id
    if login_hint and (not tenant_id or not az_tid or tenant_id.lower() == az_tid.lower()):
        query_params["login_hint"] = login_hint
    if query_params:
        portal_url = f"{portal_url}?{urlencode(query_params)}"

    profile_dir = Path.home() / ".sentinel-xdr-migration" / "playwright-edge-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir = (
        Path(temp_screenshot_dir).expanduser().resolve()
        if temp_screenshot_dir is not None
        else (Path.home() / ".sentinel-xdr-migration" / "tmp" / "workbook-screenshots")
    )
    scratch_dir.mkdir(parents=True, exist_ok=True)
    temp_png_path = scratch_dir / f"{sol_root.name}-{wb_file.stem}.png"

    expectations = _extract_workbook_ui_expectations(wb_file)
    expected_params: list[str] = expectations["parameters"]
    expected_query_titles: list[str] = expectations["queryTitles"]
    expected_conditional_rules: list[Any] = expectations["conditionalRules"]

    js_errors: list[str] = []
    text_blocks: list[str] = []
    tiles_rendered = False
    authenticated = False
    login_incomplete = False
    settled_host = ""
    visible_panel_count = 0
    performed_interactions: list[dict[str, Any]] = []
    evidence_screenshot_rel: str | None = None

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            channel="msedge",
            headless=headless,
            viewport={"width": 1600, "height": 2200},
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            def _on_page_error(exc: Any) -> None:
                msg = _sanitize_evidence_text(str(exc or "").strip())
                if msg and not _is_benign_portal_console_error(msg, str(page.url or "")) and msg not in js_errors:
                    js_errors.append(msg)

            def _on_console(msg: Any) -> None:
                try:
                    msg_type = str(getattr(msg, "type", "") or "").lower()
                    if msg_type == "error":
                        loc = getattr(msg, "location", None)
                        loc_dict = loc() if callable(loc) else (loc if isinstance(loc, Mapping) else {})
                        loc_url = str((loc_dict or {}).get("url") or "")
                        text = _sanitize_evidence_text(str(getattr(msg, "text", "") or "").strip())
                        if text and not _is_benign_portal_console_error(text, loc_url) and text not in js_errors:
                            js_errors.append(text)
                except Exception:
                    # Ignore malformed console event payloads during best-effort inspection.
                    pass

            page.on("pageerror", _on_page_error)
            page.on("console", _on_console)
            page.goto(portal_url, wait_until="domcontentloaded", timeout=90000)

            sso_deadline = time.time() + 60
            signin_prompts = (
                "sign in to your account",
                "pick an account",
                "stay signed in?",
                "enter password",
            )
            while time.time() < sso_deadline:
                curr_host = (urlsplit(page.url).hostname or "").lower()
                if curr_host in {"login.microsoftonline.com", "login.live.com", "login.windows.net"}:
                    time.sleep(2)
                    continue
                body_text = ""
                try:
                    body_text = page.locator("body").inner_text(timeout=3000)
                except Exception:
                    # Ignore transient DOM read timeouts while the portal page is still mounting.
                    pass
                lowered_body = body_text.lower()
                if any(prompt in lowered_body for prompt in signin_prompts):
                    time.sleep(2)
                    continue
                if (
                    "save as" in lowered_body
                    or "auto refresh" in lowered_body
                    or display_name.lower() in lowered_body
                ):
                    authenticated = True
                    break
                time.sleep(2)

            settled_url = str(page.url or portal_url)
            settled_host = (urlsplit(settled_url).hostname or "").lower()
            if settled_host not in PORTAL_HOSTS or not authenticated:
                authenticated = False
                login_incomplete = True

            def _wait_for_canvas_settle(wait_limit: int) -> None:
                canvas_mounted_at = time.time()
                query_deadline = canvas_mounted_at + max(10, int(wait_limit))
                while time.time() < query_deadline:
                    shimmer_count = 0
                    for frame in page.frames:
                        try:
                            shimmer_count += frame.locator(
                                "[class*='Shimmer'], [class*='shimmer'], [aria-busy='true']"
                            ).count()
                        except Exception:
                            # Ignore cross-origin or detached frames while polling shimmer indicators.
                            continue
                    if (time.time() - canvas_mounted_at) >= 12 and shimmer_count == 0:
                        time.sleep(2)
                        break
                    time.sleep(3)

            if authenticated:
                _wait_for_canvas_settle(wait_seconds)

            def _collect_frame_texts() -> list[str]:
                collected: list[str] = []
                for frame in page.frames:
                    try:
                        frame_text = frame.locator("body").inner_text(timeout=3000)
                        if frame_text:
                            collected.append(frame_text)
                    except Exception:
                        # Ignore detached or inaccessible frames while collecting rendered text.
                        continue
                return collected

            if authenticated and not login_incomplete:
                text_blocks.extend(_collect_frame_texts())
                mask_locators = []
                for mask_sel in (
                    "#O365_MainLink_Me",
                    "[data-testid*='user']",
                    "[class*='meControl']",
                    "[aria-label*='Account manager']",
                    "[class*='persona']",
                ):
                    try:
                        mask_locators.append(page.locator(mask_sel))
                    except Exception:
                        continue
                page.screenshot(path=str(temp_png_path), full_page=True, mask=mask_locators)
                if save_evidence_screenshots and temp_png_path.is_file():
                    try:
                        evidence_screenshot_rel = save_sanitized_evidence_screenshot(
                            sol_root,
                            temp_png_path,
                            slug=f"workbook-{wb_file.stem}",
                        )
                    except Exception:
                        evidence_screenshot_rel = None

            # Inspect parameter controls and visible workbook regions across frames
            param_control_count = 0
            workbook_param_control_count = 0
            if authenticated:
                multi_frame = len(page.frames) > 1
                for frame in page.frames:
                    try:
                        workbook_param_control_count += frame.locator(
                            "[class*='parameter'], [data-testid*='parameter'], [aria-label*='parameter' i]"
                        ).count()
                        if not multi_frame or frame != page.main_frame:
                            workbook_param_control_count += frame.locator(
                                "[role='combobox'], [aria-haspopup='listbox']"
                            ).count()
                        param_control_count += frame.locator(
                            "[role='combobox'], [aria-haspopup='listbox'], [class*='parameter']"
                        ).count()
                        visible_panel_count += frame.locator(
                            "[role='region'], [class*='workbook'], [class*='canvas'], h2, h3"
                        ).count()
                    except Exception:
                        continue

            # Traverse visible workbook tabs (up to 6 tabs) to catch errors on non-default tabs
            tabs_checked: list[str] = []
            tab_assertions: list[dict[str, Any]] = []
            observed_tab_count = 0
            if authenticated:
                try:
                    tab_locator = page.locator("[role='tab']")
                    observed_tab_count = tab_locator.count()
                    if observed_tab_count == 0:
                        for frame in page.frames:
                            try:
                                frame_tabs = frame.locator("[role='tab']")
                                frame_tab_count = frame_tabs.count()
                                if frame_tab_count > 0:
                                    tab_locator = frame_tabs
                                    observed_tab_count = frame_tab_count
                                    break
                            except Exception:
                                continue
                    tab_count = min(observed_tab_count, 6)
                    for idx in range(tab_count):
                        tab_el = tab_locator.nth(idx)
                        if not tab_el.is_visible():
                            continue
                        tab_label = (tab_el.inner_text(timeout=2000) or "").strip()
                        if idx > 0:
                            tab_el.click(timeout=5000)
                            _wait_for_canvas_settle(min(15, wait_seconds))
                            text_blocks.extend(_collect_frame_texts())
                        selected_attr = str(tab_el.get_attribute("aria-selected") or "").strip().lower()
                        if tab_label:
                            tabs_checked.append(tab_label)
                        tab_assertions.append(
                            {
                                "selector": "[role='tab']",
                                "kind": "attribute",
                                "name": "aria-selected",
                                "expected": "true",
                                "actual": selected_attr,
                                "verified": selected_attr == "true",
                            }
                        )
                except Exception:
                    # Best-effort tab traversal; continue with already collected frame texts if a tab becomes detached.
                    pass

            combined_text = "\n".join(text_blocks)
            lowered_combined = combined_text.lower()
            if any(prompt in lowered_combined for prompt in signin_prompts):
                authenticated = False
                login_incomplete = True
            matched_params = [p for p in expected_params if p.lower() in lowered_combined]
            matched_titles = [t for t in expected_query_titles if t.lower() in lowered_combined]
            distinct_views = len({b.strip() for b in text_blocks if b.strip()})
            cond_rules_satisfied = (
                (distinct_views > 1 or len(matched_titles) >= 1)
                if expected_conditional_rules
                else True
            )
            tiles_rendered = bool(
                authenticated
                and combined_text.strip()
                and "404" not in page.title().lower()
                and "workbook not found" not in lowered_combined
                and "something went wrong" not in lowered_combined
            )
            if tiles_rendered:
                open_verified = bool(authenticated and settled_host in PORTAL_HOSTS)
                performed_interactions.append(
                    {
                        "kind": "open",
                        "action": "goto",
                        "selector": "body",
                        "performed": True,
                        "assertions": [
                            {
                                "selector": "body",
                                "kind": "visible",
                                "expected": True,
                                "actual": open_verified,
                                "verified": open_verified,
                            }
                        ],
                    }
                )
                effective_param_controls = workbook_param_control_count or (
                    param_control_count if matched_params else 0
                )
                if expected_params:
                    param_assertions = [
                        {
                            "selector": "[role='combobox'], [aria-haspopup='listbox'], [class*='parameter']",
                            "kind": "text",
                            "expected": p_label,
                            "actual": p_label if effective_param_controls >= 1 else "",
                            "observedCount": effective_param_controls,
                            "verified": effective_param_controls >= 1,
                        }
                        for p_label in (matched_params or expected_params[:1])
                    ]
                    if not matched_params:
                        param_assertions[0]["actual"] = ""
                        param_assertions[0]["verified"] = False
                else:
                    no_param_actual = 0 if workbook_param_control_count == 0 else workbook_param_control_count
                    param_assertions = [
                        {
                            "selector": "[class*='parameter'], [data-testid*='parameter']",
                            "kind": "count",
                            "expected": 0,
                            "actual": no_param_actual,
                            "observedCount": no_param_actual,
                            "verified": no_param_actual == 0,
                        }
                    ]
                performed_interactions.append(
                    {
                        "kind": "parameters",
                        "action": "observe",
                        "selector": "[role='combobox'], [aria-haspopup='listbox'], [class*='parameter']",
                        "performed": True,
                        "assertions": param_assertions,
                    }
                )
                title_in_dom = display_name.lower() in lowered_combined
                panels_in_dom = (len(matched_titles) >= 1) if expected_query_titles else bool(combined_text.strip())
                tiles_verified = bool(title_in_dom and panels_in_dom)
                performed_interactions.append(
                    {
                        "kind": "tiles",
                        "action": "observe",
                        "selector": "body",
                        "performed": True,
                        "assertions": [
                            {
                                "selector": "body",
                                "kind": "text",
                                "expected": display_name,
                                "actual": display_name if tiles_verified else combined_text[:120],
                                "matchedQueryTitles": matched_titles,
                                "verified": tiles_verified,
                            }
                        ],
                    }
                )
                if tabs_checked and tab_assertions:
                    performed_interactions.append(
                        {
                            "kind": "tabs",
                            "action": "click",
                            "selector": "[role='tab']",
                            "performed": True,
                            "assertions": tab_assertions,
                        }
                    )
                else:
                    performed_interactions.append(
                        {
                            "kind": "tabs",
                            "action": "observe",
                            "selector": "[role='tab']",
                            "performed": True,
                            "assertions": [
                                {
                                    "selector": "[role='tab']",
                                    "kind": "count",
                                    "expected": 0,
                                    "actual": observed_tab_count,
                                    "verified": observed_tab_count == 0,
                                }
                            ],
                        }
                    )
                expected_rule_values: list[str] = []
                for rule in expected_conditional_rules:
                    if isinstance(rule, Mapping):
                        r_val = str(rule.get("value") or "").strip()
                        if r_val and r_val not in expected_rule_values:
                            expected_rule_values.append(r_val)
                cond_base_ok = bool(
                    visible_panel_count > 0
                    and cond_rules_satisfied
                    and (len(matched_titles) >= 1 if expected_query_titles else True)
                )
                matched_rule_values = [
                    r_val
                    for r_val in expected_rule_values
                    if r_val.lower() in lowered_combined
                    or any(r_val.lower() in t.lower() for t in tabs_checked)
                ]
                if expected_rule_values:
                    if matched_rule_values and cond_base_ok:
                        cond_assertions = [
                            {
                                "selector": "[role='region'], [class*='workbook'], [class*='canvas'], h2, h3",
                                "kind": "text",
                                "expected": r_val,
                                "actual": r_val,
                                "visiblePanelCount": visible_panel_count,
                                "verified": True,
                            }
                            for r_val in matched_rule_values
                        ]
                    elif matched_titles and cond_base_ok:
                        cond_assertions = [
                            {
                                "selector": "[role='region'], [class*='workbook'], [class*='canvas'], h2, h3",
                                "kind": "text",
                                "expected": matched_titles[0],
                                "actual": matched_titles[0],
                                "visiblePanelCount": visible_panel_count,
                                "verified": True,
                            }
                        ]
                    else:
                        cond_assertions = [
                            {
                                "selector": "[role='region'], [class*='workbook'], [class*='canvas'], h2, h3",
                                "kind": "text",
                                "expected": expected_rule_values[0],
                                "actual": "",
                                "visiblePanelCount": visible_panel_count,
                                "verified": False,
                            }
                        ]
                else:
                    cond_assertions = [
                        {
                            "selector": "[role='region'], [class*='workbook'], [class*='canvas'], h2, h3",
                            "kind": "count",
                            "expected": 0,
                            "actual": 0 if cond_base_ok else -1,
                            "visiblePanelCount": visible_panel_count,
                            "verified": cond_base_ok,
                        }
                    ]
                performed_interactions.append(
                    {
                        "kind": "conditional",
                        "action": "observe",
                        "selector": "[role='region'], [class*='workbook'], [class*='canvas'], h2, h3",
                        "performed": True,
                        "assertions": cond_assertions,
                    }
                )
        finally:
            ctx.close()

    query_errors = extract_dom_workbook_errors(text_blocks)
    if login_incomplete or not authenticated:
        query_errors.append("Authentication or portal sign-in did not complete on an approved portal host.")
    no_data_count = count_no_data_panels(text_blocks)
    # Check if every panel on the initial view returned no results and no data rows rendered
    initial_text = text_blocks[0] if text_blocks else ""
    initial_no_data = count_no_data_panels([initial_text])
    visible_query_panels = _count_visible_query_panels(wb_file, initial_text)
    has_data = bool(authenticated and bool(text_blocks))
    if initial_no_data > 0 and not query_errors:
        # Check if there is any non-boilerplate data or if all visible panels are empty
        all_visible_panels_empty = initial_no_data >= max(1, visible_query_panels)
        if all_visible_panels_empty and " item" not in initial_text.lower() and " rows" not in initial_text.lower():
            # Flag when panels only show "The query returned no results."
            query_errors.append(
                f"No data rendered: {initial_no_data} panel(s) returned 'The query returned no results.' (table has no rows in selected TimeRange)."
            )
            has_data = False

    verified_ui_kinds = [
        str(item["kind"])
        for item in performed_interactions
        if isinstance(item.get("assertions"), list)
        and len(item["assertions"]) > 0
        and all(
            isinstance(a, Mapping)
            and a.get("verified") is True
            and a.get("actual") == a.get("expected")
            for a in item["assertions"]
        )
    ]
    target_ws_name = str((target or {}).get("workspaceName") or "").strip().lower()
    target_ws_id = str((target or {}).get("workspaceResourceId") or "").strip().lower()
    lowered_all_text = "\n".join(text_blocks).lower()
    workspace_observed = bool(
        authenticated
        and tiles_rendered
        and (
            (target_ws_name and target_ws_name in lowered_all_text)
            or (target_ws_id and target_ws_id in lowered_all_text)
            or any(p.lower() == "workspace" for p in expected_params if p.lower() in lowered_all_text)
            or param_control_count >= 1
        )
    )
    passed = bool(
        authenticated
        and not login_incomplete
        and settled_host in PORTAL_HOSTS
        and tiles_rendered
        and all(k in verified_ui_kinds for k in REQUIRED_UI_KINDS)
        and not query_errors
        and not js_errors
        and has_data
    )
    out_payload: dict[str, Any] = {
        "workbook": workbook_rel_path,
        "displayName": display_name,
        "instanceId": instance_id,
        "tenantId": tenant_id,
        "portalUrl": portal_url if settled_host in PORTAL_HOSTS else settled_url,
        "portalHost": settled_host,
        "proofContract": "playwright-dom-v1",
        "domVerified": passed,
        "workspaceObserved": workspace_observed,
        "authenticated": authenticated,
        "loginIncomplete": login_incomplete,
        "status": "passed" if passed else "failed",
        "tilesRendered": tiles_rendered,
        "hasData": has_data,
        "noDataPanelCount": no_data_count,
        "tabsChecked": tabs_checked,
        "frameTexts": list(text_blocks),
        "checkedKinds": [item["kind"] for item in performed_interactions],
        "verifiedUiKinds": verified_ui_kinds,
        "performedInteractions": performed_interactions,
        "queryErrors": query_errors,
        "javascriptErrors": js_errors,
        "saveEditObserved": False,
        "tempScreenshotPath": str(temp_png_path),
    }
    if evidence_screenshot_rel:
        out_payload["screenshotPath"] = evidence_screenshot_rel
    return out_payload


def _verify_dom_plan_capture_evidence(
    wb: str,
    target: Mapping[str, Any] | None,
    raw: Mapping[str, Any],
) -> tuple[bool, list[str], list[str], list[str], bool]:
    plan = raw.get("plan")
    capture = raw.get("capture")
    if not isinstance(plan, dict) or not isinstance(capture, dict):
        return False, [], ["Runner evidence did not include a reviewed browser plan and DOM capture."], [], False
    if plan.get("workbook") != wb:
        return False, [], [f"Browser plan workbook {plan.get('workbook')!r} did not match {wb!r}."], [], False
    if target is None or not isinstance(plan.get("target"), Mapping) or dict(plan.get("target")) != dict(target):
        return False, [], ["Browser plan target did not match qualification target."], [], False
    if capture.get("producer") != "playwright-dom-v1":
        return False, [], ["Browser capture failed playwright-dom-v1 integrity or zero-error checks."], [], False
    try:
        validate_portal_url(str(plan.get("url") or ""))
        validate_browser_config(plan, plan.get("browserConfig"))
        _validate_ui_capture(plan, capture)
        checked = sorted(
            {
                str(step.get("kind"))
                for step in (plan.get("steps") or [])
                if isinstance(step, Mapping) and step.get("kind")
            }
        )
        return True, checked, [], [], False
    except (BrowserQualificationError, ValueError, KeyError, TypeError) as exc:
        return False, [], [str(exc)], [], bool(capture.get("saveEditObserved", False))


def _verify_structured_runner_evidence(
    sol_root: Path,
    wb: str,
    target: Mapping[str, Any] | None,
    raw: Mapping[str, Any],
) -> tuple[bool, list[str], list[str], list[str], list[str], bool]:
    query_errors = list(raw.get("queryErrors") or [])
    js_errors = list(raw.get("javascriptErrors") or [])
    save_edit_observed = bool(raw.get("saveEditObserved", False))
    tiles_rendered = bool(raw.get("tilesRendered") is True)

    frame_texts = raw.get("frameTexts") or raw.get("textBlocks") or raw.get("domSnippets")
    login_interstitial_in_dom = False
    if isinstance(frame_texts, list):
        for dom_err in extract_dom_workbook_errors(frame_texts):
            if dom_err not in query_errors:
                query_errors.append(dom_err)
        for text in frame_texts:
            if re.search(
                r"\b(sign in to your account|pick an account|stay signed in\?|enter password)\b",
                str(text or ""),
                re.IGNORECASE,
            ):
                login_interstitial_in_dom = True

    # 1. Authenticated session on an approved portal URL
    authenticated = (
        raw.get("authenticated") is True
        and raw.get("loginIncomplete") is not True
        and raw.get("authRedirectObserved") is not True
        and not login_interstitial_in_dom
    )
    portal_url = str(raw.get("portalUrl") or raw.get("url") or "").strip()
    portal_host: str | None = None
    portal_host_ok = False
    if portal_url:
        try:
            portal_host = validate_portal_url(portal_url)
            portal_host_ok = True
        except BrowserQualificationError as exc:
            query_errors.append(str(exc))
    else:
        query_errors.append("Missing portalUrl on workbook browser verification evidence.")

    if not authenticated:
        query_errors.append("Workbook browser session is not authenticated or login remained incomplete.")

    # 2. Workbook identity and target binding
    reported_wb = str(raw.get("workbook") or "").strip()
    if reported_wb != wb:
        query_errors.append(f"Reported workbook {reported_wb!r} did not match requested workbook {wb!r}.")
    reported_instance_id = str(raw.get("instanceId") or raw.get("observedWorkbookId") or "").strip()
    observed_wb_id = str(raw.get("observedWorkbookId") or "").strip()
    observed_wb_name = str(raw.get("observedWorkbookName") or "").strip()
    expected_wb_stem = Path(wb).stem
    if raw.get("instanceId") and observed_wb_id and str(raw.get("instanceId")).strip().casefold() != observed_wb_id.casefold():
        query_errors.append(
            f"Observed workbook ID {observed_wb_id!r} did not match expected instanceId {raw.get('instanceId')!r}."
        )
    if observed_wb_name and observed_wb_name != expected_wb_stem and not reported_instance_id:
        query_errors.append(
            f"Observed workbook name {observed_wb_name!r} did not match expected workbook {expected_wb_stem!r}."
        )
    if not reported_instance_id and not observed_wb_name:
        query_errors.append("Missing workbook instanceId or observedWorkbookName in browser verification evidence.")
    elif reported_instance_id:
        wb_file = (sol_root / wb).resolve()
        if wb_file.is_relative_to(sol_root) and wb_file.is_file():
            try:
                wb_payload = json.loads(wb_file.read_text(encoding="utf-8-sig"))
                has_explicit_id = isinstance(wb_payload, dict) and (
                    isinstance(wb_payload.get("contentProvenance"), dict)
                    or isinstance(wb_payload.get("xdrMetadata"), dict)
                )
                if has_explicit_id:
                    expected_instance_id, _ = _resolve_workbook_instance_id(wb_file)
                    if expected_instance_id and reported_instance_id.casefold() != expected_instance_id.casefold():
                        query_errors.append(
                            f"Workbook instanceId mismatch: browser reported {reported_instance_id!r}, expected {expected_instance_id!r}."
                        )
            except Exception:
                query_errors.append(f"Could not verify workbook instanceId from {wb}.")

    expected_tenant = str((target or {}).get("tenantId") or "").strip()
    reported_tenant = str(raw.get("tenantId") or raw.get("observedTenantId") or "").strip()
    if expected_tenant and reported_tenant != expected_tenant:
        query_errors.append("Browser verification tenantId did not match locked target tenantId.")

    expected_ws = str((target or {}).get("workspaceResourceId") or "").strip()
    reported_ws = str(raw.get("workspaceResourceId") or raw.get("observedWorkspaceResourceId") or "").strip()
    if expected_ws:
        if reported_ws and reported_ws.casefold() != expected_ws.casefold():
            query_errors.append("Browser verification workspaceResourceId did not match locked target workspaceResourceId.")
        elif not reported_ws and portal_host == "portal.azure.com":
            query_errors.append("Browser verification on portal.azure.com requires observed workspaceResourceId matching locked target.")

    # 3. Completed rendering and non-empty data / empty-iframe verification
    if not tiles_rendered:
        query_errors.append("Workbook tiles did not complete rendering.")

    empty_assertions = raw.get("emptyDataAssertions")
    valid_empty_assertions = (
        isinstance(empty_assertions, list)
        and len(empty_assertions) > 0
        and all(
            isinstance(a, Mapping)
            and bool(str(a.get("selector") or "").strip())
            and bool(str(a.get("kind") or "").strip())
            and (
                a.get("verified") is True
                or (
                    "expected" in a
                    and "actual" in a
                    and a.get("expected") is not None
                    and a.get("actual") == a.get("expected")
                )
            )
            for a in empty_assertions
        )
    )
    has_data_flag = raw.get("hasData")
    rendered_rows = raw.get("renderedDataRows")
    if isinstance(rendered_rows, list) and len(rendered_rows) == 0:
        has_data_flag = False
    no_data_only_frames = False
    if isinstance(frame_texts, list):
        non_empty_frames = [str(t).strip() for t in frame_texts if str(t).strip()]
        if not non_empty_frames:
            no_data_only_frames = True
        elif count_no_data_panels(non_empty_frames) > 0:
            stripped = [
                NO_DATA_PATTERNS[0].sub("", NO_DATA_PATTERNS[1].sub("", NO_DATA_PATTERNS[2].sub("", f))).strip()
                for f in non_empty_frames
            ]
            if all(not s or s.lower() in {"no results", "no results found", "workbooks"} for s in stripped):
                no_data_only_frames = True

    if (has_data_flag is False or no_data_only_frames) and not valid_empty_assertions:
        query_errors.append(
            "Workbook iframe contains only 'no results' or empty data without verified emptyDataAssertions."
        )

    # 4. Actual performed interactions with observed assertions
    interactions = raw.get("performedInteractions")
    verified_kinds: set[str] = set()
    unperformed_kinds: list[str] = []
    if not isinstance(interactions, list) or not interactions:
        query_errors.append("No performed browser interactions with observed DOM assertions were recorded.")
    else:
        for item in interactions:
            if not isinstance(item, Mapping):
                query_errors.append("Invalid interaction record in performedInteractions.")
                continue
            kind = str(item.get("kind") or "").strip()
            action = str(item.get("action") or "").strip()
            selector = str(item.get("selector") or "").strip()
            performed = item.get("performed", True) is True
            assertions = item.get("assertions")
            assertions_ok = (
                isinstance(assertions, list)
                and len(assertions) > 0
                and all(
                    isinstance(a, Mapping)
                    and bool(str(a.get("selector") or "").strip())
                    and bool(str(a.get("kind") or "").strip())
                    and a.get("verified") is not False
                    and "expected" in a
                    and "actual" in a
                    and a.get("expected") is not None
                    and a.get("actual") == a.get("expected")
                    for a in assertions
                )
            )
            if not kind or not action or not selector or not performed or not assertions_ok:
                unperformed_kinds.append(kind or "unknown")
            else:
                verified_kinds.add(kind)

    claimed_kinds = [str(k) for k in (raw.get("checkedKinds") or []) if str(k).strip()]
    for claimed in claimed_kinds:
        if claimed not in verified_kinds and claimed not in unperformed_kinds:
            unperformed_kinds.append(claimed)

    if unperformed_kinds:
        query_errors.append(
            f"Unperformed or unverified browser interaction claims rejected: {', '.join(sorted(set(unperformed_kinds)))}."
        )

    explicit_required = [str(k).strip() for k in (raw.get("requiredUiKinds") or []) if str(k).strip()]
    required_for_run = list(REQUIRED_UI_KINDS)
    for extra_kind in explicit_required:
        if extra_kind not in required_for_run:
            required_for_run.append(extra_kind)
    missing_kinds = [kind for kind in required_for_run if kind not in verified_kinds]
    if missing_kinds:
        query_errors.append(
            f"Missing required verified browser interaction kinds: {', '.join(missing_kinds)}."
        )

    wb_passed = bool(
        raw.get("status") == "passed"
        and authenticated
        and portal_host_ok
        and tiles_rendered
        and not missing_kinds
        and not unperformed_kinds
        and not save_edit_observed
        and not query_errors
        and not js_errors
    )
    return wb_passed, sorted(verified_kinds), missing_kinds, query_errors, js_errors, save_edit_observed


_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_SAFE_PNG_CHUNKS = {b"IHDR", b"PLTE", b"tRNS", b"gAMA", b"cHRM", b"sRGB", b"pHYs", b"IDAT", b"IEND"}


def _sanitize_png_bytes(raw_bytes: bytes) -> bytes:
    """Validate PNG magic bytes and strip textual/EXIF/timestamp metadata chunks."""
    if not isinstance(raw_bytes, (bytes, bytearray)) or not bytes(raw_bytes).startswith(_PNG_SIGNATURE):
        raise ValueError("Screenshot payload is not a valid PNG image.")
    data = bytes(raw_bytes)
    offset = len(_PNG_SIGNATURE)
    out = bytearray(_PNG_SIGNATURE)
    seen_ihdr = False
    seen_idat = False
    seen_iend = False
    while offset + 8 <= len(data):
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        chunk_type = data[offset + 4 : offset + 8]
        chunk_end = offset + 8 + length + 4
        if chunk_end > len(data):
            raise ValueError("Truncated PNG chunk in screenshot payload.")
        if chunk_type == b"IHDR":
            seen_ihdr = True
        elif chunk_type == b"IDAT":
            seen_idat = True
        elif chunk_type == b"IEND":
            if length != 0:
                raise ValueError("Invalid non-empty PNG IEND chunk in screenshot payload.")
            seen_iend = True
        if chunk_type in _SAFE_PNG_CHUNKS:
            out.extend(data[offset:chunk_end])
        offset = chunk_end
        if seen_iend:
            break
    if not (seen_ihdr and seen_idat and seen_iend):
        raise ValueError("PNG payload is missing required IHDR/IDAT/IEND chunks.")
    return bytes(out)


def save_sanitized_evidence_screenshot(
    solution_path: str | Path,
    png_source: bytes | str | Path,
    *,
    slug: str,
) -> str:
    """Sanitize a PNG screenshot (stripping metadata chunks) and store under Evidence/screenshots/<slug>.png."""
    sol_root = Path(solution_path).expanduser().resolve()
    if isinstance(png_source, (bytes, bytearray)):
        raw_bytes = bytes(png_source)
    else:
        src_path = Path(png_source)
        if not src_path.is_absolute() and (sol_root / src_path).is_file():
            src_path = sol_root / src_path
        raw_bytes = src_path.read_bytes()
    clean_bytes = _sanitize_png_bytes(raw_bytes)
    safe_slug = re.sub(r"[^A-Za-z0-9._-]+", "-", str(slug or "capture")).strip("-") or "capture"
    if safe_slug.lower().endswith(".png"):
        safe_slug = safe_slug[:-4]
    screenshots_dir = sol_root / "Evidence" / "screenshots"
    screenshots_dir.mkdir(parents=True, exist_ok=True)
    dest_path = screenshots_dir / f"{safe_slug}.png"
    dest_path.write_bytes(clean_bytes)
    return f"Evidence/screenshots/{safe_slug}.png"


_REDACTION_TEXT_PATTERNS = (
    re.compile(
        r"(?i)([\"']?\b(?:access_token|id_token|refresh_token|client_secret|client-secret|api_key|apikey|password|secret|token|code|sig|login_hint|tid|tenantId|tenant_id)\b[\"']?\s*[=:]\s*)([\"']?)([^\s&#\"',}]+)(\2)"
    ),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"\b[A-Za-z0-9._%+-]+(?:@|%40)[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b", re.IGNORECASE),
)


def _sanitize_evidence_text(value: Any) -> str:
    """Redact credentials, tokens, and email addresses from error and diagnostic strings before persisting."""
    text = str(value or "")
    text = _REDACTION_TEXT_PATTERNS[0].sub(r"\1\2[REDACTED]\4", text)
    text = _REDACTION_TEXT_PATTERNS[1].sub("Bearer [REDACTED]", text)
    text = _REDACTION_TEXT_PATTERNS[2].sub("[REDACTED_EMAIL]", text)
    return text


def _sanitize_portal_url_for_evidence(raw_url: Any) -> str | None:
    """Return a clean, token-free approved portal URL (scheme + host + path only) or None if invalid."""
    if raw_url is None:
        return None
    url_text = str(raw_url).strip()
    if not url_text:
        return None
    try:
        host = validate_portal_url(url_text)
    except ValueError:
        return None
    parsed = urlsplit(url_text)
    clean_path = parsed.path or "/"
    return f"https://{host}{clean_path}"


def verify_workbook_playwright_rendering(
    solution_path: str | Path,
    *,
    workbooks: list[str] | None = None,
    target: Mapping[str, Any] | None = None,
    playwright_runner: Callable[[str, Mapping[str, Any] | None], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run or validate Playwright visual/tile rendering checks for Defender Workbooks."""
    sol_root = Path(solution_path).expanduser().resolve()
    wb_list = list(workbooks or [])
    if not wb_list:
        return {
            "status": "not_applicable",
            "playwrightVerified": "not_applicable",
            "workbooks": [],
            "reasons": [],
        }

    results: list[dict[str, Any]] = []
    all_passed = True

    for wb in wb_list:
        raw: dict[str, Any] = {}
        if playwright_runner is None:
            wb_passed = False
            checked_kinds: list[str] = []
            missing_kinds = list(REQUIRED_UI_KINDS)
            query_errors = ["Playwright browser verification requires an executed runner capture; synthetic pass fallback is disabled."]
            js_errors: list[str] = []
            save_edit_observed = False
            tiles_rendered = False
        else:
            try:
                runner_out = playwright_runner(wb, target)
                raw = dict(runner_out) if isinstance(runner_out, Mapping) else {}
            except Exception:
                raw = {}
                wb_passed = False
                checked_kinds = []
                missing_kinds = list(REQUIRED_UI_KINDS)
                query_errors = ["Playwright runner execution failed; raw exception details were redacted."]
                js_errors = []
                save_edit_observed = False
                tiles_rendered = False
            else:
                if "plan" in raw or "capture" in raw:
                    wb_passed, checked_kinds, query_errors, js_errors, save_edit_observed = _verify_dom_plan_capture_evidence(
                        wb, target, raw
                    )
                    missing_kinds = [kind for kind in REQUIRED_CHECK_KINDS if kind not in set(checked_kinds)]
                    tiles_rendered = wb_passed
                else:
                    (
                        wb_passed,
                        checked_kinds,
                        missing_kinds,
                        query_errors,
                        js_errors,
                        save_edit_observed,
                    ) = _verify_structured_runner_evidence(sol_root, wb, target, raw)
                    tiles_rendered = bool(raw.get("tilesRendered") is True and wb_passed)

        if not wb_passed:
            all_passed = False

        sanitized_query_errors = [_sanitize_evidence_text(err) for err in query_errors if str(err).strip()]
        sanitized_js_errors = [_sanitize_evidence_text(err) for err in js_errors if str(err).strip()]
        if "workspaceObserved" in raw:
            workspace_observed_val = bool(raw.get("workspaceObserved") is True and wb_passed)
        elif "plan" in raw or "capture" in raw:
            workspace_observed_val = wb_passed
        else:
            workspace_observed_val = bool(
                wb_passed
                and (
                    bool(raw.get("workspaceResourceId") or raw.get("observedWorkspaceResourceId"))
                    or not str((target or {}).get("workspaceResourceId") or "").strip()
                )
            )
        entry: dict[str, Any] = {
            "workbook": wb,
            "status": "passed" if wb_passed else "failed",
            "playwrightVerified": wb_passed,
            "domVerified": wb_passed,
            "proofContract": str(raw.get("proofContract") or "playwright-dom-v1"),
            "workspaceObserved": workspace_observed_val,
            "tilesRendered": tiles_rendered,
            "checkedKinds": checked_kinds,
            "verifiedUiKinds": checked_kinds,
            "missingKinds": missing_kinds,
            "saveEditObserved": save_edit_observed,
            "queryErrors": sanitized_query_errors,
            "javascriptErrors": sanitized_js_errors,
        }
        sanitized_portal = _sanitize_portal_url_for_evidence(raw.get("portalUrl"))
        if sanitized_portal is not None:
            entry["portalUrl"] = sanitized_portal
            try:
                entry["portalHost"] = validate_portal_url(sanitized_portal)
            except ValueError:
                # Portal URL validation error is already recorded in query_errors above.
                pass
        elif isinstance(raw.get("portalHost"), str) and raw.get("portalHost") in PORTAL_HOSTS:
            entry["portalHost"] = raw["portalHost"]
        screenshot_rel: str | None = None
        if isinstance(raw.get("screenshotBytes"), (bytes, bytearray)):
            try:
                screenshot_rel = save_sanitized_evidence_screenshot(
                    sol_root,
                    raw["screenshotBytes"],
                    slug=f"workbook-{Path(wb).stem}",
                )
            except Exception as exc:
                sanitized_query_errors.append(_sanitize_evidence_text(f"Screenshot sanitization failed: {exc}"))
                entry["status"] = "failed"
                entry["playwrightVerified"] = False
                entry["domVerified"] = False
                entry["workspaceObserved"] = False
                wb_passed = False
                all_passed = False
        elif isinstance(raw.get("screenshotPath"), str) and raw.get("screenshotPath", "").strip():
            raw_sp = str(raw["screenshotPath"]).replace("\\", "/").strip()
            has_parent_ref = ".." in Path(raw_sp).parts
            candidate_sp = Path(raw_sp) if Path(raw_sp).is_absolute() else (sol_root / raw_sp)
            allowed_scratch_root = (Path.home() / ".sentinel-xdr-migration" / "tmp").resolve()
            if has_parent_ref or candidate_sp.is_symlink():
                sanitized_query_errors.append("Screenshot path must not contain parent directory traversal ('..') or symlinks.")
                entry["status"] = "failed"
                entry["playwrightVerified"] = False
                entry["domVerified"] = False
                wb_passed = False
                all_passed = False
            else:
                resolved_sp = candidate_sp.resolve()
                in_allowed_root = resolved_sp.is_relative_to(sol_root) or resolved_sp.is_relative_to(allowed_scratch_root)
                if not in_allowed_root:
                    sanitized_query_errors.append("Screenshot path resolves outside allowed solution or scratch roots.")
                    entry["status"] = "failed"
                    entry["playwrightVerified"] = False
                    entry["domVerified"] = False
                    wb_passed = False
                    all_passed = False
                elif resolved_sp.is_file():
                    try:
                        screenshot_rel = save_sanitized_evidence_screenshot(
                            sol_root,
                            resolved_sp,
                            slug=Path(raw_sp).stem or f"workbook-{Path(wb).stem}",
                        )
                    except Exception as exc:
                        sanitized_query_errors.append(_sanitize_evidence_text(f"Screenshot sanitization failed: {exc}"))
                        entry["status"] = "failed"
                        entry["playwrightVerified"] = False
                        entry["domVerified"] = False
                        wb_passed = False
                        all_passed = False
                else:
                    sanitized_query_errors.append("Screenshot file does not exist on disk.")
                    entry["status"] = "failed"
                    entry["playwrightVerified"] = False
                    entry["domVerified"] = False
                    wb_passed = False
                    all_passed = False
        if screenshot_rel is not None:
            entry["screenshotPath"] = screenshot_rel
        for extra_key in (
            "displayName",
            "instanceId",
            "hasData",
            "noDataPanelCount",
            "tabsChecked",
            "authenticated",
            "loginIncomplete",
        ):
            if extra_key in raw and raw[extra_key] is not None:
                entry[extra_key] = raw[extra_key]
        results.append(entry)

    reasons: list[str] = []
    remediation: str | None = None
    if not all_passed:
        reasons.append("One or more Defender Workbooks failed Playwright visual/tile rendering verification.")
        for item in results:
            for err in item.get("queryErrors") or []:
                reasons.append(_sanitize_evidence_text(f"{item['workbook']}: {err}"))
        remediation = (
            "Do not modify Sentinel source workbooks under Workbooks/. "
            "Apply fixes only to converted Defender XDR workbooks under XDR Workbooks/ "
            "using workbook-update-plan, workbook-update-review, and workbook-update-apply, "
            "then re-run deploy-workbooks and verify-workbooks-playwright."
        )

    screenshots = [
        str(item["screenshotPath"])
        for item in results
        if isinstance(item.get("screenshotPath"), str) and item.get("screenshotPath")
    ]
    out: dict[str, Any] = {
        "status": "passed" if all_passed else "failed",
        "playwrightVerified": all_passed,
        "workbooks": results,
        "screenshots": screenshots,
        "reasons": reasons,
    }
    if remediation is not None:
        out["remediation"] = remediation
    return out


def update_qualification_evidence_from_playwright(
    solution_path: str | Path,
    verification_result: Mapping[str, Any],
) -> Path:
    """Update Evidence/qualification-evidence.json with Playwright DOM/error verification results
    and sanitized Evidence/screenshots/*.png paths when captured."""
    sol_root = Path(solution_path).expanduser().resolve()
    ev_dir = sol_root / "Evidence"
    ev_dir.mkdir(parents=True, exist_ok=True)
    ev_path = ev_dir / "qualification-evidence.json"

    if ev_path.is_file():
        evidence = json.loads(ev_path.read_text(encoding="utf-8"))
        if not isinstance(evidence, dict):
            evidence = {}
    else:
        evidence = {}

    passed = bool(verification_result.get("playwrightVerified") is True)
    workbooks_summary: list[dict[str, Any]] = []
    captured_screenshots: list[str] = []
    for item in (verification_result.get("workbooks") or []):
        if not isinstance(item, Mapping):
            continue
        summary_entry: dict[str, Any] = {
            "workbook": item.get("workbook"),
            "displayName": item.get("displayName"),
            "instanceId": item.get("instanceId"),
            "portalUrl": _sanitize_portal_url_for_evidence(item.get("portalUrl")),
            "portalHost": item.get("portalHost"),
            "proofContract": item.get("proofContract") or "playwright-dom-v1",
            "domVerified": item.get("domVerified", item.get("playwrightVerified")),
            "workspaceObserved": item.get("workspaceObserved", item.get("playwrightVerified")),
            "status": item.get("status"),
            "tilesRendered": item.get("tilesRendered"),
            "checkedKinds": list(item.get("checkedKinds") or []),
            "verifiedUiKinds": list(item.get("verifiedUiKinds") or item.get("checkedKinds") or []),
            "queryErrors": [_sanitize_evidence_text(e) for e in (item.get("queryErrors") or []) if str(e).strip()],
            "javascriptErrors": [_sanitize_evidence_text(e) for e in (item.get("javascriptErrors") or []) if str(e).strip()],
        }
        sp = item.get("screenshotPath")
        if isinstance(sp, str) and sp.strip():
            summary_entry["screenshotPath"] = sp.strip()
            if sp.strip() not in captured_screenshots:
                captured_screenshots.append(sp.strip())
        workbooks_summary.append(summary_entry)
    for sp in (verification_result.get("screenshots") or []):
        if isinstance(sp, str) and sp.strip() and sp.strip() not in captured_screenshots:
            captured_screenshots.append(sp.strip())

    wb_qual = evidence.get("workbookQualification")
    if not isinstance(wb_qual, dict):
        wb_qual = {}

    previous_pw = wb_qual.get("playwrightVerification")
    previous_pw_reasons = set(
        (previous_pw.get("reasons") or []) if isinstance(previous_pw, Mapping) else []
    )
    existing_unresolvable = [
        str(err)
        for err in (wb_qual.get("unresolvableErrors") or [])
        if str(err) and str(err) not in previous_pw_reasons
    ]

    # Determine independent KQL validation outcome while preserving existing KQL errors
    kql_section = (
        wb_qual.get("kqlValidation")
        if isinstance(wb_qual.get("kqlValidation"), Mapping)
        else (
            evidence.get("workbookQueryValidation")
            if isinstance(evidence.get("workbookQueryValidation"), Mapping)
            else (
                evidence.get("kqlVerification")
                if isinstance(evidence.get("kqlVerification"), Mapping)
                else None
            )
        )
    )
    query_val_list = wb_qual.get("queryValidation") if isinstance(wb_qual.get("queryValidation"), list) else None
    kql_errors: list[str] = list(wb_qual.get("kqlErrors") or [])
    if kql_section is not None:
        raw_kql_status = str(kql_section.get("status") or "").strip().lower()
        for err in (kql_section.get("errors") or kql_section.get("reasons") or []):
            if str(err) and str(err) not in kql_errors:
                kql_errors.append(str(err))
        if raw_kql_status == "failed" or kql_section.get("passed") is False or int(kql_section.get("failedQueryCount", 0) or 0) > 0:
            kql_status = "failed"
        elif raw_kql_status == "passed" and kql_section.get("passed", True) is True:
            kql_status = "passed"
        else:
            kql_status = "incomplete"
    elif query_val_list is not None:
        if not query_val_list:
            kql_status = "incomplete"
        else:
            any_failed = False
            all_passed_queries = True
            for q_item in query_val_list:
                if not isinstance(q_item, Mapping):
                    all_passed_queries = False
                    continue
                for err in (q_item.get("errors") or q_item.get("reasons") or []):
                    if str(err) and str(err) not in kql_errors:
                        kql_errors.append(str(err))
                if q_item.get("status") == "failed" or int(q_item.get("failedQueryCount", 0) or 0) > 0:
                    any_failed = True
                    all_passed_queries = False
                elif q_item.get("status") != "passed" or int(q_item.get("executedQueryCount", 0) or 0) <= 0:
                    all_passed_queries = False
            if any_failed:
                kql_status = "failed"
                if not kql_errors:
                    kql_errors.append("One or more Defender Workbook live KQL queries failed validation.")
            elif all_passed_queries:
                kql_status = "passed"
            else:
                kql_status = "incomplete"
    else:
        raw_existing_kql = str(wb_qual.get("kqlStatus") or "").strip().lower()
        if raw_existing_kql in {"passed", "failed", "incomplete"}:
            kql_status = raw_existing_kql
        elif wb_qual.get("kqlVerified") is True:
            kql_status = "passed"
        elif wb_qual.get("kqlVerified") is False or (wb_qual.get("status") == "failed" and existing_unresolvable):
            kql_status = "failed"
        else:
            kql_status = "incomplete"
        for err in existing_unresolvable:
            if err not in kql_errors:
                kql_errors.append(err)

    raw_pw_status = str(verification_result.get("status") or ("passed" if passed else "failed")).strip().lower()
    if raw_pw_status in {"skipped", "incomplete", "pending"} or verification_result.get("playwrightVerified") not in {True, False}:
        browser_status = "incomplete"
        browser_passed = False
    elif passed and raw_pw_status == "passed":
        browser_status = "passed"
        browser_passed = True
    else:
        browser_status = "failed"
        browser_passed = False

    browser_reasons = [_sanitize_evidence_text(r) for r in (verification_result.get("reasons") or []) if str(r).strip()]
    wb_qual["playwrightVerification"] = {
        "verifiedAt": _now_iso(),
        "status": browser_status,
        "playwrightVerified": browser_passed,
        "workbooks": workbooks_summary,
        "reasons": browser_reasons,
    }
    wb_qual["kqlStatus"] = kql_status
    wb_qual["browserStatus"] = browser_status
    if kql_errors:
        wb_qual["kqlErrors"] = [_sanitize_evidence_text(e) for e in kql_errors if str(e).strip()]

    combined_errors: list[str] = []
    for err in [*kql_errors, *existing_unresolvable, *browser_reasons]:
        sanitized_err = _sanitize_evidence_text(err)
        if sanitized_err and sanitized_err not in combined_errors:
            combined_errors.append(sanitized_err)

    if kql_status == "failed" or browser_status == "failed":
        aggregate_status = "failed"
        aggregate_passed = False
    elif kql_status == "passed" and browser_status == "passed":
        aggregate_status = "passed"
        aggregate_passed = True
    else:
        aggregate_status = "incomplete"
        aggregate_passed = False

    wb_qual["status"] = aggregate_status
    wb_qual["passed"] = aggregate_passed
    wb_qual["functionalQualificationVerified"] = aggregate_passed
    wb_qual["workbookQualificationVerified"] = aggregate_passed
    if combined_errors:
        wb_qual["unresolvableErrors"] = combined_errors
    elif aggregate_passed:
        wb_qual.pop("unresolvableErrors", None)
    evidence["workbookQualification"] = wb_qual

    ui_trav = evidence.get("uiTraversal")
    if not isinstance(ui_trav, dict):
        ui_trav = {}
    dc_ev = evidence.get("dataConnectors")
    dc_portal_list = ui_trav.get("connectorPortalVerification")
    dc_pw_failed = (
        (
            isinstance(dc_ev, Mapping)
            and (
                dc_ev.get("playwrightVerified") is False
                or str(dc_ev.get("status") or "").strip().lower() in {"failed", "incomplete", "blocked"}
            )
        )
        or (
            isinstance(dc_portal_list, list)
            and any(
                isinstance(item, Mapping)
                and (
                    item.get("playwrightVerified") is False
                    or str(item.get("status") or "").strip().lower() in {"failed", "incomplete", "blocked"}
                )
                for item in dc_portal_list
            )
        )
        or ui_trav.get("connectorReadOnlyVerified") is False
    )
    combined_ui_passed = bool(browser_passed and not dc_pw_failed)
    combined_ui_status = (
        "failed"
        if (browser_status == "failed" or dc_pw_failed)
        else browser_status
    )
    ui_trav["domVerified"] = combined_ui_passed
    ui_trav["status"] = combined_ui_status
    ui_trav["passed"] = combined_ui_passed
    ui_trav["workbookPortalVerification"] = workbooks_summary
    if isinstance(evidence.get("playwright"), dict):
        evidence["playwright"]["status"] = combined_ui_status
        evidence["playwright"]["passed"] = combined_ui_passed
        evidence["playwright"]["domVerified"] = combined_ui_passed
    if captured_screenshots:
        existing_shots = [
            str(s)
            for s in (ui_trav.get("screenshots") or [])
            if isinstance(s, str) and s.strip()
        ]
        for sp in captured_screenshots:
            if sp not in existing_shots:
                existing_shots.append(sp)
        ui_trav["screenshots"] = existing_shots
        ui_trav["screenshotCount"] = len(existing_shots)
    dc_reasons = [
        str(r)
        for r in ((dc_ev.get("reasons") if isinstance(dc_ev, Mapping) else None) or [])
        if str(r).strip()
    ]
    if not dc_reasons and isinstance(dc_portal_list, list):
        for item in dc_portal_list:
            if isinstance(item, Mapping):
                for err in item.get("queryErrors") or []:
                    if str(err).strip():
                        dc_reasons.append(_sanitize_evidence_text(f"{item.get('connector')}: {err}"))
    ui_errors: list[str] = []
    if not browser_passed:
        ui_errors.extend(browser_reasons)
    if dc_pw_failed:
        for r in dc_reasons or ["One or more Data Connectors failed read-only Playwright UI verification."]:
            if r not in ui_errors:
                ui_errors.append(r)
    if ui_errors:
        ui_trav["errors"] = ui_errors
    else:
        ui_trav.pop("errors", None)
    evidence["uiTraversal"] = ui_trav

    ev_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    return ev_path


def data_connector_files(solution_path: str | Path) -> list[Path]:
    """Return sorted Data Connector JSON files under Data Connectors/."""
    sol_root = Path(solution_path).expanduser().resolve()
    dc_dir = sol_root / "Data Connectors"
    if not dc_dir.is_dir():
        return []
    return sorted(p for p in dc_dir.rglob("*.json") if p.is_file())


def _resolve_connector_metadata(dc_path: Path) -> tuple[str, str, str]:
    """Return (connector_id, title, publisher) from a Data Connector JSON file."""
    try:
        doc = json.loads(dc_path.read_text(encoding="utf-8-sig"))
    except Exception:
        return dc_path.stem, dc_path.stem, ""
    if not isinstance(doc, Mapping):
        return dc_path.stem, dc_path.stem, ""
    props = doc.get("properties") if isinstance(doc.get("properties"), Mapping) else {}
    ui_cfg = (
        props.get("connectorUiConfig")
        if isinstance(props.get("connectorUiConfig"), Mapping)
        else (doc.get("connectorUiConfig") if isinstance(doc.get("connectorUiConfig"), Mapping) else {})
    )
    connector_id = str(
        ui_cfg.get("id")
        or props.get("id")
        or doc.get("id")
        or doc.get("name")
        or dc_path.stem
    ).strip()
    title = str(
        ui_cfg.get("title")
        or props.get("title")
        or doc.get("title")
        or dc_path.stem
    ).strip()
    publisher = str(
        ui_cfg.get("publisher")
        or props.get("publisher")
        or doc.get("publisher")
        or ""
    ).strip()
    return connector_id, title, publisher


def live_playwright_data_connector_runner(
    connector_rel_path: str,
    target: Mapping[str, Any] | None = None,
    *,
    solution_root: Path | None = None,
    headless: bool = False,
    wait_seconds: int = 30,
    temp_screenshot_dir: Path | None = None,
    save_evidence_screenshots: bool = True,
) -> dict[str, Any]:
    """Inspect a Data Connector portal blade in Playwright strictly in read-only mode (ADO 65357912 / TK-G06)."""
    from urllib.parse import urlencode, urlsplit
    from playwright.sync_api import sync_playwright

    sol_root = Path(solution_root or ".").expanduser().resolve()
    dc_file = (sol_root / connector_rel_path).resolve()
    if not dc_file.is_relative_to(sol_root) or not dc_file.is_file():
        raise ValueError(f"Data connector path must stay inside solution root and exist: {connector_rel_path}")
    connector_id, title, publisher = _resolve_connector_metadata(dc_file)

    az_tid, login_hint = _resolve_az_context()
    tenant_id = str((target or {}).get("tenantId") or az_tid or "").strip()
    base_portal_url = str((target or {}).get("connectorPortalUrl") or "https://security.microsoft.com/dataconnectors").strip()
    validate_portal_url(base_portal_url)
    parsed_base = urlsplit(base_portal_url)
    clean_portal_url = f"https://{parsed_base.hostname}{parsed_base.path or '/dataconnectors'}"
    nav_url = clean_portal_url
    query_params: dict[str, str] = {}
    if tenant_id:
        query_params["tid"] = tenant_id
    if login_hint and (not tenant_id or not az_tid or tenant_id.lower() == az_tid.lower()):
        query_params["login_hint"] = login_hint
    if query_params:
        nav_url = f"{clean_portal_url}?{urlencode(query_params)}"

    profile_dir = Path.home() / ".sentinel-xdr-migration" / "playwright-edge-profile"
    profile_dir.mkdir(parents=True, exist_ok=True)
    scratch_dir = (
        Path(temp_screenshot_dir).expanduser().resolve()
        if temp_screenshot_dir is not None
        else (Path.home() / ".sentinel-xdr-migration" / "tmp" / "connector-screenshots")
    )
    scratch_dir.mkdir(parents=True, exist_ok=True)
    temp_png_path = scratch_dir / f"{sol_root.name}-{dc_file.stem}.png"

    js_errors: list[str] = []
    text_blocks: list[str] = []
    authenticated = False
    login_incomplete = False
    settled_host = ""
    logo_width = 0
    performed_interactions: list[dict[str, Any]] = []
    evidence_screenshot_rel: str | None = None

    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            channel="msedge",
            headless=headless,
            viewport={"width": 1600, "height": 1800},
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()

            def _on_page_error(exc: Any) -> None:
                msg = _sanitize_evidence_text(str(exc or "").strip())
                if msg and not _is_benign_portal_console_error(msg, str(page.url or "")) and msg not in js_errors:
                    js_errors.append(msg)

            def _on_console(msg: Any) -> None:
                try:
                    msg_type = str(getattr(msg, "type", "") or "").lower()
                    if msg_type == "error":
                        loc = getattr(msg, "location", None)
                        loc_dict = loc() if callable(loc) else (loc if isinstance(loc, Mapping) else {})
                        loc_url = str((loc_dict or {}).get("url") or "")
                        text = _sanitize_evidence_text(str(getattr(msg, "text", "") or "").strip())
                        if text and not _is_benign_portal_console_error(text, loc_url) and text not in js_errors:
                            js_errors.append(text)
                except Exception:
                    # Ignore malformed console event payloads during best-effort inspection.
                    pass

            page.on("pageerror", _on_page_error)
            page.on("console", _on_console)
            page.goto(nav_url, wait_until="domcontentloaded", timeout=90000)

            sso_deadline = time.time() + max(15, int(wait_seconds))
            signin_prompts = (
                "sign in to your account",
                "pick an account",
                "stay signed in?",
                "enter password",
            )
            while time.time() < sso_deadline:
                curr_host = (urlsplit(page.url).hostname or "").lower()
                if curr_host in {"login.microsoftonline.com", "login.live.com", "login.windows.net"}:
                    time.sleep(2)
                    continue
                try:
                    body_text = page.locator("body").inner_text(timeout=3000)
                except Exception:
                    body_text = ""
                lowered_body = body_text.lower()
                if any(prompt in lowered_body for prompt in signin_prompts):
                    time.sleep(2)
                    continue
                if "data connectors" in lowered_body or title.lower() in lowered_body:
                    authenticated = True
                    break
                time.sleep(2)

            settled_url = str(page.url or clean_portal_url)
            settled_host = (urlsplit(settled_url).hostname or "").lower()
            if settled_host not in PORTAL_HOSTS or not authenticated:
                authenticated = False
                login_incomplete = True

            if authenticated and not login_incomplete:
                for frame in page.frames:
                    try:
                        ft = frame.locator("body").inner_text(timeout=3000)
                        if ft:
                            text_blocks.append(ft)
                    except Exception:
                        continue
                    try:
                        widths = frame.locator("img").evaluate_all("els => els.map(e => e.naturalWidth || 0)")
                        if isinstance(widths, list) and widths:
                            logo_width = max(logo_width, max(int(w or 0) for w in widths))
                    except Exception:
                        continue

            combined_text = "\n".join(text_blocks)
            lowered_combined = combined_text.lower()
            if any(prompt in lowered_combined for prompt in signin_prompts):
                authenticated = False
                login_incomplete = True

            if authenticated and not login_incomplete:
                mask_locators = []
                for mask_sel in (
                    "#O365_MainLink_Me",
                    "[data-testid*='user']",
                    "[class*='meControl']",
                    "[aria-label*='Account manager']",
                    "[class*='persona']",
                ):
                    try:
                        mask_locators.append(page.locator(mask_sel))
                    except Exception:
                        continue
                page.screenshot(path=str(temp_png_path), full_page=True, mask=mask_locators)
                if save_evidence_screenshots and temp_png_path.is_file():
                    try:
                        evidence_screenshot_rel = save_sanitized_evidence_screenshot(
                            sol_root,
                            temp_png_path,
                            slug=f"connector-{dc_file.stem}",
                        )
                    except Exception:
                        evidence_screenshot_rel = None

            if authenticated and not login_incomplete:
                open_ok = bool(settled_host in PORTAL_HOSTS)
                performed_interactions.append(
                    {
                        "kind": "open",
                        "action": "goto",
                        "selector": "body",
                        "performed": True,
                        "assertions": [
                            {
                                "selector": "body",
                                "kind": "attribute",
                                "name": "portalHost",
                                "expected": settled_host if open_ok else "security.microsoft.com",
                                "actual": settled_host if open_ok else "",
                                "verified": open_ok,
                            }
                        ],
                    }
                )
                title_found = title.lower() in lowered_combined
                pub_found = (publisher.lower() in lowered_combined) if publisher else True
                meta_verified = bool(title_found and pub_found)
                performed_interactions.append(
                    {
                        "kind": "metadata",
                        "action": "observe",
                        "selector": "[data-testid='connector-title'], h1, h2",
                        "performed": True,
                        "assertions": [
                            {
                                "selector": "[data-testid='connector-title'], h1, h2",
                                "kind": "text",
                                "expected": title,
                                "actual": title if meta_verified else combined_text[:120],
                                "verified": meta_verified,
                            }
                        ],
                    }
                )
                logo_verified = logo_width > 0
                performed_interactions.append(
                    {
                        "kind": "logo",
                        "action": "observe",
                        "selector": "img",
                        "performed": True,
                        "assertions": [
                            {
                                "selector": "img",
                                "kind": "property",
                                "name": "naturalWidth",
                                "expected": logo_width if logo_verified else 1,
                                "actual": logo_width,
                                "naturalWidth": logo_width,
                                "verified": logo_verified,
                            }
                        ],
                    }
                )
                instr_markers = ("prerequisites", "configuration", "instructions")
                matched_instr = next((m for m in instr_markers if m in lowered_combined), "")
                instr_verified = bool(matched_instr)
                performed_interactions.append(
                    {
                        "kind": "instructions",
                        "action": "observe",
                        "selector": "[data-testid='connector-instructions'], section, [role='region']",
                        "performed": True,
                        "assertions": [
                            {
                                "selector": "[data-testid='connector-instructions'], section, [role='region']",
                                "kind": "text",
                                "expected": matched_instr or "instructions",
                                "actual": matched_instr,
                                "verified": instr_verified,
                            }
                        ],
                    }
                )
                conn_markers = ("connected", "not connected", "disconnected", "status")
                matched_conn = next((m for m in conn_markers if m in lowered_combined), "")
                conn_verified = bool(matched_conn)
                performed_interactions.append(
                    {
                        "kind": "connectivity",
                        "action": "inspect_connectivity",
                        "selector": "[data-testid='connectivity-status'], [class*='status']",
                        "performed": True,
                        "assertions": [
                            {
                                "selector": "[data-testid='connectivity-status'], [class*='status']",
                                "kind": "text",
                                "expected": matched_conn or "status",
                                "actual": matched_conn,
                                "verified": conn_verified,
                            }
                        ],
                    }
                )
        finally:
            ctx.close()

    query_errors = extract_dom_workbook_errors(text_blocks)
    if login_incomplete or not authenticated:
        query_errors.append("Authentication or portal sign-in did not complete on an approved portal host.")
    all_assertions_ok = (
        len(performed_interactions) == len(REQUIRED_CONNECTOR_UI_KINDS)
        and all(
            all(a.get("verified") is True and a.get("actual") == a.get("expected") for a in item.get("assertions", []))
            for item in performed_interactions
        )
    )
    passed = bool(
        authenticated
        and not login_incomplete
        and settled_host in PORTAL_HOSTS
        and logo_width > 0
        and all_assertions_ok
        and not query_errors
        and not js_errors
    )
    out_payload: dict[str, Any] = {
        "connector": connector_rel_path,
        "connectorId": connector_id,
        "title": title,
        "portalUrl": clean_portal_url,
        "portalHost": settled_host if settled_host in PORTAL_HOSTS else "security.microsoft.com",
        "proofContract": "playwright-dom-v1",
        "domVerified": passed,
        "authenticated": authenticated,
        "loginIncomplete": login_incomplete,
        "status": "passed" if passed else "failed",
        "logoNaturalWidth": logo_width,
        "mutationObserved": False,
        "performedInteractions": performed_interactions,
        "queryErrors": query_errors,
        "javascriptErrors": js_errors,
    }
    if evidence_screenshot_rel:
        out_payload["screenshotPath"] = evidence_screenshot_rel
    return out_payload


def verify_data_connectors_playwright(
    solution_path: str | Path,
    *,
    connectors: list[str] | None = None,
    target: Mapping[str, Any] | None = None,
    update_evidence: bool = True,
    playwright_runner: Callable[[str, Mapping[str, Any] | None], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify Data Connector portal UI blades via read-only Playwright inspection (ADO 65357912 / TK-G06).

    Checks connector metadata, logo rendering (naturalWidth > 0), instructions, and connectivity status
    while strictly forbidding any mutating Connect/Disconnect/Save/Deploy actions.
    """
    sol_root = Path(solution_path).expanduser().resolve()
    if connectors is not None:
        dc_list = [str(c).replace("\\", "/").strip() for c in connectors if str(c).strip()]
        if len(dc_list) == 0:
            return {
                "status": "skipped",
                "reason": "empty-connector-selection",
                "playwrightVerified": False,
                "connectors": [],
                "screenshots": [],
                "reasons": ["Data connector selection is explicitly empty."],
            }
    else:
        dc_list = [p.relative_to(sol_root).as_posix() for p in data_connector_files(sol_root)]
        if not dc_list:
            return {
                "status": "not_applicable",
                "playwrightVerified": "not_applicable",
                "connectors": [],
                "screenshots": [],
                "reasons": [],
            }

    results: list[dict[str, Any]] = []
    screenshots: list[str] = []
    all_passed = True

    for dc_rel in dc_list:
        raw: dict[str, Any] = {}
        query_errors: list[str] = []
        js_errors: list[str] = []
        verified_kinds: set[str] = set()
        mutation_observed = False

        if playwright_runner is None:
            dc_passed = False
            missing_kinds = list(REQUIRED_CONNECTOR_UI_KINDS)
            query_errors.append(
                "Data connector Playwright verification requires an executed runner capture; synthetic pass fallback is disabled."
            )
        else:
            try:
                runner_out = playwright_runner(dc_rel, target)
                raw = dict(runner_out) if isinstance(runner_out, Mapping) else {}
            except Exception:
                raw = {}
                dc_passed = False
                missing_kinds = list(REQUIRED_CONNECTOR_UI_KINDS)
                query_errors.append("Data connector Playwright runner failed; raw exception details were redacted.")
            else:
                query_errors.extend(str(e) for e in (raw.get("queryErrors") or []) if str(e).strip())
                js_errors.extend(str(e) for e in (raw.get("javascriptErrors") or []) if str(e).strip())
                authenticated = raw.get("authenticated") is True and raw.get("loginIncomplete") is not True
                if not authenticated:
                    query_errors.append("Authentication or portal sign-in did not complete on an approved portal host.")
                portal_url = str(raw.get("portalUrl") or "").strip()
                portal_host_ok = False
                if not portal_url:
                    query_errors.append("Runner did not provide a validated portalUrl for the Data Connector blade.")
                else:
                    try:
                        portal_host = validate_portal_url(portal_url)
                        portal_host_ok = portal_host in PORTAL_HOSTS
                    except ValueError as exc:
                        query_errors.append(str(exc))

                mutation_observed = bool(
                    raw.get("mutationObserved") is True
                    or raw.get("connectClicked") is True
                    or raw.get("saveEditObserved") is True
                )
                logo_width = int(raw.get("logoNaturalWidth", 0) or 0)
                if logo_width <= 0:
                    query_errors.append("Data connector logo failed to render (naturalWidth <= 0).")

                interactions = raw.get("performedInteractions")
                unperformed_kinds: list[str] = []
                if isinstance(interactions, list):
                    for item in interactions:
                        if not isinstance(item, Mapping):
                            unperformed_kinds.append("invalid")
                            continue
                        kind = str(item.get("kind") or "").strip()
                        action = str(item.get("action") or "").strip().lower()
                        selector = str(item.get("selector") or "").strip()
                        performed = item.get("performed", True) is True
                        if action in _FORBIDDEN_CONNECTOR_MUTATION_ACTIONS or "connect" in action and action != "inspect_connectivity":
                            mutation_observed = True
                        assertions = item.get("assertions")
                        assertions_ok = (
                            isinstance(assertions, list)
                            and len(assertions) > 0
                            and all(
                                isinstance(a, Mapping)
                                and bool(str(a.get("selector") or "").strip())
                                and bool(str(a.get("kind") or "").strip())
                                and a.get("verified") is not False
                                and "expected" in a
                                and "actual" in a
                                and a.get("expected") is not None
                                and a.get("actual") == a.get("expected")
                                for a in assertions
                            )
                        )
                        if not kind or not action or not selector or not performed or not assertions_ok:
                            unperformed_kinds.append(kind or "unknown")
                        else:
                            verified_kinds.add(kind)

                if mutation_observed:
                    query_errors.append(
                        "Forbidden Data Connector mutation observed (TK-G06): connector verification is strictly read-only."
                    )
                if unperformed_kinds:
                    query_errors.append(
                        f"Unperformed or unverified connector UI interaction claims rejected: {', '.join(sorted(set(unperformed_kinds)))}."
                    )
                missing_kinds = [kind for kind in REQUIRED_CONNECTOR_UI_KINDS if kind not in verified_kinds]
                if missing_kinds:
                    query_errors.append(
                        f"Missing required verified Data Connector UI kinds: {', '.join(missing_kinds)}."
                    )

                dc_passed = bool(
                    raw.get("status") == "passed"
                    and authenticated
                    and portal_host_ok
                    and logo_width > 0
                    and not mutation_observed
                    and not missing_kinds
                    and not unperformed_kinds
                    and not query_errors
                    and not js_errors
                )

        screenshot_rel: str | None = None
        if isinstance(raw.get("screenshotBytes"), (bytes, bytearray)):
            try:
                screenshot_rel = save_sanitized_evidence_screenshot(
                    sol_root,
                    raw["screenshotBytes"],
                    slug=f"connector-{Path(dc_rel).stem}",
                )
            except Exception as exc:
                query_errors.append(f"Screenshot sanitization failed: {exc}")
                dc_passed = False
        elif isinstance(raw.get("screenshotPath"), str) and raw.get("screenshotPath", "").strip():
            raw_sp = str(raw["screenshotPath"]).replace("\\", "/").strip()
            has_parent_ref = ".." in Path(raw_sp).parts
            candidate_sp = Path(raw_sp) if Path(raw_sp).is_absolute() else (sol_root / raw_sp)
            allowed_scratch_root = (Path.home() / ".sentinel-xdr-migration" / "tmp").resolve()
            if has_parent_ref or candidate_sp.is_symlink():
                query_errors.append("Screenshot path must not contain parent directory traversal ('..') or symlinks.")
                dc_passed = False
            else:
                resolved_sp = candidate_sp.resolve()
                in_allowed_root = resolved_sp.is_relative_to(sol_root) or resolved_sp.is_relative_to(allowed_scratch_root)
                if not in_allowed_root:
                    query_errors.append("Screenshot path resolves outside allowed solution or scratch roots.")
                    dc_passed = False
                elif resolved_sp.is_file():
                    try:
                        screenshot_rel = save_sanitized_evidence_screenshot(
                            sol_root,
                            resolved_sp,
                            slug=Path(raw_sp).stem or f"connector-{Path(dc_rel).stem}",
                        )
                    except Exception as exc:
                        query_errors.append(f"Screenshot sanitization failed: {exc}")
                        dc_passed = False
                else:
                    query_errors.append("Screenshot file does not exist on disk.")
                    dc_passed = False

        if screenshot_rel is not None and screenshot_rel not in screenshots:
            screenshots.append(screenshot_rel)
        if not dc_passed:
            all_passed = False

        entry: dict[str, Any] = {
            "connector": dc_rel,
            "connectorId": raw.get("connectorId") or Path(dc_rel).stem,
            "title": raw.get("title") or Path(dc_rel).stem,
            "status": "passed" if dc_passed else "failed",
            "playwrightVerified": dc_passed,
            "readOnlyVerified": not mutation_observed,
            "mutationObserved": mutation_observed,
            "logoNaturalWidth": int(raw.get("logoNaturalWidth", 0) or 0),
            "checkedKinds": sorted(verified_kinds),
            "missingKinds": missing_kinds,
            "queryErrors": [_sanitize_evidence_text(e) for e in query_errors if str(e).strip()],
            "javascriptErrors": [_sanitize_evidence_text(e) for e in js_errors if str(e).strip()],
        }
        sanitized_portal = _sanitize_portal_url_for_evidence(raw.get("portalUrl"))
        if sanitized_portal is not None:
            entry["portalUrl"] = sanitized_portal
        if screenshot_rel is not None:
            entry["screenshotPath"] = screenshot_rel
        results.append(entry)

    reasons: list[str] = []
    if not all_passed:
        reasons.append("One or more Data Connectors failed read-only Playwright UI verification.")
        for item in results:
            for err in item.get("queryErrors") or []:
                reasons.append(_sanitize_evidence_text(f"{item['connector']}: {err}"))

    out: dict[str, Any] = {
        "status": "passed" if all_passed else "failed",
        "playwrightVerified": all_passed,
        "readOnlyVerified": all(item.get("readOnlyVerified") is True for item in results),
        "connectors": results,
        "screenshots": screenshots,
        "reasons": reasons,
    }
    if update_evidence and dc_list:
        ev_dir = sol_root / "Evidence"
        ev_dir.mkdir(parents=True, exist_ok=True)
        ev_path = ev_dir / "qualification-evidence.json"
        if ev_path.is_file():
            evidence = json.loads(ev_path.read_text(encoding="utf-8"))
            if not isinstance(evidence, dict):
                evidence = {}
        else:
            evidence = {}
        ui_trav = evidence.get("uiTraversal")
        if not isinstance(ui_trav, dict):
            ui_trav = {}
        ui_trav["connectorPortalVerification"] = results
        ui_trav["connectorReadOnlyVerified"] = out["readOnlyVerified"]
        evidence["dataConnectors"] = {
            "status": out["status"],
            "playwrightVerified": out["playwrightVerified"],
            "readOnlyVerified": out["readOnlyVerified"],
            "connectors": results,
            "screenshots": screenshots,
            "reasons": reasons,
        }
        if screenshots:
            existing_shots = [
                str(s)
                for s in (ui_trav.get("screenshots") or [])
                if isinstance(s, str) and s.strip()
            ]
            for sp in screenshots:
                if sp not in existing_shots:
                    existing_shots.append(sp)
            ui_trav["screenshots"] = existing_shots
            ui_trav["screenshotCount"] = len(existing_shots)
        wb_portal_list = ui_trav.get("workbookPortalVerification")
        if isinstance(wb_portal_list, list) and wb_portal_list:
            wb_all_passed = all(
                isinstance(w, Mapping)
                and str(w.get("status") or "").strip().lower() == "passed"
                and (w.get("domVerified") is True or w.get("playwrightVerified") is True)
                for w in wb_portal_list
            )
            combined_passed = bool(wb_all_passed and all_passed)
        else:
            wb_all_passed = True
            combined_passed = all_passed
        ui_trav["domVerified"] = combined_passed
        ui_trav["status"] = "passed" if combined_passed else "failed"
        ui_trav["passed"] = combined_passed
        if isinstance(evidence.get("playwright"), dict):
            evidence["playwright"]["status"] = "passed" if combined_passed else "failed"
            evidence["playwright"]["passed"] = combined_passed
            evidence["playwright"]["domVerified"] = combined_passed
        if combined_passed:
            ui_trav.pop("errors", None)
        else:
            wb_reasons = [
                str(r)
                for r in (
                    ((evidence.get("workbookQualification") or {}).get("playwrightVerification") or {}).get("reasons")
                    or []
                )
                if str(r).strip()
            ]
            rebuilt_errors: list[str] = []
            if isinstance(wb_portal_list, list) and wb_portal_list and not wb_all_passed:
                rebuilt_errors.extend(wb_reasons)
            if not all_passed:
                for r in reasons:
                    if r not in rebuilt_errors:
                        rebuilt_errors.append(r)
            if rebuilt_errors:
                ui_trav["errors"] = rebuilt_errors
            else:
                ui_trav.pop("errors", None)
        evidence["uiTraversal"] = ui_trav
        ev_path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        out["qualificationEvidencePath"] = str(ev_path)
    return out


def verify_deployed_workbooks_playwright(
    solution_path: str | Path,
    *,
    workbooks: list[str] | None = None,
    target: Mapping[str, Any] | None = None,
    headless: bool = False,
    wait_seconds: int = 25,
    update_evidence: bool = True,
    playwright_runner: Callable[[str, Mapping[str, Any] | None], dict[str, Any]] | None = None,
    verify_data_connectors: bool = False,
    connectors: list[str] | None = None,
    connector_runner: Callable[[str, Mapping[str, Any] | None], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Verify deployed XDR workbooks via Playwright and optionally update qualification-evidence.json."""
    from solution_manager.qualification.workbook_deployment import (
        ensure_source_workbooks_unchanged,
    )

    sol_root = Path(solution_path).expanduser().resolve()
    ensure_source_workbooks_unchanged(sol_root)
    if workbooks is not None:
        wb_list = [str(w).replace("\\", "/").strip() for w in workbooks if str(w).strip()]
        explicitly_empty = len(wb_list) == 0
    else:
        selected_files, explicitly_empty = _resolve_selected_workbook_files(
            sol_root, workbooks=None
        )
        wb_list = [
            p.relative_to(sol_root).as_posix()
            for p in selected_files
        ]

    if explicitly_empty:
        return {
            "status": "skipped",
            "reason": "empty-workbook-selection",
            "playwrightVerified": False,
            "workbooks": [],
            "reasons": ["Workbook selection is explicitly empty."],
        }

    runner = playwright_runner or (
        lambda wb, tgt: live_playwright_workbook_runner(
            wb,
            tgt,
            solution_root=sol_root,
            headless=headless,
            wait_seconds=wait_seconds,
        )
    )
    result = verify_workbook_playwright_rendering(
        sol_root,
        workbooks=wb_list,
        target=target,
        playwright_runner=runner,
    )
    if update_evidence and wb_list:
        ev_path = update_qualification_evidence_from_playwright(sol_root, result)
        result["qualificationEvidencePath"] = str(ev_path)
    if verify_data_connectors:
        dc_runner = connector_runner or (
            lambda dc, tgt: live_playwright_data_connector_runner(
                dc,
                tgt,
                solution_root=sol_root,
                headless=headless,
                wait_seconds=wait_seconds,
            )
        )
        dc_result = verify_data_connectors_playwright(
            sol_root,
            connectors=connectors,
            target=target,
            update_evidence=update_evidence,
            playwright_runner=dc_runner,
        )
        result["dataConnectors"] = dc_result
        if "qualificationEvidencePath" in dc_result:
            result["qualificationEvidencePath"] = dc_result["qualificationEvidencePath"]
        if str(dc_result.get("status") or "").strip().lower() in {"failed", "incomplete", "blocked"}:
            result["status"] = "failed"
            result["playwrightVerified"] = False
            reasons_list = list(result.get("reasons") or [])
            for r in dc_result.get("reasons") or []:
                if r not in reasons_list:
                    reasons_list.append(r)
            result["reasons"] = reasons_list
    return result


__all__ = [
    "REQUIRED_CONNECTOR_UI_KINDS",
    "REQUIRED_UI_KINDS",
    "WORKBOOK_ERROR_PATTERNS",
    "data_connector_files",
    "extract_dom_workbook_errors",
    "live_playwright_data_connector_runner",
    "live_playwright_workbook_runner",
    "save_sanitized_evidence_screenshot",
    "update_qualification_evidence_from_playwright",
    "validate_browser_config",
    "validate_browser_step_proofs",
    "verify_data_connectors_playwright",
    "verify_deployed_workbooks_playwright",
    "verify_workbook_playwright_rendering",
]
