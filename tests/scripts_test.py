from __future__ import annotations

import subprocess
import tomllib
from pathlib import Path
from typing import cast

import pytest

PYPROJECT = Path(__file__).parent.parent / "pyproject.toml"


def entrypoints() -> list[str]:
    pyproject = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))
    return list(cast("dict[str, str]", pyproject["project"]["scripts"]))


@pytest.mark.parametrize("command", entrypoints())
def test_help(command: str) -> None:
    result = subprocess.run([command, "--help"], check=False, capture_output=True, text=True)  # noqa: S603
    assert result.returncode == 0, result.stderr
