from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from solution_manager import __version__
from solution_manager.qualification.graph_auth import validate_delegated_graph_claims
from solution_manager.qualification.graph_client_config import (
    DEFAULT_GRAPH_CLIENT_ID,
    azure_cli_profile,
    configure_graph_client,
    configured_azure_cli_profile,
    configure_azure_cli_profile,
    graph_auth_record_path,
    graph_token_cache_name,
    ensure_private_state_root,
    restrict_private_permissions,
    verify_graph_auth_binding,
    write_graph_auth_metadata,
)

LOG_ANALYTICS_RESOURCE = "https://api.loganalytics.io"
GRAPH_SCOPE = "https://graph.microsoft.com/ThreatHunting.Read.All"
GRAPH_CLIENT_ID = DEFAULT_GRAPH_CLIENT_ID
DEFAULT_STATE_DIR = Path.home() / ".sentinel-xdr-migration"
AUTH_RECORD_NAME = "advanced-hunting-auth-record.json"
CONFIG_NAME = "config.json"
SETUP_STATE_NAME = "setup-state.json"
TOKEN_CACHE_NAME = "sentinel_xdr_migration_advanced_hunting"

CommandRunner = Callable[..., subprocess.CompletedProcess[str]]


def _state_dir(state_dir: str | Path | None = None) -> Path:
    configured = state_dir or os.getenv("SENTINEL_XDR_MIGRATION_STATE_DIR")
    return Path(configured).expanduser() if configured else DEFAULT_STATE_DIR


def _run(
    command: Sequence[str], runner: CommandRunner = subprocess.run
) -> subprocess.CompletedProcess[str]:
    return runner(
        list(command),
        capture_output=True,
        text=True,
        check=False,
    )


def _command_status(
    name: str,
    command: Sequence[str],
    *,
    runner: CommandRunner,
    azure_config_dir: str | Path | None = None,
) -> dict[str, Any]:
    executable = shutil.which(command[0])
    if executable is None:
        return {
            "name": name,
            "status": "failed",
            "detail": f"{command[0]} is not installed or not on PATH",
        }
    resolved_command = [executable, *command[1:]]
    effective_profile = azure_config_dir
    if (
        effective_profile is None
        and command
        and Path(command[0]).stem.lower() == "az"
    ):
        effective_profile = configured_azure_cli_profile(_state_dir())
    with azure_cli_profile(effective_profile):
        result = _run(resolved_command, runner)
    if result.returncode == 0:
        return {"name": name, "status": "passed", "detail": None}
    detail = (result.stderr or result.stdout).strip()
    return {
        "name": name,
        "status": "failed",
        "detail": detail[-1000:] if detail else f"command exited {result.returncode}",
    }


