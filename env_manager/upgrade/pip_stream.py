"""Live line-by-line streaming for ``pip install`` with ASCII progress bars."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Generator
from pathlib import Path
from typing import Any

from env_manager.upgrade.models import UpgradeEvent

_COLLECTING_RE = re.compile(r"^Collecting\s+([A-Za-z0-9_.\-]+)")
_DOWNLOADING_RE = re.compile(r"^Downloading\s+(\S+)(?:\s+\(([^)]+)\))?")
_INSTALLING_RE = re.compile(r"^Installing collected packages:\s*(.+)")
_SUCCESS_RE = re.compile(r"^Successfully installed\s+(.+)")
_NORM_RE = re.compile(r"[-_.]+")
_TAIL_LINE_LIMIT = 40


def _norm(name: str) -> str:
    return _NORM_RE.sub("-", name).lower()


def format_progress_bar(current: int, total: int, width: int = 20) -> str:
    """Return a pure-ASCII progress bar like ``[####----------------]  20.0% (9/45)``."""
    safe_total = max(1, total)
    clamped = min(safe_total, max(0, current))
    ratio = clamped / safe_total
    filled = round(ratio * width)
    gauge = "#" * filled + "-" * (width - filled)
    return f"[{gauge}] {ratio * 100.0:5.1f}% ({clamped}/{safe_total})"


def _spec_names(specs: list[str]) -> set[str]:
    names: set[str] = set()
    for spec in specs:
        base = re.split(r"[=<>!~;\s\[]", spec, maxsplit=1)[0].strip()
        if base:
            names.add(_norm(base))
    return names


def _drain_stdout(
    project: str,
    stdout: Any,
    targets: set[str],
    tail_lines: list[str],
) -> Generator[UpgradeEvent]:
    seen: set[str] = set()
    total = max(1, len(targets))
    for raw_line in stdout:
        line = raw_line.strip()
        if not line:
            continue
        tail_lines.append(line)
        if len(tail_lines) > _TAIL_LINE_LIMIT:
            tail_lines.pop(0)
        ev = _parse_pip_line(project, line, targets, seen, total)
        if ev is not None:
            yield ev


def stream_pip_install(
    project: str,
    python_path: Path,
    specs: list[str],
    extra_args: list[str] | None = None,
    timeout: int = 1800,
) -> Generator[UpgradeEvent, None, tuple[bool, str]]:
    """Run ``pip install`` streaming per-package progress events.

    Yields ``UpgradeEvent(status="progress")`` as packages are collected,
    downloaded, and installed. Returns ``(ok, output_tail)`` via generator return.
    """
    cmd = [
        str(python_path), "-m", "pip", "install", "--progress-bar", "off",
        *(extra_args or []), *specs,
    ]
    tail_lines: list[str] = []
    try:
        with subprocess.Popen(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ) as proc:
            assert proc.stdout is not None
            yield from _drain_stdout(project, proc.stdout, _spec_names(specs), tail_lines)
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
                return False, f"pip install timed out after {timeout}s"
    except OSError as exc:
        return False, str(exc)

    tail = "\n".join(tail_lines)
    return (True, tail or "ok") if rc == 0 else (False, (tail or "pip upgrade failed.")[-500:])


def _parse_pip_line(
    project: str,
    line: str,
    targets: set[str],
    seen: set[str],
    total: int,
) -> UpgradeEvent | None:
    m_col = _COLLECTING_RE.match(line)
    if m_col:
        pkg = m_col.group(1)
        norm_pkg = _norm(pkg)
        if norm_pkg in targets and norm_pkg not in seen:
            seen.add(norm_pkg)
            gauge = format_progress_bar(len(seen), total)
            return UpgradeEvent(
                project=project,
                package=pkg,
                old_version="",
                new_version="",
                status="progress",
                message=f"{gauge} Collecting {pkg}...",
            )
        return None

    m_dl = _DOWNLOADING_RE.match(line)
    if m_dl:
        artifact = Path(m_dl.group(1)).name
        size = f" ({m_dl.group(2)})" if m_dl.group(2) else ""
        gauge = format_progress_bar(len(seen), total)
        return UpgradeEvent(
            project=project,
            package="download",
            old_version="",
            new_version="",
            status="progress",
            message=f"{gauge} Downloading {artifact}{size}",
        )

    m_inst = _INSTALLING_RE.match(line)
    if m_inst:
        pkg_count = len([p for p in m_inst.group(1).split(",") if p.strip()])
        gauge = format_progress_bar(total, total)
        return UpgradeEvent(
            project=project,
            package="install",
            old_version="",
            new_version="",
            status="progress",
            message=f"{gauge} Installing {pkg_count} collected package(s)...",
        )

    if _SUCCESS_RE.match(line):
        gauge = format_progress_bar(total, total)
        return UpgradeEvent(
            project=project,
            package="install",
            old_version="",
            new_version="",
            status="progress",
            message=f"{gauge} Packages installed.",
        )

    return None
