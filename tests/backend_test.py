from __future__ import annotations

import asyncio
import atexit
import datetime as dt
import os
import pickle
import subprocess
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any
from typing import cast

import pytest

from persistent_cache import decorators
from persistent_cache.backend import CacheBackend
from persistent_cache.backend import get_function_identifier
from persistent_cache.backend.json import JsonCacheBackend
from persistent_cache.backend.pickle import PickleCacheBackend
from persistent_cache.backend.sqlite import SqliteCacheBackend
from persistent_cache.decorators import persistent_cache
from persistent_cache.wrappers import lru_cache

if TYPE_CHECKING:
    from collections.abc import Generator

Backend = JsonCacheBackend | PickleCacheBackend | SqliteCacheBackend
BACKENDS: list[type[Backend]] = [JsonCacheBackend, PickleCacheBackend, SqliteCacheBackend]

# Calls a cached function in a new process, and prints how often it really ran.
WORKER = """
import sys
from persistent_cache.backend.json import JsonCacheBackend
from persistent_cache.backend.pickle import PickleCacheBackend
from persistent_cache.backend.sqlite import SqliteCacheBackend
from persistent_cache.decorators import persistent_cache

ran = 0

def square(x):
    global ran
    ran += 1
    return x * x

name, path, start, stop = sys.argv[1:]
cached = persistent_cache(backend=globals()[name](path), hours=1)(square)
numbers = range(int(start), int(stop))
assert [cached(x) for x in numbers] == [x * x for x in numbers]
print(ran)
"""


class Counter:
    """A function that returns how often it ran."""

    def __init__(self) -> None:
        self.calls = 0

    def run(self, *_args: object, **_kwargs: object) -> int:
        self.calls += 1
        return self.calls

    async def run_async(self, *_args: object) -> int:
        await asyncio.sleep(0)
        return self.run()


def sample(*args: object, **kwargs: object) -> list[object]:
    return [*args, *kwargs]


@pytest.fixture(params=BACKENDS)
def backend(request: pytest.FixtureRequest, tmp_path: Path) -> Generator[Backend]:
    backend_type = cast("type[Backend]", request.param)
    result = backend_type(str(tmp_path / "cache file ñ 日本"))
    yield result
    if isinstance(result, SqliteCacheBackend):
        result.connection.close()


def worker(backend: type[Backend], path: Path, start: int, stop: int) -> subprocess.Popen[str]:
    return subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", WORKER, backend.__name__, str(path), str(start), str(stop)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )


def finish(process: subprocess.Popen[str]) -> int:
    stdout, stderr = process.communicate(timeout=60)
    assert process.returncode == 0, stderr
    return int(stdout)


# Cache keys and file locations. A change here makes users lose their caches.


def test_default_locations() -> None:
    folder = Path("~/.cache/persistent_cache").expanduser().as_posix()
    backends = {
        "data.json": decorators.CACHE_BACKEND_JSON,
        "data.pickle": decorators.CACHE_BACKEND_PICKLE,
        "data.sqlite": decorators.CACHE_BACKEND_SQLITE,
    }
    for name, default in backends.items():
        assert isinstance(default, (JsonCacheBackend, SqliteCacheBackend))
        assert default.file_path == f"{folder}/{name}"


@pytest.mark.parametrize("backend_type", [JsonCacheBackend, PickleCacheBackend])
def test_text_keys(backend_type: type[JsonCacheBackend]) -> None:
    key = backend_type("unused").hash_key(func=sample, args=("", 0, None), kwargs={"é": [1.0]})
    assert key == (f"{__name__}.sample", "args: ('', 0, None), kwargs: {'é': [1.0]}")


def test_sqlite_keys() -> None:
    args = ("", 0, None)
    kwargs = {"é": [1.0]}
    key = SqliteCacheBackend("unused").hash_key(func=sample, args=args, kwargs=kwargs)
    assert key == (f"{__name__}.sample", (pickle.dumps(args), pickle.dumps(kwargs)))


def test_function_identifier() -> None:
    assert get_function_identifier(Counter.run) == f"{__name__}.Counter.run"
    assert get_function_identifier(Counter().run) == f"{__name__}.Counter.run"


# Files


@pytest.mark.parametrize("backend_type", BACKENDS)
def test_cache_is_kept_between_processes(backend_type: type[Backend], tmp_path: Path) -> None:
    path = tmp_path / "folder with spaces ñ 日本" / "data"
    path.parent.mkdir()
    assert finish(worker(backend_type, path, 0, 3)) == 3
    assert finish(worker(backend_type, path, 0, 5)) == 2
    # Nothing keeps the file open, which Windows would not allow.
    path.unlink()
    assert finish(worker(backend_type, path, 0, 3)) == 3


