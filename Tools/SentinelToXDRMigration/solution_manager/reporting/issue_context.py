"""Read-only, public-safe GitHub issue context collector and PII/secret scanner."""
from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from solution_manager import __version__
from solution_manager.core.artifacts import _validate_run_id, list_runs, reports_base
from solution_manager.core.onboarding import doctor as run_doctor
from solution_manager.reporting.evidence import COUNTS, REPORTS, STATUSES, _public_solution_name

MAX_LOG_LINES = 100
MAX_AFFECTED_FILES = 20
MAX_MESSAGE_LENGTH = 500
MAX_BLOCKERS = 10

_SECRET_KEY_NAMES = (
    r"password|passwd|secret|token|client[_-]?secret|api[_-]?key|apikey"
    r"|access[_-]?token|refresh[_-]?token|sas[_-]?token|connection[_-]?string"
    r"|account[_-]?key|shared[_-]?access[_-]?key|shared[_-]?access[_-]?signature"
)

def _quoted_body(quote: str) -> str:
    """Linear-time quoted value pattern excluding only its own delimiter."""
    return rf"{quote}(?!<redacted-[a-z-]+>{quote})(?:[^{quote}\\\n]|\\[^\n])+{quote}"


_KQL_OPERATORS = (
    r"(?:==|=~|!=|!~|\b(?:contains|contains_cs|has|has_cs|has_any|has_all|"
    r"startswith|startswith_cs|endswith|endswith_cs|in)\b|(?:!in~?|in~)(?=\s*\())"
)

_KQL_LIST_OPERATORS = r"(?:\b(?:in|has_any|has_all)\b|!in~?|in~)"

_WIN_SEG_WORD = r"[^\s'\"`,;)}\]\\/:<>]+"
_WINDOWS_USER_PATH = (
    r"(?i)\b[A-Z]:(?:\\{1,2}|/)Users(?:\\{1,2}|/)"
    rf"(?:{_WIN_SEG_WORD}(?: {_WIN_SEG_WORD}){{0,3}}(?:\\{{1,2}}|/))*"
    r"[^\s'\"`,;)}\]]+"
)

_INTERNAL_URL_REDACT = (
    r"(?i)\bhttps?://(?:(?:[^\s/]*\.)?(?:corp\.microsoft\.com|internal|local|visualstudio\.com"
    r"|kusto\.windows\.net|sharepoint\.com|sharepoint\.us|eng\.ms)"
    r"|dev\.azure\.com/[^\s'\"`)\]]+)[^\s'\"`)\]]*"
)

_INTERNAL_URL_SCAN = (
    r"(?i)\bhttps?://(?:(?:[^\s/]*\.)?(?:corp\.microsoft\.com|internal|local|visualstudio\.com"
    r"|kusto\.windows\.net|sharepoint\.com|sharepoint\.us|eng\.ms)|dev\.azure\.com/)"
)

