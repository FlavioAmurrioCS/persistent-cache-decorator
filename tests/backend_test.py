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
        "data.v2.pickle": decorators.CACHE_BACKEND_PICKLE,
        "data.sqlite": decorators.CACHE_BACKEND_SQLITE,
    }
    for name, default in backends.items():
        assert isinstance(default, (JsonCacheBackend, SqliteCacheBackend))
        assert default.file_path == f"{folder}/{name}"
    assert isinstance(decorators.CACHE_BACKEND_PICKLE, PickleCacheBackend)
    assert decorators.CACHE_BACKEND_PICKLE.legacy_file_path == f"{folder}/data.pickle"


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


def test_json_result_that_cannot_be_stored_does_not_lose_the_others(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = str(tmp_path / "data")
    backend = JsonCacheBackend(path)
    good = persistent_cache(backend=backend, hours=1)(sample)
    bad = persistent_cache(backend=backend, hours=1)(threading.Lock)
    assert good("before") == ["before"]
    assert bad() is bad()  # It's still cached until the program ends.
    assert good("after") == ["after"]
    backend.__save__()
    atexit.unregister(backend.__save__)  # A second save would repeat the warning.
    assert "Not saving a result of" in caplog.text

    saved = JsonCacheBackend(path).data
    assert list(saved) == [get_function_identifier(sample)]
    assert [value for _, value in saved[get_function_identifier(sample)].values()] == [
        ["before"],
        ["after"],
    ]


def test_pickle_result_that_cannot_be_stored_does_not_lose_the_others(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = str(tmp_path / "data")
    backend = PickleCacheBackend(path)
    good = persistent_cache(backend=backend, hours=1)(sample)
    bad = persistent_cache(backend=backend, hours=1)(threading.Lock)
    assert good("before") == ["before"]
    assert bad() is not bad()
    assert good("after") == ["after"]
    backend.__save__()
    atexit.unregister(backend.__save__)
    assert "Failed to encode cache data" in caplog.text

    reloaded = PickleCacheBackend(path)
    assert list(reloaded.data) == [get_function_identifier(sample)]
    assert [
        reloaded.decode(data=value)
        for _, value in reloaded.data[get_function_identifier(sample)].values()
    ] == [["before"], ["after"]]


def test_pickle_unpicklable_entry_from_other_script_is_preserved(
    home_env: dict[str, str], tmp_path: Path
) -> None:
    one = tmp_path / "one.py"
    one.write_text(
        """
import persistent_cache.decorators as d

class Mine:
    def __init__(self, tag: str) -> None:
        self.tag = tag

calls = 0

@d.persistent_cache(backend=d.CACHE_BACKEND_PICKLE, days=1)
def f() -> Mine:
    global calls
    calls += 1
    return Mine("from-one")

result = f()
print(f"{calls}:{type(result).__name__}:{result.tag}:{len(d.CACHE_BACKEND_PICKLE.data)}")
""",
        encoding="utf-8",
    )
    two = tmp_path / "two.py"
    two.write_text(
        """
import persistent_cache.decorators as d

calls = 0

@d.persistent_cache(backend=d.CACHE_BACKEND_PICKLE, days=1)
def g() -> str:
    global calls
    calls += 1
    return "from-two"

before = len(d.CACHE_BACKEND_PICKLE.data)
result = g()
after = len(d.CACHE_BACKEND_PICKLE.data)
print(f"{before}:{calls}:{result}:{after}")
""",
        encoding="utf-8",
    )

    def run_script(script: Path) -> str:
        proc = subprocess.run(  # noqa: S603
            [sys.executable, str(script)],
            check=False,
            capture_output=True,
            encoding="utf-8",
            env=home_env,
        )
        assert proc.returncode == 0, proc.stderr
        return proc.stdout.strip()

    assert run_script(one) == "1:Mine:from-one:1"
    assert run_script(two) == "1:1:from-two:2"
    assert run_script(one) == "0:Mine:from-one:2"
    assert run_script(two) == "2:0:from-two:2"


@pytest.mark.asyncio
async def test_pickle_unpicklable_entry_same_key_is_cache_miss(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = str(tmp_path / "data.v2.pickle")
    backend = PickleCacheBackend(path)
    counter = Counter()
    cached = persistent_cache(backend=backend, hours=1)(counter.run)
    cached_async = persistent_cache(backend=backend, hours=1)(counter.run_async)
    other = persistent_cache(backend=backend, hours=1)(sample)

    assert [cached(), await cached_async(), other("keep")] == [1, 2, ["keep"]]

    # Simulate entries pickled from a missing class / module.
    missing_class_payload = (
        b"\x80\x04\x95\x23\x00\x00\x00\x00\x00\x00\x00"
        b"\x8c\x13nonexistent_mod_xyz\x94\x8c\x04Mine\x94\x93\x94)\x81\x94."
    )
    for func in (counter.run, counter.run_async):
        func_id, args_key = backend.hash_key(func=func, args=(), kwargs={})
        ts, _ = backend.data[func_id][args_key]
        backend.data[func_id][args_key] = (ts, missing_class_payload)
    backend.__save__()
    atexit.unregister(backend.__save__)

    reloaded = PickleCacheBackend(path)
    cached_reloaded = persistent_cache(backend=reloaded, hours=1)(counter.run)
    cached_async_reloaded = persistent_cache(backend=reloaded, hours=1)(counter.run_async)
    other_reloaded = persistent_cache(backend=reloaded, hours=1)(sample)

    assert [cached_reloaded(), await cached_async_reloaded()] == [3, 4]
    assert [cached_reloaded(), await cached_async_reloaded()] == [3, 4]
    assert other_reloaded("keep") == ["keep"]
    assert "Failed to decode cache data" in caplog.text
    assert "No module named 'nonexistent_mod_xyz'" in caplog.text


def test_pickle_roundtrips_raw_bytes_and_special_values(tmp_path: Path) -> None:
    path = str(tmp_path / "data.v2.pickle")
    values: list[object] = [
        b"hello",
        b"",
        pickle.dumps("nested-pickle-bytes"),
        None,
        {"a": [1, 2]},
        (1, "x"),
    ]
    calls = 0

    def get_value(index: int) -> object:
        nonlocal calls
        calls += 1
        return values[index]

    first = PickleCacheBackend(path)
    cached_first = persistent_cache(backend=first, hours=1)(get_value)
    assert [cached_first(i) for i in range(len(values))] == values
    assert calls == len(values)
    first.__save__()
    atexit.unregister(first.__save__)

    second = PickleCacheBackend(path)
    cached_second = persistent_cache(backend=second, hours=1)(get_value)
    assert [cached_second(i) for i in range(len(values))] == values
    assert calls == len(values)


def test_pickle_migrates_legacy_v1_file_in_place(tmp_path: Path) -> None:
    path = tmp_path / "custom.pickle"
    raw_bytes_value = b"raw-bytes"
    nested_pickle_bytes = pickle.dumps("nested")

    def get_val(name: str) -> object:
        return {"raw": raw_bytes_value, "nested": nested_pickle_bytes, "other": [1, 2]}[name]

    helper = PickleCacheBackend(str(path))
    now = dt.datetime.now().timestamp()  # noqa: DTZ005
    v1_payload: dict[str, dict[str, tuple[float, object]]] = {}
    for key_name, val in (
        ("raw", raw_bytes_value),
        ("nested", nested_pickle_bytes),
        ("other", [1, 2]),
    ):
        func_id, args_key = helper.hash_key(func=get_val, args=(key_name,), kwargs={})
        v1_payload.setdefault(func_id, {})[args_key] = (now, val)
    path.write_bytes(pickle.dumps(v1_payload))

    calls = 0

    def get_val_counting(name: str) -> object:
        nonlocal calls
        calls += 1
        return name

    get_val_counting.__qualname__ = get_val.__qualname__

    migrated = PickleCacheBackend(str(path))
    cached = persistent_cache(backend=migrated, hours=1)(get_val_counting)
    assert cached("raw") == raw_bytes_value
    assert cached("nested") == nested_pickle_bytes
    assert cached("other") == [1, 2]
    assert calls == 0

    migrated.__save__()
    atexit.unregister(migrated.__save__)
    on_disk: object = pickle.loads(path.read_bytes())  # noqa: S301
    assert isinstance(on_disk, tuple)
    assert on_disk[:2] == ("persistent_cache.pickle", 2)


def test_pickle_migrates_default_legacy_file_without_modifying_v1(tmp_path: Path) -> None:
    legacy_path = tmp_path / "data.pickle"
    v2_path = tmp_path / "data.v2.pickle"

    helper = PickleCacheBackend(str(v2_path), legacy_filename=str(legacy_path))
    func_id, args_key = helper.hash_key(func=sample, args=("from-v1",), kwargs={})
    now = dt.datetime.now().timestamp()  # noqa: DTZ005
    legacy_bytes = pickle.dumps({func_id: {args_key: (now, ["from-v1"])}})
    legacy_path.write_bytes(legacy_bytes)

    backend = PickleCacheBackend(str(v2_path), legacy_filename=str(legacy_path))
    cached = persistent_cache(backend=backend, hours=1)(sample)
    assert cached("from-v1") == ["from-v1"]
    backend.__save__()
    atexit.unregister(backend.__save__)

    assert v2_path.exists()
    assert legacy_path.read_bytes() == legacy_bytes

    # Clearing v2 and saving must not re-import legacy data.pickle on the next run.
    cleared = PickleCacheBackend(str(v2_path), legacy_filename=str(legacy_path))
    persistent_cache(backend=cleared, hours=1)(sample).cache_clear()
    cleared.__save__()
    atexit.unregister(cleared.__save__)

    after_clear = PickleCacheBackend(str(v2_path), legacy_filename=str(legacy_path))
    assert after_clear.data == {}


def test_pickle_expired_unpicklable_entry_recomputes_without_decoding(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = str(tmp_path / "data.v2.pickle")
    backend = PickleCacheBackend(path)
    counter = Counter()
    other = persistent_cache(backend=backend, minutes=60)(sample)
    assert other("stay") == ["stay"]

    func_id, args_key = backend.hash_key(func=counter.run, args=(), kwargs={})
    two_hours_ago = (dt.datetime.now() - dt.timedelta(hours=2)).timestamp()  # noqa: DTZ005
    backend.data.setdefault(func_id, {})[args_key] = (two_hours_ago, b"not-valid-pickle")
    backend.__save__()
    atexit.unregister(backend.__save__)

    reloaded = PickleCacheBackend(path)
    assert persistent_cache(backend=reloaded, minutes=60)(counter.run)() == 1
    assert persistent_cache(backend=reloaded, minutes=60)(sample)("stay") == ["stay"]
    assert "Failed to decode cache data" not in caplog.text


def test_pickle_corrupted_or_unknown_version_file_is_ignored(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = tmp_path / "data.v2.pickle"

    # Unsupported future format version.
    path.write_bytes(pickle.dumps(("persistent_cache.pickle", 99, {})))
    assert PickleCacheBackend(str(path)).data == {}
    assert "Ignoring unsupported pickle cache format version" in caplog.text

    # Unexpected top-level type (not dict or v2 envelope).
    path.write_bytes(pickle.dumps([1, 2, 3]))
    assert PickleCacheBackend(str(path)).data == {}

    # Truncated pickle.
    path.write_bytes(b"\x80\x04\x95")
    assert PickleCacheBackend(str(path)).data == {}


def test_pickle_non_bytes_entry_and_unpicklable_manual_data(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    path = str(tmp_path / "data.v2.pickle")
    backend = PickleCacheBackend(path)
    counter = Counter()
    cached = persistent_cache(backend=backend, hours=1)(counter.run)
    assert cached() == 1

    # Non-bytes payload in memory is treated as a decode error / cache miss.
    func_id, args_key = backend.hash_key(func=counter.run, args=(), kwargs={})
    ts, _ = backend.data[func_id][args_key]
    backend.data[func_id][args_key] = (ts, "not-bytes")
    assert cached() == 2
    assert "Failed to decode cache data" in caplog.text

    # Manually injected unpicklable entry in data does not prevent saving other entries.
    backend.data.setdefault("manual.bad", {})["k"] = (ts, threading.Lock())
    backend.__save__()
    atexit.unregister(backend.__save__)
    assert "Not saving a result of manual.bad" in caplog.text
    assert list(PickleCacheBackend(path).data) == [func_id]


def test_pickle_failed_load_preserves_files_on_save(tmp_path: Path) -> None:
    # 1. Unreadable legacy v1 file: read-only inspect + save must NOT create data.v2.pickle.
    legacy_path = tmp_path / "data.pickle"
    v2_path = tmp_path / "data.v2.pickle"
    unreadable_v1 = (
        b"\x80\x04\x95\x23\x00\x00\x00\x00\x00\x00\x00"
        b"\x8c\x13nonexistent_mod_xyz\x94\x8c\x04Mine\x94\x93\x94)\x81\x94."
    )
    legacy_path.write_bytes(unreadable_v1)

    legacy_backend = PickleCacheBackend(str(v2_path), legacy_filename=str(legacy_path))
    assert len(legacy_backend.data) == 0
    legacy_backend.__save__()
    atexit.unregister(legacy_backend.__save__)
    assert not v2_path.exists()
    assert legacy_path.read_bytes() == unreadable_v1

    # 2. Unreadable custom path: read-only inspect + save must NOT overwrite original bytes.
    custom_path = tmp_path / "custom.pickle"
    custom_path.write_bytes(unreadable_v1)
    custom_backend = PickleCacheBackend(str(custom_path))
    assert len(custom_backend.data) == 0
    custom_backend.__save__()
    atexit.unregister(custom_backend.__save__)
    assert custom_path.read_bytes() == unreadable_v1

    # 3. Unknown future format version (v99): read-only inspect + save must NOT overwrite.
    future_path = tmp_path / "future.pickle"
    future_bytes = pickle.dumps(("persistent_cache.pickle", 99, {"f": {}}))
    future_path.write_bytes(future_bytes)
    future_backend = PickleCacheBackend(str(future_path))
    assert len(future_backend.data) == 0
    future_backend.__save__()
    atexit.unregister(future_backend.__save__)
    assert future_path.read_bytes() == future_bytes

    # 4. Explicit write clears the preservation guard and saves normally.
    assert persistent_cache(backend=future_backend, hours=1)(sample)("fresh") == ["fresh"]
    future_backend.__save__()
    assert list(PickleCacheBackend(str(future_path)).data) == [get_function_identifier(sample)]


def test_pickle_manual_custom_class_in_data_does_not_break_other_script(
    home_env: dict[str, str], tmp_path: Path
) -> None:
    cache_path = tmp_path / "shared.v2.pickle"
    one = tmp_path / "one_manual.py"
    one.write_text(
        f"""
import time
from persistent_cache.backend.pickle import PickleCacheBackend
from persistent_cache.decorators import persistent_cache

class ScriptOnly:
    pass

backend = PickleCacheBackend({str(cache_path)!r})

@persistent_cache(backend=backend, days=1)
def keep() -> str:
    return "kept"

assert keep() == "kept"
backend.data.setdefault("manual.custom", {{}})["k"] = (time.time(), ScriptOnly())
backend.__save__()
""",
        encoding="utf-8",
    )
    two = tmp_path / "two_manual.py"
    two.write_text(
        f"""
from persistent_cache.backend.pickle import PickleCacheBackend

backend = PickleCacheBackend({str(cache_path)!r})
print(len(backend.data))
""",
        encoding="utf-8",
    )

    for script, expected in ((one, ""), (two, "2")):
        proc = subprocess.run(  # noqa: S603
            [sys.executable, str(script)],
            check=False,
            capture_output=True,
            encoding="utf-8",
            env=home_env,
        )
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == expected


@pytest.mark.asyncio
async def test_pickle_malformed_v2_and_v1_entries_are_skipped_individually(
    tmp_path: Path,
) -> None:
    now = dt.datetime.now().timestamp()  # noqa: DTZ005
    counter = Counter()
    helper = PickleCacheBackend(str(tmp_path / "unused"))
    sync_id, sync_key = helper.hash_key(func=counter.run, args=(), kwargs={})
    async_id, async_key = helper.hash_key(func=counter.run_async, args=(), kwargs={})
    good_id, good_key = helper.hash_key(func=sample, args=("ok",), kwargs={})

    # Malformed v2 entries (bad bucket, 1-tuple, NaN timestamp, non-bytes payload) alongside valid.
    v2_path = tmp_path / "malformed.v2.pickle"
    v2_entries: dict[object, object] = {
        good_id: {good_key: (now, pickle.dumps(["ok"]))},
        "bad.bucket": "not-a-dict",
        sync_id: {sync_key: (now,)},
        async_id: {async_key: (float("nan"), pickle.dumps(99))},
        "bad.payload": {"k": (now, "not-bytes")},
    }
    v2_path.write_bytes(pickle.dumps(("persistent_cache.pickle", 2, v2_entries)))

    v2_backend = PickleCacheBackend(str(v2_path))
    assert persistent_cache(backend=v2_backend, hours=1)(sample)("ok") == ["ok"]
    assert persistent_cache(backend=v2_backend, hours=1)(counter.run)() == 1
    assert await persistent_cache(backend=v2_backend, hours=1)(counter.run_async)() == 2
    atexit.unregister(v2_backend.__save__)

    # Legacy v1 file with huge int timestamp (10**400) and NaN alongside a valid sibling.
    v1_path = tmp_path / "malformed.v1.pickle"
    v1_entries: dict[object, object] = {
        good_id: {
            good_key: (now, ["ok"]),
            "huge_ts": (10**400, "skipped"),
            "nan_ts": (float("nan"), "skipped"),
        },
        "bad.bucket": 123,
    }
    v1_path.write_bytes(pickle.dumps(v1_entries))

    v1_backend = PickleCacheBackend(str(v1_path))
    assert list(v1_backend.data) == [good_id]
    assert list(v1_backend.data[good_id]) == [good_key]
    assert persistent_cache(backend=v1_backend, hours=1)(sample)("ok") == ["ok"]
    atexit.unregister(v1_backend.__save__)


def test_pickle_save_before_lazy_load_preserves_unreadable_and_future_files(
    tmp_path: Path,
) -> None:
    unreadable = (
        b"\x80\x04\x95\x23\x00\x00\x00\x00\x00\x00\x00"
        b"\x8c\x13nonexistent_mod_xyz\x94\x8c\x04Mine\x94\x93\x94)\x81\x94."
    )

    # (a) Unreadable custom file: __save__() before .data must NOT overwrite.
    custom_path = tmp_path / "custom.pickle"
    custom_path.write_bytes(unreadable)
    custom_backend = PickleCacheBackend(str(custom_path))
    custom_backend.__save__()
    atexit.unregister(custom_backend.__save__)
    assert custom_path.read_bytes() == unreadable

    # (b) Unknown v3 future file: __save__() before .data must NOT overwrite.
    future_path = tmp_path / "future.pickle"
    future_bytes = pickle.dumps(("persistent_cache.pickle", 3, {"f": {}}))
    future_path.write_bytes(future_bytes)
    future_backend = PickleCacheBackend(str(future_path))
    future_backend.__save__()
    atexit.unregister(future_backend.__save__)
    assert future_path.read_bytes() == future_bytes

    # (c) Legacy v1 file with missing class: __save__() before .data must NOT create empty v2.
    legacy_path = tmp_path / "data.pickle"
    v2_path = tmp_path / "data.v2.pickle"
    legacy_path.write_bytes(unreadable)
    legacy_backend = PickleCacheBackend(str(v2_path), legacy_filename=str(legacy_path))
    legacy_backend.__save__()
    atexit.unregister(legacy_backend.__save__)
    assert not v2_path.exists()
    assert legacy_path.read_bytes() == unreadable


def test_pickle_v1_all_entries_failed_migration_preserves_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    legacy_path = tmp_path / "data.pickle"
    v2_path = tmp_path / "data.v2.pickle"
    now = dt.datetime.now().timestamp()  # noqa: DTZ005
    legacy_bytes = pickle.dumps({"some.func": {"k": (now, "unmigratable")}})
    legacy_path.write_bytes(legacy_bytes)

    def fail_dumps(_obj: object) -> bytes:
        msg = "cannot re-encode"
        raise pickle.PicklingError(msg)

    monkeypatch.setattr(pickle, "dumps", fail_dumps)
    backend = PickleCacheBackend(str(v2_path), legacy_filename=str(legacy_path))
    assert len(backend.data) == 0
    backend.__save__()
    atexit.unregister(backend.__save__)
    assert not v2_path.exists()
    assert legacy_path.read_bytes() == legacy_bytes


@pytest.mark.asyncio
async def test_pickle_overflow_timestamps_are_rejected_on_load_and_migration(
    tmp_path: Path,
) -> None:
    counter = Counter()
    helper = PickleCacheBackend(str(tmp_path / "unused"))
    sync_id, sync_key = helper.hash_key(func=counter.run, args=(), kwargs={})
    async_id, async_key = helper.hash_key(func=counter.run_async, args=(), kwargs={})

    # v2 file with 1e100 timestamps that pass math.isfinite but overflow datetime.fromtimestamp.
    v2_path = tmp_path / "overflow.v2.pickle"
    v2_entries: dict[object, object] = {
        sync_id: {sync_key: (1e100, pickle.dumps(99))},
        async_id: {async_key: (1e100, pickle.dumps(100))},
    }
    v2_path.write_bytes(pickle.dumps(("persistent_cache.pickle", 2, v2_entries)))

    v2_backend = PickleCacheBackend(str(v2_path))
    assert v2_backend.data == {}
    assert persistent_cache(backend=v2_backend, hours=1)(counter.run)() == 1
    assert await persistent_cache(backend=v2_backend, hours=1)(counter.run_async)() == 2
    atexit.unregister(v2_backend.__save__)

    # Legacy v1 file with 1e100 timestamp alongside a valid sibling.
    v1_path = tmp_path / "overflow.v1.pickle"
    now = dt.datetime.now().timestamp()  # noqa: DTZ005
    good_id, good_key = helper.hash_key(func=sample, args=("ok",), kwargs={})
    v1_path.write_bytes(
        pickle.dumps(
            {
                sync_id: {sync_key: (1e100, 99)},
                good_id: {good_key: (now, ["ok"])},
            }
        )
    )

    v1_backend = PickleCacheBackend(str(v1_path))
    assert list(v1_backend.data) == [good_id]
    assert persistent_cache(backend=v1_backend, hours=1)(sample)("ok") == ["ok"]
    assert persistent_cache(backend=v1_backend, hours=1)(counter.run)() == 3
    atexit.unregister(v1_backend.__save__)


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
