# Player Feedback Through Discussions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** One GitHub Discussion per listed mod in the catalogue's repository, created by the build, with its reaction and comment counts stored in the index and shown on the page.

**Architecture:** A small `FeedbackHost` interface (list threads, create a thread) separate from `Source`. `build` takes an optional host and, after the mods are known, matches threads to mods, creates missing ones and records the counts on each `Mod`. One GitHub implementation speaks GraphQL with the build's token. Writers and the page gain the new fields.

**Tech Stack:** Python 3.12+, standard library plus `jsonschema`, pytest, GitHub GraphQL API, plain HTML/JS page.

**Spec:** `docs/superpowers/specs/2026-12-26-discussions-design.md`

## Global Constraints

- No new dependency. No new repository variable.
- Feedback never changes which mods are listed, never raises out of `build`, and never changes the exit code.
- The token is sent only to `https://api.github.com`.
- The category is named exactly `Mods`. At most `20` discussions are created per build, in order of mod identity.
- Marker: the body's first line is exactly `<!-- mod: <identity> -->`.
- A thread counts only if its author is a bot, or its author association is `OWNER`, `MEMBER` or `COLLABORATOR`.
- Reaction keys, in this order: `+1`, `-1`, `laugh`, `hooray`, `confused`, `heart`, `rocket`, `eyes`. `liked` = `+1` + `heart` + `hooray` + `rocket` − `-1` − `confused`.
- `comments` counts top-level comments only.
- `INDEX_FORMAT` stays `1`. An index written before this change (no feedback keys) must still load as the previous build, with feedback `None`.
- Nothing an author wrote goes in a discussion body. The title is `<mod name> (<owner>/<repo>)`.
- The page sets text with `textContent` only and links through the existing `safeUrl`.
- Nothing names a particular game or topic. Messages are plain sentences.
- Reuse the retry and rate-limit handling in `openmodcatalogue/sources/github.py`; do not copy it.
- Run tests with `uv run --locked pytest -q`; the 305 existing tests keep passing.
- Commit messages end with the two trailer lines given in the dispatch.

## Review Focus

1. A thread with a mod's marker started by a stranger (association `NONE`/`CONTRIBUTOR`, not a bot) must not become the mod's discussion, even if it is older than the real one.
2. A mod whose discussion was deleted (it had `discussion_url` in the previous index, and no thread matches now) must not get a new one, and its feedback becomes `None`.
3. Listing failing mid-way (second page errors) must keep every mod's previous feedback and create nothing — not apply half a listing.
4. A previous `index.json` from before this change, and one with a malformed `reactions` object, must still load.
5. A mod name containing Markdown, `@mentions` or line breaks must not reach the discussion body, and line breaks must not reach the title.

---

### Task 1: Feedback in the model, the build and the writers

**Files:**
- Create: `openmodcatalogue/feedback.py`
- Modify: `openmodcatalogue/model.py`, `openmodcatalogue/build.py`, `openmodcatalogue/writers.py`
- Test: `tests/test_feedback.py`, additions to `tests/test_writers.py`, `tests/fakes.py` (a `FakeFeedbackHost`)

**Interfaces (produced):**

```python
# model.py — three fields appended to Mod, each defaulting to None
discussion_url: str | None = None
reactions: dict[str, int] | None = None   # all eight keys when not None
comments: int | None = None

# feedback.py
CATEGORY = "Mods"
MAX_CREATED_PER_BUILD = 20
REACTIONS = ("+1", "-1", "laugh", "hooray", "confused", "heart", "rocket", "eyes")

class FeedbackError(Exception): ...

@dataclass(frozen=True)
class Thread:
    url: str
    body: str
    created_at: str            # ISO 8601; oldest wins
    trusted: bool              # started by a bot or an owner/member/collaborator
    reactions: dict[str, int]  # all eight keys
    comments: int

class FeedbackHost(Protocol):
    def threads(self) -> list[Thread]: ...
        # every thread in the category; raises FeedbackError if any part fails
    def create(self, title: str, body: str) -> Thread: ...
        # raises FeedbackError

def marker(identity: str) -> str            # "<!-- mod: github:a/b -->"
def liked(reactions: dict[str, int]) -> int
def apply_feedback(mods: Sequence[Mod], previous: Mapping[str, Mod],
                   host: FeedbackHost | None, log: Callable[[str], None]) -> list[Mod]

# build.py
def build(topic, sources, previous, now, workdir, feedback: FeedbackHost | None = None,
          log: Callable[[str], None] = ...) -> Catalogue
```