def test_processes_share_a_sqlite_file(tmp_path: Path) -> None:
    path = tmp_path / "data.sqlite"
    processes = [worker(SqliteCacheBackend, path, i * 20, (i + 1) * 20) for i in range(4)]
    assert [finish(process) for process in processes] == [20] * 4
    assert finish(worker(SqliteCacheBackend, path, 0, 80)) == 0


def test_open_sqlite_file_can_be_read_by_another_process(tmp_path: Path) -> None:
    path = tmp_path / "data.sqlite"
    first = SqliteCacheBackend(str(path))
    persistent_cache(backend=first, hours=1)(sample)(1)
    assert finish(worker(SqliteCacheBackend, path, 0, 2)) == 2
    first.connection.close()
    path.unlink()


# Lookups


def test_falsy_arguments_have_their_own_entries(backend: Backend) -> None:
    cached = persistent_cache(backend=backend, hours=1)(Counter().run)
    arguments: list[tuple[object, ...]] = [(), (None,), ("",), (0,), (False,), ((),), ([],)]
    expected = list(range(1, len(arguments) + 1))
    assert [cached(*args) for args in arguments] == expected
    assert [cached(*args) for args in arguments] == expected


@pytest.mark.parametrize("value", [None, "", 0, False, [], {}, "größe 日本語 🐍"], ids=repr)
def test_falsy_results_are_cached(backend: Backend, value: object) -> None:
    results = [value]
    cached = persistent_cache(backend=backend, hours=1)(results.pop)
    assert cached() == value
    assert cached() == value  # A second call to pop would fail.


def test_entries_expire(backend: Backend) -> None:
    counter = Counter()
    cached = persistent_cache(backend=backend, minutes=60)(counter.run)
    assert cached() == 1
    two_hours_ago = dt.datetime.now() - dt.timedelta(hours=2)  # noqa: DTZ005
    if isinstance(backend, SqliteCacheBackend):
        backend.cursor.execute(
            "UPDATE cache SET timestamp = ?", (two_hours_ago.strftime("%Y-%m-%d %H:%M:%S"),)
        )
        backend.connection.commit()
    else:
        entries = backend.data[get_function_identifier(counter.run)]
        for key, (_, value) in entries.items():
            entries[key] = (two_hours_ago.timestamp(), value)
    assert persistent_cache(backend=backend, hours=3)(counter.run)() == 1
    assert cached() == 2
    assert cached() == 2


def test_no_cache_call(backend: Backend) -> None:
    cached = persistent_cache(backend=backend, hours=1)(Counter().run)
    assert [cached(), cached.no_cache_call(), cached()] == [1, 2, 1]


# The decorator checks if NO_CACHE exists. The backend checks if it has a value.
@pytest.mark.parametrize(
    ("variable", "value", "from_decorator", "from_backend"),
    [
        ("NO_CACHE", "", 2, 1),
        ("NO_CACHE", "1", 2, 2),
        ("RE_CACHE", "", 1, 1),
        ("RE_CACHE", "1", 2, 2),
    ],
)
def test_environment_variables(  # noqa: PLR0913, PLR0917
    backend: Backend,
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    value: str,
    from_decorator: int,
    from_backend: int,
) -> None:
    def call_backend(func: Any) -> object:  # noqa: ANN401
        return backend.get_cache_or_call(
            func=func, args=("x",), kwargs={}, lifespan=dt.timedelta(1)
        )

    counter = Counter()
    cached = persistent_cache(backend=backend, hours=1)(counter.run)
    assert cached() == 1
    monkeypatch.setenv(variable, value)
    assert cached() == from_decorator
    monkeypatch.delenv(variable)

    counter.calls = 0
    assert call_backend(counter.run) == 1
    monkeypatch.setenv(variable, value)
    assert call_backend(counter.run) == from_backend


@pytest.mark.asyncio
async def test_async_variables(backend: Backend, monkeypatch: pytest.MonkeyPatch) -> None:
    async def call_backend() -> object:
        return await backend.get_cache_or_call_async(
            func=counter.run_async, args=(), kwargs={}, lifespan=dt.timedelta(1)
        )

    counter = Counter()
    assert [await call_backend(), await call_backend()] == [1, 1]
    monkeypatch.setenv("RE_CACHE", "1")
    assert await call_backend() == 2
    monkeypatch.setenv("NO_CACHE", "1")
    assert await call_backend() == 3


# Failures


class NoKey:
    """An argument that has no cache key in any backend."""

    def __repr__(self) -> str:
        raise ValueError

    def __reduce__(self) -> str:
        raise ValueError


def test_arguments_without_a_key_are_not_cached(
    backend: Backend, caplog: pytest.LogCaptureFixture
) -> None:
    cached = persistent_cache(backend=backend, hours=1)(Counter().run)
    argument = NoKey()
    assert [cached(argument), cached(argument)] == [1, 2]
    assert "Failed to hash cache key" in caplog.text


