# OpenModCatalogue: design

**Date:** 2026-12-26
**Status:** approved 2026-12-26

## Intent

A small, standalone codebase that builds a catalogue of game mods by crawling
public code hosts. Mods live in their authors' own repositories. A scheduled
GitHub Action finds them by topic, reads a manifest from each mod's latest
release, and publishes a static index that a game (or anything else) downloads
and searches locally.

It exists so that:

- people can clone the catalogue without cloning any game's code;
- nobody decides what gets listed: inclusion is mechanical, and anyone can run
  their own copy;
- the same code serves any game. Nothing in the code or docs names a specific
  game. The owner of a copy sets one repository variable and gets a catalogue
  for their game.

## Goals

- Crawl GitHub for repositories carrying one configured topic.
- List a mod when its latest release meets fixed, documented rules.
- Publish an index that can be queried by kind (ships separately from bridges,
  and so on), in both SQLite and JSON.
- Run entirely on GitHub Actions and GitHub Pages: no server.
- Keep host-specific code behind one interface so further hosts (Codeberg
  first) can be added as one new module.
- Document the manifest with a worked example.

## Non-goals (first version)

- Player feedback: discussions, reactions, comments.
- A shared release Action or packager for mod authors.
- Any host other than GitHub.
- A browsable web page for the catalogue.
- Pre-release ("beta") listings.
- Hosts with no topic search (Bitbucket). No hand-kept list of repo URLs.
- Date-sliced search to get past GitHub's 1,000-results-per-query cap. The
  crawler detects the cap and fails loudly instead of silently truncating.

## Agreed follow-up work

These four are the agreed list for after the first version, each to be
designed separately:

1. Player feedback through GitHub Discussions: one discussion per mod, with
   reaction and comment counts carried into the index. **Done**
   ([design](2026-12-26-discussions-design.md)).
2. A shared release Action mod authors use to build and publish their
   `.mod.zip`. **Done** (`actions/release-mod`).
3. Codeberg as a second source.
4. A browsable web page for the catalogue.

The first version must not make any of them harder: optional per-mod fields
can be added to the index without a format break, and sources stay behind
one interface.

## Anti-goals

- Any step where a person approves or removes a listing.
- Game-specific names, kinds or fields anywhere in code, schema or docs.
- Optional host features becoming required: a host with no star counts or no
  download counts must still be listable.

## Constraints

- The project is called **OpenModCatalogue**. The importable Python package
  is `openmodcatalogue` (lowercase, as Python convention requires), and the
  command is `python -m openmodcatalogue`.

- One repository variable only: `MOD_TOPIC` (for example `my-game-mod`).
  Everything else has a fixed convention or a default in the workflow file.
- Repository variables are not copied by clone or fork, so a missing
  `MOD_TOPIC` must stop the run with a message that says how to set it.
- Python 3.12+, managed with `uv`. Runtime dependency: `jsonschema` only.
  HTTP through the standard library. Tests with `pytest`, never touching the
  network.

## Approaches considered

1. **SQLite only.** Query by kind and full-text search for free, native to
   Python. But binary: awkward for web pages and other languages, and
   snapshots can't be compared in git.
2. **JSON only.** Readable everywhere and diffs cleanly, but every consumer
   writes its own search.
3. **Both from one build (chosen).** Entries are built once in memory, then
   written as `index.sqlite` and `index.json`. Chosen because the consumer is
   no longer assumed to be Python, at the cost of one extra writer and a test
   that the two agree.

## Conventions a mod must follow

A repository is **listed** when all of these hold:

1. It is public and carries the configured topic.
2. It has a `mod-manifest.json` holding a JSON object at the top level of its
   default branch (added 2026-12-26, see "Reading less" below).
3. Its latest published, non-pre-release release has exactly one asset whose
   name ends in `.mod.zip`.
4. That zip has `mod-manifest.json` at its root.
5. That manifest is valid against the schema below.

A repository that has the topic but fails any rule goes into `unlisted.json`
with a machine-readable reason code and a one-line message, so authors can see
why their mod is missing.

## The manifest (`mod-manifest.json`, format 1)

```json
{
  "format": 1,
  "id": "example-cruiser-pack",
  "name": "Example Cruiser Pack",
  "version": "1.2.0",
  "description": "Two cruisers and a skirmish scenario.",
  "authors": ["A. Modder"],
  "license": "CC-BY-4.0",
  "game_version": ">=0.9",
  "depends": ["github:someone/shared-weapons"],
  "items": [
    { "kind": "ship", "id": "cruiser-early", "title": "Cruiser (early)",
      "attributes": { "era": [2245, 2270], "faction": "Alliance", "role": "cruiser" } },
    { "kind": "ship", "id": "cruiser-refit", "title": "Cruiser (refit)",
      "attributes": { "era": [2270, 2290], "faction": "Alliance", "role": "cruiser" } },
    { "kind": "scenario", "id": "border-skirmish", "title": "Border Skirmish" }
  ]
}
```

