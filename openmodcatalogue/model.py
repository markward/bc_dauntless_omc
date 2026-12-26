"""The records a catalogue is made of."""

from dataclasses import dataclass

# Version of the index.json and unlisted.json layout.
INDEX_FORMAT = 1


@dataclass(frozen=True)
class RepoRecord:
    """A repository found on a code host."""

    source: str
    owner: str
    name: str
    url: str
    stars: int | None
    pushed_at: str | None
    archived: bool
    fork: bool

    @property
    def identity(self) -> str:
        return f"{self.source}:{self.owner}/{self.name}"


@dataclass(frozen=True)
class Asset:
    """A file attached to a release."""

    name: str
    size: int
    download_url: str
    uploaded_at: str
    downloads: int | None
    sha256: str | None = None  # the host's checksum of the file, if it gives one


@dataclass(frozen=True)
class Release:
    tag: str
    published_at: str
    assets: tuple[Asset, ...]


@dataclass(frozen=True)
class Fingerprint:
    """What identifies a release asset, to tell whether it has changed."""

    tag: str
    asset_name: str
    size: int
    uploaded_at: str


@dataclass(frozen=True)
class Mod:
    """A listed mod. The field names are its keys in the published index."""

    identity: str
    source: str
    repo_url: str
    id: str
    name: str
    version: str
    description: str | None
    authors: tuple[str, ...]
    license: str | None
    homepage: str | None
    game_version: str | None
    depends: tuple[str, ...]
    release_tag: str
    published_at: str
    asset_name: str
    asset_uploaded_at: str
    download_url: str
    size: int
    sha256: str
    stars: int | None
    downloads: int | None
    pushed_at: str | None
    archived: bool
    fork: bool
    stale_since: str | None
    discussion_url: str | None = None
    reactions: dict[str, int] | None = None  # every kind of reaction, when not None
    comments: int | None = None
    # Stays true once the discussion is gone, so that no other is started.
    had_discussion: bool = False

    @property
    def fingerprint(self) -> Fingerprint:
        return Fingerprint(
            self.release_tag, self.asset_name, self.size, self.asset_uploaded_at
        )


@dataclass(frozen=True)
class Item:
    """One thing a mod provides."""

    mod: str  # the identity of the mod providing it
    kind: str
    id: str
    title: str
    attributes: dict


@dataclass(frozen=True)
class Unlisted:
    """A repository left out of the catalogue, and why."""

    identity: str
    repo_url: str
    reason: str
    message: str
    fingerprint: Fingerprint | None


@dataclass(frozen=True)
class Catalogue:
    """Everything one build publishes."""

    topic: str
    generated_at: str
    mods: tuple[Mod, ...]
    items: tuple[Item, ...]
    unlisted: tuple[Unlisted, ...]


@dataclass(frozen=True)
class Previous:
    """What the last build published, keyed by mod identity."""

    mods: dict[str, Mod]
    items: dict[str, tuple[Item, ...]]
    unlisted: dict[str, Unlisted]

    @classmethod
    def empty(cls) -> "Previous":
        return cls({}, {}, {})
