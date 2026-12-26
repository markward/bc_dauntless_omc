import io
import json
import zipfile
from pathlib import Path

EXAMPLE_MANIFEST: dict = json.loads(
    (Path(__file__).parent.parent / "docs" / "examples" / "mod-manifest.json").read_text("utf-8")
)


def make_zip(manifest: dict | bytes | None, prefix: str = "") -> bytes:
    """A mod zip as bytes: the manifest (unless None) plus one dummy file."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        if manifest is not None:
            raw = manifest if isinstance(manifest, bytes) else json.dumps(manifest).encode()
            archive.writestr(prefix + "mod-manifest.json", raw)
        archive.writestr(prefix + "content/dummy.txt", "dummy")
    return buffer.getvalue()
