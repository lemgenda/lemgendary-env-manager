"""Generate dark-themed whitepaper charts from model CSV telemetry.

For each target model under ``LemGendaryModels/<model>/``, generates up to
three separate versioned PNG charts into ``LemGendaryModels/<model>/visualizations/``:
  1. ``metrics_curves_vN.png`` (from ``metrics.csv``)
  2. ``history_curves_vN.png`` (from ``history.csv``)
  3. ``head_metrics_curves_vN.png`` (from ``head_metrics.csv``)
"""

from __future__ import annotations

import argparse
import csv
import importlib
import math
import re
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
MODELS_ROOT = REPO_ROOT / "LemGendaryModels"

_BG_FIG = "#0d1117"
_BG_AX = "#161b22"
_GRID = "#30363d"
_TEXT = "#e6edf3"
_PALETTE = [
    "#58a6ff",
    "#3fb950",
    "#f78166",
    "#d2a8ff",
    "#ffa657",
    "#79c0ff",
    "#56d364",
    "#ff7b72",
    "#e3b341",
    "#a5d6ff",
    "#bc8cff",
]
_SKIP_COLS = {
    "epoch",
    "timestamp",
    "is_best",
    "checkpoint_path",
    "stage",
    "role",
    "phase",
    "fold",
    "pairs",
    "temp",
    "clamp",
    "cooldown",
    "accumulation",
    "stress",
    "data",
    "res",
    "batch",
    "epoch_time",
    "val_time",
    "grad_norm",
    "steps",
}
_LOWER_HINTS = ("loss", "lpips", "fid", "mae", "mse", "drawdown", "maxdd", "perplexity", "nme")


