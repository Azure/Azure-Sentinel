"""Offline portal contracts: no credentials, cloud calls or browser launch."""
from copy import deepcopy
from pathlib import Path
from unittest import mock

import pytest

from solution_manager.qualification.workbook_playwright import verify_workbook_playwright_rendering
from sentinel_xdr_migration import workbook_browser as browser
from sentinel_xdr_migration import workbook_qualification as qualification
from test_workbook_browser import Locator, Page, attr, standalone_plan, text, value
from test_workbook_qualification import qualified_source, ui_plan


@pytest.mark.parametrize("url,host", [
    ("https://security.microsoft.com/workbooks/fixture", "security.microsoft.com"),
    ("https://security.microsoft.com:443/sentinel/workbooks", "security.microsoft.com"),
    ("https://portal.azure.com/#view/reviewed-workbook", "portal.azure.com"),
])
def test_exact_portal_hosts(url, host):
    assert browser.validate_portal_url(url) == host


@pytest.mark.parametrize("url", [
    "http://security.microsoft.com/workbooks",
    "https://security.microsoft.com.evil.test/workbooks",
    "https://evilsecurity.microsoft.com/workbooks",
    "https://security.microsoft.com@evil.test/workbooks",
    "https://user@security.microsoft.com/workbooks",
    "https://security.microsoft.com:444/workbooks",
    "https://security.microsoft.com:invalid/workbooks",
    "https://security.microsoft.com./workbooks",
    "https://portal.azure.com.evil.test/#view/workbook",
    "https://security.microsoft.com/workbooks?access_token=PRIVATE",
    "https://security.microsoft.com/workbooks#view?client-secret=PRIVATE",
    "https://portal.azure.com/#view?%74oken=PRIVATE",
    "https://security.microsoft.com\\@evil.test/workbooks",
    "https://security.microsoft.com/workbooks\n",
    "https://security.microsoft.com/workbooks/*",
    "https://security.microsoft.com",
])
def test_portal_urls_fail_closed_and_sanitized(url):
    with pytest.raises(browser.BrowserQualificationError) as failure:
        browser.validate_portal_url(url)
    assert url not in str(failure.value)
    assert "PRIVATE" not in str(failure.value)


def azure_plan():
    plan = standalone_plan()
    plan["url"] = "https://portal.azure.com/#view/reviewed-workbook"
    plan["steps"][3]["expectedUrl"] = plan["url"]
    plan["target"]["workspaceResourceId"] = "/subscriptions/fixture/resourceGroups/lab/providers/Microsoft.OperationalInsights/workspaces/fixture"
    plan["target"]["workspaceCustomerId"] = "workspace-customer-fixture"
    plan["readinessSelectors"]["workspace"] = "#workspace"
    config = plan["browserConfig"]
    config["network"]["navigationUrls"] = [plan["url"]]
    config["network"]["requests"][0]["url"] = plan["url"]
    for key in ("workspaceResourceId", "workspaceCustomerId"):
        config["readiness"][key] = attr("#workspace", f"data-{key}", plan["target"][key])
    return plan


def test_azure_fallback_requires_scoped_observed_workspace_not_url_claims():
    plan = azure_plan()
    browser.validate_browser_config(plan, plan["browserConfig"])
    page = Page(plan)
    page.nodes["#workspace"] = {f"data-{key}": plan["target"][key] for key in ("workspaceResourceId", "workspaceCustomerId")}
    capture = browser._DOMRun(plan, lambda: None).run(mock.Mock(), page)
    qualification._validate_ui_capture(plan, capture)
    capture["readiness"]["workspaceResourceId"] = "wrong-workspace"
    with pytest.raises(ValueError, match="workspace"):
        qualification._validate_ui_capture(plan, capture)
    del plan["browserConfig"]["readiness"]["workspaceResourceId"]
    with pytest.raises(ValueError, match="workspace"):
        browser.validate_browser_config(plan, plan["browserConfig"])


def test_wrong_observed_workspace_blocks_before_selection():
    plan = azure_plan()
    page = Page(plan)
    page.nodes["#workspace"] = {"data-workspaceResourceId": "wrong", "data-workspaceCustomerId": "wrong"}
    with pytest.raises(ValueError, match="observed DOM"):
        browser._DOMRun(plan, lambda: None).run(mock.Mock(), page)
    assert page.actions == ["goto"]


