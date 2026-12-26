"""Find mods on GitHub."""

import json
import shutil
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from http.client import HTTPException
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import Request, urlopen

from openmodcatalogue.model import Asset, Release, RepoRecord
from openmodcatalogue.sources.base import ResultCapError, SourceError

API = "https://api.github.com"
PAGE_SIZE = 100
RESULT_CAP = 1000  # a search returns no more results than this
ATTEMPTS = 3  # tries in all for a request that fails in passing
MAX_RATE_LIMIT_WAIT = 900  # seconds
TIMEOUT = 60  # seconds without a byte before a request is abandoned


@dataclass(frozen=True)
class Response:
    status: int
    headers: Mapping[str, str]
    body: bytes


# (url, request headers); raises OSError on network failure.
Transport = Callable[[str, Mapping[str, str]], Response]
# Streams a URL to a file; raises OSError.
Downloader = Callable[[str, Mapping[str, str], Path], None]


def _request(url: str, headers: Mapping[str, str]) -> Request:
    request = Request(url)
    for key, value in headers.items():
        # The token is for this host only, not wherever it redirects to.
        if key == "Authorization":
            request.add_unredirected_header(key, value)
        else:
            request.add_header(key, value)
    return request


def _urllib_transport(url: str, headers: Mapping[str, str]) -> Response:
    try:
        with urlopen(_request(url, headers), timeout=TIMEOUT) as response:
            return Response(response.status, dict(response.headers), response.read())
    except HTTPError as error:
        with error:
            return Response(error.code, dict(error.headers), b"")


def _copy(response, file) -> None:
    shutil.copyfileobj(response, file)
    # A connection dropped part way reads as a normal end of file.
    expected = response.headers.get("Content-Length")
    if expected is not None and file.tell() < int(expected):
        raise OSError(f"download stopped after {file.tell()} of {expected} bytes")


def _urllib_download(url: str, headers: Mapping[str, str], dest: Path) -> None:
    with urlopen(_request(url, headers), timeout=TIMEOUT) as response:
        with open(dest, "wb") as file:
            _copy(response, file)


