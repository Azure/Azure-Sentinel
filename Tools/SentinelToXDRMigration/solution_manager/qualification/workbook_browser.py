"""Reviewed, bounded DOM assertions; never an authentication or deployment client."""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from solution_manager.qualification.workbook_browser_contracts import (
    OPTIONAL_CHECK_KINDS,
    REQUIRED_CHECK_KINDS,
    SUPPORTED_BROWSER_CHANNELS,
    BrowserQualificationError,
    _fail,
    build_browser_adapter_options,
    observation_digest,
    prepare_private_browser_evidence as _prepare_private_browser_evidence,
    validate_browser_config,
    validate_browser_step_proofs,
    validate_portal_url,
)


def _private_storage(path: str | Path, expected_hash: str) -> dict[str, Any]:
    if not hasattr(os, "getuid") or not hasattr(os, "O_NOFOLLOW"):
        _fail("private browser session ownership verification requires a supported POSIX host")
    path = Path(path).expanduser().absolute()
    if any(part.is_symlink() for part in (path, *path.parents)):
        _fail("private browser session must not use symbolic links")
    try:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            _fail("existing browser storage state must be owner-only and owned by this user")
        if info.st_size > 10_000_000:
            _fail("private browser session exceeds the bounded size")
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if (
                (opened.st_dev, opened.st_ino) != (info.st_dev, info.st_ino)
                or opened.st_uid != os.getuid() or opened.st_mode & 0o077
            ):
                _fail("private browser session changed while it was being opened")
            raw = stream.read(10_000_001)
        if hashlib.sha256(raw).hexdigest() != expected_hash:
            _fail("private browser session differs from the reviewed plan")
        state = json.loads(raw)
        if not isinstance(state, dict) or not isinstance(state.get("cookies"), list) or not isinstance(state.get("origins"), list):
            _fail("existing Playwright storage state is incomplete")
        if not state["cookies"] and not state["origins"]:
            _fail("an existing authenticated browser session is required")
        return state
    except BrowserQualificationError:
        raise
    except (OSError, ValueError):
        _fail("existing private browser session cannot be read")


def prepare_private_browser_evidence(solution: str | Path) -> None:
    _prepare_private_browser_evidence(solution, subprocess_run=subprocess.run)


def _is_forbidden_evidence_screenshots_path(path: Path) -> bool:
    parts = [part.casefold() for part in path.parts]
    return any(
        parts[index] == "evidence" and parts[index + 1] == "screenshots"
        for index in range(len(parts) - 1)
    )


def _create_private_diagnostics_dir(diagnostics_root: str | Path | None = None) -> Path:
    if diagnostics_root is not None:
        base = Path(diagnostics_root).expanduser().absolute()
        if any(part.is_symlink() for part in (base, *base.parents)):
            _fail("private diagnostics directory must not use symbolic links")
        if _is_forbidden_evidence_screenshots_path(base):
            _fail("diagnostic screenshots must not be stored under Evidence/screenshots")
        base.mkdir(parents=True, exist_ok=True)
        run_dir = Path(tempfile.mkdtemp(prefix="workbook-browser-diag-", dir=str(base)))
    else:
        run_dir = Path(tempfile.mkdtemp(prefix="workbook-browser-diag-"))
    try:
        os.chmod(run_dir, 0o700)
    except OSError:
        shutil.rmtree(run_dir, ignore_errors=True)
        _fail("private diagnostics directory permissions could not be secured")
    return run_dir