def test_defender_portal_also_requires_observed_locked_workspace():
    plan = standalone_plan()
    plan["target"]["workspaceResourceId"] = "/reviewed/locked/workspace"
    with pytest.raises(ValueError, match="workspace"):
        browser.validate_browser_config(plan, plan["browserConfig"])
    plan["readinessSelectors"]["workspace"] = "#workspace"
    plan["browserConfig"]["readiness"]["workspaceResourceId"] = attr(
        "#workspace", "data-workspace", plan["target"]["workspaceResourceId"],
    )
    browser.validate_browser_config(plan, plan["browserConfig"])
    page = Page(plan)
    capture = browser._DOMRun(plan, lambda: None).run(mock.Mock(), page)
    qualification._validate_ui_capture(plan, capture)
    capture["readiness"].pop("workspaceResourceId")
    with pytest.raises(ValueError, match="workspace"):
        qualification._validate_ui_capture(plan, capture)


def test_azure_ui_plan_uses_existing_selected_run_and_provenance_contract(qualified_source):
    root, state = qualified_source
    legacy = ui_plan(root)
    plan = azure_plan()
    plan["target"], plan["contentId"], plan["instanceId"] = legacy["target"], legacy["contentId"], legacy["instanceId"]
    for key in ("tenantId", "contentId", "instanceId", "workspaceResourceId", "workspaceCustomerId"):
        plan["browserConfig"]["readiness"][key]["expected"] = plan["target"][key] if key in plan["target"] else plan[key]
    planned = qualification.plan_workbook_ui(
        root, workbook=legacy["workbook"], url=plan["url"], readiness_selectors=plan["readinessSelectors"],
        steps=plan["steps"], background_activity_review=plan["backgroundActivityReview"],
        browser_config=plan["browserConfig"],
    )
    assert planned["runId"] == state["runId"] and planned["schemaVersion"] == "1.1.0"
    assert len(planned["sourceSha256"]) == 64
    assert qualification.current_workbook_ui_plan(root, planned) == planned
    with pytest.raises(ValueError, match="browser configuration"):
        qualification.plan_workbook_ui(
            root, workbook=legacy["workbook"], url=plan["url"], readiness_selectors=plan["readinessSelectors"],
            steps=plan["steps"], background_activity_review=plan["backgroundActivityReview"],
        )
    with pytest.raises(ValueError, match="selected Defender workbook"):
        qualification.plan_workbook_ui(
            root, workbook="Workbooks/LinuxMachines.json", url=plan["url"], readiness_selectors=plan["readinessSelectors"],
            steps=plan["steps"], background_activity_review=plan["backgroundActivityReview"],
            browser_config=plan["browserConfig"],
        )


def extended_plan():
    plan = standalone_plan()
    plan["steps"].extend([
        {"id": "exact-data", "kind": "data", "action": "observe", "assertions": [
            {"selector": "#panel", "kind": "texts", "expected": ["ok"]},
            {"selector": "#panel", "kind": "count", "expected": 1},
        ]},
        {"id": "tab-details", "kind": "tabs", "action": "click", "selector": "#tab", "assertions": [
            attr("#tab", "aria-selected", "true"), text("#panel", "ok"),
        ]},
        {"id": "reset-filter", "kind": "reset", "action": "select", "selector": "#filter", "value": "initial",
         "before": [value("#filter", "one")], "assertions": [value("#filter", "initial"), text("#panel", "ok")]},
    ])
    return plan


def test_data_tabs_and_reset_produce_reusable_exact_proofs():
    plan = extended_plan()
    browser.validate_browser_config(plan, plan["browserConfig"])
    page = Page(plan)
    page.nodes["#tab"] = {"text": "Details", "aria-selected": "false"}
    original = Locator.click

    def click(locator, **kwargs):
        if locator.selector == "#tab":
            locator.page.actions.append("click-tab")
            locator.page.nodes["#tab"]["aria-selected"] = "true"
        else:
            original(locator, **kwargs)

    with mock.patch.object(Locator, "click", click):
        capture = browser._DOMRun(plan, lambda: None).run(mock.Mock(), page)
    qualification._validate_ui_capture(plan, capture)
    assert len(capture["steps"]) == 10
    assert page.nodes["#filter"]["value"] == "initial"
    capture["steps"][7]["assertions"][0]["actualSha256"] = "0" * 64
    with pytest.raises(ValueError, match="exact expectations"):
        qualification._validate_ui_capture(plan, capture)


@pytest.mark.parametrize("mutation", ["missing-before", "no-change", "unselected-tab", "missing-tab-panel", "missing-reset-panel", "missing-data", "bool-count", "empty-texts"])
def test_extended_checks_need_real_assertions(mutation):
    plan = extended_plan()
    if mutation == "missing-before":
        plan["steps"][-1].pop("before")
    elif mutation == "no-change":
        plan["steps"][-1]["before"] = [value("#filter", "initial")]
    elif mutation == "unselected-tab":
        plan["steps"][-2]["assertions"] = [text("#panel", "ok")]
    elif mutation == "missing-tab-panel":
        plan["steps"][-2]["assertions"] = [attr("#tab", "aria-selected", "true")]
    elif mutation == "missing-reset-panel":
        plan["steps"][-1]["assertions"] = [value("#filter", "initial")]
    elif mutation == "missing-data":
        plan["steps"][-3]["assertions"] = [attr("#panel", "data-ready", "true")]
    elif mutation == "bool-count":
        plan["steps"][-3]["assertions"][1]["expected"] = True
    else:
        plan["steps"][-3]["assertions"][0]["expected"] = []
    with pytest.raises(ValueError):
        browser.validate_browser_config(plan, plan["browserConfig"])


