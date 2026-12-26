import copy
import io
import json
import struct
import tracemalloc
import zipfile

import pytest

from openmodcatalogue.manifest import (
    MAX_MANIFEST_BYTES,
    ManifestError,
    read_manifest_from_zip,
    validate_manifest,
)
from tests.fakes import EXAMPLE_MANIFEST, make_zip


def write_zip(tmp_path, data):
    path = tmp_path / "mod.zip"
    path.write_bytes(data)
    return path


def read_failure(tmp_path, data):
    with pytest.raises(ManifestError) as e:
        read_manifest_from_zip(write_zip(tmp_path, data))
    return e.value


def test_example_manifest_is_valid():
    assert validate_manifest(EXAMPLE_MANIFEST)["id"] == "example-cruiser-pack"


@pytest.mark.parametrize("change", [
    lambda m: m.update(format=2),
    lambda m: m.pop("id"),
    lambda m: m.pop("name"),
    lambda m: m.pop("version"),
    lambda m: m.pop("items"),
    lambda m: m.update(items=[]),
    lambda m: m.update(surprise=1),                    # unknown top-level key
    lambda m: m["items"][0].update(surprise=1),        # unknown item key
    lambda m: m["items"][0].update(kind="Ship"),       # uppercase kind
    lambda m: m.update(id="has space"),
    lambda m: m["items"][0].pop("title"),
    lambda m: m["items"][0]["attributes"].update(nested={"a": 1}),
    lambda m: m.update(depends=["no-source-prefix"]),
    lambda m: m["items"].append(dict(m["items"][0])),  # duplicate (kind, id)
    # Python's `$` also matches before a final newline
    lambda m: m.update(id="trailing-newline\n"),
    lambda m: m["items"][0].update(id="trailing-newline\n"),
    lambda m: m["items"][0].update(kind="ship\n"),
    lambda m: m.update(depends=["github:owner/repo\n"]),
])
def test_invalid_manifests_are_rejected(change):
    m = copy.deepcopy(EXAMPLE_MANIFEST)
    change(m)
    with pytest.raises(ManifestError) as e:
        validate_manifest(m)
    assert e.value.reason == "invalid-manifest" and e.value.message


def test_error_message_names_the_path():
    m = copy.deepcopy(EXAMPLE_MANIFEST)
    m["items"][1]["kind"] = "Ship"
    with pytest.raises(ManifestError) as e:
        validate_manifest(m)
    assert e.value.message.startswith("$.items[1].kind: ")


def test_error_message_stays_short_for_huge_values():
    with pytest.raises(ManifestError) as e:
        validate_manifest({**EXAMPLE_MANIFEST, "id": "A" * 100_000})
    assert len(e.value.message) <= 300 and "\n" not in e.value.message
    # The value is what gets shortened, not where it is or what rule it broke.
    assert e.value.message.startswith("$.id: 'AAA")
    assert e.value.message.endswith("does not match '^[a-z0-9]+(-[a-z0-9]+)*$'")


def test_minimal_manifest_is_valid():
    validate_manifest({"format": 1, "id": "a", "name": "A", "version": "1",
                       "items": [{"kind": "ship", "id": "a", "title": "A"}]})


def test_attributes_accept_scalars_and_arrays_of_scalars():
    m = copy.deepcopy(EXAMPLE_MANIFEST)
    m["items"][0]["attributes"] = {"s": "x", "n": 1.5, "b": True, "a": [1, "x", False]}
    assert validate_manifest(m) == m


def test_reads_manifest_from_zip(tmp_path):
    path = write_zip(tmp_path, make_zip(EXAMPLE_MANIFEST))
    assert read_manifest_from_zip(path) == EXAMPLE_MANIFEST


def test_manifest_with_utf8_bom_is_read(tmp_path):
    raw = b"\xef\xbb\xbf" + json.dumps(EXAMPLE_MANIFEST).encode()
    path = write_zip(tmp_path, make_zip(raw))
    assert read_manifest_from_zip(path) == EXAMPLE_MANIFEST


def test_not_a_zip_is_bad_zip(tmp_path):
    assert read_failure(tmp_path, b"this is not a zip").reason == "bad-zip"


def test_corrupt_manifest_entry_is_bad_zip(tmp_path):
    data = bytearray(make_zip(EXAMPLE_MANIFEST))
    start = 30 + len("mod-manifest.json")  # first byte of the compressed data
    data[start:start + 8] = b"\xff" * 8
    assert read_failure(tmp_path, bytes(data)).reason == "bad-zip"


def test_encrypted_manifest_entry_is_bad_zip(tmp_path):
    data = bytearray(make_zip(EXAMPLE_MANIFEST))
    data[data.index(b"PK\x01\x02") + 8] |= 1  # "encrypted" flag in the directory
    assert read_failure(tmp_path, bytes(data)).reason == "bad-zip"


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_unbounded_compression_methods_are_bad_zip(tmp_path, compression):
    # zipfile cannot limit how much these expand to while reading
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        archive.writestr("mod-manifest.json", json.dumps(EXAMPLE_MANIFEST))
    error = read_failure(tmp_path, buffer.getvalue())
    assert error.reason == "bad-zip" and "normal zip compression" in error.message


