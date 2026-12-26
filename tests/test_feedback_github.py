import json
from dataclasses import replace
from urllib.request import Request

import pytest

from openmodcatalogue import feedback_github
from openmodcatalogue.feedback import REACTIONS, FeedbackError, apply_feedback
from openmodcatalogue.feedback_github import (
    GRAPHQL,
    GitHubDiscussions,
    open_feedback,
)
from openmodcatalogue.model import Mod
from openmodcatalogue.sources.github import Response

NOW = 1_000_000.0
MOD = Mod(
    identity="github:a/b", source="github", repo_url="https://github.com/a/b",
    id="b", name="B", version="1", description=None, authors=(), license=None,
    homepage=None, game_version=None, depends=(), release_tag="v1",
    published_at="2026-12-01T00:00:00Z", asset_name="b.mod.zip",
    asset_uploaded_at="2026-12-01T00:00:00Z", download_url="https://x.test/b",
    size=1, sha256="0" * 64, stars=None, downloads=None, pushed_at=None,
    archived=False, fork=False, stale_since=None,
)


class FakeTransport:
    """Answers each request with the next queued response."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def __call__(self, url, headers, data):
        self.calls.append((url, dict(headers), json.loads(data)))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response


def answer(value, status=200, headers=None):
    return Response(status, headers or {}, json.dumps(value).encode())


def lookup(enabled=True, categories=(("C_general", "General"), ("C_mods", "Mods"))):
    return answer({"data": {"repository": {
        "id": "R_1",
        "hasDiscussionsEnabled": enabled,
        "discussionCategories": {
            "nodes": [{"id": i, "name": n} for i, n in categories]
        },
    }}})


def node(number=1, association="NONE", author="User", groups=(), comments=0):
    return {
        "url": f"https://github.com/o/r/discussions/{number}",
        "body": f"body {number}",
        "createdAt": "2026-12-01T00:00:00Z",
        "authorAssociation": association,
        "author": None if author is None else {"__typename": author},
        "comments": {"totalCount": comments},
        "reactionGroups": [
            {"content": content, "reactors": {"totalCount": count}}
            for content, count in groups
        ],
    }


def page(*nodes, cursor=None):
    return answer({"data": {"repository": {"discussions": {
        "pageInfo": {"hasNextPage": cursor is not None, "endCursor": cursor},
        "nodes": list(nodes),
    }}}})


def created(url="https://github.com/o/r/discussions/9"):
    return answer({"data": {"createDiscussion": {"discussion": {
        "url": url, "createdAt": "2026-12-26T00:00:00Z",
    }}}})


def make(*responses):
    transport = FakeTransport(*responses)
    sleeps = []
    host = GitHubDiscussions(
        "o/r", "tok", transport=transport, sleep=sleeps.append, now=lambda: NOW
    )
    return host, transport, sleeps


def opened(*responses, repository="o/r", token="tok"):
    transport = FakeTransport(*responses)
    logged = []
    host = open_feedback(
        repository, token, logged.append, transport=transport, sleep=lambda _: None
    )
    return host, transport, logged


def test_threads_reads_every_page_with_the_category_and_cursor_in_variables():
    host, transport, _ = make(
        lookup(), page(node(1), cursor="next"), page(node(2, comments=4))
    )

    threads = host.threads()

    assert [t.url[-1] for t in threads] == ["1", "2"]
    assert threads[1].comments == 4
    assert threads[0].body == "body 1"
    assert threads[0].created_at == "2026-12-01T00:00:00Z"
    assert [call[2]["variables"] for call in transport.calls[1:]] == [
        {"owner": "o", "name": "r", "categoryId": "C_mods", "after": None},
        {"owner": "o", "name": "r", "categoryId": "C_mods", "after": "next"},
    ]
    assert "C_mods" not in transport.calls[1][2]["query"]


def test_every_request_is_to_the_graphql_address_with_the_token():
    host, transport, _ = make(lookup(), page(cursor="a"), page(), created())
    host.threads()
    host.create("t", "b")

    assert GRAPHQL == "https://api.github.com/graphql"
    assert len(transport.calls) == 4  # the lookup is made once
    for url, headers, _body in transport.calls:
        assert url == GRAPHQL
        assert headers["Authorization"] == "bearer tok"


def test_the_token_is_not_forwarded_on_a_redirect(monkeypatch):
    seen = []

    def fake_urlopen(request: Request, timeout):
        seen.append(request)
        raise OSError("stop")

    monkeypatch.setattr(feedback_github, "urlopen", fake_urlopen)
    with pytest.raises(OSError):
        feedback_github._urllib_post(GRAPHQL, {"Authorization": "bearer tok"}, b"{}")

    (request,) = seen
    assert request.get_method() == "POST"
    assert request.data == b"{}"
    assert request.unredirected_hdrs == {"Authorization": "bearer tok"}
    assert "Authorization" not in request.headers


@pytest.mark.parametrize(
    ("association", "author", "trusted"),
    [
        ("NONE", "Bot", True),
        ("OWNER", "User", True),
        ("MEMBER", "User", True),
        ("COLLABORATOR", "User", True),
        ("CONTRIBUTOR", "User", False),
        ("NONE", "User", False),
        ("NONE", None, False),
        ("OWNER", None, False),
    ],
)
def test_who_is_trusted(association, author, trusted):
    host, _, _ = make(lookup(), page(node(association=association, author=author)))

    assert host.threads()[0].trusted is trusted


def test_reactions_are_named_as_in_the_index_and_missing_ones_are_zero():
    groups = [("THUMBS_UP", 3), ("THUMBS_DOWN", 2), ("HEART", 1), ("NEW_ONE", 9)]
    host, _, _ = make(lookup(), page(node(groups=groups)))

    reactions = host.threads()[0].reactions

    assert reactions == {**dict.fromkeys(REACTIONS, 0), "+1": 3, "-1": 2, "heart": 1}


def test_every_reaction_name_is_mapped():
    names = ("THUMBS_UP", "THUMBS_DOWN", "LAUGH", "HOORAY", "CONFUSED", "HEART",
             "ROCKET", "EYES")
    host, _, _ = make(lookup(), page(node(groups=list(zip(names, range(1, 9))))))

    assert host.threads()[0].reactions == dict(zip(REACTIONS, range(1, 9)))


@pytest.mark.parametrize(
    "response",
    [
        answer({"data": None, "errors": [{"message": "Something\nwent wrong"}]}),
        answer({"data": {"repository": None}}),
        answer({"data": {"repository": {"discussions": None}}}),
        answer([]),
        Response(200, {}, b"<html>"),
        Response(401, {}, b""),
        page({**node(), "url": None}),
        page({**node(), "comments": {"totalCount": True}}),
        page(None),
    ],
)
def test_a_bad_answer_is_a_one_line_feedback_error(response):
    host, _, _ = make(lookup(), response)

    with pytest.raises(FeedbackError) as error:
        host.threads()
    assert "\n" not in str(error.value)


def test_a_failing_second_page_gives_nothing():
    host, _, _ = make(lookup(), page(node(), cursor="a"), *[OSError("down")] * 3)

    with pytest.raises(FeedbackError, match="down"):
        host.threads()


@pytest.mark.parametrize("cursor", ["a", ""])
def test_paging_that_does_not_move_on_is_an_error(cursor):
    host, _, _ = make(lookup(), page(cursor="a"), page(cursor=cursor))

    with pytest.raises(FeedbackError):
        host.threads()


def test_a_category_that_has_gone_is_an_error():
    host, _, _ = make(lookup(categories=()))

    with pytest.raises(FeedbackError, match="Mods"):
        host.threads()


def test_listing_is_retried_after_a_passing_failure():
    host, _, sleeps = make(lookup(), Response(502, {}, b""), page(node()))

    assert len(host.threads()) == 1
    assert sleeps == [1]


@pytest.mark.parametrize("status", [200, 403])
def test_listing_waits_out_a_rate_limit(status):
    limited = answer(
        {"errors": [{"type": "RATE_LIMITED", "message": "limit"}]},
        status,
        {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(NOW) + 30)},
    )
    host, _, sleeps = make(lookup(), limited, page(node()))

    assert len(host.threads()) == 1
    assert sleeps == [30]


def test_create_sends_the_text_as_variables_and_returns_the_new_thread():
    host, transport, _ = make(lookup(), created())
    title, body = 'A "mod" (a/b)', "<!-- mod: github:a/b -->\n\n}{"

    thread = host.create(title, body)

    sent = transport.calls[1][2]
    assert sent["variables"] == {
        "repositoryId": "R_1", "categoryId": "C_mods", "title": title, "body": body,
    }
    assert "createDiscussion" in sent["query"]
    assert title not in sent["query"] and body not in sent["query"]
    assert thread.url == "https://github.com/o/r/discussions/9"
    assert thread.body == body
    assert thread.trusted
    assert thread.reactions == dict.fromkeys(REACTIONS, 0)
    assert thread.comments == 0


@pytest.mark.parametrize(
    "response",
    [
        OSError("connection reset"),
        Response(502, {}, b""),
        Response(403, {"retry-after": "1"}, b""),
        answer({"errors": [{"message": "no"}]}),
        answer({"data": {"createDiscussion": None}}),
    ],
)
def test_create_is_sent_only_once(response):
    host, transport, sleeps = make(lookup(), response, created())

    with pytest.raises(FeedbackError):
        host.create("t", "b")
    assert len(transport.calls) == 2
    assert sleeps == []


def test_open_feedback_returns_a_host_ready_to_use():
    host, transport, logged = opened(lookup(), page(node()))

    assert len(host.threads()) == 1
    assert len(transport.calls) == 2
    assert logged == []


def test_open_feedback_without_a_repository_says_nothing():
    host, transport, logged = opened(repository=None)

    assert (host, transport.calls, logged) == (None, [], [])


@pytest.mark.parametrize(
    ("kwargs", "responses", "words"),
    [
        ({"repository": ""}, [], "repository"),
        ({"repository": "no-slash"}, [], "owner/repo"),
        ({"token": None}, [], "feedback needs a token"),
        ({"token": ""}, [], "feedback needs a token"),
        ({}, [lookup(enabled=False)], "Discussions"),
        ({}, [lookup(categories=(("C", "mods"),))], "Mods"),
    ],
)
def test_open_feedback_says_in_one_line_why_it_is_off(kwargs, responses, words):
    host, _, logged = opened(*responses, **kwargs)

    assert host is None
    (line,) = logged
    assert line.startswith("feedback")
    assert words in line
    assert "\n" not in line


# Each is what one start-up lookup, with its retries, gets.
FAILURES = {
    "network": [OSError("down")] * 3,
    "server": [Response(502, {}, b"")] * 3,
    "rate limit": [Response(429, {"retry-after": "100000"}, b"")],
    "refused": [Response(401, {}, b"")],
    "not found": [answer({"data": {"repository": None}, "errors": [
        {"type": "NOT_FOUND", "message": "Could not resolve"}]})],
    "not json": [Response(200, {}, b"<html>")],
    "wrong shape": [answer({"data": {"repository": {}}})],
    "bug": [RuntimeError("odd\nfailure")],
}


@pytest.mark.parametrize("failure", FAILURES)
def test_a_failure_to_ask_at_start_keeps_the_last_builds_values(failure):
    # None would mean feedback is off, which clears every mod's values.
    host, _, logged = opened(*FAILURES[failure] * 2)

    assert host is not None
    assert logged == []
    with pytest.raises(FeedbackError) as error:
        host.threads()
    assert "\n" not in str(error.value)


def test_a_host_that_failed_at_start_asks_again_on_first_use():
    host, _, _ = opened(*[OSError("down")] * 3, lookup(), page(node()))

    assert len(host.threads()) == 1


def test_a_build_that_cannot_ask_github_keeps_values_and_prints_one_line():
    previous = replace(
        MOD,
        discussion_url="https://github.com/o/r/discussions/3",
        reactions=dict.fromkeys(REACTIONS, 2),
        comments=5,
        had_discussion=True,
    )
    host, _, logged = opened(*[OSError("down")] * 6)

    (mod,) = apply_feedback([MOD], {MOD.identity: previous}, host, logged.append)

    assert mod == previous
    assert len(logged) == 1


def test_threads_are_listed_oldest_first_so_paging_is_stable():
    from openmodcatalogue import feedback_github

    assert "orderBy: {field: CREATED_AT, direction: ASC}" in feedback_github._LIST
