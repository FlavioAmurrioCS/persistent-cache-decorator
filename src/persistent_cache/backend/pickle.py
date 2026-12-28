from __future__ import annotations

import atexit
import datetime as dt
import functools
import logging
import math
import pickle
from pathlib import Path
from typing import TYPE_CHECKING
from typing import Any

from persistent_cache.backend import CacheBackendDecodeError
from persistent_cache.backend import CacheBackendEncodeError
from persistent_cache.backend.json import JsonCacheBackend

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger(__name__)

_FORMAT_MARKER = "persistent_cache.pickle"
_FORMAT_VERSION = 2
_ENVELOPE_SIZE = 3
_ENTRY_SIZE = 2


def _coerce_timestamp(value: object) -> float | None:
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return None
    try:
        timestamp = float(value)
    except OverflowError:
        return None
    if not math.isfinite(timestamp):
        return None
    try:
        dt.datetime.fromtimestamp(timestamp)  # noqa: DTZ006
    except (OverflowError, OSError, ValueError):
        return None
    return timestamp


class PickleCacheBackend(JsonCacheBackend):
    """
    A cache backend that uses pickle to persist data.

    Each cached result is pickled on its own inside the outer dictionary, so an
    entry that one script cannot unpickle does not break the rest of the cache.

    Args:
    ----
        filename (str): The path to the file where the cached data will be stored.
        legacy_filename (str | None): Optional legacy v1 cache file to read when
            ``filename`` does not exist yet.

    Attributes:
    ----------
        _data (dict[str, dict[str, tuple[float, Any]]]): The dictionary that holds the cached data.
        file_path (str): The path to the file where the cached data will be stored.
        legacy_file_path (str | None): Optional legacy v1 cache file path.

    """

    _data: dict[str, dict[str, tuple[float, Any]]]
    file_path: str
    legacy_file_path: str | None
    _preserve_on_save: bool

    def __init__(self, filename: str, *, legacy_filename: str | None = None) -> None:
        super().__init__(filename)
        self.legacy_file_path = legacy_filename
        self._preserve_on_save = False

    def encode(self, *, data: Any) -> bytes:  # noqa: ANN401
        try:
            return pickle.dumps(data)
        except Exception as e:  # noqa: BLE001
            raise CacheBackendEncodeError(e) from None

    def decode(self, *, data: Any) -> Any:  # noqa: ANN401
        if type(data) is not bytes:
            msg = f"Expected pickled bytes, got {type(data).__name__}"
            raise CacheBackendDecodeError(msg)
        try:
            return pickle.loads(data)  # noqa: S301
        except Exception as e:  # noqa: BLE001
            raise CacheBackendDecodeError(e) from None

    def put(self, *, key: tuple[str, str], data: Any) -> None:  # noqa: ANN401
        super().put(key=key, data=data)
        self._preserve_on_save = False

    def delete(self, *, key: tuple[str, str]) -> None:
        super().delete(key=key)
        self._preserve_on_save = False

    def del_func_cache(self, *, func: Callable[..., Any]) -> None:
        super().del_func_cache(func=func)
        self._preserve_on_save = False

    def _source_path(self) -> Path | None:
        path = Path(self.file_path)
        if path.exists():
            return path
        if self.legacy_file_path is not None:
            legacy = Path(self.legacy_file_path)
            if legacy.exists():
                return legacy
        return None

    def _load_entries(self, loaded: object) -> tuple[dict[str, dict[str, tuple[float, Any]]], bool]:
        if (
            isinstance(loaded, tuple)
            and len(loaded) == _ENVELOPE_SIZE
            and loaded[0] == _FORMAT_MARKER
        ):
            version = loaded[1]
            entries = loaded[2]
            if version == _FORMAT_VERSION and isinstance(entries, dict):
                return self._validate_v2_entries(entries), True
            logger.warning("Ignoring unsupported pickle cache format version: %r", version)
            return {}, False

        if isinstance(loaded, dict):
            migrated = self._migrate_v1_entries(loaded)
            if loaded and not migrated:
                return {}, False
            return migrated, True

        return {}, False

    def _validate_v2_entries(
        self, loaded: dict[object, object]
    ) -> dict[str, dict[str, tuple[float, Any]]]:
        validated: dict[str, dict[str, tuple[float, Any]]] = {}
        for funcname, entries in loaded.items():
            if type(funcname) is not str or not isinstance(entries, dict):
                continue
            for args_key, entry in entries.items():
                if (
                    type(args_key) is not str
                    or not isinstance(entry, tuple)
                    or len(entry) != _ENTRY_SIZE
                ):
                    continue
                raw_ts, payload = entry
                timestamp = _coerce_timestamp(raw_ts)
                if timestamp is None or type(payload) is not bytes:
                    continue
                validated.setdefault(funcname, {})[args_key] = (timestamp, payload)
        return validated

    def _migrate_v1_entries(
        self, loaded: dict[object, object]
    ) -> dict[str, dict[str, tuple[float, Any]]]:
        converted: dict[str, dict[str, tuple[float, Any]]] = {}
        for funcname, entries in loaded.items():
            if type(funcname) is not str or not isinstance(entries, dict):
                continue
            for args_key, entry in entries.items():
                if (
                    type(args_key) is not str
                    or not isinstance(entry, tuple)
                    or len(entry) != _ENTRY_SIZE
                ):
                    continue
                raw_ts, value = entry
                timestamp = _coerce_timestamp(raw_ts)
                if timestamp is None:
                    continue
                try:
                    payload = pickle.dumps(value)
                except Exception as e:  # noqa: BLE001
                    logger.warning("Not migrating a result of %s: %s", funcname, e)
                else:
                    converted.setdefault(funcname, {})[args_key] = (timestamp, payload)
        return converted

    @functools.cached_property
    def data(self) -> dict[str, dict[str, tuple[float, Any]]]:
        """
        Property that loads the cached data from the file.

        Returns
        -------
            dict[str, dict[str, tuple[float, Any]]]: The dictionary that holds the cached data.

        """
        self._data = {}
        self._preserve_on_save = False
        source_path = self._source_path()
        if source_path is not None:
            try:
                with source_path.open("rb") as f:
                    loaded: object = pickle.load(f)  # noqa: S301
            except Exception:  # noqa: BLE001
                self._preserve_on_save = True
            else:
                self._data, loaded_ok = self._load_entries(loaded)
                self._preserve_on_save = not loaded_ok
        atexit.register(self.__save__)
        return self._data

    def _serialize_v2(self) -> bytes:
        storable: dict[str, dict[str, tuple[float, bytes]]] = {}
        raw_data: dict[Any, Any] = self.data
        for funcname, entries in raw_data.items():
            if type(funcname) is not str or not isinstance(entries, dict):
                continue
            for args_key, entry in entries.items():
                if (
                    type(args_key) is not str
                    or not isinstance(entry, tuple)
                    or len(entry) != _ENTRY_SIZE
                ):
                    continue
                raw_ts, value = entry
                timestamp = _coerce_timestamp(raw_ts)
                if timestamp is None:
                    continue
                if type(value) is bytes:
                    payload = value
                else:
                    try:
                        payload = pickle.dumps(value)
                    except Exception as e:  # noqa: BLE001
                        logger.warning("Not saving a result of %s: %s", funcname, e)
                        continue
                storable.setdefault(funcname, {})[args_key] = (timestamp, payload)
        return pickle.dumps((_FORMAT_MARKER, _FORMAT_VERSION, storable))

    def __save__(self) -> str:
        """
        Saves the cached data to the file.

        Returns
        -------
            str: The path to the file where the cached data was saved.

        """
        data = self.data
        if self._preserve_on_save and not data:
            return self.file_path
        serialized = self._serialize_v2()
        with Path(self.file_path).open("wb") as f:
            f.write(serialized)
        self._preserve_on_save = False
        return self.file_path