class _DOMRun:
    def __init__(self, plan: dict[str, Any], guard: Callable[[], None]):
        self.plan, self.config, self.guard = plan, plan["browserConfig"], guard
        self.deadline = time.monotonic() + self.config["familyTimeoutSeconds"]
        self.faults: set[str] = set()
        self.events: list[dict[str, Any]] = []
        self.observed: dict[str, str | bool] = {}

    def check(self) -> None:
        self.guard()
        if time.monotonic() >= self.deadline:
            _fail("browser family deadline expired")
        if self.faults:
            _fail("browser safety or query monitor failed: " + ", ".join(sorted(self.faults)))

    def timeout(self) -> int:
        self.check()
        return max(1, min(self.config["timeoutMs"], int((self.deadline - time.monotonic()) * 1000)))

    def _allowed_frame_urls(self) -> set[str]:
        urls = set(self.config["network"]["navigationUrls"])
        frame_cfg = self.config.get("workbookFrame")
        if isinstance(frame_cfg, dict) and isinstance(frame_cfg.get("url"), str):
            urls.add(frame_cfg["url"])
        return urls

    def _assert_frame_attached(self, scope: Any) -> None:
        is_detached = getattr(scope, "is_detached", None)
        if callable(is_detached) and is_detached() is True:
            _fail("workbook iframe is detached")

    def _workbook_frame(self, page: Any) -> Any:
        frame_cfg = self.config.get("workbookFrame")
        if not isinstance(frame_cfg, dict):
            return page
        main_frame = getattr(page, "main_frame", None)
        expected_url = frame_cfg.get("url")
        selector = frame_cfg.get("selector")
        frame: Any = None
        if isinstance(selector, str):
            iframe_locator = page.locator(selector)
            iframe_locator.wait_for(state="attached", timeout=self.timeout())
            if iframe_locator.count() != 1:
                _fail("workbook iframe selector does not resolve exactly one iframe")
            element_handle_fn = getattr(iframe_locator, "element_handle", None)
            if callable(element_handle_fn):
                handle = element_handle_fn(timeout=self.timeout())
                if handle is None:
                    _fail("workbook iframe element handle is missing")
                content_frame_fn = getattr(handle, "content_frame", None)
                frame = content_frame_fn() if callable(content_frame_fn) else None
            else:
                content_frame_fn = getattr(iframe_locator, "content_frame", None)
                frame = content_frame_fn() if callable(content_frame_fn) else None
            if frame is None:
                _fail("workbook iframe content frame is missing or inaccessible")
        else:
            frames = [
                candidate for candidate in getattr(page, "frames", ())
                if candidate is not main_frame and candidate is not page
            ]
            matches = [
                candidate for candidate in frames
                if getattr(candidate, "url", None) == expected_url
            ]
            if len(matches) != 1:
                _fail("workbook iframe matching reviewed URL is missing, redirected, or ambiguous")
            frame = matches[0]
        if frame is page or (main_frame is not None and frame is main_frame):
            _fail("workbook iframe must not resolve to the outer portal shell main frame")
        self._assert_frame_attached(frame)
        frame_url = getattr(frame, "url", None)
        if isinstance(expected_url, str) and frame_url != expected_url:
            _fail("workbook iframe URL left the exact approved target")
        if isinstance(frame_url, str) and frame_url not in self._allowed_frame_urls():
            _fail("workbook iframe navigated to an unreviewed URL")
        return frame

    def observe(
        self,
        page: Any,
        assertion: dict[str, Any],
        *,
        scope: Any | None = None,
    ) -> str | bool | int | list[str] | dict[str, float] | None:
        self.check()
        target = scope if scope is not None else self._workbook_frame(page)
        self._assert_frame_attached(target)
        locator = target.locator(assertion["selector"])
        kind = assertion["kind"]
        if kind not in {"count", "texts"}:
            locator.wait_for(state="attached", timeout=self.timeout())
            if locator.count() != 1:
                _fail("reviewed DOM assertion does not resolve exactly one element")
            locator.wait_for(state="hidden" if kind == "hidden" else "visible", timeout=self.timeout())
        until = time.monotonic() + self.timeout() / 1000
        while True:
            self._assert_frame_attached(target)
            if kind in {"count", "texts"}:
                count = locator.count()
                if count > 10000:
                    _fail("rendered data assertion exceeds the bounded element count")
                visible = all(locator.nth(index).is_visible() for index in range(count))
                actual = count if kind == "count" else (
                    [locator.nth(index).inner_text(timeout=self.timeout()) for index in range(count)]
                    if count == len(assertion["expected"]) else None
                )
            elif kind == "text":
                actual = locator.inner_text(timeout=self.timeout())
            elif kind == "attribute":
                actual = locator.get_attribute(assertion["attribute"], timeout=self.timeout())
            elif kind == "value":
                actual = locator.input_value(timeout=self.timeout())
            elif kind == "layout":
                actual = locator.bounding_box(timeout=self.timeout())
            else:
                actual = kind == "visible"
            if kind == "layout":
                matched = actual is not None and all(
                    bounds[0] <= actual[axis] <= bounds[1] for axis, bounds in assertion["bounds"].items()
                )
            else:
                matched = kind not in {"text", "attribute", "value", "count", "texts"} or actual == assertion["expected"]
                if kind in {"count", "texts"}:
                    matched = matched and visible
            if matched:
                break
            if time.monotonic() >= until:
                _fail("observed DOM value or layout differs from the exact reviewed expectation")
            page.wait_for_timeout(min(50, self.timeout()))
        self.check()
        return actual

    def ready(self, page: Any) -> None:
        self.check()
        if page.url not in self.config["network"]["navigationUrls"]:
            _fail("browser navigation left the exact approved target")
        target = self._workbook_frame(page)
        guard_scopes = (target, page) if target is not page else (page,)
        for guard_scope in guard_scopes:
            self._assert_frame_attached(guard_scope)
            for group, selectors in self.config["guards"].items():
                for selector in selectors:
                    matches = guard_scope.locator(selector)
                    count = matches.count()
                    if count > 100:
                        _fail("browser safety guard matched too many elements")
                    if any(matches.nth(index).is_visible() for index in range(count)):
                        self.faults.add(group)
        self.check()
        frame_cfg = self.config.get("workbookFrame")
        session_scope = page if isinstance(frame_cfg, dict) and frame_cfg.get("sessionInShell") else target
        for assertion in self.config["sessionAssertions"]:
            self.observe(page, assertion, scope=session_scope)
        observed: dict[str, str | bool] = {}
        for key, assertion in self.config["readiness"].items():
            value = self.observe(page, assertion, scope=target)
            if not isinstance(value, str):
                _fail("browser readiness identity observation is not an exact string")
            observed[key] = value
        observed["ready"] = observed["ready"] == "true"
        self.observed = observed

    def proof(self, page: Any, assertion: dict[str, Any]) -> dict[str, Any]:
        observed = self.observe(page, assertion)
        proof = {
            "assertionSha256": observation_digest(assertion),
            "actualSha256": observation_digest(observed), "kind": assertion["kind"],
        }
        if assertion["kind"] == "layout":
            proof["measurement"] = observed
        return proof

    def action_locator(self, page: Any, selector: str) -> Any:
        target = self._workbook_frame(page)
        self._assert_frame_attached(target)
        locator = target.locator(selector)
        locator.wait_for(state="visible", timeout=self.timeout())
        if locator.count() != 1 or locator.is_disabled(timeout=self.timeout()):
            _fail("action target is missing, ambiguous, or disabled")
        labels = " ".join(filter(None, (
            locator.inner_text(timeout=self.timeout()),
            locator.get_attribute("aria-label", timeout=self.timeout()),
            locator.get_attribute("title", timeout=self.timeout()),
            locator.get_attribute("name", timeout=self.timeout()),
        )))
        if re.search(r"\b(save|edit|delete|remove|publish|sign.?in|log.?in|consent|grant)\b", labels, re.I):
            _fail("prohibited edit or authentication action observed")
        return locator

    def attach(self, context: Any, page: Any) -> None:
        rules = {(rule["url"], method) for rule in self.config["network"]["requests"] for method in rule["methods"]}
        allowed_urls = self._allowed_frame_urls()

        def route_request(route: Any) -> None:
            try:
                self.check()
                request = route.request
                if (request.url, request.method) not in rules:
                    self.faults.add("unreviewed-request")
                    route.abort()
                else:
                    route.continue_()
            except Exception:
                self.faults.add("request-guard")
                route.abort()

        context.route("**/*", route_request)
        context.route_web_socket(
            "**/*", lambda socket: (self.faults.add("unreviewed-websocket"), socket.close()),
        )
        context.on("page", lambda _: self.faults.add("unexpected-page"))
        page.on("pageerror", lambda _: self.faults.add("javascript-error"))
        page.on("console", lambda message: self.faults.add("console-error") if message.type == "error" else None)
        page.on("response", lambda response: self.faults.add("query-http-error") if response.status >= 400 else None)
        page.on("requestfailed", lambda _: self.faults.add("request-failed"))
        page.on("websocket", lambda _: self.faults.add("unreviewed-websocket"))
        page.on("download", lambda _: self.faults.add("unexpected-download"))
        page.on("dialog", lambda dialog: (self.faults.add("unexpected-dialog"), dialog.dismiss()))
        page.on("framenavigated", lambda frame: self.faults.add("unreviewed-navigation") if frame.url not in allowed_urls else None)
        context.on("serviceworker", lambda _: self.faults.add("unexpected-service-worker"))

    def run(self, context: Any, page: Any) -> dict[str, Any]:
        page.set_default_timeout(self.config["timeoutMs"])
        page.set_default_navigation_timeout(self.config["timeoutMs"])
        self.attach(context, page)
        self.check()
        page.goto(self.plan["url"], wait_until="domcontentloaded", timeout=self.timeout())
        self.ready(page)
        outcomes = []
        for step in self.plan["steps"]:
            self.events.append({"stepId": step["id"], "action": step["action"], "status": "running"})
            self.ready(page)
            before = [self.proof(page, assertion) for assertion in step.get("before", [])]
            self.check()
            action = step["action"]
            if action in {"select", "drill-down", "click"}:
                locator = self.action_locator(page, step["selector"])
                self.check()
                if action == "select":
                    if step.get("selectMode", "native") == "native":
                        locator.select_option(value=step["value"], timeout=self.timeout())
                    else:
                        locator.click(timeout=self.timeout(), no_wait_after=True)
                        self.ready(page)
                        option = self.action_locator(page, step["optionSelector"])
                        self.check()
                        option.click(timeout=self.timeout(), no_wait_after=True)
                elif action == "drill-down":
                    locator.click(timeout=self.timeout(), no_wait_after=True)
                    page.wait_for_url(step["expectedUrl"], timeout=self.timeout())
                    if page.url != step["expectedUrl"]:
                        _fail("drill-down navigation did not match the reviewed URL")
                else:
                    locator.click(timeout=self.timeout(), no_wait_after=True)
            elif action == "reload":
                page.reload(wait_until="domcontentloaded", timeout=self.timeout())
            self.ready(page)
            for assertion in step["assertions"]:
                self.observe(page, assertion)
            page.wait_for_timeout(min(self.config["settleMs"], self.timeout()))
            self.ready(page)
            assertions = [self.proof(page, assertion) for assertion in step["assertions"]]
            outcomes.append({
                "id": step["id"], "kind": step["kind"], "status": "passed",
                "evidence": "Exact reviewed DOM assertions observed twice after the action.",
                "assertionCount": len(step["assertions"]),
                "assertions": assertions, "beforeAssertions": before,
            })
            self.events[-1]["status"] = "passed"
        self.ready(page)
        if page.url != self.plan["url"]:
            _fail("final browser URL differs from the approved workbook URL")
        return {
            "target": self.plan["target"], "url": page.url, "readiness": self.observed,
            "steps": outcomes, "queryErrors": [], "javascriptErrors": [],
            "saveEditObserved": False, "backgroundActivityReview": self.plan["backgroundActivityReview"],
            "producer": "playwright-dom-v1", "diagnosticEvents": self.events,
            "browserWideNoWriteSandbox": False,
        }


