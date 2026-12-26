import json
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest

from openmodcatalogue.feedback import REACTIONS
from openmodcatalogue.model import (
    Catalogue,
    Fingerprint,
    Item,
    Mod,
    Previous,
    Unlisted,
)
from openmodcatalogue.writers import (
    load_previous,
    write_index_json,
    write_index_sqlite,
    write_unlisted_json,
)
from tests.fakes import reactions

ALPHA = "github:alice/alpha"
BETA = "github:bob/beta"


def mod(identity: str, **changes) -> Mod:
    source, path = identity.split(":")
    owner, name = path.split("/")
    url = f"https://example.test/{owner}/{name}"
    values = {
        "identity": identity,
        "source": source,
        "repo_url": url,
        "id": name,
        "name": name.title(),
        "version": "1.0.0",
        "description": "Two cruisers.",
        "authors": ("Zoë Modder", "B. Builder"),
        "license": "CC-BY-4.0",
        "homepage": "https://example.test/home",
        "game_version": ">=0.9",
        "depends": ("github:someone/shared-weapons",),
        "release_tag": "v1.0.0",
        "published_at": "2026-01-02T03:04:05Z",
        "asset_name": f"{name}.zip",
        "asset_uploaded_at": "2026-01-02T03:05:00Z",
        "download_url": f"{url}/releases/{name}.zip",
        "size": 1234,
        "sha256": "ab" * 32,
        "stars": 7,
        "downloads": 42,
        "pushed_at": "2026-01-01T00:00:00Z",
        "archived": False,
        "fork": False,
        "stale_since": None,
    }
    values.update(changes)
    return Mod(**values)


def catalogue() -> Catalogue:
    """Two mods, three items and two unlisted entries, all out of order."""
    beta = mod(
        BETA,
        description=None,
        authors=(),
        license=None,
        homepage=None,
        game_version=None,
        depends=(),
        stars=None,
        downloads=None,
        pushed_at=None,
        archived=True,
        fork=True,
    )
    alpha = mod(ALPHA, stale_since="2026-02-01T00:00:00Z")
    items = (
        Item(BETA, "ship", "tug", "Harbour Tug", {}),
        Item(ALPHA, "ship", "cruiser", "Cruiser", {"era": [2245, 2270], "faction": "Alliance"}),
        Item(ALPHA, "scenario", "skirmish", "Border Skirmish", {}),
    )
    unlisted = (
        Unlisted(
            "github:zed/broken",
            "https://example.test/zed/broken",
            "bad-zip",
            "cannot read the zip",
            Fingerprint("v2", "broken.zip", 10, "2026-01-03T00:00:00Z"),
        ),
        Unlisted(
            "github:carol/empty",
            "https://example.test/carol/empty",
            "no-release",
            "no published release",
            None,
        ),
    )
    return Catalogue(
        topic="example-mod",
        generated_at="2026-03-01T00:00:00Z",
        mods=(beta, alpha),
        items=items,
        unlisted=unlisted,
    )


def read_json(path):
    return json.loads(path.read_text("utf-8"))


def query(path, sql, *parameters):
    with closing(sqlite3.connect(path)) as connection:
        connection.row_factory = sqlite3.Row
        return [dict(row) for row in connection.execute(sql, parameters)]


def test_index_json_shape_and_ordering(tmp_path):
    path = tmp_path / "index.json"
    write_index_json(catalogue(), path)

    text = path.read_text("utf-8")
    data = json.loads(text)
    assert text == json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    assert "Zoë" in text
    assert set(data) == {"format", "generated_at", "topic", "kinds", "mods", "items"}
    assert data["format"] == 1
    assert data["generated_at"] == "2026-03-01T00:00:00Z"
    assert data["topic"] == "example-mod"
    assert data["kinds"] == {"scenario": 1, "ship": 2}
    assert [m["identity"] for m in data["mods"]] == [ALPHA, BETA]
    assert [(i["mod"], i["kind"], i["id"]) for i in data["items"]] == [
        (ALPHA, "scenario", "skirmish"),
        (ALPHA, "ship", "cruiser"),
        (BETA, "ship", "tug"),
    ]
    beta = data["mods"][1]
    assert beta["stars"] is None
    assert beta["downloads"] is None
    assert beta["authors"] == []


def test_same_catalogue_writes_identical_bytes(tmp_path):
    first = catalogue()
    second = Catalogue(
        first.topic,
        first.generated_at,
        first.mods[::-1],
        first.items[::-1],
        first.unlisted[::-1],
    )
    for writer in (write_index_json, write_unlisted_json):
        writer(first, tmp_path / "first.json")
        writer(second, tmp_path / "second.json")
        assert (tmp_path / "first.json").read_bytes() == (tmp_path / "second.json").read_bytes()


