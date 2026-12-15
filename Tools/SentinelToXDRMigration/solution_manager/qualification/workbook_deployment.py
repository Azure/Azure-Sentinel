from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any
import urllib.parse

from solution_manager.core.artifacts import (
    artifact_path,
    existing_artifact_path,
    report_directory,
    requested_run_id,
    write_json_artifact,
)
from solution_manager.core.onboarding import (
    GRAPH_CLIENT_ID,
    _load_auth_record,
    _read_json,
    _state_dir,
)
from solution_manager.core.target_context import require_locked_target
from solution_manager.qualification.deployment import _graph_request
from solution_manager.qualification.graph_auth import (
    credential_token_scope,
    validate_delegated_graph_claims,
)
from solution_manager.qualification.graph_client_config import (
    azure_cli_credential,
    azure_cli_profile,
    configure_azure_cli_profile,
    configure_graph_client,
    configured_azure_cli_profile,
    ensure_private_state_root,
    graph_auth_record_path,
    graph_token_cache_name,
    resolve_graph_client_id,
    restrict_private_permissions,
    verify_graph_auth_binding,
    write_graph_auth_metadata,
)

WORKBOOK_DEPLOYMENT_SCOPE = "https://graph.microsoft.com/Workbooks.ReadWrite.All"
WORKBOOK_READ_SCOPE = "https://graph.microsoft.com/Workbooks.Read.All"
WORKBOOK_DEPLOYMENT_ENDPOINT = (
    "https://graph.microsoft.com/beta/security/workbooks"
)
WORKBOOK_DEPLOYMENT_OPERATION = "deploy-workbooks"
WORKBOOK_DEPLOYMENT_PLAN_FILE = "workbook-deployment-plan.json"
WORKBOOK_DEPLOYMENT_APPROVAL_FILE = "workbook-deployment-approval.json"
WORKBOOK_AUTH_RECORD_NAME = "workbooks-auth-record.json"
WORKBOOK_TOKEN_CACHE_NAME = "sentinel_xdr_migration_workbooks"
_GUID_PATTERN = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)
_TARGET_IDENTITY_KEYS = (
    "tenantId",
    "subscriptionId",
    "workspaceResourceId",
    "workspaceCustomerId",
)
_SENSITIVE_DICT_KEYS = frozenset(
    {
        "access_token",
        "accesstoken",
        "refresh_token",
        "refreshtoken",
        "id_token",
        "idtoken",
        "client_secret",
        "clientsecret",
        "authorization",
    }
)
_BEARER_TOKEN_PATTERN = re.compile(r"(?i)bearer\s+[A-Za-z0-9\-._~+/]+=*")
_JWT_PATTERN = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}(?:\.[A-Za-z0-9_-]{4,})?\b"
)
_SECRET_KV_PATTERN = re.compile(
    r'(?i)(["\']?(?:access_token|refresh_token|id_token|client_secret)["\']?'
    r'\s*[:=]\s*["\']?)([^"\'\s&,;}\]]+)(["\']?)'
)
_AUTH_HEADER_KV_PATTERN = re.compile(
    r'(?i)(["\']?authorization["\']?\s*[:=]\s*["\']?)'
    r'(?!bearer\s+\[REDACTED\])([^"\'\s,;}\]]+)(["\']?)'
)


def _redact_sensitive_text(
    text: str,
    *,
    active_tokens: Sequence[str | None] = (),
) -> str:
    """Scrub bearer tokens, JWTs, auth headers, and secret key-value pairs."""
    cleaned = str(text or "")
    for secret in active_tokens:
        if isinstance(secret, str) and secret:
            cleaned = cleaned.replace(secret, "[REDACTED]")
    cleaned = _BEARER_TOKEN_PATTERN.sub("Bearer [REDACTED]", cleaned)
    cleaned = _JWT_PATTERN.sub("[REDACTED]", cleaned)
    cleaned = _SECRET_KV_PATTERN.sub(r"\1[REDACTED]\3", cleaned)
    cleaned = _AUTH_HEADER_KV_PATTERN.sub(r"\1[REDACTED]\3", cleaned)
    return cleaned


def _redact_sensitive_value(
    value: Any,
    *,
    active_tokens: Sequence[str | None] = (),
) -> Any:
    """Recursively redact sensitive tokens and headers in structured payloads."""
    if isinstance(value, str):
        return _redact_sensitive_text(value, active_tokens=active_tokens)
    if isinstance(value, Mapping):
        redacted: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if (
                key_str.strip().casefold() in _SENSITIVE_DICT_KEYS
                and item is not None
            ):
                redacted[key_str] = "[REDACTED]"
            else:
                redacted[key_str] = _redact_sensitive_value(
                    item, active_tokens=active_tokens
                )
        return redacted
    if isinstance(value, list):
        return [
            _redact_sensitive_value(item, active_tokens=active_tokens)
            for item in value
        ]
    if isinstance(value, tuple):
        return [
            _redact_sensitive_value(item, active_tokens=active_tokens)
            for item in value
        ]
    return value


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()


def xdr_workbook_files(directory: str | Path) -> list[Path]:
    root = Path(directory)
    if not root.is_dir():
        return []
    return sorted(
        (
            path
            for path in root.rglob("*.json")
            if path.is_file() and not path.name.startswith(".")
        ),
        key=lambda item: item.as_posix().casefold(),
    )


def _validate_guid(value: Any, *, field_name: str) -> str:
    if not isinstance(value, str) or not _GUID_PATTERN.fullmatch(value.strip()):
        raise ValueError(f"{field_name} must be a valid GUID")
    return value.strip().lower()