**Behaviour of `apply_feedback` (spec "Each build" and "When GitHub cannot be asked"):**
- `host is None` → every mod returned with the three fields `None`.
- `host.threads()` raises `FeedbackError` (or anything else) → each mod keeps the three fields from `previous[identity]` if there, else `None`; nothing created; one `log` line.
- Otherwise: a mod's thread is the oldest trusted thread whose body's first line equals `marker(identity)`. Mods with a thread get its url and counts.
- Mods without a thread: if `previous[identity].discussion_url` is set → fields `None`, not created. Otherwise candidates for creation, in identity order, at most `MAX_CREATED_PER_BUILD`; the rest get `None` this build. A created thread's url and counts are recorded.
- `host.create` raises → stop creating for this build, one `log` line, remaining mods `None`.
- Title `f"{name} ({owner}/{repo})"` with any run of whitespace in `name` collapsed to one space and control characters removed; `owner/repo` is the identity after its `source:` prefix. Body: marker line, a blank line, a link to `mod.repo_url`, and one sentence that the thread is for feedback and bug reports belong in the mod's own repository.
- Stale mods are treated like any other listed mod.

`build` calls `apply_feedback` on the final mod list (including stale ones) inside a guard so that no exception escapes. `log` defaults to printing to stderr.

**Writers:** `index.json` mods gain `discussion_url`, `reactions`, `comments` (null when None). `index.sqlite` `mods` gains `discussion_url` TEXT, `comments` INTEGER, `reactions` TEXT (JSON, same key order) and `liked` INTEGER (null when reactions is). `load_previous` reads the three keys when present; a missing key, a non-string url, a non-integer comments or a reactions object that is not exactly eight non-negative integers under the eight keys loads as `None` for that field without discarding the mod or the file.

- [ ] **Step 1: Write failing tests.** Required cases: host `None` → all `None`; match by marker; marker not on the first line ignored; untrusted thread ignored even when older (Review Focus 1); oldest trusted wins; creation order by identity and the cap of 20 with 25 new mods (20 created, 5 `None`; next build creates the 5); deleted discussion not recreated (Review Focus 2); hand-made trusted replacement picked up for such a mod; delisted then returning mod finds its old thread; `threads()` failing keeps previous values and creates nothing (Review Focus 3); `create` failing on the 3rd stops there, build still returns all mods; title and body content incl. a name with newline, `@someone` and Markdown (Review Focus 5: body equals the fixed text; title has no line break); `build(...)` end to end with `FakeFeedbackHost` and a host whose `threads` raises `RuntimeError`; writers: keys, columns, `liked` arithmetic (`{"+1":3,"heart":2,"hooray":1,"rocket":1,"-1":2,"confused":1,...}` → `4`), nulls; `load_previous` on an index without the keys and on malformed values (Review Focus 4).
- [ ] **Step 2:** Run the new tests; expect failures.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run --locked pytest -q`; all pass.
- [ ] **Step 5:** Commit: `feat: record a discussion and its reaction counts for each mod`.

---

### Task 2: The GitHub implementation, the command line and the workflow

**Files:**
- Create: `openmodcatalogue/feedback_github.py`
- Modify: `openmodcatalogue/sources/github.py` (only to expose the retry/rate-limit machinery for a POST, if needed), `openmodcatalogue/__main__.py`, `.github/workflows/build-catalogue.yml`
- Test: `tests/test_feedback_github.py`, additions to `tests/test_cli.py`

**Interfaces:**
- Consumes: `FeedbackHost`, `Thread`, `FeedbackError`, `CATEGORY`, `REACTIONS` from Task 1.
- Produces:

```python
GRAPHQL = "https://api.github.com/graphql"

class GitHubDiscussions:   # a FeedbackHost
    def __init__(self, repository: str, token: str, *, transport=..., sleep=..., now=...)
    def threads(self) -> list[Thread]
    def create(self, title: str, body: str) -> Thread

def open_feedback(repository: str | None, token: str | None,
                  log: Callable[[str], None], **kwargs) -> GitHubDiscussions | None
