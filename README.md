# persistent-cache-decorator

[![Tests](https://github.com/FlavioAmurrioCS/persistent-cache-decorator/actions/workflows/main.yaml/badge.svg?branch=main)](https://github.com/FlavioAmurrioCS/persistent-cache-decorator/actions/workflows/main.yaml?query=branch%3Amain)
[![PyPI - Version](https://img.shields.io/pypi/v/persistent-cache-decorator.svg)](https://pypi.org/project/persistent-cache-decorator)
[![PyPI - Python Version](https://img.shields.io/pypi/pyversions/persistent-cache-decorator.svg)](https://pypi.org/project/persistent-cache-decorator)

A decorator that caches the results of a function on disk, in a JSON, pickle, or
SQLite file. The cache stays between runs of your program. It works with
functions, `async` functions, and methods.

## Table of contents

- [Installation](#installation)
- [Usage](#usage)
- [Cached property](#cached-property)
- [Creating a custom cache backend](#creating-a-custom-cache-backend)
- [License](#license)

## Installation

```sh
pip install persistent-cache-decorator
```

It needs Python 3.11 or newer. Version 0.1.11 is the last one that runs on
Python 3.10.

## Usage

```python
from __future__ import annotations

import time

from persistent_cache.decorators import persistent_cache


@persistent_cache(minutes=4)
def long_func(n: int) -> str:
    """Long Func Documentation."""
    # Long function
    time.sleep(n)
    return f"{n}"


# Call function (takes 5 seconds)
long_func(5)
"5"
# Call function again (takes 0 seconds)
long_func(5)
"5"

# Bypass caching (takes 5 seconds)
long_func.no_cache_call(5)
"5"

# Call function again (takes 0 seconds)
long_func(5)
"5"
# Clear cache for this function
long_func.cache_clear()

# Call function (takes 5 seconds)
long_func(5)
```

## Cached property

```python
from typing import NamedTuple

from persistent_cache.decorators import json_cache
from persistent_cache.decorators import json_cached_property


# To cache instance methods, you can use the json_cache decorator like this.
# Reference: https://www.youtube.com/watch?v=sVjtp6tGo0g
class Pet:
    def __init__(self, name: str, age: int) -> None:
        self.name = name
        self.age = age
        # Creating the cached function this way lets you clear the cache
        # through the instance. It also uses only the arguments as the key.
        self.online_information = json_cache(days=2)(self._online_information)

    def _online_information(self, source: str) -> int:
        # Something that takes a long time
        return len(source)


pet = Pet("Rex", 5)
pet.online_information(source="https://api.github.com/users/rex")
pet.online_information.cache_clear()


# Or use the json_cached_property decorator to cache the result of a method.
# It uses Python's descriptors: https://www.youtube.com/watch?v=vBys0SwYvCQ
class Person(NamedTuple):
    name: str
    age: int

    # The decorator works with named tuples as well as with classes
    @json_cached_property(days=2)
    def online_information(self, source: str) -> int:
        # Something that takes a long time
        return len(source)


person = Person("John", 30)

# This call uses the class instance and the arguments as the key
person.online_information(source="https://api.github.com/users/john")

# To clear the cache, use the method from the class directly
Person.online_information.cache_clear()
```

## Creating a custom cache backend

```python
from __future__ import annotations

from typing import TYPE_CHECKING
from typing import Any

from persistent_cache.backend import CacheBackend
from persistent_cache.decorators import cache_decorator_factory

if TYPE_CHECKING:
    import datetime as dt
    from collections.abc import Awaitable
    from collections.abc import Callable


# Define a custom cache backend
class RedisCacheBackend(CacheBackend):
    def get_cache_or_call(
        self,
        *,
        func: Callable[..., Any],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        lifespan: dt.timedelta,
    ) -> Any: ...

    async def get_cache_or_call_async(
        self,
        *,
        func: Callable[..., Awaitable[Any]],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        lifespan: dt.timedelta,
    ) -> Any: ...

    def del_func_cache(self, *, func: Callable[..., Any]) -> None: ...


# Singleton instance
REDIS_CACHE_BACKEND = RedisCacheBackend()

# A quick way to define a decorator. Use it if you want
# several decorators with different cache durations.
redis_cache = cache_decorator_factory(backend=REDIS_CACHE_BACKEND)


@redis_cache(days=1)
def foo(time: float) -> float:
    from time import sleep

    sleep(time)
    return time
```

## License

`persistent-cache-decorator` uses the
[MIT](https://spdx.org/licenses/MIT.html) license.
