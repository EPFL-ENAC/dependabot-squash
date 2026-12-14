"""Write a first ``.github/dependabot.yml`` from the files of a repository."""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .manifests import handlers_for

CONFIG_PATH = Path(".github") / "dependabot.yml"

# Dependabot accepts the semver-*-days cooldown keys for these ecosystems only.
_SEMVER_COOLDOWN = {"npm", "uv", "pip"}
# An action or an image has no manifest: the squash applies the pull request diff.
_DIFF_ECOSYSTEMS = ("github-actions", "docker", "docker-compose")
_ORDER = ("github-actions", "uv", "pip", "npm", "docker", "docker-compose")
_SKIP_DIRS = {"node_modules", "vendor", "dist", "build", "site-packages", "__pycache__"}
_COMPOSE_RE = re.compile(r"^(docker-)?compose([.-].+)?\.ya?ml$")

_HEADER = """\
# Written by `dependabot-squash init`. Change it to fit the repository.
#
# cooldown: Dependabot waits some days before it proposes a new release,
#   so a malicious release is usually removed before it reaches you.
# ignore: Dependabot opens no pull request for a major version. Do each
#   major upgrade by hand. GitHub Actions keep their major updates,
#   because a workflow pinned at a major version gets no fix without them.
"""


@dataclass(frozen=True)
class Entry:
    """One ``updates`` entry: an ecosystem and the directories that hold it."""

    ecosystem: str
    directories: tuple[str, ...]


def _files(repo_root: Path) -> list[Path]:
    """Files that git tracks or does not ignore, or all the files outside git.

    A new Dockerfile counts before its first commit.
    """
    result = subprocess.run(
        ["git", "-C", str(repo_root), "ls-files", "-co", "--exclude-standard", "-z"],
        capture_output=True, text=True,
    )
    if result.returncode == 0 and result.stdout:
        return [Path(name) for name in result.stdout.split("\0") if name]
    found: list[Path] = []
    for current, dirs, names in os.walk(repo_root):
        dirs[:] = [d for d in dirs if d not in _SKIP_DIRS and (d == ".github" or d[0] != ".")]
        found.extend((Path(current) / name).relative_to(repo_root) for name in names)
    return found


def _is_dockerfile(name: str) -> bool:
    return name == "Dockerfile" or name.startswith("Dockerfile.") or name.endswith(".Dockerfile")


def _directory(path: Path) -> str:
    parent = path.parent.as_posix()
    return "/" if parent == "." else f"/{parent}"


def _python(repo_root: Path, directory: str, names: set[str]) -> str | None:
    """The ecosystem whose handlers the squash can use in ``directory``."""
    order = ("uv", "pip") if "uv.lock" in names else ("pip", "uv")
    for ecosystem in order:
        if handlers_for(ecosystem, repo_root / directory.lstrip("/")):
            return ecosystem
    return None


def detect(repo_root: Path) -> list[Entry]:
    """Entries for each ecosystem that Dependabot can update in the repository."""
    by_dir: dict[str, set[str]] = {}
    for path in _files(repo_root):
        if _SKIP_DIRS.intersection(path.parts):
            continue
        by_dir.setdefault(_directory(path), set()).add(path.name)

    found: dict[str, list[str]] = {}
    for directory, names in sorted(by_dir.items()):
        if directory == "/.github/workflows" and any(n.endswith((".yml", ".yaml")) for n in names):
            found.setdefault("github-actions", []).append("/")
        if directory.startswith("/."):
            continue
        if "package.json" in names:
            found.setdefault("npm", []).append(directory)
        if "pyproject.toml" in names or any(
            n.startswith("requirements") and n.endswith(".txt") for n in names
        ):
            ecosystem = _python(repo_root, directory, names)
            if ecosystem:
                found.setdefault(ecosystem, []).append(directory)
        if any(_is_dockerfile(n) for n in names):
            found.setdefault("docker", []).append(directory)
        if any(_COMPOSE_RE.match(n) for n in names):
            found.setdefault("docker-compose", []).append(directory)
    return [Entry(eco, tuple(found[eco])) for eco in _ORDER if eco in found]


def default_branch(repo_root: Path) -> str:
    """Default branch of ``origin``; Dependabot reads its configuration there."""
    result = subprocess.run(
        ["git", "-C", str(repo_root), "symbolic-ref", "--short", "refs/remotes/origin/HEAD"],
        capture_output=True, text=True,
    )
    name = result.stdout.strip().removeprefix("origin/")
    return name or "main"


def target_branch(repo_root: Path) -> str | None:
    """``dev`` when the remote has it and it is not the default branch."""
    if default_branch(repo_root) == "dev":
        return None
    result = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--verify", "--quiet",
         "refs/remotes/origin/dev"],
        capture_output=True, text=True,
    )
    return "dev" if result.returncode == 0 else None


def _entry_lines(entry: Entry, branch: str | None) -> list[str]:
    lines = [f'  - package-ecosystem: "{entry.ecosystem}"']
    if len(entry.directories) == 1:
        lines.append(f'    directory: "{entry.directories[0]}"')
    else:
        lines.append("    directories:")
        lines += [f'      - "{d}"' for d in entry.directories]
    lines += ["    schedule:", '      interval: "daily"']
    if branch:
        lines.append(f'    target-branch: "{branch}"')
    lines += ["    cooldown:", "      default-days: 7"]
    if entry.ecosystem in _SEMVER_COOLDOWN:
        lines += [
            "      semver-major-days: 30",
            "      semver-minor-days: 7",
            "      semver-patch-days: 3",
        ]
    lines += ["    open-pull-requests-limit: 10", "    labels:", '      - "dependencies"']
    if entry.ecosystem != "github-actions":
        lines += [
            "    ignore:",
            '      - dependency-name: "*"',
            '        update-types: ["version-update:semver-major"]',
        ]
    return lines


def render(entries: list[Entry], branch: str | None = None) -> str:
    """The text of a ``dependabot.yml`` for ``entries``."""
    blocks = ["\n".join(_entry_lines(entry, branch)) for entry in entries]
    return _HEADER + "version: 2\nupdates:\n" + "\n\n".join(blocks) + "\n"


def propose(repo_root: Path, branch: str | None = None) -> str | None:
    """The proposed file for the repository, or None when it has nothing to update."""
    entries = detect(repo_root)
    if not entries:
        return None
    return render(entries, branch if branch is not None else target_branch(repo_root))


def next_steps(repo_root: Path) -> str:
    branch = default_branch(repo_root)
    return (
        "Next steps:\n"
        f"  1. Commit {CONFIG_PATH} and merge it into `{branch}`.\n"
        f"     Dependabot reads the file on `{branch}` only.\n"
        "  2. Wait for Dependabot to open its pull requests.\n"
        "  3. Run `dependabot-squash` again."
    )