def test_unlisted_json_shape_and_ordering(tmp_path):
    path = tmp_path / "unlisted.json"
    write_unlisted_json(catalogue(), path)

    data = read_json(path)
    assert set(data) == {"format", "generated_at", "topic", "unlisted"}
    assert data["format"] == 1
    assert [u["identity"] for u in data["unlisted"]] == ["github:carol/empty", "github:zed/broken"]
    assert data["unlisted"][0]["fingerprint"] is None
    assert data["unlisted"][1]["fingerprint"] == {
        "tag": "v2",
        "asset_name": "broken.zip",
        "size": 10,
        "uploaded_at": "2026-01-03T00:00:00Z",
    }


def test_json_round_trips_through_load_previous(tmp_path):
    cat = catalogue()
    write_index_json(cat, tmp_path / "index.json")
    write_unlisted_json(cat, tmp_path / "unlisted.json")

    previous = load_previous(tmp_path)

    beta, alpha = cat.mods
    tug, cruiser, skirmish = cat.items
    broken, empty = cat.unlisted
    assert previous.mods == {ALPHA: alpha, BETA: beta}
    assert previous.items == {ALPHA: (skirmish, cruiser), BETA: (tug,)}
    assert previous.unlisted == {broken.identity: broken, empty.identity: empty}


def test_mod_fingerprint_describes_the_release_asset():
    assert mod(ALPHA).fingerprint == Fingerprint(
        "v1.0.0", "alpha.zip", 1234, "2026-01-02T03:05:00Z"
    )


def test_load_previous_with_no_directory_or_no_files_is_empty(tmp_path, capsys):
    assert load_previous(None) == Previous.empty()
    assert load_previous(tmp_path) == Previous.empty()
    assert load_previous(tmp_path / "missing") == Previous.empty()
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "text",
    [
        "{ not json",
        '{"format": 99, "mods": [], "items": []}',
        "[]",
        '{"format": 1, "mods": [{"identity": "a:b/c"}], "items": []}',
    ],
)
def test_unusable_previous_index_is_treated_as_empty_with_warning(tmp_path, capsys, text):
    (tmp_path / "index.json").write_text(text, "utf-8")

    assert load_previous(tmp_path) == Previous.empty()
    assert "index.json" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("bad", "good"), [("index.json", "unlisted.json"), ("unlisted.json", "index.json")]
)
def test_one_unusable_file_does_not_discard_the_other(tmp_path, capsys, bad, good):
    write_index_json(catalogue(), tmp_path / "index.json")
    write_unlisted_json(catalogue(), tmp_path / "unlisted.json")
    (tmp_path / bad).write_text("{ not json", "utf-8")

    previous = load_previous(tmp_path)

    loaded = {"index.json": previous.mods, "unlisted.json": previous.unlisted}
    assert loaded[bad] == {}
    assert len(loaded[good]) == 2
    assert bad in capsys.readouterr().err


def test_sqlite_matches_json(tmp_path):
    write_index_json(catalogue(), tmp_path / "index.json")
    write_index_sqlite(catalogue(), tmp_path / "index.sqlite")
    data = read_json(tmp_path / "index.json")
    database = tmp_path / "index.sqlite"

    mods = query(database, "SELECT * FROM mods ORDER BY identity")
    for row in mods:
        row.pop("liked")  # derived, in the database only
        if row["reactions"] is not None:
            row["reactions"] = json.loads(row["reactions"])
        row["authors"] = json.loads(row["authors"])
        row["depends"] = json.loads(row["depends"])
        assert row["archived"] in (0, 1)
        assert row["fork"] in (0, 1)
        assert row["had_discussion"] in (0, 1)
    # 0 and 1 compare equal to the JSON booleans
    assert mods == data["mods"]

    items = query(database, "SELECT * FROM items ORDER BY mod, kind, id")
    for row in items:
        row["attributes"] = json.loads(row["attributes"])
    assert items == data["items"]

    meta = {row["key"]: row["value"] for row in query(database, "SELECT * FROM meta")}
    assert meta == {"format": 1, "generated_at": data["generated_at"], "topic": data["topic"]}


def test_sqlite_query_by_kind_uses_index(tmp_path):
    database = tmp_path / "index.sqlite"
    write_index_sqlite(catalogue(), database)
    sql = "SELECT title FROM items WHERE kind='ship'"

    assert sorted(row["title"] for row in query(database, sql)) == ["Cruiser", "Harbour Tug"]
    plan = query(database, "EXPLAIN QUERY PLAN " + sql)
    assert any("items_kind" in row["detail"] for row in plan)


def test_sqlite_full_text_search_finds_mod_by_item_title(tmp_path):
    database = tmp_path / "index.sqlite"
    write_index_sqlite(catalogue(), database)
    sql = "SELECT identity FROM search WHERE search MATCH ?"

    assert query(database, sql, "skirmish") == [{"identity": ALPHA}]
    assert query(database, sql, "tug") == [{"identity": BETA}]
    assert query(database, sql, "authors:builder") == [{"identity": ALPHA}]
    assert len(query(database, "SELECT identity FROM search")) == 2