```

**Behaviour:**
- GraphQL only (`POST` to `GRAPHQL`, JSON body `{"query", "variables"}`, header `Authorization: bearer <token>`). Values go in `variables`, never formatted into the query text.
- First use looks up the repository id, `hasDiscussionsEnabled` and the id of the category named `CATEGORY` (`discussionCategories(first: 25)`).
- `threads()`: `repository.discussions(first: 100, after:, categoryId:)` paged to the end; per node `url`, `body`, `createdAt`, `authorAssociation`, `author { __typename }`, `comments { totalCount }`, `reactionGroups { content reactors { totalCount } }`. `trusted` = author `__typename == "Bot"` or association in `OWNER`/`MEMBER`/`COLLABORATOR`; a deleted author (`null`) is untrusted. Map GraphQL reaction names to the eight keys: `THUMBS_UP→+1`, `THUMBS_DOWN→-1`, `LAUGH→laugh`, `HOORAY→hooray`, `CONFUSED→confused`, `HEART→heart`, `ROCKET→rocket`, `EYES→eyes`; a missing group is `0`.
- `create()`: the `createDiscussion` mutation with `repositoryId`, `categoryId`, `title`, `body`; returns a `Thread` with zero counts and `trusted=True`.
- Any HTTP failure, a response with `errors`, or a response of the wrong shape → `FeedbackError` with a one-line message. Transient failures and rate limits are retried by the reused machinery; a mutation is **not** retried after a response that may have created the thread (retry only when no response was received... if that cannot be told apart, do not retry `create` at all).
- `open_feedback`: returns `None` and logs one line when `repository` is empty, when `token` is empty ("feedback needs a token"), when Discussions is off, or when there is no `Mods` category; `None` without logging when `repository` is `None`. A failure to ask also returns `None` with a line.
- CLI: `build` gains `--feedback-repo OWNER/REPO` (default: the `FEEDBACK_REPO` environment variable; no other default). `main` builds the host with `open_feedback(repo, GITHUB_TOKEN, ...)` unless a `feedback=` keyword is passed in tests, and passes it to `build`. `owner/repo` is validated with a pattern; a bad value prints a message and exits `2`.
- Workflow: the build job gains `discussions: write # to start each mod's discussion` and the build step gains `FEEDBACK_REPO: ${{ github.repository }}`.

- [ ] **Step 1: Write failing tests** with a fake transport returning canned GraphQL JSON: lookup (enabled with category; Discussions off; category missing; repository not found); two pages of threads merged; trust for Bot/OWNER/MEMBER/COLLABORATOR/CONTRIBUTOR/NONE/null author; reaction mapping with a missing group; `errors` in a 200 response → `FeedbackError`; second page failing → `FeedbackError` (nothing partial returned); `create` sends title and body in `variables` and returns the url; `create` is called once even when the transport fails; every request URL is exactly `GRAPHQL` and carries the token; `open_feedback` cases; CLI: no flag and no variable → host `None`, bad `--feedback-repo` → exit 2, a passed fake host reaches `build` and `index.json` has `discussion_url`.
- [ ] **Step 2:** Run; expect failures.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** `uv run --locked pytest -q`; `actionlint` if installed.
- [ ] **Step 5:** Commit: `feat: create and read mod discussions on GitHub`.

---

### Task 3: The page and the docs

**Files:**
- Modify: `openmodcatalogue/web/index.html`, `docs/running-your-own.md`, `docs/index-format.md`, `docs/manifest.md`, `README.md`, `docs/superpowers/specs/2026-12-26-mod-catalogue-design.md` (mark follow-ups 1 and 2 done, one line each)
- Test: additions to `tests/test_cli.py` or a new `tests/test_page.py` (static checks only)

**Behaviour (spec "The page" and "Documentation"):**
- A card for a mod with `discussion_url` shows each non-zero reaction as its emoji and count (👍 👎 😄 🎉 😕 ❤️ 🚀 👀 for the eight keys, in that order), the comment count, and a "Discuss" link through `safeUrl`. A mod without one shows none of these.
- The sort control gains "Best liked": descending by the `liked` formula computed in the page from `reactions`; mods with `reactions` null last; ties by name.
- A `reactions` value that is not an object, or a count that is not a finite non-negative number, is treated as absent. No `innerHTML`.
- Docs: every bullet under "Documentation" in the spec, including the ordinary category, the Announcement option with its warning, that deleting a discussion is permanent for that mod unless a thread with the marker is started by hand (give the marker format), the 20-per-build pace, and that feedback never affects listing.

- [ ] **Step 1:** Add static tests: the page contains no `innerHTML`/`insertAdjacentHTML`/`document.write`; it contains the "Best liked" option and the eight reaction keys.
- [ ] **Step 2:** Implement the page changes. Check it by building locally into the scratch directory given in the dispatch with a hand-written `index.json` containing: a mod with reactions, one with all zeros, one with `null` feedback, one with a `javascript:` discussion url and a name containing `<img src=x onerror=alert(1)>`; open it with a headless browser if one is available and report what you saw, otherwise say it was not rendered.
- [ ] **Step 3:** Write the docs.
- [ ] **Step 4:** `uv run --locked pytest -q`.
- [ ] **Step 5:** Commit: `feat: show reactions and discussions on the page, and document feedback`.
