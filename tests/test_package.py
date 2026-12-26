import json
import os
import zipfile

import pytest

from openmodcatalogue import package as package_module
from openmodcatalogue.manifest import (
    MAX_MANIFEST_BYTES,
    ManifestError,
    read_manifest_from_zip,
)
from openmodcatalogue.package import PackageError, package
from tests.fakes import EXAMPLE_MANIFEST

SECRET = b"secret bytes from outside the repository"


def write(path, content=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)


def make_mod(root, **changes):
    manifest = {**EXAMPLE_MANIFEST, **changes}
    write(root / "mod-manifest.json", json.dumps(manifest))
    write(root / "content" / "ship.txt", "ship")
    write(root / "content" / "deep" / "hull.txt", "hull")
    write(root / "README.md", "readme")
    return manifest


@pytest.fixture
def repo(tmp_path):
    path = tmp_path / "repo"
    path.mkdir()
    return path


@pytest.fixture
def out(tmp_path):
    return tmp_path / "out"


def entries(path):
    with zipfile.ZipFile(path) as archive:
        return archive.namelist()


def contents(path):
    with zipfile.ZipFile(path) as archive:
        return b"".join(archive.read(name) for name in archive.namelist())


def test_valid_mod_is_zipped_with_the_manifest_last(repo, out):
    manifest = make_mod(repo)

    result = package(repo, repo, out)

    expected = out.resolve() / f"{manifest['id']}-{manifest['version']}.mod.zip"
    assert result.path == expected and expected.is_file()
    assert result.manifest == manifest
    assert result.skipped_links == ()
    assert read_manifest_from_zip(result.path) == manifest
    assert entries(result.path) == [
        "README.md",
        "content/deep/hull.txt",
        "content/ship.txt",
        "mod-manifest.json",
    ]
    with zipfile.ZipFile(result.path) as archive:
        assert {i.compress_type for i in archive.infolist()} == {zipfile.ZIP_DEFLATED}


def test_an_existing_zip_is_replaced(repo, out):
    manifest = make_mod(repo)
    write(out / f"{manifest['id']}-{manifest['version']}.mod.zip", "old")

    assert read_manifest_from_zip(package(repo, repo, out).path) == manifest


def test_git_and_github_folders_are_left_out(repo, out):
    make_mod(repo)
    write(repo / ".git" / "x")
    write(repo / ".github" / "workflows" / "w.yml")
    write(repo / "sub" / ".github" / "x")
    write(repo / "sub" / ".git" / "config")

    names = entries(package(repo, repo, out).path)

    assert "sub/.github/x" in names
    assert not [n for n in names if n.startswith((".git/", ".github/"))]
    assert "sub/.git/config" not in names


@pytest.mark.parametrize("include", [["."], [".git"], [".git/x"]])
def test_include_never_packages_the_git_folder(repo, out, include):
    make_mod(repo)
    write(repo / ".git" / "x")

    assert ".git/x" not in entries(package(repo, repo, out, include).path)


def test_include_narrows_the_zip(repo, out):
    make_mod(repo)

    result = package(repo, repo, out, ["content"])

    assert entries(result.path) == [
        "content/deep/hull.txt",
        "content/ship.txt",
        "mod-manifest.json",
    ]


def test_include_takes_files_once(repo, out):
    make_mod(repo)

    result = package(
        repo, repo, out, ["content/ship.txt", "content/ship.txt", "mod-manifest.json"]
    )

    assert entries(result.path) == ["content/ship.txt", "mod-manifest.json"]


@pytest.mark.parametrize(
    "include", ["../outside", "/etc/passwd", "missing", "", "content/../../outside"]
)
def test_include_that_is_missing_or_escapes_is_refused(repo, out, include):
    make_mod(repo)
    write(repo.parent / "outside", SECRET)

    with pytest.raises(PackageError):
        package(repo, repo, out, [include])
    assert not list(out.glob("*"))


def test_root_outside_the_repository_is_refused(repo, out, tmp_path):
    make_mod(repo)
    make_mod(tmp_path / "elsewhere")

    with pytest.raises(PackageError):
        package(repo, tmp_path / "elsewhere", out)
    with pytest.raises(PackageError):
        package(repo, repo / "..", out)


def test_root_linked_to_outside_the_repository_is_refused(repo, out, tmp_path):
    make_mod(repo)
    make_mod(tmp_path / "elsewhere")
    os.symlink(tmp_path / "elsewhere", repo / "dist")

    with pytest.raises(PackageError):
        package(repo, repo / "dist", out)


def test_root_that_is_not_a_folder_is_refused(repo, out):
    make_mod(repo)

    for root in (repo / "missing", repo / "README.md"):
        with pytest.raises(PackageError):
            package(repo, root, out)


def test_symbolic_links_are_skipped_and_listed(repo, out, tmp_path):
    make_mod(repo)
    write(tmp_path / "secret.txt", SECRET)
    write(tmp_path / "secrets" / "key", SECRET)
    os.symlink(tmp_path / "secret.txt", repo / "content" / "link.txt")
    os.symlink(tmp_path / "secrets", repo / "linked")

    result = package(repo, repo, out)

    assert result.skipped_links == ("content/link.txt", "linked")
    assert not [n for n in entries(result.path) if "link" in n]
    assert SECRET not in contents(result.path)