def graph_workbook_payload(
    document: dict[str, Any],
    *,
    package_context: dict[str, str] | None = None,
) -> tuple[str, dict[str, Any], dict[str, str]]:
    """Build a Microsoft Graph security workbook PATCH body from an XDR Workbook JSON document.

    Graph contract (`PATCH https://graph.microsoft.com/beta/security/workbooks/{workbookId}`):
    - URL `{workbookId}` is `xdrMetadata.instanceId`
    - Request body contains only `{"name": <displayName>, "content": <Notebook/1.0 JSON object>}`
    - Must not supply `id`, `etag`, `createdByUpn`, `lastUpdatedByUpn`, `createdAtDateTime`, or `updatedAtDateTime` in body
    """
    if not isinstance(document, dict):
        raise ValueError("workbook document must be a JSON object")
    if document.get("version") != "Notebook/1.0":
        raise ValueError("workbook document version must be 'Notebook/1.0'")
    if not isinstance(document.get("items"), list):
        raise ValueError("workbook document must contain an 'items' list")

    xdr_meta = document.get("xdrMetadata")
    if not isinstance(xdr_meta, dict):
        raise ValueError("workbook document is missing 'xdrMetadata'")
    content_id = _validate_guid(
        xdr_meta.get("contentId"), field_name="xdrMetadata.contentId"
    )
    instance_id = _validate_guid(
        xdr_meta.get("instanceId"), field_name="xdrMetadata.instanceId"
    )
    display_name = xdr_meta.get("displayName")
    if not isinstance(display_name, str) or not display_name.strip():
        raise ValueError("xdrMetadata.displayName must be a non-empty string")
    display_name = display_name.strip()

    provenance = document.get("contentProvenance")
    if not isinstance(provenance, dict):
        raise ValueError("workbook document is missing 'contentProvenance'")
    conversion = provenance.get("conversion")
    if isinstance(conversion, dict):
        status = conversion.get("status")
        if status == "needsReview" or bool(conversion.get("reviewRequired")):
            raise ValueError(
                "workbook must have no unresolved conversion reviewRequired items"
            )

    notebook = deepcopy(document)
    notebook.pop("xdrMetadata", None)
    if package_context is not None:
        package_id = str(package_context.get("packageId") or "").strip()
        package_version = str(package_context.get("packageVersion") or "").strip()
        if not package_id or not package_version:
            raise ValueError(
                "package_context must provide non-empty packageId and packageVersion"
            )
        notebook["contentProvenance"] = {
            "packageId": package_id,
            "packageVersion": package_version,
            "contentId": content_id,
            "contentVersion": package_version,
        }
    else:
        notebook.pop("contentProvenance", None)

    payload = {
        "name": display_name,
        "content": notebook,
    }
    metadata = {
        "contentId": content_id,
        "instanceId": instance_id,
        "displayName": display_name,
    }
    return instance_id, payload, metadata


def _workbook_deployment_credential(
    state_root: Path,
    *,
    interactive: bool = False,
    auth_method: str = "device-code",
    tenant_id: str | None = None,
    client_id: str | None = None,
):
    from azure.identity import (
        DeviceCodeCredential,
        InteractiveBrowserCredential,
        TokenCachePersistenceOptions,
    )

    selected_client_id = resolve_graph_client_id(
        state_root, "workbooks", client_id
    )
    record_path = graph_auth_record_path(
        state_root,
        "workbooks",
        selected_client_id,
        WORKBOOK_AUTH_RECORD_NAME,
    )
    record = _load_auth_record(record_path)
    config = _read_json(state_root / "config.json")
    if record is not None:
        verify_graph_auth_binding(
            record_path,
            record,
            purpose="workbooks",
            client_id=selected_client_id,
            tenant_id=tenant_id or config.get("tenantId"),
        )
    common: dict[str, Any] = {
        "client_id": selected_client_id,
        "tenant_id": tenant_id
        or config.get("tenantId")
        or getattr(record, "tenant_id", None),
        "authentication_record": record,
        "cache_persistence_options": TokenCachePersistenceOptions(
            name=graph_token_cache_name(
                "workbooks", selected_client_id, WORKBOOK_TOKEN_CACHE_NAME
            )
        ),
        "disable_automatic_authentication": not interactive,
    }
    if auth_method == "browser":
        return InteractiveBrowserCredential(**common)
    if auth_method == "device-code":
        if interactive:
            common["prompt_callback"] = lambda uri, code, _expires: print(
                f"Open {uri} and enter code {code}", file=sys.stderr, flush=True
            )
        return DeviceCodeCredential(**common)
    raise ValueError("auth_method must be 'device-code' or 'browser'")


def _validate_workbook_deployment_token(
    token: str,
    *,
    tenant_id: str,
) -> dict[str, Any]:
    from solution_manager.qualification.graph_readiness import _token_claims

    return validate_delegated_graph_claims(
        _token_claims(token),
        tenant_id=tenant_id,
        required_scopes=(WORKBOOK_DEPLOYMENT_SCOPE,),
        purpose="Defender Workbook",
    )


def _workbook_deployment_token(
    state_dir: str | Path | None = None,
    *,
    require_record: bool = False,
    tenant_id: str | None = None,
) -> str:
    state_root = _state_dir(state_dir)
    client_id = resolve_graph_client_id(state_root, "workbooks")
    record_path = graph_auth_record_path(
        state_root, "workbooks", client_id, WORKBOOK_AUTH_RECORD_NAME
    )
    if record_path.exists():
        credential = _workbook_deployment_credential(
            state_root, tenant_id=tenant_id, client_id=client_id
        )
        try:
            token = credential.get_token(WORKBOOK_DEPLOYMENT_SCOPE).token
        except Exception as exc:
            detail = _redact_sensitive_text(str(exc))
            raise RuntimeError(
                "Cached Defender Workbook token acquisition failed"
                f" ({type(exc).__name__}: {detail}); run "
                "`sentinel-xdr-migration setup-workbook-deployment` first"
            ) from exc
    elif not require_record:
        if client_id != GRAPH_CLIENT_ID:
            raise RuntimeError(
                "the configured custom Graph client has no cached Defender Workbook "
                "authentication; run setup-workbook-deployment with device-code or browser"
            )
        try:
            token = azure_cli_credential(
                tenant_id=tenant_id, state_root=state_root
            ).get_token(
                credential_token_scope("azure-cli", WORKBOOK_DEPLOYMENT_SCOPE)
            ).token
        except Exception as exc:
            detail = _redact_sensitive_text(str(exc))
            raise RuntimeError(
                "Azure CLI Defender Workbook token acquisition failed"
                f" ({type(exc).__name__}: {detail}); run "
                "`sentinel-xdr-migration setup-workbook-deployment --auth-method azure-cli` first"
            ) from exc
    else:
        token = None
    if not token:
        raise RuntimeError(
            "Defender Workbook deployment authentication is missing; run "
            "`sentinel-xdr-migration setup-workbook-deployment --auth-method azure-cli` first"
        )
    _validate_workbook_deployment_token(token, tenant_id=tenant_id or "")
    return token