def capture_workbook_browser(
    plan: dict[str, Any], *, storage_state: str | Path,
    before_action: Callable[[], None],
    browser_channel: str = "chromium",
    headless: bool = True,
    save_screenshots: bool = False,
    diagnostics_root: str | Path | None = None,
) -> dict[str, Any]:
    """Use only an existing private session in a fresh, nonpersistent context.

    No traces, HAR, storage-state export, raw error messages or page content are
    retained. Exact request allowlists reduce risk; they are not a no-write sandbox.
    Screenshots are disabled by default; when explicitly opted in, they are written
    only to an isolated private (0o700) per-run diagnostics directory outside
    ``Solutions/.../Evidence/screenshots/``, returned via ``screenshotPath`` on
    success, and cleaned up automatically on failure.
    """
    config = plan.get("browserConfig")
    if config is None:
        _fail("real browser execution requires a reviewed versioned browser configuration")
    try:
        options = build_browser_adapter_options(
            browser_channel=browser_channel,
            headless=headless,
            save_screenshots=save_screenshots,
        )
    except ValueError:
        _fail("unsupported browser adapter options")
    validate_browser_config(plan, config)
    before_action()
    state = _private_storage(storage_state, config["storageStateSha256"])
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        _fail("optional browser dependency is missing; install the toolkit browser extra")
    launch_kwargs: dict[str, Any] = {
        "headless": options["headless"],
        "timeout": config["timeoutMs"],
    }
    if options["browserChannel"] != "chromium":
        launch_kwargs["channel"] = options["browserChannel"]
    diag_dir: Path | None = None
    saved_screenshot: Path | None = None
    succeeded = False
    engine = None
    try:
        if options["saveScreenshots"]:
            diag_dir = _create_private_diagnostics_dir(diagnostics_root)
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(**launch_kwargs)
            try:
                context = browser.new_context(
                    storage_state=state, service_workers="block", accept_downloads=False,
                    viewport=config["viewport"],
                )
                try:
                    page = context.new_page()
                    engine = _DOMRun(plan, before_action)
                    result = engine.run(context, page)
                    if diag_dir is not None and callable(getattr(page, "screenshot", None)):
                        screenshot_path = diag_dir / "final.png"
                        page.screenshot(path=str(screenshot_path))
                        if screenshot_path.is_file():
                            saved_screenshot = screenshot_path
                    result["browserOptions"] = options
                    if saved_screenshot is not None:
                        result["screenshotPath"] = str(saved_screenshot)
                finally:
                    context.close()
            finally:
                browser.close()
        succeeded = True
        return result
    except BrowserQualificationError as exc:
        exc.diagnostic_events = _failure_events(engine)
        raise
    except Exception:
        failure = BrowserQualificationError("browser execution failed; no raw browser exception was retained")
        failure.diagnostic_events = _failure_events(engine)
        raise failure from None
    finally:
        if diag_dir is not None and (not succeeded or saved_screenshot is None):
            shutil.rmtree(diag_dir, ignore_errors=True)


