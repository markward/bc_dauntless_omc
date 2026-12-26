from dataclasses import replace

import pytest

from openmodcatalogue.build import build
from openmodcatalogue.feedback import (
    FeedbackError,
    Thread,
    apply_feedback,
    liked,
    marker,
)
from openmodcatalogue.model import Previous
from tests.fakes import FakeFeedbackHost, reactions
from tests.test_build import NOW, TOPIC, as_previous, one_mod, run
from tests.test_writers import mod

ALPHA = "github:alice/alpha"
BETA = "github:bob/beta"
FIELDS = ("discussion_url", "reactions", "comments")


def thread(identity, number=1, *, created="2026-01-01T00:00:00Z", trusted=True, **kw):
    values = {"body": f"{marker(identity)}\n\nText.", "reactions": reactions(up=2), "comments": 3}
    values.update(kw)
    return Thread(
        f"https://forum.test/d/{number}",
        values["body"],
        created,
        trusted,
        values["reactions"],
        values["comments"],
    )


def apply(mods, host, previous=(), log=None):
    lines = [] if log is None else log
    return apply_feedback(mods, {m.identity: m for m in previous}, host, lines.append)


def feedback_of(entry):
    return tuple(getattr(entry, name) for name in FIELDS)


def had(identity, url="https://forum.test/d/9"):
    """A mod as the previous build published it, with a discussion."""
    return mod(
        identity, discussion_url=url, reactions=reactions(heart=1), comments=4,
        had_discussion=True,
    )


def test_marker_and_liked():
    assert marker("github:a/b") == "<!-- mod: github:a/b -->"
    assert liked(reactions(up=3, heart=2, hooray=1, rocket=1, down=2, confused=1, eyes=5)) == 4


def test_no_host_leaves_every_field_none():
    (result,) = apply([had(ALPHA)], None)

    assert feedback_of(result) == (None, None, None)


def test_thread_is_matched_by_its_marker():
    host = FakeFeedbackHost([thread(BETA, 2), thread(ALPHA, 1)])

    alpha, beta = apply([mod(ALPHA), mod(BETA)], host)

    assert feedback_of(alpha) == ("https://forum.test/d/1", reactions(up=2), 3)
    assert beta.discussion_url == "https://forum.test/d/2"
    assert host.create_calls == []


def test_marker_line_may_end_with_a_carriage_return():
    host = FakeFeedbackHost([thread(ALPHA, body=f"{marker(ALPHA)}\r\n\r\nby hand")])

    (result,) = apply([mod(ALPHA)], host)

    assert result.discussion_url == "https://forum.test/d/1"


@pytest.mark.parametrize(
    "body",
    [f"Hello\n{marker(ALPHA)}", f"\n{marker(ALPHA)}", f"{marker(ALPHA)} and more", ""],
)
def test_marker_anywhere_but_alone_on_the_first_line_is_ignored(body):
    host = FakeFeedbackHost([thread(ALPHA, 1, body=body)])

    (result,) = apply([mod(ALPHA)], host)

    assert result.discussion_url == "https://forum.test/d/2"  # a new one


def test_a_strangers_thread_never_counts_even_when_older():
    host = FakeFeedbackHost(
        [
            thread(ALPHA, 1, created="2025-01-01T00:00:00Z", trusted=False),
            thread(ALPHA, 2, created="2026-01-01T00:00:00Z"),
        ]
    )

    (result,) = apply([mod(ALPHA)], host)

    assert result.discussion_url == "https://forum.test/d/2"


def test_the_oldest_trusted_thread_wins():
    host = FakeFeedbackHost(
        [
            thread(ALPHA, 1, created="2026-03-01T00:00:00Z"),
            thread(ALPHA, 2, created="2026-02-01T00:00:00Z"),
        ]
    )

    (result,) = apply([mod(ALPHA)], host)

    assert result.discussion_url == "https://forum.test/d/2"


def test_at_most_20_are_created_per_build_in_identity_order():
    names = [f"github:a/mod{n:02}" for n in range(25)]
    mods = [mod(identity) for identity in reversed(names)]
    host = FakeFeedbackHost()

    first = apply(mods, host)

    assert [body.split("\n")[0] for _, body in host.create_calls] == [
        marker(identity) for identity in names[:20]
    ]
    assert [m.identity for m in first] == [m.identity for m in mods]  # order kept
    by_identity = {m.identity: m for m in first}
    assert all(by_identity[i].discussion_url for i in names[:20])
    assert feedback_of(by_identity[names[0]])[1:] == (reactions(), 0)
    assert all(feedback_of(by_identity[i]) == (None, None, None) for i in names[20:])

    second = apply(mods, host, previous=first)

    assert len(host.create_calls) == 25
    assert all(m.discussion_url for m in second)


def test_a_deleted_discussion_is_not_recreated_on_any_later_build():
    host = FakeFeedbackHost()
    result = [had(ALPHA)]

    for _ in range(3):
        result = apply(result, host, previous=result)
        assert feedback_of(result[0]) == (None, None, None)
        assert result[0].had_discussion

    assert host.create_calls == []


def test_a_hand_made_replacement_is_picked_up():
    host = FakeFeedbackHost()
    gone = apply([mod(ALPHA)], host, previous=[had(ALPHA)])
    host.all.append(thread(ALPHA, 5))

    (result,) = apply([mod(ALPHA)], host, previous=gone)

    assert result.discussion_url == "https://forum.test/d/5"
    assert host.create_calls == []


def test_a_returning_mod_finds_its_old_thread():
    host = FakeFeedbackHost([thread(ALPHA)])

    (result,) = apply([mod(ALPHA)], host, previous=[])

    assert result.discussion_url == "https://forum.test/d/1"
    assert host.create_calls == []