def test_rows_assert_order_and_visibility_and_zero_count_is_explicit():
    plan = standalone_plan()
    engine = browser._DOMRun(plan, lambda: None)
    locator = mock.Mock()
    rows = [mock.Mock(), mock.Mock()]
    for row, content in zip(rows, ["alpha", "beta"], strict=True):
        row.is_visible.return_value = True
        row.inner_text.return_value = content
    locator.count.return_value = 2
    locator.nth.side_effect = rows.__getitem__
    page = mock.Mock()
    page.locator.return_value = locator
    assertion = {"selector": "#reviewed-rows", "kind": "texts", "expected": ["alpha", "beta"]}
    assert engine.observe(page, assertion) == ["alpha", "beta"]
    assertion["expected"].reverse()
    with pytest.raises(ValueError, match="observed DOM"):
        engine.observe(page, assertion)
    assertion["expected"].reverse()
    rows[0].is_visible.return_value = False
    with pytest.raises(ValueError, match="observed DOM"):
        engine.observe(page, assertion)
    locator.count.return_value = 0
    assert engine.observe(page, {"selector": "#reviewed-rows", "kind": "count", "expected": 0}) == 0


def runner_evidence(workbook="XDR Workbooks/fixture.json"):
    plan = standalone_plan()
    plan["workbook"] = workbook
    capture = browser._DOMRun(plan, lambda: None).run(mock.Mock(), Page(plan))
    return {"plan": plan, "capture": capture}


@pytest.mark.parametrize("evidence", [None, {}, {"status": "passed"}, {
    "status": "passed", "tilesRendered": True, "checkedKinds": ["open", "parameters", "tiles", "tabs", "conditional"],
    "queryErrors": [], "javascriptErrors": [], "saveEditObserved": False,
}])
def test_legacy_helper_never_qualifies_missing_runner_or_boolean_claims(evidence):
    target = {"tenantId": "tenant-observed"}
    with mock.patch(
        "solution_manager.qualification.workbook_playwright.require_locked_target",
        return_value=target,
    ):
        result = verify_workbook_playwright_rendering(
            Path.cwd(), workbooks=["XDR Workbooks/fixture.json"], target=target,
            playwright_runner=None if evidence is None else lambda *_: evidence,
        )
    assert result["status"] == "failed"
    assert result["playwrightVerified"] is False


def test_legacy_helper_requires_matching_capture_and_exact_proofs():
    evidence = runner_evidence()
    target = evidence["plan"]["target"]

    def verify(item):
        with mock.patch(
            "solution_manager.qualification.workbook_playwright.require_locked_target",
            return_value=target,
        ):
            return verify_workbook_playwright_rendering(
                Path.cwd(), workbooks=[evidence["plan"]["workbook"]], target=target, playwright_runner=lambda *_: item,
            )

    assert verify(evidence)["playwrightVerified"] is True
    for mutate in (
        lambda item: item["capture"]["steps"][0].pop("assertions"),
        lambda item: item["capture"].update(producer="synthetic"),
        lambda item: item["plan"]["target"].update(tenantId="wrong"),
        lambda item: item["plan"].update(workbook="wrong"),
    ):
        changed = deepcopy(evidence)
        mutate(changed)
        assert verify(changed)["playwrightVerified"] is False


def test_verify_workbook_playwright_rendering_enforces_locked_target(tmp_path):
    evidence = runner_evidence()
    target = evidence["plan"]["target"]
    called = []

    # Missing locked target fails closed before invoking runner.
    missing = verify_workbook_playwright_rendering(
        tmp_path,
        workbooks=[evidence["plan"]["workbook"]],
        target=target,
        playwright_runner=lambda *_: (called.append(True), evidence)[1],
    )
    assert missing["status"] == "failed"
    assert missing["playwrightVerified"] is False
    assert missing["workbooks"][0]["reasons"] == ["locked-target-missing-or-mismatched"]
    assert called == []

    # Mismatched target fails closed before invoking runner.
    locked = {
        "tenantId": "locked-tenant-id",
        "subscriptionId": "locked-sub-id",
        "workspaceResourceId": "/subscriptions/locked/workspaces/ws",
        "workspaceCustomerId": "locked-ws-guid",
    }
    with mock.patch(
        "solution_manager.qualification.workbook_playwright.require_locked_target",
        return_value=locked,
    ):
        mismatched = verify_workbook_playwright_rendering(
            tmp_path,
            workbooks=[evidence["plan"]["workbook"]],
            target={"tenantId": "different-tenant-id"},
            playwright_runner=lambda *_: (called.append(True), evidence)[1],
        )
    assert mismatched["status"] == "failed"
    assert mismatched["playwrightVerified"] is False
    assert mismatched["workbooks"][0]["reasons"] == ["locked-target-missing-or-mismatched"]
    assert called == []


