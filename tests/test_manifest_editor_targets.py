"""The GUI manifest editor exposes only the 5 permitted service YAML files."""

import asyncio
from http import HTTPStatus
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from env_manager.api import routes_manifests
from env_manager.api.routes_manifests import (
    ManifestRestoreRequest,
    ManifestSaveRequest,
    manifest_targets,
)

EXPECTED_NAMES = {
    "unified_data.yaml",
    "datasets-presets.yaml",
    "unified_models_v2.yaml",
    "config.yaml",
    "presets.yaml",
}


def test_manifest_targets_exclude_requirements_and_runtime_env() -> None:
    """Only the 5 permitted service YAML manifests are exposed to the GUI."""
    names = {t.name for t in manifest_targets()}
    assert names == EXPECTED_NAMES
    assert "runtime_env.yaml" not in names
    assert "package.json" not in names
    assert not any(n.endswith(".txt") for n in names)
    assert all(not t.central for t in manifest_targets())


@pytest.mark.parametrize(
    "forbidden",
    ["runtime_env.yaml", "requirements-training.txt", "package.json"],
)
def test_forbidden_manifests_rejected_with_404(fake_workspace: Path, forbidden: str) -> None:
    """Reading, saving, or restoring forbidden manifests returns 404."""
    del fake_workspace
    with pytest.raises(HTTPException) as read_exc:
        asyncio.run(routes_manifests.read_manifest(name=forbidden))
    assert read_exc.value.status_code == HTTPStatus.NOT_FOUND

    with pytest.raises(HTTPException) as save_exc:
        asyncio.run(
            routes_manifests.save_manifest_content(
                ManifestSaveRequest(name=forbidden, content="key: value\n")
            )
        )
    assert save_exc.value.status_code == HTTPStatus.NOT_FOUND

    with pytest.raises(HTTPException) as restore_exc:
        asyncio.run(
            routes_manifests.restore_manifest_backup(
                ManifestRestoreRequest(name=forbidden)
            )
        )
    assert restore_exc.value.status_code == HTTPStatus.NOT_FOUND


def test_saving_service_registry_creates_backup_and_restores(fake_workspace: Path) -> None:
    """Saving creates a .bak snapshot, never triggers requirements sync, and restores cleanly."""
    target = next(t for t in manifest_targets() if t.name == "config.yaml")
    target_path = target.path_in(fake_workspace)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text("original: true\n", encoding="utf-8")

    request = ManifestSaveRequest(name=target.name, content="updated: true\n")
    with patch.object(routes_manifests, "sync_all_manifests") as sync:
        response = asyncio.run(routes_manifests.save_manifest_content(request))
    sync.assert_not_called()
    assert response["has_backup"] is True
    assert target_path.read_text(encoding="utf-8") == "updated: true\n"

    restored = asyncio.run(
        routes_manifests.restore_manifest_backup(ManifestRestoreRequest(name=target.name))
    )
    assert restored["status"] == "restored"
    assert target_path.read_text(encoding="utf-8") == "original: true\n"
