"""Weekly pip and npm upgrade availability checker for LemGendary Environment Manager."""

from __future__ import annotations

import json
import logging
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("lem_env.upgrade_checker")

WEEKLY_INTERVAL_SECONDS = 7 * 24 * 3600


def _state_file(workspace_root: Path) -> Path:
    return workspace_root / ".lgd_server" / "upgrade_check_state.json"


def _read_last_checked(state_path: Path) -> float:
    if not state_path.is_file():
        return 0.0
    try:
        data = json.loads(state_path.read_text(encoding="utf-8"))
        return float(data.get("last_checked_ts", 0.0))
    except (OSError, ValueError, TypeError) as exc:
        logger.debug("Could not read upgrade check state %s: %s", state_path, exc)
        return 0.0


def _write_last_checked(state_path: Path, timestamp: float) -> None:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"last_checked_ts": timestamp}
    state_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def is_weekly_check_due(
    workspace_root: Path,
    now_ts: float | None = None,
    interval_seconds: int = WEEKLY_INTERVAL_SECONDS,
) -> bool:
    """Return True when at least ``interval_seconds`` have passed since the last check."""
    now = time.time() if now_ts is None else now_ts
    last = _read_last_checked(_state_file(workspace_root))
    return (now - last) >= interval_seconds


def dismiss_weekly_prompt(workspace_root: Path, now_ts: float | None = None) -> float:
    """Record the current timestamp so the weekly prompt waits another 7 days."""
    now = time.time() if now_ts is None else now_ts
    _write_last_checked(_state_file(workspace_root), now)
    return now


def _run_json_cmd(cmd: list[str], cwd: Path, timeout: int = 30) -> Any:
    cflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        res = subprocess.run(
            cmd,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            creationflags=cflags,
        )
        raw = (res.stdout or "").strip()
        if not raw:
            return None
        return json.loads(raw)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.debug("Upgrade probe command %s failed: %s", cmd, exc)
        return None


def _probe_pip_outdated(workspace_root: Path) -> list[dict[str, str]]:
    """Query outdated Python packages via ``uv pip list --outdated --format json``."""
    venv_py = workspace_root / "lemgendary-env-manager" / ".venv" / "Scripts" / "python.exe"
    if not venv_py.is_file():
        venv_py = workspace_root / "lemgendary-env-manager" / ".venv" / "bin" / "python"
    if not venv_py.is_file():
        return []
    parsed = _run_json_cmd(
        ["uv", "pip", "list", "--outdated", "--format", "json", "--python", str(venv_py)],
        cwd=workspace_root,
    )
    if not isinstance(parsed, list):
        return []
    out: list[dict[str, str]] = []
    for item in parsed:
        if isinstance(item, dict) and item.get("name"):
            out.append(
                {
                    "name": str(item["name"]),
                    "current": str(item.get("version", "")),
                    "latest": str(item.get("latest_version", "")),
                }
            )
    return out


def _probe_npm_outdated(workspace_root: Path) -> list[dict[str, str]]:
    """Query outdated npm packages in ``lemgendary-ai-studio-gui``."""
    gui_dir = workspace_root / "lemgendary-ai-studio-gui"
    if not (gui_dir / "package.json").is_file():
        return []
    npm_bin = "npm.cmd" if sys.platform == "win32" else "npm"
    parsed = _run_json_cmd([npm_bin, "outdated", "--json"], cwd=gui_dir)
    if not isinstance(parsed, dict):
        return []
    out: list[dict[str, str]] = []
    for pkg_name, info in parsed.items():
        if isinstance(info, dict):
            out.append(
                {
                    "name": str(pkg_name),
                    "current": str(info.get("current", "")),
                    "latest": str(info.get("latest", "")),
                }
            )
    return out


def check_available_upgrades(
    workspace_root: Path,
    *,
    force: bool = False,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Check for available pip and npm upgrades when the weekly interval is due."""
    now = time.time() if now_ts is None else now_ts
    due = force or is_weekly_check_due(workspace_root, now_ts=now)
    if not due:
        return {
            "due": False,
            "checked_at": _read_last_checked(_state_file(workspace_root)),
            "pip_outdated": [],
            "npm_outdated": [],
            "total_outdated": 0,
        }

    pip_outdated = _probe_pip_outdated(workspace_root)
    npm_outdated = _probe_npm_outdated(workspace_root)
    _write_last_checked(_state_file(workspace_root), now)
    return {
        "due": True,
        "checked_at": now,
        "pip_outdated": pip_outdated,
        "npm_outdated": npm_outdated,
        "total_outdated": len(pip_outdated) + len(npm_outdated),
    }