def test_provider_exception_is_sanitized_and_no_workbooks_stays_not_applicable():
    def failure(*_):
        raise RuntimeError("Authorization: PRIVATE")

    target = {"tenantId": "tenant-observed"}
    with mock.patch(
        "solution_manager.qualification.workbook_playwright.require_locked_target",
        return_value=target,
    ):
        result = verify_workbook_playwright_rendering(
            Path.cwd(), workbooks=["fixture"], target=target, playwright_runner=failure,
        )
    assert "PRIVATE" not in str(result) and result["playwrightVerified"] is False
    assert verify_workbook_playwright_rendering(Path.cwd())["playwrightVerified"] == "not_applicable"


def test_browser_adapter_options_configurable_and_no_pngs_by_default():
    from solution_manager.qualification.workbook_playwright import (
        SUPPORTED_BROWSER_CHANNELS,
        build_browser_adapter_options,
    )

    default_opts = build_browser_adapter_options()
    assert default_opts["browserChannel"] == "chromium"
    assert default_opts["headless"] is True
    assert default_opts["saveScreenshots"] is False
    assert default_opts["screenshotStoragePolicy"] == "disabled-by-default"

    for channel in SUPPORTED_BROWSER_CHANNELS:
        opts = build_browser_adapter_options(browser_channel=channel, headless=False, save_screenshots=True)
        assert opts["browserChannel"] == channel
        assert opts["headless"] is False
        assert opts["saveScreenshots"] is True
        assert opts["screenshotStoragePolicy"] == "private-untracked-owner-only"

    with pytest.raises(ValueError, match="unsupported browser channel"):
        build_browser_adapter_options(browser_channel="firefox-unsupported")


def test_capture_workbook_browser_wires_options_channels_and_private_diagnostics(tmp_path, monkeypatch):
    import sys
    from types import ModuleType

    plan = standalone_plan()
    launch_calls = []
    screenshot_paths = []
    fail_on_run = {"enabled": False}

    class _FakePage(Page):
        def goto(self, url, **kwargs):
            if fail_on_run["enabled"]:
                raise RuntimeError("synthetic run failure")
            super().goto(url, **kwargs)

        def screenshot(self, *, path):
            target_path = Path(path)
            target_path.write_bytes(b"png")
            screenshot_paths.append(target_path)

    class _FakeContext:
        def new_page(self):
            return _FakePage(plan)

        def route(self, *args, **kwargs):
            pass

        def route_web_socket(self, *args, **kwargs):
            pass

        def on(self, *args, **kwargs):
            pass

        def close(self):
            pass

    class _FakeBrowser:
        def new_context(self, **kwargs):
            return _FakeContext()

        def close(self):
            pass

    class _FakeChromium:
        def launch(self, **kwargs):
            launch_calls.append(kwargs)
            return _FakeBrowser()

    class _FakePlaywrightCM:
        def __enter__(self):
            return type("PW", (), {"chromium": _FakeChromium()})()

        def __exit__(self, *args):
            return False

    fake_pw = ModuleType("playwright")
    fake_sync = ModuleType("playwright.sync_api")
    fake_sync.sync_playwright = lambda: _FakePlaywrightCM()
    fake_pw.sync_api = fake_sync
    monkeypatch.setitem(sys.modules, "playwright", fake_pw)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync)
    monkeypatch.setattr(browser, "_private_storage", lambda path, digest: {"cookies": [{"name": "s"}], "origins": []})

    # 1. Default options: chromium, headless=True, no screenshots.
    default_capture = browser.capture_workbook_browser(
        plan, storage_state=tmp_path / "state.json", before_action=lambda: None,
    )
    assert launch_calls[-1] == {"headless": True, "timeout": plan["browserConfig"]["timeoutMs"]}
    assert screenshot_paths == []
    assert "screenshotPath" not in default_capture
    assert default_capture["browserOptions"]["browserChannel"] == "chromium"
    assert default_capture["browserOptions"]["saveScreenshots"] is False

    # 2. Explicit msedge channel + opt-in private diagnostics dir returned & preserved on success.
    import os

    diag_root = tmp_path / "private-diag"
    edge_capture = browser.capture_workbook_browser(
        plan,
        storage_state=tmp_path / "state.json",
        before_action=lambda: None,
        browser_channel="msedge",
        headless=False,
        save_screenshots=True,
        diagnostics_root=diag_root,
    )
    assert launch_calls[-1] == {
        "headless": False,
        "timeout": plan["browserConfig"]["timeoutMs"],
        "channel": "msedge",
    }
    assert edge_capture["browserOptions"]["browserChannel"] == "msedge"
    assert edge_capture["browserOptions"]["saveScreenshots"] is True
    assert len(screenshot_paths) == 1
    saved_path = screenshot_paths[0]
    assert edge_capture["screenshotPath"] == str(saved_path)
    assert saved_path.is_file()
    assert saved_path.parent.parent == diag_root.resolve()
    if hasattr(os, "getuid"):
        assert (saved_path.parent.stat().st_mode & 0o777) == 0o700

    # 3. Guaranteed cleanup on failure (no leftover per-run diagnostics directory).
    fail_diag_root = tmp_path / "private-diag-fail"
    fail_on_run["enabled"] = True
    with pytest.raises(browser.BrowserQualificationError):
        browser.capture_workbook_browser(
            plan,
            storage_state=tmp_path / "state.json",
            before_action=lambda: None,
            save_screenshots=True,
            diagnostics_root=fail_diag_root,
        )
    assert list(fail_diag_root.iterdir()) == []
    fail_on_run["enabled"] = False

    # 4. Forbidden Evidence/screenshots directory fails closed.
    forbidden = tmp_path / "Solutions" / "Contoso" / "Evidence" / "screenshots"
    with pytest.raises(browser.BrowserQualificationError, match="Evidence/screenshots"):
        browser.capture_workbook_browser(
            plan,
            storage_state=tmp_path / "state.json",
            before_action=lambda: None,
            save_screenshots=True,
            diagnostics_root=forbidden,
        )

    # 5. Unsupported browser channel fails closed.
    with pytest.raises(browser.BrowserQualificationError, match="unsupported browser adapter options"):
        browser.capture_workbook_browser(
            plan,
            storage_state=tmp_path / "state.json",
            before_action=lambda: None,
            browser_channel="firefox-unsupported",
        )