_REDACTION_RULES: tuple[tuple[str, re.Pattern[str], str], ...] = (
    (
        "pemPrivateKey",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "<redacted-private-key>",
    ),
    (
        "pemPrivateKey",
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[^\r\n]*(?:\r?\n[A-Za-z0-9+/= ]{16,})*"
        ),
        "<redacted-private-key>",
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"),
        "<redacted-jwt>",
    ),
    (
        "azureConnString",
        re.compile(
            r"(?i)\b(?:DefaultEndpointsProtocol=https?;[^\s'\"`}\]]*(?:AccountKey|SharedAccessSignature)=[^\s'\"`}\]]+"
            r"|Endpoint=sb://[^\s'\"`}\]]*SharedAccessKey=[^\s'\"`}\]]+)"
        ),
        "<redacted-connection-string>",
    ),
    (
        "authHeader",
        re.compile(
            r"(?i)(['\"`]?)Authorization(\1\s*:\s*)(['\"`]?(?:Bearer|Basic|Token|ApiKey)\s+)(?!<redacted-)[^\s'\"`,;)}\]]+"
        ),
        r"\1Authorization\2\3<redacted-token>",
    ),
    (
        "bearerToken",
        re.compile(r"(?i)\b(Bearer|Basic)\s+(?!<redacted-)[A-Za-z0-9._~+/=-]{12,}"),
        r"\1 <redacted-token>",
    ),
    (
        "githubToken",
        re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"),
        "<redacted-github-token>",
    ),
    (
        "armResourceId",
        re.compile(
            r"(?i)/subscriptions/[0-9a-f-]{8,}(?:/resourceGroups/[^\s'\"`,;)}\]]+(?:/providers/[^\s'\"`,;)}\]]+)?)?"
        ),
        "<redacted-arm-resource-id>",
    ),
    (
        "sasQuery",
        re.compile(r"(?i)([?&](?:sig|se|sp|sv|sr|st)=[^&\s'\"`]+)"),
        "<redacted-sas>",
    ),
    (
        "internalUrl",
        re.compile(_INTERNAL_URL_REDACT),
        "<redacted-internal-url>",
    ),
    *(
        (
            "secretAssignment",
            re.compile(
                rf"(?i)(?<![A-Za-z0-9])({_SECRET_KEY_NAMES})\b(['\"`]?\s*[:=]\s*){_quoted_body(q)}"
            ),
            rf"\1\2{q}<redacted-secret>{q}",
        )
        for q in ('"', "'", "`")
    ),
    (
        "secretAssignment",
        re.compile(
            rf"(?i)(?<![A-Za-z0-9])({_SECRET_KEY_NAMES})\b(['\"`]?\s*[:=]\s*)(?!['\"`])(?!<redacted-)[^\s,'\"`;}}\]]+"
        ),
        r"\1\2<redacted-secret>",
    ),
    *(
        (
            "cliSecretFlag",
            re.compile(
                rf"(?i)(--(?:[A-Za-z0-9]+[_-])*(?:{_SECRET_KEY_NAMES})\s+){_quoted_body(q)}"
            ),
            rf"\1{q}<redacted-secret>{q}",
        )
        for q in ('"', "'", "`")
    ),
    (
        "cliSecretFlag",
        re.compile(
            rf"(?i)(--(?:[A-Za-z0-9]+[_-])*(?:{_SECRET_KEY_NAMES})\s+)(?!['\"`])(?!<redacted-)(?!-)[^\s'\"`,;)}}\]]+"
        ),
        r"\1<redacted-secret>",
    ),
    (
        "kqlLiteral",
        re.compile(
            rf"(?i)(\|\s*where\b[^\n|]*?{_KQL_LIST_OPERATORS}\s*\()(?!<redacted-kql-literals>\))[^\n|]+"
        ),
        r"\1<redacted-kql-literals>)",
    ),
    *(
        (
            "kqlLiteral",
            re.compile(
                rf"(?i)(\|\s*where\b[^\n|]*?{_KQL_OPERATORS}[\s(]+){_quoted_body(q)}"
            ),
            rf"\1{q}<redacted-kql-literal>{q}",
        )
        for q in ('"', "'")
    ),
    (
        "email",
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "<redacted-email>",
    ),
    (
        "runId",
        re.compile(r"\b\d{8}T\d{6}Z-[0-9a-f]{32}\b"),
        "<redacted-run-id>",
    ),
    (
        "guid",
        re.compile(
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
        ),
        "<redacted-guid>",
    ),
    (
        "windowsUserPath",
        re.compile(_WINDOWS_USER_PATH),
        "<redacted-local-path>",
    ),
    (
        "posixUserPath",
        re.compile(r"(?<!\w)/(?:Users|home)/[^\s'\"`,;)}\]]+"),
        "<redacted-local-path>",
    ),
    (
        "uncPath",
        re.compile(r"(?<!:)\\{2,4}[A-Za-z0-9._-]+\\{1,2}[^\s'\"`,;)}\]]+"),
        "<redacted-unc-path>",
    ),
)

