# Release Action: design

Status: draft for approval, 2026-12-26.

Follow-up 2 of the [catalogue design](2026-12-26-mod-catalogue-design.md).

## Intent

A mod author should be able to publish a release the catalogue will list
without knowing the listing rules. Today they must zip by hand, put the
manifest at the zip root, name the file correctly and attach it to a release;
any slip shows up a day later in `unlisted.json`, or not at all.

This adds an action, shipped in the catalogue repository, that an author's
workflow calls as one step. It checks the manifest with the catalogue's own
code, builds the zip, and publishes the release. A mistake fails the author's
own workflow run, at once, with the catalogue's own message.

Because it ships in this repository, anyone who copies the catalogue for
another game gets the action too.

## Goals

- One step in an author's workflow publishes a listable release.
- A manifest the catalogue would refuse fails the run, with the same message
  the catalogue would give.
- Bumping `version` in `mod-manifest.json` and pushing is the whole release
  process. A push that does not change `version` publishes nothing.
- An author with a build step of their own (compiling, converting assets) can
  run it before the action.

## Non-goals

- Using the action is never required. Hand-made releases are listed exactly as
  before.
- No change to the manifest format, the listing rules or the index.
- No check that the repository carries the catalogue's topic: the action does
  not know which catalogue the author is aiming at.
- No in-game packager, no pre-release ("beta") releases, no signing.
- No hosts other than GitHub.

## Anti-goals

- A release the action publishes that the catalogue then refuses. Whatever the
  action accepts, the catalogue must accept; they share one validator.
- Publishing over, changing or deleting an existing release or tag.
- Anything that runs text from the manifest or the inputs as shell code.

## Approaches

1. **An action in this repository that authors call as one step (chosen).**
   The author keeps a ten-line workflow and may add steps before ours. Fixes
   reach authors when they move their pin.
2. **A complete reusable workflow.** Shorter for the author, but they cannot
   add steps before the packaging, which shuts out any mod with a build step.
3. **A template workflow authors copy.** No dependency on this repository, but
   every copy drifts and fixes never reach existing mods.

Chosen by the owner on 2026-12-26.

## What the author writes

```yaml
name: Release mod
on:
  push:
    branches: [main]
  workflow_dispatch:
permissions:
  contents: write
jobs:
  release:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@<commit>
      - uses: <catalogue-owner>/<catalogue-repo>/actions/release-mod@<commit>
```

The docs tell authors to pin the action to a full commit, not a branch or tag:
a compromised action could otherwise put its own code in every mod's next
release.

## The action

It lives at `actions/release-mod/action.yml` and is a composite action (a list
of steps that run inside the author's job), for Linux runners.

### Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `root` | `.` | The mod's folder, relative to the repository root: it holds `mod-manifest.json`, and its contents become the contents of the zip. Set it when a build step writes the finished mod somewhere such as `dist/`. |
| `include` | empty | Paths to put in the zip, one per line, relative to `root`. Each is a file or a directory (taken whole), stored under the same relative path. Empty means everything in `root`. |
| `dry-run` | `false` | Build and check the zip but publish nothing. |
| `token` | the workflow's own token | Used to look for and create the release. |

### Outputs

| Output | Meaning |
| --- | --- |
| `released` | `true` if a release was published by this run, otherwise `false`. |
| `tag` | The tag for this version, `v<version>`. |
| `asset` | Path of the zip that was built. |

### What it does, in order

1. **Read and check the manifest.** `mod-manifest.json` in `root` must pass the catalogue's validator (the same function the build uses for
   the manifest inside a zip). A failure stops the run with the catalogue's
   reason code and message. When `root` is not the repository root, the
   repository root must also hold a `mod-manifest.json` containing a JSON
   object, because the catalogue only counts a repository as a mod while it
   has one there; if it does not, the run stops and says so.
2. **Check the version can name a release.** The catalogue lets `version` be
   any text; a tag and a file name cannot. The action requires `version` to be
   1 to 100 characters from letters, digits, `.`, `_`, `+` and `-`, starting
   with a letter or digit, and `v<version>` must be a name git accepts for a
   tag (`git check-ref-format`, which refuses for example `1..0` and
   `1.0.lock`). Otherwise it stops and says so. This rule is the
   action's alone; the catalogue's rules do not change.
