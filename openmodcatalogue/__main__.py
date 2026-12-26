"""Command line: python -m openmodcatalogue build | package."""

import argparse
import os
import re
import shutil
import sys
import tempfile
import unicodedata
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from openmodcatalogue.build import build
from openmodcatalogue.feedback import FeedbackHost
from openmodcatalogue.feedback_github import open_feedback
from openmodcatalogue.manifest import ManifestError
from openmodcatalogue.model import Catalogue
from openmodcatalogue.package import PackageError, package
from openmodcatalogue.sources.base import Source, SourceError
from openmodcatalogue.sources.github import GitHubSource
from openmodcatalogue.writers import (
    load_previous,
    write_index_json,
    write_index_sqlite,
    write_unlisted_json,
)

_TOPIC = re.compile(r"[a-z0-9][a-z0-9-]{0,49}")
_NO_TOPIC = (
    "MOD_TOPIC is not set. In your repository on GitHub, open Settings > "
    "Secrets and variables > Actions > Variables and add a variable named "
    "MOD_TOPIC whose value is the topic your mods carry (for example "
    "my-game-mod). For a local run, pass --topic."
)
# The name may not be "." or "..".
_REPOSITORY = re.compile(r"[A-Za-z0-9_-]+/(?!\.\.?$)[A-Za-z0-9._-]+")
_WRITERS = (
    ("index.json", write_index_json),
    ("index.sqlite", write_index_sqlite),
    ("unlisted.json", write_unlisted_json),
)
_PAGE = "index.html"
_PAGE_SOURCE = Path(__file__).parent / "web" / _PAGE


def main(
    argv: Sequence[str] | None = None,
    *,
    sources: Sequence[Source] | None = None,
    now: datetime | None = None,
    feedback: FeedbackHost | None = None,
) -> int:
    """Run the command and return its exit code.

    `sources`, `now` and `feedback` replace the real hosts and clock in tests.
    """
    args = _parser().parse_args(argv)
    if args.command == "package":
        return _package(args)
    topic = args.topic or os.environ.get("MOD_TOPIC")
    if not topic:
        print(_NO_TOPIC, file=sys.stderr)
        return 2
    if not _TOPIC.fullmatch(topic):
        print(
            f"{topic!r} is not a valid topic: use up to 50 lowercase letters, "
            "digits and hyphens, starting with a letter or digit.",
            file=sys.stderr,
        )
        return 2
    repository = args.feedback_repo
    if repository is None:
        repository = os.environ.get("FEEDBACK_REPO") or None
    if repository is not None and not _REPOSITORY.fullmatch(repository):
        print(
            f"{repository!r} is not a repository for feedback: write it as "
            "owner/repo.",
            file=sys.stderr,
        )
        return 2
    # Stripped, so a stray line break cannot end up in an error message.
    token = (os.environ.get("GITHUB_TOKEN") or "").strip() or None
    if sources is None:
        sources = [GitHubSource(token=token)]
    if feedback is None:
        feedback = open_feedback(repository, token, _log)

    with tempfile.TemporaryDirectory() as temporary:
        staging = Path(temporary)
        try:
            catalogue = build(
                topic,
                sources,
                load_previous(args.previous),
                now or datetime.now(UTC),
                staging / "downloads",
                feedback=feedback,
                log=_log,
            )
        except SourceError as error:
            print(f"build failed: {error}", file=sys.stderr)
            return 1
        _publish(catalogue, staging, args.out)

    print(
        f"{len(catalogue.mods)} mods, {len(catalogue.items)} items, "
        f"{len(catalogue.unlisted)} unlisted"
    )
    return 0


def _log(message: str) -> None:
    print(message, file=sys.stderr)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m openmodcatalogue")
    commands = parser.add_subparsers(dest="command", required=True)
    command = commands.add_parser("build", help="build the catalogue")
    command.add_argument(
        "--topic", help="the topic mods carry (default: the MOD_TOPIC variable)"
    )
    command.add_argument(
        "--out", type=Path, required=True, help="directory to write the files to"
    )
    command.add_argument(
        "--previous", type=Path, help="directory holding the last build's files"
    )
    command.add_argument(
        "--feedback-repo",
        metavar="OWNER/REPO",
        help="the repository holding each mod's discussion (default: the "
        "FEEDBACK_REPO variable; without either there is no feedback)",
    )
    command = commands.add_parser("package", help="check a mod and build its zip")
    command.add_argument(
        "--repo", type=Path, default=Path("."), help="the mod's repository"
    )
    command.add_argument(
        "--root", type=Path, help="the mod's folder (default: the repository)"
    )
    command.add_argument(
        "--out", type=Path, required=True, help="directory to write the zip to"
    )
    command.add_argument(
        "--include",
        action="append",
        default=[],
        help="a file or folder to package, relative to the mod's folder; "
        "may be repeated (default: everything)",
    )
    return parser


def _package(args: argparse.Namespace) -> int:
    try:
        packaged = package(args.repo, args.root or args.repo, args.out, args.include)
    except (PackageError, ManifestError) as error:
        # The message quotes the author's files; a line break in it could
        # start a workflow command in the log.
        print(_one_line(str(error)), file=sys.stderr)
        return 1
    for path in packaged.skipped_links:
        print(f"skipped symbolic link: {_one_line(path)}", file=sys.stderr)
    manifest = packaged.manifest
    print(f"asset={packaged.path}")
    print(f"tag=v{manifest['version']}")
    # The action reads these lines as key=value pairs, so a name holding a
    # line break must not be able to add one.
    print(f"name={_printable(manifest['name'])} {manifest['version']}")
    return 0


def _one_line(text: str) -> str:
    return " ".join(text.split())


def _printable(text: str) -> str:
    """`text` on one line, without control characters such as NUL."""
    return "".join(c for c in _one_line(text) if unicodedata.category(c) != "Cc")


def _publish(catalogue: Catalogue, staging: Path, out: Path) -> None:
    """Write every file before moving any, so a failure leaves `out` untouched."""
    for name, write in _WRITERS:
        write(catalogue, staging / name)
    shutil.copyfile(_PAGE_SOURCE, staging / _PAGE)
    out.mkdir(parents=True, exist_ok=True)
    for name in (*(name for name, _ in _WRITERS), _PAGE):
        shutil.move(staging / name, out / name)


if __name__ == "__main__":
    sys.exit(main())
