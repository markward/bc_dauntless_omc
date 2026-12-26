"""Turn the repositories found on code hosts into a catalogue."""

import hashlib
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from pathlib import Path

from openmodcatalogue.feedback import FeedbackHost, apply_feedback, keep_previous
from openmodcatalogue.manifest import (
    MANIFEST_NAME,
    MAX_MANIFEST_BYTES,
    ManifestError,
    check_manifest_file,
    read_manifest_from_zip,
)
from openmodcatalogue.model import (
    Asset,
    Catalogue,
    Fingerprint,
    Item,
    Mod,
    Previous,
    Release,
    RepoRecord,
    Unlisted,
)
from openmodcatalogue.ranged import RangedFile, RangeUnavailable
from openmodcatalogue.sources.base import Source, SourceError

ASSET_SUFFIX = ".mod.zip"
STALE_DAYS = 14  # how long a mod stays listed while its host keeps failing
MAX_DOWNLOAD_BYTES = 1024**3  # the largest file fetched whole to read its manifest
_MAX_ERROR_CHARS = 200  # of an unexpected exception's text


@dataclass(frozen=True)
class _Outcome:
    """What one repository contributes to the catalogue."""

    mod: Mod | None = None
    items: tuple[Item, ...] = ()
    unlisted: Unlisted | None = None


def _warn(message: str) -> None:
    print(message, file=sys.stderr)


def build(
    topic: str,
    sources: Sequence[Source],
    previous: Previous,
    now: datetime,
    workdir: Path,
    feedback: FeedbackHost | None = None,
    log: Callable[[str], None] = _warn,
) -> Catalogue:
    """Catalogue every repository the sources find for `topic`.

    A failure to search a host raises SourceError. A failure on one
    repository, expected or not, only affects that repository. Feedback never
    affects which mods are listed, and no failure of it is raised.
    """
    now = now.astimezone(UTC)
    workdir.mkdir(parents=True, exist_ok=True)
    outcomes = [
        _process(source, repo, previous, now.date(), workdir)
        for source, repo in _discover(topic, sources)
    ]
    mods = [o.mod for o in outcomes if o.mod is not None]
    return Catalogue(
        topic=topic,
        generated_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        mods=tuple(_add_feedback(mods, previous, feedback, log)),
        items=tuple(item for o in outcomes for item in o.items),
        unlisted=tuple(o.unlisted for o in outcomes if o.unlisted is not None),
    )


def _add_feedback(
    mods: list[Mod],
    previous: Previous,
    feedback: FeedbackHost | None,
    log: Callable[[str], None],
) -> list[Mod]:
    try:
        return apply_feedback(mods, previous.mods, feedback, log)
    except Exception as error:
        # A bug: it must cost neither the build nor the last build's counts.
        log(f"feedback: skipped after an unexpected {type(error).__name__}")
        return keep_previous(mods, previous.mods)


def _discover(
    topic: str, sources: Sequence[Source]
) -> list[tuple[Source, RepoRecord]]:
    """Every repository once, each with the source that found it first.

    All searching ends before any repository is processed: a failed search
    then costs no downloads, which the host counts against the mod, and
    search results have less time to shift between pages.
    """
    found: dict[str, tuple[Source, RepoRecord]] = {}
    for source in sources:
        for repo in source.discover(topic):
            found.setdefault(repo.identity, (source, repo))
    return list(found.values())


def _process(
    source: Source,
    repo: RepoRecord,
    previous: Previous,
    today: date,
    workdir: Path,
) -> _Outcome:
    fingerprint = None
    try:
        # Only a repository with a manifest at its head is a mod, on every
        # build: take the manifest away and the mod is delisted. It also
        # costs far less to check than a release does.
        refusal = _check_repository_manifest(source, repo)
        if refusal is not None:
            return refusal
        release = source.latest_release(repo)
        if release is None:
            return _unlisted(repo, "no-release", "the repository has no release")
        assets = [a for a in release.assets if a.name.endswith(ASSET_SUFFIX)]
        if not assets:
            return _unlisted(
                repo,
                "no-asset",
                f"release {release.tag} has no file ending in {ASSET_SUFFIX}",
            )
        if len(assets) > 1:
            return _unlisted(
                repo,
                "multiple-assets",
                f"release {release.tag} has more than one file ending in {ASSET_SUFFIX}",
            )
        asset = assets[0]
        fingerprint = Fingerprint(release.tag, asset.name, asset.size, asset.uploaded_at)
        return _process_asset(
            source, repo, release, asset, fingerprint, previous, workdir
        )
    except SourceError as error:
        return _host_failure(repo, error, previous, today)
    except Exception as error:
        # A bug, or input nobody foresaw: it must not cost the other mods.
        return _internal_error(repo, error, fingerprint)


def _process_asset(
    source: Source,
    repo: RepoRecord,
    release: Release,
    asset: Asset,
    fingerprint: Fingerprint,
    previous: Previous,
    workdir: Path,
) -> _Outcome:
    mod = previous.mods.get(repo.identity)
    if mod is not None and mod.fingerprint == fingerprint:
        return _reuse(mod, repo, release, asset, previous)

    entry = previous.unlisted.get(repo.identity)
    if (
        entry is not None
        and entry.fingerprint == fingerprint
        and entry.reason != "fetch-failed"
    ):
        return _unlisted(repo, entry.reason, entry.message, fingerprint)

    try:
        manifest, sha256 = _read_asset(source, asset, workdir)
    except ManifestError as error:
        return _unlisted(repo, error.reason, error.message, fingerprint)
    return _listed(repo, release, asset, manifest, sha256)


