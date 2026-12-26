"""Keep the mods' discussion threads in a GitHub repository's Discussions."""

import json
import time
from collections.abc import Callable, Mapping
from urllib.error import HTTPError
from urllib.request import urlopen

from openmodcatalogue.feedback import CATEGORY, REACTIONS, FeedbackError, Thread
from openmodcatalogue.sources.base import SourceError
from openmodcatalogue.sources.github import (
    API,
    TIMEOUT,
    Response,
    Retrying,
    _field,
    _json,
    _request,
)

GRAPHQL = f"{API}/graphql"
# Less than the source's: the two waits add up within one build's time limit,
# and the mods matter more than their counts.
MAX_TOTAL_RATE_LIMIT_WAIT = 600  # seconds

_TRUSTED = ("OWNER", "MEMBER", "COLLABORATOR")
# GraphQL's names for the reactions, in the order of REACTIONS.
_CONTENTS = dict(zip(
    ("THUMBS_UP", "THUMBS_DOWN", "LAUGH", "HOORAY", "CONFUSED", "HEART",
     "ROCKET", "EYES"),
    REACTIONS,
    strict=True,
))

_LOOKUP = """
query($owner: String!, $name: String!) {
  repository(owner: $owner, name: $name) {
    id
    hasDiscussionsEnabled
    discussionCategories(first: 25) { nodes { id name } }
  }
}
"""
_LIST = """
query($owner: String!, $name: String!, $categoryId: ID!, $after: String) {
  repository(owner: $owner, name: $name) {
    # Oldest first: the default order is by last update, where a thread that
    # is updated between two pages can be missed.
    discussions(
      first: 100, after: $after, categoryId: $categoryId,
      orderBy: {field: CREATED_AT, direction: ASC}
    ) {
      pageInfo { hasNextPage endCursor }
      nodes {
        url
        body
        createdAt
        authorAssociation
        author { __typename }
        comments { totalCount }
        reactionGroups { content reactors { totalCount } }
      }
    }
  }
}
"""
_CREATE = """
mutation($repositoryId: ID!, $categoryId: ID!, $title: String!, $body: String!) {
  createDiscussion(input: {
    repositoryId: $repositoryId, categoryId: $categoryId,
    title: $title, body: $body
  }) {
    discussion { url createdAt }
  }
}
"""

# (url, request headers, body); raises OSError on network failure.
PostTransport = Callable[[str, Mapping[str, str], bytes], Response]


def _urllib_post(url: str, headers: Mapping[str, str], data: bytes) -> Response:
    try:
        with urlopen(_request(url, headers, data), timeout=TIMEOUT) as response:
            return Response(response.status, dict(response.headers), response.read())
    except HTTPError as error:
        with error:
            return Response(error.code, dict(error.headers), b"")


class _Unavailable(FeedbackError):
    """The repository is not set up to hold the threads."""


