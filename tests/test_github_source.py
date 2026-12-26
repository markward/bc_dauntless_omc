import json
from email.message import Message
from http.client import IncompleteRead
from io import BytesIO
from pathlib import Path
from urllib.error import HTTPError

import pytest

from openmodcatalogue.model import Asset, Release, RepoRecord
from openmodcatalogue.sources import github
from openmodcatalogue.sources.base import ResultCapError, SourceError
from openmodcatalogue.sources.github import GitHubSource, Response

FIXTURES = Path(__file__).parent / "fixtures" / "github"
NOW = 1_000_000.0

SEARCH = (
    "https://api.github.com/search/repositories"
    "?q=topic:my-mods+fork:true+is:public&per_page=100&page="
)
LATEST = "https://api.github.com/repos/alice/alpha/releases/latest"
REPO = RepoRecord(
    source="github",
    owner="alice",
    name="alpha",
    url="https://github.com/alice/alpha",
    stars=5,
    pushed_at="2026-11-30T12:00:00Z",
    archived=False,
    fork=False,
)
ASSET = Asset(
    name="alpha.mod.zip",
    size=2048,
    download_url="https://github.com/alice/alpha/releases/download/v1.0.0/alpha.mod.zip",
    uploaded_at="2026-11-30T12:05:00Z",
    downloads=17,
)


class FakeTransport:
    """Answers each URL with its queued responses, in order."""

    def __init__(self, responses):
        self.responses = {url: list(queue) for url, queue in responses.items()}
        self.calls = []

    def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        response = self.responses[url].pop(0)
        if isinstance(response, Exception):
            raise response
        return response


class FakeDownloader:
    """Writes the queued bytes, or raises the queued error."""

    def __init__(self, *results):
        self.results = list(results)
        self.calls = []

    def __call__(self, url, headers, dest):
        self.calls.append((url, dict(headers), dest))
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        dest.write_bytes(result)


def ok(fixture):
    return Response(200, {}, (FIXTURES / fixture).read_bytes())


def body(value):
    return Response(200, {}, json.dumps(value).encode())


def status(code, headers=None):
    return Response(code, headers or {}, b"")


def make(responses=None, **kwargs):
    transport = FakeTransport(responses or {})
    sleeps = []
    source = GitHubSource(
        transport=transport, sleep=sleeps.append, now=lambda: NOW, **kwargs
    )
    return source, transport, sleeps


def search_pages():
    return {
        SEARCH + "1": [ok("search_page1.json")],
        SEARCH + "2": [ok("search_page2.json")],
    }


def test_discover_pages_and_maps_fields():
    source, _, _ = make(search_pages())

    alpha, beta, gamma = source.discover("my-mods")

    assert alpha == REPO
    assert (beta.owner, beta.name, beta.stars) == ("bob", "beta", 0)
    assert beta.fork and not beta.archived
    assert gamma.archived and not gamma.fork


def test_discover_query_includes_topic_forks_and_public():
    source, transport, _ = make(search_pages())

    list(source.discover("my-mods"))

    assert [url for url, _ in transport.calls] == [SEARCH + "1", SEARCH + "2"]


def test_discover_yields_each_repository_once():
    first = json.loads((FIXTURES / "search_page1.json").read_bytes())
    # The results shifted between requests: page 2 repeats a repository.
    second = {"total_count": 3, "items": [first["items"][1]]}
    source, _, _ = make({SEARCH + "1": [body(first)], SEARCH + "2": [body(second)]})

    assert [repo.name for repo in source.discover("my-mods")] == ["alpha", "beta"]


def test_discover_raises_when_a_page_is_empty_too_soon():
    source, transport, _ = make(
        {
            SEARCH + "1": [ok("search_page1.json")],
            SEARCH + "2": [body({"total_count": 3, "items": []})],
        }
    )

    with pytest.raises(SourceError, match=r"page=2: .*2 of 3"):
        list(source.discover("my-mods"))
    assert len(transport.calls) == 2


def test_discover_with_no_results_ends_normally():
    source, transport, _ = make(
        {SEARCH + "1": [body({"total_count": 0, "items": []})]}
    )

    assert list(source.discover("my-mods")) == []
    assert len(transport.calls) == 1


