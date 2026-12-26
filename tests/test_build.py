import json
import hashlib
import io
import os
import zipfile
from dataclasses import replace
from datetime import UTC, datetime, timedelta, timezone

import pytest

from openmodcatalogue import build as build_module
from openmodcatalogue.build import build
from openmodcatalogue.model import Asset, Previous, Release, RepoRecord
from openmodcatalogue.sources.base import SourceError
from tests.fakes import EXAMPLE_MANIFEST, FakeSource, make_zip

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
TOPIC = "example-mod"
GOOD_ZIP = make_zip(EXAMPLE_MANIFEST)


def repo(name, source="fake", **kw):
    fields = {
        "url": f"https://host.test/alice/{name}",
        "stars": 10,
        "pushed_at": "2026-02-01T00:00:00Z",
        "archived": False,
        "fork": False,
    }
    return RepoRecord(source=source, owner="alice", name=name, **{**fields, **kw})


def asset(name, url, size=100, uploaded_at="2026-01-01T00:00:00Z", downloads=5):
    return Asset(name, size, url, uploaded_at, downloads)


def release(tag, *assets):
    return Release(tag, "2026-01-02T00:00:00Z", assets)


def one_mod(content=GOOD_ZIP, **asset_kw):
    """A host with one repository, "alice/pack", releasing one mod zip."""
    pack = asset("pack.mod.zip", "u/pack", **asset_kw)
    return FakeSource(
        [repo("pack")], {"fake:alice/pack": release("v1", pack)}, {"u/pack": content}
    )


def failing(error=SourceError("host is down")):
    return FakeSource([repo("pack")], {"fake:alice/pack": error}, {})


def run(tmp_path, *sources, previous=None, now=NOW):
    return build(TOPIC, sources, previous or Previous.empty(), now, tmp_path / "work")


def as_previous(catalogue):
    items = {}
    for item in catalogue.items:
        items.setdefault(item.mod, []).append(item)
    return Previous(
        {mod.identity: mod for mod in catalogue.mods},
        {identity: tuple(group) for identity, group in items.items()},
        {entry.identity: entry for entry in catalogue.unlisted},
    )


def stale_previous(tmp_path, since):
    previous = as_previous(run(tmp_path, one_mod()))
    mods = {key: replace(mod, stale_since=since) for key, mod in previous.mods.items()}
    return replace(previous, mods=mods)


def test_valid_mod_is_listed_with_items_and_checksum(tmp_path):
    catalogue = run(tmp_path, one_mod())

    assert catalogue.topic == TOPIC
    assert catalogue.generated_at == "2026-12-26T12:00:00Z"
    assert catalogue.unlisted == ()
    (mod,) = catalogue.mods
    assert mod.identity == "fake:alice/pack"
    assert mod.source == "fake"
    assert mod.repo_url == "https://host.test/alice/pack"
    assert mod.id == "example-cruiser-pack"
    assert mod.version == "1.2.0"
    assert mod.authors == ("A. Modder",)
    assert mod.depends == tuple(EXAMPLE_MANIFEST["depends"])
    assert mod.homepage is None
    assert mod.release_tag == "v1"
    assert mod.published_at == "2026-01-02T00:00:00Z"
    assert mod.asset_name == "pack.mod.zip"
    assert mod.download_url == "u/pack"
    assert mod.size == 100
    assert mod.sha256 == hashlib.sha256(GOOD_ZIP).hexdigest()
    assert (mod.stars, mod.downloads) == (10, 5)
    assert mod.stale_since is None
    assert [item.id for item in catalogue.items] == [
        "cruiser-early", "cruiser-refit", "border-skirmish",
    ]
    assert {item.mod for item in catalogue.items} == {"fake:alice/pack"}
    assert catalogue.items[2].attributes == {}


def test_generated_at_is_in_utc(tmp_path):
    now = datetime(2026, 12, 27, 1, 30, tzinfo=timezone(timedelta(hours=2)))

    assert run(tmp_path, now=now).generated_at == "2026-12-26T23:30:00Z"


