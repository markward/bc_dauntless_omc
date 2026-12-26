# Getting your mod listed

A catalogue finds mods by itself. There is nothing to submit and nobody to ask.

## Steps

1. Put your mod in a public GitHub repository.
2. Add the catalogue's **topic** to the repository (on the repository's main
   page, the gear next to "About"). Whoever runs the catalogue tells you the
   topic.
3. Write a `mod-manifest.json` (below) and commit it at the top level of the
   repository's default branch, and keep it there. The catalogue checks for
   it on every build, before it looks at your releases: if it is removed,
   your mod is delisted. That copy only has to exist and be a JSON object,
   so it can be a template you complete when you build the zip; the copy
   inside the zip is the one that must be complete and valid.

Then publish a release with your mod attached, either way below.

### The easy way: the release action

Add [this workflow](examples/release-mod.yml) to your repository. It checks your
manifest, builds the zip and publishes the release whenever you change
`version` and push. See [Releasing with the action](releasing.md).

### By hand

4. Zip your mod with `mod-manifest.json` **at the root of the zip, not inside a
   folder**. Zip the folder's contents, not the folder. Use normal zip
   compression (deflate), with no password.
5. Name the file so that it ends in `.mod.zip`, for example
   `my-mod-1.0.0.mod.zip`. The ending is case-sensitive.
6. Publish a release and attach that file. The release must not be a draft or a
   pre-release, and must have exactly one `.mod.zip` file.

### After publishing

Your mod appears after the catalogue's next build, normally within a day. The
catalogue reads the release GitHub marks as "Latest". If that release breaks a
rule, the mod is removed from the list, even if an earlier release was fine.

## Feedback on your mod

A catalogue may collect feedback. If it does, your mod gets a discussion in the
**catalogue's** repository, not yours, normally after a build or a few. Players
react and comment there with their GitHub accounts; follow the discussion link
on your mod's entry. You do not need to do anything, and the discussion is
moderated by whoever runs the catalogue. Reactions have no effect on whether
your mod is listed.

The discussion is tied to your repository's name: if you rename or move the
repository, the mod gets a new one.

## Example manifest

A copy of this file that is checked by the tests is in
[`examples/mod-manifest.json`](examples/mod-manifest.json).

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

## Fields

The machine-readable rules are in
[`schema/mod-manifest.schema.json`](../schema/mod-manifest.schema.json).

A **slug** is lowercase letters `a`-`z` and digits, in groups joined by single
hyphens: `border-skirmish` is a slug; `Border_Skirmish`, `-skirmish` and
`border--skirmish` are not.

### Top level

| Field | Required | Type | Rule |
| --- | --- | --- | --- |
| `format` | yes | number | Must be `1`. |
| `id` | yes | string | A slug, up to 100 characters. |
| `name` | yes | string | Not empty, up to 200 characters. |
| `version` | yes | string | Not empty, up to 200 characters. Stored as written, never compared. |
| `items` | yes | array | 1 to 1,000 items (see below). |
| `description` | no | string | Up to 5,000 characters. |
| `authors` | no | array of strings | Up to 50, each 1 to 200 characters. |
| `license` | no | string | Up to 200 characters. |
| `homepage` | no | string | Up to 500 characters. |
| `game_version` | no | string | Up to 100 characters. Stored as written, never interpreted. |
| `depends` | no | array of strings | Up to 100. Each is `<source>:<owner>/<repo>`, such as `github:someone/shared-weapons`, with no spaces, up to 200 characters. |

### Each item

| Field | Required | Type | Rule |
| --- | --- | --- | --- |
| `kind` | yes | string | A slug, up to 100 characters. |
| `id` | yes | string | A slug, up to 100 characters. No two items may have the same `kind` and `id`. |
| `title` | yes | string | Not empty, up to 200 characters. |
| `attributes` | no | object | Up to 50 keys, each up to 100 characters. Each value is a string (up to 1,000 characters), number, boolean, or an array of up to 100 of those. No `null` and no nested objects. |

No other keys are allowed at the top level or on an item. A misspelt field name
makes the manifest invalid. Only `attributes` accepts keys of your choosing.

