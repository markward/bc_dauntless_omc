"""Give each mod a discussion thread, and record how it has been received."""

import unicodedata
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol

from openmodcatalogue.model import Mod

CATEGORY = "Mods"
MAX_CREATED_PER_BUILD = 20
REACTIONS = ("+1", "-1", "laugh", "hooray", "confused", "heart", "rocket", "eyes")

_MAX_TITLE_CHARS = 256  # GitHub refuses longer titles
_PURPOSE = (
    "This thread is for feedback on the mod; please report bugs in the "
    "mod's own repository."
)


class FeedbackError(Exception):
    """The discussion threads could not be listed, or one could not be started."""


@dataclass(frozen=True)
class Thread:
    url: str
    body: str
    created_at: str  # ISO 8601; the oldest wins
    trusted: bool  # started by a bot or an owner, member or collaborator
    reactions: dict[str, int]  # all of REACTIONS
    comments: int


class FeedbackHost(Protocol):
    """Where the discussions are held."""

    def threads(self) -> list[Thread]:
        """Every thread in the category. Raises FeedbackError if any part fails."""
        ...

    def create(self, title: str, body: str) -> Thread:
        """Start a thread. Raises FeedbackError."""
        ...


def marker(identity: str) -> str:
    """The first line of the body of a mod's thread."""
    return f"<!-- mod: {identity} -->"


def liked(reactions: dict[str, int]) -> int:
    """The score mods are sorted by."""
    return sum(reactions[k] for k in ("+1", "heart", "hooray", "rocket")) - sum(
        reactions[k] for k in ("-1", "confused")
    )


def apply_feedback(
    mods: Sequence[Mod],
    previous: Mapping[str, Mod],
    host: FeedbackHost | None,
    log: Callable[[str], None],
) -> list[Mod]:
    """The mods, in the same order, each with its thread's address and counts.

    A mod without a thread gets one started, unless it has had one before:
    that one was deleted or moved on purpose. Nothing the host does is raised.
    """
    if host is None:
        return [_without(mod, previous) for mod in mods]
    try:
        threads = _by_first_line(host.threads())
    except Exception as error:
        log(f"feedback: could not list the discussions, so the last build's "
            f"counts are kept: {_one_line(error)}")
        return keep_previous(mods, previous)

    results: dict[str, Mod] = {}
    missing = []
    for mod in mods:
        thread = threads.get(marker(mod.identity))
        if thread is not None:
            results[mod.identity] = _with(mod, thread)
            continue
        results[mod.identity] = _without(mod, previous)
        if not results[mod.identity].had_discussion:
            missing.append(mod)

    missing.sort(key=lambda mod: mod.identity)
    for mod in missing[:MAX_CREATED_PER_BUILD]:
        try:
            thread = host.create(_title(mod), _body(mod))
            results[mod.identity] = _with(mod, thread)
        except Exception as error:
            log(f"feedback: could not start a discussion for {mod.identity}, "
                f"so no more are started in this build: {_one_line(error)}")
            break
    return [results[mod.identity] for mod in mods]


def keep_previous(mods: Sequence[Mod], previous: Mapping[str, Mod]) -> list[Mod]:
    """The mods with whatever feedback the last build published for them."""
    return [_kept(mod, previous) for mod in mods]


def _by_first_line(threads: list[Thread]) -> dict[str, Thread]:
    """The oldest trusted thread for each first line."""
    found: dict[str, Thread] = {}
    for thread in sorted(threads, key=lambda t: (t.created_at, t.url)):
        if thread.trusted:
            # A body edited on the web has CRLF line endings.
            found.setdefault(thread.body.split("\n", 1)[0].removesuffix("\r"), thread)
    return found


def _with(mod: Mod, thread: Thread) -> Mod:
    return replace(
        mod,
        discussion_url=thread.url,
        reactions={key: thread.reactions[key] for key in REACTIONS},
        comments=thread.comments,
        had_discussion=True,
    )


def _had_discussion(mod: Mod, previous: Mapping[str, Mod]) -> bool:
    last = previous.get(mod.identity)
    return last is not None and (last.had_discussion or last.discussion_url is not None)


def _without(mod: Mod, previous: Mapping[str, Mod]) -> Mod:
    return replace(
        mod,
        discussion_url=None,
        reactions=None,
        comments=None,
        had_discussion=_had_discussion(mod, previous),
    )


def _kept(mod: Mod, previous: Mapping[str, Mod]) -> Mod:
    last = previous.get(mod.identity)
    if last is None:
        return _without(mod, previous)
    return replace(
        mod,
        discussion_url=last.discussion_url,
        reactions=last.reactions,
        comments=last.comments,
        had_discussion=_had_discussion(mod, previous),
    )


def _title(mod: Mod) -> str:
    # The name is the author's, so it goes on one line without control or
    # format characters; if that leaves nothing, the id stands in. It is cut,
    # if need be, to leave room for the repository.
    printable = "".join(
        c
        for c in mod.name
        if c.isspace() or unicodedata.category(c) not in ("Cc", "Cf", "Cs")
    )
    repository = f" ({mod.identity.removeprefix(mod.source + ':')})"
    cleaned = " ".join(printable.split()) or mod.id
    name = cleaned[: _MAX_TITLE_CHARS - len(repository)]
    return name.rstrip() + repository


def _body(mod: Mod) -> str:
    return f"{marker(mod.identity)}\n\n{mod.repo_url}\n\n{_PURPOSE}"


def _one_line(error: Exception) -> str:
    return " ".join(f"{type(error).__name__}: {error}".split())[:200]
