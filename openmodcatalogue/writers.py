"""Write a catalogue's published files, and read back the previous ones."""

import json
import sqlite3
import sys
from collections import Counter
from collections.abc import Callable
from contextlib import closing
from dataclasses import asdict, astuple, fields
from pathlib import Path

from openmodcatalogue.model import (
    INDEX_FORMAT,
    Catalogue,
    Fingerprint,
    Item,
    Mod,
    Previous,
    Unlisted,
)

_MOD_COLUMNS = tuple(field.name for field in fields(Mod))


def _sorted_mods(cat: Catalogue) -> list[Mod]:
    return sorted(cat.mods, key=lambda mod: mod.identity)


def _sorted_items(cat: Catalogue) -> list[Item]:
    return sorted(cat.items, key=lambda item: (item.mod, item.kind, item.id))


def _write_json(cat: Catalogue, path: Path, content: dict) -> None:
    document = {
        "format": INDEX_FORMAT,
        "generated_at": cat.generated_at,
        "topic": cat.topic,
        **content,
    }
    text = json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False)
    path.write_text(text + "\n", "utf-8")


def write_index_json(cat: Catalogue, path: Path) -> None:
    _write_json(
        cat,
        path,
        {
            "kinds": Counter(item.kind for item in cat.items),
            "mods": [asdict(mod) for mod in _sorted_mods(cat)],
            "items": [asdict(item) for item in _sorted_items(cat)],
        },
    )


def write_unlisted_json(cat: Catalogue, path: Path) -> None:
    unlisted = sorted(cat.unlisted, key=lambda entry: entry.identity)
    _write_json(cat, path, {"unlisted": [asdict(entry) for entry in unlisted]})


def _json_text(value: object) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def write_index_sqlite(cat: Catalogue, path: Path) -> None:
    path.unlink(missing_ok=True)
    columns = ", ".join(f'"{name}"' for name in _MOD_COLUMNS)
    placeholders = ", ".join("?" for _ in _MOD_COLUMNS)

    with closing(sqlite3.connect(path)) as connection, connection:
        connection.execute("CREATE TABLE meta (key, value)")
        connection.executemany(
            "INSERT INTO meta VALUES (?, ?)",
            [
                ("format", INDEX_FORMAT),
                ("generated_at", cat.generated_at),
                ("topic", cat.topic),
            ],
        )

        connection.execute(f"CREATE TABLE mods ({columns})")
        for mod in _sorted_mods(cat):
            row = dict(zip(_MOD_COLUMNS, astuple(mod)))
            row["authors"] = _json_text(mod.authors)
            row["depends"] = _json_text(mod.depends)
            connection.execute(
                f"INSERT INTO mods VALUES ({placeholders})", tuple(row.values())
            )

        connection.execute("CREATE TABLE items (mod, kind, id, title, attributes)")
        connection.execute("CREATE INDEX items_kind ON items (kind)")
        titles: dict[str, list[str]] = {}
        for item in _sorted_items(cat):
            titles.setdefault(item.mod, []).append(item.title)
            connection.execute(
                "INSERT INTO items VALUES (?, ?, ?, ?, ?)",
                (item.mod, item.kind, item.id, item.title, _json_text(item.attributes)),
            )

        connection.execute(
            "CREATE VIRTUAL TABLE search USING fts5"
            " (identity UNINDEXED, name, description, authors, item_titles)"
        )
        connection.executemany(
            "INSERT INTO search VALUES (?, ?, ?, ?, ?)",
            [
                (
                    mod.identity,
                    mod.name,
                    mod.description,
                    "\n".join(mod.authors),
                    "\n".join(titles.get(mod.identity, [])),
                )
                for mod in _sorted_mods(cat)
            ],
        )


def load_previous(directory: Path | None) -> Previous:
    """Read the last build's JSON files. A missing or unusable file counts as empty."""
    if directory is None:
        return Previous.empty()
    mods, items = _load(directory / "index.json", _parse_index, ({}, {}))
    unlisted = _load(directory / "unlisted.json", _parse_unlisted, {})
    return Previous(mods, items, unlisted)


def _load[T](path: Path, parse: Callable[[dict], T], empty: T) -> T:
    try:
        document = json.loads(path.read_text("utf-8"))
        if not isinstance(document, dict) or document.get("format") != INDEX_FORMAT:
            raise ValueError(f"not a format {INDEX_FORMAT} file")
        return parse(document)
    except FileNotFoundError:
        return empty
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as error:
        print(f"warning: ignoring unusable previous {path}: {error!r}", file=sys.stderr)
        return empty


def _parse_index(
    document: dict,
) -> tuple[dict[str, Mod], dict[str, tuple[Item, ...]]]:
    mods = {}
    for record in document["mods"]:
        lists = {key: tuple(record[key]) for key in ("authors", "depends")}
        mod = Mod(**{**record, **lists})
        mods[mod.identity] = mod

    items: dict[str, list[Item]] = {}
    for record in document["items"]:
        item = Item(**record)
        items.setdefault(item.mod, []).append(item)
    return mods, {identity: tuple(group) for identity, group in items.items()}


def _parse_unlisted(document: dict) -> dict[str, Unlisted]:
    unlisted = {}
    for record in document["unlisted"]:
        fingerprint = record["fingerprint"]
        if fingerprint is not None:
            fingerprint = Fingerprint(**fingerprint)
        entry = Unlisted(**{**record, "fingerprint": fingerprint})
        unlisted[entry.identity] = entry
    return unlisted
