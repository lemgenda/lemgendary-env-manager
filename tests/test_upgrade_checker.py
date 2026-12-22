"""Unit tests for weekly pip/npm upgrade checker."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from env_manager.upgrade_checker import (
    WEEKLY_INTERVAL_SECONDS,
    check_available_upgrades,
    dismiss_weekly_prompt,
    is_weekly_check_due,
)


class TestUpgradeChecker(unittest.TestCase):
    """Verify 7-day cadence, dismissal persistence, and pip/npm payload aggregation."""

    def test_weekly_cadence_and_dismissal(self) -> None:
        """Check is due initially, skipped after dismiss, and due again after 7 days."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t0 = 1_700_000_000.0
            self.assertTrue(is_weekly_check_due(root, now_ts=t0))
            dismiss_weekly_prompt(root, now_ts=t0)
            self.assertFalse(is_weekly_check_due(root, now_ts=t0 + 3600.0))
            self.assertTrue(
                is_weekly_check_due(root, now_ts=t0 + WEEKLY_INTERVAL_SECONDS + 1.0)
            )

    def test_check_available_upgrades_aggregates_counts(self) -> None:
        """Aggregates pip and npm outdated counts and respects non-due fast path."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            t0 = 1_700_000_000.0
            with (
                patch(
                    "env_manager.upgrade_checker._probe_pip_outdated",
                    return_value=[{"name": "ruff", "current": "0.1", "latest": "0.2"}],
                ),
                patch(
                    "env_manager.upgrade_checker._probe_npm_outdated",
                    return_value=[{"name": "vite", "current": "6.0", "latest": "6.1"}],
                ),
            ):
                res = check_available_upgrades(root, now_ts=t0)
                self.assertTrue(res["due"])
                self.assertEqual(res["total_outdated"], 2)
                # Second call within 7 days skips probing
                res2 = check_available_upgrades(root, now_ts=t0 + 60.0)
                self.assertFalse(res2["due"])
                self.assertEqual(res2["total_outdated"], 0)


if __name__ == "__main__":
    unittest.main()