def setup_workbook_deployment_authentication(
    *,
    tenant_id: str | None = None,
    auth_method: str = "device-code",
    graph_client_id: str | None = None,
    azure_config_dir: str | Path | None = None,
    state_dir: str | Path | None = None,
) -> dict[str, Any]:
    state_root = _state_dir(state_dir)
    ensure_private_state_root(state_root)
    selected_client_id = resolve_graph_client_id(
        state_root, "workbooks", graph_client_id
    )
    if auth_method == "azure-cli" and selected_client_id != GRAPH_CLIENT_ID:
        raise ValueError(
            "Azure CLI authentication uses the Azure CLI client, not the "
            "configured custom Graph client; use device-code or browser."
        )
    if graph_client_id:
        configure_graph_client(state_root, "workbooks", graph_client_id)
    if azure_config_dir is not None:
        configure_azure_cli_profile(state_root, azure_config_dir)
    if auth_method == "azure-cli":
        executable = shutil.which("az")
        if not executable:
            raise RuntimeError("Azure CLI is not installed or not on PATH")
        command = [
            executable,
            "login",
            "--scope",
            WORKBOOK_DEPLOYMENT_SCOPE,
        ]
        if tenant_id:
            command.extend(["--tenant", tenant_id])
        with azure_cli_profile(
            azure_config_dir or configured_azure_cli_profile(state_root)
        ):
            result = subprocess.run(command, check=False)
        if result.returncode:
            raise RuntimeError("Azure CLI Defender Workbook authentication failed")
        token = _workbook_deployment_token(
            state_root, require_record=False, tenant_id=tenant_id
        )
        return {
            "status": "completed",
            "tenantId": tenant_id,
            "username": None,
            "scope": WORKBOOK_DEPLOYMENT_SCOPE,
            "authMethod": auth_method,
            "clientId": None,
            "azureConfigDir": configured_azure_cli_profile(state_root),
            "tokenAcquired": bool(token),
        }
    credential = _workbook_deployment_credential(
        state_root,
        interactive=True,
        auth_method=auth_method,
        tenant_id=tenant_id,
        client_id=selected_client_id,
    )
    access_token: str | None = None
    try:
        record = credential.authenticate(scopes=[WORKBOOK_DEPLOYMENT_SCOPE])
        access_token = credential.get_token(WORKBOOK_DEPLOYMENT_SCOPE).token
        scope_diagnostics = _validate_workbook_deployment_token(
            access_token,
            tenant_id=tenant_id or getattr(record, "tenant_id", None) or "",
        )
    except Exception as exc:
        redacted = _redact_sensitive_text(
            str(exc), active_tokens=(access_token,)
        )
        raise RuntimeError(
            f"Defender Workbook authentication failed: {redacted}"
        ) from exc
    record_path = graph_auth_record_path(
        state_root,
        "workbooks",
        selected_client_id,
        WORKBOOK_AUTH_RECORD_NAME,
    )
    record_path.write_text(record.serialize(), encoding="utf-8")
    restrict_private_permissions(record_path, 0o600)
    write_graph_auth_metadata(
        record_path,
        purpose="workbooks",
        client_id=selected_client_id,
        tenant_id=getattr(record, "tenant_id", None) or tenant_id,
    )
    return {
        "status": "completed",
        "authenticated": True,
        "tenantId": getattr(record, "tenant_id", None),
        "username": None,
        "scope": WORKBOOK_DEPLOYMENT_SCOPE,
        "authMethod": auth_method,
        "clientId": selected_client_id,
        "azureConfigDir": configured_azure_cli_profile(state_root),
        "scopeDiagnostics": scope_diagnostics["delegatedScopes"],
    }


_TOOLKIT_OWNED_CONTENT_FIELDS = (
    "version",
    "items",
    "isLocked",
    "fallbackResourceIds",
    "styleSettings",
    "fromTemplateId",
)


def _project_toolkit_owned_content(content: Mapping[str, Any]) -> dict[str, Any]:
    """Project only toolkit-owned Notebook/1.0 fields, ignoring server-added metadata."""
    return {
        field: content.get(field)
        for field in _TOOLKIT_OWNED_CONTENT_FIELDS
        if field in content
    }


def _verify_workbook_readback(
    verified: Any,
    *,
    expected_instance_id: str,
    expected_payload: dict[str, Any],
) -> tuple[bool, bool]:
    if not isinstance(verified, dict) or not isinstance(expected_payload, dict):
        return False, False
    returned_id = str(verified.get("id") or "").strip()
    expected_id = str(expected_instance_id or "").strip()
    if not returned_id or not expected_id or returned_id.casefold() != expected_id.casefold():
        return False, False
    expected_name = expected_payload.get("name")
    if not isinstance(expected_name, str) or not expected_name.strip() or verified.get("name") != expected_name:
        return False, False
    content = verified.get("content")
    expected_content = expected_payload.get("content")
    if (
        not isinstance(content, dict)
        or not content
        or not isinstance(expected_content, dict)
        or not expected_content
    ):
        return False, False
    if (
        content.get("version") != "Notebook/1.0"
        or content.get("version") != expected_content.get("version")
    ):
        return False, False
    items = content.get("items")
    expected_items = expected_content.get("items")
    if (
        not isinstance(items, list)
        or not items
        or not isinstance(expected_items, list)
        or not expected_items
        or items != expected_items
    ):
        return False, False
    if (
        content.get("isLocked") != expected_content.get("isLocked")
        or content.get("fallbackResourceIds") != expected_content.get("fallbackResourceIds")
    ):
        return False, False
    expected_projection = _project_toolkit_owned_content(expected_content)
    actual_projection = _project_toolkit_owned_content(content)
    if actual_projection != expected_projection:
        return False, False
    expected_provenance = expected_content.get("contentProvenance")
    actual_provenance = content.get("contentProvenance")
    if isinstance(expected_provenance, dict) and expected_provenance:
        provenance_verified = (
            isinstance(actual_provenance, dict)
            and bool(actual_provenance)
            and actual_provenance == expected_provenance
        )
    elif expected_provenance in (None, {}):
        provenance_verified = actual_provenance in (None, {})
    else:
        provenance_verified = False
    return True, provenance_verified