@pytest.mark.parametrize("include", ["link.txt", "linked", "linked/key"])
def test_include_through_a_link_to_outside_is_refused(repo, out, tmp_path, include):
    make_mod(repo)
    write(tmp_path / "secrets" / "key", SECRET)
    os.symlink(tmp_path / "secrets" / "key", repo / "link.txt")
    os.symlink(tmp_path / "secrets", repo / "linked")

    with pytest.raises(PackageError):
        package(repo, repo, out, [include])
    assert not list(out.glob("*"))


def test_include_of_a_link_inside_the_folder_is_skipped(repo, out):
    make_mod(repo)
    os.symlink(repo / "content", repo / "alias")

    result = package(repo, repo, out, ["alias/ship.txt"])

    assert result.skipped_links == ("alias",)
    assert entries(result.path) == ["mod-manifest.json"]


def test_a_linked_manifest_is_refused(repo, out, tmp_path):
    write(tmp_path / "manifest.json", json.dumps(EXAMPLE_MANIFEST))
    os.symlink(tmp_path / "manifest.json", repo / "mod-manifest.json")

    with pytest.raises(PackageError):
        package(repo, repo, out)


def test_out_inside_root_is_left_out(repo):
    manifest = make_mod(repo)
    out = repo / "build"
    write(out / "old-0.1.mod.zip", "old")

    first = package(repo, repo, out)
    again = package(repo, repo, out)

    assert first.path == again.path
    assert first.path.name == f"{manifest['id']}-{manifest['version']}.mod.zip"
    assert not [n for n in entries(again.path) if n.endswith(".mod.zip")]


def test_out_holding_the_mod_folder_is_refused(repo, tmp_path):
    make_mod(repo)

    for out in (repo, tmp_path):
        with pytest.raises(PackageError):
            package(repo, repo, out)


def test_missing_manifest_is_refused(repo, out):
    with pytest.raises(PackageError, match="mod-manifest.json"):
        package(repo, repo, out)


@pytest.mark.parametrize(
    "raw, reason",
    [
        (b'{"format": 1}', "invalid-manifest"),
        (b"{not json", "invalid-manifest"),
        (b" " * (MAX_MANIFEST_BYTES + 1), "manifest-too-large"),
    ],
)
def test_bad_manifest_is_refused_as_the_catalogue_would(repo, out, raw, reason):
    write(repo / "mod-manifest.json", raw)

    with pytest.raises(ManifestError) as error:
        package(repo, repo, out)
    assert error.value.reason == reason


@pytest.mark.parametrize(
    "version", ["1..0", "1.0.lock", "1.0.", "a b", "-1", "v" * 101, "1/0", "1.0\n"]
)
def test_version_that_cannot_name_a_release_is_refused(repo, out, version):
    make_mod(repo, version=version)

    with pytest.raises(PackageError, match="version"):
        package(repo, repo, out)


@pytest.mark.parametrize("version", ["1.0.0", "2026.12+build-3", "1_0", "v" * 100])
def test_version_that_can_name_a_release_is_accepted(repo, out, version):
    make_mod(repo, version=version)

    assert package(repo, repo, out).path.is_file()


def test_root_below_the_repository_needs_a_manifest_at_the_top(repo, out):
    make_mod(repo / "dist")

    with pytest.raises(PackageError, match="top level"):
        package(repo, repo / "dist", out)

    for bad in ("[]", "not json"):
        write(repo / "mod-manifest.json", bad)
        with pytest.raises(PackageError, match="top level"):
            package(repo, repo / "dist", out)

    write(repo / "mod-manifest.json", "{}")
    assert "content/ship.txt" in entries(package(repo, repo / "dist", out).path)


def test_oversized_zip_is_refused_and_removed(repo, out, monkeypatch):
    make_mod(repo)
    monkeypatch.setattr(package_module, "MAX_ASSET_BYTES", 10)

    with pytest.raises(PackageError):
        package(repo, repo, out)
    assert list(out.iterdir()) == []


def test_zip_the_catalogue_cannot_read_is_removed(repo, out, monkeypatch):
    make_mod(repo)
    monkeypatch.setattr("openmodcatalogue.ranged.MAX_RANGED_BYTES", 10)

    with pytest.raises(PackageError):
        package(repo, repo, out)
    assert list(out.iterdir()) == []


def test_files_dated_before_1980_are_packaged(repo, out):
    make_mod(repo)
    os.utime(repo / "README.md", (0, 0))

    assert "README.md" in entries(package(repo, repo, out).path)


def test_a_linked_repository_manifest_is_refused(repo, out):
    make_mod(repo / "dist")
    os.symlink("dist/mod-manifest.json", repo / "mod-manifest.json")

    with pytest.raises(PackageError, match="symbolic link"):
        package(repo, repo / "dist", out)


def make_link_loop(folder):
    os.symlink("b", folder / "a")
    os.symlink("a", folder / "b")


def test_root_that_is_a_link_loop_is_refused(repo, out):
    make_mod(repo)
    make_link_loop(repo)

    with pytest.raises(PackageError):
        package(repo, repo / "a", out)


def test_include_that_is_a_link_loop_is_refused(repo, out):
    make_mod(repo)
    make_link_loop(repo)

    with pytest.raises(PackageError):
        package(repo, repo, out, ["a"])
    assert not list(out.glob("*"))
