"""Check a mod's manifest and build the zip the catalogue lists."""

import os
import re
import zipfile
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from openmodcatalogue.manifest import (
    MANIFEST_NAME,
    MAX_MANIFEST_BYTES,
    ManifestError,
    check_manifest_file,
    parse_manifest,
    read_manifest_from_zip,
)
from openmodcatalogue.ranged import RangedFile, RangeUnavailable

MAX_ASSET_BYTES = 2 * 1024**3  # GitHub's limit for a release file
VERSION_PATTERN = r"[A-Za-z0-9][A-Za-z0-9._+-]{0,99}"
# Never packaged, at any depth: a checkout keeps its access token in there.
_GIT = ".git"
# Left out at the top of the mod folder unless an include path names it.
_GITHUB = ".github"


class PackageError(Exception):
    """Why the mod cannot be packaged. `str()` is the message for the author."""


@dataclass(frozen=True)
class Packaged:
    path: Path  # the zip
    manifest: dict  # the validated manifest
    skipped_links: tuple[str, ...]  # symbolic links left out, relative to root, sorted


def package(
    repo: Path, root: Path, out: Path, include: Sequence[str] = ()
) -> Packaged:
    """Build `out/<id>-<version>.mod.zip` from the mod in `root`.

    Raises ManifestError for a manifest the catalogue would refuse and
    PackageError for anything else that stops the mod being packaged.
    """
    try:
        return _package(repo, root, out, include)
    # Python 3.12's resolve() raises RuntimeError for a symbolic link loop.
    except (OSError, RuntimeError, ValueError) as error:
        raise PackageError(f"cannot package the mod: {error}") from error


def _package(repo: Path, root: Path, out: Path, include: Sequence[str]) -> Packaged:
    repo, root, out = repo.resolve(), root.resolve(), out.resolve()
    if not root.is_relative_to(repo):
        raise PackageError(f"the mod folder {root} is outside the repository {repo}")
    if not root.is_dir():
        raise PackageError(f"the mod folder {root} does not exist or is not a folder")
    if root.is_relative_to(out):
        raise PackageError("the output folder must not be or contain the mod folder")

    manifest = _read_manifest(root)
    if root != repo:
        _check_repository_manifest(repo)
    _check_version(manifest["version"])

    files: set[str] = set()
    links: set[str] = set()
    if include:
        for path in include:
            _add_included(root, out, path, files, links)
    else:
        _add_tree(root, root, out, files, links)
    files.discard(MANIFEST_NAME)

    out.mkdir(parents=True, exist_ok=True)
    target = out / f"{manifest['id']}-{manifest['version']}.mod.zip"
    target.unlink(missing_ok=True)
    try:
        # The manifest goes last, next to the zip's table of contents, so the
        # catalogue can read both in one request.
        _write_zip(target, root, [*sorted(files), MANIFEST_NAME])
        _check_zip(target, manifest)
    except BaseException:
        target.unlink(missing_ok=True)
        raise
    return Packaged(target, manifest, tuple(sorted(links)))


def _read_manifest(root: Path) -> dict:
    path = root / MANIFEST_NAME
    if path.is_symlink():
        raise PackageError(f"{MANIFEST_NAME} must be a file, not a symbolic link")
    if not path.is_file():
        raise PackageError(f"there is no {MANIFEST_NAME} in {root}")
    return parse_manifest(_read_bounded(path))


def _read_bounded(path: Path) -> bytes:
    """Enough of the file to read it, or to see that it is too large."""
    with open(path, "rb") as file:
        return file.read(MAX_MANIFEST_BYTES + 1)


