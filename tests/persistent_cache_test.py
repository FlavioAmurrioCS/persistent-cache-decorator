from __future__ import annotations

import asyncio
import os
from time import perf_counter
from time import sleep
from typing import TYPE_CHECKING
from typing import NamedTuple
from unittest.mock import patch

import pytest

from persistent_cache.backend.json import JsonCacheBackend
from persistent_cache.backend.pickle import PickleCacheBackend
from persistent_cache.backend.sqlite import SqliteCacheBackend
from persistent_cache.decorators import persistent_cache
from persistent_cache.decorators import persistent_cached_property

if TYPE_CHECKING:
    from pathlib import Path

Backend = SqliteCacheBackend | PickleCacheBackend | JsonCacheBackend


def assert_file(backend: Backend) -> None:
    assert os.path.exists(backend.__save__())


class Person(NamedTuple):
    name: str
    b: int


def _foo(*, time: float) -> Person:
    sleep(time)
    return Person("John", int(time))


async def _foo_async(*, time: float) -> Person:
    await asyncio.sleep(time)
    return Person("John", int(time))


class Temp:
    def foo(self, *, time: float) -> Person:
        return _foo(time=time)


@pytest.mark.parametrize(
    "cache_backend", [(SqliteCacheBackend), (PickleCacheBackend), (JsonCacheBackend)]
)
def test_persistent_cache(cache_backend: type[Backend], tmp_path: Path) -> None:
    backend = cache_backend(str(tmp_path / "cache"))
    foo = persistent_cache(backend=backend, seconds=4)(_foo)

    sleep_time = 0.2
    loop = 4

    start = perf_counter()
    for _ in range(loop):
        result = foo(time=sleep_time)

    assert perf_counter() - start < sleep_time * loop
    assert_file(backend)
    if isinstance(backend, (JsonCacheBackend, PickleCacheBackend)):
        del backend.data
    if not isinstance(backend, JsonCacheBackend):
        result = foo(time=sleep_time)
        assert result == Person("John", int(sleep_time))
    foo.cache_clear()
    assert_file(backend)


@pytest.mark.parametrize(
    "cache_backend", [(SqliteCacheBackend), (PickleCacheBackend), (JsonCacheBackend)]
)
def test_persistent_cache_methods(cache_backend: type[Backend], tmp_path: Path) -> None:
    backend = cache_backend(str(tmp_path / "cache"))
    temp = Temp()
    temp.foo = persistent_cache(backend=backend, seconds=4)(temp.foo)  # pyrefly: ignore[method-assign]

    sleep_time = 0.2
    loop = 4

    start = perf_counter()
    for _ in range(loop):
        result = temp.foo(time=sleep_time)

    assert perf_counter() - start < sleep_time * loop
    assert_file(backend)
    if isinstance(backend, (JsonCacheBackend, PickleCacheBackend)):
        del backend.data
    if not isinstance(backend, JsonCacheBackend):
        result = temp.foo(time=sleep_time)
        assert result == Person("John", int(sleep_time))
    temp.foo.cache_clear()  # ty: ignore[missing-attribute]
    assert_file(backend)


@pytest.mark.parametrize(
    "cache_backend",
    [
        (SqliteCacheBackend),
        (PickleCacheBackend),
        (JsonCacheBackend),
    ],
)
def test_persistent_cache_methods2(cache_backend: type[Backend], tmp_path: Path) -> None:
    backend = cache_backend(str(tmp_path / "cache"))
    with patch.object(
        Temp, "foo", persistent_cached_property(backend=backend, seconds=4)(Temp.foo)
    ):
        temp = Temp()

        sleep_time = 0.2
        loop = 4

        start = perf_counter()
        for _ in range(loop):
            result = temp.foo(time=sleep_time)

        assert perf_counter() - start < sleep_time * loop
        assert_file(backend)
        if isinstance(backend, (JsonCacheBackend, PickleCacheBackend)):
            del backend.data
        if not isinstance(backend, JsonCacheBackend):
            result = temp.foo(time=sleep_time)
            assert result == Person("John", int(sleep_time))
        Temp.foo.cache_clear()  # ty: ignore[missing-attribute]  # pyrefly: ignore[missing-attribute]
        assert_file(backend)


pytest_plugins = ("pytest_asyncio",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "cache_backend", [(SqliteCacheBackend), (PickleCacheBackend), (JsonCacheBackend)]
)
async def test_persistent_cache_async(cache_backend: type[Backend], tmp_path: Path) -> None:
    backend = cache_backend(str(tmp_path / "cache"))
    foo = persistent_cache(backend=backend, seconds=4)(_foo_async)

    sleep_time = 0.2
    loop = 4

    start = perf_counter()
    for _ in range(loop):
        result = await foo(time=sleep_time)

    assert perf_counter() - start < sleep_time * loop
    assert_file(backend)
    if isinstance(backend, (JsonCacheBackend, PickleCacheBackend)):
        del backend.data
    if not isinstance(backend, JsonCacheBackend):
        result = await foo(time=sleep_time)
        assert result == Person("John", int(sleep_time))
    foo.cache_clear()
    assert_file(backend)