def test_no_release_no_asset_multiple_assets(tmp_path):
    source = FakeSource(
        [repo("none"), repo("other"), repo("two")],
        {
            "fake:alice/none": None,
            # The suffix is case-sensitive.
            "fake:alice/other": release("v1", asset("pack.MOD.ZIP", "u/a")),
            "fake:alice/two": release(
                "v1", asset("a.mod.zip", "u/b"), asset("b.mod.zip", "u/c")
            ),
        },
        {},
    )

    catalogue = run(tmp_path, source)

    assert catalogue.mods == ()
    assert {e.identity: e.reason for e in catalogue.unlisted} == {
        "fake:alice/none": "no-release",
        "fake:alice/other": "no-asset",
        "fake:alice/two": "multiple-assets",
    }
    assert all(e.fingerprint is None and e.message for e in catalogue.unlisted)
    assert source.downloaded == []


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"not a zip", "bad-zip"),
        (make_zip(None), "no-manifest"),
        (make_zip({"format": 1}), "invalid-manifest"),
    ],
)
def test_manifest_failures_are_unlisted_with_fingerprint(tmp_path, content, reason):
    catalogue = run(tmp_path, one_mod(content))

    assert (catalogue.mods, catalogue.items) == ((), ())
    (entry,) = catalogue.unlisted
    assert entry.reason == reason
    assert entry.message
    assert entry.repo_url == "https://host.test/alice/pack"
    assert entry.fingerprint.tag == "v1"
    assert entry.fingerprint.asset_name == "pack.mod.zip"
    assert entry.fingerprint.size == 100
    assert entry.fingerprint.uploaded_at == "2026-01-01T00:00:00Z"


def test_unchanged_asset_is_reused_without_download(tmp_path):
    first = run(tmp_path, one_mod())
    live = {
        "stars": 11,
        "pushed_at": "2026-03-01T00:00:00Z",
        "archived": True,
        "fork": True,
    }
    source = one_mod()
    source.repos = [repo("pack", url="https://host.test/moved", **live)]
    pack = asset("pack.mod.zip", "u/moved", downloads=9)
    source.releases["fake:alice/pack"] = Release("v1", "2026-03-02T00:00:00Z", (pack,))

    second = run(tmp_path, source, previous=as_previous(first))

    assert source.downloaded == []
    assert second.mods == (
        replace(
            first.mods[0],
            repo_url="https://host.test/moved",
            download_url="u/moved",
            published_at="2026-03-02T00:00:00Z",
            downloads=9,
            **live,
        ),
    )
    assert second.items == first.items
    assert second.unlisted == ()


def test_unchanged_failing_asset_is_not_downloaded_again(tmp_path):
    first = run(tmp_path, one_mod(make_zip(None)))
    source = one_mod(make_zip(None))

    second = run(tmp_path, source, previous=as_previous(first))

    assert source.downloaded == []
    assert second.unlisted == first.unlisted


def test_asset_replaced_under_same_tag_is_downloaded_again(tmp_path):
    first = run(tmp_path, one_mod())
    new_zip = make_zip({**EXAMPLE_MANIFEST, "version": "1.2.1"})
    source = one_mod(new_zip, size=101, uploaded_at="2026-03-01T00:00:00Z")

    second = run(tmp_path, source, previous=as_previous(first))

    assert source.downloaded == ["u/pack"]
    assert second.mods[0].version == "1.2.1"
    assert second.mods[0].sha256 == hashlib.sha256(new_zip).hexdigest()


def test_new_release_that_breaks_the_rules_delists_the_mod(tmp_path):
    first = run(tmp_path, one_mod())
    source = one_mod(make_zip(None), size=101)

    second = run(tmp_path, source, previous=as_previous(first))

    assert (second.mods, second.items) == ((), ())
    assert [e.reason for e in second.unlisted] == ["no-manifest"]


def test_host_failure_keeps_previous_entry_as_stale(tmp_path):
    first = run(tmp_path, one_mod())

    second = run(tmp_path, failing(), previous=as_previous(first))

    assert second.mods == (replace(first.mods[0], stale_since="2026-12-26"),)
    assert second.items == first.items
    (entry,) = second.unlisted
    assert entry.reason == "fetch-failed"
    assert "host is down" in entry.message
    assert entry.fingerprint is None


