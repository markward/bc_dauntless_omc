import io
import json
import zipfile
from collections.abc import Iterator
from pathlib import Path

from openmodcatalogue.model import Asset, Release, RepoRecord

EXAMPLE_MANIFEST: dict = json.loads(
    (Path(__file__).parent.parent / "docs" / "examples" / "mod-manifest.json").read_text("utf-8")
)


def make_zip(manifest: dict | bytes | None, prefix: str = "") -> bytes:
    """A mod zip as bytes: the manifest (unless None) plus one dummy file."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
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
    """

    def __init__(
        self,
        repos: list[RepoRecord],
        releases: dict[str, Release | None | Exception],
        zips: dict[str, bytes | Exception],
        discover_error: Exception | None = None,
        *,
        name: str = "fake",
    ):
        self.name = name
        self.repos = repos
        self.releases = releases
        self.zips = zips
        self.discover_error = discover_error
        self.downloaded: list[str] = []

    def discover(self, topic: str) -> Iterator[RepoRecord]:
        yield from self.repos
        if self.discover_error is not None:
            raise self.discover_error

    def latest_release(self, repo: RepoRecord) -> Release | None:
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
