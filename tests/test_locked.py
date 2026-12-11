import json
import subprocess

from dependabot_squash import locked
from dependabot_squash.dependabot_pr import Dep


def _npm_lock(*entries: tuple[str, str]) -> str:
    return json.dumps({"packages": {"": {}, **{key: {"version": v} for key, v in entries}}})


def test_versions_npm_finds_nested_copies_only_of_that_package():
    text = _npm_lock(
        ("node_modules/cross-spawn", "7.1.2"),
        ("node_modules/a/node_modules/cross-spawn", "6.0.5"),
        ("node_modules/not-cross-spawn", "1.0.0"),
    )
    assert locked.versions("package-lock.json", text, "cross-spawn") == ["7.1.2", "6.0.5"]


def test_versions_uv_normalizes_the_name():
    text = '[[package]]\nname = "typing-extensions"\nversion = "4.12.0"\n'
    assert locked.versions("uv.lock", text, "typing_extensions") == ["4.12.0"]


def test_covers():
    assert locked.covers(["7.1.2"], ["7.1.2"], "7.1.2")
    assert locked.covers(["7.2.0"], ["7.1.2"], "7.1.2")
    assert not locked.covers(["7.0.6"], ["7.1.2"], "7.1.2")
    assert not locked.covers([], ["7.1.2"], "7.1.2")
    # an old nested copy is fine when the PR keeps it too, not when the PR bumped it
    assert locked.covers(["6.0.5", "7.1.2"], ["6.0.5", "7.1.2"], "7.1.2")
    assert not locked.covers(["6.0.5", "7.1.2"], ["7.1.2"], "7.1.2")
    # a copy between the PR's versions is one the PR bumped
    assert not locked.covers(["1.0", "2.4", "3.0"], ["1.0", "2.5"], "2.5")


def _git(repo, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
        cwd=repo, check=True, capture_output=True,
    )


def test_holds_reads_the_lockfiles_the_pr_changes(tmp_path, monkeypatch):
    # Regression: an indirect-only PR stayed open although the tree had the bump.
    lock = tmp_path / "frontend" / "package-lock.json"
    lock.parent.mkdir()
    lock.write_text(_npm_lock(("node_modules/cross-spawn", "7.0.6")))
    _git(tmp_path, "init", "-q", "-b", "dev")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    _git(tmp_path, "checkout", "-qb", "bump")
    lock.write_text(_npm_lock(("node_modules/cross-spawn", "7.1.2")))
    _git(tmp_path, "commit", "-qam", "bump")
    _git(tmp_path, "update-ref", "refs/remotes/origin/bump", "bump")
    _git(tmp_path, "checkout", "-q", "dev")
    monkeypatch.chdir(tmp_path)
    dep = Dep("cross-spawn", "7.1.2", "indirect")

    assert locked.holds(dep, "bump", tmp_path) is False
    lock.write_text(_npm_lock(("node_modules/cross-spawn", "7.1.2")))
    assert locked.holds(dep, "bump", tmp_path) is True
    # a dep the PR's lockfiles do not hold is never taken as present
    assert locked.holds(Dep("left-pad", "1.3.0", "indirect"), "bump", tmp_path) is False