def _check_repository_manifest(source: Source, repo: RepoRecord) -> _Outcome | None:
    """The outcome for a repository that does not count as a mod, if it does not.

    A repository with no manifest is not a mod at all: it contributes nothing,
    not even an unlisted entry. One with a manifest that cannot be a manifest
    is a mod with a fault, which its author needs to see.

    This manifest is only a gate, so only its presence and form are checked:
    an author may fill it in when building the release. What gets listed
    always comes from the manifest inside the release, which is what a player
    installs.
    """
    raw = source.read_file(repo, MANIFEST_NAME, MAX_MANIFEST_BYTES + 1)
    if raw is None:
        return _Outcome()
    try:
        check_manifest_file(raw)
    except ManifestError as error:
        return _unlisted(repo, error.reason, f"in the repository: {error.message}")
    return None


def _read_asset(source: Source, asset: Asset, workdir: Path) -> tuple[dict, str]:
    """The manifest inside the asset, and the asset's SHA-256.

    When the host gives the checksum and can serve part of a file, only the
    pieces of the zip that hold the manifest are fetched. Otherwise the whole
    file is downloaded.
    """
    if asset.sha256 is not None:
        ranged = RangedFile(
            lambda start, end: source.read_range(asset, start, end), asset.size
        )
        try:
            return read_manifest_from_zip(ranged), asset.sha256
        except RangeUnavailable:
            pass

    if asset.size > MAX_DOWNLOAD_BYTES:
        raise ManifestError(
            "asset-too-large",
            f"{asset.name} is over {MAX_DOWNLOAD_BYTES} bytes and could not be "
            "read in part, so its manifest was not read",
        )
    # A fixed name: the asset's own name comes from the host.
    path = workdir / f"download{ASSET_SUFFIX}"
    try:
        source.download(asset, path)
        with open(path, "rb") as file:
            sha256 = hashlib.file_digest(file, "sha256").hexdigest()
        return read_manifest_from_zip(path), sha256
    finally:
        path.unlink(missing_ok=True)


def _listed(
    repo: RepoRecord, release: Release, asset: Asset, manifest: dict, sha256: str
) -> _Outcome:
    mod = Mod(
        identity=repo.identity,
        source=repo.source,
        repo_url=repo.url,
        id=manifest["id"],
        name=manifest["name"],
        version=manifest["version"],
        description=manifest.get("description"),
        authors=tuple(manifest.get("authors", ())),
        license=manifest.get("license"),
        homepage=manifest.get("homepage"),
        game_version=manifest.get("game_version"),
        depends=tuple(manifest.get("depends", ())),
        release_tag=release.tag,
        published_at=release.published_at,
        asset_name=asset.name,
        asset_uploaded_at=asset.uploaded_at,
        download_url=asset.download_url,
        size=asset.size,
        sha256=sha256,
        stars=repo.stars,
        downloads=asset.downloads,
        pushed_at=repo.pushed_at,
        archived=repo.archived,
        fork=repo.fork,
        stale_since=None,
    )
    items = tuple(
        Item(
            mod=repo.identity,
            kind=item["kind"],
            id=item["id"],
            title=item["title"],
            attributes=item.get("attributes", {}),
        )
        for item in manifest["items"]
    )
    return _Outcome(mod, items)


def _reuse(
    mod: Mod, repo: RepoRecord, release: Release, asset: Asset, previous: Previous
) -> _Outcome:
    """The last build's entry for an unchanged asset, with live host data."""
    mod = replace(
        mod,
        repo_url=repo.url,
        download_url=asset.download_url,
        published_at=release.published_at,
        stars=repo.stars,
        downloads=asset.downloads,
        pushed_at=repo.pushed_at,
        archived=repo.archived,
        fork=repo.fork,
        stale_since=None,
    )
    return _Outcome(mod, previous.items.get(mod.identity, ()))


def _unlisted(
    repo: RepoRecord,
    reason: str,
    message: str,
    fingerprint: Fingerprint | None = None,
) -> _Outcome:
    entry = Unlisted(repo.identity, repo.url, reason, message, fingerprint)
    return _Outcome(unlisted=entry)


def _internal_error(
    repo: RepoRecord, error: Exception, fingerprint: Fingerprint | None
) -> _Outcome:
    """Report an unexpected exception against the repository that raised it."""
    # On one line, and encodable: the text can quote anything from the mod.
    text = " ".join(str(error).split())
    text = text.encode("utf-8", "backslashreplace").decode("utf-8")
    message = f"unexpected {type(error).__name__}: {text[:_MAX_ERROR_CHARS]}"
    return _unlisted(repo, "internal-error", message, fingerprint)


def _host_failure(
    repo: RepoRecord, error: SourceError, previous: Previous, today: date
) -> _Outcome:
    """Report the failure, keeping the last build's entry until it is too old."""
    outcome = _unlisted(repo, "fetch-failed", str(error) or "the host could not be reached")
    mod = previous.mods.get(repo.identity)
    if mod is None:
        return outcome
    stale_since = mod.stale_since or today.isoformat()
    if (today - date.fromisoformat(stale_since)).days >= STALE_DAYS:
        return outcome
    return replace(
        outcome,
        mod=replace(mod, stale_since=stale_since),
        items=previous.items.get(repo.identity, ()),
    )
