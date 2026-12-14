"""GitHub Actions and Docker image bumps, applied from the PR's own diff.

Dependabot pins an action by commit SHA and an image by digest. The trailer
gives only a version, so the new pin cannot be rebuilt from it: the PR diff
already holds it.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from .dependabot_pr import PullRequest

# Matches any branch-name separator Dependabot is configured with. "docker" also
# covers docker_compose, whose bumps are image tags too.
_DIFF_ECOSYSTEM = re.compile(r"^dependabot[/_-](github_actions|docker)[/_-]")


def is_diff_pr(pr: PullRequest) -> bool:
    """True for a PR whose bump is in no package manifest, so its diff is applied."""
    return bool(_DIFF_ECOSYSTEM.match(pr.head_ref))


def pr_diff(pr: PullRequest) -> str:
    """Changes the PR adds, from its merge base (the tip may be a base merge)."""
    ref = f"origin/{pr.head_ref}"
    return subprocess.run(
        ["git", "diff", f"HEAD...{ref}"], check=True, capture_output=True, text=True
    ).stdout


def _git_apply(diff: str, repo_root: Path, *flags: str) -> bool:
    # -C0: git tries the full context first, then less. Two PRs that bump
    # neighbouring lines each hold the other's old line as context. The removed
    # lines must still match, so a real conflict still fails.
    proc = subprocess.run(
        ["git", "apply", "-C0", *flags], input=diff, cwd=repo_root, capture_output=True, text=True
    )
    return proc.returncode == 0


def apply(diff: str, repo_root: Path) -> bool:
    """Apply the diff; on a conflict git changes nothing and this returns False."""
    return _git_apply(diff, repo_root)


def is_applied(diff: str, repo_root: Path) -> bool:
    """True when the working tree already holds the diff (it reverses cleanly)."""
    return _git_apply(diff, repo_root, "--reverse", "--check")
