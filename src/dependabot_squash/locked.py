"""Versions a lockfile holds, to decide the PRs that bump indirect dependencies.

An indirect dependency is in no manifest, so only the lockfile can show that the
working tree already has the bump.
"""

from __future__ import annotations

import json
import re
import subprocess
import tomllib
from pathlib import Path

from .dependabot_pr import Dep
from .manifests.base import version_tuple

_LOCK_NAMES = {"package-lock.json", "uv.lock", "poetry.lock"}


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def versions(lock_name: str, text: str, pkg: str) -> list[str]:
    """Every version of ``pkg`` in one lockfile (npm can nest several copies)."""
    if lock_name == "package-lock.json":
        packages = json.loads(text).get("packages", {})
        return [
            entry["version"]
            for key, entry in packages.items()
            if key == f"node_modules/{pkg}" or key.endswith(f"/node_modules/{pkg}")
        ]
    packages = tomllib.loads(text).get("package", [])
    return [p["version"] for p in packages if _norm(p["name"]) == _norm(pkg)]


def covers(have: list[str], wanted: list[str], target: str) -> bool:
    """True when ``have`` reaches ``target`` and holds no older copy than the PR does."""
    if not have:
        return False
    have_t = [version_tuple(v) for v in have]
    oldest_wanted = min(version_tuple(v) for v in wanted)
    return max(have_t) >= version_tuple(target) and min(have_t) >= oldest_wanted


def _pr_lockfiles(ref: str) -> list[str]:
    out = subprocess.run(
        ["git", "diff", "--name-only", f"HEAD...{ref}"],
        check=True, capture_output=True, text=True,
    ).stdout
    return [path for path in out.splitlines() if Path(path).name in _LOCK_NAMES]


def _pr_text(ref: str, path: str) -> str:
    return subprocess.run(
        ["git", "show", f"{ref}:{path}"], check=True, capture_output=True, text=True
    ).stdout


def holds(dep: Dep, head_ref: str, repo_root: Path) -> bool:
    """True when each lockfile the PR bumps ``dep`` in already has the bump."""
    ref = f"origin/{head_ref}"
    found = False
    for path in _pr_lockfiles(ref):
        name = Path(path).name
        wanted = versions(name, _pr_text(ref, path), dep.name)
        if not wanted:
            continue
        found = True
        tree_file = repo_root / path
        have = versions(name, tree_file.read_text(), dep.name) if tree_file.is_file() else []
        if not covers(have, wanted, dep.version):
            return False
    return found
