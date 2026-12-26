# OpenModCatalogue First Version Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A game-neutral tool that crawls GitHub for repositories carrying one topic, validates each mod's release manifest, and publishes `index.json`, `index.sqlite` and `unlisted.json` to GitHub Pages on a schedule.

**Architecture:** A source-agnostic pipeline (`build.py`) asks pluggable sources (`sources/`) for repositories and releases, reads manifests from release zips (`manifest.py`), and hands one in-memory `Catalogue` to the writers (`writers.py`). The previous run's JSON files are the build's memory, so each release is downloaded once.

**Tech Stack:** Python 3.12+, `uv`, `jsonschema` (only runtime dependency), `urllib` and `sqlite3` from the standard library, `pytest`, GitHub Actions and Pages.

**Spec:** `docs/superpowers/specs/2026-12-26-mod-catalogue-design.md`

## Global Constraints

- Project name **OpenModCatalogue**; importable package `openmodcatalogue`; command `python -m openmodcatalogue`.
- Nothing in code, schema, docs or tests names a specific game.
- One repository variable only: `MOD_TOPIC`.
- Python 3.12+, managed with `uv`. Runtime dependency: `jsonschema` only. HTTP through the standard library.
- Tests use `pytest` and never touch the network.
- Nothing outside `openmodcatalogue/sources/` names a host, except the default source list in `__main__.py`.
- Optional host numbers (`stars`, `downloads`) are `None`/`null` when absent, never `0`.
- Output files are written with stable ordering: two builds of the same data differ only in `generated_at`.
- All work happens on branch `first-version`. Do not create or commit to `main`.
- Run tests with `uv run pytest`.

## Review Focus

1. **Manifest inside a top-level folder in the zip** (the usual result of zipping a folder): unlisted as `no-manifest`, with a message naming the path where it was found. Test in Task 1.
2. **Manifest that is not UTF-8 JSON, has a BOM, or is not a JSON object:** unlisted as `invalid-manifest`; a BOM is tolerated. Never a crash. Test in Task 1.
3. **Previous `index.json` that is corrupt or has a different `format`:** the build carries on as if there were no previous run, with a warning on stderr. Test in Task 2.
4. **An author replaces the asset under the same release tag:** the changed size or upload time forces a fresh download and a new checksum. Test in Task 3.
5. **GitHub rate-limits the crawl part-way through:** affected repositories become `fetch-failed` and keep their previous entries as stale; the build succeeds. If discovery itself fails, the build fails and writes nothing. Tests in Tasks 3 and 4.

## File Map

| File | Responsibility |
|---|---|
| `pyproject.toml`, `.gitignore`, `.python-version` | project setup |
| `schema/mod-manifest.schema.json` | the manifest schema, single source of truth |
| `docs/examples/mod-manifest.json` | the documented example; tests load this file |
| `openmodcatalogue/manifest.py` | validate a manifest; read one from a zip |
| `openmodcatalogue/model.py` | data records and their JSON shape |
| `openmodcatalogue/writers.py` | write the three outputs; load the previous run |
| `openmodcatalogue/sources/base.py` | the `Source` interface and its errors |
| `openmodcatalogue/build.py` | the pipeline |
| `openmodcatalogue/sources/github.py` | GitHub |
| `openmodcatalogue/__main__.py` | command line |
| `.github/workflows/build-catalogue.yml` | scheduled build and publish |
| `README.md`, `docs/manifest.md`, `docs/index-format.md`, `docs/running-your-own.md` | docs |
| `tests/fakes.py` | `FakeSource`, `make_zip` |

Unlisted reason codes, used everywhere: `no-release`, `no-asset`, `multiple-assets`, `bad-zip`, `no-manifest`, `manifest-too-large`, `invalid-manifest`, `fetch-failed`.

---

### Task 1: Project scaffold and the manifest

**Files:**
- Create: `pyproject.toml`, `.gitignore`, `.python-version`, `openmodcatalogue/__init__.py`, `openmodcatalogue/manifest.py`, `schema/mod-manifest.schema.json`, `docs/examples/mod-manifest.json`, `tests/__init__.py`, `tests/fakes.py`
- Test: `tests/test_manifest.py`

