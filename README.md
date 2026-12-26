# OpenModCatalogue

OpenModCatalogue builds a catalogue of mods for a game by searching GitHub for
repositories that carry one agreed topic. Mods stay in their authors' own
repositories, and a daily GitHub Actions run publishes a static index (JSON and
SQLite) to GitHub Pages, with no server to look after. It is not tied to any
game: whoever runs a copy chooses the topic, and inclusion is decided by fixed
rules rather than by a person.

## How it works

1. **Discover** every repository tagged with the topic, forks included.
2. **Gate** each repository: it must have a `mod-manifest.json` holding a JSON
   object at its top level, on every build. Most repositories that carry the topic
   by accident stop here, at the cost of one small request.
3. **Fetch** the latest release of each one that remains.
4. **Read** the manifest inside the release's mod zip. Where the host allows,
   only the parts of the zip that hold the manifest are fetched (typically
   tens of kilobytes), not the whole file. A file that has not changed since the last build is not
   read again (except that it may be once more after a build where its
   repository could not be reached).
5. **Check** each manifest and build the entries.
6. **Write** `index.json`, `index.sqlite` and `unlisted.json`, plus `index.html`,
   a web page that lists the mods for people.

A copy can also collect player feedback: each listed mod gets a GitHub
Discussion in the catalogue's repository, and the index and the page show its
reaction and comment counts. It is turned on by
[enabling Discussions and adding a category](docs/running-your-own.md#player-feedback), and never
affects which mods are listed.

A problem with one repository does not stop the build. A failed search does:
nothing is published, and the last published files stay in place.

## Listing rules

A repository is listed when all of these hold:

1. It is public and carries the configured topic.
2. It has a `mod-manifest.json` holding a JSON object at the top level of its
   default branch. This is checked on every build: remove the file and the
   mod is delisted.
3. Its latest release (not a draft or pre-release) has exactly one asset whose
   name ends in `.mod.zip`.
4. That zip has `mod-manifest.json` at its root.
5. That manifest is [valid](docs/manifest.md).

What is listed always comes from the manifest inside the zip, because that is
what a player installs. The copy in the repository only shows the repository is
a mod.

A repository with the topic and a `mod-manifest.json` that fails another rule
appears in `unlisted.json` with a reason, so its author can see what to fix. A
repository with the topic but no `mod-manifest.json` is not treated as a mod:
it is ignored and appears nowhere.

If GitHub cannot be reached for one repository, its previous entry stays in the
index, marked with a `stale_since` date, and is dropped once it has been stale
for 14 days.

Forks are listed like any other repository, with a `fork` flag so that
near-duplicates can be told apart.

## Releasing a mod

The repository also provides a GitHub Action,
[`actions/release-mod`](docs/releasing.md), that mod authors add to their own
repositories. It checks the manifest with the catalogue's own code, builds the
`.mod.zip` and publishes the release. Using it is optional.

## Documentation

- [Getting your mod listed](docs/manifest.md), for mod authors
- [Releasing with the action](docs/releasing.md), for mod authors
- [The published files](docs/index-format.md), for programs that read the catalogue
- [Running your own catalogue](docs/running-your-own.md)

## Running it locally

You need [uv](https://docs.astral.sh/uv/).

```sh
uv sync
uv run python -m openmodcatalogue build --topic <topic> --out site
uv run pytest
```

- Without `--topic`, the `MOD_TOPIC` environment variable is used.
- Add `--previous site` to reuse the last build, so unchanged releases are not
  read again (one may be once more if its repository could not be reached in
  the last build). Reading a release can add to the mod's public download
  count.
- Set `GITHUB_TOKEN` for more than a handful of repositories. Without it GitHub
  allows very few requests an hour, and the repositories past that limit are
  reported as `fetch-failed`.

## Code layout

Everything specific to a code host is in `openmodcatalogue/sources/`. GitHub is
the only source so far; another one is a new module implementing the interface
in `sources/base.py`, added to the default list in `__main__.py`.

## Planned follow-up work

This is still to be designed:

1. Codeberg as a second source.

## Licence

OpenModCatalogue is licensed under the GNU General Public License, version 3.
See [LICENSE](LICENSE).