def test_sqlite_attributes_queryable_with_json_extract(tmp_path):
    database = tmp_path / "index.sqlite"
    write_index_sqlite(catalogue(), database)

    rows = query(
        database,
        "SELECT title FROM items WHERE json_extract(attributes, '$.faction') = ?",
        "Alliance",
    )

    assert rows == [{"title": "Cruiser"}]


def test_sqlite_overwrites_existing_file(tmp_path):
    database = tmp_path / "index.sqlite"
    database.write_bytes(b"not a database")

    write_index_sqlite(catalogue(), database)
    write_index_sqlite(catalogue(), database)

    assert len(query(database, "SELECT * FROM mods")) == 2


def with_feedback() -> Catalogue:
    """The catalogue, with feedback on alpha and none on beta."""
    cat = catalogue()
    beta, alpha = cat.mods
    alpha = replace(
        alpha,
        discussion_url="https://forum.test/d/1",
        reactions=reactions(up=3, heart=2, hooray=1, rocket=1, down=2, confused=1, laugh=9, eyes=4),
        comments=6,
        had_discussion=True,
    )
    return replace(cat, mods=(beta, alpha))


def test_index_json_carries_feedback(tmp_path):
    write_index_json(with_feedback(), tmp_path / "index.json")

    alpha, beta = read_json(tmp_path / "index.json")["mods"]
    assert alpha["discussion_url"] == "https://forum.test/d/1"
    assert alpha["comments"] == 6
    assert set(alpha["reactions"]) == set(REACTIONS)
    assert alpha["reactions"]["+1"] == 3
    assert (beta["discussion_url"], beta["reactions"], beta["comments"]) == (None, None, None)


def test_sqlite_carries_feedback_and_the_liked_score(tmp_path):
    database = tmp_path / "index.sqlite"
    write_index_sqlite(with_feedback(), database)

    alpha, beta = query(database, "SELECT * FROM mods ORDER BY identity")
    assert alpha["discussion_url"] == "https://forum.test/d/1"
    assert alpha["comments"] == 6
    assert tuple(json.loads(alpha["reactions"])) == REACTIONS
    assert alpha["liked"] == 4  # 3 + 2 + 1 + 1 - 2 - 1
    assert [beta[k] for k in ("discussion_url", "reactions", "comments", "liked")] == [None] * 4
    types = {r["name"]: r["type"] for r in query(database, "PRAGMA table_info(mods)")}
    assert [types[k] for k in ("discussion_url", "comments", "reactions", "liked")] == [
        "TEXT", "INTEGER", "TEXT", "INTEGER",
    ]


def test_feedback_round_trips_through_load_previous(tmp_path):
    cat = with_feedback()
    write_index_json(cat, tmp_path / "index.json")

    previous = load_previous(tmp_path)

    assert previous.mods == {mod.identity: mod for mod in cat.mods}
    assert tuple(previous.mods[ALPHA].reactions) == REACTIONS


def rewrite_alpha(tmp_path, change):
    path = tmp_path / "index.json"
    write_index_json(with_feedback(), path)
    data = read_json(path)
    change(data["mods"][0])
    path.write_text(json.dumps(data), "utf-8")
    return load_previous(tmp_path)


def test_the_largest_previous_count_loads_and_fits_the_database(tmp_path):
    largest = 2**53 - 1
    counts = dict.fromkeys(REACTIONS, largest)

    previous = rewrite_alpha(
        tmp_path, lambda record: record.update(reactions=counts, comments=largest)
    )
    alpha = previous.mods[ALPHA]
    write_index_sqlite(replace(catalogue(), mods=(alpha,)), tmp_path / "index.sqlite")

    assert (alpha.reactions, alpha.comments) == (counts, largest)


def test_previous_index_without_feedback_keys_still_loads(tmp_path, capsys):
    def strip(record):
        for key in ("discussion_url", "reactions", "comments", "had_discussion"):
            del record[key]

    previous = rewrite_alpha(tmp_path, strip)

    alpha = previous.mods[ALPHA]
    assert (alpha.discussion_url, alpha.reactions, alpha.comments) == (None, None, None)
    assert alpha.had_discussion is False
    assert len(previous.mods) == 2
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("discussion_url", 7),
        ("comments", "6"),
        ("comments", 1.5),
        ("comments", True),
        ("comments", -1),
        ("reactions", []),
        ("reactions", "many"),
        ("reactions", {"+1": 1}),
        ("reactions", {**reactions(), "extra": 1}),
        ("reactions", {**reactions(), "+1": -1}),
        ("reactions", {**reactions(), "+1": "3"}),
        ("reactions", {**reactions(), "+1": True}),
        ("comments", 2**53),
        ("reactions", {**reactions(), "+1": 2**53}),
    ],
)
def test_malformed_previous_feedback_loads_as_none(tmp_path, key, value):
    previous = rewrite_alpha(tmp_path, lambda record: record.update({key: value}))

    assert len(previous.mods) == 2
    assert getattr(previous.mods[ALPHA], key) is None
    assert previous.mods[ALPHA].name == "Alpha"
