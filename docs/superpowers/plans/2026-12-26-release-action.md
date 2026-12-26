# Release Action Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An action in this repository that a mod author's workflow calls as one step to validate, zip and release their mod.

**Architecture:** The checks and the zip are Python in the existing package, reached by a new `package` command and covered by pytest. A composite action runs that command from its own checkout with locked dependencies, then publishes with `gh`. The publishing rules are a small shell script beside the action.

**Tech Stack:** Python 3.12+, standard library plus `jsonschema`, pytest, `uv`, GitHub composite action, bash, `gh`.

**Spec:** `docs/superpowers/specs/2026-12-26-release-action-design.md`

## Global Constraints

- No new runtime dependency. `pyproject.toml` has `package = false`: the package imports only from the repository root.
- Reuse `validate_manifest`, `check_manifest_file`, `read_manifest_from_zip`, `ManifestError`, `MANIFEST_NAME`, `MAX_MANIFEST_BYTES` (`openmodcatalogue/manifest.py`) and `RangedFile`, `RangeUnavailable` (`openmodcatalogue/ranged.py`). Do not copy them.
- Third-party actions are pinned to a full commit with the version in a comment. `astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2`.
- No value from a manifest or an action input is interpolated into a script with `${{ }}`; pass it through `env:`.
- Nothing names a particular game or topic.
- Messages are plain sentences in the style of the existing ones.
- The action never moves or deletes a tag.
- Commit messages end with the two trailer lines given in the dispatch.
- Run tests with `uv run --locked pytest -q`. All 230 existing tests keep passing.

## Review Focus

1. A `root` or `include` path that escapes the repository (`..`, absolute, or through a symbolic link) must stop the run, not be zipped.
2. A symbolic link inside the mod folder must be skipped and reported, never followed.
3. A manifest that is valid for the catalogue but whose `version` cannot be a tag (`1..0`, `1.0.lock`, `a b`, 101 characters) must be refused by `package`.
4. An output directory inside `root` (for example `--out` under the mod folder) must not put an earlier zip, or the zip being written, inside the new zip.
5. A leftover tag `v<version>` on a different commit must fail the publish step; on the same commit it must be completed.

---

### Task 1: The `package` command

**Files:**
- Create: `openmodcatalogue/package.py`
- Modify: `openmodcatalogue/__main__.py` (add the `package` subcommand; `build` behaves as before)
- Test: `tests/test_package.py`, and cases in `tests/test_cli.py`

**Interfaces:**
- Produces, in `openmodcatalogue/package.py`:

```python
MAX_ASSET_BYTES = 2 * 1024**3
VERSION_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._+-]{0,99}"

class PackageError(Exception):
    """Why the mod cannot be packaged. `str()` is the message for the author."""

@dataclass(frozen=True)
class Packaged:
    path: Path                 # the zip
    manifest: dict             # the validated manifest
    skipped_links: tuple[str, ...]   # symbolic links left out, relative to root, sorted

def package(repo: Path, root: Path, out: Path, include: Sequence[str] = ()) -> Packaged
```

- CLI: `python -m openmodcatalogue package --repo DIR --root DIR --out DIR [--include PATH ...]`.
  `--repo` defaults to `.`, `--root` defaults to `--repo`. On success prints three lines to stdout, `asset=<absolute zip path>`, `tag=v<version>`, `name=<name> <version>`, one line `skipped symbolic link: <path>` per skipped link to stderr, exit `0`. On `PackageError` or `ManifestError` prints the message to stderr (for `ManifestError`: `<reason>: <message>`), exit `1`.

