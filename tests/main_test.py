from __future__ import annotations

import os
import pickle
import sqlite3
import subprocess
import sys
from contextlib import closing
from typing import TYPE_CHECKING

import pytest

from persistent_cache import __main__ as package_main
from persistent_cache import cli
from persistent_cache.backend.sqlite import SqliteCacheBackend
from persistent_cache.decorators import cache_decorator_factory

if TYPE_CHECKING:
    from collections.abc import Generator
    from pathlib import Path

# Prints the folder and a new value on each run, so a repeated value is a cache hit.
PRINT_UNIQUE = "import os, uuid; print(os.path.basename(os.getcwd()), uuid.uuid4())"
UNIQUE = ["--", sys.executable, "-c", PRINT_UNIQUE]


@pytest.fixture
def _cli_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[None]:
    backend = SqliteCacheBackend(str(tmp_path / "cli.sqlite"))
    monkeypatch.setattr(cli, "sqlite_cache", cache_decorator_factory(backend=backend))
    yield
    backend.connection.close()


def dev_cache(*args: str, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        ["dev-cache", *args],  # noqa: S607
        check=False,
        capture_output=True,
        encoding="utf-8",
        env=env,
        cwd=cwd,
    )


@pytest.mark.usefixtures("_cli_cache")
def test_output_is_cached(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(UNIQUE) == 0
    first = capsys.readouterr().out
    assert cli.main(UNIQUE) == 0
    assert capsys.readouterr().out == first
    assert cli.main(["--minutes", "0", *UNIQUE]) == 0
    assert capsys.readouterr().out != first


@pytest.mark.usefixtures("_cli_cache")
def test_include_dir_caches_per_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    outputs: list[str] = []
    for name in ("one", "two", "one"):
        folder = tmp_path / name
        folder.mkdir(exist_ok=True)
        monkeypatch.chdir(folder)
        assert cli.main(["--include-dir", *UNIQUE]) == 0
        outputs.append(capsys.readouterr().out)
    assert [output.split()[0] for output in outputs] == ["one", "two", "one"]
    assert outputs[0] == outputs[2]


@pytest.mark.usefixtures("_cli_cache")
def test_failing_command_is_not_cached(tmp_path: Path) -> None:
    marker = tmp_path / "ran"
    script = f"import sys; open({str(marker)!r}, 'a').write('x'); sys.exit(3)"
    for _ in range(2):
        with pytest.raises(SystemExit) as error:
            cli.main(["--", sys.executable, "-c", script])
        assert error.value.code == 3
    assert marker.read_text(encoding="utf-8") == "xx"


def test_command_keeps_its_cache_between_runs(
    home: Path, home_env: dict[str, str], tmp_path: Path
) -> None:
    first = dev_cache(*UNIQUE, env=home_env, cwd=tmp_path)
    assert first.returncode == 0, first.stderr
    assert dev_cache(*UNIQUE, env=home_env, cwd=tmp_path).stdout == first.stdout

    # The location and the key must stay the same, or users lose their caches.
    path = home / ".cache" / "persistent_cache" / "data.sqlite"
    with closing(sqlite3.connect(path)) as connection:
        rows = connection.execute("SELECT function, args, kwargs FROM cache").fetchall()
    assert len(rows) == 1
    function, args, kwargs = rows[0]
    assert function == "persistent_cache.cli.run_cli_helper"
    assert pickle.loads(args) == ()  # noqa: S301
    assert pickle.loads(kwargs) == {"cmd": UNIQUE[1:], "cwd": None}  # noqa: S301


def test_no_cache_variable(home: Path, home_env: dict[str, str], tmp_path: Path) -> None:
    env = {**home_env, "NO_CACHE": "1"}
    outputs = {dev_cache(*UNIQUE, env=env, cwd=tmp_path).stdout for _ in range(2)}
    assert len(outputs) == 2
    assert os.listdir(home) == []


def test_package_main(capsys: pytest.CaptureFixture[str]) -> None:
    assert package_main.main([]) == 0
    assert capsys.readouterr().out == "Arguments: vars(args)={}\n"