@pytest.mark.asyncio
async def test_async_arguments_without_a_key(backend: Backend) -> None:
    cached = persistent_cache(backend=backend, hours=1)(Counter().run_async)
    argument = NoKey()
    assert [await cached(argument), await cached(argument)] == [1, 2]


@pytest.mark.parametrize("backend_type", [JsonCacheBackend, PickleCacheBackend])
def test_damaged_file_is_ignored(backend_type: type[JsonCacheBackend], tmp_path: Path) -> None:
    path = tmp_path / "data"
    path.write_text("damaged", encoding="utf-8")
    assert backend_type(str(path)).data == {}


@pytest.mark.parametrize("backend_type", [JsonCacheBackend, PickleCacheBackend])
def test_result_that_cannot_be_stored_does_not_lose_the_others(
    backend_type: type[JsonCacheBackend], tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = str(tmp_path / "data")
    backend = backend_type(path)
    good = persistent_cache(backend=backend, hours=1)(sample)
    bad = persistent_cache(backend=backend, hours=1)(threading.Lock)
    assert good("before") == ["before"]
    assert bad() is bad()  # It's still cached until the program ends.
    assert good("after") == ["after"]
    backend.__save__()
    atexit.unregister(backend.__save__)  # A second save would repeat the warning.
    assert "Not saving a result of" in caplog.text

    saved = backend_type(path).data
    assert list(saved) == [get_function_identifier(sample)]
    assert [value for _, value in saved[get_function_identifier(sample)].values()] == [
        ["before"],
        ["after"],
    ]


def test_cache_clear_only_clears_its_function(backend: Backend) -> None:
    counter = Counter()
    cached = persistent_cache(backend=backend, hours=1)(counter.run)
    results = ["kept"]
    other = persistent_cache(backend=backend, hours=1)(results.pop)
    assert [cached(1), cached(2), other()] == [1, 2, "kept"]
    cached.cache_clear()
    assert [cached(1), cached(2), other()] == [3, 4, "kept"]


@pytest.mark.parametrize("backend_type", [JsonCacheBackend, PickleCacheBackend])
def test_cache_clear_is_saved(backend_type: type[JsonCacheBackend], tmp_path: Path) -> None:
    path = str(tmp_path / "data")
    first = backend_type(path)
    persistent_cache(backend=first, hours=1)(sample)(1)
    first.__save__()
    second = backend_type(path)
    persistent_cache(backend=second, hours=1)(sample).cache_clear()
    second.__save__()
    assert backend_type(path).data == {}


def test_sqlite_returns_a_result_that_it_cannot_store(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    backend = SqliteCacheBackend(str(tmp_path / "data"))
    cached = persistent_cache(backend=backend, hours=1)(threading.Lock)
    assert cached() is not cached()
    assert "Failed to encode cache data" in caplog.text
    backend.connection.close()


@pytest.mark.asyncio
async def test_sqlite_replaces_a_damaged_result(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    backend = SqliteCacheBackend(str(tmp_path / "data"))
    counter = Counter()
    cached = persistent_cache(backend=backend, hours=1)(counter.run)
    cached_async = persistent_cache(backend=backend, hours=1)(counter.run_async)
    assert [cached(), await cached_async()] == [1, 2]
    backend.cursor.execute("UPDATE cache SET result = ?", (b"damaged",))
    backend.connection.commit()
    assert [cached(), await cached_async()] == [3, 4]
    assert [cached(), await cached_async()] == [3, 4]
    assert "Failed to decode cache data" in caplog.text
    backend.connection.close()


# Other decorators


def test_custom_backend() -> None:
    class Custom(CacheBackend):
        def get_cache_or_call(self, **kwargs: Any) -> Any:  # noqa: ANN401
            return kwargs["args"]

        async def get_cache_or_call_async(self, **kwargs: Any) -> Any:  # noqa: ANN401
            return kwargs["args"]

        def del_func_cache(self, *, func: object) -> None:
            cleared.append(func)

    cleared: list[object] = []
    cached = persistent_cache(backend=Custom(), hours=1)(sample)
    assert cached(1, 2) == (1, 2)
    cached.cache_clear()
    assert cleared == [sample]


def test_factory_durations(backend: Backend) -> None:
    factory = decorators.cache_decorator_factory(backend=backend, hours=3)
    assert factory()(sample).__duration__ == dt.timedelta(hours=3)
    assert factory(days=2)(sample).__duration__ == dt.timedelta(days=2)
    assert persistent_cache(backend=backend)(sample).__duration__ == dt.timedelta(days=1)


def test_lru_cache() -> None:
    cached = lru_cache(maxsize=2)(Counter().run)
    assert [cached(), cached(), cached.no_cache_call()] == [1, 1, 2]
    assert cached.cache_info().hits == 1
    cached.cache_clear()
    assert cached() == 3


def test_suite_does_not_use_the_real_folder(tmp_path: Path) -> None:
    assert os.fspath(decorators.DEFAULT_CACHE_LOCATION).startswith(os.fspath(tmp_path))