def test_discover_over_cap_raises_before_yielding():
    page = json.loads((FIXTURES / "search_page1.json").read_bytes())
    page["total_count"] = 1001
    source, _, _ = make({SEARCH + "1": [body(page)]})

    with pytest.raises(ResultCapError):
        next(iter(source.discover("my-mods")))


def incomplete_page():
    page = json.loads((FIXTURES / "search_page1.json").read_bytes())
    page["incomplete_results"] = True
    return body(page)


def test_incomplete_search_is_retried_then_succeeds():
    pages = search_pages()
    pages[SEARCH + "1"].insert(0, incomplete_page())
    source, _, sleeps = make(pages)

    assert [r.name for r in source.discover("my-mods")] == ["alpha", "beta", "gamma"]
    assert sleeps == [1]


def test_three_incomplete_searches_raise_source_error():
    source, transport, sleeps = make({SEARCH + "1": [incomplete_page()] * 3})

    with pytest.raises(SourceError, match="page=1: incomplete results"):
        next(iter(source.discover("my-mods")))
    assert len(transport.calls) == 3
    assert sleeps == [1, 2]


def test_incomplete_searches_and_server_errors_share_the_attempts():
    source, transport, _ = make(
        {SEARCH + "1": [status(500), incomplete_page(), status(502)]}
    )

    with pytest.raises(SourceError, match="502"):
        next(iter(source.discover("my-mods")))
    assert len(transport.calls) == 3


def test_latest_release_maps_assets():
    source, _, _ = make({LATEST: [ok("release_latest.json")]})

    release = source.latest_release(REPO)

    assert release == Release(
        tag="v1.0.0",
        published_at="2026-11-30T12:10:00Z",
        assets=(
            ASSET,
            Asset(
                name="notes.txt",
                size=12,
                download_url="https://github.com/alice/alpha/releases/download/v1.0.0/notes.txt",
                uploaded_at="2026-11-30T12:05:00Z",
                downloads=3,
            ),
        ),
    )


def test_absent_host_numbers_are_none():
    page = json.loads((FIXTURES / "search_page2.json").read_bytes())
    page["total_count"] = 1
    del page["items"][0]["stargazers_count"]
    release = json.loads((FIXTURES / "release_latest.json").read_bytes())
    del release["assets"][0]["download_count"]
    source, _, _ = make({SEARCH + "1": [body(page)], LATEST: [body(release)]})

    assert next(iter(source.discover("my-mods"))).stars is None
    assert source.latest_release(REPO).assets[0].downloads is None


def test_latest_release_404_is_none():
    source, _, _ = make({LATEST: [status(404)]})

    assert source.latest_release(REPO) is None


@pytest.mark.parametrize(
    "response",
    [
        b"<html>oops</html>",
        b"\xff",
        b"[]",
        b"{}",
        b'{"total_count": "3", "items": []}',
        b'{"total_count": 1, "items": {}}',
        b'{"total_count": 1, "items": ["alpha"]}',
        b'{"total_count": 1, "items": [{"name": "alpha", "owner": null}]}',
    ],
)
def test_malformed_search_body_raises_source_error(response):
    source, _, _ = make({SEARCH + "1": [Response(200, {}, response)]})

    with pytest.raises(SourceError):
        list(source.discover("my-mods"))


@pytest.mark.parametrize(
    "response",
    [
        b"not json",
        b"null",
        b'{"tag_name": "v1"}',
        b'{"tag_name": "v1", "published_at": "x", "assets": null}',
        b'{"tag_name": "v1", "published_at": "x", "assets": [{"name": 7}]}',
    ],
)
def test_malformed_release_body_raises_source_error(response):
    source, _, _ = make({LATEST: [Response(200, {}, response)]})

    with pytest.raises(SourceError):
        source.latest_release(REPO)


def test_token_sent_only_when_given():
    expected = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "openmodcatalogue",
    }
    source, transport, _ = make({LATEST: [status(404)]})
    source.latest_release(REPO)
    assert transport.calls[0][1] == expected

    source, transport, _ = make({LATEST: [status(404)]}, token="secret")
    source.latest_release(REPO)
    assert transport.calls[0][1] == {**expected, "Authorization": "Bearer secret"}