- **Required:** `format` (must be `1`), `id`, `name`, `version`, `items`
  (at least one).
- **Optional:** `description`, `authors`, `license`, `homepage`,
  `game_version`, `depends`.
- **Items** carry `kind`, `id`, `title` (required) and `attributes`
  (optional). `kind` and both `id` fields are lowercase letters, digits and
  hyphens.
- **Kinds are free text to the catalogue.** Each game decides which kinds it
  understands. A mod's kinds are the distinct kinds of its items; there is no
  separate top-level `kinds` field to disagree with them.
- **`attributes`** is a free-form object whose values are strings, numbers,
  booleans, or arrays of those. The catalogue stores it without interpreting
  it. This is where game-specific fields (era, faction, role) go.
- **`game_version` and `version`** are stored as written and never
  interpreted.
- **`depends`** entries are `<source>:<owner>/<repo>`.
- **Strict:** unknown keys at the top level or on an item are rejected. Only
  `attributes` is open.
- The schema lives in one file, `schema/mod-manifest.schema.json`, which is
  both what the code validates against and what the docs point authors to.

A mod's identity in the catalogue is `<source>:<owner>/<repo>`, never the
manifest `id`, because anyone can claim any `id`.

## How a build runs

```
discover repos by topic  ->  latest release per repo  ->  manifest per release
        ->  build entries  ->  write index.json, index.sqlite, unlisted.json
```

1. Read the topic from `--topic` or the `MOD_TOPIC` environment variable.
2. Ask each enabled source for repositories with that topic. If the host
   reports more results than it will return, stop with an error.
3. For each repository, fetch the latest release and its assets.
4. Get the manifest. To read it the zip must be downloaded, and on GitHub
   every download adds one to the public counter. So the build reuses the
   previous index: if the asset is unchanged since last time (same release
   tag, asset name, size and upload time), the stored manifest and checksum
   are reused and nothing is downloaded. The same applies to a release that
   failed the rules: `unlisted.json` records the asset's fingerprint, and an
   unchanged failing asset keeps its previous reason without a new download.
   Each release is therefore downloaded once per catalogue, whether it
   passes or fails.
5. When a download is needed, stream it to a temporary file, compute its
   SHA-256, and read only `mod-manifest.json` (refusing a manifest larger than
   1 MB uncompressed).
6. Validate. Valid mods become entries; everything else goes to the unlisted
   list with its reason.
7. Write the three output files with stable ordering, so two builds of the
   same data are byte-identical apart from the timestamp.

A failure on one repository never fails the build. There are three cases:

- **The release itself is wrong** (no matching asset, unreadable zip, missing
  or invalid manifest). This is a rule failure: the repository goes to the
  unlisted list and is not in the index, even if an older release was listed.
- **The host could not be reached** (network or server error after retries).
  The repository goes to the unlisted list with reason `fetch-failed`. Its
  previous entry, if any, stays in the index with a `stale_since` date, and
  is dropped once it has been stale for 14 days.
- **The catalogue itself hit an unexpected error** on that repository. The
  repository goes to the unlisted list with reason `internal-error` and is not
  in the index. When the release file was already known, it is remembered and
  not downloaded again until the author publishes a changed file. (Added
  after the final review, 2026-12-26.)

**Forks are listed** like any other repository (the GitHub search asks for
them explicitly), and each mod records a `fork` flag so consumers can tell
near-duplicates apart.

### Reading less (added 2026-12-26)

Downloading every release in full does not scale: hundreds of mods at 100 MB
each is tens of gigabytes on a first run. Two changes cut that down.

- **A gate in the repository.** On every build, a repository must have a
  `mod-manifest.json` holding a JSON object at the top level of its default
  branch before its release is looked at. Only its presence and form are
  checked, so an author may complete it when building the release. One small request, outside the host's API quota,
  turns away repositories that carry the topic by accident. A repository
  with no such file is ignored altogether and appears in neither list; one
  whose file is empty or not a JSON object is unlisted as `invalid-manifest`
  with a message beginning "in the repository:". This copy is only a gate: nothing from it is stored, so it
  may be ahead of the latest release. A listed mod whose repository loses
  the file is delisted on the next build; if the host cannot be reached for
  the check, the mod is kept as stale like any other host failure.
- **Reading part of the zip.** A zip's table of contents is at its end. When
  the host reports the asset's SHA-256 and can serve part of a file, the
  build fetches only the blocks holding the table of contents and the
  manifest, and takes the checksum from the host. If the host offers neither,
  or more than 8 MiB of the file would be needed, it downloads the whole file
  as before.