**Interfaces:**
- Produces:
  - `class ManifestError(Exception)` with attributes `reason: str` (a reason code) and `message: str`
  - `validate_manifest(data: object) -> dict` returns the manifest; raises `ManifestError("invalid-manifest", ...)`
  - `read_manifest_from_zip(path: Path) -> dict` raises `ManifestError` with `bad-zip`, `no-manifest`, `manifest-too-large` or `invalid-manifest`
  - `MANIFEST_NAME = "mod-manifest.json"`, `MAX_MANIFEST_BYTES = 1_048_576`
  - `tests/fakes.py`: `make_zip(manifest: dict | bytes | None, prefix: str = "") -> bytes` (a zip holding `prefix + "mod-manifest.json"`, or no manifest when `None`, plus one dummy file) and `EXAMPLE_MANIFEST: dict` loaded from `docs/examples/mod-manifest.json`

- [ ] **Step 1: Create the branch and project files**

`git checkout -b first-version`. `pyproject.toml`: project name `openmodcatalogue`, version `0.1.0`, `requires-python = ">=3.12"`, dependency `jsonschema>=4`, dev dependency group with `pytest>=8`, `[tool.uv] package = false`, `[tool.pytest.ini_options] pythonpath = ["."]`, `testpaths = ["tests"]`. `.python-version`: `3.12`. `.gitignore`: `.venv/`, `__pycache__/`, `.pytest_cache/`, `/site/`, `/data/`. Run `uv sync`; expected: a `.venv` and `uv.lock`.

- [ ] **Step 2: Write the example manifest**

`docs/examples/mod-manifest.json` is exactly the example in the spec's "The manifest" section.

- [ ] **Step 3: Write the failing tests** in `tests/test_manifest.py`

```python
def test_example_manifest_is_valid():
    assert validate_manifest(EXAMPLE_MANIFEST)["id"] == "example-cruiser-pack"

@pytest.mark.parametrize("change", [
    lambda m: m.update(format=2),
    lambda m: m.pop("id"), lambda m: m.pop("name"),
    lambda m: m.pop("version"), lambda m: m.pop("items"),
    lambda m: m.update(items=[]),
    lambda m: m.update(surprise=1),                    # unknown top-level key
    lambda m: m["items"][0].update(surprise=1),        # unknown item key
    lambda m: m["items"][0].update(kind="Ship"),       # uppercase kind
    lambda m: m.update(id="has space"),
    lambda m: m["items"][0].pop("title"),
    lambda m: m["items"][0]["attributes"].update(nested={"a": 1}),
    lambda m: m.update(depends=["no-source-prefix"]),
    lambda m: m["items"].append(dict(m["items"][0])),  # duplicate (kind, id)
])
def test_invalid_manifests_are_rejected(change):
    m = copy.deepcopy(EXAMPLE_MANIFEST); change(m)
    with pytest.raises(ManifestError) as e: validate_manifest(m)
    assert e.value.reason == "invalid-manifest" and e.value.message

def test_minimal_manifest_is_valid():
    validate_manifest({"format": 1, "id": "a", "name": "A", "version": "1",
                       "items": [{"kind": "ship", "id": "a", "title": "A"}]})

def test_attributes_accept_scalars_and_arrays_of_scalars(): ...
    # {"s": "x", "n": 1.5, "b": True, "a": [1, "x", False]} is valid

def test_reads_manifest_from_zip(tmp_path):      # make_zip(EXAMPLE_MANIFEST) -> equals EXAMPLE_MANIFEST
def test_manifest_with_utf8_bom_is_read(tmp_path)
def test_not_a_zip_is_bad_zip(tmp_path)                         # reason == "bad-zip"
def test_zip_without_manifest_is_no_manifest(tmp_path)          # reason == "no-manifest"
def test_manifest_in_top_level_folder_is_no_manifest_and_says_where(tmp_path):
    # make_zip(EXAMPLE_MANIFEST, prefix="my-mod/"): reason == "no-manifest",
    # "my-mod/mod-manifest.json" in message
def test_oversized_manifest_is_refused_without_reading_it(tmp_path)  # reason == "manifest-too-large"
@pytest.mark.parametrize("raw", [b"\xff\xfe not utf8", b"not json", b"[1, 2]", b'"text"'])
def test_unparseable_manifest_is_invalid(tmp_path, raw)         # reason == "invalid-manifest"
```