def test_server_error_is_retried_then_succeeds():
    source, _, sleeps = make(
        {LATEST: [status(500), status(500), ok("release_latest.json")]}
    )

    assert source.latest_release(REPO).tag == "v1.0.0"
    assert sleeps == [1, 2]


def test_three_server_errors_raise_source_error():
    source, transport, sleeps = make({LATEST: [status(503)] * 3})

    with pytest.raises(SourceError, match=f"{LATEST}.*503"):
        source.latest_release(REPO)
    assert len(transport.calls) == 3
    assert sleeps == [1, 2]


@pytest.mark.parametrize("error", [OSError("unreachable"), IncompleteRead(b"")])
def test_network_error_is_retried_then_raises_source_error(error):
    source, transport, sleeps = make({LATEST: [error] * 3})

    with pytest.raises(SourceError, match=LATEST):
        source.latest_release(REPO)
    assert len(transport.calls) == 3
    assert sleeps == [1, 2]


def test_rate_limit_waits_for_retry_after_then_retries():
    source, _, sleeps = make(
        {LATEST: [status(429, {"Retry-After": "7"}), ok("release_latest.json")]}
    )

    assert source.latest_release(REPO).tag == "v1.0.0"
    assert sleeps == [7]


@pytest.mark.parametrize("reset, wait", [(NOW + 30, 30), (NOW - 30, 1)])
def test_rate_limit_waits_until_reset(reset, wait):
    headers = {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(reset))}
    source, _, sleeps = make({LATEST: [status(403, headers), status(404)]})

    assert source.latest_release(REPO) is None
    assert sleeps == [wait]


def test_rate_limit_is_retried_only_once():
    limited = status(429, {"retry-after": "7"})
    source, transport, sleeps = make({LATEST: [limited, limited]})

    with pytest.raises(SourceError, match="429"):
        source.latest_release(REPO)
    assert len(transport.calls) == 2
    assert sleeps == [7]


def test_rate_limit_reset_too_far_away_raises_source_error():
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW) + 2000)}
    source, transport, sleeps = make({LATEST: [status(403, headers)]})

    with pytest.raises(SourceError, match="403"):
        source.latest_release(REPO)
    assert len(transport.calls) == 1
    assert sleeps == []


@pytest.mark.parametrize(
    "code, headers",
    [(422, {}), (403, {"x-ratelimit-remaining": "12"}), (429, {"retry-after": "soon"})],
)
def test_other_client_error_raises_immediately(code, headers):
    source, transport, sleeps = make({LATEST: [status(code, headers)]})

    with pytest.raises(SourceError, match=str(code)):
        source.latest_release(REPO)
    assert len(transport.calls) == 1
    assert sleeps == []


def test_download_uses_asset_url_and_destination(tmp_path):
    downloader = FakeDownloader(b"zip bytes")
    source, _, _ = make(downloader=downloader, token="secret")
    dest = tmp_path / "out"

    source.download(ASSET, dest)

    assert dest.read_bytes() == b"zip bytes"
    ((url, headers, path),) = downloader.calls
    assert (url, path) == (ASSET.download_url, dest)
    # Public assets need no token, so it does not travel to them.
    assert headers == {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "openmodcatalogue",
    }


def test_download_failure_raises_source_error(tmp_path):
    downloader = FakeDownloader(*[OSError("reset")] * 3)
    source, _, sleeps = make(downloader=downloader)

    with pytest.raises(SourceError, match=ASSET.download_url):
        source.download(ASSET, tmp_path / "out")
    assert sleeps == [1, 2]


def http_error(code):
    return HTTPError(ASSET.download_url, code, "no", Message(), None)


def test_download_client_error_raises_immediately(tmp_path):
    downloader = FakeDownloader(http_error(404))
    source, _, sleeps = make(downloader=downloader)

    with pytest.raises(SourceError, match="404"):
        source.download(ASSET, tmp_path / "out")
    assert sleeps == []