_SCAN_RULES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("pemPrivateKey", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b")),
    (
        "azureConnString",
        re.compile(
            r"(?i)\b(?:DefaultEndpointsProtocol=https?;[^\s'\"`}\]]*(?:AccountKey|SharedAccessSignature)="
            r"|Endpoint=sb://[^\s'\"`}\]]*SharedAccessKey=)"
        ),
    ),
    (
        "authHeader",
        re.compile(
            r"(?i)(['\"`]?)Authorization\1\s*:\s*['\"`]?(?:Bearer|Basic|Token|ApiKey)\s+(?!<redacted-)[^\s'\"`,;)}\]]+"
        ),
    ),
    ("bearerToken", re.compile(r"(?i)\b(?:Bearer|Basic)\s+(?!<redacted-)[A-Za-z0-9._~+/=-]{12,}")),
    ("githubToken", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,})\b")),
    ("armResourceId", re.compile(r"(?i)/subscriptions/[0-9a-f-]{8,}")),
    ("sasQuery", re.compile(r"(?i)[?&]sig=(?!<redacted-)[^&\s'\"`]+")),
    ("internalUrl", re.compile(_INTERNAL_URL_SCAN)),
    *(
        (
            "secretAssignment",
            re.compile(
                rf"(?i)(?<![A-Za-z0-9])(?:{_SECRET_KEY_NAMES})\b['\"`]?\s*[:=]\s*{_quoted_body(q)}"
            ),
        )
        for q in ('"', "'", "`")
    ),
    (
        "secretAssignment",
        re.compile(
            rf"(?i)(?<![A-Za-z0-9])(?:{_SECRET_KEY_NAMES})\b['\"`]?\s*[:=]\s*(?!['\"`])(?!<redacted-)[^\s,'\"`;}}\]]+"
        ),
    ),
    *(
        (
            "cliSecretFlag",
            re.compile(
                rf"(?i)--(?:[A-Za-z0-9]+[_-])*(?:{_SECRET_KEY_NAMES})\s+{_quoted_body(q)}"
            ),
        )
        for q in ('"', "'", "`")
    ),
    (
        "cliSecretFlag",
        re.compile(
            rf"(?i)--(?:[A-Za-z0-9]+[_-])*(?:{_SECRET_KEY_NAMES})\s+(?!['\"`])(?!<redacted-)(?!-)[^\s'\"`,;)}}\]]+"
        ),
    ),
    (
        "kqlLiteral",
        re.compile(
            rf"(?i)\|\s*where\b[^\n|]*?{_KQL_LIST_OPERATORS}\s*\((?!<redacted-kql-literals>\))"
        ),
    ),
    *(
        (
            "kqlLiteral",
            re.compile(rf"(?i)\|\s*where\b[^\n|]*?{_KQL_OPERATORS}[\s(]+{_quoted_body(q)}"),
        )
        for q in ('"', "'")
    ),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("runId", re.compile(r"\b\d{8}T\d{6}Z-[0-9a-f]{32}\b")),
    (
        "guid",
        re.compile(
            r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
        ),
    ),
    ("windowsUserPath", re.compile(_WINDOWS_USER_PATH)),
    ("posixUserPath", re.compile(r"(?<!\w)/(?:Users|home)/[^\s'\"`,;)}\]]+")),
    ("uncPath", re.compile(r"(?<!:)\\{2,4}[A-Za-z0-9._-]+\\{1,2}[^\s'\"`,;)}\]]+")),
)


def sanitize_text(
    text: str,
    *,
    repo_root: Path | None = None,
    max_length: int | None = None,
) -> tuple[str, dict[str, int]]:
    """Redact PII, secrets, GUIDs, and local paths while preserving repo-relative paths."""
    counts: Counter[str] = Counter()
    cleaned = str(text or "")

    if repo_root is not None:
        resolved_root = str(repo_root.expanduser().resolve())
        posix_root = resolved_root.replace("\\", "/")
        prefixes = {
            resolved_root + "\\",
            resolved_root + "/",
            resolved_root,
            posix_root + "/",
            posix_root,
        }
        for prefix in sorted(prefixes, key=len, reverse=True):
            if prefix and prefix in cleaned:
                occurrences = cleaned.count(prefix)
                cleaned = cleaned.replace(prefix, "")
                counts["repoRootPrefix"] += occurrences

    for category, pattern, replacement in _REDACTION_RULES:
        cleaned, hits = pattern.subn(replacement, cleaned)
        if hits:
            counts[category] += hits

    if max_length is not None and len(cleaned) > max_length:
        cleaned = cleaned[: max_length - 3].rstrip() + "..."

    return cleaned, dict(counts)


def scan_public_markdown(markdown: str) -> dict[str, Any]:
    """Scan a drafted public GitHub issue body for residual PII or secrets.

    Returns counts by category only and never echoes matched sensitive values.
    """
    findings: dict[str, int] = {}
    for category, pattern in _SCAN_RULES:
        hits = len(pattern.findall(markdown or ""))
        if hits:
            findings[category] = findings.get(category, 0) + hits
    total = sum(findings.values())
    return {
        "safe": total == 0,
        "findings": findings,
        "totalFindings": total,
    }


def _find_repo_root(start: Path | None = None) -> Path | None:
    anchor = (start or Path(__file__)).expanduser().resolve()
    for candidate in (anchor, *anchor.parents):
        if (candidate / ".git").exists():
            return candidate
    return None