def test_stored_manifest_is_read(tmp_path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("mod-manifest.json", json.dumps(EXAMPLE_MANIFEST))
    path = write_zip(tmp_path, buffer.getvalue())
    assert read_manifest_from_zip(path) == EXAMPLE_MANIFEST


def test_falsely_small_declared_size_does_not_expand_the_entry(tmp_path):
    data = bytearray(make_zip(b" " * (50 * MAX_MANIFEST_BYTES)))
    # uncompressed size, in the local header and in the central directory
    for offset in (22, data.index(b"PK\x01\x02") + 24):
        data[offset:offset + 4] = struct.pack("<I", 100)
    path = write_zip(tmp_path, bytes(data))
    del data

    tracemalloc.start()
    try:
        with pytest.raises(ManifestError) as e:
            read_manifest_from_zip(path)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert e.value.reason == "bad-zip"
    assert peak < 10 * MAX_MANIFEST_BYTES


def test_zip_without_manifest_is_no_manifest(tmp_path):
    assert read_failure(tmp_path, make_zip(None)).reason == "no-manifest"


def test_manifest_in_top_level_folder_is_no_manifest_and_says_where(tmp_path):
    error = read_failure(tmp_path, make_zip(EXAMPLE_MANIFEST, prefix="my-mod/"))
    assert error.reason == "no-manifest"
    assert "my-mod/mod-manifest.json" in error.message


def test_oversized_manifest_is_refused_without_reading_it(tmp_path, monkeypatch):
    data = make_zip(b" " * (MAX_MANIFEST_BYTES + 1))

    def no_reading(*args, **kwargs):
        raise AssertionError("the oversized manifest was opened")

    monkeypatch.setattr(zipfile.ZipFile, "open", no_reading)
    assert read_failure(tmp_path, data).reason == "manifest-too-large"


@pytest.mark.parametrize("raw", [
    b"\xff\xfe not utf8",
    b"not json",
    b"[1, 2]",
    b'"text"',
    b"[" * 100_000,
])
def test_unparseable_manifest_is_invalid(tmp_path, raw):
    assert read_failure(tmp_path, make_zip(raw)).reason == "invalid-manifest"


@pytest.mark.parametrize("value", ["NaN", "Infinity", "1e999", r'"\ud800"'])
def test_values_the_index_cannot_store_are_invalid(tmp_path, value):
    raw = json.dumps(EXAMPLE_MANIFEST).replace('"Alliance"', value, 1).encode()
    assert read_failure(tmp_path, make_zip(raw)).reason == "invalid-manifest"


# Limits on how much a manifest may hold.


def _item(n):
    return {"kind": "ship", "id": f"ship-{n}", "title": f"Ship {n}"}


def test_manifest_at_the_limits_is_valid():
    m = copy.deepcopy(EXAMPLE_MANIFEST)
    m.update(
        name="n" * 200,
        description="d" * 5000,
        authors=["a" * 200] * 50,
        items=[_item(n) for n in range(1000)],
    )
    m["items"][0]["attributes"] = {
        **{f"key-{n}": "v" * 1000 for n in range(49)},
        "list": list(range(100)),
    }

    validate_manifest(m)


@pytest.mark.parametrize("change", [
    lambda m: m.update(name="n" * 201),
    lambda m: m.update(version="1" * 201),
    lambda m: m.update(id="a" * 101),
    lambda m: m.update(description="d" * 5001),
    lambda m: m.update(license="l" * 201),
    lambda m: m.update(homepage="h" * 501),
    lambda m: m.update(game_version="g" * 101),
    lambda m: m.update(authors=["a"] * 51),
    lambda m: m.update(depends=["github:a/b"] * 101),
    lambda m: m.update(depends=["github:a/" + "b" * 200]),
    lambda m: m.update(items=[_item(n) for n in range(1001)]),
    lambda m: m["items"][0].update(title="t" * 201),
    lambda m: m["items"][0].update(attributes={f"k{n}": 1 for n in range(51)}),
    lambda m: m["items"][0].update(attributes={"k" * 101: 1}),
    lambda m: m["items"][0].update(attributes={"k": "v" * 1001}),
    lambda m: m["items"][0].update(attributes={"k": ["v" * 1001]}),
    lambda m: m["items"][0].update(attributes={"k": [1] * 101}),
])
def test_manifest_over_a_limit_is_rejected(change):
    m = copy.deepcopy(EXAMPLE_MANIFEST)
    change(m)

    with pytest.raises(ManifestError) as e:
        validate_manifest(m)
    assert e.value.reason == "invalid-manifest"