class GitHubSource:
    """Repositories on github.com, through its REST API."""

    name = "github"

    def __init__(
        self,
        token: str | None = None,
        transport: Transport | None = None,
        downloader: Downloader | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time,
    ):
        self._headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "openmodcatalogue",
        }
        if token:
            self._headers["Authorization"] = f"Bearer {token}"
        self._transport = transport or _urllib_transport
        self._downloader = downloader or _urllib_download
        self._sleep = sleep
        self._now = now

    def discover(self, topic: str) -> Iterator[RepoRecord]:
        query = f"topic:{quote(topic, safe='')}+fork:true+is:public"
        url = f"{API}/search/repositories?q={query}&per_page={PAGE_SIZE}&page="
        seen = set()
        read = 0
        page = 1
        while True:
            total, repos = self._search_page(f"{url}{page}")
            if total > RESULT_CAP:
                raise ResultCapError(
                    f"{url}{page}: {total} results, but only {RESULT_CAP} are returned"
                )
            for repo in repos:
                # Results can move from one page to the next between requests.
                if repo.identity not in seen:
                    seen.add(repo.identity)
                    yield repo
            read += len(repos)
            if read >= total:
                return
            if not repos:
                # Carrying on would drop the rest of the mods without a word.
                raise SourceError(
                    f"{url}{page}: empty page after {read} of {total} results"
                )
            page += 1

    def latest_release(self, repo: RepoRecord) -> Release | None:
        owner, name = quote(repo.owner, safe=""), quote(repo.name, safe="")
        url = f"{API}/repos/{owner}/{name}/releases/latest"
        response = self._get(url)
        if response.status == 404:
            return None
        data = _json(url, response)
        return Release(
            tag=_field(url, data, "tag_name", str),
            published_at=_field(url, data, "published_at", str),
            assets=tuple(
                Asset(
                    name=_field(url, asset, "name", str),
                    size=_field(url, asset, "size", int),
                    download_url=_field(url, asset, "browser_download_url", str),
                    uploaded_at=_field(url, asset, "updated_at", str),
                    downloads=_field(url, asset, "download_count", int, optional=True),
                )
                for asset in _field(url, data, "assets", list)
            ),
        )

    def download(self, asset: Asset, dest: Path) -> None:
        url = asset.download_url
        # Public assets need no token, so it is not sent wherever they live.
        headers = {k: v for k, v in self._headers.items() if k != "Authorization"}

        def attempt() -> Response:
            try:
                self._downloader(url, headers, dest)
            except HTTPError as error:
                return Response(error.code, dict(error.headers or {}), b"")
            return Response(200, {}, b"")

        response = self._retrying(url, attempt)
        if response.status != 200:
            raise SourceError(f"{url}: HTTP {response.status}")

    def _search_page(self, url: str) -> tuple[int, list[RepoRecord]]:
        data = _json(url, self._get(url, _incomplete))
        repos = [
            RepoRecord(
                source=self.name,
                owner=_field(url, _field(url, item, "owner", dict), "login", str),
                name=_field(url, item, "name", str),
                url=_field(url, item, "html_url", str),
                stars=_field(url, item, "stargazers_count", int, optional=True),
                pushed_at=_field(url, item, "pushed_at", str, optional=True),
                archived=_field(url, item, "archived", bool),
                fork=_field(url, item, "fork", bool),
            )
            for item in _field(url, data, "items", list)
        ]
        return _field(url, data, "total_count", int), repos

    def _get(
        self, url: str, flaw: Callable[[Response], str | None] | None = None
    ) -> Response:
        return self._retrying(url, lambda: self._transport(url, self._headers), flaw)

    def _retrying(
        self,
        url: str,
        attempt: Callable[[], Response],
        flaw: Callable[[Response], str | None] | None = None,
    ) -> Response:
        """The first answer that is not a passing failure or a rate limit.

        `flaw` names what makes an otherwise good answer a passing failure.
        """
        failures = 0
        waited_for_limit = False
        while True:
            try:
                response = attempt()
            except (OSError, HTTPException, ValueError) as error:
                problem = str(error) or type(error).__name__
            else:
                wait = self._rate_limit_wait(response)
                if wait is not None:
                    if waited_for_limit or wait > MAX_RATE_LIMIT_WAIT:
                        raise SourceError(
                            f"{url}: HTTP {response.status}, rate limited"
                        )
                    waited_for_limit = True
                    self._sleep(wait)
                    continue
                if response.status >= 500:
                    problem = f"HTTP {response.status}"
                else:
                    problem = flaw(response) if flaw else None
                    if problem is None:
                        return response
            failures += 1
            if failures == ATTEMPTS:
                raise SourceError(f"{url}: {problem}")
            self._sleep(failures)  # 1 second, then 2

    def _rate_limit_wait(self, response: Response) -> float | None:
        """Seconds the host says to wait, or None if it did not say."""
        if response.status not in (403, 429):
            return None
        headers = {key.lower(): value for key, value in response.headers.items()}
        try:
            if "retry-after" in headers:
                return max(int(headers["retry-after"]), 0)
            if headers.get("x-ratelimit-remaining") == "0":
                return max(int(headers["x-ratelimit-reset"]) - self._now(), 1)
        except (KeyError, ValueError):
            pass
        return None


def _incomplete(response: Response) -> str | None:
    """A search that timed out answers with only some of the results."""
    try:
        data = json.loads(response.body)
    except (ValueError, RecursionError):
        return None  # not this check's business: _json reports it
    if isinstance(data, dict) and data.get("incomplete_results"):
        return "incomplete results"
    return None


def _json(url: str, response: Response) -> object:
    """The body of a successful response."""
    if response.status != 200:
        raise SourceError(f"{url}: HTTP {response.status}")
    try:
        return json.loads(response.body)
    except (ValueError, RecursionError) as error:
        raise SourceError(f"{url}: the response is not JSON") from error


def _field(url: str, data: object, key: str, kind: type, optional: bool = False):
    """`data[key]`, checked: a host's answer is not to be taken on trust."""
    if not isinstance(data, dict):
        raise SourceError(f"{url}: unexpected response, no object holding {key!r}")
    value = data.get(key)
    if value is None and optional:
        return None
    # Not isinstance: true and false would pass for numbers.
    if type(value) is not kind:
        raise SourceError(f"{url}: unexpected response, bad or missing {key!r}")
    return value