def _check_repository_manifest(repo: Path) -> None:
    """The catalogue only counts a repository as a mod while it has a
    manifest at its top level, whatever folder the zip is built from."""
    path = repo / MANIFEST_NAME
    need = (
        "the catalogue only lists a repository that has a "
        f"{MANIFEST_NAME} holding a JSON object at its top level"
    )
    # The catalogue reads this file from the repository as stored.
    if path.is_symlink():
        raise PackageError(f"{need}, and a symbolic link there is not a manifest")
    if not path.is_file():
        raise PackageError(f"{need}, and this one has none")
    try:
        check_manifest_file(_read_bounded(path))
    except ManifestError as error:
        raise PackageError(f"{need}: {error}") from error


def _check_version(version: str) -> None:
    # Of the names the pattern allows, git refuses as a tag only these.
    if (
        not re.fullmatch(VERSION_PATTERN, version)
        or ".." in version
        or version.endswith((".", ".lock"))
    ):
        raise PackageError(
            f"version {version!r} cannot name a release: use up to 100 letters, "
            "digits, '.', '_', '+' and '-', starting with a letter or digit, "
            "with no '..' and not ending in '.' or '.lock'"
        )


def _add_included(
    root: Path, out: Path, include: str, files: set[str], links: set[str]
) -> None:
    """Add the file or folder at `include`, a path relative to `root`."""
    if not include or Path(include).is_absolute():
        raise PackageError(f"include path {include!r} must be relative to the mod folder")
    if not (root / include).resolve().is_relative_to(root):
        raise PackageError(f"include path {include!r} leads outside the mod folder")

    path = root
    for part in Path(include).parts:
        if part == "..":
            # Safe to apply by name: no link has been passed through.
            path = path.parent
        else:
            path /= part
        if not path.is_relative_to(root):
            raise PackageError(f"include path {include!r} leads outside the mod folder")
        if path.is_symlink():
            links.add(path.relative_to(root).as_posix())
            return
        if not path.exists():
            raise PackageError(f"include path {include!r} does not exist")

    if _GIT in path.relative_to(root).parts or path.is_relative_to(out):
        return
    if path.is_dir():
        _add_tree(root, path, out, files, links)
    elif path.is_file():
        files.add(path.relative_to(root).as_posix())


def _add_tree(
    root: Path, top: Path, out: Path, files: set[str], links: set[str]
) -> None:
    """Add every regular file under `top`, never following a symbolic link."""
    for path in _walk(top):
        relative = path.relative_to(root)
        if _GIT in relative.parts or path.is_relative_to(out):
            continue
        # A .github folder an include path names is wanted.
        if top == root and relative.parts[0] == _GITHUB:
            continue
        if path.is_symlink():
            links.add(relative.as_posix())
        elif path.is_file():
            files.add(relative.as_posix())


def _walk(top: Path) -> Iterator[Path]:
    """Every entry under `top`. Links to folders are listed, not entered."""

    def fail(error: OSError) -> None:
        raise error

    for folder, folders, names in os.walk(top, onerror=fail):
        for name in (*folders, *names):
            yield Path(folder, name)


def _write_zip(target: Path, root: Path, names: Sequence[str]) -> None:
    # Not strict about timestamps: files dated before 1980 are stored as 1980.
    with zipfile.ZipFile(
        target, "w", zipfile.ZIP_DEFLATED, strict_timestamps=False
    ) as archive:
        for name in names:
            archive.write(root / name, name)


def _check_zip(path: Path, manifest: dict) -> None:
    """Refuse a zip the catalogue could not take, reading it as the catalogue does."""
    size = path.stat().st_size
    if size > MAX_ASSET_BYTES:
        raise PackageError(
            f"the zip is {size} bytes, over the {MAX_ASSET_BYTES} a release file may be"
        )
    with open(path, "rb") as file:

        def fetch(start: int, end: int) -> bytes:
            file.seek(start)
            return file.read(end - start)

        try:
            found = read_manifest_from_zip(RangedFile(fetch, size))
        except RangeUnavailable as error:
            raise PackageError(
                f"the catalogue could not read the zip in parts: {error}"
            ) from error
    if found != manifest:
        raise PackageError(f"the {MANIFEST_NAME} in the zip is not the one checked")
