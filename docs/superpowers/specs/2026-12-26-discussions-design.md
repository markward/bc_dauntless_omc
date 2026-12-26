# Player feedback through Discussions: design

Status: draft for approval, 2026-12-26.

Follow-up 1 of the [catalogue design](2026-12-26-mod-catalogue-design.md).

## Intent

Players should be able to react to a mod and comment on it, and anyone reading
the catalogue should see how a mod has been received, without the catalogue
running a server or holding accounts.

Each listed mod gets one GitHub Discussion in the catalogue's own repository.
Players react and comment there with their GitHub accounts. The catalogue
build creates the discussions and copies each one's reaction and comment
counts into the index, so a game or the web page can show and sort by them
from the index alone.

## Goals

- One discussion per listed mod, created by the build, in the catalogue's
  repository, where a mod's author cannot remove criticism.
- `discussion_url`, reaction counts and a comment count per mod in
  `index.json` and `index.sqlite`.
- The web page shows the counts, links to the discussion, and can sort by
  "best liked".
- Someone who copies the catalogue gets feedback by turning Discussions on and
  creating one category. No new repository variable and no extra token.

## Non-goals

- No star ratings, polls or review text in the index: reactions and a comment
  count only. The upvote arrow on a discussion is not counted (decided
  2026-11-17: reactions only).
- No comments shown on the page or carried in the index.
- No posting from the page or a game. They link to GitHub.
- No live counts fetched by the page; it shows what the last build stored.
- No feedback from hosts other than GitHub. Mods from any source can have a
  discussion, but the discussions live on GitHub.
- No moderation tooling. The repository's owners moderate with GitHub's own
  tools.

## Anti-goals

- Feedback affecting what is listed. A mod is listed or not by the existing
  rules only.
- A feedback failure failing the build or removing a mod.
- Two discussions for one mod.
- A stranger's discussion being taken for a mod's official one.

## Approaches

1. **The build creates the discussions and stores the counts (chosen).** The
   build must list existing discussions anyway to avoid duplicates, and that
   listing carries the counts, so storing them costs about one request per
   100 mods.
2. **A comment widget on the page creates them (giscus).** A discussion would
   exist only once someone comments from the page, so a game has nothing to
   link to; it also needs a third-party app installed.
3. **Each mod's own repository.** The author could delete criticism.

A variant of 1, where the build only creates and the page fetches counts
live, was set aside: sorting needs every count, and a viewer has only 60
requests an hour. Chosen by the owner on 2026-12-26, including that the
discussions live in the catalogue repository and not a separate one.

## How it behaves

### Turning it on

Feedback is on when both are true; otherwise the build runs exactly as today
and every mod's feedback fields are `null`:

- The build is told which repository holds the discussions. In the workflow
  this is the catalogue repository itself (`GITHUB_REPOSITORY`); on the
  command line it is `--feedback-repo owner/repo`, with no default.
- That repository has Discussions enabled and a category named exactly
  **Mods**.

If the repository is given but Discussions is off or the category is missing,
the build prints one line saying so and carries on without feedback.

**Mods** should be an Announcement-type category (decided by the owner,
2026-12-26): only people with maintain or admin rights on the repository can
start a thread there, while anyone can comment and react, so the category
holds one thread per mod and nothing else. GitHub does not document whether a
workflow's own token may start threads in such a category, so the live check
tried it first: on 2026-12-26 the build started a thread in an Announcement
category with the workflow's token, and a second build made no duplicate. If
GitHub ever stops allowing it, the fallback is an ordinary (open) category,
where the author rule in step 2 below is what keeps strangers' threads from
counting. The code is the same for both; only the docs' advice differs.

A category cannot be created through GitHub's API, so the owner creates it by
hand in the repository's Discussions settings.

### Each build, after the mods are known

1. **List** every discussion in the Mods category, 100 per request, with its
   reactions and comment count. This uses GitHub's GraphQL API, which is the
   documented one and can filter by category; the REST listing works today but
   is undocumented. GraphQL needs a token, so feedback is off for a run that
   has none.
2. **Match** discussions to mods. A discussion belongs to a mod when its body
   starts with the marker line `<!-- mod: <identity> -->`, for example
   `<!-- mod: github:someone/my-mod -->`, **and** it was started by a bot or by
   someone the repository's owners have let in (GitHub's author association
   is owner, member or collaborator). If several match one mod, the oldest
   wins.
3. **Create** a discussion for each listed mod that has none **and had none in
   the previous build's index**, at most **20 per build**, in order of identity, so a backlog is worked through over several
   builds without tripping GitHub's limit on creating content. A new
   discussion has zero counts.
   - Title: `<mod name> (<owner>/<repo>)`.
   - Body: the marker line, a link to the mod's repository, and one line
     saying this thread is for feedback and that bug reports belong in the
     mod's own repository. Nothing an author wrote goes in the body, so a
     manifest cannot make the catalogue's bot mention people or link issues.
   - Titles and bodies are never updated afterwards.