def _iframe_plan(
    *,
    frame_url="https://portal.azure.com/workbook-frame",
    frame_selector="iframe[data-workbook-frame='true']",
    session_in_shell=True,
    expected_empty_state=False,
):
    plan = azure_plan()
    plan["url"] = "https://security.microsoft.com/workbooks/fixture"
    plan["steps"][3]["expectedUrl"] = plan["url"]
    config = plan["browserConfig"]
    config["network"]["navigationUrls"] = [plan["url"]]
    config["network"]["requests"][0]["url"] = plan["url"]
    config["workbookFrame"] = {
        "selector": frame_selector,
        "url": frame_url,
        "sessionInShell": session_in_shell,
    }
    if expected_empty_state:
        plan["steps"].append({
            "id": "empty-state-data",
            "kind": "data",
            "action": "observe",
            "assertions": [
                {"selector": ".workbook-row", "kind": "count", "expected": 0},
                text("#empty-state", "No results found for the selected time range"),
            ],
        })
    else:
        plan["steps"].append({
            "id": "rendered-data",
            "kind": "data",
            "action": "observe",
            "assertions": [
                {"selector": ".workbook-row", "kind": "count", "expected": 2},
                {"selector": ".workbook-row", "kind": "texts", "expected": ["Row A", "Row B"]},
            ],
        })
    return plan


class _MultiNodeLocator:
    def __init__(self, scope, selector):
        self.scope = scope
        self.selector = selector

    def _items(self):
        entry = self.scope.nodes.get(self.selector)
        if entry is None:
            return []
        return entry if isinstance(entry, list) else [entry]

    def count(self):
        return len(self._items())

    def nth(self, index):
        items = self._items()
        node = items[index]
        return _SingleNodeLocator(self.scope, self.selector, node)

    def wait_for(self, **kwargs):
        items = self._items()
        if not items or (kwargs.get("state") == "visible" and not items[0].get("visible", True)):
            raise RuntimeError("missing selector in frame")

    def is_visible(self):
        items = self._items()
        return bool(items) and items[0].get("visible", True)

    def is_disabled(self, **kwargs):
        items = self._items()
        return not items or not items[0].get("enabled", True)

    def inner_text(self, **kwargs):
        items = self._items()
        return items[0].get("text", "") if items else ""

    def get_attribute(self, name, **kwargs):
        items = self._items()
        return items[0].get(name) if items else None

    def input_value(self, **kwargs):
        items = self._items()
        return items[0].get("value", "") if items else ""

    def bounding_box(self, **kwargs):
        return {"x": 8, "y": 50, "width": 400, "height": 20}

    def select_option(self, value, **kwargs):
        self.scope.actions.append("select")
        self._items()[0]["value"] = value
        if self.selector == "#picker" and value == "two":
            self.scope.nodes["#dependent"]["text"] = "after"

    def click(self, **kwargs):
        self.scope.actions.append("click")
        self.scope.nodes["#drill"]["text"] = "opened"

    def element_handle(self, **kwargs):
        frame = self.scope.iframes.get(self.selector)
        if frame is None:
            return None
        return type("_Handle", (), {"content_frame": lambda _self: frame})()


