"""Manifest routes: list, sync, read, validate and save the ecosystem manifests."""

import asyncio
import os
import re
from dataclasses import dataclass
from pathlib import Path

import yaml
from fastapi import (
    APIRouter,
    HTTPException,
    Query,
)
from pydantic import BaseModel

from env_manager._logging import get_logger
from env_manager.ecosystem import ecosystem
from env_manager.requirements_manager import sync_all_manifests
from env_manager.workspace import ENV_MANAGER_DIR, workspace_root

router = APIRouter()
_log = get_logger(__name__)


@router.get("/api/manifests")
async def get_manifests():
    """Return the text of each central requirements manifest by file name."""
    env_mgr_dir = ENV_MANAGER_DIR
    manifests_dir = env_mgr_dir / "requirements"
    manifests = {}
    if manifests_dir.exists():
        for mf in manifests_dir.glob("*.txt"):
            manifests[mf.name] = mf.read_text(encoding="utf-8")
    return {"manifests": manifests}


@router.post("/api/manifests/sync")
async def sync_manifests():
    """Copy the central manifests into the sibling projects."""
    loop = asyncio.get_running_loop()
    results = await loop.run_in_executor(None, sync_all_manifests)
    formatted = {k: {"success": ok, "message": msg} for k, (ok, msg) in results.items()}
    return {"status": "success", "results": formatted}


class ManifestValidateRequest(BaseModel):
    """Body of ``POST /api/manifests/validate``."""
    name: str
    content: str


class ManifestSaveRequest(BaseModel):
    """Body of ``POST /api/manifests/save``."""
    name: str
    content: str


class ManifestRestoreRequest(BaseModel):
    """Body of ``POST /api/manifests/restore-backup``."""
    name: str


_EMOJI_RE = re.compile(
    "["
    "\U0001f300-\U0001faff"
    "\U00002700-\U000027bf"
    "\U0001f000-\U0001f02f"
    "\U0001f0a0-\U0001f0ff"
    "]",
    flags=re.UNICODE,
)
_ABS_PATH_RE = re.compile(
    r"(?:^|[\s'\"])(?:[A-Za-z]:[/\\]|/(?:home|Users|root|var|opt|etc)/|file:///)",
    flags=re.MULTILINE,
)


def _validate_yaml_payload(content: str) -> str | None:
    """Validate YAML syntax, mapping root, zero emojis, and relative-only paths."""
    try:
        parsed = yaml.safe_load(content)
    except yaml.YAMLError as exc:
        return f"YAML syntax error: {exc}"
    if not isinstance(parsed, dict):
        return f"Root YAML document must be a mapping, got {type(parsed).__name__}"
    if _EMOJI_RE.search(content):
        return "Manifest content must not contain emojis."
    if _ABS_PATH_RE.search(content):
        return "Manifest content must not contain absolute filesystem paths."
    return None


def _atomic_write_with_backup(target_path: Path, content: str) -> None:
    """Create a .bak snapshot if target exists, then atomically replace target."""
    if target_path.exists():
        bak_path = target_path.with_suffix(target_path.suffix + ".bak")
        bak_path.write_bytes(target_path.read_bytes())
    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
    tmp_path.write_text(content, encoding="utf-8")
    os.replace(tmp_path, target_path)


@dataclass(frozen=True)
class ManifestTarget:
    """An editable manifest: its file name, owning project and where the file lives.

    ``folder`` is the workspace folder holding the file (the owning project
    unless set). Central manifests live in the env-manager's
    ``requirements/`` and are copied into their project by
    :func:`sync_all_manifests` (``central=True``).
    """

    name: str
    project: str
    relative_path: str
    format: str
    description: str
    folder: str | None = None
    central: bool = False

    def path_in(self, root: Path) -> Path:
        """Absolute path of the file under workspace ``root``."""
        return root / (self.folder or self.project) / self.relative_path

    def describe(self) -> dict[str, str]:
        """The public fields listed by ``/api/manifests/registry``."""
        return {
            "name": self.name, "project": self.project,
            "format": self.format, "description": self.description,
        }


_SERVICE_MANIFESTS: tuple[tuple[str, str, str, str], ...] = (
    ("dataset-compiler", "unified_data.yaml", "unified_data.yaml",
     "Authoritative dataset and source repository registry."),
    ("dataset-compiler", "datasets-presets.yaml", "presets.yaml",
     "Canonical dataset compilation and container presets."),
    ("training-suite", "unified_models_v2.yaml", "unified_models_v2.yaml",
     "Neural architecture registry and training hyperparameters."),
    ("training-suite", "config.yaml", "config.yaml",
     "Global training execution and hardware governor configuration."),
    ("training-suite", "presets.yaml", "presets.yaml",
     "Canonical training and evaluation preset profiles."),
)
"""GUI-editable YAML registries and configs: ``(service id, name, path, description)``."""