def ensure_source_workbooks_unchanged(
    solution: str | Path,
    *,
    files: list[Path] | None = None,
) -> None:
    """Verify Sentinel source workbooks under Workbooks have not been modified after conversion."""
    root = Path(solution).expanduser().resolve()
    wb_files = (
        list(files)
        if files is not None
        else xdr_workbook_files(root / "XDR Workbooks")
    )
    checked_sources: dict[str, str] = {}
    for path in wb_files:
        if not path.is_file():
            raise ValueError(
                f"XDR workbook file '{path}' is missing or could not be read."
            )
        try:
            doc = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"Failed to read XDR workbook '{path}': {exc}"
            ) from exc
        if not isinstance(doc, Mapping):
            raise ValueError(
                f"XDR workbook '{path}' must contain a JSON object."
            )
        prov = doc.get("contentProvenance")
        if not isinstance(prov, Mapping):
            continue
        source = prov.get("source")
        if not isinstance(source, Mapping) and prov.get("format") == "public-workbook-v1":
            from solution_manager.authoring.workbook_publication import _receipt_path

            receipt_file = _receipt_path(root, dict(doc))
            if receipt_file.is_file():
                try:
                    receipt = json.loads(receipt_file.read_text(encoding="utf-8-sig"))
                except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ValueError(
                        f"Failed to read workbook publication receipt '{receipt_file}': {exc}"
                    ) from exc
                evidence = (receipt.get("evidence") or {}) if isinstance(receipt, Mapping) else {}
                baseline_text = evidence.get("baselineArtifact") or evidence.get("inputArtifact")
                if isinstance(baseline_text, str) and baseline_text.strip():
                    try:
                        baseline_doc = json.loads(baseline_text)
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"Failed to parse baseline artifact in receipt '{receipt_file}': {exc}"
                        ) from exc
                    if isinstance(baseline_doc, Mapping):
                        b_prov = baseline_doc.get("contentProvenance")
                        if isinstance(b_prov, Mapping):
                            source = b_prov.get("source")
                if not isinstance(source, Mapping):
                    source_artifacts = evidence.get("sourceArtifacts")
                    if isinstance(source_artifacts, Mapping):
                        for s_rel, s_text in source_artifacts.items():
                            if isinstance(s_rel, str) and s_rel.strip() and isinstance(s_text, str):
                                checked_sources[s_rel.strip().replace("\\", "/")] = (
                                    hashlib.sha256(s_text.encode("utf-8")).hexdigest().lower()
                                )
        if isinstance(source, Mapping):
            src_rel = source.get("path")
            expected_sha = source.get("sha256")
            if (
                isinstance(src_rel, str)
                and src_rel.strip()
                and isinstance(expected_sha, str)
                and len(expected_sha.strip()) == 64
            ):
                checked_sources[src_rel.strip().replace("\\", "/")] = expected_sha.strip().lower()

    logs_root = root / "Logs" / "sentinel-xdr-migration"
    if logs_root.is_dir():
        for state_file in sorted(logs_root.glob("*/workflow-state.json")):
            try:
                state_doc = json.loads(state_file.read_text(encoding="utf-8-sig"))
            except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(
                    f"Failed to read workflow state '{state_file}': {exc}"
                ) from exc
            wb_section = state_doc.get("workbooks") if isinstance(state_doc, Mapping) else None
            inventory = wb_section.get("inventory") if isinstance(wb_section, Mapping) else None
            if isinstance(inventory, list):
                for item in inventory:
                    if not isinstance(item, Mapping):
                        continue
                    src_rel = item.get("path") or item.get("sourcePath")
                    expected_sha = item.get("sha256") or item.get("sourceSha256")
                    if (
                        isinstance(src_rel, str)
                        and src_rel.strip()
                        and isinstance(expected_sha, str)
                        and len(expected_sha.strip()) == 64
                    ):
                        checked_sources[src_rel.strip().replace("\\", "/")] = (
                            expected_sha.strip().lower()
                        )

    for src_rel, expected_sha in sorted(checked_sources.items()):
        src_path = (root / src_rel).resolve()
        if not src_path.is_relative_to(root):
            raise ValueError(
                f"Sentinel source workbook path '{src_rel}' escapes solution root '{root}'."
            )
        if not src_path.is_file():
            raise ValueError(
                f"Sentinel source workbook '{src_rel}' is missing or was deleted after conversion. "
                f"Never delete or modify Sentinel source workbooks under Workbooks/; "
                f"restore '{src_rel}' before deploying XDR workbooks."
            )
        try:
            raw_bytes = src_path.read_bytes()
        except OSError as exc:
            raise ValueError(
                f"Failed to read Sentinel source workbook '{src_rel}': {exc}"
            ) from exc
        actual_sha = hashlib.sha256(raw_bytes).hexdigest().lower()
        if actual_sha != expected_sha:
            raise ValueError(
                f"Sentinel source workbook '{src_rel}' was modified after conversion. "
                f"Never modify Sentinel source workbooks under Workbooks/ to fix Defender XDR issues; "
                f"revert '{src_rel}' and apply fixes only to 'XDR Workbooks/' via "
                f"workbook-update-plan, workbook-update-review, and workbook-update-apply."
            )
        try:
            parsed_source = json.loads(raw_bytes.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(
                f"Sentinel source workbook '{src_rel}' contains invalid JSON: {exc}"
            ) from exc
        if not isinstance(parsed_source, Mapping):
            raise ValueError(
                f"Sentinel source workbook '{src_rel}' must contain a JSON object."
            )


class WorkbookDeploymentApprovalError(ValueError):
    """Raised when workbook deployment approval is missing, stale, revoked, or out of scope."""


def _current_workflow_run_id(root: Path) -> str:
    state_path = existing_artifact_path(root, "workflow-state.json")
    if state_path is not None and state_path.is_file():
        state = _read_json(state_path)
        run_id = state.get("runId")
        if isinstance(run_id, str) and run_id.strip():
            return run_id.strip()
    selected = requested_run_id(root)
    if isinstance(selected, str) and selected.strip():
        return selected.strip()
    return "default"


def _normalized_target_binding(target: Mapping[str, Any]) -> dict[str, str]:
    if not isinstance(target, Mapping):
        raise WorkbookDeploymentApprovalError(
            "Target context must be a mapping for workbook deployment approval."
        )
    normalized: dict[str, str] = {}
    for key in _TARGET_IDENTITY_KEYS:
        value = target.get(key)
        if not isinstance(value, str) or not value.strip():
            raise WorkbookDeploymentApprovalError(
                f"Target context is missing required field '{key}'."
            )
        normalized[key] = value.strip()
    return normalized


def _resolve_selected_workbook_files(
    root: Path,
    *,
    workbooks: Sequence[str | Path] | None = None,
) -> tuple[list[Path], bool]:
    output = root / "XDR Workbooks"
    all_files = xdr_workbook_files(output)
    ensure_source_workbooks_unchanged(root, files=all_files)

    if workbooks is not None:
        if isinstance(workbooks, (str, Path)):
            raw_selection: list[str | Path] = [workbooks]
        else:
            raw_selection = list(workbooks)
        if not raw_selection:
            return [], True
        return _filter_workbook_files(
            root,
            all_files,
            raw_selection,
            error_message="selected XDR Workbook files not found in XDR Workbooks",
        ), False

    from solution_manager.packaging.packaging_selection import (
        current_applied_package_selection,
    )

    applied_selection = current_applied_package_selection(root)
    if applied_selection is not None:
        selection = applied_selection["plan"].get("selection") or {}
        if "xdrWorkbooks" in selection and isinstance(
            selection.get("xdrWorkbooks"), list
        ):
            selected_list = selection["xdrWorkbooks"]
            if not selected_list:
                return [], True
            return _filter_workbook_files(
                root,
                all_files,
                selected_list,
                error_message="current applied package selection has missing XDR Workbook files",
            ), False

    return all_files, False


def _filter_workbook_files(
    root: Path,
    all_files: list[Path],
    selected_values: Sequence[str | Path],
    *,
    error_message: str,
) -> list[Path]:
    by_rel_posix: dict[str, Path] = {}
    by_name: dict[str, Path] = {}
    by_stem: dict[str, Path] = {}
    for path in all_files:
        rel_posix = path.relative_to(root).as_posix().casefold()
        by_rel_posix[rel_posix] = path
        by_name[path.name.casefold()] = path
        by_stem[path.stem.casefold()] = path

    resolved: list[Path] = []
    seen: set[Path] = set()
    missing: list[str] = []
    for raw in selected_values:
        candidate = str(raw).strip().replace("\\", "/")
        key = candidate.casefold()
        matched = (
            by_rel_posix.get(key)
            or by_name.get(key)
            or by_stem.get(key)
        )
        if matched is None:
            missing.append(str(raw))
        elif matched not in seen:
            seen.add(matched)
            resolved.append(matched)

    if missing:
        raise ValueError(f"{error_message}: {', '.join(missing)}")
    return sorted(resolved, key=lambda item: item.relative_to(root).as_posix().casefold())


def _build_workbook_scope_entry(
    root: Path,
    path: Path,
    *,
    package_context: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    raw_bytes = path.read_bytes()
    file_sha256 = hashlib.sha256(raw_bytes).hexdigest()
    document = json.loads(raw_bytes.decode("utf-8-sig"))
    instance_id, payload, metadata = graph_workbook_payload(
        document, package_context=package_context
    )
    encoded_id = urllib.parse.quote(instance_id, safe="")
    item_url = f"{WORKBOOK_DEPLOYMENT_ENDPOINT}/{encoded_id}"
    entry = {
        "file": path.relative_to(root).as_posix(),
        "instanceId": instance_id,
        "contentId": metadata["contentId"],
        "displayName": metadata["displayName"],
        "fileSha256": file_sha256,
        "payloadSha256": _canonical_sha256(payload),
        "endpoint": item_url,
        "httpMethod": "PATCH",
    }
    return entry, payload, metadata


def _build_workbook_deployment_scope(
    root: Path,
    *,
    files: Sequence[Path],
    target: Mapping[str, Any],
    package_context: dict[str, Any] | None = None,
    run_id: str | None = None,
) -> dict[str, Any]:
    if package_context is None:
        from solution_manager.authoring.dependencies import solution_package_context

        package_context = solution_package_context(root)

    entries: list[dict[str, Any]] = []
    for path in files:
        entry, _, _ = _build_workbook_scope_entry(
            root, path, package_context=package_context
        )
        entries.append(entry)

    resolved_run_id = (
        run_id.strip()
        if isinstance(run_id, str) and run_id.strip()
        else _current_workflow_run_id(root)
    )
    scope_core = {
        "schemaVersion": "1.0",
        "runId": resolved_run_id,
        "operation": WORKBOOK_DEPLOYMENT_OPERATION,
        "target": _normalized_target_binding(target),
        "workbooks": entries,
    }
    scope_sha256 = _canonical_sha256(scope_core)
    return {
        **scope_core,
        "scopeSha256": scope_sha256,
    }


def plan_workbook_deployment_scope(
    solution: str | Path,
    *,
    workbooks: Sequence[str | Path] | None = None,
    target: Mapping[str, Any] | None = None,
    run_id: str | None = None,
    persist: bool = True,
) -> dict[str, Any]:
    """Build and optionally persist the exact-scope workbook deployment plan for approval."""
    root = Path(solution).expanduser().resolve()
    resolved_target = dict(target) if target is not None else require_locked_target(root)
    files, explicitly_empty = _resolve_selected_workbook_files(
        root, workbooks=workbooks
    )
    if not explicitly_empty and not files:
        output = root / "XDR Workbooks"
        raise ValueError(f"no generated XDR Workbook JSON files found under {output}")
    scope = _build_workbook_deployment_scope(
        root,
        files=files,
        target=resolved_target,
        run_id=run_id,
    )
    plan = {
        **scope,
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "solution": str(root),
        "selectionEmpty": explicitly_empty,
        "selectedWorkbooks": [
            str(item.get("file") or "")
            for item in scope.get("workbooks") or []
            if isinstance(item, Mapping) and str(item.get("file") or "").strip()
        ],
    }
    if persist:
        plan_path = report_directory(root, create=True) / WORKBOOK_DEPLOYMENT_PLAN_FILE
        write_json_artifact(root, plan_path, plan)
        plan["planPath"] = str(plan_path)
    return plan


_DISALLOWED_METADATA_PATTERNS = (
    re.compile(
        r"(?i)\b(access_token|id_token|refresh_token|client_secret|client-secret|api_key|apikey|password|secret|token|code|sig)\s*[=:]"
    ),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"%[0-9A-Fa-f]{2}"),
)


def _validate_operator_metadata(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} is required.")
    cleaned = value.strip()
    if len(cleaned) > 512 or any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        raise ValueError(f"{field_name} contains invalid control characters or exceeds maximum length.")
    if any(pattern.search(cleaned) for pattern in _DISALLOWED_METADATA_PATTERNS):
        raise ValueError(f"{field_name} contains disallowed query-parameter or header formatting.")
    return cleaned


def approve_workbook_deployment(
    solution: str | Path,
    *,
    actor: str = "operator",
    reference: str = "approved-workbook-deployment",
    expected_scope_sha256: str | None = None,
    workbooks: Sequence[str | Path] | None = None,
    target: Mapping[str, Any] | None = None,
    run_id: str | None = None,
    approved: bool = True,
) -> dict[str, Any]:
    """Record exact-scope approval for deploying the selected XDR Workbooks to the locked target."""
    cleaned_actor = _validate_operator_metadata(actor, "Approval actor")
    cleaned_reference = _validate_operator_metadata(reference, "Approval reference")
    root = Path(solution).expanduser().resolve()
    effective_workbooks = workbooks
    if effective_workbooks is None and expected_scope_sha256 is not None:
        saved_plan_path = existing_artifact_path(root, WORKBOOK_DEPLOYMENT_PLAN_FILE)
        if saved_plan_path is not None and saved_plan_path.is_file():
            saved_plan = _read_json(saved_plan_path)
            if (
                isinstance(saved_plan, Mapping)
                and saved_plan.get("scopeSha256") == expected_scope_sha256.strip()
            ):
                if saved_plan.get("selectionEmpty") is True:
                    effective_workbooks = []
                elif isinstance(saved_plan.get("workbooks"), list):
                    effective_workbooks = [
                        item["file"]
                        for item in saved_plan["workbooks"]
                        if isinstance(item, Mapping) and isinstance(item.get("file"), str)
                    ]
    plan = plan_workbook_deployment_scope(
        root,
        workbooks=effective_workbooks,
        target=target,
        run_id=run_id,
        persist=False,
    )
    if not plan.get("workbooks"):
        raise ValueError("Cannot approve workbook deployment for an empty workbook selection.")
    if (
        expected_scope_sha256 is not None
        and expected_scope_sha256.strip() != plan["scopeSha256"]
    ):
        raise WorkbookDeploymentApprovalError(
            "Workbook deployment approval is stale: expected_scope_sha256 does not match current workbook deployment scope."
        )
    report_dir = report_directory(root, create=True)
    plan_path = report_dir / WORKBOOK_DEPLOYMENT_PLAN_FILE
    write_json_artifact(root, plan_path, plan)
    plan["planPath"] = str(plan_path)
    approval_path = report_dir / WORKBOOK_DEPLOYMENT_APPROVAL_FILE
    record = {
        "schemaVersion": "1.0",
        "status": "approved" if approved else "rejected",
        "approved": bool(approved),
        "revoked": False,
        "approvedAt": datetime.now(timezone.utc).isoformat(),
        "approvedBy": cleaned_actor,
        "approvalReference": cleaned_reference,
        "runId": plan["runId"],
        "operation": WORKBOOK_DEPLOYMENT_OPERATION,
        "target": deepcopy(plan["target"]),
        "selectedWorkbooks": [item["file"] for item in plan["workbooks"]],
        "workbooks": deepcopy(plan["workbooks"]),
        "scopeSha256": plan["scopeSha256"],
        "approvalPath": str(approval_path),
    }
    write_json_artifact(root, approval_path, record)
    return record


def revoke_workbook_deployment_approval(
    solution: str | Path,
    *,
    actor: str = "operator",
    reference: str = "revoked-workbook-deployment",
) -> dict[str, Any]:
    """Revoke any existing workbook deployment approval in the solution report directory."""
    cleaned_actor = _validate_operator_metadata(actor, "Revocation actor")
    cleaned_reference = _validate_operator_metadata(reference, "Revocation reference")
    root = Path(solution).expanduser().resolve()
    approval_path = (
        report_directory(root, create=True) / WORKBOOK_DEPLOYMENT_APPROVAL_FILE
    )
    existing = _read_json(approval_path) if approval_path.is_file() else {}
    record = {
        **(existing if isinstance(existing, dict) else {}),
        "schemaVersion": "1.0",
        "status": "revoked",
        "approved": False,
        "revoked": True,
        "revokedAt": datetime.now(timezone.utc).isoformat(),
        "revokedBy": cleaned_actor,
        "revocationReference": cleaned_reference,
        "approvalPath": str(approval_path),
    }
    write_json_artifact(root, approval_path, record)
    return record


def _load_workbook_deployment_approval(
    root: Path,
    approval: Mapping[str, Any] | str | Path | None = None,
) -> dict[str, Any]:
    disk_path = existing_artifact_path(root, WORKBOOK_DEPLOYMENT_APPROVAL_FILE)
    disk_record = (
        _read_json(disk_path)
        if disk_path is not None and disk_path.is_file()
        else None
    )
    if isinstance(disk_record, Mapping):
        disk_status = str(disk_record.get("status") or "").strip().lower()
        if (
            bool(disk_record.get("revoked"))
            or bool(disk_record.get("withdrawn"))
            or disk_status in {"revoked", "withdrawn"}
        ):
            raise WorkbookDeploymentApprovalError(
                "Workbook deployment approval has been revoked or withdrawn."
            )

    if approval is None:
        if isinstance(disk_record, Mapping) and disk_record:
            return dict(disk_record)
        raise WorkbookDeploymentApprovalError(
            "Exact-scope workbook deployment approval is required before writing to Microsoft Graph; "
            "locked target context alone is not deployment approval."
        )
    if isinstance(approval, (str, Path)):
        approval_file = Path(approval).expanduser().resolve()
        if not approval_file.is_file():
            raise WorkbookDeploymentApprovalError(
                f"Workbook deployment approval file not found: {approval_file}"
            )
        loaded = _read_json(approval_file)
        if not isinstance(loaded, Mapping) or not loaded:
            raise WorkbookDeploymentApprovalError(
                f"Workbook deployment approval file is empty or invalid: {approval_file}"
            )
        return dict(loaded)
    if isinstance(approval, Mapping) and approval:
        return dict(approval)
    raise WorkbookDeploymentApprovalError(
        "Exact-scope workbook deployment approval is required before writing to Microsoft Graph; "
        "locked target context alone is not deployment approval."
    )


def require_workbook_deployment_approval(
    solution: str | Path,
    *,
    current_scope: Mapping[str, Any],
    approval: Mapping[str, Any] | str | Path | None = None,
    workbook_entry: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Validate that workbook deployment approval is present, current, unrevoked, and matches exact scope."""
    root = Path(solution).expanduser().resolve()
    record = _load_workbook_deployment_approval(root, approval)

    status = str(record.get("status") or "").strip().lower()
    if (
        bool(record.get("revoked"))
        or bool(record.get("withdrawn"))
        or status in {"revoked", "withdrawn"}
    ):
        raise WorkbookDeploymentApprovalError(
            "Workbook deployment approval has been revoked or withdrawn."
        )
    if record.get("approved") is not True or status != "approved":
        raise WorkbookDeploymentApprovalError(
            "Workbook deployment approval is not in an approved state."
        )

    approved_op = str(record.get("operation") or "").strip()
    expected_op = str(current_scope.get("operation") or WORKBOOK_DEPLOYMENT_OPERATION).strip()
    if approved_op != expected_op:
        raise WorkbookDeploymentApprovalError(
            f"Workbook deployment approval operation '{approved_op}' is out of scope for '{expected_op}'."
        )

    approved_run_id = str(record.get("runId") or "").strip()
    expected_run_id = str(current_scope.get("runId") or "").strip()
    if not approved_run_id or approved_run_id != expected_run_id:
        raise WorkbookDeploymentApprovalError(
            f"Workbook deployment approval runId '{approved_run_id}' is out of scope for current run '{expected_run_id}'."
        )

    approved_target_raw = record.get("target")
    if not isinstance(approved_target_raw, Mapping):
        raise WorkbookDeploymentApprovalError(
            "Workbook deployment approval is missing target binding."
        )
    approved_target = _normalized_target_binding(approved_target_raw)
    expected_target = _normalized_target_binding(current_scope.get("target") or {})
    if approved_target != expected_target:
        raise WorkbookDeploymentApprovalError(
            "Workbook deployment approval target is out of scope for the current locked target."
        )

    approved_workbooks = record.get("workbooks")
    expected_workbooks = current_scope.get("workbooks")
    if (
        not isinstance(approved_workbooks, list)
        or not approved_workbooks
        or not isinstance(expected_workbooks, list)
        or not expected_workbooks
    ):
        raise WorkbookDeploymentApprovalError(
            "Workbook deployment approval is missing approved workbook payload entries."
        )

    approved_by_file: dict[str, dict[str, Any]] = {}
    for item in approved_workbooks:
        if not isinstance(item, Mapping) or not isinstance(item.get("file"), str):
            raise WorkbookDeploymentApprovalError(
                "Workbook deployment approval contains an invalid workbook entry."
            )
        approved_by_file[item["file"]] = dict(item)

    expected_by_file: dict[str, dict[str, Any]] = {}
    for item in expected_workbooks:
        if not isinstance(item, Mapping) or not isinstance(item.get("file"), str):
            raise WorkbookDeploymentApprovalError(
                "Current workbook deployment scope contains an invalid workbook entry."
            )
        expected_by_file[item["file"]] = dict(item)

    if set(approved_by_file) != set(expected_by_file) or len(approved_workbooks) != len(expected_workbooks):
        raise WorkbookDeploymentApprovalError(
            "Workbook deployment approval is out of scope for the selected workbooks."
        )

    selected_workbooks_field = record.get("selectedWorkbooks")
    if isinstance(selected_workbooks_field, list):
        normalized_selected = [
            str(item).strip().replace("\\", "/") for item in selected_workbooks_field
        ]
        if set(normalized_selected) != set(expected_by_file) or len(normalized_selected) != len(expected_by_file):
            raise WorkbookDeploymentApprovalError(
                "Workbook deployment approval selectedWorkbooks list is out of scope."
            )

    for rel_file, expected_item in expected_by_file.items():
        approved_item = approved_by_file[rel_file]
        for identity_key in ("instanceId", "contentId", "endpoint", "httpMethod"):
            if approved_item.get(identity_key) != expected_item.get(identity_key):
                raise WorkbookDeploymentApprovalError(
                    f"Workbook deployment approval for '{rel_file}' is out of scope ({identity_key} mismatch)."
                )
        for digest_key in ("fileSha256", "payloadSha256", "displayName"):
            if approved_item.get(digest_key) != expected_item.get(digest_key):
                raise WorkbookDeploymentApprovalError(
                    f"Workbook deployment approval is stale for '{rel_file}' ({digest_key} changed since approval)."
                )

    if record.get("scopeSha256") != current_scope.get("scopeSha256"):
        raise WorkbookDeploymentApprovalError(
            "Workbook deployment approval is stale: scopeSha256 does not match current deployment scope."
        )

    if workbook_entry is not None:
        entry_file = str(workbook_entry.get("file") or "").strip()
        if not entry_file or entry_file not in approved_by_file:
            raise WorkbookDeploymentApprovalError(
                f"Workbook '{entry_file}' is out of scope for the current deployment approval."
            )
        approved_item = approved_by_file[entry_file]
        for identity_key in ("instanceId", "contentId", "endpoint", "httpMethod"):
            if approved_item.get(identity_key) != workbook_entry.get(identity_key):
                raise WorkbookDeploymentApprovalError(
                    f"Workbook '{entry_file}' is out of scope before write ({identity_key} mismatch)."
                )
        for digest_key in ("fileSha256", "payloadSha256", "displayName"):
            if approved_item.get(digest_key) != workbook_entry.get(digest_key):
                raise WorkbookDeploymentApprovalError(
                    f"Workbook deployment approval is stale before write for '{entry_file}' ({digest_key} mismatch)."
                )

    return record


def deploy_workbooks(
    solution: str | Path,
    *,
    workbooks: Sequence[str | Path] | None = None,
    approval: Mapping[str, Any] | str | Path | None = None,
    run_id: str | None = None,
    state_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Create or replace generated XDR Workbooks through Microsoft Graph beta and verify via GET readback."""
    root = Path(solution).expanduser().resolve()
    report_path = artifact_path(
        root, "deployment.workbooks.graph.json", create_parent=True
    )
    target = require_locked_target(root)
    output = root / "XDR Workbooks"
    files, explicitly_empty = _resolve_selected_workbook_files(
        root, workbooks=workbooks
    )
    if explicitly_empty:
        report = {
            "generatedAt": datetime.now(timezone.utc).isoformat(),
            "solution": str(root),
            "endpoint": WORKBOOK_DEPLOYMENT_ENDPOINT,
            "status": "skipped",
            "reason": "empty-workbook-selection",
            "selectionEmpty": True,
            "writeAttempted": False,
            "workbookCount": 0,
            "deployed": 0,
            "failed": 0,
            "readbackReconciliation": {
                "status": "not_applicable",
                "httpMethod": "GET",
                "readbackVerified": False,
            },
            "results": [],
            "reportPath": str(report_path),
        }
        write_json_artifact(root, report_path, report)
        return report

    if not files:
        raise ValueError(f"no generated XDR Workbook JSON files found under {output}")

    from solution_manager.authoring.dependencies import solution_package_context

    package_context = solution_package_context(root)
    current_scope = _build_workbook_deployment_scope(
        root,
        files=files,
        target=target,
        package_context=package_context,
        run_id=run_id,
    )
    require_workbook_deployment_approval(
        root,
        current_scope=current_scope,
        approval=approval,
    )
    token = _workbook_deployment_token(state_dir, tenant_id=target["tenantId"])

    def _deploy_one(path: Path) -> dict[str, Any]:
        active_tokens = (token,)
        fresh_entry: dict[str, Any] | None = None
        metadata: dict[str, Any] | None = None
        instance_id: str | None = None
        write_attempted = False
        patch_succeeded = False
        patch_operation = "failed"
        partial_write = False
        response_status: int | None = None
        readback_verified = False
        readback_status_code: int | None = None
        readback_error: dict[str, Any] | None = None
        provenance_verified: bool | None = None
        error: Any = None
        try:
            fresh_entry, payload, metadata = _build_workbook_scope_entry(
                root, path, package_context=package_context
            )
            require_workbook_deployment_approval(
                root,
                current_scope=current_scope,
                approval=approval,
                workbook_entry=fresh_entry,
            )
            instance_id = fresh_entry["instanceId"]
            item_url = fresh_entry["endpoint"]
            # Graph beta security/workbooks supports client-selected GUID upsert via PATCH
            # returning 201 Created (new) or 200 OK (replaced).
            write_attempted = True
            try:
                response_status, response = _graph_request(
                    "PATCH", item_url, token, payload
                )
            except (OSError, ValueError, json.JSONDecodeError) as exc:
                patch_operation = "failed"
                patch_succeeded = False
                redacted_exc = _redact_sensitive_text(
                    str(exc), active_tokens=active_tokens
                )
                error = {
                    "code": "WorkbookDeploymentPatchError",
                    "message": redacted_exc,
                    "exceptionType": type(exc).__name__,
                }
            else:
                if response_status == 201:
                    patch_operation = "created"
                    patch_succeeded = True
                elif response_status == 200:
                    patch_operation = "updated"
                    patch_succeeded = True
                else:
                    patch_operation = "failed"
                    patch_succeeded = False
                    raw_error = (
                        response.get("error") if isinstance(response, dict) else None
                    )
                    if raw_error is not None:
                        error = _redact_sensitive_value(
                            raw_error, active_tokens=active_tokens
                        )
                    else:
                        error = _redact_sensitive_value(
                            {
                                "code": "WorkbookDeploymentFailed",
                                "message": f"Graph PATCH failed with HTTP {response_status}",
                                "response": response,
                            },
                            active_tokens=active_tokens,
                        )

            if patch_succeeded:
                try:
                    verify_status, verified = _graph_request("GET", item_url, token)
                    readback_status_code = verify_status
                    content_ok, provenance_verified = _verify_workbook_readback(
                        verified,
                        expected_instance_id=instance_id,
                        expected_payload=payload,
                    )
                    readback_verified = bool(
                        verify_status == 200 and content_ok and provenance_verified
                    )
                    if not readback_verified:
                        partial_write = True
                        readback_error = {
                            "code": "WorkbookDeploymentVerificationFailed",
                            "message": (
                                "deployed Defender Workbook did not match its expected "
                                "instanceId, displayName, Notebook/1.0 content, or provenance on GET readback"
                            ),
                            "statusCode": verify_status,
                            "contentProvenanceVerified": provenance_verified,
                        }
                        if isinstance(verified, dict) and verified.get("error") is not None:
                            readback_error["upstreamError"] = _redact_sensitive_value(
                                verified.get("error"), active_tokens=active_tokens
                            )
                        error = readback_error
                except (OSError, ValueError, json.JSONDecodeError) as exc:
                    partial_write = True
                    readback_verified = False
                    redacted_exc = _redact_sensitive_text(
                        str(exc), active_tokens=active_tokens
                    )
                    readback_error = {
                        "code": "WorkbookDeploymentReadbackError",
                        "message": (
                            f"GET readback failed after PATCH {patch_operation}: "
                            f"{redacted_exc}"
                        ),
                        "exceptionType": type(exc).__name__,
                    }
                    error = readback_error

            success = bool(patch_succeeded and readback_verified)
            status = "passed" if success else "failed"
            redacted_error = _redact_sensitive_value(
                error, active_tokens=active_tokens
            )
            redacted_readback_error = _redact_sensitive_value(
                readback_error, active_tokens=active_tokens
            )

            receipt_slug = re.sub(
                r"[^A-Za-z0-9._-]+", "-", str(metadata["contentId"] or instance_id)
            ).strip("-") or instance_id
            per_wb_receipt_path = artifact_path(
                root, f"workbook-deployment.{receipt_slug}.json", create_parent=True
            )
            per_wb_receipt = {
                "schemaVersion": "1.0",
                "receiptKind": "workbook-graph-deployment",
                "generatedAt": datetime.now(timezone.utc).isoformat(),
                "runId": current_scope["runId"],
                "target": deepcopy(current_scope["target"]),
                "contentId": metadata["contentId"],
                "instanceId": instance_id,
                "displayName": metadata["displayName"],
                "file": str(path),
                "workbookSha256": fresh_entry["fileSha256"],
                "payloadSha256": fresh_entry["payloadSha256"],
                "scopeSha256": current_scope["scopeSha256"],
                "operation": patch_operation,
                "status": status,
                "statusCode": response_status,
                "writeAttempted": write_attempted,
                "patchSucceeded": patch_succeeded,
                "partialWrite": partial_write,
                "readbackVerified": readback_verified,
                "readbackStatusCode": readback_status_code,
                "readbackError": redacted_readback_error,
                "contentProvenanceVerified": provenance_verified,
                "portalUrl": f"https://security.microsoft.com/workbook/{instance_id}?tid={target['tenantId']}",
                "error": redacted_error,
            }
            write_json_artifact(root, per_wb_receipt_path, per_wb_receipt)

            return {
                "file": str(path),
                "id": instance_id,
                "contentId": metadata["contentId"],
                "displayName": metadata["displayName"],
                "portalUrl": f"https://security.microsoft.com/workbook/{instance_id}?tid={target['tenantId']}",
                "operation": patch_operation,
                "status": status,
                "statusCode": response_status,
                "success": success,
                "writeAttempted": write_attempted,
                "patchSucceeded": patch_succeeded,
                "partialWrite": partial_write,
                "readbackVerified": readback_verified,
                "readbackStatusCode": readback_status_code,
                "readbackError": redacted_readback_error,
                "contentProvenanceVerified": provenance_verified,
                "receiptPath": str(per_wb_receipt_path),
                "error": redacted_error,
            }
        except WorkbookDeploymentApprovalError:
            raise
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            redacted_message = _redact_sensitive_text(
                str(exc), active_tokens=active_tokens
            )
            return {
                "file": str(path),
                "id": instance_id,
                "contentId": metadata["contentId"] if metadata else None,
                "displayName": metadata["displayName"] if metadata else None,
                "operation": patch_operation,
                "status": "failed",
                "statusCode": response_status,
                "success": False,
                "writeAttempted": write_attempted,
                "patchSucceeded": patch_succeeded,
                "partialWrite": partial_write,
                "readbackVerified": False,
                "readbackStatusCode": readback_status_code,
                "readbackError": None,
                "contentProvenanceVerified": None,
                "error": {"message": redacted_message},
            }

    results = [_deploy_one(path) for path in files]

    succeeded = sum(1 for item in results if item["success"])
    failed = len(results) - succeeded
    partial_writes = sum(1 for item in results if item.get("partialWrite"))
    write_attempted = any(item.get("writeAttempted") for item in results)
    all_readback_verified = bool(
        results and all(item.get("readbackVerified") for item in results)
    )
    report = {
        "generatedAt": datetime.now(timezone.utc).isoformat(),
        "solution": str(root),
        "endpoint": WORKBOOK_DEPLOYMENT_ENDPOINT,
        "status": "passed" if failed == 0 and all_readback_verified else "failed",
        "writeAttempted": write_attempted,
        "deployed": succeeded,
        "failed": failed,
        "partialWrites": partial_writes,
        "readbackReconciliation": {
            "status": "passed" if failed == 0 and all_readback_verified else "failed",
            "httpMethod": "GET",
            "readbackVerified": all_readback_verified,
        },
        "results": results,
        "reportPath": str(report_path),
    }
    write_json_artifact(root, report_path, report)
    return report
