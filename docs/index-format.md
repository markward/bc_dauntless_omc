# The published files

Each build publishes three data files side by side, normally at
`https://<account>.github.io/<repository>/`:

| File | Contents |
| --- | --- |
| `index.json` | The listed mods and their items. |
| `index.sqlite` | The same mods and items as a SQLite database. |
| `unlisted.json` | Mod repositories that are not listed, and why. A repository with the topic but no `mod-manifest.json` is not a mod and is left out of both files. |

It also publishes `index.html`, a web page for people that reads `index.json`
and `unlisted.json` in the browser. The page is not part of the format: build
on the data files, not on the page.

This page describes format `1`. The number changes if the layout changes in a
way that would break readers; new optional fields may appear without a change,
so ignore keys you do not know. It is separate from the manifest's `format`.

Most text here was written by mod authors and is not checked beyond the
[manifest rules](manifest.md). Treat it as untrusted: for example, `homepage`
need not be a web address.

## `index.json`

| Key | Type | Meaning |
| --- | --- | --- |
| `format` | number | `1`. |
| `generated_at` | string | When the build ran, in UTC: `2026-01-31T04:17:00Z`. |
| `topic` | string | The topic searched for. |
| `kinds` | object | Each item kind and how many items have it. |
| `mods` | array | One object per mod, ordered by `identity`. |
| `items` | array | One object per item, ordered by `mod`, `kind`, `id`. |

### A mod

| Key | Type | Meaning |
| --- | --- | --- |
| `identity` | string | `<source>:<owner>/<repo>`. The unique key of a mod. |
| `source` | string | The code host, such as `github`. |
| `repo_url` | string | The repository's web page. |
| `id` | string | From the manifest. Not unique across mods. |
| `name` | string | From the manifest. |
| `version` | string | From the manifest. |
| `description` | string or `null` | From the manifest. |
| `authors` | array of strings | From the manifest; may be empty. |
| `license` | string or `null` | From the manifest. |
| `homepage` | string or `null` | From the manifest. |
| `game_version` | string or `null` | From the manifest, as written. |
| `depends` | array of strings | Identities this mod says it needs; may be empty. They are not checked to exist. |
| `release_tag` | string | Tag of the release listed. |
| `published_at` | string | When that release was published. |
| `asset_name` | string | Name of the `.mod.zip` file. |
| `asset_uploaded_at` | string | When that file was last uploaded or changed. |
| `download_url` | string | Where to download it. |
| `size` | number | Its size in bytes. |
| `sha256` | string | Its SHA-256, in lowercase hexadecimal. |
| `stars` | number or `null` | Repository stars. |
| `downloads` | number or `null` | Download count of this file. |
| `pushed_at` | string or `null` | When the repository was last pushed to. |
| `archived` | boolean | The repository is archived. |
| `fork` | boolean | The repository is a fork. |
| `stale_since` | string or `null` | See below. |
| `discussion_url` | string or `null` | The mod's discussion, where players react and comment. |
| `reactions` | object or `null` | Reaction counts on that discussion. See below. |
| `comments` | number or `null` | Comments on that discussion, not counting replies to comments. |
| `had_discussion` | boolean | The mod has had a discussion. |

Only the keys marked "or `null`" can be `null`. `stars` and `downloads` are
`null` when the host does not provide them, which is not the same as zero.
`downloads` is read before the catalogue downloads a file, so the build that
first reads a file does not count its own download; later builds do.

### Feedback

`discussion_url`, `reactions` and `comments` are `null` when the catalogue does
not collect feedback, when a mod has no discussion yet, and when its discussion
was deleted. The counts are as of the last build that could read them.

`reactions` has all eight of GitHub's reactions as keys, each with a count:
`+1`, `-1`, `laugh`, `hooray`, `confused`, `heart`, `rocket` and `eyes`.

`had_discussion` stays `true` after a mod's discussion is deleted. It is how
the next build knows not to start another.

An index published by an earlier version of the catalogue has none of these
four keys.

### `stale_since`

`null` normally. A date such as `2026-01-31` means the host could not be
reached for this repository on that date and in every build since. The entry is
the last one read successfully and may be out of date. The repository also
appears in `unlisted.json` as `fetch-failed` meanwhile. Once an entry has been
stale for 14 days it is dropped from the index. A successful read sets it back
to `null`.