def _git_metadata(repo_root: Path | None, solution_root: Path | None) -> dict[str, Any]:
    if repo_root is None:
        return {
            "commit": None,
            "dirtyToolkit": None,
            "dirtySolutionCount": 0,
        }
    try:
        sha_proc = subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=5,
        )
        commit = sha_proc.stdout.strip() if sha_proc.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        commit = None

    dirty_toolkit = False
    dirty_solution_count = 0
    solution_prefix: str | None = None
    if solution_root is not None:
        try:
            solution_prefix = solution_root.resolve().relative_to(repo_root).as_posix() + "/"
        except ValueError:
            solution_prefix = None

    try:
        status_proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(repo_root),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=5,
        )
        if status_proc.returncode == 0:
            for line in status_proc.stdout.splitlines():
                rel = line[3:].strip().strip('"').replace("\\", "/")
                if rel.startswith("Tools/SentinelToXDRMigration/") or rel.startswith(".github/"):
                    dirty_toolkit = True
                if solution_prefix and rel.startswith(solution_prefix):
                    dirty_solution_count += 1
    except (OSError, subprocess.SubprocessError):
        # Git metadata is optional for issue context; ignore unavailable or failing git calls.
        pass

    return {
        "commit": commit,
        "dirtyToolkit": dirty_toolkit,
        "dirtySolutionCount": dirty_solution_count,
    }


def _safe_doctor_summary(solution: str | Path | None) -> dict[str, str]:
    try:
        raw = run_doctor(solution=solution)
    except Exception:
        return {"doctor": "failed"}
    checks = raw.get("checks")
    summary: dict[str, str] = {}
    if isinstance(checks, list):
        for item in checks:
            if not isinstance(item, dict):
                continue
            name = item.get("name")
            status = item.get("status")
            if isinstance(name, str) and isinstance(status, str):
                summary[name] = status
    elif isinstance(checks, dict):
        for name, item in checks.items():
            if isinstance(item, dict) and isinstance(item.get("status"), str):
                summary[str(name)] = item["status"]
    return summary


def _read_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _extract_public_files(
    run_dir: Path,
    solution_root: Path,
    repo_root: Path | None,
) -> list[str]:
    files: list[str] = []
    seen: set[str] = set()
    try:
        solution_rel = (
            solution_root.resolve().relative_to(repo_root).as_posix()
            if repo_root is not None
            else f"Solutions/{solution_root.name}"
        )
    except ValueError:
        solution_rel = f"Solutions/{solution_root.name}"

    for report_file in (
        "manifest.json",
        "structural-validation.json",
        "runtime-validation.graph.json",
        "runtime-validation.triage-mcp.json",
        "runtime-validation.log-analytics-cli.json",
        "runtime-validation.azure-monitor-sdk.json",
    ):
        payload = _read_json(run_dir / report_file)
        for key in ("results", "rules", "items", "entries"):
            entries = payload.get(key)
            if not isinstance(entries, list):
                continue
            for item in entries:
                if not isinstance(item, dict):
                    continue
                status = str(item.get("status") or "").lower()
                if status in {"passed", "valid", "converted", "migrated"}:
                    continue
                for path_key in ("target", "source", "file", "path", "targetPath", "sourcePath"):
                    raw_path = item.get(path_key)
                    if not isinstance(raw_path, str) or not raw_path.strip():
                        continue
                    sanitized_raw, _ = sanitize_text(raw_path.strip(), repo_root=repo_root)
                    if "<redacted-" in sanitized_raw:
                        continue
                    normalized = sanitized_raw.replace("\\", "/")
                    if re.match(r"^[A-Za-z]:/", normalized) or normalized.startswith("//"):
                        continue
                    if normalized.startswith("/"):
                        if "/Solutions/" not in normalized:
                            continue
                        normalized = normalized[normalized.index("/Solutions/") + 1 :]
                    elif "Solutions/" in normalized:
                        normalized = normalized[normalized.index("Solutions/") :]
                    else:
                        normalized = f"{solution_rel}/{normalized.lstrip('./')}"
                    if not normalized.startswith("Solutions/") or ".." in normalized.split("/"):
                        continue
                    if not scan_public_markdown(normalized)["safe"]:
                        continue
                    if normalized not in seen:
                        seen.add(normalized)
                        files.append(normalized)
                        if len(files) >= MAX_AFFECTED_FILES:
                            return files
    return files