class _SingleNodeLocator:
    def __init__(self, scope, selector, node):
        self.scope = scope
        self.selector = selector
        self.node = node

    def is_visible(self):
        return self.node.get("visible", True)

    def inner_text(self, **kwargs):
        return self.node.get("text", "")


class _OfflineWorkbookFrame:
    def __init__(self, url, nodes):
        self.url = url
        self.nodes = nodes
        self.actions = []
        self.iframes = {}
        self.detached = False

    def is_detached(self):
        return self.detached

    def locator(self, selector):
        return _MultiNodeLocator(self, selector)


class _OfflineShellAndIframePage:
    """Offline Playwright page fixture with an outer portal shell and a scoped workbook iframe."""

    def __init__(
        self,
        plan,
        *,
        shell_nodes=None,
        iframe_nodes=None,
        iframe_url="https://portal.azure.com/workbook-frame",
        iframe_selector="iframe[data-workbook-frame='true']",
        detached_initially=False,
        detach_on_reload=False,
        redirect_shell_url=None,
        redirect_iframe_url=None,
    ):
        self.url = plan["url"]
        self.actions = []
        self.handlers = {}
        self.main_frame = object()
        self.redirect_shell_url = redirect_shell_url
        self.redirect_iframe_url = redirect_iframe_url
        self.detach_on_reload = detach_on_reload
        self.nodes = dict(shell_nodes) if shell_nodes is not None else {
            "#session": {"text": "signed in"},
            iframe_selector: {"visible": True},
        }
        if iframe_selector not in self.nodes and iframe_nodes is not None:
            self.nodes[iframe_selector] = {"visible": True}
        default_iframe_nodes = {
            "#tenant": {"data-tenant": plan["target"]["tenantId"]},
            "#workbook": {"data-content": plan["contentId"], "data-instance": plan["instanceId"]},
            "#workspace": {
                "data-workspaceResourceId": plan["target"]["workspaceResourceId"],
                "data-workspaceCustomerId": plan["target"]["workspaceCustomerId"],
            },
            "#ready": {"data-ready": "true"},
            "#panel": {"text": "ok"},
            "#picker": {"text": "Picker", "value": "initial"},
            "#filter": {"text": "Filter", "value": "initial"},
            "#dependent": {"text": "before"},
            "#details": {"text": "Details"},
            "#drill": {"text": "closed"},
            "#conditional": {"visible": False},
            ".workbook-row": [{"text": "Row A"}, {"text": "Row B"}],
        }
        self.workbook_frame = _OfflineWorkbookFrame(
            iframe_url,
            default_iframe_nodes if iframe_nodes is None else dict(iframe_nodes),
        )
        self.workbook_frame.detached = detached_initially
        self.iframes = {iframe_selector: self.workbook_frame}
        self.frames = [self.main_frame, self.workbook_frame]

    def locator(self, selector):
        return _MultiNodeLocator(self, selector)

    def set_default_timeout(self, timeout):
        pass

    def set_default_navigation_timeout(self, timeout):
        pass

    def on(self, name, handler):
        self.handlers[name] = handler

    def goto(self, url, **kwargs):
        self.actions.append("goto")
        self.url = self.redirect_shell_url or url
        if self.redirect_iframe_url:
            self.workbook_frame.url = self.redirect_iframe_url
            if "framenavigated" in self.handlers:
                self.handlers["framenavigated"](self.workbook_frame)

    def reload(self, **kwargs):
        self.actions.append("reload")
        if self.detach_on_reload:
            self.workbook_frame.detached = True
        if "#drill" in self.workbook_frame.nodes:
            self.workbook_frame.nodes["#drill"]["text"] = "closed"

    def wait_for_url(self, url, **kwargs):
        assert self.url == url

    def wait_for_timeout(self, ms):
        pass