def test_download_server_error_is_retried(tmp_path):
    downloader = FakeDownloader(http_error(502), b"zip bytes")
    source, _, sleeps = make(downloader=downloader)

    source.download(ASSET, tmp_path / "out")

    assert sleeps == [1]


def test_token_is_not_forwarded_on_redirect():
    request = github._request(ASSET.download_url, {"Authorization": "Bearer secret"})

    assert request.get_header("Authorization") == "Bearer secret"
    assert "Authorization" not in request.headers  # only these follow redirects


class FakeHTTPBody(BytesIO):
    def __init__(self, data, headers):
        super().__init__(data)
        self.headers = headers


def test_truncated_download_is_a_network_error():
    with pytest.raises(OSError):
        github._copy(FakeHTTPBody(b"abc", {"Content-Length": "4"}), BytesIO())


@pytest.mark.parametrize("headers", [{"Content-Length": "3"}, {}])
def test_complete_download_is_copied(headers):
    dest = BytesIO()

    github._copy(FakeHTTPBody(b"abc", headers), dest)

    assert dest.getvalue() == b"abc"


def test_transport_turns_an_http_error_into_a_response(monkeypatch):
    headers = Message()
    headers["Retry-After"] = "7"

    def refuse(request, timeout):
        raise HTTPError(request.full_url, 429, "slow down", headers, BytesIO(b"no"))

    monkeypatch.setattr(github, "urlopen", refuse)

    response = github._urllib_transport(LATEST, {})

    assert response == Response(429, {"Retry-After": "7"}, b"")


def test_default_transport_and_downloader_need_no_setup():
    assert GitHubSource().name == "github"


# The repository's own files, and parts of a release file.

RAW_FILE = "https://raw.githubusercontent.com/alice/alpha/HEAD/mod-manifest.json"


def make_ranged(responses, plain=None):
    ranged = FakeTransport(responses)
    source, transport, sleeps = make(plain, range_transport=ranged, token="secret")
    return source, ranged, transport, sleeps


def test_latest_release_reads_the_checksum():
    digest = "sha256:" + "ab" * 32
    release = {
        "tag_name": "v1",
        "published_at": "2026-11-30T12:00:00Z",
        "assets": [
            {"name": "a.mod.zip", "size": 1, "browser_download_url": "u/a",
             "updated_at": "t", "download_count": 0, "digest": digest},
            {"name": "b.mod.zip", "size": 1, "browser_download_url": "u/b",
             "updated_at": "t", "download_count": 0, "digest": "md5:abcd"},
            {"name": "c.mod.zip", "size": 1, "browser_download_url": "u/c",
             "updated_at": "t", "download_count": 0},
        ],
    }
    source, _, _ = make({LATEST: [body(release)]})

    assets = source.latest_release(REPO).assets

    assert [asset.sha256 for asset in assets] == ["ab" * 32, None, None]


def test_read_file_asks_for_the_start_of_the_file_on_the_default_branch():
    source, ranged, _, _ = make_ranged({RAW_FILE: [Response(206, {}, b"{}")]})

    assert source.read_file(REPO, "mod-manifest.json", 500) == b"{}"

    ((url, headers),) = ranged.calls
    assert url == RAW_FILE
    assert headers["Range"] == "bytes=0-499"
    assert "Authorization" not in headers


def test_read_file_missing_is_none():
    source, _, _, _ = make_ranged({RAW_FILE: [status(404)]})

    assert source.read_file(REPO, "mod-manifest.json", 500) is None


def test_read_file_never_returns_more_than_asked():
    source, _, _, _ = make_ranged({RAW_FILE: [Response(206, {}, b"x" * 900)]})

    assert len(source.read_file(REPO, "mod-manifest.json", 500)) == 500


def test_read_file_when_the_range_is_ignored():
    source, _, transport, _ = make_ranged(
        {RAW_FILE: [status(200)]}, {RAW_FILE: [Response(200, {}, b"whole file")]}
    )

    assert source.read_file(REPO, "mod-manifest.json", 5) == b"whole"
    ((_, headers),) = transport.calls
    assert "Authorization" not in headers


