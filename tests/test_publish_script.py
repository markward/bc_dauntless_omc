"""The publishing rules of actions/release-mod, run against a fake `gh`."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "actions" / "release-mod" / "publish.sh"
BASH = shutil.which("bash")

# The fake applies the script's own --jq expressions, so those are tested too.
pytestmark = pytest.mark.skipif(
    BASH is None or shutil.which("jq") is None, reason="needs bash and jq"
)

SHA = "a" * 40
OTHER = "b" * 40
REPO = "owner/mod"
RELEASES = f"repos/{REPO}/releases?per_page=100"
REFS = f"repos/{REPO}/git/matching-refs/tags/v1.0.0"

# Answers `gh api` from responses.json, logs every call, and fails on any call
# it was not told about.
FAKE_GH = """
import json, pathlib, subprocess, sys

here = pathlib.Path(__file__).parent
args = sys.argv[1:]
with open(here / "calls.jsonl", "a") as log:
    log.write(json.dumps(args) + "\\n")
if args[:2] == ["release", "create"]:
    sys.exit(0)
assert args[0] == "api", args
if "DELETE" in args:
    sys.exit(0)
jq = args[args.index("--jq") + 1]
path = next(a for a in args[1:] if a.startswith("repos/"))
responses = json.loads((here / "responses.json").read_text())
if path not in responses:
    sys.exit(f"gh: Not Found (HTTP 404): {path}")