**Behaviour of `package` (spec "What it does", steps 1 to 4):**
- `root` must be `repo` or inside it once resolved, and a directory; else `PackageError`.
- Read `root/mod-manifest.json` (missing → `PackageError`; over `MAX_MANIFEST_BYTES` → the `manifest-too-large` `ManifestError`); validate with `validate_manifest` after JSON parsing with the same errors the zip reader gives (reuse, do not reimplement: build the parsing on what `manifest.py` exposes, adding a small public function there if needed).
- If `root` is not `repo`: `repo/mod-manifest.json` must exist and pass `check_manifest_file`, else `PackageError` explaining the catalogue only lists a repository that has one at its top level.
- `version` must fully match `VERSION_PATTERN`, and `v<version>` must be an acceptable tag name. Check the tag rule in Python (no `..`, no component ending `.lock`, not ending `.` — the characters allowed by the pattern leave only these), not by running git.
- Files: with `include` empty, every regular file under `root` except anything under `.git/` or `.github/` at the top of `root`; with `include`, each path (file, or directory taken whole) relative to `root`, which must exist and stay inside `root` once resolved. Symbolic links (files or directories) are never followed or stored; their relative paths go in `skipped_links`. Anything under `out` is left out. The manifest is always included.
- Zip at `out/<id>-<version>.mod.zip` (create `out`; replace an existing file), deflate, entries sorted by path with forward slashes, **manifest entry written last**, named exactly `mod-manifest.json`.
- Read back: `read_manifest_from_zip` over a `RangedFile` whose fetch reads the local file; the result must equal the manifest. `RangeUnavailable` or a mismatch → `PackageError`. Size over `MAX_ASSET_BYTES` → `PackageError`. On any failure after the zip was written, delete it.