def test_download_failure_is_also_a_host_failure(tmp_path):
    first = run(tmp_path, one_mod())
    source = one_mod(SourceError("cut off"), size=101)

    second = run(tmp_path, source, previous=as_previous(first))

    assert second.mods == (replace(first.mods[0], stale_since="2026-12-26"),)
    assert second.items == first.items
    assert [(e.reason, e.fingerprint) for e in second.unlisted] == [
        ("fetch-failed", None)
    ]


def test_failed_fetch_is_retried_on_the_next_build(tmp_path):
    first = run(tmp_path, one_mod(SourceError("cut off")))
    source = one_mod()

    second = run(tmp_path, source, previous=as_previous(first))

    assert source.downloaded == ["u/pack"]
    assert len(second.mods) == 1


def test_stale_since_is_not_reset_on_repeat_failure(tmp_path):
    previous = stale_previous(tmp_path, "2026-12-20")

    catalogue = run(tmp_path, failing(), previous=previous)

    assert catalogue.mods[0].stale_since == "2026-12-20"


@pytest.mark.parametrize(("since", "kept"), [("2026-12-12", 0), ("2026-12-13", 1)])
def test_stale_entry_dropped_after_14_days(tmp_path, since, kept):
    previous = stale_previous(tmp_path, since)

    catalogue = run(tmp_path, failing(), previous=previous)

    assert len(catalogue.mods) == kept
    assert len(catalogue.items) == 3 * kept
    assert [e.reason for e in catalogue.unlisted] == ["fetch-failed"]


def test_recovered_mod_is_no_longer_stale(tmp_path):
    previous = stale_previous(tmp_path, "2026-12-20")

    catalogue = run(tmp_path, one_mod(), previous=previous)

    assert catalogue.mods[0].stale_since is None


def test_host_failure_with_no_previous_entry_is_only_unlisted(tmp_path):
    catalogue = run(tmp_path, failing())

    assert (catalogue.mods, catalogue.items) == ((), ())
    assert [e.reason for e in catalogue.unlisted] == ["fetch-failed"]


def test_one_failing_repository_does_not_fail_the_build(tmp_path):
    source = one_mod()
    source.repos.append(repo("broken"))
    source.releases["fake:alice/broken"] = SourceError("host is down")

    catalogue = run(tmp_path, source)

    assert [m.identity for m in catalogue.mods] == ["fake:alice/pack"]
    assert [e.identity for e in catalogue.unlisted] == ["fake:alice/broken"]


def test_discovery_failure_fails_the_build(tmp_path):
    source = one_mod()
    source.discover_error = SourceError("search is down")

    with pytest.raises(SourceError):
        run(tmp_path, source)


def test_repository_no_longer_discovered_is_dropped(tmp_path):
    first = run(tmp_path, one_mod())

    second = run(tmp_path, FakeSource([], {}, {}), previous=as_previous(first))

    assert (second.mods, second.items, second.unlisted) == ((), (), ())


def test_forks_and_archived_flags_are_recorded(tmp_path):
    source = one_mod()
    source.repos = [repo("pack", fork=True, archived=True, stars=None)]

    (mod,) = run(tmp_path, source).mods

    assert (mod.fork, mod.archived, mod.stars) == (True, True, None)


def test_two_sources_are_combined(tmp_path):
    def host(name):
        pack = asset("pack.mod.zip", f"{name}/pack")
        return FakeSource(
            [repo("pack", source=name)],
            {f"{name}:alice/pack": release("v1", pack)},
            {f"{name}/pack": GOOD_ZIP},
            name=name,
        )

    catalogue = run(tmp_path, host("a"), host("b"))

    assert [m.identity for m in catalogue.mods] == ["a:alice/pack", "b:alice/pack"]
    assert len(catalogue.items) == 6


@pytest.mark.parametrize("content", [GOOD_ZIP, b"not a zip", SourceError("cut off")])
def test_workdir_is_left_empty(tmp_path, content):
    run(tmp_path, one_mod(content))

    assert list((tmp_path / "work").iterdir()) == []


