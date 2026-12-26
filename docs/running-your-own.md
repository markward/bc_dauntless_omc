# Running your own catalogue

A copy of this repository builds a catalogue for any game. You need a GitHub
account. GitHub Pages on a free account needs the repository to be public.

## 1. Create your copy

Either fork this repository on GitHub, or create an empty repository and push a
clone of this one to it. The workflow must be on the repository's default
branch.

In a fork, GitHub leaves workflows switched off: open the **Actions** tab,
enable them, and check that the **Build catalogue** workflow is enabled too.

## 2. Choose the topic

Pick the topic your mods will carry, for example `my-game-mod`: up to 50
lowercase letters, digits and hyphens, starting with a letter or digit.

In your repository on GitHub, open **Settings > Secrets and variables >
Actions > Variables** and add a variable named `MOD_TOPIC` whose value is that
topic.

This is the only setting. It is not copied when a repository is forked or
cloned, so every copy sets its own; without it the build stops with a message
saying so.

## 3. Turn on Pages

Open **Settings > Pages** and, under "Build and deployment", set **Source** to
**GitHub Actions**.

## 4. Run it once

Open the **Actions** tab, choose **Build catalogue**, and press **Run
workflow**. The log of the "Build" step ends with a count such as
`0 mods, 0 items, 0 unlisted`. After that it runs daily at 04:17 UTC (GitHub
may start scheduled runs late).

GitHub switches off scheduled workflows in a public repository that has had no
activity for 60 days. If the catalogue stops updating, check the **Actions**
tab.

## 5. Find the files

They are published to your Pages site, normally at:

- `https://<account>.github.io/<repository>/index.json`
- `https://<account>.github.io/<repository>/index.sqlite`
- `https://<account>.github.io/<repository>/unlisted.json`

The root of the site, `https://<account>.github.io/<repository>/`, is a web page
that lists the mods, with search, a filter by kind, and a second tab showing
the repositories that are not listed and why. To see it for a local build,
serve the output folder (for example `python -m http.server --directory site`)
and open the address it prints; opening the file directly does not work,
because browsers will not let a page on disk load the data files.

See [the published files](index-format.md) for their contents, and send mod
authors to [getting your mod listed](manifest.md) together with your topic.

## The `catalogue-data` branch

The first run creates a branch called `catalogue-data` holding `index.json` and
`unlisted.json`, and each build commits to it. **Do not delete it.** It is how
a build remembers the last one:

- unchanged releases are not read again, except possibly once after a build
  where the repository could not be reached (reading a release can add to the
  mod's public download count);
- a mod whose repository cannot be reached keeps its entry for up to 14 days.

It also gives a daily history of the catalogue. Do not add a branch rule that
stops the workflow pushing to it.

## Limits to know about

These are GitHub's, as documented at the time of writing; check its
documentation for the current figures.

| What | Limit | What it means here |
| --- | --- | --- |
| A file pushed to a repository | Blocked above 100 MiB, warned above 50 MiB | `index.json` is committed to `catalogue-data` on every build, so it must stay under 100 MiB. The limits on a manifest's contents exist to keep it far below that. |
| A published Pages site | 1 GB | The three data files and the page together. |
| Pages bandwidth | 100 GB a month (a soft limit) | Every reader of the catalogue downloads the index. |
| A Pages deployment | Times out after 10 minutes | The deploy job has the same limit. |
| API requests with the workflow's token | 1,000 an hour for the repository | A build makes one API request per mod, plus a few for the search. |
| A release file | 2 GiB | The largest mod an author can attach. |

The catalogue's own limits on mods are listed in
[getting your mod listed](manifest.md#limits).

## The 1,000-repository limit

A GitHub search returns at most 1,000 repositories. If more carry your topic,
the build fails with an error rather than publish part of the list, and the
last published files stay in place. This version has no way round the limit.

The workflow's own GitHub token also has an hourly request limit of about
1,000, and each repository takes at least one request. A topic close to the
search limit can therefore see some repositories reported as `fetch-failed`.