A repository the search no longer finds (deleted, made private, topic removed)
is dropped at once.

### An item

| Key | Type | Meaning |
| --- | --- | --- |
| `mod` | string | The `identity` of the mod it belongs to. |
| `kind` | string | What sort of thing it is. |
| `id` | string | Unique within its mod and kind. |
| `title` | string | Name to show. |
| `attributes` | object | Free-form details from the manifest; `{}` if none. |

## `unlisted.json`

The top level has `format`, `generated_at` and `topic` as above, and
`unlisted`, an array ordered by `identity`:

| Key | Type | Meaning |
| --- | --- | --- |
| `identity` | string | `<source>:<owner>/<repo>`. |
| `repo_url` | string | The repository's web page. |
| `reason` | string | A [reason code](manifest.md#why-is-my-mod-missing). |
| `message` | string | A sentence of detail. Its wording may change; use `reason` in programs. |
| `fingerprint` | object or `null` | The rejected file, so it is not read again (it may be once more after a build where the repository could not be reached). |

`fingerprint` has `tag`, `asset_name`, `size` and `uploaded_at`. It is set for
`bad-zip`, `no-manifest`, `asset-too-large`, `manifest-too-large` and
`invalid-manifest` when the
problem is in the release's zip, and for an `internal-error` that happened
while reading a file; it is `null` otherwise, including when the problem is in
the manifest committed to the repository.

## `index.sqlite`

| Table | Columns |
| --- | --- |
| `meta` | `key`, `value`. Rows: `format`, `generated_at`, `topic`. |
| `mods` | One column per mod key above, with the same name, and `liked`. |
| `items` | `mod`, `kind`, `id`, `title`, `attributes`. Indexed on `kind`. |
| `search` | Full-text (FTS5) table: `identity` (not searched), `name`, `description`, `authors`, `item_titles`. |

In `mods`, `authors` and `depends` are JSON arrays held as text, `reactions` is
a JSON object held as text, and `archived`, `fork` and `had_discussion` are `0`
or `1`. `items.attributes` is a JSON object held as text. Unlisted repositories
are not in the database.

`liked` is a score to sort by: `+1` + `heart` + `hooray` + `rocket` − `-1` −
`confused`. It can be negative, and is `null` when `reactions` is.

Mods from the best liked down, those without feedback last:

```sql
SELECT name, liked, comments, discussion_url
FROM mods
ORDER BY liked DESC NULLS LAST, name;
```

All items of a kind, with where to get them:

```sql
SELECT mods.name, items.title, mods.download_url
FROM items JOIN mods ON mods.identity = items.mod
WHERE items.kind = 'ship'
ORDER BY mods.name, items.title;
```

Full-text search over mod names, descriptions, authors and item titles, best
matches first:

```sql
SELECT mods.identity, mods.name
FROM search JOIN mods ON mods.identity = search.identity
WHERE search MATCH 'cruiser'
ORDER BY rank;
```

The text after `MATCH` is an FTS5 query, in which characters such as `-` and
`"` have a meaning. To search for what a user typed as plain words, put each
word in double quotes, doubling any quote inside it, and pass the result as a
bound parameter.

Items by an attribute:

```sql
SELECT mod, title
FROM items
WHERE kind = 'ship' AND json_extract(attributes, '$.faction') = 'Alliance';
```

Items whose array attribute covers a value, here a two-number `era` range:

```sql
SELECT mod, title
FROM items
WHERE json_extract(attributes, '$.era[0]') <= 2260
  AND json_extract(attributes, '$.era[1]') >= 2260;
```

Attribute names and their meanings are set by each game and its mod authors,
so any item may lack one.

## Verifying a download

After downloading `download_url`, compute the file's SHA-256 and compare it
with `sha256`. Do not install a file that does not match. A mismatch can also
mean the author replaced the file since the last build, in which case the next
build records the new value.

```sh
sha256sum my-mod.mod.zip        # Linux
shasum -a 256 my-mod.mod.zip    # macOS
```

```python
import hashlib

with open("my-mod.mod.zip", "rb") as file:
    matches = hashlib.file_digest(file, "sha256").hexdigest() == mod["sha256"]
```

The checksum shows that the file is the one the catalogue read. It says nothing
about whether the mod is safe.
