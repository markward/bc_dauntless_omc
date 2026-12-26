import io
import zipfile

import pytest

from openmodcatalogue import ranged
from openmodcatalogue.ranged import BLOCK_BYTES, RangedFile, RangeUnavailable

DATA = bytes(range(256)) * 1000  # 256,000 bytes: several blocks


def over(data=DATA):
    calls = []

    def fetch(start, end):
        calls.append((start, end))
        return data[start:end]

    return RangedFile(fetch, len(data)), calls


def test_reads_match_the_underlying_bytes_across_blocks():
    file, _ = over()

    file.seek(BLOCK_BYTES - 10)
    assert file.read(20) == DATA[BLOCK_BYTES - 10 : BLOCK_BYTES + 10]
    assert file.tell() == BLOCK_BYTES + 10
    file.seek(-5, io.SEEK_END)
    assert file.read() == DATA[-5:]
    assert file.read(10) == b""


def test_each_block_is_fetched_once():
    file, calls = over()

    for _ in range(3):
        file.seek(100)
        file.read(50)

    assert calls == [(0, BLOCK_BYTES)]


def test_the_last_block_is_not_asked_for_past_the_end():
    file, calls = over()

    file.seek(-1, io.SEEK_END)
    file.read(1)

    assert calls == [(3 * BLOCK_BYTES, len(DATA))]


def test_zipfile_can_read_through_it():
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("big.bin", DATA)
        archive.writestr("small.txt", "hello")
    file, calls = over(buffer.getvalue())

    with zipfile.ZipFile(file) as archive:
        assert archive.read("small.txt") == b"hello"

    assert sum(end - start for start, end in calls) < len(DATA)


def test_host_without_partial_reads_is_reported():
    file = RangedFile(lambda start, end: None, 100)

    with pytest.raises(RangeUnavailable):
        file.read(10)


def test_answer_of_the_wrong_length_is_reported():
    file = RangedFile(lambda start, end: b"short", 100)

    with pytest.raises(RangeUnavailable):
        file.read(10)


def test_needing_too_much_of_the_file_is_reported(monkeypatch):
    monkeypatch.setattr(ranged, "MAX_RANGED_BYTES", BLOCK_BYTES)
    file, _ = over()

    file.read(10)
    file.seek(BLOCK_BYTES)
    with pytest.raises(RangeUnavailable):
        file.read(10)


def test_negative_position_is_refused():
    file, _ = over()

    with pytest.raises(OSError):
        file.seek(-1)


def test_neighbouring_blocks_are_fetched_in_one_request():
    file, calls = over()

    file.seek(10)
    assert file.read(3 * BLOCK_BYTES) == DATA[10 : 10 + 3 * BLOCK_BYTES]

    assert calls == [(0, len(DATA))]


def test_only_the_missing_blocks_are_fetched():
    file, calls = over()
    file.seek(BLOCK_BYTES)
    file.read(1)

    file.seek(0)
    file.read()

    assert calls == [
        (BLOCK_BYTES, 2 * BLOCK_BYTES),
        (0, BLOCK_BYTES),
        (2 * BLOCK_BYTES, len(DATA)),
    ]


def test_zip_shorter_than_any_zip_reads_as_a_bad_zip():
    file = RangedFile(lambda start, end: b"tiny"[start:end], 4)

    with pytest.raises(zipfile.BadZipFile):
        zipfile.ZipFile(file)