Sources gain two methods for this: `read_file(repo, path, max_bytes)` and
`read_range(asset, start, end)`; assets gain an optional `sha256`.

Measured 2026-12-26 on a public test mod: five partial requests in quick
succession raised the asset's download count by at most one (others could
also have fetched the file, so the true figure may be zero). That is no worse
than the one count a full download cost, and is accepted.

### Limits (added 2026-12-26)

- A manifest may hold at most 1,000 items, with length limits on its text
  fields, lists and attributes (in the schema). With the 1 MB cap on the file
  these keep `index.json` far below the 100 MiB at which the host blocks a
  pushed file.
- A release file that cannot be read in part is fetched whole only up to
  1 GiB; a larger one is unlisted as `asset-too-large` and remembered.

## Output

Published to GitHub Pages:

- **`index.json`**: `format`, `generated_at`, `topic`, a `kinds` summary
  (kind to item count), `mods` and `items`.
- **`index.sqlite`**: the same data. Tables `meta`, `mods`, `items` (with an
  index on `kind`), and a full-text table over mod name, description, item
  title and authors.
- **`unlisted.json`**: repositories with the topic that are not listed, with
  reasons.

Each **mod** records: identity, source, repository URL, manifest fields,
release tag and publish date, asset name, download URL, size, SHA-256, and
the optional popularity fields `stars` and `downloads` (`null` when the host
doesn't provide them), plus last-pushed date, `archived` and `fork` flags, and `stale_since`
(normally `null`).

Each **item** records: its mod's identity, `kind`, `id`, `title`, and
`attributes` (a JSON object; in SQLite a JSON text column that consumers can
query with SQLite's JSON functions).

The index format is documented in `docs/index-format.md` and carries its own
`format` number, separate from the manifest's.

## Sources

`openmodcatalogue/sources/base.py` defines the interface every host implements:

- `name` (for example `"github"`);
- `discover(topic)`: yields repository records (owner, name, URL, optional
  stars, pushed date, archived and fork flags);
- `latest_release(repo)`: returns the release with its assets (name, size,
  download URL, upload time, optional download count), or nothing;
- `download(asset, path)`.

Everything outside `sources/` works only with those records and never names a
host. Optional numbers are `None` when a host lacks them. Later features such
as feedback will be separate optional capabilities a source may or may not
offer, not additions to this required interface.

`openmodcatalogue/sources/github.py` is the only implementation in the first
version. It uses the REST API, authenticates with a token from the
`GITHUB_TOKEN` environment variable when present, works without one at the
lower anonymous rate limit, and backs off when rate-limited.

## Layout

```
openmodcatalogue/
  __main__.py        command line: python -m openmodcatalogue build ...
  build.py           the pipeline above
  manifest.py        load and validate a manifest
  model.py           Mod, Item, Unlisted, RepoRecord, Release, Asset
  writers.py         index.json, index.sqlite, unlisted.json
  sources/base.py    the source interface
  sources/github.py  GitHub
schema/mod-manifest.schema.json
docs/manifest.md        the manifest, with the example above, and how to get listed
docs/index-format.md    what the published files contain
docs/running-your-own.md  clone, set MOD_TOPIC, enable Pages
.github/workflows/build-catalogue.yml
tests/
README.md
```

## The workflow

`build-catalogue.yml` runs daily and on manual trigger:

1. Check out the code, and the `catalogue-data` branch if it exists.
2. Run the build with `MOD_TOPIC` from the repository variable, passing the
   previous `index.json` and `unlisted.json` from that branch.
3. Commit the new `index.json` and `unlisted.json` to `catalogue-data`. This
   gives the build its memory between runs and leaves a daily history from
   which download trends can be worked out later.
4. Deploy all three files to GitHub Pages.

## Testing

- Manifest validation: the documented example passes; each rule has a failing
  case.
- The pipeline runs against a fake in-memory source: listed, each unlisted
  reason, reuse of an unchanged asset without a download, reuse of an
  unchanged failing asset without a download, a host failure keeping the
  previous entry as stale and dropping it after 14 days.
- The GitHub source is tested against saved API responses.
- The JSON and SQLite outputs are checked against each other, and the
  per-kind query is tested directly.
- The documented example manifest in `docs/manifest.md` is the same file the
  tests load, so the docs can't drift from the schema.

## Left to the builder

- Exact reason codes for the unlisted list.
- Retry counts and back-off timings.
- SQLite column types and the full-text table's exact shape.
- Wording of the three docs pages and the README.

## Open, not blocking the build

- The licence for this repository.
- Which GitHub account or organisation hosts it, and its public name.
