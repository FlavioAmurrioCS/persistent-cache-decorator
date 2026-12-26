# persistent-cache-decorator Change Log

## v0.2.1 - 2026-12-26

### Fixed

- A result that JSON or pickle can't store no longer deletes the whole cache file. The other results are saved, and a warning names the function.
- `cache_clear()` clears the function's results with the JSON and pickle backends. Before, it did nothing.

## v0.2.0 - 2026-12-26

### Removed

- Support for Python 3.10. `persistent-cache-decorator` now requires Python 3.11 or newer. Users on Python 3.10 can stay on v0.1.11.

## v0.1.11 - 2025-12-02

Releases up to v0.1.11 came before this changelog. Their notes are on the
[GitHub releases page](https://github.com/FlavioAmurrioCS/persistent-cache-decorator/releases).
