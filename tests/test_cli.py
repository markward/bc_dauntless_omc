import json
from datetime import UTC, datetime

import pytest

from openmodcatalogue import __main__ as cli
from openmodcatalogue.__main__ import main
from openmodcatalogue.sources.base import SourceError
from tests.fakes import EXAMPLE_MANIFEST, FakeFeedbackHost, FakeSource
from tests.test_build import one_mod

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
OUTPUTS = ("index.json", "index.sqlite", "unlisted.json", "index.html")


@pytest.fixture(autouse=True)
def no_topic_in_environment(monkeypatch):
    monkeypatch.delenv("MOD_TOPIC", raising=False)
    monkeypatch.delenv("FEEDBACK_REPO", raising=False)


def run(*arguments, source=None, feedback=None):
    return main(
        ["build", *map(str, arguments)],
        sources=[source or one_mod()],
        now=NOW,
        feedback=feedback,
    )


def published_topic(directory):
    return json.loads((directory / "index.json").read_text("utf-8"))["topic"]


def test_build_writes_the_data_files_and_the_page(tmp_path):
    out = tmp_path / "out"

    assert run("--topic", "example-mod", "--out", out) == 0
    assert sorted(path.name for path in out.iterdir()) == sorted(OUTPUTS)


def test_page_never_writes_catalogue_text_as_html(tmp_path):
    out = tmp_path / "out"
    run("--topic", "example-mod", "--out", out)
    page = (out / "index.html").read_text("utf-8")

    assert "index.json" in page and "unlisted.json" in page
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert unsafe not in page


def test_topic_from_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("MOD_TOPIC", "from-environment")

    assert run("--out", tmp_path) == 0
    assert published_topic(tmp_path) == "from-environment"


def test_flag_overrides_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("MOD_TOPIC", "from-environment")

    assert run("--topic", "from-flag", "--out", tmp_path) == 0
    assert published_topic(tmp_path) == "from-flag"


def test_missing_topic_exits_2_with_setup_instructions(tmp_path, capsys):
    assert run("--out", tmp_path / "out") == 2
    assert capsys.readouterr().err == (
        "MOD_TOPIC is not set. In your repository on GitHub, open Settings > "
        "Secrets and variables > Actions > Variables and add a variable named "
        "MOD_TOPIC whose value is the topic your mods carry (for example "
        "my-game-mod). For a local run, pass --topic.\n"
    )
    assert not (tmp_path / "out").exists()


