from __future__ import annotations

import atexit
import datetime as dt
import functools
import json
import logging
from contextlib import suppress
from typing import TYPE_CHECKING
from typing import Any
from typing import TypeVar

from persistent_cache.backend import AbstractCacheBackend
from persistent_cache.backend import get_function_identifier

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

_SERIALIZED_T = TypeVar("_SERIALIZED_T", str, bytes)


class JsonCacheBackend(AbstractCacheBackend[str, Any]):
    """
    A cache backend that stores cached results in a JSON file.

    This backend uses a dictionary to store the cached results, where the keys are function names
    and the values are dictionaries that map argument keys to tuples of timestamp and result.

    Args:
    ----
        filename (str): The path to the JSON file used for storing the cached results.

    Attributes:
    ----------
        _data (dict[str, dict[str, tuple[float, Any]]]): The dictionary that stores the cached results.
        file_path (str): The path to the JSON file used for storing the cached results.

    """  # noqa: E501

    _data: dict[str, dict[str, tuple[float, Any]]]
    file_path: str

    def __init__(self, filename: str) -> None:
        self._data = {}
        self.file_path = filename

    @functools.cached_property
    def data(self) -> dict[str, dict[str, tuple[float, Any]]]:
        """
        Property that lazily loads the cached results from the JSON file.

        Returns
        -------
            dict[str, dict[str, tuple[float, Any]]]: The dictionary that stores the cached results.

        """
        with suppress(Exception), open(self.file_path) as f:
            self._data = json.load(f)
        atexit.register(self.__save__)
        return self._data

    def __save__(self) -> str:
        """
        Saves the cached results to the JSON file.

        Returns
        -------
            str: The path to the JSON file.

        """
        serialized = self._serialize(json.dumps)
        with open(self.file_path, "w") as f:
            f.write(serialized)
        return self.file_path

    def _serialize(self, dumps: Callable[[object], _SERIALIZED_T]) -> _SERIALIZED_T:
        """
        Serializes the cached results, without those that can't be serialized.

        This happens before the file is opened, because opening it for writing empties it.
        """
        try:
            return dumps(self.data)
        except Exception as e:  # noqa: BLE001
            logger.debug("Looking for the results that can't be saved: %s", e)
        storable: dict[str, dict[str, tuple[float, Any]]] = {}
        for funcname, entries in self.data.items():
            for args_key, entry in entries.items():
                try:
                    dumps(entry)
                except Exception as e:  # noqa: BLE001
                    logger.warning("Not saving a result of %s: %s", funcname, e)
                else:
                    storable.setdefault(funcname, {})[args_key] = entry
        return dumps(storable)

    def hash_key(
        self, *, func: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]
    ) -> tuple[str, str]:
        return get_function_identifier(func), f"args: {args}, kwargs: {kwargs}"

    def encode(self, *, data: Any) -> Any:  # noqa: ANN401
        return data

    def decode(self, *, data: Any) -> Any:  # noqa: ANN401
        return data

    def get(self, *, key: tuple[str, str]) -> tuple[dt.datetime, Any] | None:
        funcname, args_key = key
        result_pair = self.data.get(funcname, {}).get(args_key, None)
        if result_pair is None:
            return None
        date, data = result_pair
        return dt.datetime.fromtimestamp(date), data  # noqa: DTZ006

    def delete(self, *, key: tuple[str, str]) -> None:
        funcname, args_key = key
        with suppress(KeyError):
            del self.data[funcname][args_key]

    def put(self, *, key: tuple[str, str], data: Any) -> None:  # noqa: ANN401
        funcname, args_key = key
        self.data.setdefault(funcname, {})[args_key] = (
            dt.datetime.now().timestamp(),  # noqa: DTZ005
            data,
        )

    def del_func_cache(self, *, func: Callable[..., Any]) -> None:
        """
        Deletes the cached results for a given function.

        Args:
        ----
            func (Callable[..., Any]): The function to delete the cached results for.

        """
        self.data.pop(get_function_identifier(func), None)
