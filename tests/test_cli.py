import json
from datetime import UTC, datetime

import pytest

from openmodcatalogue.__main__ import main
from openmodcatalogue.sources.base import SourceError
from tests.fakes import FakeSource
from tests.test_build import one_mod

NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)
OUTPUTS = ("index.json", "index.sqlite", "unlisted.json", "index.html")


@pytest.fixture(autouse=True)
def no_topic_in_environment(monkeypatch):
    monkeypatch.delenv("MOD_TOPIC", raising=False)


def run(*arguments, source=None):
    return main(["build", *map(str, arguments)], sources=[source or one_mod()], now=NOW)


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