3. **Build the zip** at `<runner temp>/<id>-<version>.mod.zip`:
   - `mod-manifest.json` is always included, at the zip root.
   - With `include` empty: every file in `root` except `.git/` and
     `.github/`. With `include` set: only those paths, plus the manifest.
   - A `root` or an `include` path that does not exist, or that leads outside
     the repository, stops the run. Symbolic links are not followed and not
     stored; the run prints which were skipped.
   - Normal (deflate) compression. The manifest is written last, so it sits
     next to the zip's table of contents and the catalogue's partial read
     takes one request.
4. **Read the zip back** with the catalogue's zip reader and confirm it yields
   the same manifest, reading it the way the catalogue does (in parts, within
   the same budget), so a zip the catalogue could not read is caught here.
   Stop if the zip is over 2 GiB, GitHub's limit for a release file.
5. **Publish**, unless `dry-run` is true:
   - The run must be on the repository's default branch. On any other branch
     the action stops before publishing and says so, so a manual run cannot
     publish unmerged work as the latest release.
   - The tag is `v<version>`.
   - **Already released:** a published release exists whose tag is
     `v<version>` or `<version>` (the second covers releases made by hand
     before adopting the action). Publish nothing, report `released=false`,
     and print a notice: "version X is already released; change `version` in
     mod-manifest.json to publish again". The run succeeds.
   - **Left over from a failed run:** a tag `v<version>` with no release, or a
     draft release for it. If the tag points at the commit being built, or
     there is only a draft, the action removes the draft if any and publishes
     the release on that tag. If the tag points at a different commit, the
     run fails and tells the author to delete the tag or change the version.
     The action never moves or deletes a tag.
   - **Otherwise** create a release named `<name> <version>` with tag
     `v<version>` at the commit being built, not a draft and not a
     pre-release, with the zip as its only file. Release notes are GitHub's
     generated notes.

Every value that comes from the manifest or the inputs reaches shell steps
through environment variables, never by being pasted into a script.

### How it runs the catalogue's code

GitHub downloads the whole catalogue repository at the pinned commit to run
the action, so the action has the catalogue's package and lock file beside it.
It installs `uv` (the same pinned `setup-uv` commit the catalogue's workflows
use) and runs the package from that checkout with the locked dependencies
(`uv run --locked --directory <the action's checkout>`, passing the author's
folder as an absolute `--root`), so nothing in the author's repository can
stand in for the catalogue's code.

The packaging logic is ordinary Python in the package, reached through a new
command:

```
python -m openmodcatalogue package --repo DIR --root DIR --out DIR [--include PATH ...]
```

It does steps 1 to 4, prints the zip's path, and exits `0`, or `1` with the
message on a refusal. The action's YAML then does step 5 with the `gh` tool
already on the runner. Keeping the logic in Python means it is covered by the
ordinary tests.

## Constraints

- Python 3.12+, standard library plus `jsonschema`, as now. No new runtime
  dependency.
- Third-party actions are pinned to a commit, as in the existing workflows.
- The validator and zip reader are reused, not copied.
- The action must not depend on which game or topic the catalogue serves.

## Testing

- Unit tests for `package`: a valid mod; each refusal (missing manifest,
  invalid manifest, version that cannot name a release, missing or escaping
  `root` or `include` path, `root` set with no manifest at the repository
  root); `.git/` and `.github/` left out; `include` narrowing;
  symbolic links skipped; manifest last in the zip; the zip passes the
  catalogue's own reader.
- The catalogue's `tests.yml` gains a job that runs the action from the same
  commit with `dry-run: true` against a small fixture mod in the repository,
  (`root` pointing at it) and checks `released` is `false` and the zip exists.
- One live check: the example mod repository adopts the action, its version is
  bumped, and the catalogue lists the new version on its next build. This
  means pushing a workflow and a version bump to the example mod repository.

## Documentation

- A new `docs/releasing.md`: the workflow above, the inputs, how versions
  become tags, what "already released" means, why to pin, and how to add a
  build step before the action.
- `docs/examples/release-mod.yml`: the author's workflow, ready to copy.
- `docs/manifest.md` steps 4 to 6 point to the action as the easy way, and
  keep the by-hand steps.
- `README.md` lists the action among what the repository provides.

## Left to the builder

- How `package` is split into functions and files.
- The exact wording of messages, within the plain style of the existing ones.
- How the release, tag and draft checks are made with `gh`. The publishing
  rules in step 5 are shell in the action; keep them short enough to read.
- The fixture mod's contents.