def test_a_stale_mod_gets_fresh_counts():
    host = FakeFeedbackHost([thread(ALPHA)])
    stale = replace(had(ALPHA), stale_since="2026-01-31")

    (result,) = apply([stale], host, previous=[had(ALPHA)])

    assert (result.comments, result.reactions) == (3, reactions(up=2))
    assert result.stale_since == "2026-01-31"


@pytest.mark.parametrize("error", [FeedbackError("second page failed"), RuntimeError("bug")])
def test_a_failed_listing_keeps_previous_values_and_creates_nothing(error):
    host = FakeFeedbackHost([thread(BETA)], list_error=error)
    log = []

    alpha, beta = apply([mod(ALPHA), mod(BETA)], host, previous=[had(ALPHA)], log=log)

    assert feedback_of(alpha) == feedback_of(had(ALPHA))
    assert alpha.had_discussion
    assert feedback_of(beta) == (None, None, None)
    assert host.create_calls == []
    assert len(log) == 1 and "\n" not in log[0]


def test_a_failed_listing_does_not_forget_a_deleted_discussion():
    removed = mod(ALPHA, had_discussion=True)
    kept = apply([mod(ALPHA)], FakeFeedbackHost(list_error=FeedbackError("down")), [removed])
    off = apply([mod(ALPHA)], None, previous=kept)
    host = FakeFeedbackHost()

    apply([mod(ALPHA)], host, previous=off)

    assert host.create_calls == []


def test_a_failed_creation_stops_creating_for_this_build():
    mods = [mod(f"github:a/mod{n}") for n in range(5)]
    host = FakeFeedbackHost(fail_on_create=3)
    log = []

    result = apply(mods, host, log=log)

    assert len(host.create_calls) == 3
    assert [m.discussion_url is not None for m in result] == [True, True, False, False, False]
    assert not any(m.had_discussion for m in result[2:])
    assert len(log) == 1


def test_title_and_body_hold_nothing_an_author_wrote_but_the_name_in_the_title():
    name = "Big\nShips\r\n\t@someone\x00\x1b **bold** #12"
    host = FakeFeedbackHost()

    apply([mod(ALPHA, name=name, description="@everyone")], host)

    ((title, body),) = host.create_calls
    assert title == "Big Ships @someone **bold** #12 (alice/alpha)"
    assert body == (
        "<!-- mod: github:alice/alpha -->\n\n"
        "https://example.test/alice/alpha\n\n"
        "This thread is for feedback on the mod; please report bugs in the "
        "mod's own repository."
    )


def test_format_characters_are_removed_from_the_title():
    host = FakeFeedbackHost()

    apply([mod(ALPHA, name="Safe\u202eeman\u200b\ufeff Pack")], host)

    ((title, _),) = host.create_calls
    assert title == "Safeeman Pack (alice/alpha)"


@pytest.mark.parametrize("name", ["   \n\t ", "\u202e\u200b", "\x00 \x1b"])
def test_a_name_with_nothing_left_is_replaced_by_the_id(name):
    host = FakeFeedbackHost()

    apply([mod(ALPHA, name=name)], host)

    ((title, _),) = host.create_calls
    assert title == "alpha (alice/alpha)"


def test_a_long_name_is_cut_so_the_title_fits():
    identity = f"github:{'o' * 39}/{'r' * 100}"
    host = FakeFeedbackHost()

    apply([mod(identity, name="n" * 200)], host)

    ((title, _),) = host.create_calls
    assert len(title) == 256
    assert title.endswith(f" ({'o' * 39}/{'r' * 100})")


def build_with(tmp_path, host, previous=None, log=None):
    lines = [] if log is None else log
    return build(
        TOPIC, [one_mod()], previous or Previous.empty(), NOW, tmp_path / "work",
        host, lines.append,
    )


def test_build_records_feedback(tmp_path):
    host = FakeFeedbackHost()

    (first,) = build_with(tmp_path, host).mods
    host.all[0] = replace(host.all[0], comments=2)
    previous = as_previous(build_with(tmp_path, host))
    (second,) = build_with(tmp_path, host, previous).mods

    assert first.discussion_url == "https://forum.test/d/1"
    assert second.comments == 2
    assert len(host.create_calls) == 1


def test_build_without_a_host_has_no_feedback(tmp_path):
    (result,) = run(tmp_path, one_mod()).mods

    assert feedback_of(result) == (None, None, None)


def test_build_survives_a_host_that_raises(tmp_path):
    log = []

    catalogue = build_with(tmp_path, FakeFeedbackHost(list_error=RuntimeError("boom")), log=log)

    assert len(catalogue.mods) == 1
    assert len(catalogue.items) == 3
    assert len(log) == 1


def test_build_survives_a_fault_in_applying_feedback(tmp_path, monkeypatch, capsys):
    def broken(*args):
        raise RuntimeError("bug")

    monkeypatch.setattr("openmodcatalogue.build.apply_feedback", broken)
    built = as_previous(run(tmp_path, one_mod()))
    last = {
        key: replace(m, discussion_url="https://forum.test/d/9", comments=4)
        for key, m in built.mods.items()
    }
    previous = replace(built, mods=last)

    # A changed asset, so the mod is read again rather than reused.
    catalogue = build(
        TOPIC, [one_mod(size=101)], previous, NOW, tmp_path / "work", FakeFeedbackHost()
    )

    (result,) = catalogue.mods
    assert (result.discussion_url, result.comments) == ("https://forum.test/d/9", 4)
    assert "RuntimeError" in capsys.readouterr().err