def test_read_file_failure_raises_source_error():
    source, _, _, _ = make_ranged({RAW_FILE: [status(403)]})

    with pytest.raises(SourceError):
        source.read_file(REPO, "mod-manifest.json", 500)


def test_read_file_server_error_is_retried():
    source, _, _, sleeps = make_ranged(
        {RAW_FILE: [status(502), Response(206, {}, b"{}")]}
    )

    assert source.read_file(REPO, "mod-manifest.json", 500) == b"{}"
    assert sleeps == [1]


def test_read_range_asks_for_exactly_those_bytes():
    source, ranged, _, _ = make_ranged(
        {ASSET.download_url: [Response(206, {}, b"0123456789")]}
    )

    assert source.read_range(ASSET, 100, 110) == b"0123456789"

    ((url, headers),) = ranged.calls
    assert url == ASSET.download_url
    assert headers["Range"] == "bytes=100-109"
    assert "Authorization" not in headers


@pytest.mark.parametrize(
    "answer", [status(200), status(416), Response(206, {}, b"too short")]
)
def test_read_range_is_none_when_parts_cannot_be_served(answer):
    source, _, _, _ = make_ranged({ASSET.download_url: [answer]})

    assert source.read_range(ASSET, 100, 110) is None


def test_read_range_failure_raises_source_error():
    source, _, _, _ = make_ranged({ASSET.download_url: [status(404)]})

    with pytest.raises(SourceError):
        source.read_range(ASSET, 100, 110)


def test_range_transport_reads_the_body_only_of_a_partial_answer(monkeypatch):
    class Answer(BytesIO):
        def __init__(self, status):
            super().__init__(b"content")
            self.status = status
            self.headers = {}

    for code, expected in ((206, b"content"), (200, b"")):
        monkeypatch.setattr(github, "urlopen", lambda request, timeout, c=code: Answer(c))
        response = github._urllib_range_transport("https://host.test/f", {"Range": "bytes=0-6"})
        assert (response.status, response.body) == (code, expected)


def test_read_file_of_an_empty_file_is_empty():
    source, _, _, _ = make_ranged({RAW_FILE: [status(416)]})

    assert source.read_file(REPO, "mod-manifest.json", 500) == b""


def test_read_file_quotes_the_repository_and_path():
    odd = RepoRecord("github", "al ice", "a#b", "u", None, None, False, False)
    url = "https://raw.githubusercontent.com/al%20ice/a%23b/HEAD/dir/a%3Fb.json"
    source, ranged, _, _ = make_ranged({url: [Response(206, {}, b"{}")]})

    assert source.read_file(odd, "dir/a?b.json", 10) == b"{}"


def test_rate_limit_on_a_partial_read_waits_then_retries():
    source, _, _, sleeps = make_ranged(
        {ASSET.download_url: [status(429, {"Retry-After": "7"}), Response(206, {}, b"0123456789")]}
    )

    assert source.read_range(ASSET, 100, 110) == b"0123456789"
    assert sleeps == [7]


def test_total_rate_limit_waiting_is_capped_across_requests():
    limited = status(429, {"Retry-After": "800"})
    good = Response(206, {}, b"{}")
    source, _, _, sleeps = make_ranged({RAW_FILE: [limited, good, limited, good, limited, good]})

    assert source.read_file(REPO, "mod-manifest.json", 500) == b"{}"
    assert source.read_file(REPO, "mod-manifest.json", 500) == b"{}"
    with pytest.raises(SourceError):
        source.read_file(REPO, "mod-manifest.json", 500)

    assert sleeps == [800, 800]


@pytest.mark.parametrize("digest", ["SHA256:" + "AB" * 32, "sha256:abc", 5])
def test_unusable_checksum_is_ignored_or_refused(digest):
    release = {
        "tag_name": "v1",
        "published_at": "t",
        "assets": [{"name": "a.mod.zip", "size": 1, "browser_download_url": "u/a",
                    "updated_at": "t", "download_count": 0, "digest": digest}],
    }
    source, _, _ = make({LATEST: [body(release)] * 3})

    if isinstance(digest, str):
        assert source.latest_release(REPO).assets[0].sha256 is None
    else:
        with pytest.raises(SourceError):
            source.latest_release(REPO)