The manifest must be UTF-8 JSON and no larger than 1 MB (1,048,576 bytes)
uncompressed.

The catalogue identifies your mod by its repository
(`github:<owner>/<repo>`), not by `id`.

## Limits

| What | Limit |
| --- | --- |
| The manifest file | 1 MB (1,048,576 bytes) uncompressed |
| Items in one mod | 1,000 |
| Text fields, list lengths and attributes | As given in the field tables above |
| The `.mod.zip` file | 2 GiB, which is GitHub's limit for a release file |

The catalogue normally reads only the part of your zip that holds the
manifest, so the zip's size does not matter to it. The exception is a file
that cannot be read in part, which is fetched whole and must then be no larger
than 1 GiB (reason `asset-too-large`).

## Kinds and attributes

A mod is a bundle of **items**, each with a `kind` such as `ship` or
`scenario`. The catalogue accepts any slug as a kind and lets people search by
it. Which kinds mean something is up to the game, so use the ones your game's
community has agreed on. A mod's kinds are those of its items; there is no
separate list.

`attributes` is for details particular to the game, such as `faction` or
`role` in the example. The catalogue stores them without interpreting them.

## Why is my mod missing?

First check that `mod-manifest.json` is committed at the top level of your
repository's default branch. A repository without it is not treated as a mod
at all: it is ignored, and appears in neither list.

If the file is there, look for your repository in the catalogue's `unlisted.json`. It is published
next to `index.json`, at an address like
`https://<account>.github.io/<catalogue-repository>/unlisted.json`. Each entry
has a `reason` code and a `message` with the detail.

| Reason | What it means | How to fix it |
| --- | --- | --- |
| `no-release` | The repository has no published release. Drafts and pre-releases do not count. | Publish a full release. |
| `no-asset` | The latest release has no file ending in `.mod.zip`. | Attach your mod zip to the release. The automatic "Source code" archives do not count. |
| `multiple-assets` | The latest release has more than one `.mod.zip` file. | Keep only one. |
| `bad-zip` | The zip cannot be read: it is damaged or password-protected, or the manifest uses an unsupported compression method. | Make the zip again with normal (deflate) compression and upload it. |
| `no-manifest` | There is no `mod-manifest.json` at the root of the zip. | Zip the folder's contents, not the folder, and check the file name. |
| `asset-too-large` | The `.mod.zip` is over 1 GiB and could not be read in part. This can happen to a file uploaded before GitHub began recording checksums for release files. | Upload the file again, as a new release or in place of the old file, or make it smaller. |
| `manifest-too-large` | The manifest is over 1 MB uncompressed. If the message begins "in the repository:", it is the copy committed to your repository. | Make it smaller. |
| `invalid-manifest` | The manifest is not valid UTF-8 JSON, or breaks a field rule. The message says where. If it begins "in the repository:", the copy committed to your repository is empty or is not a JSON object; otherwise the problem is in the zip. | Correct the manifest. For the repository's copy, commit the fix. For the zip's, zip again and upload. |
| `fetch-failed` | GitHub could not be reached, or gave an unusable answer, while reading your repository. | Usually nothing: the next build tries again. |
| `internal-error` | The catalogue hit an unexpected problem reading this release. | Publish a new release, and report it to whoever runs the catalogue. |

For `bad-zip`, `no-manifest`, `asset-too-large`, `manifest-too-large` and `invalid-manifest`, the
catalogue remembers the file it rejected and normally does not download it
again (it may once more if your repository could not be reached in between, with
the same result). To fix the problem, upload a corrected `.mod.zip`: replace the
file on the release, or publish a new release. Editing the manifest in the
repository alone does not change what is listed: the listing always comes from
the manifest inside the zip.

The copy in the repository is only a check that the repository is a mod. It is
made on every build, so removing the file delists the mod, but its contents
are not used: it can be ahead of your latest release without any effect on the
listing.

An `internal-error` that happened while reading your mod zip is remembered in
the same way.

A repository that is not in `unlisted.json` or `index.json` was not found by
the search: check that it is public and has the right topic, and allow for the
daily build.