def _next_versioned_path(out_dir: Path, stem: str) -> Path:
    """Return ``out_dir / f'{stem}_v{N}.png'`` with N = max existing + 1."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pattern = re.compile(rf"^{re.escape(stem)}_v(\d+)\.png$")
    highest = 0
    for item in out_dir.iterdir():
        match = pattern.match(item.name)
        if match:
            highest = max(highest, int(match.group(1)))
    return out_dir / f"{stem}_v{highest + 1}.png"


def _load_numeric_series(csv_path: Path) -> tuple[list[float], dict[str, list[float]]]:
    """Read 100% of rows from ``csv_path`` into (epochs, numeric_series)."""
    with csv_path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames:
            return [], {}
        epoch_col = next(
            (c for c in reader.fieldnames if c and c.strip().lower() == "epoch"),
            None,
        )
        rows = list(reader)

    if not rows:
        return [], {}

    epochs: list[float] = []
    series: dict[str, list[float]] = {}
    candidate_cols = [
        c for c in (reader.fieldnames or []) if c and c.strip().lower() not in _SKIP_COLS
    ]
    for col in candidate_cols:
        series[col] = []

    for idx, row in enumerate(rows, start=1):
        ep_raw = row.get(epoch_col, "") if epoch_col else ""
        try:
            epochs.append(float(ep_raw) if str(ep_raw).strip() else float(idx))
        except ValueError:
            epochs.append(float(idx))
        for col in candidate_cols:
            raw = row.get(col, "")
            try:
                val = float(raw) if raw is not None and str(raw).strip() != "" else float("nan")
            except ValueError:
                val = float("nan")
            series[col].append(val)

    valid_series = {
        col: vals for col, vals in series.items() if any(not math.isnan(v) for v in vals)
    }
    return epochs, valid_series


def _group_columns(cols: list[str], source_name: str) -> list[tuple[str, list[str]]]:
    """Split columns into clean subplots by polarity and scale."""
    if source_name == "head_metrics":
        ent_cols = [c for c in cols if "entropy" in c.lower() or "loss" in c.lower()]
        other_cols = [c for c in cols if c not in ent_cols]
        groups: list[tuple[str, list[str]]] = []
        if other_cols:
            groups.append(("Per-Head Rates / Routing Weights", other_cols))
        if ent_cols:
            groups.append(("Head Entropy & Critic Loss", ent_cols))
        return groups

    losses = [c for c in cols if "loss" in c.lower()]
    lr_cols = [c for c in cols if c.lower() == "lr"]
    lower_better = [
        c
        for c in cols
        if c not in losses
        and c not in lr_cols
        and any(h in c.lower() for h in _LOWER_HINTS)
    ]
    higher_better = [
        c for c in cols if c not in losses and c not in lr_cols and c not in lower_better
    ]
    groups = []
    if higher_better:
        groups.append(("Primary Metrics (Higher is Better)", higher_better))
    if lower_better:
        groups.append(("Error / Perceptual Metrics (Lower is Better)", lower_better))
    if losses:
        groups.append(("Training & Validation Loss", losses))
    if lr_cols:
        groups.append(("Learning Rate Schedule", lr_cols))
    return groups


def _load_pyplot() -> Any:
    """Select the headless Agg backend before importing pyplot."""
    mpl = importlib.import_module("matplotlib")
    mpl.use("Agg")
    return importlib.import_module("matplotlib.pyplot")


def _plot_panel(
    ax: Any,
    epochs: list[float],
    series: dict[str, list[float]],
    title: str,
    cols: list[str],
) -> None:
    """Render one dark-themed subplot panel."""
    ax.set_facecolor(_BG_AX)
    for c_idx, col in enumerate(cols):
        ax.plot(
            epochs,
            series[col],
            label=col,
            color=_PALETTE[c_idx % len(_PALETTE)],
            linewidth=1.6,
        )
    ax.set_title(title, color=_TEXT, fontsize=10, loc="left", pad=6)
    ax.grid(True, color=_GRID, linestyle="--", alpha=0.5)
    ax.tick_params(colors=_TEXT, labelsize=8.5)
    for spine in ax.spines.values():
        spine.set_color(_GRID)
    ax.legend(
        loc="best",
        facecolor=_BG_FIG,
        edgecolor=_GRID,
        labelcolor=_TEXT,
        fontsize=8,
        ncol=min(4, max(1, len(cols))),
    )


def render_csv_chart(model_name: str, csv_path: Path, stem: str, out_dir: Path) -> Path | None:
    """Render one dark-themed multi-panel chart for ``csv_path``."""
    plt = _load_pyplot()
    epochs, series = _load_numeric_series(csv_path)
    if not epochs or not series:
        return None
    groups = _group_columns(list(series.keys()), stem.replace("_curves", ""))
    if not groups:
        return None

    fig, axes = plt.subplots(
        len(groups), 1, figsize=(11, 3.4 * len(groups)), sharex=True, squeeze=False
    )
    fig.patch.set_facecolor(_BG_FIG)
    fig.suptitle(
        f"{model_name} - {csv_path.name} ({len(epochs)} epochs)",
        color=_TEXT,
        fontsize=13,
        fontweight="bold",
        y=0.995,
    )
    for ax_idx, (title, cols) in enumerate(groups):
        _plot_panel(axes[ax_idx, 0], epochs, series, title, cols)

    axes[-1, 0].set_xlabel("Epoch", color=_TEXT, fontsize=9.5)
    fig.tight_layout(rect=(0.0, 0.0, 1.0, 0.97))
    out_path = _next_versioned_path(out_dir, stem)
    fig.savefig(out_path, dpi=150, facecolor=_BG_FIG)
    plt.close(fig)
    return out_path


def generate_for_model(model_dir: Path) -> list[Path]:
    """Generate charts for every available CSV source in ``model_dir``."""
    out_dir = model_dir / "visualizations"
    sources = (
        ("metrics.csv", "metrics_curves"),
        ("history.csv", "history_curves"),
        ("head_metrics.csv", "head_metrics_curves"),
    )
    generated: list[Path] = []
    for filename, stem in sources:
        csv_path = model_dir / filename
        if not csv_path.is_file() or csv_path.stat().st_size == 0:
            continue
        saved = render_csv_chart(model_dir.name, csv_path, stem, out_dir)
        if saved is not None:
            generated.append(saved)
    return generated


def main() -> None:
    """CLI entry point for generating whitepaper charts."""
    parser = argparse.ArgumentParser(description="Generate whitepaper charts from model CSVs.")
    parser.add_argument("--model", type=str, default="", help="Single model folder name.")
    parser.add_argument("--all", action="store_true", help="Generate charts for all models.")
    args = parser.parse_args()

    if args.model:
        targets = [MODELS_ROOT / args.model]
    elif args.all:
        targets = sorted(p for p in MODELS_ROOT.iterdir() if p.is_dir())
    else:
        parser.error("Specify --model <model_key> or --all.")
        return

    for model_dir in targets:
        if not model_dir.is_dir():
            print(f"[SKIP] Model directory not found: {model_dir.name}")
            continue
        outputs = generate_for_model(model_dir)
        if outputs:
            names = ", ".join(p.name for p in outputs)
            print(f"[OK] {model_dir.name}: generated {len(outputs)} chart(s) -> {names}")
        else:
            print(f"[SKIP] {model_dir.name}: no plottable CSV telemetry found")


if __name__ == "__main__":
    main()
