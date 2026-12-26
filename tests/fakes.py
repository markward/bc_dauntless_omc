import io
import json
import os
import zipfile
from collections.abc import Iterator
from pathlib import Path

from openmodcatalogue.model import Asset, Release, RepoRecord

EXAMPLE_MANIFEST: dict = json.loads(
    (Path(__file__).parent.parent / "docs" / "examples" / "mod-manifest.json").read_text("utf-8")
)


def make_zip(manifest: dict | bytes | None, prefix: str = "", padding: int = 0) -> bytes:
    """A mod zip as bytes: the manifest (unless None) plus one dummy file.

    `padding` adds that many bytes of content that does not compress.
    """
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if padding:
            archive.writestr(prefix + "content/padding.bin", os.urandom(padding))
        if manifest is not None:
            raw = manifest if isinstance(manifest, bytes) else json.dumps(manifest).encode()
            archive.writestr(prefix + "mod-manifest.json", raw)
        archive.writestr(prefix + "content/dummy.txt", "dummy")
    return buffer.getvalue()


class FakeSource:
    """A code host held in memory.

    `releases` is keyed by repository identity and `zips` by asset download
    URL. A stored exception is raised instead of returned; `discover_error`
    is raised after every repository has been yielded.

    `files` holds each repository's own mod-manifest.json, keyed by identity:
    bytes, None for a repository without one, or an exception. A repository
    not named there has a valid manifest. `ranges` says whether the host can
    serve part of a file.
    """

    def __init__(
        self,
        repos: list[RepoRecord],
        releases: dict[str, Release | None | Exception],
        zips: dict[str, bytes | Exception],
        discover_error: Exception | None = None,
        *,
        name: str = "fake",
        files: dict[str, bytes | None | Exception] | None = None,
        ranges: bool = False,
    ):
        self.name = name
        self.repos = repos
        self.releases = releases
        self.zips = zips
        self.discover_error = discover_error
        self.files = files or {}
        self.ranges = ranges
        self.downloaded: list[str] = []
        self.ranged: list[tuple[str, int, int]] = []
        self.release_lookups: list[str] = []
        self.file_reads: list[str] = []

    def discover(self, topic: str) -> Iterator[RepoRecord]:
        yield from self.repos
        if self.discover_error is not None:
            raise self.discover_error

    def read_file(self, repo: RepoRecord, path: str, max_bytes: int) -> bytes | None:
        self.file_reads.append(repo.identity)
        content = self.files.get(repo.identity, json.dumps(EXAMPLE_MANIFEST).encode())
        if isinstance(content, Exception):
            raise content
        return None if content is None else content[:max_bytes]

    def read_range(self, asset: Asset, start: int, end: int) -> bytes | None:
        if not self.ranges:
            return None
        self.ranged.append((asset.download_url, start, end))
        content = self.zips[asset.download_url]
        if isinstance(content, Exception):
            raise content
        return content[start:end]

    def latest_release(self, repo: RepoRecord) -> Release | None:
        self.release_lookups.append(repo.identity)
        release = self.releases[repo.identity]
        if isinstance(release, Exception):
            raise release
        return release

    def download(self, asset: Asset, dest: Path) -> None:
        self.downloaded.append(asset.download_url)
        content = self.zips[asset.download_url]
        if isinstance(content, Exception):
            raise content
        dest.write_bytes(content)