- [ ] **Step 4: Run to verify they fail**

Run: `uv run pytest tests/test_manifest.py -q`. Expected: import errors.

- [ ] **Step 5: Write the schema and `manifest.py`**

Schema: JSON Schema draft 2020-12, `additionalProperties: false` at top level and on items. Patterns: `id`, item `id` and `kind` match `^[a-z0-9]+(-[a-z0-9]+)*$`; `depends` entries match `^[a-z0-9]+:[^/\s]+/[^/\s]+$`. `name`, `version`, `title` are non-empty strings. `authors` is an array of non-empty strings. `attributes` values: string, number, boolean, or an array of those.

`validate_manifest` loads the schema from `Path(__file__).parent.parent / "schema"`, reports the first schema error as `<json path>: <message>`, then checks for duplicate `(kind, id)` items itself. `read_manifest_from_zip` checks the entry's declared uncompressed size against `MAX_MANIFEST_BYTES` before reading, and also reads at most `MAX_MANIFEST_BYTES + 1` bytes, so a lying header cannot exhaust memory. It decodes with `utf-8-sig`.

- [ ] **Step 6: Run to verify they pass**

Run: `uv run pytest tests/test_manifest.py -q`. Expected: all pass.

- [ ] **Step 7: Commit**

```bash
git add -A
git commit -m "feat: project scaffold and manifest validation"
```

(This first commit also carries the spec and this plan.)

---

### Task 2: Records and writers

**Files:**
- Create: `openmodcatalogue/model.py`, `openmodcatalogue/writers.py`
- Test: `tests/test_writers.py`