def _resolve_run_directory(solution_root: Path, run_id: str | None) -> tuple[Path | None, str | None]:
    try:
        base = reports_base(solution_root)
    except ValueError:
        return None, None
    if run_id:
        try:
            safe_run_id = _validate_run_id(run_id)
        except ValueError:
            return None, None
        candidate = base / safe_run_id
        return (candidate if candidate.is_dir() else None), safe_run_id
    try:
        runs = list_runs(solution_root)
    except ValueError:
        runs = []
    if runs:
        latest = runs[-1]
        return base / latest, latest
    if base.is_dir() and (
        (base / "workflow-state.json").is_file()
        or (base / "sentinel-xdr-migration.log").is_file()
    ):
        return base, None
    return None, None


def resolve_local_logs_directory(
    solution: str | Path | None = None,
    *,
    run_id: str | None = None,
) -> str | None:
    """Return the local run logs path for private operator reference only (never stdout JSON)."""
    if not solution:
        return None
    solution_root = Path(solution).expanduser().resolve()
    if not solution_root.exists():
        return None
    run_dir, _ = _resolve_run_directory(solution_root, run_id)
    return str(run_dir) if run_dir is not None and run_dir.is_dir() else None


def collect_issue_context(
    solution: str | Path | None = None,
    *,
    run_id: str | None = None,
    log_lines: int = 30,
    include_doctor: bool = True,
    repo_root: Path | None = None,
) -> dict[str, Any]:
    """Collect read-only, public-safe diagnostic context for a GitHub issue."""
    clamped_lines = max(0, min(int(log_lines), MAX_LOG_LINES))
    solution_root = Path(solution).expanduser().resolve() if solution else None
    resolved_repo = repo_root or _find_repo_root(solution_root)
    redactions: Counter[str] = Counter()

    git_info = _git_metadata(resolved_repo, solution_root)
    environment = {
        "toolVersion": __version__,
        "pythonVersion": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        "os": sys.platform,
        "gitCommit": git_info["commit"],
        "gitDirtyToolkit": git_info["dirtyToolkit"],
        "gitDirtySolutionCount": git_info["dirtySolutionCount"],
    }

    doctor_summary = _safe_doctor_summary(solution_root) if include_doctor else {}

    solution_info: dict[str, Any] = {
        "name": _public_solution_name(solution_root.name) if solution_root else None,
        "profile": None,
        "runPresent": False,
    }
    workflow_info: dict[str, Any] = {
        "stages": {},
        "blockerCount": 0,
        "topBlockers": [],
    }
    counts: dict[str, dict[str, int]] = {}
    affected_files: list[str] = []
    log_excerpt: list[str] = []

    if solution_root is not None and solution_root.exists():
        run_dir, _ = _resolve_run_directory(solution_root, run_id)
        if run_dir is not None and run_dir.is_dir():
            solution_info["runPresent"] = True

            state = _read_json(run_dir / "workflow-state.json")
            if state:
                context = state.get("context") if isinstance(state.get("context"), dict) else {}
                profile = context.get("workflowProfile") or state.get("profile")
                if isinstance(profile, str) and profile in {"authoring", "qualification"}:
                    solution_info["profile"] = profile

                wf_status = state.get("workflowStatus")
                if isinstance(wf_status, str) and wf_status in {
                    "inProgress",
                    "blocked",
                    "failed",
                    "completed",
                    "partialCompleted",
                }:
                    workflow_info["status"] = wf_status

                stages = state.get("stages")
                if isinstance(stages, dict):
                    for stage_name, stage_data in stages.items():
                        if not isinstance(stage_data, dict):
                            continue
                        raw_status = stage_data.get("status")
                        stage_status = raw_status if raw_status in STATUSES else "unknown"
                        entry: dict[str, Any] = {"status": stage_status}
                        raw_message = stage_data.get("message")
                        if not (isinstance(raw_message, str) and raw_message.strip()):
                            notes = stage_data.get("notes")
                            if isinstance(notes, list):
                                non_empty = [n for n in notes if isinstance(n, str) and n.strip()]
                                if non_empty:
                                    raw_message = non_empty[-1]
                        if isinstance(raw_message, str) and raw_message.strip():
                            sanitized_msg, counts_delta = sanitize_text(
                                raw_message,
                                repo_root=resolved_repo,
                                max_length=MAX_MESSAGE_LENGTH,
                            )
                            redactions.update(counts_delta)
                            entry["message"] = sanitized_msg
                        workflow_info["stages"][str(stage_name)] = entry

                raw_blockers: Any = []
                total_blocker_count: int | None = None
                if run_id is None:
                    try:
                        from solution_manager.core.workflow import workflow_status

                        computed = workflow_status(solution_root)
                        rec = None
                        if isinstance(computed, dict):
                            rec = (
                                computed.get("nextStepRecommendation")
                                or computed.get("nextBlockerReview")
                                or computed.get("recommendation")
                            )
                        if isinstance(rec, dict):
                            rec_blockers = rec.get("topBlockers")
                            if isinstance(rec_blockers, list) and rec_blockers:
                                raw_blockers = rec_blockers
                                raw_count = rec.get("blockerCount")
                                if isinstance(raw_count, int) and raw_count >= len(rec_blockers):
                                    total_blocker_count = raw_count
                    except Exception:
                        # workflow_status() is best-effort; fall back to state/stage inspection.
                        pass

                if not raw_blockers:
                    rec_in_state_raw = (
                        state.get("nextStepRecommendation")
                        or state.get("nextBlockerReview")
                        or state.get("recommendation")
                    )
                    rec_in_state = (
                        rec_in_state_raw
                        if isinstance(rec_in_state_raw, dict)
                        else {}
                    )
                    raw_blockers = (
                        rec_in_state.get("topBlockers")
                        or state.get("topBlockers")
                        or state.get("blockers")
                        or []
                    )

                if not raw_blockers and workflow_info["stages"]:
                    raw_blockers = [
                        {
                            "stage": stage_name,
                            "status": stage_entry["status"],
                            "label": stage_entry.get("message")
                            or f"{stage_name} {stage_entry['status']}",
                        }
                        for stage_name, stage_entry in workflow_info["stages"].items()
                        if stage_entry.get("status") in {"blocked", "failed"}
                    ]

                if isinstance(raw_blockers, list):
                    sanitized_blockers: list[dict[str, Any]] = []
                    for blocker in raw_blockers[:MAX_BLOCKERS]:
                        if isinstance(blocker, dict):
                            item: dict[str, Any] = {}
                            for field in ("category", "stage", "status"):
                                val = blocker.get(field)
                                if isinstance(val, str) and val.strip():
                                    clean_val, delta = sanitize_text(
                                        val, repo_root=resolved_repo, max_length=120
                                    )
                                    redactions.update(delta)
                                    item[field] = clean_val
                            label = blocker.get("label") or blocker.get("message")
                            if isinstance(label, str) and label.strip():
                                clean_label, delta = sanitize_text(
                                    label, repo_root=resolved_repo, max_length=200
                                )
                                redactions.update(delta)
                                item["label"] = clean_label
                            if item:
                                sanitized_blockers.append(item)
                        elif isinstance(blocker, str) and blocker.strip():
                            clean_label, delta = sanitize_text(
                                blocker, repo_root=resolved_repo, max_length=200
                            )
                            redactions.update(delta)
                            sanitized_blockers.append({"label": clean_label})
                    workflow_info["topBlockers"] = sanitized_blockers
                    workflow_info["blockerCount"] = (
                        total_blocker_count
                        if total_blocker_count is not None
                        else len(raw_blockers)
                    )

            for report_key, filename in REPORTS.items():
                payload = _read_json(run_dir / filename)
                if not payload:
                    continue
                report_counts = {
                    field: payload[field]
                    for field in COUNTS
                    if type(payload.get(field)) is int and payload[field] >= 0
                }
                if report_counts:
                    counts[report_key] = report_counts

            affected_files = _extract_public_files(run_dir, solution_root, resolved_repo)

            log_path = run_dir / "sentinel-xdr-migration.log"
            if clamped_lines > 0 and log_path.is_file():
                try:
                    raw_lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
                    for line in raw_lines[-clamped_lines:]:
                        clean_line, delta = sanitize_text(
                            line,
                            repo_root=resolved_repo,
                            max_length=MAX_MESSAGE_LENGTH,
                        )
                        redactions.update(delta)
                        log_excerpt.append(clean_line)
                except OSError:
                    # Log excerpt is optional; skip if the local log file cannot be read.
                    pass

    return {
        "schemaVersion": "1.0",
        "generatedAtUtc": datetime.now(timezone.utc).isoformat(),
        "environment": environment,
        "doctor": doctor_summary,
        "solution": solution_info,
        "workflow": workflow_info,
        "counts": counts,
        "affectedPublicFiles": affected_files,
        "logExcerpt": log_excerpt,
        "redactionSummary": dict(redactions),
    }