class GitHubDiscussions(Retrying):
    """A repository's discussions in one category, through the GraphQL API."""

    def __init__(
        self,
        repository: str,
        token: str,
        *,
        transport: PostTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        now: Callable[[], float] = time.time,
    ):
        super().__init__(sleep, now)
        self._owner, _, self._name = repository.partition("/")
        self._headers = {
            "Authorization": f"bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "openmodcatalogue",
        }
        self._transport = transport or _urllib_post
        self._ids: tuple[str, str] | None = None  # the repository's, the category's

    def threads(self) -> list[Thread]:
        _, category = self._lookup()
        variables = {
            "owner": self._owner,
            "name": self._name,
            "categoryId": category,
            "after": None,
        }
        threads = []
        cursors = set()
        while True:
            data = self._query(_LIST, variables)
            try:
                repository = _field(GRAPHQL, data, "repository", dict)
                found = _field(GRAPHQL, repository, "discussions", dict)
                threads += map(_thread, _field(GRAPHQL, found, "nodes", list))
                info = _field(GRAPHQL, found, "pageInfo", dict)
                if not _field(GRAPHQL, info, "hasNextPage", bool):
                    return threads
                cursor = _field(GRAPHQL, info, "endCursor", str)
            except SourceError as error:
                raise _failed(error) from error
            if not cursor or cursor in cursors:
                raise FeedbackError(f"{GRAPHQL}: the next page is one already read")
            cursors.add(cursor)
            variables = {**variables, "after": cursor}

    def create(self, title: str, body: str) -> Thread:
        repository, category = self._lookup()
        variables = {
            "repositoryId": repository,
            "categoryId": category,
            "title": title,
            "body": body,
        }
        # Sent once only: after a failure the thread may exist all the same,
        # and a second request would start another.
        try:
            data = self._data(self._send(_CREATE, variables))
            payload = _field(GRAPHQL, data, "createDiscussion", dict)
            discussion = _field(GRAPHQL, payload, "discussion", dict)
            return Thread(
                url=_field(GRAPHQL, discussion, "url", str),
                body=body,
                created_at=_field(GRAPHQL, discussion, "createdAt", str),
                trusted=True,
                reactions=dict.fromkeys(REACTIONS, 0),
                comments=0,
            )
        except Exception as error:
            raise _failed(error) from error

    def _lookup(self) -> tuple[str, str]:
        """The ids of the repository and of the category, asked for once."""
        if self._ids is not None:
            return self._ids
        where = f"{self._owner}/{self._name}"
        data = self._query(_LOOKUP, {"owner": self._owner, "name": self._name})
        try:
            repository = _field(GRAPHQL, data, "repository", dict)
            if not _field(GRAPHQL, repository, "hasDiscussionsEnabled", bool):
                raise _Unavailable(f"Discussions is not turned on in {where}")
            categories = _field(GRAPHQL, repository, "discussionCategories", dict)
            for category in _field(GRAPHQL, categories, "nodes", list):
                if _field(GRAPHQL, category, "name", str) == CATEGORY:
                    self._ids = (
                        _field(GRAPHQL, repository, "id", str),
                        _field(GRAPHQL, category, "id", str),
                    )
                    return self._ids
        except SourceError as error:
            raise _failed(error) from error
        raise _Unavailable(f"{where} has no discussion category named {CATEGORY}")

    def _query(self, query: str, variables: Mapping[str, object]) -> object:
        """The data a query answers with. A query is safe to send again."""
        try:
            return self._data(
                self._retrying(GRAPHQL, lambda: self._send(query, variables))
            )
        except Exception as error:
            raise _failed(error) from error

    def _send(self, query: str, variables: Mapping[str, object]) -> Response:
        body = json.dumps({"query": query, "variables": variables}).encode()
        return self._transport(GRAPHQL, self._headers, body)

    def _data(self, response: Response) -> object:
        answer = _json(GRAPHQL, response)
        errors = answer.get("errors") if isinstance(answer, dict) else None
        if errors:
            raise FeedbackError(f"{GRAPHQL}: {_messages(errors)}")
        return _field(GRAPHQL, answer, "data", dict)

    def _total_wait_limit(self) -> float:
        return MAX_TOTAL_RATE_LIMIT_WAIT

    def _rate_limit_wait(self, response: Response) -> float | None:
        # GraphQL can report its rate limit in a 200 answer.
        if response.status == 200 and _is_rate_limited(response.body):
            response = Response(403, response.headers, response.body)
        return super()._rate_limit_wait(response)


def open_feedback(
    repository: str | None,
    token: str | None,
    log: Callable[[str], None],
    **kwargs,
) -> GitHubDiscussions | None:
    """The discussions of `repository`, or None if feedback is definitely off.

    Says why in one line, unless no repository was asked for at all. None
    clears every mod's feedback, so a failure to ask GitHub does not give it:
    the host returned then asks again when used, and if that fails too, the
    last build's values are kept.
    """
    if repository is None:
        return None
    owner, _, name = repository.partition("/")
    if not owner or not name:
        log(f"feedback is off: the repository {repository!r} is not owner/repo")
        return None
    if not token:
        log("feedback is off: feedback needs a token, in GITHUB_TOKEN")
        return None
    host = GitHubDiscussions(repository, token, **kwargs)
    try:
        host._lookup()
    except _Unavailable as error:
        log(f"feedback is off: {_one_line(str(error))}")
        return None
    except FeedbackError:
        pass  # reported, once, by whoever next asks for the threads
    return host


def _thread(node: object) -> Thread:
    """One discussion as listed; raises SourceError if it is not one."""
    url = _field(GRAPHQL, node, "url", str)
    association = _field(GRAPHQL, node, "authorAssociation", str)
    # A deleted account has no author.
    author = _field(GRAPHQL, node, "author", dict, optional=True)
    trusted = author is not None and (
        _field(GRAPHQL, author, "__typename", str) == "Bot" or association in _TRUSTED
    )
    reactions = dict.fromkeys(REACTIONS, 0)
    for group in _field(GRAPHQL, node, "reactionGroups", list, optional=True) or []:
        key = _CONTENTS.get(_field(GRAPHQL, group, "content", str))
        if key is not None:
            reactors = _field(GRAPHQL, group, "reactors", dict)
            reactions[key] = _field(GRAPHQL, reactors, "totalCount", int)
    comments = _field(GRAPHQL, node, "comments", dict)
    return Thread(
        url=url,
        body=_field(GRAPHQL, node, "body", str),
        created_at=_field(GRAPHQL, node, "createdAt", str),
        trusted=trusted,
        reactions=reactions,
        comments=_field(GRAPHQL, comments, "totalCount", int),
    )


def _is_rate_limited(body: bytes) -> bool:
    try:
        errors = json.loads(body).get("errors")
        return any(error.get("type") == "RATE_LIMITED" for error in errors)
    except (ValueError, RecursionError, AttributeError, TypeError):
        return False


def _messages(errors: object) -> str:
    try:
        return "; ".join(str(error["message"]) for error in errors)
    except (KeyError, TypeError):
        return "the response reports errors"


def _failed(error: Exception) -> FeedbackError:
    return FeedbackError(_one_line(str(error) or type(error).__name__))


def _one_line(text: str) -> str:
    return " ".join(text.split())[:200]