4. **Record** on each listed mod: `discussion_url`, `reactions` and
   `comments`.

Creation uses GitHub's GraphQL API (`createDiscussion`) with the build's own
token; the workflow's build job gains the `discussions: write` permission.

### Moderation: removing a mod's discussion

Closing or locking a discussion leaves it in place and it stays the mod's
discussion. If an owner **deletes** it or moves it out of Mods, the build does
not make another: a mod that has ever had a discussion (`had_discussion` in
the index) and has none now gets `null` feedback from then on. The memory
lasts while the mod stays listed; a mod that is delisted and later returns
starts afresh. To give such a mod a discussion
again, an owner starts one in Mods by hand with the marker line as the first
line of its body.

### Mods that stop being listed, and return

A delisted mod's discussion is left alone. If the mod is listed again, step 2
finds the discussion by its marker and the mod gets it back with its history.
A mod whose repository is renamed or moved has a new identity and gets a new
discussion.

A stale mod (kept while its host is unreachable) keeps getting fresh counts,
since the discussions are not on its host.

### When GitHub cannot be asked

- If listing fails, every mod keeps the `discussion_url`, `reactions` and
  `comments` it had in the previous build's index, nothing is created, and the
  build prints one line. A mod with no previous values gets `null`.
- If creating one discussion fails, the build stops creating for this run,
  keeps what it has, and prints one line.
- Neither changes the exit code or which mods are listed.

### The index

Four keys are added to each mod; `format` stays `1`, since readers ignore
keys they do not know.

| Key | Type | Meaning |
| --- | --- | --- |
| `discussion_url` | string or null | The mod's discussion. |
| `reactions` | object or null | Counts by GitHub's names: `+1`, `-1`, `laugh`, `hooray`, `confused`, `heart`, `rocket`, `eyes`. All eight keys present. |
| `comments` | number or null | Number of comments, not counting replies to comments. |
| `had_discussion` | true or false | Whether the mod has ever had a discussion. This is how the build remembers not to make another after one is deleted. |

`index.sqlite` gains columns on `mods`: `discussion_url` (text),
`had_discussion` (0 or 1), `comments` (integer), `reactions` (the object as JSON text) and `liked` (integer): `+1` +
`heart` + `hooray` + `rocket` − `-1` − `confused`, so a reader can sort without
parsing JSON. `liked` is null when `reactions` is.

### The page

- Each card shows the non-zero reactions as emoji with counts, the comment
  count, and a "Discuss" link, when the mod has a discussion.
- A "Best liked" sort orders by the same score as `liked`, mods without
  feedback last.
- As everywhere on the page, text is set with `textContent` and links must be
  `http(s)`.

## Shape of the code

Feedback is not part of the `Source` interface: a source says where mods are
hosted, and feedback is where the discussions are hosted. It is a separate
small interface (list the threads, create a thread) with one GitHub
implementation, passed to `build` as an optional argument. A source or a
catalogue without it works as now. The transport, retry and rate-limit
handling in `sources/github.py` is reused, not copied.

## Constraints

- Python 3.12+, standard library plus `jsonschema`. No new dependency.
- One repository variable only (`MOD_TOPIC`), as now.
- The token is sent only to `api.github.com`.
- The only text from a manifest that reaches a discussion is the mod's name,
  in the title. The marker line is built only from the mod's
  identity, which cannot contain `-->` or a line break (the identity is
  `source:owner/repo` from the host).
- Nothing names a particular game or topic.

## Testing

- Unit tests with a fake feedback host: matching by marker; a marker from a
  stranger ignored; oldest wins; the creation cap and its order; delisted and
  returning mods; a deleted discussion not recreated; a hand-made replacement
  picked up; listing failure keeps previous values; a creation failure
  stops creating without failing the build; feedback off leaves `null`s.
- Unit tests for the GitHub implementation against canned responses: paging,
  the category lookup, Discussions off, the GraphQL create call, and that the
  token goes only to `api.github.com`.
- Writers: the new keys and columns, and `liked`.
- One live check: Discussions is turned on in the catalogue repository with a
  **Mods** category, the build creates the example mod's discussion, and a
  reaction added by hand shows up in the index after the next build. Turning
  Discussions on and creating the category are done by the owner or with
  their say-so.

## Documentation

- `docs/running-your-own.md`: turning feedback on, the category and its
  recommended type (as settled by the live check), the 20-per-build pace, moderation being the
  owner's job, and that feedback never affects listing.
- `docs/index-format.md`: the new keys and columns.
- `docs/manifest.md`: a short note for authors on where feedback for their mod
  lives.
- `README.md`: feedback moves from planned work to what the catalogue does.

## Left to the builder

- Names of the interface, its methods and files.
- How the category and repository ids needed by `createDiscussion` are looked
  up.
- Exact wording of the discussion body and the printed lines.
- The page's layout for the counts.