def test_empty_topic_variable_counts_as_missing(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MOD_TOPIC", "")

    assert run("--out", tmp_path) == 2
    assert "MOD_TOPIC is not set" in capsys.readouterr().err


@pytest.mark.parametrize("topic", ["Has Spaces", "-leading", "a" * 51, "topic\n"])
def test_invalid_topic_exits_2(tmp_path, capsys, topic):
    assert run(f"--topic={topic}", "--out", tmp_path / "out") == 2
    assert repr(topic) in capsys.readouterr().err
    assert not (tmp_path / "out").exists()


def test_previous_directory_is_used(tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    assert run("--topic", "example-mod", "--out", first) == 0

    source = one_mod()
    arguments = ("--topic", "example-mod", "--previous", first, "--out", second)
    assert run(*arguments, source=source) == 0

    assert source.downloaded == []
    assert (second / "index.json").read_bytes() == (first / "index.json").read_bytes()


def test_discovery_failure_exits_1_and_leaves_out_untouched(tmp_path, capsys):
    out = tmp_path / "out"
    out.mkdir()
    (out / "index.json").write_text("old", "utf-8")
    source = FakeSource([], {}, {}, discover_error=SourceError("search is down"))

    assert run("--topic", "example-mod", "--out", out, source=source) == 1

    assert "search is down" in capsys.readouterr().err
    assert [path.name for path in out.iterdir()] == ["index.json"]
    assert (out / "index.json").read_text("utf-8") == "old"


def test_summary_line(tmp_path, capsys):
    assert run("--topic", "example-mod", "--out", tmp_path) == 0
    assert capsys.readouterr().out == "1 mods, 3 items, 0 unlisted\n"


@pytest.fixture
def hosts_asked(monkeypatch):
    """The (repository, token) pairs a feedback host was asked for."""
    asked = []

    def open_feedback(repository, token, log):
        asked.append((repository, token))

    monkeypatch.setattr(cli, "open_feedback", open_feedback)
    monkeypatch.setenv("GITHUB_TOKEN", "tok")
    return asked


@pytest.mark.parametrize("variable", [None, ""])
def test_no_feedback_repository_means_no_host(
    tmp_path, monkeypatch, hosts_asked, variable
):
    if variable is not None:
        monkeypatch.setenv("FEEDBACK_REPO", variable)

    assert run("--topic", "example-mod", "--out", tmp_path) == 0
    assert hosts_asked == [(None, "tok")]


def test_feedback_repository_from_flag_or_environment(
    tmp_path, monkeypatch, hosts_asked
):
    monkeypatch.setenv("FEEDBACK_REPO", "env/repo")
    run("--topic", "example-mod", "--out", tmp_path)
    run("--topic", "example-mod", "--out", tmp_path, "--feedback-repo", "a-b/c.d_e")

    assert hosts_asked == [("env/repo", "tok"), ("a-b/c.d_e", "tok")]


@pytest.mark.parametrize(
    "value", ["", "name", "a/b/c", "a/", "/b", "a b/c", "a/..", "a/b\n"]
)
def test_bad_feedback_repository_exits_2(tmp_path, capsys, hosts_asked, value):
    out = tmp_path / "out"

    assert run("--topic", "example-mod", "--out", out, f"--feedback-repo={value}") == 2
    assert repr(value) in capsys.readouterr().err
    assert hosts_asked == []
    assert not out.exists()


def test_feedback_without_a_token_builds_and_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)

    assert run("--topic", "example-mod", "--out", tmp_path, "--feedback-repo=a/b") == 0
    assert "feedback needs a token" in capsys.readouterr().err


def test_feedback_host_reaches_the_build(tmp_path):
    host = FakeFeedbackHost()

    assert run("--topic", "example-mod", "--out", tmp_path, feedback=host) == 0

    (mod,) = json.loads((tmp_path / "index.json").read_text("utf-8"))["mods"]
    assert mod["discussion_url"]


def package_run(tmp_path, *arguments, **changes):
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    manifest = {**EXAMPLE_MANIFEST, **changes}
    (repo / "mod-manifest.json").write_text(json.dumps(manifest), "utf-8")
    command = ["package", "--repo", repo, "--out", tmp_path / "out", *arguments]
    return main([str(argument) for argument in command])


def test_package_prints_the_asset_tag_and_name(tmp_path, capsys):
    assert package_run(tmp_path) == 0

    asset = (tmp_path / "out").resolve() / "example-cruiser-pack-1.2.0.mod.zip"
    assert asset.is_file()
    captured = capsys.readouterr()
    assert captured.out == (
        f"asset={asset}\ntag=v1.2.0\nname=Example Cruiser Pack 1.2.0\n"
    )
    assert captured.err == ""


def test_package_name_stays_on_one_line(tmp_path, capsys):
    assert package_run(tmp_path, name="Two\r\nasset=/etc/passwd\u2028x") == 0

    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 3
    assert lines[2] == "name=Two asset=/etc/passwd x 1.2.0"


def test_package_name_has_no_control_characters(tmp_path, capsys):
    assert package_run(tmp_path, name="a\u0000b\u001b\u009fc \t d") == 0

    assert capsys.readouterr().out.splitlines()[2] == "name=abc d 1.2.0"


def test_package_error_cannot_start_a_workflow_command(tmp_path, capsys):
    item = {**EXAMPLE_MANIFEST["items"][0], "attributes": {"k\n::stop-commands::zz\n": {}}}

    assert package_run(tmp_path, items=[item]) == 1

    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 1
    assert "::stop-commands::zz" in lines[0]
    assert not lines[0].startswith("::")


def test_package_reports_skipped_links(tmp_path, capsys):
    (tmp_path / "repo").mkdir()
    (tmp_path / "repo" / "link").symlink_to(tmp_path)

    assert package_run(tmp_path) == 0
    assert capsys.readouterr().err == "skipped symbolic link: link\n"


def test_package_invalid_manifest_exits_1(tmp_path, capsys):
    assert package_run(tmp_path, format=2) == 1

    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("invalid-manifest: ")


def test_package_refusal_exits_1(tmp_path, capsys):
    assert package_run(tmp_path, "--include", "missing") == 1
    assert "missing" in capsys.readouterr().err


def test_build_still_requires_out(capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(["build", "--topic", "example-mod"])
    assert exit_info.value.code == 2
    assert "--out" in capsys.readouterr().err
