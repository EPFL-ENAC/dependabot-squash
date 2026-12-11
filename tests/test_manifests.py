import json

from dependabot_squash.manifests.base import Satisfaction
from dependabot_squash.manifests.npm import NpmHandler
from dependabot_squash.manifests.pyproject_pep621 import PyProjectPep621Handler
from dependabot_squash.manifests.pyproject_poetry import PyProjectPoetryHandler
from dependabot_squash.manifests.requirements import RequirementsHandler


def test_npm_read_update_satisfies(tmp_path):
    path = tmp_path / "package.json"
    path.write_text(
        json.dumps(
            {"dependencies": {"react": "^18.2.0"}, "devDependencies": {"vite": "5.0.0"}}
        )
    )
    handler = NpmHandler(path)

    assert handler.read_dep("react") == "^18.2.0"
    assert handler.satisfies("react", "18.2.0") is Satisfaction.SATISFIED
    assert handler.satisfies("react", "19.0.0") is Satisfaction.BELOW
    assert handler.satisfies("missing", "1.0.0") is Satisfaction.NOT_DECLARED

    assert handler.update_dep("react", "18.3.1") is True
    assert json.loads(path.read_text())["dependencies"]["react"] == "^18.3.1"
    # bare specifier stays bare
    assert handler.update_dep("vite", "5.1.0") is True
    assert json.loads(path.read_text())["devDependencies"]["vite"] == "5.1.0"


def test_npm_discover(tmp_path):
    (tmp_path / "package.json").write_text("{}")
    assert len(NpmHandler.discover(tmp_path)) == 1
    assert NpmHandler.discover(tmp_path / "nope") == []


def test_pep621(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text(
        '[project]\nname = "x"\n'
        'dependencies = ["fastapi>=0.100.0", "httpx[http2]>=0.27.0"]\n'
    )
    handlers = PyProjectPep621Handler.discover(tmp_path)
    assert len(handlers) == 1
    handler = handlers[0]

    assert handler.satisfies("fastapi", "0.100.0") is Satisfaction.SATISFIED
    assert handler.satisfies("fastapi", "0.110.0") is Satisfaction.BELOW
    # prefix-name guard: httpx-utils must not match httpx
    assert handler.read_dep("fastapi-utils") is None

    assert handler.update_dep("fastapi", "0.110.0") is True
    assert ">=0.110.0" in path.read_text()
    assert handler.update_dep("httpx", "0.28.0") is True
    assert "httpx[http2]>=0.28.0" in path.read_text()


def test_pep621_dependency_groups(tmp_path):
    # Regression: uv dev deps live in [dependency-groups]; update_dep bumped them
    # but read_dep missed them, so their PRs stayed open as "removed".
    path = tmp_path / "pyproject.toml"
    path.write_text(
        '[project]\nname = "x"\n'
        '[dependency-groups]\n'
        'lint = ["ruff>=0.17.5"]\n'
        'dev = [{include-group = "lint"}, "ty>=0.0.104"]\n'
    )
    handlers = PyProjectPep621Handler.discover(tmp_path)
    assert len(handlers) == 1
    handler = handlers[0]

    assert handler.update_dep("ty", "0.0.107") is True
    assert handler.satisfies("ty", "0.0.107") is Satisfaction.SATISFIED
    assert handler.satisfies("ruff", "0.17.5") is Satisfaction.SATISFIED
    assert handler.satisfies("ruff", "0.17.6") is Satisfaction.BELOW


def test_pep621_uv_git_tag(tmp_path):
    # Regression: a bare name pinned by a git tag in [tool.uv.sources] read as
    # "removed", so its PR was neither applied nor closed.
    path = tmp_path / "pyproject.toml"
    path.write_text(
        '[project]\nname = "x"\n'
        'dependencies = ["files-lib", "other-lib", "httpx>=0.27.0"]\n'
        '[tool.uv.sources]\n'
        'files-lib = { git = "https://example.org/files-lib", tag = "1.4.1" }\n'
        'other-lib = { git = "https://example.org/other-lib", tag = "v2.0.0" }\n'
    )
    handler = PyProjectPep621Handler(path)

    assert handler.satisfies("files-lib", "1.4.1") is Satisfaction.SATISFIED
    assert handler.satisfies("files-lib", "1.5.0") is Satisfaction.BELOW

    assert handler.update_dep("files-lib", "1.5.0") is True
    assert 'files-lib", tag = "1.5.0" }' in path.read_text()
    assert handler.satisfies("files-lib", "1.5.0") is Satisfaction.SATISFIED
    # the "v" prefix of a tag stays
    assert handler.update_dep("other-lib", "2.1.0") is True
    assert 'tag = "v2.1.0"' in path.read_text()
    assert 'httpx>=0.27.0' in path.read_text()


def test_pep621_bare_name_is_not_removed(tmp_path):
    # A bare name with no pin is declared; the manifest cannot prove the bump.
    path = tmp_path / "pyproject.toml"
    path.write_text('[project]\nname = "x"\ndependencies = ["requests"]\n')
    handler = PyProjectPep621Handler(path)

    assert handler.satisfies("requests", "2.0.0") is Satisfaction.BELOW
    assert handler.satisfies("missing", "2.0.0") is Satisfaction.NOT_DECLARED


def test_pep621_list_of_sources_reads_as_unpinned(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text(
        '[project]\nname = "x"\ndependencies = ["files-lib"]\n'
        '[tool.uv.sources]\n'
        'files-lib = [{ git = "https://example.org/files-lib", tag = "1.4.1" }]\n'
    )
    handler = PyProjectPep621Handler(path)

    assert handler.satisfies("files-lib", "1.4.1") is Satisfaction.BELOW


def test_poetry(tmp_path):
    path = tmp_path / "pyproject.toml"
    path.write_text(
        "[tool.poetry.dependencies]\n"
        'python = "^3.11"\n'
        'requests = "^2.28.0"\n'
        'fastapi = {version = "^0.100.0", extras = ["all"]}\n'
    )
    handlers = PyProjectPoetryHandler.discover(tmp_path)
    assert len(handlers) == 1
    handler = handlers[0]

    assert handler.read_dep("requests") == "^2.28.0"
    assert handler.read_dep("fastapi") == "^0.100.0"

    assert handler.update_dep("requests", "2.31.0") is True
    assert 'requests = "^2.31.0"' in path.read_text()
    assert handler.update_dep("fastapi", "0.110.0") is True
    assert '"^0.110.0"' in path.read_text()


def test_requirements(tmp_path):
    path = tmp_path / "requirements.txt"
    path.write_text("requests==2.28.0\nhttpx>=0.27.0  # keep comment\n")
    handlers = RequirementsHandler.discover(tmp_path)
    assert len(handlers) == 1
    handler = handlers[0]

    assert handler.read_dep("requests") == "==2.28.0"
    assert handler.satisfies("requests", "2.28.0") is Satisfaction.SATISFIED

    assert handler.update_dep("requests", "2.31.0") is True
    assert "requests==2.31.0" in path.read_text()
    assert handler.update_dep("httpx", "0.28.0") is True
    text = path.read_text()
    assert "httpx>=0.28.0" in text
    assert "# keep comment" in text