- [ ] **Step 1: Write failing tests** in `tests/test_package.py` using `tmp_path` and `tests/fixtures` conventions already in use. Required tests (names may vary, assertions may not):
  - valid mod → zip exists at `out/<id>-<version>.mod.zip`; `read_manifest_from_zip(path)` equals the manifest; `zipfile.ZipFile(path).namelist()[-1] == "mod-manifest.json"`; every entry is `ZIP_DEFLATED`.
  - `.git/x` and `.github/workflows/w.yml` are absent from the zip; `sub/.github/x` (not at the top) is present.
  - `include=["content"]` → entries are exactly the files under `content/` plus the manifest.
  - `include=["../outside"]`, `include=["/etc/passwd"]`, `include=["missing"]` → `PackageError`.
  - `root` outside `repo` → `PackageError`.
  - a symlinked file and a symlinked directory in `root` → not in the zip, both listed in `skipped_links`; an `include` path that is a symlink pointing outside → `PackageError` or skipped, never zipped (assert the target's bytes are not in the zip).
  - `out` inside `root` holding an old `.mod.zip` → neither old nor new zip is an entry.
  - missing manifest → `PackageError`; `{"format": 1}` → `ManifestError` with reason `invalid-manifest`; invalid JSON → `ManifestError`.
  - versions `"1..0"`, `"1.0.lock"`, `"1.0."`, `"a b"`, `"-1"`, `"v" * 101` → `PackageError`; `"1.0.0"`, `"2026.12+build-3"`, `"1_0"` → accepted.
  - `root != repo` with no `repo/mod-manifest.json` → `PackageError`; with `repo/mod-manifest.json` containing `{}` → accepted.
  - with `MAX_ASSET_BYTES` monkeypatched to 10 → `PackageError` and no zip left in `out`.
  - CLI (in `tests/test_cli.py`): success prints the three `key=value` lines and exits 0; an invalid manifest exits 1 with `invalid-manifest:` on stderr; `build` still requires `--out` and works as before.
- [ ] **Step 2:** Run `uv run --locked pytest -q tests/test_package.py`; expect failures from the missing module.
- [ ] **Step 3:** Implement `package.py` and the subcommand.
- [ ] **Step 4:** Run `uv run --locked pytest -q`; expect all passing.
- [ ] **Step 5:** Commit: `feat: add the package command that builds a listable mod zip`.

---

### Task 2: The action, its CI check and the docs

**Files:**
- Create: `actions/release-mod/action.yml`, `actions/release-mod/publish.sh`
- Create: `tests/fixtures/example-mod/mod-manifest.json`, `tests/fixtures/example-mod/content/README.txt`
- Create: `tests/test_publish_script.py`
- Create: `docs/releasing.md`, `docs/examples/release-mod.yml`
- Modify: `.github/workflows/tests.yml`, `docs/manifest.md` (steps 4 to 6), `README.md`

**Interfaces:**
- Consumes: the `package` CLI from Task 1, exactly as specified there.
- Produces: the action's inputs `root` (default `.`), `include` (default empty, one path per line), `dry-run` (default `false`), `token` (default `${{ github.token }}`); outputs `released`, `tag`, `asset`.

**`action.yml`** (composite; spec "The action"):
1. `astral-sh/setup-uv` at the pinned commit.
2. A bash step that runs, with inputs passed through `env:`,
   `uv run --locked --directory "$GITHUB_ACTION_PATH/../.." python -m openmodcatalogue package --repo "$GITHUB_WORKSPACE" --root "$GITHUB_WORKSPACE/$INPUT_ROOT" --out "$RUNNER_TEMP/release-mod" --include ...` (one `--include` per non-empty line of the input), captures the `key=value` lines into `$GITHUB_OUTPUT`, and fails if the command fails.
3. A bash step, skipped when `dry-run` is `true`, that runs `publish.sh`; `released` is `false` when skipped.

**`publish.sh`** (`set -euo pipefail`; reads `TAG`, `VERSION`, `NAME`, `ASSET`, `GH_TOKEN`, `GITHUB_REPOSITORY`, `GITHUB_SHA`, `GITHUB_REF_NAME`, `DEFAULT_BRANCH`, `GITHUB_OUTPUT` from the environment; calls only `gh`; spec step 5):
- `GITHUB_REF_NAME != DEFAULT_BRANCH` → message, exit 1.
- A published release with tag `$TAG` or `$VERSION` exists → `::notice::` line `version X is already released; change "version" in mod-manifest.json to publish again`, `released=false`, exit 0.
- A draft release for `$TAG` exists → delete the draft (not the tag), then continue.
- Tag `$TAG` exists as a git ref: its commit equals `GITHUB_SHA` → continue; differs → message telling the author to delete the tag or change the version, exit 1.
- `gh release create "$TAG" "$ASSET" --title "$NAME" --generate-notes --target "$GITHUB_SHA"` (with `--verify-tag` when the tag already exists), `released=true`.
- `action.yml` passes `DEFAULT_BRANCH` from `${{ github.event.repository.default_branch }}`.

- [ ] **Step 1: Write failing tests** in `tests/test_publish_script.py`: run `publish.sh` with `subprocess` and a fake `gh` (a small script written to `tmp_path`, first on `PATH`, that answers from files and logs its arguments). Required cases: wrong branch → exit 1, `gh release create` never called; published release with `v1.0.0` → exit 0, `released=false`, no create; published release tagged `1.0.0` (no `v`) → same; nothing exists → create called with the tag, asset, `--target` SHA, `released=true`; tag on the same commit, no release → create called with `--verify-tag`; tag on a different commit → exit 1, no create, no tag deletion; draft exists → draft deleted without `--cleanup-tag`, then create. Skip the module when `bash` is unavailable.
- [ ] **Step 2:** Run them; expect failures.
- [ ] **Step 3:** Write `publish.sh` and `action.yml`. Run `actionlint` if installed, else parse the YAML with Python.
- [ ] **Step 4:** Add a job `action` to `.github/workflows/tests.yml`: checkout, `uses: ./actions/release-mod` with `root: tests/fixtures/example-mod` and `dry-run: true` (step `id`), then a step asserting `released == 'false'`, that the `asset` file exists and ends `.mod.zip`, and `tag == 'v1.0.0'`. Job permissions `contents: read`.
- [ ] **Step 5:** Write `docs/releasing.md` and `docs/examples/release-mod.yml` (the workflow in the spec, with `actions/checkout` pinned to a commit and placeholders `<catalogue-owner>/<catalogue-repo>` and `<commit>` for ours); update `docs/manifest.md` steps 4 to 6 to offer the action first and keep the by-hand steps; add the action to `README.md`. Cover every bullet under "Documentation" in the spec, including each rule of step 5 that an author can meet.
- [ ] **Step 6:** Run `uv run --locked pytest -q`; expect all passing.
- [ ] **Step 7:** Commit: `feat: add the release-mod action`.