def test_discovery_failing_part_way_fails_before_any_download(tmp_path):
    source = one_mod()
    source.discover_error = SourceError("page 2 failed")

    with pytest.raises(SourceError, match="page 2 failed"):
        run(tmp_path, source)
    assert source.downloaded == []


def test_later_source_failing_discovery_stops_earlier_downloads(tmp_path):
    first = one_mod()
    second = FakeSource([], {}, {}, SourceError("down"), name="other")

    with pytest.raises(SourceError):
        run(tmp_path, first, second)
    assert first.downloaded == []


def test_repository_found_twice_is_processed_once(tmp_path):
    source = one_mod()
    source.repos = source.repos * 2

    catalogue = run(tmp_path, source)

    assert len(catalogue.mods) == 1
    assert source.downloaded == ["u/pack"]


def with_good_neighbour(source):
    """Add a second, healthy repository after the source's first."""
    source.repos.append(repo("good"))
    source.releases["fake:alice/good"] = release("v1", asset("g.mod.zip", "u/good"))
    source.zips["u/good"] = GOOD_ZIP
    return source


def assert_only_pack_has_an_internal_error(catalogue, text):
    assert [m.identity for m in catalogue.mods] == ["fake:alice/good"]
    (entry,) = catalogue.unlisted
    assert (entry.identity, entry.reason) == ("fake:alice/pack", "internal-error")
    assert "KeyError" in entry.message and text in entry.message
    return entry


def test_unexpected_error_before_a_fingerprint_affects_one_repository(tmp_path):
    source = with_good_neighbour(failing(KeyError("surprise")))

    catalogue = run(tmp_path, source)

    entry = assert_only_pack_has_an_internal_error(catalogue, "surprise")
    assert entry.fingerprint is None


@pytest.mark.parametrize("where", ["download", "manifest"])
def test_unexpected_error_on_an_asset_is_recorded_once(tmp_path, monkeypatch, where):
    def source():
        content = KeyError("surprise") if where == "download" else b"surprise"
        return with_good_neighbour(one_mod(content))

    real = build_module.read_manifest_from_zip

    def reading(path):
        if path.read_bytes() == b"surprise":
            raise KeyError("surprise")
        return real(path)

    monkeypatch.setattr(build_module, "read_manifest_from_zip", reading)

    first = run(tmp_path, source())

    entry = assert_only_pack_has_an_internal_error(first, "surprise")
    assert entry.fingerprint.asset_name == "pack.mod.zip"
    assert list((tmp_path / "work").iterdir()) == []

    again = source()
    second = run(tmp_path, again, previous=as_previous(first))

    assert again.downloaded == []
    assert second.unlisted == first.unlisted


def test_internal_error_does_not_keep_the_previous_entry(tmp_path):
    previous = as_previous(run(tmp_path, one_mod()))

    catalogue = run(tmp_path, failing(KeyError("surprise")), previous=previous)

    assert (catalogue.mods, catalogue.items) == ((), ())


def test_internal_error_message_is_short_and_writable(tmp_path):
    catalogue = run(tmp_path, failing(ValueError("bad\n\ud800" + "x" * 10_000)))

    (entry,) = catalogue.unlisted
    assert len(entry.message) <= 300 and "\n" not in entry.message
    entry.message.encode("utf-8")


def test_unexpected_discovery_error_still_fails_the_build(tmp_path):
    source = one_mod()
    source.discover_error = KeyError("surprise")

    with pytest.raises(KeyError):
        run(tmp_path, source)


# The repository's own manifest: a gate before any release is looked at.


def test_repository_without_a_manifest_is_ignored_altogether(tmp_path):
    source = one_mod()
    source.files = {"fake:alice/pack": None}

    catalogue = run(tmp_path, source)

    assert catalogue.mods == () and catalogue.items == ()
    assert catalogue.unlisted == ()
    assert source.release_lookups == []
    assert source.downloaded == []


@pytest.mark.parametrize("content", [b"", b"not json", b"[1, 2]", b'"text"'])
def test_repository_manifest_that_is_not_a_json_object_stops_there(tmp_path, content):
    source = one_mod()
    source.files = {"fake:alice/pack": content}

    (entry,) = run(tmp_path, source).unlisted

    assert entry.reason == "invalid-manifest"
    assert entry.message.startswith("in the repository: ")
    assert entry.fingerprint is None
    assert source.release_lookups == []


