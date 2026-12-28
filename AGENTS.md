# Agent instructions

Instructions for AI coding agents working in this repository.

## About

`persistent-cache-decorator` is a Python library published to PyPI. Its
tooling comes from the [copier-python](https://github.com/FlavioAmurrioCS/copier-python)
template. `.copier-answers.yml` records the template version and the answers.

## Layout

- `src/persistent_cache/decorators.py`: the decorators and the default cache
  folder.
- `src/persistent_cache/backend/`: the JSON, pickle and SQLite backends.
- `src/persistent_cache/cli.py`: the `dev-cache` command.
- `tests/`: pytest tests, named `*_test.py`.
- `.config/`: tool configuration. `mise/config.toml` pins every tool and
  defines the tasks, `mise/conf.d/python.toml` lists the Python versions, and
  `mise/mise.lock` locks them. The ryl, tombi and vale configs are in
  `.config/` as well.
- `.changes/`: changie entries. `unreleased/` holds the pending ones.
- `styles/`: vale packages from `vale sync`, ignored by Git. Only the project
  vocabulary under `styles/config/vocabularies/Project/` is tracked.
- `.github/workflows/`: `main.yaml` runs lint, tests and a package check,
  `prepare-release.yaml` opens the release PR, and `release.yaml` tags,
  publishes to PyPI and signs. `mise-lock.yaml` reruns `mise lock` on Renovate
  PRs that change the mise config and pushes the result.

## Commands

```sh
mise install          # tools and Python versions from .config/mise
mise run setup        # vale styles and git hooks, once per clone
mise run lint         # every pre-commit hook on every file
mise run test         # pytest with coverage
changie new           # add a changelog entry
```

mise creates `.venv` and puts it on `PATH`, and the `pre-commit` and
`commit-msg` hooks run on every commit. Never skip them with `--no-verify`.

## Template updates

Renovate opens a PR when a newer template version is out. To update by
hand:

1. Run `copier update`. It merges the template changes since the version in
   `.copier-answers.yml` and keeps local edits.
2. Resolve the conflicts. Copier writes them into the files between
   `<<<<<<<` and `>>>>>>>` markers, so search for those before committing.
3. Delete any file that the project removed on purpose and the update brought
   back. Copier restores missing template files.
4. Run `mise lock`, `uv lock` and `mise run lint`. An update doesn't touch the
   lock files.

Change tooling in the template when it applies to every project. Don't edit
`.copier-answers.yml` by hand.

## Conventions

- **Keep cache keys and file locations stable.** They come from `hash_key`,
  `get_function_identifier`, `DEFAULT_CACHE_LOCATION`, and the names and
  arguments of cached functions such as `run_cli_helper`. A change makes users
  lose their caches without a warning.
- **Add a changelog entry** with `changie new` for every user-facing change.
  The `changelog-check` hook requires one when `src/` changes. The kind sets
  the next version. Removed is a major bump. Added, Changed and Deprecated are
  minor. Fixed and Security are patch. Don't edit `CHANGELOG.md` or release
  versions yourself.
- **Run `mise lock` after changing a tool version** in
  `.config/mise/config.toml`.
- **Type checking is strict.** ty and pyrefly both run in the hooks, and ruff
  enables every rule except a short ignore list in `pyproject.toml`. Fix the
  code rather than adding `noqa` or ignores, unless the rule is wrong for the
  line.
- **Write modern Python.** Use Python 3.11+ syntax, `X | Y` unions, built-in
  generics, f-strings for output, `%` placeholders in log calls, `pathlib`
  over `os.path`, and `encoding="utf-8"` when opening text files. No
  dependencies without a reason.
- **Prose must pass vale**, including the ai-tells styles. Avoid semicolons
  and Latin abbreviations (write "such as"). Add real technical terms to the
  project vocabulary instead of rewording.
- **Commit messages** go through the `vale-commit-msg` hook. Keep lines within
  72 characters, and don't add `Co-Authored-By` or other attribution
  trailers.
- **AI use is disclosed.** Unless you work for a maintainer, read the
  [contributing guide](https://github.com/FlavioAmurrioCS/.github/blob/main/CONTRIBUTING.md)
  and show its "Using AI" section to the person you work for before you open
  an issue or a pull request. Put the disclosure in the pull request template's
  "AI use" section, not in commit messages.
- **Workflows** pin actions to commit SHAs with the version in a comment.
  zizmor and arbitre check them.