done = subprocess.run(["jq", "-r", jq], input=json.dumps(responses[path]), text=True)
sys.exit(done.returncode)
"""


def release(tag: str, *, draft: bool = False, number: int = 7) -> dict:
    return {"id": number, "draft": draft, "tag_name": tag}


def ref(sha: str, kind: str = "commit", tag: str = "v1.0.0") -> dict:
    return {"ref": f"refs/tags/{tag}", "object": {"type": kind, "sha": sha}}


class Run:
    def __init__(self, done, calls, outputs):
        self.code = done.returncode
        self.text = done.stdout + done.stderr
        self.calls = calls
        self.outputs = outputs

    @property
    def creates(self) -> list[list[str]]:
        return [c for c in self.calls if c[:2] == ["release", "create"]]

    @property
    def deletes(self) -> list[list[str]]:
        return [c for c in self.calls if "DELETE" in c or "delete" in c[:2]]


@pytest.fixture
def publish(tmp_path):
    def run(*, releases=(), refs=(), responses=None, **environment) -> Run:
        gh = tmp_path / "gh"
        gh.write_text(f"#!{sys.executable}\n{FAKE_GH}")
        gh.chmod(0o755)
        answers = {RELEASES: list(releases), REFS: list(refs), **(responses or {})}
        answers = {k: v for k, v in answers.items() if v is not None}
        (tmp_path / "responses.json").write_text(json.dumps(answers))
        output = tmp_path / "output"
        output.write_text("")
        env = {
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "TAG": "v1.0.0",
            "VERSION": "1.0.0",
            "NAME": 'My "Mod" $(touch pwned) 1.0.0',
            "ASSET": str(tmp_path / "my-mod-1.0.0.mod.zip"),
            "GH_TOKEN": "token",
            "GITHUB_REPOSITORY": REPO,
            "GITHUB_SHA": SHA,
            "GITHUB_REF_NAME": "main",
            "GITHUB_REF_TYPE": "branch",
            "DEFAULT_BRANCH": "main",
            "GITHUB_OUTPUT": str(output),
            **environment,
        }
        done = subprocess.run(
            [BASH, str(SCRIPT)],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=60,
        )
        log = tmp_path / "calls.jsonl"
        calls = (
            [json.loads(line) for line in log.read_text().splitlines()]
            if log.exists()
            else []
        )
        assert not (tmp_path / "pwned").exists()
        return Run(done, calls, output.read_text().splitlines())

    return run


def test_creates_a_release_when_there_is_none(publish, tmp_path):
    run = publish()

    assert run.code == 0, run.text
    assert run.creates == [
        [
            "release",
            "create",
            "v1.0.0",
            str(tmp_path / "my-mod-1.0.0.mod.zip"),
            "--repo",
            REPO,
            "--title",
            'My "Mod" $(touch pwned) 1.0.0',
            "--generate-notes",
            "--target",
            SHA,
        ]
    ]
    assert run.deletes == []
    assert run.outputs == ["released=true"]


@pytest.mark.parametrize(
    "environment",
    [
        {"GITHUB_REF_NAME": "feature"},
        {"GITHUB_REF_NAME": "12/merge"},
        {"GITHUB_REF_TYPE": "tag"},
        {"DEFAULT_BRANCH": "*"},
    ],
)
def test_refuses_anything_but_the_default_branch(publish, environment):
    run = publish(**environment)

    assert run.code == 1
    assert "default branch" in run.text
    assert run.creates == []
    assert run.deletes == []


def test_asks_for_the_default_branch_when_the_event_does_not_say(publish):
    run = publish(
        DEFAULT_BRANCH="", responses={f"repos/{REPO}": {"default_branch": "main"}}
    )

    assert run.code == 0, run.text
    assert len(run.creates) == 1


@pytest.mark.parametrize("tag", ["v1.0.0", "1.0.0"])
def test_leaves_a_released_version_alone(publish, tag):
    # The tag being on another commit does not matter: nothing is published.
    run = publish(
        releases=[release("v0.9.0", number=1), release(tag)], refs=[ref(OTHER)]
    )

    assert run.code == 0, run.text
    assert (
        '::notice::version 1.0.0 is already released; change "version" in '
        "mod-manifest.json to publish again" in run.text
    )
    assert run.creates == []
    assert run.deletes == []
    assert run.outputs == ["released=false"]


def test_a_published_release_wins_over_a_draft_listed_first(publish):
    run = publish(releases=[release("v1.0.0", draft=True), release("v1.0.0")])

    assert run.outputs == ["released=false"]
    assert run.creates == []
    assert run.deletes == []


def test_completes_a_tag_left_on_the_same_commit(publish):
    run = publish(refs=[ref(SHA)])

    assert run.code == 0, run.text
    [create] = run.creates
    assert "--verify-tag" in create
    assert run.deletes == []
    assert run.outputs == ["released=true"]


def test_follows_an_annotated_tag_to_its_commit(publish):
    run = publish(
        refs=[ref("c" * 40, "tag")],
        responses={
            f"repos/{REPO}/git/tags/{'c' * 40}": {
                "object": {"type": "commit", "sha": SHA}
            }
        },
    )

    assert run.code == 0, run.text
    assert "--verify-tag" in run.creates[0]


@pytest.mark.parametrize("drafts", [[], [release("v1.0.0", draft=True)]])
def test_refuses_a_tag_on_another_commit(publish, drafts):
    run = publish(releases=drafts, refs=[ref(OTHER)])

    assert run.code == 1
    assert "delete the tag" in run.text
    assert run.creates == []
    assert run.deletes == []
    assert run.outputs == []


def test_a_longer_tag_that_starts_the_same_is_not_this_tag(publish):
    run = publish(refs=[ref(OTHER, tag="v1.0.0-rc1")])

    assert run.code == 0, run.text
    assert "--verify-tag" not in run.creates[0]


def test_replaces_drafts_without_touching_the_tag(publish):
    run = publish(
        releases=[
            release("v1.0.0", draft=True, number=11),
            release("v2.0.0", draft=True, number=12),
            release("v1.0.0", draft=True, number=13),
        ],
        refs=[ref(SHA)],
    )

    assert run.code == 0, run.text
    assert run.deletes == [
        ["api", "-X", "DELETE", f"repos/{REPO}/releases/11"],
        ["api", "-X", "DELETE", f"repos/{REPO}/releases/13"],
    ]
    assert run.calls[-1][:2] == ["release", "create"]


@pytest.mark.parametrize(
    "responses",
    [
        {RELEASES: None},
        {REFS: None},
        {REFS: [ref("c" * 40, "tag")]},  # the tag object cannot be read
    ],
)
def test_stops_when_github_cannot_be_asked(publish, responses):
    run = publish(responses=responses)

    assert run.code != 0
    assert run.creates == []
    assert run.deletes == []


def _checkout(path, *, commit: bool) -> str:
    def git(*args):
        return subprocess.run(
            ["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
            check=True, capture_output=True, text=True,
        ).stdout.strip()

    path.mkdir()
    git("init", "-q")
    if commit:
        git("commit", "-q", "--allow-empty", "-m", "one")
        return git("rev-parse", "HEAD")
    return ""


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_refuses_files_that_are_not_the_commit_the_run_started_from(publish, tmp_path):
    workspace = tmp_path / "workspace"
    _checkout(workspace, commit=True)

    run = publish(GITHUB_WORKSPACE=str(workspace))

    assert run.code == 1
    assert "not the commit" in run.text
    assert run.creates == [] and run.deletes == []


@pytest.mark.skipif(shutil.which("git") is None, reason="needs git")
def test_publishes_when_the_files_are_the_commit_the_run_started_from(publish, tmp_path):
    workspace = tmp_path / "workspace"
    head = _checkout(workspace, commit=True)

    run = publish(GITHUB_WORKSPACE=str(workspace), GITHUB_SHA=head)

    assert run.code == 0, run.text
    assert len(run.creates) == 1
