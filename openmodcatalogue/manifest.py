"""Read and validate a mod's manifest."""

import json
import zipfile
import zlib
from functools import cache
from pathlib import Path
from typing import BinaryIO

from jsonschema import Draft202012Validator

MANIFEST_NAME = "mod-manifest.json"
MAX_MANIFEST_BYTES = 1_048_576
_MAX_MESSAGE_CHARS = 300
_SCHEMA_PATH = Path(__file__).parent.parent / "schema" / "mod-manifest.schema.json"

# What zipfile raises for archives that are damaged, encrypted or compressed
# in a way it does not support.
_ZIP_ERRORS = (
    zipfile.BadZipFile, zlib.error,
    EOFError, OSError, RuntimeError, ValueError,
)


class ManifestError(Exception):
    """A mod's manifest could not be used. `reason` is a stable reason code."""

    def __init__(self, reason: str, message: str):
        if len(message) > _MAX_MESSAGE_CHARS:
            # Cut the middle, where an echoed value sits: the start says
            # where the problem is and the end says which rule was broken.
            kept = _MAX_MESSAGE_CHARS - 3
            message = f"{message[: kept // 2]}...{message[-(kept - kept // 2):]}"
        super().__init__(f"{reason}: {message}")
        self.reason = reason
        self.message = message


@cache
def _validator() -> Draft202012Validator:
    return Draft202012Validator(json.loads(_SCHEMA_PATH.read_text("utf-8")))


def validate_manifest(data: object) -> dict:
    """Return `data` if it is a valid manifest, else raise ManifestError."""
    error = next(_validator().iter_errors(data), None)
    if error is not None:
        raise ManifestError("invalid-manifest", f"{error.json_path}: {error.message}")

    seen = set()
    for index, item in enumerate(data["items"]):
        key = (item["kind"], item["id"])
        if key in seen:
            raise ManifestError(
                "invalid-manifest",
                f"$.items[{index}]: duplicate item of kind '{key[0]}' with id '{key[1]}'",
            )
        seen.add(key)
    return data


def parse_manifest(raw: bytes) -> dict:
    """Return the validated manifest that `raw`, a manifest file, holds."""
    if len(raw) > MAX_MANIFEST_BYTES:
        raise _too_large()
    return validate_manifest(_parse(raw))


def check_manifest_file(raw: bytes) -> None:
    """Raise ManifestError unless `raw` could be a manifest file: JSON holding
    an object, and not too large. Its fields are not checked."""
    if len(raw) > MAX_MANIFEST_BYTES:
        raise _too_large()
    if not isinstance(_parse(raw), dict):
        raise ManifestError("invalid-manifest", f"{MANIFEST_NAME} is not a JSON object")


def read_manifest_from_zip(source: Path | BinaryIO) -> dict:
    """Return the validated manifest at the root of a zip.

    `source` is the zip's path, or the zip as an open, seekable binary file.
    """
    if isinstance(source, Path):
        with open(source, "rb") as file:
            return validate_manifest(_parse(_read_entry(file)))
    return validate_manifest(_parse(_read_entry(source)))


def _too_large() -> ManifestError:
    return ManifestError(
        "manifest-too-large", f"{MANIFEST_NAME} is over {MAX_MANIFEST_BYTES} bytes"
    )


def _read_entry(file: BinaryIO) -> bytes:
    try:
        with zipfile.ZipFile(file) as archive:
            return _read_manifest_entry(archive)
    except _ZIP_ERRORS as error:
        raise ManifestError("bad-zip", f"cannot read the zip: {error}") from error


def _read_manifest_entry(archive: zipfile.ZipFile) -> bytes:
    try:
        info = archive.getinfo(MANIFEST_NAME)
    except KeyError:
        message = f"no {MANIFEST_NAME} at the top level of the zip"
        nested = [n for n in archive.namelist() if n.endswith("/" + MANIFEST_NAME)]
        if nested:
            message += f" (found {nested[0]!r}; zip the folder's contents, not the folder)"
        raise ManifestError("no-manifest", message) from None

    if info.file_size > MAX_MANIFEST_BYTES:
        raise _too_large()
    # The declared size can lie, so the read is bounded too. zipfile only
    # bounds decompression for these two methods: bzip2 and LZMA entries are
    # expanded in full before the result is trimmed.
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ManifestError(
            "bad-zip",
            f"{MANIFEST_NAME} uses an unsupported compression method; "
            "use normal zip compression (deflate)",
        )
    with archive.open(info) as entry:
        raw = entry.read(MAX_MANIFEST_BYTES + 1)
    if len(raw) > MAX_MANIFEST_BYTES:
        raise _too_large()
    return raw


def _parse(raw: bytes) -> object:
    try:
        data = json.loads(raw.decode("utf-8-sig"))
        # Python accepts NaN, Infinity and lone surrogates, none of which can
        # be written back out as standard UTF-8 JSON.
        json.dumps(data, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError) as error:
        raise ManifestError(
            "invalid-manifest", f"{MANIFEST_NAME} is not valid UTF-8 JSON: {error}"
        ) from error
    return data