def test_offline_adapter_scenario_1_populated_outer_shell_and_empty_workbook_iframe_fails():
    plan = _iframe_plan()
    browser.validate_browser_config(plan, plan["browserConfig"])
    # Put all expected workbook DOM nodes in the outer shell, leaving the workbook iframe empty.
    populated_shell = {
        "#session": {"text": "signed in"},
        "iframe[data-workbook-frame='true']": {"visible": True},
        "#tenant": {"data-tenant": plan["target"]["tenantId"]},
        "#workbook": {"data-content": plan["contentId"], "data-instance": plan["instanceId"]},
        "#workspace": {
            "data-workspaceResourceId": plan["target"]["workspaceResourceId"],
            "data-workspaceCustomerId": plan["target"]["workspaceCustomerId"],
        },
        "#ready": {"data-ready": "true"},
        "#panel": {"text": "ok"},
        ".workbook-row": [{"text": "Row A"}, {"text": "Row B"}],
    }
    page = _OfflineShellAndIframePage(plan, shell_nodes=populated_shell, iframe_nodes={})
    with pytest.raises((browser.BrowserQualificationError, RuntimeError)):
        browser._DOMRun(plan, lambda: None).run(mock.Mock(), page)


def test_offline_adapter_scenario_2_wrong_workspace_in_workbook_iframe_fails():
    plan = _iframe_plan()
    browser.validate_browser_config(plan, plan["browserConfig"])
    page = _OfflineShellAndIframePage(plan)
    page.workbook_frame.nodes["#workspace"] = {
        "data-workspaceResourceId": "/subscriptions/wrong/workspaces/other",
        "data-workspaceCustomerId": "wrong-customer-id",
    }
    with pytest.raises(browser.BrowserQualificationError, match="observed DOM"):
        browser._DOMRun(plan, lambda: None).run(mock.Mock(), page)
    assert page.workbook_frame.actions == []


def test_offline_adapter_scenario_3_login_redirect_fails():
    plan = _iframe_plan()
    browser.validate_browser_config(plan, plan["browserConfig"])

    # Outer shell redirected to Entra login.
    shell_redirect = _OfflineShellAndIframePage(
        plan, redirect_shell_url="https://login.microsoftonline.com/common/oauth2/authorize",
    )
    with pytest.raises(browser.BrowserQualificationError, match="approved target"):
        browser._DOMRun(plan, lambda: None).run(mock.Mock(), shell_redirect)

    # Workbook iframe redirected to Entra login.
    iframe_redirect = _OfflineShellAndIframePage(
        plan, redirect_iframe_url="https://login.microsoftonline.com/common/oauth2/authorize",
    )
    with pytest.raises(browser.BrowserQualificationError):
        browser._DOMRun(plan, lambda: None).run(mock.Mock(), iframe_redirect)


def test_offline_adapter_scenario_4_detached_workbook_iframe_fails():
    plan = _iframe_plan()
    browser.validate_browser_config(plan, plan["browserConfig"])

    # Detached before readiness.
    initially_detached = _OfflineShellAndIframePage(plan, detached_initially=True)
    with pytest.raises(browser.BrowserQualificationError, match="detached"):
        browser._DOMRun(plan, lambda: None).run(mock.Mock(), initially_detached)

    # Detached mid-run during reload.
    midrun_detached = _OfflineShellAndIframePage(plan, detach_on_reload=True)
    with pytest.raises(browser.BrowserQualificationError, match="detached"):
        browser._DOMRun(plan, lambda: None).run(mock.Mock(), midrun_detached)


def test_offline_adapter_scenario_5_valid_data_rendered_in_workbook_iframe_passes():
    plan = _iframe_plan(expected_empty_state=False)
    browser.validate_browser_config(plan, plan["browserConfig"])
    page = _OfflineShellAndIframePage(plan)
    capture = browser._DOMRun(plan, lambda: None).run(mock.Mock(), page)
    qualification._validate_ui_capture(plan, capture)
    assert capture["readiness"]["workspaceResourceId"] == plan["target"]["workspaceResourceId"]
    assert len(capture["steps"]) == len(plan["steps"])
    assert "select" in page.workbook_frame.actions


def test_offline_adapter_scenario_6_expected_empty_state_in_workbook_iframe_passes():
    plan = _iframe_plan(expected_empty_state=True)
    browser.validate_browser_config(plan, plan["browserConfig"])
    page = _OfflineShellAndIframePage(plan)
    page.workbook_frame.nodes[".workbook-row"] = []
    page.workbook_frame.nodes["#empty-state"] = {"text": "No results found for the selected time range"}
    capture = browser._DOMRun(plan, lambda: None).run(mock.Mock(), page)
    qualification._validate_ui_capture(plan, capture)
    assert any(step["id"] == "empty-state-data" and step["status"] == "passed" for step in capture["steps"])


def test_workbook_modules_have_no_cyclic_imports():
    import ast
    import inspect
    from solution_manager.qualification import (
        workbook_browser_contracts,
        workbook_playwright,
        workbook_qualification,
    )

    def _imported_module_names(mod):
        tree = ast.parse(inspect.getsource(mod))
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                names.add(node.module)
                names.update(f"{node.module}.{alias.name}" for alias in node.names)
        return names

    qual_imports = _imported_module_names(workbook_qualification)
    assert not any("workbook_browser" in name and "workbook_browser_contracts" not in name for name in qual_imports)

    contracts_imports = _imported_module_names(workbook_browser_contracts)
    assert not any(
        target in name
        for name in contracts_imports
        for target in ("workbook_qualification", "workbook_browser", "workbook_playwright")
    )

    pw_imports = _imported_module_names(workbook_playwright)
    assert not any("workbook_browser" in name and "workbook_browser_contracts" not in name for name in pw_imports)