def manifest_targets() -> list[ManifestTarget]:
    """Every GUI-editable YAML manifest; project folders come from ``ecosystem.json``.

    Requirements manifests and ``runtime_env.yaml`` are intentionally excluded so they
    cannot be viewed or edited from the GUI.
    """
    eco = ecosystem()
    return [
        ManifestTarget(
            name, eco.require_service(service_id).project, path,
            "yaml", description,
        )
        for service_id, name, path, description in _SERVICE_MANIFESTS
    ]


def _find_manifest_target(name: str) -> ManifestTarget | None:
    return next((t for t in manifest_targets() if t.name == name), None)


def _resolve_manifest_target(name: str) -> Path | None:
    target = _find_manifest_target(name)
    return target.path_in(workspace_root()) if target else None


@router.get("/api/manifests/registry")
async def get_manifest_registry():
    """List all GUI-editable YAML manifests, locations, and backup availability."""
    items = []
    root = workspace_root()
    for target in manifest_targets():
        target_path = target.path_in(root)
        exists = target_path.exists()
        has_backup = target_path.with_suffix(target_path.suffix + ".bak").exists()
        items.append({
            **target.describe(),
            "exists": exists,
            "has_backup": has_backup,
            "size_bytes": target_path.stat().st_size if exists else 0,
            "path": str(target_path),
        })
    return {"manifests": items}


@router.get("/api/manifests/read")
async def read_manifest(name: str = Query(..., description="Target manifest name")):
    """Read full text content of a permitted YAML manifest."""
    target_path = _resolve_manifest_target(name)
    if not target_path or not target_path.exists():
        raise HTTPException(status_code=404, detail=f"Manifest '{name}' not found")
    content = target_path.read_text(encoding="utf-8")
    has_backup = target_path.with_suffix(target_path.suffix + ".bak").exists()
    return {
        "name": name,
        "format": "yaml",
        "path": str(target_path),
        "has_backup": has_backup,
        "content": content,
    }


@router.post("/api/manifests/validate")
async def validate_manifest_content(req: ManifestValidateRequest):
    """Validate YAML syntax, root mapping, zero-emoji, and relative-path rules."""
    target_path = _resolve_manifest_target(req.name)
    if not target_path:
        raise HTTPException(status_code=404, detail=f"Unknown manifest '{req.name}'")
    error = _validate_yaml_payload(req.content)
    if error:
        _log.info("Manifest %s failed validation: %s", req.name, error)
        return {"valid": False, "error": error}
    return {"valid": True, "error": None}


@router.post("/api/manifests/save")
async def save_manifest_content(req: ManifestSaveRequest):
    """Validate, back up and atomically write YAML manifest content to disk."""
    target = _find_manifest_target(req.name)
    if not target:
        raise HTTPException(status_code=404, detail=f"Unknown manifest '{req.name}'")
    target_path = target.path_in(workspace_root())
    error = _validate_yaml_payload(req.content)
    if error:
        _log.info("Rejected manifest %s save: %s", req.name, error)
        raise HTTPException(status_code=400, detail=error)

    _atomic_write_with_backup(target_path, req.content)
    return {
        "status": "success",
        "name": req.name,
        "has_backup": target_path.with_suffix(target_path.suffix + ".bak").exists(),
        "bytes_written": len(req.content.encode("utf-8")),
    }


@router.post("/api/manifests/restore-backup")
async def restore_manifest_backup(req: ManifestRestoreRequest):
    """Validate and restore the .bak snapshot for a permitted YAML manifest."""
    target = _find_manifest_target(req.name)
    if not target:
        raise HTTPException(status_code=404, detail=f"Unknown manifest '{req.name}'")
    target_path = target.path_in(workspace_root())
    bak_path = target_path.with_suffix(target_path.suffix + ".bak")
    if not bak_path.exists():
        raise HTTPException(status_code=404, detail=f"No backup found for '{req.name}'")
    bak_content = bak_path.read_text(encoding="utf-8")
    error = _validate_yaml_payload(bak_content)
    if error:
        raise HTTPException(status_code=400, detail=f"Backup validation failed: {error}")
    tmp_path = target_path.with_suffix(target_path.suffix + ".tmp")
    tmp_path.write_text(bak_content, encoding="utf-8")
    os.replace(tmp_path, target_path)
    return {
        "status": "restored",
        "name": req.name,
        "bytes_written": len(bak_content.encode("utf-8")),
        "content": bak_content,
    }