def test_repository_manifest_need_not_be_complete(tmp_path):
    source = one_mod()
    source.files = {"fake:alice/pack": b'{"version": "filled in when released"}'}

    catalogue = run(tmp_path, source)

    assert len(catalogue.mods) == 1 and catalogue.unlisted == ()


def test_unexpected_error_reading_the_repository_manifest(tmp_path):
    source = one_mod()
    source.files = {"fake:alice/pack": RuntimeError("boom")}

    (entry,) = run(tmp_path, source).unlisted

    assert entry.reason == "internal-error"
    assert entry.fingerprint is None


def test_oversized_repository_manifest_is_refused(tmp_path):
    source = one_mod()
    source.files = {"fake:alice/pack": b" " * 2_000_000}

    (entry,) = run(tmp_path, source).unlisted

    assert entry.reason == "manifest-too-large"
    assert source.release_lookups == []


def test_listing_comes_from_the_release_not_the_repository(tmp_path):
    ahead = {**EXAMPLE_MANIFEST, "version": "9.9.9", "name": "Not released yet"}
    source = one_mod()
    source.files = {"fake:alice/pack": json.dumps(ahead).encode()}

    (mod,) = run(tmp_path, source).mods

    assert mod.version == EXAMPLE_MANIFEST["version"]
    assert mod.name == EXAMPLE_MANIFEST["name"]


def test_listed_mod_that_removes_its_repository_manifest_is_delisted(tmp_path):
    previous = as_previous(run(tmp_path, one_mod()))
    source = one_mod()
    source.files = {"fake:alice/pack": None}

    catalogue = run(tmp_path, source, previous=previous)

    assert catalogue.mods == () and catalogue.items == ()
    assert catalogue.unlisted == ()
    assert source.release_lookups == []


def test_delisted_mod_is_read_afresh_when_its_manifest_returns(tmp_path):
    listed = run(tmp_path, one_mod())
    removed = one_mod()
    removed.files = {"fake:alice/pack": None}
    delisted = run(tmp_path, removed, previous=as_previous(listed))

    back = one_mod()
    catalogue = run(tmp_path, back, previous=as_previous(delisted))

    assert len(catalogue.mods) == 1
    assert back.downloaded == ["u/pack"]  # what was read before was not kept


def test_listed_mod_stays_as_stale_when_its_repository_manifest_cannot_be_fetched(tmp_path):
    previous = as_previous(run(tmp_path, one_mod()))
    source = one_mod()
    source.files = {"fake:alice/pack": SourceError("host is down")}

    catalogue = run(tmp_path, source, previous=previous)

    (mod,) = catalogue.mods
    assert mod.stale_since == "2026-12-26"
    assert catalogue.unlisted[0].reason == "fetch-failed"


def test_repository_manifest_fixed_later_is_picked_up(tmp_path):
    broken = one_mod()
    broken.files = {"fake:alice/pack": None}
    previous = as_previous(run(tmp_path, broken))

    catalogue = run(tmp_path, one_mod(), previous=previous)

    assert len(catalogue.mods) == 1 and catalogue.unlisted == ()


def test_host_failure_reading_the_repository_manifest(tmp_path):
    source = one_mod()
    source.files = {"fake:alice/pack": SourceError("host is down")}

    (entry,) = run(tmp_path, source).unlisted

    assert entry.reason == "fetch-failed"


# Reading only part of the release file.

BIG_ZIP = make_zip(EXAMPLE_MANIFEST, padding=1_000_000)
BIG_SHA = hashlib.sha256(BIG_ZIP).hexdigest()


def ranged_mod(content=BIG_ZIP, sha256=BIG_SHA, ranges=True):
    pack = Asset("pack.mod.zip", len(content), "u/pack", "2026-01-01T00:00:00Z", 5, sha256)
    return FakeSource(
        [repo("pack")],
        {"fake:alice/pack": release("v1", pack)},
        {"u/pack": content},
        ranges=ranges,
    )