def test_workbook_frame_url_restricts_external_hosts_for_portal_plans():
    # Arbitrary external host is rejected for a non-localhost portal plan.
    evil_plan = _iframe_plan(frame_url="https://evil.example.com/frame")
    with pytest.raises(browser.BrowserQualificationError, match="approved portal host") as failure:
        browser.validate_browser_config(evil_plan, evil_plan["browserConfig"])
    assert "evil.example.com" not in str(failure.value)

    # Approved portal hosts are accepted without being in network["requests"].
    for portal_frame_url in (
        "https://portal.azure.com/workbook-frame",
        "https://security.microsoft.com/workbook-frame",
    ):
        portal_plan = _iframe_plan(frame_url=portal_frame_url)
        browser.validate_browser_config(portal_plan, portal_plan["browserConfig"])

    # A non-portal host explicitly present in the reviewed network["requests"] allowlist is accepted.
    allowlisted_plan = _iframe_plan(frame_url="https://hosting.portal.azure.net/workbook-frame")
    allowlisted_plan["browserConfig"]["network"]["requests"].append({
        "url": "https://hosting.portal.azure.net/workbook-frame",
        "methods": ["GET"],
        "purpose": "asset",
    })
    browser.validate_browser_config(allowlisted_plan, allowlisted_plan["browserConfig"])


def test_capture_workbook_browser_accepts_loopback_and_rejects_untrusted_external_urls(tmp_path, monkeypatch):
    import sys
    from types import ModuleType
    from test_workbook_browser import reviewed_browser

    def _plan_for_url(url: str) -> dict:
        plan = standalone_plan()
        plan["url"] = url
        plan["steps"], plan["browserConfig"] = reviewed_browser(plan)
        return plan

    def _install_fake_playwright(active_plan: dict) -> None:
        class _FakeContext:
            def new_page(self):
                return Page(active_plan)

            def route(self, *args, **kwargs):
                pass

            def route_web_socket(self, *args, **kwargs):
                pass

            def on(self, *args, **kwargs):
                pass

            def close(self):
                pass

        class _FakeBrowser:
            def new_context(self, **kwargs):
                return _FakeContext()

            def close(self):
                pass

        class _FakeChromium:
            def launch(self, **kwargs):
                return _FakeBrowser()

        class _FakePlaywrightCM:
            def __enter__(self):
                return type("PW", (), {"chromium": _FakeChromium()})()

            def __exit__(self, *args):
                return False

        fake_pw = ModuleType("playwright")
        fake_sync = ModuleType("playwright.sync_api")
        fake_sync.sync_playwright = lambda: _FakePlaywrightCM()
        fake_pw.sync_api = fake_sync
        monkeypatch.setitem(sys.modules, "playwright", fake_pw)
        monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync)
        monkeypatch.setattr(
            browser,
            "_private_storage",
            lambda path, digest: {"cookies": [{"name": "s"}], "origins": []},
        )

    # Valid local loopback URLs (127.0.0.1 and localhost) are accepted by capture_workbook_browser.
    for loopback_url in ("http://127.0.0.1:43210/", "http://localhost:43210/fixture"):
        loopback_plan = _plan_for_url(loopback_url)
        _install_fake_playwright(loopback_plan)
        capture = browser.capture_workbook_browser(
            loopback_plan,
            storage_state=tmp_path / "state.json",
            before_action=lambda: None,
        )
        assert capture["url"] == loopback_url
        assert len(capture["steps"]) == 7

    # Untrusted external hosts, lookalikes, credentials, tokens, and non-HTTP schemes fail closed.
    for bad_url in (
        "https://evil.example.com/workbooks/fixture",
        "https://127.0.0.1.evil.test/workbooks/fixture",
        "http://127.0.0.1:43210/?access_token=PRIVATE",
        "http://user@127.0.0.1:43210/",
        "http://127.0.0.1:43210/#view?token=PRIVATE",
        "file://localhost/etc/passwd",
    ):
        bad_plan = _plan_for_url(bad_url)
        with pytest.raises(browser.BrowserQualificationError) as failure:
            browser.capture_workbook_browser(
                bad_plan,
                storage_state=tmp_path / "state.json",
                before_action=lambda: None,
            )
        assert "PRIVATE" not in str(failure.value)
        assert "evil.example.com" not in str(failure.value)

