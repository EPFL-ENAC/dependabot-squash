import subprocess

import yaml

from dependabot_squash import cli, scaffold
from dependabot_squash.discovery import load_targets


def _repo(tmp_path):
    files = {
        ".github/workflows/ci.yml": "on: push\n",
        "backend/pyproject.toml": '[project]\nname = "b"\ndependencies = ["fastapi>=0.1"]\n',
        "backend/uv.lock": "",
        "backend/Dockerfile": "FROM python:3.12\n",
        "svc/pyproject.toml": '[tool.poetry.dependencies]\nrequests = "^2.0"\n',
        "tools/requirements-dev.txt": "ruff==0.5.0\n",
        "frontend/package.json": '{"dependencies": {"vue": "^3.0.0"}}',
        "frontend/Dockerfile": "FROM node:22\n",
        "frontend/node_modules/x/package.json": "{}",
        ".devcontainer/Dockerfile": "FROM ubuntu\n",
        "docker-compose.yml": "services: {}\n",
        "lint/pyproject.toml": "[tool.ruff]\nline-length = 100\n",
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    return tmp_path


def test_detect_finds_each_ecosystem(tmp_path):
    entries = {e.ecosystem: e.directories for e in scaffold.detect(_repo(tmp_path))}
    assert entries == {
        "github-actions": ("/",),
        "uv": ("/backend",),
        "pip": ("/svc", "/tools"),
        "npm": ("/frontend",),
        "docker": ("/backend", "/frontend"),
        "docker-compose": ("/",),
    }


def test_generated_file_gives_the_squash_a_handler_for_each_manifest(tmp_path):
    repo = _repo(tmp_path)
    (repo / scaffold.CONFIG_PATH).write_text(scaffold.propose(repo))
    for target in load_targets(repo):
        if target.ecosystem in {"npm", "uv", "pip"}:
            assert target.handlers, (target.ecosystem, target.directory)


def test_cooldown_and_ignore_follow_the_ecosystem(tmp_path):
    data = yaml.safe_load(scaffold.propose(_repo(tmp_path), "dev"))
    by_eco = {u["package-ecosystem"]: u for u in data["updates"]}
    assert data["version"] == 2
    assert by_eco["npm"]["cooldown"]["semver-major-days"] == 30
    # Dependabot refuses the semver keys for these ecosystems.
    for eco in ("github-actions", "docker", "docker-compose"):
        assert by_eco[eco]["cooldown"] == {"default-days": 7}
    assert "ignore" not in by_eco["github-actions"]
    assert by_eco["docker"]["ignore"][0]["update-types"] == ["version-update:semver-major"]
    assert all(u["target-branch"] == "dev" for u in data["updates"])
    assert by_eco["pip"]["directories"] == ["/svc", "/tools"]


def test_no_target_branch_without_a_dev_branch(tmp_path):
    data = yaml.safe_load(scaffold.propose(_repo(tmp_path)))
    assert all("target-branch" not in u for u in data["updates"])


def test_empty_repository_proposes_nothing(tmp_path):
    (tmp_path / "README.md").write_text("x")
    assert scaffold.propose(tmp_path) is None


def test_init_writes_the_file_and_names_the_next_step(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path)
    monkeypatch.setattr(cli, "_repo_root", lambda: repo)
    assert cli.main(["init", "--dry-run"]) == 0
    assert not (repo / scaffold.CONFIG_PATH).exists()
    assert cli.main(["init", "--yes"]) == 0
    assert (repo / scaffold.CONFIG_PATH).is_file()
    assert "merge it into `main`" in capsys.readouterr().out
    assert cli.main(["init", "--yes"]) == 0
    assert "exists already" in capsys.readouterr().out


def test_bare_command_proposes_the_file_and_stops(tmp_path, monkeypatch, capsys):
    repo = _repo(tmp_path)
    monkeypatch.setattr(cli, "_repo_root", lambda: repo)
    monkeypatch.setattr(cli.shutil, "which", lambda _: "/usr/bin/gh")
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: False)
    assert cli.main([]) == 1
    out = capsys.readouterr().out
    assert "No .github/dependabot.yml found" in out and 'package-ecosystem: "uv"' in out
    assert not (repo / scaffold.CONFIG_PATH).exists()


def test_a_file_counts_before_its_first_commit(tmp_path):
    repo = _repo(tmp_path)
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "frontend/package.json"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
    (repo / ".gitignore").write_text("svc/\n")
    entries = {e.ecosystem: e.directories for e in scaffold.detect(repo)}
    assert entries["docker"] == ("/backend", "/frontend")
    assert entries["pip"] == ("/tools",)
