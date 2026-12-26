"""The interface every code host implements."""

from collections.abc import Iterable
from pathlib import Path
from typing import Protocol

from openmodcatalogue.model import Asset, Release, RepoRecord


class SourceError(Exception):
    """A host could not be reached, after retries."""


class ResultCapError(SourceError):
    """A host has more results than it will return."""


class Source(Protocol):
    """One code host. Every method raises SourceError if the host fails."""

    name: str  # the first part of the identity of every repository it finds

    def discover(self, topic: str) -> Iterable[RepoRecord]:
        """Every repository tagged with `topic`."""
        ...

    def latest_release(self, repo: RepoRecord) -> Release | None:
        """The repository's latest release, or None if it has none."""
        ...

    def read_file(self, repo: RepoRecord, path: str, max_bytes: int) -> bytes | None:
        """The first `max_bytes` of the file at `path` on the repository's
        default branch, or None if there is no such file."""
        ...

    def read_range(self, asset: Asset, start: int, end: int) -> bytes | None:
        """The asset's bytes from `start` up to, not including, `end`, or None
        if the host cannot serve part of a file."""
        ...

    def download(self, asset: Asset, dest: Path) -> None:
        """Save the asset's file to `dest`."""
        ...