def _failure_events(engine: _DOMRun | None) -> list[dict[str, Any]]:
    events = [dict(event) for event in engine.events] if engine else []
    if events and events[-1]["status"] == "running":
        events[-1]["status"] = "failed"
    events.append({"status": "failed", "faultCodes": sorted(engine.faults) if engine else ["browser-startup"]})
    return events


def execute_workbook_browser(
    solution: str | Path, plan: dict[str, Any], *,
    read_consent: Callable[[], dict[str, Any]], storage_state: str | Path,
    browser_channel: str = "chromium",
    headless: bool = True,
    save_screenshots: bool = False,
    diagnostics_root: str | Path | None = None,
) -> dict[str, Any]:
    from solution_manager.qualification import workbook_qualification as qualification

    def guard() -> None:
        qualification._check_consent(plan, read_consent())
        if qualification.current_workbook_ui_plan(solution, plan) != plan:
            _fail("workbook browser inputs or target changed during execution")

    return qualification.execute_workbook_ui(
        solution, plan, read_consent=read_consent,
        browser_runner=lambda current: capture_workbook_browser(
            current,
            storage_state=storage_state,
            before_action=guard,
            browser_channel=browser_channel,
            headless=headless,
            save_screenshots=save_screenshots,
            diagnostics_root=diagnostics_root,
        ),
    )


__all__ = [
    "BrowserQualificationError",
    "OPTIONAL_CHECK_KINDS",
    "REQUIRED_CHECK_KINDS",
    "SUPPORTED_BROWSER_CHANNELS",
    "_DOMRun",
    "build_browser_adapter_options",
    "capture_workbook_browser",
    "execute_workbook_browser",
    "observation_digest",
    "prepare_private_browser_evidence",
    "validate_browser_config",
    "validate_browser_step_proofs",
    "validate_portal_url",
]