def test_manifest_is_read_from_part_of_the_file(tmp_path):
    source = ranged_mod()

    catalogue = run(tmp_path, source)

    (mod,) = catalogue.mods
    assert mod.sha256 == BIG_SHA
    assert len(catalogue.items) == 3
    assert source.downloaded == []
    fetched = sum(end - start for _, start, end in source.ranged)
    assert 0 < fetched < len(BIG_ZIP) / 4


def test_whole_file_is_downloaded_when_the_host_cannot_serve_parts(tmp_path):
    source = ranged_mod(ranges=False)

    (mod,) = run(tmp_path, source).mods

    assert source.downloaded == ["u/pack"]
    assert mod.sha256 == BIG_SHA


def test_whole_file_is_downloaded_when_the_host_gives_no_checksum(tmp_path):
    source = ranged_mod(sha256=None)

    (mod,) = run(tmp_path, source).mods

    assert source.ranged == []
    assert source.downloaded == ["u/pack"]
    assert mod.sha256 == BIG_SHA


def test_whole_file_is_downloaded_when_too_much_of_it_is_needed(tmp_path, monkeypatch):
    monkeypatch.setattr("openmodcatalogue.ranged.MAX_RANGED_BYTES", 1000)
    source = ranged_mod()

    (mod,) = run(tmp_path, source).mods

    assert source.downloaded == ["u/pack"]
    assert mod.sha256 == BIG_SHA


def test_broken_release_read_in_part_is_unlisted_and_remembered(tmp_path):
    content = make_zip(None, padding=300_000)
    source = ranged_mod(content, hashlib.sha256(content).hexdigest())

    catalogue = run(tmp_path, source)

    (entry,) = catalogue.unlisted
    assert entry.reason == "no-manifest"
    assert entry.fingerprint is not None
    assert source.downloaded == []

    again = ranged_mod(content, hashlib.sha256(content).hexdigest())
    run(tmp_path, again, previous=as_previous(catalogue))
    assert again.ranged == [] and again.downloaded == []


def test_host_failure_while_reading_part_of_the_file(tmp_path):
    source = ranged_mod()
    source.zips = {"u/pack": SourceError("host is down")}

    (entry,) = run(tmp_path, source).unlisted

    assert entry.reason == "fetch-failed"


def test_part_way_failure_to_serve_parts_falls_back_to_a_download(tmp_path):
    # The manifest is at the start and the table of contents at the end, so
    # reading it takes two separate parts of the file.
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("mod-manifest.json", json.dumps(EXAMPLE_MANIFEST))
        archive.writestr("content/padding.bin", os.urandom(500_000))
    content = buffer.getvalue()
    source = ranged_mod(content, hashlib.sha256(content).hexdigest())
    served = []
    real = source.read_range

    def first_part_only(asset, start, end):
        served.append((start, end))
        return real(asset, start, end) if len(served) == 1 else None

    source.read_range = first_part_only

    (mod,) = run(tmp_path, source).mods

    assert len(served) == 2
    assert source.downloaded == ["u/pack"]
    assert mod.sha256 == hashlib.sha256(content).hexdigest()


def test_host_failure_in_the_fallback_download(tmp_path):
    source = ranged_mod(ranges=False)
    source.zips = {"u/pack": SourceError("host is down")}

    (entry,) = run(tmp_path, source).unlisted

    assert entry.reason == "fetch-failed"


def test_file_too_large_to_fetch_whole_is_unlisted_and_remembered(tmp_path, monkeypatch):
    monkeypatch.setattr(build_module, "MAX_DOWNLOAD_BYTES", 1000)
    source = ranged_mod(ranges=False)

    catalogue = run(tmp_path, source)

    (entry,) = catalogue.unlisted
    assert entry.reason == "asset-too-large"
    assert entry.fingerprint is not None
    assert source.downloaded == []


def test_large_file_is_still_listed_when_it_can_be_read_in_part(tmp_path, monkeypatch):
    monkeypatch.setattr(build_module, "MAX_DOWNLOAD_BYTES", 1000)
    source = ranged_mod()

    catalogue = run(tmp_path, source)

    assert len(catalogue.mods) == 1 and source.downloaded == []