def _load_auth_record(path: Path):
    if not path.exists():
        return None
    from azure.identity import AuthenticationRecord

    try:
        return AuthenticationRecord.deserialize(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return value if isinstance(value, dict) else {}


def configure_workspace(
    workspace_resource_id: str,
    *,
    workspace_customer_id: str | None = None,
    tenant_id: str | None = None,
    subscription_id: str | None = None,
    state_dir: str | Path | None = None,
) -> dict[str, Any]:
    normalized = workspace_resource_id.strip().rstrip("/")
    lowered = normalized.lower()
    if not (
        lowered.startswith("/subscriptions/")
        and "/resourcegroups/" in lowered
        and "/providers/microsoft.operationalinsights/workspaces/" in lowered
    ):
        raise ValueError("workspace-resource-id must be a full Log Analytics ARM ID")
    workspace_subscription_id = normalized.split("/")[2]
    if (
        subscription_id
        and workspace_subscription_id.lower() != subscription_id.strip().lower()
    ):
        raise ValueError(
            "workspace ARM ID subscription does not match subscription-id"
        )

    state_root = _state_dir(state_dir)
    ensure_private_state_root(state_root)
    config_path = state_root / CONFIG_NAME
    config = _read_json(config_path)
    config["workspaceResourceId"] = normalized
    if workspace_customer_id:
        config["workspaceId"] = workspace_customer_id.strip()
    if tenant_id:
        config["tenantId"] = tenant_id.strip()
    if subscription_id:
        config["subscriptionId"] = subscription_id.strip()
    config_path.write_text(
        json.dumps(config, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return {
        "status": "configured",
        "workspaceResourceId": normalized,
        "workspaceCustomerId": config.get("workspaceId"),
        "tenantId": config.get("tenantId"),
        "subscriptionId": config.get("subscriptionId"),
        "configPath": str(config_path),
    }


def _advanced_hunting_status(
    state_root: Path, tenant_id: str | None = None, *, probe: bool = False
) -> dict[str, Any]:
    if not probe:
        return {
            "name": "advancedHunting",
            "status": "notRun",
            "detail": "Graph authentication and access require an explicitly scoped runtime read",
        }
    try:
        from azure.core.exceptions import ClientAuthenticationError
        from azure.identity import (
            AuthenticationRequiredError,
            DeviceCodeCredential,
            TokenCachePersistenceOptions,
        )
    except ImportError:
        return {
            "name": "advancedHunting",
            "status": "failed",
            "detail": "azure-identity is not installed",
        }
    from solution_manager.qualification.graph_client_config import resolve_graph_client_id

    client_id = resolve_graph_client_id(state_root, "advancedHunting")
    record_path = graph_auth_record_path(
        state_root, "advancedHunting", client_id, AUTH_RECORD_NAME
    )
    record = _load_auth_record(record_path)
    if record is None:
        return {
            "name": "advancedHunting",
            "status": "failed",
            "detail": "one-time Microsoft Graph device-code sign-in is required",
        }
    try:
        verify_graph_auth_binding(
            record_path,
            record,
            purpose="advancedHunting",
            client_id=client_id,
            tenant_id=tenant_id,
        )
    except ValueError as exc:
        return {"name": "advancedHunting", "status": "failed", "detail": str(exc)}
    tenant_id = tenant_id or getattr(record, "tenant_id", None)
    credential = DeviceCodeCredential(
        client_id=client_id,
        tenant_id=tenant_id,
        authentication_record=record,
        cache_persistence_options=TokenCachePersistenceOptions(
            name=graph_token_cache_name(
                "advancedHunting", client_id, TOKEN_CACHE_NAME
            )
        ),
        disable_automatic_authentication=True,
    )
    try:
        access_token = credential.get_token(GRAPH_SCOPE).token
    except (AuthenticationRequiredError, ClientAuthenticationError) as exc:
        return {
            "name": "advancedHunting",
            "status": "failed",
            "detail": f"cached sign-in needs renewal: {exc}",
        }
    from solution_manager.qualification.graph_readiness import _token_claims

    try:
        scope_diagnostics = validate_delegated_graph_claims(
            _token_claims(access_token),
            tenant_id=tenant_id or "",
            required_scopes=(GRAPH_SCOPE,),
            purpose="Advanced Hunting",
        )
    except RuntimeError as exc:
        return {
            "name": "advancedHunting",
            "status": "failed",
            "detail": str(exc),
        }
    return {
        "name": "advancedHunting",
        "status": "passed",
        "detail": "a Graph access token was obtained; provider authorization was not tested",
        "scopeDiagnostics": scope_diagnostics["delegatedScopes"],
    }


def _sentinel_authentication_status(
    *, runner: CommandRunner, probe: bool, azure_config_dir: str | None = None
) -> dict[str, Any]:
    if not probe:
        return {
            "name": "sentinelAuthentication",
            "status": "notRun",
            "detail": "Log Analytics authentication and access require an explicitly scoped runtime read",
        }
    with azure_cli_profile(azure_config_dir):
        result = _command_status(
            "sentinelAuthentication",
            (
                "az",
                "account",
                "get-access-token",
                "--resource",
                LOG_ANALYTICS_RESOURCE,
                "--query",
                "expiresOn",
                "--output",
                "tsv",
            ),
            runner=runner,
        )
    result["name"] = "sentinelAuthentication"
    if result["status"] == "passed":
        result["detail"] = "an access token was obtained; provider authorization was not tested"
    return result


UPSTREAM_REPO_URL = "https://github.com/Azure/Azure-Sentinel.git"
DEFAULT_VERSION_BRANCH = "master"
AGENT_FILE_REL_PATH = ".github/agents/xdr-solution-manager.agent.md"
PYPROJECT_REL_PATH = "Tools/SentinelToXDRMigration/pyproject.toml"
_GIT_REF_SEGMENT_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]*$")
_AZURE_SENTINEL_REMOTE_PATTERN = re.compile(
    r"^(?:https://(?:[^@\s/]+@)?github\.com/|ssh://git@github\.com/|git@github\.com:)azure/azure-sentinel(?:\.git)?/?$",
    re.IGNORECASE,
)
_SEMVER_PATTERN = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
_AGENT_VERSION_PATTERN = re.compile(
    r"(?m)^\*\*Version:\*\*\s*`?(\d+\.\d+\.\d+)`?\s*$"
)
_FRONTMATTER_VERSION_PATTERN = re.compile(
    r"(?m)^version:\s*[\"']?(\d+\.\d+\.\d+)[\"']?\s*$"
)


def _validate_git_ref_part(value: str, label: str) -> str:
    cleaned = value.strip()
    if (
        not cleaned
        or not _GIT_REF_SEGMENT_PATTERN.match(cleaned)
        or ".." in cleaned
        or cleaned.endswith("/")
        or cleaned.endswith(".lock")
    ):
        raise ValueError(f"invalid git {label}: {value!r}")
    return cleaned


def _parse_semver(version: str | None) -> tuple[int, int, int] | None:
    if not isinstance(version, str):
        return None
    match = _SEMVER_PATTERN.match(version.strip())
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def parse_agent_version(markdown_text: str) -> str | None:
    match = _AGENT_VERSION_PATTERN.search(markdown_text)
    if match:
        return match.group(1)
    if markdown_text.startswith("---"):
        parts = markdown_text.split("---", 2)
        if len(parts) >= 3:
            fm_match = _FRONTMATTER_VERSION_PATTERN.search(parts[1])
            if fm_match:
                return fm_match.group(1)
    return None


def _parse_pyproject_version(toml_text: str) -> str | None:
    try:
        parsed = tomllib.loads(toml_text)
    except (ValueError, tomllib.TOMLDecodeError):
        return None
    project = parsed.get("project")
    if isinstance(project, dict):
        version = project.get("version")
        if _parse_semver(version) is not None:
            return version.strip()
    return None


def _default_repo_root() -> Path:
    resolved = Path(__file__).resolve()
    if len(resolved.parents) > 4:
        candidate = resolved.parents[4]
        if (candidate / ".git").exists() or (candidate / AGENT_FILE_REL_PATH).exists():
            return candidate
    cwd = Path.cwd().resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / ".git").exists() or (candidate / AGENT_FILE_REL_PATH).exists():
            return candidate
    return cwd


def _run_git(
    command: Sequence[str],
    *,
    runner: CommandRunner,
    timeout_seconds: int,
) -> subprocess.CompletedProcess[str] | None:
    try:
        return runner(
            list(command),
            capture_output=True,
            text=True,
            check=False,
            stdin=subprocess.DEVNULL,
            env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
            timeout=timeout_seconds,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def _resolve_azure_sentinel_remote(
    git_exe: str,
    root: Path,
    *,
    runner: CommandRunner,
    timeout_seconds: int,
) -> str | None:
    remote_result = _run_git(
        (git_exe, "-C", str(root), "remote", "-v"),
        runner=runner,
        timeout_seconds=timeout_seconds,
    )
    if remote_result is None or remote_result.returncode != 0:
        return None
    matches: list[str] = []
    for line in remote_result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3 or parts[2] != "(fetch)":
            continue
        name, url = parts[0], parts[1]
        if _AZURE_SENTINEL_REMOTE_PATTERN.match(url):
            try:
                validated = _validate_git_ref_part(name, "remote")
            except ValueError:
                continue
            if validated not in matches:
                matches.append(validated)
    for preferred in ("upstream", "origin"):
        if preferred in matches:
            return preferred
    return matches[0] if matches else None


def check_agent_version(
    *,
    remote: str | None = None,
    branch: str = DEFAULT_VERSION_BRANCH,
    fetch: bool = True,
    timeout_seconds: int = 10,
    repo_root: str | Path | None = None,
    runner: CommandRunner = subprocess.run,
) -> dict[str, Any]:
    validated_branch = _validate_git_ref_part(branch, "branch")
    explicit_remote = (
        _validate_git_ref_part(remote, "remote") if remote is not None else None
    )
    local_version = __version__
    local_semver = _parse_semver(local_version)
    root = Path(repo_root) if repo_root is not None else _default_repo_root()

    def _unknown(
        detail: str,
        *,
        target_remote: str,
        ref: str,
        fetched: bool = False,
    ) -> dict[str, Any]:
        return {
            "name": "agentVersion",
            "status": "unknown",
            "currentVersion": local_version,
            "remoteVersion": None,
            "remote": target_remote,
            "branch": validated_branch,
            "ref": ref,
            "fetched": fetched,
            "upToDate": None,
            "updateAvailable": None,
            "message": (
                f"XDR Solution Manager version is {local_version}. "
                f"Could not check {ref} for newer versions ({detail})."
            ),
            "detail": detail,
        }

    git_exe = shutil.which("git")
    if git_exe is None:
        fallback_remote = explicit_remote or UPSTREAM_REPO_URL
        fallback_ref = (
            f"{explicit_remote}/{validated_branch}"
            if explicit_remote
            else f"Azure/Azure-Sentinel:{validated_branch}"
        )
        return _unknown(
            "git is not installed or not on PATH",
            target_remote=fallback_remote,
            ref=fallback_ref,
        )

    resolved_remote = explicit_remote or _resolve_azure_sentinel_remote(
        git_exe, root, runner=runner, timeout_seconds=timeout_seconds
    )
    use_url_fetch = resolved_remote is None
    fetch_target = UPSTREAM_REPO_URL if use_url_fetch else resolved_remote
    display_ref = (
        f"Azure/Azure-Sentinel:{validated_branch}"
        if use_url_fetch
        else f"{resolved_remote}/{validated_branch}"
    )

    if use_url_fetch and not fetch:
        return _unknown(
            "no local git remote points to Azure/Azure-Sentinel and --no-fetch was specified",
            target_remote=fetch_target,
            ref=display_ref,
            fetched=False,
        )

    fetched = False
    if fetch:
        fetch_result = _run_git(
            (
                git_exe,
                "-C",
                str(root),
                "fetch",
                "--quiet",
                "--no-tags",
                "--",
                fetch_target,
                validated_branch,
            ),
            runner=runner,
            timeout_seconds=timeout_seconds,
        )
        if fetch_result is None:
            return _unknown(
                f"timed out or failed while fetching {display_ref}",
                target_remote=fetch_target,
                ref=display_ref,
            )
        if fetch_result.returncode != 0:
            return _unknown(
                f"git fetch exited {fetch_result.returncode}",
                target_remote=fetch_target,
                ref=display_ref,
            )
        fetched = True

    git_treeish = (
        "FETCH_HEAD" if fetched else f"{resolved_remote}/{validated_branch}"
    )

    remote_version: str | None = None
    agent_show = _run_git(
        (git_exe, "-C", str(root), "show", f"{git_treeish}:{AGENT_FILE_REL_PATH}"),
        runner=runner,
        timeout_seconds=timeout_seconds,
    )
    if agent_show is not None and agent_show.returncode == 0:
        remote_version = parse_agent_version(agent_show.stdout)

    if remote_version is None:
        pyproject_show = _run_git(
            (git_exe, "-C", str(root), "show", f"{git_treeish}:{PYPROJECT_REL_PATH}"),
            runner=runner,
            timeout_seconds=timeout_seconds,
        )
        if pyproject_show is not None and pyproject_show.returncode == 0:
            remote_version = _parse_pyproject_version(pyproject_show.stdout)

    remote_semver = _parse_semver(remote_version)
    if remote_semver is None or local_semver is None:
        return _unknown(
            f"unable to read a valid semantic version from {display_ref}",
            target_remote=fetch_target,
            ref=display_ref,
            fetched=fetched,
        )

    if remote_semver > local_semver:
        status = "updateAvailable"
        up_to_date = False
        update_available = True
        message = (
            f"A newer XDR Solution Manager version ({remote_version}) is available on {display_ref} "
            f"(current: {local_version}). Pull the latest changes from {display_ref} to update."
        )
        detail = f"newer version {remote_version} available on {display_ref}"
    elif remote_semver == local_semver:
        status = "upToDate"
        up_to_date = True
        update_available = False
        message = f"XDR Solution Manager is up to date (version {local_version}, matches {display_ref})."
        detail = f"matches {display_ref} ({remote_version})"
    else:
        status = "ahead"
        up_to_date = True
        update_available = False
        message = (
            f"XDR Solution Manager is up to date and ahead of {display_ref} "
            f"(local: {local_version}, {display_ref}: {remote_version})."
        )
        detail = f"local {local_version} is ahead of {display_ref} ({remote_version})"

    return {
        "name": "agentVersion",
        "status": status,
        "currentVersion": local_version,
        "remoteVersion": remote_version,
        "remote": fetch_target,
        "branch": validated_branch,
        "ref": display_ref,
        "fetched": fetched,
        "upToDate": up_to_date,
        "updateAvailable": update_available,
        "message": message,
        "detail": detail,
    }


def doctor(
    *,
    state_dir: str | Path | None = None,
    runner: CommandRunner = subprocess.run,
    environment: Mapping[str, str] | None = None,
    solution: str | Path | None = None,
    probe_authentication: bool = False,
    check_version: bool = False,
    version_remote: str | None = None,
    version_branch: str = DEFAULT_VERSION_BRANCH,
    fetch_version: bool = True,
) -> dict[str, Any]:
    state_root = _state_dir(state_dir)
    env = environment if environment is not None else os.environ
    azure_config_dir = configured_azure_cli_profile(state_root)
    setup_state = state_root / SETUP_STATE_NAME
    config = _read_json(state_root / CONFIG_NAME)

    python_supported = sys.version_info[:2] in {(3, 11), (3, 12)}
    python_status = {
        "name": "python",
        "status": "passed" if python_supported else "failed",
        "detail": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
    }
    with azure_cli_profile(azure_config_dir):
        azure_cli = _command_status(
            "azureCli",
            ("az", "version", "--output", "none"),
            runner=runner,
            azure_config_dir=azure_config_dir,
        )
    sentinel_auth = _sentinel_authentication_status(
        runner=runner,
        probe=probe_authentication,
        azure_config_dir=azure_config_dir,
    )
    workspace_id = env.get("LA_WORKSPACE_ID") or config.get("workspaceId")
    workspace_resource_id = config.get("workspaceResourceId")
    tenant_id = env.get("AZURE_TENANT_ID") or config.get("tenantId")
    subscription_id = env.get("AZURE_SUBSCRIPTION_ID") or config.get("subscriptionId")
    resolved_subscription_id = subscription_id
    missing_binding = [
        name
        for name, value in {
            "tenantId": tenant_id,
            "workspaceResourceId": workspace_resource_id,
            "workspaceCustomerId": workspace_id,
        }.items()
        if not value
    ]
    if missing_binding:
        workspace_status = "unknown"
        workspace_detail = "incomplete local target binding; missing " + ", ".join(
            missing_binding
        )
    else:
        try:
            from solution_manager.core.target_context import build_target, workspace_identity

            derived_subscription = workspace_identity(str(workspace_resource_id))[
                "subscriptionId"
            ]
            resolved_subscription_id = subscription_id or derived_subscription
            build_target(
                tenant_id=str(tenant_id),
                subscription_id=str(resolved_subscription_id),
                workspace_resource_id=str(workspace_resource_id),
                workspace_customer_id=str(workspace_id),
            )
        except (AttributeError, TypeError, ValueError) as exc:
            workspace_status = "failed"
            workspace_detail = str(exc)
        else:
            workspace_status = "passed"
            workspace_detail = "complete local workspace binding; access not tested"
    workspace = {
        "name": "sentinelWorkspace",
        "status": workspace_status,
        "detail": workspace_detail,
        "workspaceResourceId": workspace_resource_id,
        "workspaceCustomerId": workspace_id,
        "subscriptionId": resolved_subscription_id,
    }
    hunting = _advanced_hunting_status(
        state_root, config.get("tenantId"), probe=probe_authentication
    )
    checks = [python_status, azure_cli, sentinel_auth, workspace, hunting]
    version_check: dict[str, Any] | None = None
    if check_version:
        version_check = check_agent_version(
            remote=version_remote,
            branch=version_branch,
            fetch=fetch_version,
            runner=runner,
        )
        checks.append(version_check)
    runtime_ready = False

    actions: list[str] = []
    if version_check is not None and version_check["status"] == "updateAvailable":
        actions.append(version_check["message"])
    if azure_cli["status"] != "passed":
        actions.append("Run `sentinel-xdr-migration setup` to authenticate Azure CLI.")
    if workspace_status != "passed":
        actions.append(
            "Complete the exact tenant, subscription, workspace ARM ID, and customer-ID binding."
        )
    if sentinel_auth["status"] != "passed" or hunting["status"] != "passed":
        actions.append(
            "Authentication, authorization, table access, and query access remain unverified until an explicitly scoped runtime read."
        )

    result = {
        "toolVersion": __version__,
        "firstRun": not setup_state.exists(),
        "mode": "runtime" if runtime_ready else "offline",
        "conversionAvailable": python_supported,
        "runtimeValidationAvailable": runtime_ready,
        "configuredWorkspaceResourceId": workspace_resource_id,
        "configuredWorkspaceCustomerId": workspace_id,
        "configuredTenantId": config.get("tenantId"),
        "configuredSubscriptionId": resolved_subscription_id,
        "checks": checks,
        "recommendedActions": actions,
    }
    if version_check is not None:
        result["agentVersion"] = version_check
    if solution is not None:
        from solution_manager.core.target_config import doctor_solution_target

        result["solutionTarget"] = doctor_solution_target(solution)
    return result


def _login_advanced_hunting(
    state_root: Path,
    tenant_id: str | None,
    auth_method: str = "device-code",
    client_id: str | None = None,
) -> dict[str, Any]:
    from azure.identity import (
        DeviceCodeCredential,
        InteractiveBrowserCredential,
        TokenCachePersistenceOptions,
    )

    ensure_private_state_root(state_root)
    from solution_manager.qualification.graph_client_config import resolve_graph_client_id

    selected_client = resolve_graph_client_id(
        state_root, "advancedHunting", client_id
    )
    record_path = graph_auth_record_path(
        state_root, "advancedHunting", selected_client, AUTH_RECORD_NAME
    )
    common_kwargs: dict[str, Any] = {
        "client_id": selected_client,
        "cache_persistence_options": TokenCachePersistenceOptions(
            name=graph_token_cache_name(
                "advancedHunting", selected_client, TOKEN_CACHE_NAME
            )
        ),
    }
    if tenant_id:
        common_kwargs["tenant_id"] = tenant_id
    if auth_method == "browser":
        credential = InteractiveBrowserCredential(**common_kwargs)
    elif auth_method == "device-code":
        credential = DeviceCodeCredential(
            **common_kwargs,
            prompt_callback=lambda uri, code, _expires: print(
                f"Open {uri} and enter code {code}", file=sys.stderr, flush=True
            ),
        )
    else:
        raise ValueError(
            "hunting_auth_method must be 'device-code' or 'browser'"
        )
    record = credential.authenticate(scopes=[GRAPH_SCOPE])
    access_token = credential.get_token(GRAPH_SCOPE).token
    from solution_manager.qualification.graph_readiness import _token_claims

    try:
        scope_diagnostics = validate_delegated_graph_claims(
            _token_claims(access_token),
            tenant_id=getattr(record, "tenant_id", None) or tenant_id or "",
            required_scopes=(GRAPH_SCOPE,),
            purpose="Advanced Hunting",
        )
    except RuntimeError as exc:
        return {
            "name": "advancedHuntingAuthentication",
            "status": "failed",
            "detail": str(exc),
        }
    record_path.write_text(record.serialize(), encoding="utf-8")
    restrict_private_permissions(record_path, 0o600)
    write_graph_auth_metadata(
        record_path,
        purpose="advancedHunting",
        client_id=selected_client,
        tenant_id=getattr(record, "tenant_id", None) or tenant_id,
    )
    return {
        "name": "advancedHuntingAuthentication",
        "status": "completed",
        "detail": f"authenticated as {getattr(record, 'username', '') or 'user'}",
        "scopeDiagnostics": scope_diagnostics["delegatedScopes"],
    }


def setup(
    *,
    interactive: bool = False,
    tenant_id: str | None = None,
    workspace_id: str | None = None,
    skip_sentinel_auth: bool = False,
    skip_hunting_auth: bool = False,
    hunting_auth_method: str = "device-code",
    hunting_client_id: str | None = None,
    azure_config_dir: str | Path | None = None,
    state_dir: str | Path | None = None,
    runner: CommandRunner = subprocess.run,
) -> dict[str, Any]:
    state_root = _state_dir(state_dir)
    ensure_private_state_root(state_root)
    actions: list[dict[str, Any]] = []

    config_path = state_root / CONFIG_NAME
    config = _read_json(config_path)
    tenant_id = tenant_id or config.get("tenantId")
    if tenant_id:
        config["tenantId"] = tenant_id
    if workspace_id:
        config["workspaceId"] = workspace_id
    if config:
        config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    if hunting_client_id:
        configure_graph_client(
            state_root, "advancedHunting", hunting_client_id
        )
    if azure_config_dir is not None:
        configure_azure_cli_profile(state_root, azure_config_dir)
    if workspace_id:
        actions.append(
            {
                "name": "workspaceConfiguration",
                "status": "completed",
                "detail": "workspace identifier saved in the local non-secret configuration",
            }
        )

    current = doctor(
        state_dir=state_root, runner=runner, probe_authentication=True
    )
    sentinel_check = next(
        check for check in current["checks"] if check["name"] == "sentinelAuthentication"
    )
    if not skip_sentinel_auth and sentinel_check["status"] != "passed":
        if interactive:
            az_executable = shutil.which("az")
            if az_executable is None:
                actions.append(
                    {
                        "name": "sentinelAuthentication",
                        "status": "failed",
                        "detail": "Azure CLI is not installed or not on PATH",
                    }
                )
                az_executable = ""
            command = [az_executable, "login"]
            if tenant_id:
                command.extend(["--tenant", tenant_id])
            if az_executable:
                with azure_cli_profile(
                    str(azure_config_dir)
                    if azure_config_dir is not None
                    else configured_azure_cli_profile(state_root)
                ):
                    result = subprocess.run(command, check=False)
                actions.append(
                    {
                        "name": "sentinelAuthentication",
                        "status": "completed" if result.returncode == 0 else "failed",
                        "detail": None if result.returncode == 0 else "az login failed",
                    }
                )
        else:
            actions.append(
                {
                    "name": "sentinelAuthentication",
                    "status": "actionRequired",
                    "detail": "rerun setup interactively to launch `az login`",
                }
            )

    hunting_check = next(
        check for check in current["checks"] if check["name"] == "advancedHunting"
    )
    if not skip_hunting_auth and hunting_check["status"] != "passed":
        if interactive:
            try:
                actions.append(
                    _login_advanced_hunting(
                        state_root,
                        tenant_id,
                        auth_method=hunting_auth_method,
                        client_id=hunting_client_id,
                    )
                )
            except Exception as exc:
                actions.append(
                    {
                        "name": "advancedHuntingAuthentication",
                        "status": "failed",
                        "detail": f"{type(exc).__name__}: {exc}",
                    }
                )
        else:
            actions.append(
                {
                    "name": "advancedHuntingAuthentication",
                    "status": "actionRequired",
                    "detail": (
                        "rerun setup interactively for device-code or browser sign-in"
                    ),
                }
            )

    state = {
        "toolVersion": __version__,
        "initializedAt": datetime.now(timezone.utc).isoformat(),
        "interactiveAuthenticationRequested": interactive,
    }
    (state_root / SETUP_STATE_NAME).write_text(
        json.dumps(state, indent=2) + "\n", encoding="utf-8"
    )
    final_status = doctor(
        state_dir=state_root, runner=runner, probe_authentication=True
    )
    return {
        "setupCompleted": True,
        "mode": final_status["mode"],
        "actions": actions,
        "doctor": final_status,
        "message": (
            "Runtime validation is ready."
            if final_status["runtimeValidationAvailable"]
            else "Offline conversion is ready; runtime authentication can be completed later."
        ),
    }