**Interfaces:**
- Produces, in `model.py` (all frozen dataclasses):
  - `RepoRecord(source: str, owner: str, name: str, url: str, stars: int | None, pushed_at: str | None, archived: bool, fork: bool)` with property `identity -> str` = `"{source}:{owner}/{name}"`
  - `Asset(name: str, size: int, download_url: str, uploaded_at: str, downloads: int | None)`
  - `Release(tag: str, published_at: str, assets: tuple[Asset, ...])`
  - `Fingerprint(tag: str, asset_name: str, size: int, uploaded_at: str)`
  - `Mod` with fields, in this order, which are also its JSON keys: `identity, source, repo_url, id, name, version, description, authors, license, homepage, game_version, depends, release_tag, published_at, asset_name, asset_uploaded_at, download_url, size, sha256, stars, downloads, pushed_at, archived, fork, stale_since`. Optional manifest fields are `None` when absent; `authors` and `depends` are tuples, empty when absent. Property `fingerprint -> Fingerprint`.
  - `Item(mod: str, kind: str, id: str, title: str, attributes: dict)` (`mod` is the mod's identity; `attributes` is `{}` when absent)
  - `Unlisted(identity: str, repo_url: str, reason: str, message: str, fingerprint: Fingerprint | None)`
  - `Catalogue(topic: str, generated_at: str, mods: tuple[Mod, ...], items: tuple[Item, ...], unlisted: tuple[Unlisted, ...])`
  - `Previous(mods: dict[str, Mod], items: dict[str, tuple[Item, ...]], unlisted: dict[str, Unlisted])`, keyed by identity, with `Previous.empty()`
  - `INDEX_FORMAT = 1`
- Produces, in `writers.py`:
  - `write_index_json(cat: Catalogue, path: Path) -> None`
  - `write_unlisted_json(cat: Catalogue, path: Path) -> None`
  - `write_index_sqlite(cat: Catalogue, path: Path) -> None`
  - `load_previous(directory: Path | None) -> Previous` reads `index.json` and `unlisted.json` from the directory; either may be missing

Output shapes:
- `index.json`: `{"format": 1, "generated_at", "topic", "kinds": {kind: item count}, "mods": [...], "items": [...]}`. Mods sorted by `identity`; items by `(mod, kind, id)`.
- `unlisted.json`: `{"format": 1, "generated_at", "topic", "unlisted": [...]}` sorted by `identity`; `fingerprint` is an object or `null`.
- Both written with `json.dumps(..., indent=2, sort_keys=True, ensure_ascii=False)` plus a trailing newline.
- `index.sqlite`: tables `meta(key, value)` holding `format`, `generated_at`, `topic`; `mods` with one column per `Mod` field (`authors` and `depends` as JSON text, booleans as 0/1); `items(mod, kind, id, title, attributes)` with `attributes` as JSON text and an index named `items_kind` on `kind`; an FTS5 table `search(identity UNINDEXED, name, description, authors, item_titles)` with one row per mod. Any existing file at `path` is deleted first.

- [ ] **Step 1: Write the failing tests** in `tests/test_writers.py`

Build one fixture `catalogue()` with two mods (one with `stars=None, downloads=None`, one stale), three items of kinds `ship`, `ship`, `scenario`, and two unlisted entries (one with a fingerprint, one without), deliberately given out of order.

```python
def test_index_json_shape_and_ordering(tmp_path):
    # format == 1; kinds == {"scenario": 1, "ship": 2};
    # mods sorted by identity; items sorted by (mod, kind, id); None -> null
def test_same_catalogue_writes_identical_bytes(tmp_path)   # json and unlisted
def test_json_round_trips_through_load_previous(tmp_path):
    # write both json files, load_previous(dir): mods, items and unlisted equal the originals
def test_load_previous_with_no_directory_or_no_files_is_empty(tmp_path)
@pytest.mark.parametrize("text", ["{ not json", '{"format": 99, "mods": [], "items": []}', "[]"])
def test_unusable_previous_index_is_treated_as_empty_with_warning(tmp_path, capsys, text):
    # load_previous returns Previous.empty(); "index.json" appears in capsys stderr
def test_sqlite_matches_json(tmp_path):
    # every mod and item in index.json has an equal row in index.sqlite, and counts match
def test_sqlite_query_by_kind_uses_index(tmp_path):
    # SELECT title FROM items WHERE kind='ship' returns the two ships;
    # EXPLAIN QUERY PLAN for it mentions "items_kind"
def test_sqlite_full_text_search_finds_mod_by_item_title(tmp_path)
def test_sqlite_attributes_queryable_with_json_extract(tmp_path)
def test_sqlite_overwrites_existing_file(tmp_path)
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_writers.py -q`. Expected: import errors.

- [ ] **Step 3: Implement `model.py` and `writers.py`** to the interfaces above

An unusable `unlisted.json` is treated the same way as an unusable `index.json`, independently of it.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q`. Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: catalogue records and JSON/SQLite writers"
```

---

### Task 3: Source interface and the build pipeline

**Files:**
- Create: `openmodcatalogue/sources/__init__.py`, `openmodcatalogue/sources/base.py`, `openmodcatalogue/build.py`
- Modify: `tests/fakes.py` (add `FakeSource`)
- Test: `tests/test_build.py`

**Interfaces:**
- Consumes: Task 1 `read_manifest_from_zip`, `ManifestError`, `make_zip`, `EXAMPLE_MANIFEST`; Task 2 records.
- Produces, in `sources/base.py`:
  ```python
  class SourceError(Exception): ...        # host could not be reached, after retries
  class ResultCapError(SourceError): ...   # host has more results than it will return
  class Source(Protocol):
      name: str
      def discover(self, topic: str) -> Iterable[RepoRecord]: ...
      def latest_release(self, repo: RepoRecord) -> Release | None: ...
      def download(self, asset: Asset, dest: Path) -> None: ...
  ```
- Produces, in `build.py`:
  - `build(topic: str, sources: Sequence[Source], previous: Previous, now: datetime, workdir: Path) -> Catalogue`
  - `ASSET_SUFFIX = ".mod.zip"`, `STALE_DAYS = 14`
- Produces, in `tests/fakes.py`: `FakeSource(repos: list[RepoRecord], releases: dict[str, Release | None | Exception], zips: dict[str, bytes | Exception])`, keyed by repo identity and by asset download URL, raising any stored exception, and recording every downloaded URL in `self.downloaded: list[str]`. Also `discover_error: Exception | None = None`.

Pipeline rules, per repository:
1. `latest_release` raises `SourceError`: host failure (rule 7).
2. No release: unlisted `no-release`. Zero assets ending `ASSET_SUFFIX` (case-sensitive): `no-asset`. More than one: `multiple-assets`. These carry no fingerprint.
3. Build the asset's `Fingerprint`.
4. Previous mod with an equal fingerprint: reuse its manifest fields, `sha256` and items; refresh `stars`, `downloads`, `pushed_at`, `archived`, `fork`, `repo_url`, `download_url`, `published_at` from the live records; `stale_since = None`. No download.
5. Previous unlisted entry with an equal fingerprint and a reason other than `fetch-failed`: repeat its reason and message. No download.
6. Otherwise download to `workdir`, compute SHA-256 while reading the file in chunks, and read the manifest. `ManifestError`: unlisted with its reason, message and the fingerprint. Success: a `Mod` and its `Item`s. Delete the downloaded file either way.
7. Host failure (from `latest_release` or `download`): unlisted `fetch-failed` with no fingerprint. If a previous mod exists, set `stale_since` to its existing value or today's date (`YYYY-MM-DD`, UTC), and keep the mod and its items unless `today - stale_since >= STALE_DAYS`.

An exception from `discover` propagates: the build fails. `generated_at` is `now` in UTC as `YYYY-MM-DDTHH:MM:SSZ`. A repository no longer discovered is simply absent.

- [ ] **Step 1: Write the failing tests** in `tests/test_build.py`

Each uses a small helper `repo(name, **kw)`, `release(tag, *assets)`, `asset(name, url, size=100, uploaded_at="2026-01-01T00:00:00Z", downloads=5)` and `NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)`.

```python
def test_valid_mod_is_listed_with_items_and_checksum(tmp_path):
    # one repo, one "pack.mod.zip": 1 mod, 3 items, sha256 == hashlib of the zip bytes,
    # identity == "fake:alice/pack", stars/downloads carried, generated_at == "2026-12-26T12:00:00Z"
def test_no_release_no_asset_multiple_assets(tmp_path)       # three repos, three reasons, no fingerprint
def test_manifest_failures_are_unlisted_with_fingerprint(tmp_path)   # bad-zip, no-manifest, invalid-manifest
def test_unchanged_asset_is_reused_without_download(tmp_path):
    # second build with previous from first: downloaded == []; mod equal except refreshed
    # stars (10 -> 11) and downloads (5 -> 9)
def test_unchanged_failing_asset_is_not_downloaded_again(tmp_path)   # downloaded == [], same reason
def test_asset_replaced_under_same_tag_is_downloaded_again(tmp_path):
    # same tag and name, new size and uploaded_at, new bytes: downloaded once, new sha256
def test_new_release_that_breaks_the_rules_delists_the_mod(tmp_path) # previous listed, now invalid: 0 mods
def test_host_failure_keeps_previous_entry_as_stale(tmp_path):
    # latest_release raises SourceError: mod kept with stale_since == "2026-12-26",
    # items kept, unlisted reason "fetch-failed"
def test_download_failure_is_also_a_host_failure(tmp_path)
def test_stale_since_is_not_reset_on_repeat_failure(tmp_path)        # previous stale_since "2026-12-20" stays
def test_stale_entry_dropped_after_14_days(tmp_path)                 # "2026-12-12" -> gone; "2026-12-13" -> kept
def test_recovered_mod_is_no_longer_stale(tmp_path)                  # stale_since None again
def test_host_failure_with_no_previous_entry_is_only_unlisted(tmp_path)
def test_one_failing_repository_does_not_fail_the_build(tmp_path)    # 1 good + 1 SourceError: 1 mod
def test_discovery_failure_fails_the_build(tmp_path)                 # pytest.raises(SourceError)
def test_repository_no_longer_discovered_is_dropped(tmp_path)
def test_forks_and_archived_flags_are_recorded(tmp_path)
def test_two_sources_are_combined(tmp_path)                          # identities "a:..." and "b:..."
def test_workdir_is_left_empty(tmp_path)
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_build.py -q`. Expected: import errors.

- [ ] **Step 3: Implement `sources/base.py`, `FakeSource` and `build.py`** to the rules above

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q`. Expected: all pass.

- [ ] **Step 5: Check the host-neutral rule**

Run: `grep -rni "github" openmodcatalogue/ --include=*.py`. Expected: no matches.

- [ ] **Step 6: Commit**

```bash
git add -A
git commit -m "feat: source interface and build pipeline"
```

---

### Task 4: The GitHub source

**Files:**
- Create: `openmodcatalogue/sources/github.py`, `tests/fixtures/github/search_page1.json`, `search_page2.json`, `release_latest.json`
- Test: `tests/test_github_source.py`

**Interfaces:**
- Consumes: Task 2 `RepoRecord`, `Release`, `Asset`; Task 3 `SourceError`, `ResultCapError`.
- Produces:
  ```python
  @dataclass(frozen=True)
  class Response: status: int; headers: Mapping[str, str]; body: bytes
  Transport = Callable[[str, Mapping[str, str]], Response]   # (url, request headers); raises OSError on network failure
  Downloader = Callable[[str, Mapping[str, str], Path], None]  # streams a URL to a file; raises OSError

  class GitHubSource:
      name = "github"
      def __init__(self, token: str | None = None, transport: Transport | None = None,
                   downloader: Downloader | None = None, sleep: Callable[[float], None] = time.sleep): ...
  ```
  It satisfies `Source`. Default transport and downloader use `urllib.request`.

Behaviour:
- Every request sends `Accept: application/vnd.github+json`, `X-GitHub-Api-Version: 2022-11-28`, `User-Agent: openmodcatalogue`, and `Authorization: Bearer <token>` only when a token is given.
- `discover`: `GET https://api.github.com/search/repositories?q=topic:<topic>+fork:true+is:public&per_page=100&page=<n>`, paging until all `total_count` items are read. `total_count > 1000` raises `ResultCapError` before yielding anything. Maps `owner.login`, `name`, `html_url`, `stargazers_count`, `pushed_at`, `archived`, `fork`.
- `latest_release`: `GET https://api.github.com/repos/<owner>/<name>/releases/latest`. 404 returns `None`. Maps `tag_name`, `published_at`, and per asset `name`, `size`, `browser_download_url`, `updated_at` (as `uploaded_at`), `download_count`.
- `download`: streams `asset.download_url` to `dest`.
- Retries: a network `OSError` or a 5xx status is retried up to 3 attempts in total, sleeping 1 then 2 seconds. A 403 or 429 with `retry-after`, or with `x-ratelimit-remaining: 0` and `x-ratelimit-reset`, sleeps for the stated wait and retries once, unless the wait is over 900 seconds. Anything still failing raises `SourceError` naming the URL and the status. Other 4xx statuses raise `SourceError` immediately.

Fixtures are hand-written in GitHub's response shape, trimmed to the fields used: two search pages with `total_count: 3` (two items, then one; include one fork and one archived repo), and a release with one `.mod.zip` asset and one other asset.

- [ ] **Step 1: Write the failing tests** in `tests/test_github_source.py`

A `FakeTransport` maps URL to a list of queued `Response`s and records `(url, headers)` calls.

```python
def test_discover_pages_and_maps_fields()       # 3 RepoRecords, source "github", fork/archived flags, stars
def test_discover_query_includes_topic_forks_and_public()
def test_discover_over_cap_raises_before_yielding()          # total_count 1001 -> ResultCapError
def test_latest_release_maps_assets()
def test_latest_release_404_is_none()
def test_token_sent_only_when_given()
def test_server_error_is_retried_then_succeeds()             # 500, 500, 200 -> ok; sleeps == [1, 2]
def test_three_server_errors_raise_source_error()
def test_network_error_is_retried_then_raises_source_error() # transport raises OSError 3 times
def test_rate_limit_waits_for_retry_after_then_retries()     # 429 retry-after: 7 -> sleeps == [7]
def test_rate_limit_reset_too_far_away_raises_source_error() # reset 2000s ahead -> SourceError, no sleep
def test_other_client_error_raises_immediately()             # 422 -> SourceError, one call
def test_download_uses_asset_url_and_destination(tmp_path)
def test_download_failure_raises_source_error(tmp_path)
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_github_source.py -q`. Expected: import errors.

- [ ] **Step 3: Implement `GitHubSource`**

The rate-limit wait from `x-ratelimit-reset` is `reset - time.time()`, floored at 1; take the clock as an injectable `now: Callable[[], float] = time.time` constructor argument so the tests control it.

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q`. Expected: all pass.

- [ ] **Step 5: Commit**

```bash
git add -A
git commit -m "feat: GitHub source"
```

---

### Task 5: Command line, workflow and docs

**Files:**
- Create: `openmodcatalogue/__main__.py`, `.github/workflows/build-catalogue.yml`, `README.md`, `docs/manifest.md`, `docs/index-format.md`, `docs/running-your-own.md`
- Test: `tests/test_cli.py`

**Interfaces:**
- Consumes: `build`, `load_previous`, the three writers, `GitHubSource`, `SourceError`.
- Produces: `main(argv: Sequence[str] | None = None, *, sources: Sequence[Source] | None = None, now: datetime | None = None) -> int` (the two keyword arguments exist for tests), and `python -m openmodcatalogue build [--topic TOPIC] --out DIR [--previous DIR]`.

Behaviour:
- The topic comes from `--topic`, else the `MOD_TOPIC` environment variable. An empty string counts as missing.
- Missing topic: exit code 2, and stderr reads exactly:
  `MOD_TOPIC is not set. In your repository on GitHub, open Settings > Secrets and variables > Actions > Variables and add a variable named MOD_TOPIC whose value is the topic your mods carry (for example my-game-mod). For a local run, pass --topic.`
- A topic not matching `^[a-z0-9][a-z0-9-]{0,49}$`: exit code 2 with a message quoting the value.
- The default source is `GitHubSource(token=os.environ.get("GITHUB_TOKEN") or None)`.
- Outputs are written to a temporary directory and moved into `--out` only after all three are written, so a failed build leaves `--out` untouched.
- `SourceError` from the build: exit code 1, the error on stderr, nothing written.
- Success: exit code 0 and one stdout line: `<n> mods, <n> items, <n> unlisted`.

- [ ] **Step 1: Write the failing tests** in `tests/test_cli.py`

```python
def test_build_writes_three_files(tmp_path)                 # FakeSource; index.json, index.sqlite, unlisted.json exist; exit 0
def test_topic_from_environment(tmp_path, monkeypatch)
def test_flag_overrides_environment(tmp_path, monkeypatch)  # index.json topic == flag value
def test_missing_topic_exits_2_with_setup_instructions(tmp_path, monkeypatch, capsys)   # "Settings > Secrets and variables" in stderr
def test_empty_topic_variable_counts_as_missing(tmp_path, monkeypatch)
def test_invalid_topic_exits_2(tmp_path)                    # "Has Spaces"
def test_previous_directory_is_used(tmp_path)               # second run downloads nothing
def test_discovery_failure_exits_1_and_leaves_out_untouched(tmp_path)   # existing file in --out unchanged
def test_summary_line(tmp_path, capsys)                     # "1 mods, 3 items, 0 unlisted"
```

- [ ] **Step 2: Run to verify they fail**

Run: `uv run pytest tests/test_cli.py -q`. Expected: import errors.

- [ ] **Step 3: Implement `__main__.py`**

- [ ] **Step 4: Run to verify they pass**

Run: `uv run pytest -q`. Expected: all pass.

- [ ] **Step 5: Write the workflow** `.github/workflows/build-catalogue.yml`

```yaml
name: Build catalogue
on:
  schedule:
    - cron: "17 4 * * *"
  workflow_dispatch:
permissions:
  contents: write
  pages: write
  id-token: write
concurrency:
  group: build-catalogue
  cancel-in-progress: false
jobs:
  build:
    runs-on: ubuntu-latest
    environment:
      name: github-pages
      url: ${{ steps.deploy.outputs.page_url }}
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v5
      - name: Fetch previous catalogue data
        run: |
          if git ls-remote --exit-code --heads origin catalogue-data; then
            git fetch origin catalogue-data
            git worktree add -B catalogue-data data FETCH_HEAD
          else
            git worktree add --orphan -b catalogue-data data
          fi
      - name: Build
        env:
          MOD_TOPIC: ${{ vars.MOD_TOPIC }}
          GITHUB_TOKEN: ${{ github.token }}
        run: uv run python -m openmodcatalogue build --previous data --out site
      - name: Record catalogue data
        run: |
          cp site/index.json site/unlisted.json data/
          cd data
          git config user.name "github-actions[bot]"
          git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
          git add index.json unlisted.json
          git commit -m "Catalogue build $(date -u +%Y-%m-%d)"
          git push origin catalogue-data
      - uses: actions/configure-pages@v5
      - uses: actions/upload-pages-artifact@v3
        with:
          path: site
      - id: deploy
        uses: actions/deploy-pages@v4
```

If a newer major version of any of these actions is current when this is built, use it.

- [ ] **Step 6: Check the workflow parses**

Run: `uvx --from pyyaml python -c "import yaml; yaml.safe_load(open('.github/workflows/build-catalogue.yml')); print('ok')"`. Expected: `ok`. If `actionlint` is installed, also run `actionlint` and expect no output. The workflow can only be proven on GitHub; say so in the hand-back rather than claiming it works.

- [ ] **Step 7: Write the docs**

- `README.md`: what OpenModCatalogue is in three sentences; how it works (the five-stage pipeline); the listing rules; links to the three docs; how to run locally (`uv sync`, `uv run python -m openmodcatalogue build --topic <topic> --out site`, `uv run pytest`); the agreed follow-up list from the spec.
- `docs/manifest.md`: for mod authors. How to get listed (topic, release, one `.mod.zip` asset, manifest at the zip root, not inside a folder); the example, with a note that `docs/examples/mod-manifest.json` is the checked copy; a table of every field (required or optional, type, rule); how kinds and `attributes` work; every unlisted reason code with what it means and how to fix it; where to find `unlisted.json`.
- `docs/index-format.md`: for consumers. The three published files; every key of `index.json` and `unlisted.json`; the SQLite tables with example queries (all items of a kind, full-text search, `json_extract` on an attribute); which fields may be `null`; what `stale_since` means; verifying a download against `sha256`.
- `docs/running-your-own.md`: create your copy of the repository; set the `MOD_TOPIC` variable (the same path as the error message); enable Pages with source "GitHub Actions"; run the workflow once by hand; where the files appear; the `catalogue-data` branch and why not to delete it; the 1,000-repository limit.

No doc names a specific game.

- [ ] **Step 8: Check docs and code for game-specific names, and run everything**

Run: `grep -rniE "dauntless|bridge commander|star trek" --exclude-dir=.git --exclude-dir=.venv --exclude-dir=superpowers . ; uv run pytest -q`. Expected: no grep matches; all tests pass.

- [ ] **Step 9: Try it for real, read-only**

Run: `uv run python -m openmodcatalogue build --topic openmodcatalogue-smoke-test --out /tmp/omc-site` (in the session scratchpad directory if one is given). Expected: exit 0 and `0 mods, 0 items, 0 unlisted`, proving the live search call works unauthenticated. Report the actual output.

- [ ] **Step 10: Commit**

```bash
git add -A
git commit -m "feat: command line, scheduled workflow and docs"
```
