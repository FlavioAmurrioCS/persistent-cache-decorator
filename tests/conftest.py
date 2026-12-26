from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest

from persistent_cache import decorators

if TYPE_CHECKING:
    from pathlib import Path


@pytest.fixture(autouse=True)
def _isolated_cache_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Keep the tests out of the user's own cache folder."""
    monkeypatch.setattr(decorators, "DEFAULT_CACHE_LOCATION", tmp_path / "default")
    monkeypatch.delenv("NO_CACHE", raising=False)
    monkeypatch.delenv("RE_CACHE", raising=False)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """Return an empty home folder for subprocesses."""
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def home_env(home: Path) -> dict[str, str]:
    """Return an environment in which `~` is the `home` fixture on every platform."""
    return {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
