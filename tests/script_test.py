from __future__ import annotations

import logging
import subprocess
import tomllib
from typing import TYPE_CHECKING
from typing import cast

import pytest

if TYPE_CHECKING:
    from collections.abc import ItemsView
    from typing import NotRequired
    from typing import TypedDict

    class PyProjectProject(TypedDict):
        scripts: NotRequired[dict[str, str]]

    class PyProject(TypedDict):
        project: PyProjectProject


logger = logging.getLogger(__name__)


def entrypoints() -> ItemsView[str, str]:
    with open("pyproject.toml", "rb") as f:
        pyproject: PyProject = cast("PyProject", tomllib.load(f))
    return (pyproject["project"].get("scripts") or {}).items()


@pytest.mark.parametrize("pair", entrypoints())
def test_help(pair: tuple[str, str]) -> None:
    k, _v = pair
    result = subprocess.run([k, "--help"], check=False, capture_output=True, text=True)  # noqa: S603
    if result.returncode != 0:
        logger.error(result.stderr)
        msg = f"Error running {k} --help"
        raise AssertionError(msg)
