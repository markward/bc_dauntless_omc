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

    def download(self, asset: Asset, dest: Path) -> None:
        """Save the asset's file to `dest`."""
        ...
