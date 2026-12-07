"""Playwright visual/tile rendering verification helpers for Defender Workbooks."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Mapping

from solution_manager.core.target_context import require_locked_target
from solution_manager.qualification.workbook_browser_contracts import (
    REQUIRED_CHECK_KINDS,
    SUPPORTED_BROWSER_CHANNELS,
    build_browser_adapter_options,
    validate_browser_config,
    validate_browser_step_proofs,
    validate_portal_url,
)
from solution_manager.qualification.workbook_constants import REQUIRED_UI_KINDS


def _target_matches_locked(target: Mapping[str, Any] | None, locked: Mapping[str, Any]) -> bool:
    if not isinstance(target, Mapping) or not target:
        return False
    for key in ("tenantId", "subscriptionId", "workspaceResourceId", "workspaceCustomerId"):
        expected = locked.get(key)
        if not isinstance(expected, str) or not expected.strip():
            continue
        actual = target.get(key)
        if not isinstance(actual, str) or not actual.strip():
            return False
        if key == "workspaceResourceId":
            if actual.strip().rstrip("/").casefold() != expected.strip().rstrip("/").casefold():
                return False
        elif actual.strip().casefold() != expected.strip().casefold():
            return False
    for key in ("resourceGroup", "workspaceName"):
        expected = locked.get(key)
        actual = target.get(key)
        if (
            isinstance(expected, str) and expected.strip()
            and isinstance(actual, str) and actual.strip()
            and actual.strip().casefold() != expected.strip().casefold()
        ):
            return False
    return True


def verify_workbook_playwright_rendering(
    solution_path: str | Path,
    *,
    workbooks: list[str] | None = None,
    target: Mapping[str, Any] | None = None,
    playwright_runner: Callable[[str, Mapping[str, Any] | None], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Validate runner-produced, reviewed DOM captures; never synthesize UI evidence.

    A runner returns ``{"plan": <versioned UI plan>, "capture": <DOM capture>}``.
    The existing workbook-ui-execute CLI owns browser execution and consent.
    """
    root = Path(solution_path).expanduser().resolve()
    wb_list = list(workbooks or [])
    if not wb_list:
        return {
            "status": "not_applicable",
            "playwrightVerified": "not_applicable",
            "workbooks": [],
            "reasons": [],
        }

    try:
        locked = require_locked_target(root, materialize_missing=False)
    except Exception:
        locked = None

    if locked is None or not _target_matches_locked(target, locked):
        failed_workbooks = [
            {
                "workbook": wb,
                "status": "failed",
                "playwrightVerified": False,
                "tilesRendered": False,
                "checkedKinds": [],
                "missingKinds": sorted(REQUIRED_CHECK_KINDS),
                "reasons": ["locked-target-missing-or-mismatched"],
            }
            for wb in wb_list
        ]
        return {
            "status": "failed",
            "playwrightVerified": False,
            "workbooks": failed_workbooks,
            "reasons": ["Locked qualification target is missing or does not match the requested target."],
        }

    results: list[dict[str, Any]] = []
    all_passed = True

    for wb in wb_list:
        wb_passed = False
        checked_kinds: list[str] = []
        reason = "browser-provider-missing"
        if playwright_runner is not None:
            try:
                from solution_manager.qualification.workbook_qualification import _validate_ui_capture

                raw = playwright_runner(wb, target)
                plan, capture = raw["plan"], raw["capture"]
                if (
                    plan["workbook"] != wb or target is None or plan["target"] != dict(target)
                    or capture.get("producer") != "playwright-dom-v1"
                ):
                    raise ValueError("browser capture identity or producer is not verified")
                validate_portal_url(plan["url"])
                validate_browser_config(plan, plan["browserConfig"])
                _validate_ui_capture(plan, capture)
                checked_kinds = sorted({step["kind"] for step in capture["steps"]})
                wb_passed = True
            except Exception:
                # Provider exceptions, DOM text and URLs can contain credentials.
                reason = "browser-provider-failed-or-evidence-incomplete"
        if not wb_passed:
            all_passed = False

        missing_kinds = [
            kind for kind in sorted(REQUIRED_CHECK_KINDS) if kind not in set(checked_kinds)
        ]
        results.append(
            {
                "workbook": wb,
                "status": "passed" if wb_passed else "failed",
                "playwrightVerified": wb_passed,
                "tilesRendered": wb_passed,
                "checkedKinds": checked_kinds,
                "missingKinds": missing_kinds,
                "reasons": [] if wb_passed else [reason],
            }
        )

    return {
        "status": "passed" if all_passed else "failed",
        "playwrightVerified": all_passed,
        "workbooks": results,
        "reasons": [] if all_passed else ["One or more Defender Workbooks failed Playwright visual/tile rendering verification."],
    }


__all__ = [
    "REQUIRED_UI_KINDS",
    "SUPPORTED_BROWSER_CHANNELS",
    "build_browser_adapter_options",
    "validate_browser_config",
    "validate_browser_step_proofs",
    "verify_workbook_playwright_rendering",
]
