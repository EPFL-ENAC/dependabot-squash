"""Command-line entry point: orchestrates the consolidation flow."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from . import actions, locked, lockfiles, scaffold
from . import dependabot_pr as gh
from .dependabot_pr import Dep, PullRequest
from .discovery import Target, load_targets
from .manifests import ManifestHandler, Satisfaction

_CLOSE_COMMENT = (
    "Superseded by local consolidation of dependabot updates; the bump in this PR "
    "is already present in the working tree. Closing."
)


def _parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="dependabot-squash",
        description="Consolidate open Dependabot PRs into a single local commit.",
        epilog="Run `dependabot-squash init` to write a first .github/dependabot.yml.",
    )
    p.add_argument("--dry-run", action="store_true",
                   help="Show what would change; make no edits, installs, or PR closures.")
    p.add_argument("--yes", "-y", action="store_true",
                   help="Skip the confirmation prompt.")
    p.add_argument("--skip-install", action="store_true",
                   help="Skip lockfile regeneration.")
    p.add_argument("--close-removed", action="store_true",
                   help="Also close PRs whose package is no longer in any manifest.")
    return p.parse_args(argv)


def _repo_root() -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True
    )
    if result.returncode != 0:
        sys.exit("Not inside a git repository.")
    return Path(result.stdout.strip())


def _gather_pr_deps(prs: list[PullRequest]) -> dict[int, list[Dep]]:
    return {
        pr.number: gh.parse_updated_dependencies(gh.commit_body(f"origin/{pr.head_ref}"))
        for pr in prs
    }


def _apply_updates(
    pr_deps: dict[int, list[Dep]],
    handlers: list[tuple[Target, ManifestHandler]],
    dry_run: bool,
) -> tuple[int, int, list[Target]]:
    updated = skipped = 0
    touched: list[Target] = []
    seen: set[tuple[str, str]] = set()
    for deps in pr_deps.values():
        for dep in deps:
            # An indirect dep is in no manifest; _classify reads it from the lockfile.
            if not dep.direct or (dep.name, dep.version) in seen:
                continue
            seen.add((dep.name, dep.version))
            if dry_run:
                print(f"  [dry-run] would update: {dep.name} -> {dep.version}")
                continue
            hit = False
            for target, handler in handlers:
                if handler.update_dep(dep.name, dep.version):
                    print(f"    ✓ {handler.path}: {dep.name} -> {dep.version}")
                    hit = True
                    if target not in touched:
                        touched.append(target)
            if hit:
                updated += 1
            else:
                print(f"    ↷ {dep.name} {dep.version}: not in any manifest (likely transitive)")
                skipped += 1
    return updated, skipped, touched


def _apply_actions(
    prs: list[PullRequest], diffs: dict[int, str], repo_root: Path, dry_run: bool
) -> int:
    applied = 0
    for pr in prs:
        diff = diffs[pr.number]
        if dry_run:
            print(f"  [dry-run] would apply diff of #{pr.number}")
            continue
        # A rerun finds earlier diffs already applied; applying again would fail.
        if actions.is_applied(diff, repo_root):
            continue
        if actions.apply(diff, repo_root):
            print(f"    ✓ #{pr.number}: {pr.title}")
            applied += 1
        else:
            print(f"    ✗ #{pr.number}: diff does not apply to the working tree")
    return applied


def _classify_actions(
    prs: list[PullRequest], diffs: dict[int, str], repo_root: Path
) -> tuple[list[tuple[int, str]], list[str]]:
    closable: list[tuple[int, str]] = []
    hold: list[str] = []
    for pr in prs:
        if actions.is_applied(diffs[pr.number], repo_root):
            closable.append((pr.number, pr.title))
        else:
            hold.append(f"#{pr.number} — diff does not apply; comment `@dependabot rebase`")
    return closable, hold


def _best_state(dep: Dep, handlers: list[tuple[Target, ManifestHandler]]) -> Satisfaction:
    found = False
    for _, handler in handlers:
        state = handler.satisfies(dep.name, dep.version)
        if state is Satisfaction.SATISFIED:
            return Satisfaction.SATISFIED
        if state is Satisfaction.BELOW:
            found = True
    return Satisfaction.BELOW if found else Satisfaction.NOT_DECLARED


def _missing(
    dep: Dep,
    pr: PullRequest,
    handlers: list[tuple[Target, ManifestHandler]],
    repo_root: Path,
    close_removed: bool,
) -> str | None:
    """What the working tree still lacks for ``dep``, or None when it has the bump."""
    if not dep.direct:
        if locked.holds(dep, pr.head_ref, repo_root):
            return None
        return f"{dep.name}@{dep.version} (indirect, not in the lockfile)"
    state = _best_state(dep, handlers)
    if state is Satisfaction.BELOW:
        return f"{dep.name}@{dep.version}"
    if state is Satisfaction.NOT_DECLARED and not close_removed:
        return f"{dep.name} (removed)"
    return None


def _classify(
    prs: list[PullRequest],
    pr_deps: dict[int, list[Dep]],
    handlers: list[tuple[Target, ManifestHandler]],
    repo_root: Path,
    close_removed: bool,
) -> tuple[list[tuple[int, str]], list[str]]:
    closable: list[tuple[int, str]] = []
    hold: list[str] = []
    for pr in prs:
        deps = pr_deps.get(pr.number, [])
        if not deps:
            hold.append(f"#{pr.number} — no parsable dependency block")
            continue
        lacks = [_missing(dep, pr, handlers, repo_root, close_removed) for dep in deps]
        missing = [line for line in lacks if line]
        if missing:
            hold.append(f"#{pr.number} — still needs: {', '.join(missing)}")
        else:
            closable.append((pr.number, pr.title))
    return closable, hold


def _report(closable: list[tuple[int, str]], hold: list[str]) -> None:
    print(f"\nWill close: {len(closable)}")
    for num, title in closable:
        print(f"  #{num} — {title}")
    print(f"\nLeft open: {len(hold)}")
    for line in hold:
        print(f"  {line}")


def _confirm(count: int) -> bool:
    answer = input(f"\nClose {count} PR(s) and write commit message? [y/N] ")
    return answer.strip().lower() in {"y", "yes"}


def _close_and_write_msg(closable: list[tuple[int, str]], repo_root: Path) -> None:
    for num, _ in closable:
        gh.comment(num, _CLOSE_COMMENT)
        gh.close(num)
        print(f"  ✓ closed #{num}")
    git_dir = subprocess.run(
        ["git", "rev-parse", "--git-dir"], capture_output=True, text=True
    ).stdout.strip()
    msg_file = Path(git_dir) / "DEPENDABOT_SQUASH_MSG"
    lines = [
        "chore(deps): consolidate dependency updates",
        "",
        f"Superseded {len(closable)} dependabot PR(s):",
        "",
        *[f"- #{num} {title}" for num, title in closable],
    ]
    msg_file.write_text("\n".join(lines) + "\n")
    print(f"\nCommit message draft: {msg_file}")
    # -u and not -A: untracked files in the tree are not part of the bumps.
    print(f"\nNext steps:\n  git add -u\n  git commit -F {msg_file}")


def _parse_init_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        prog="dependabot-squash init",
        description="Write a first .github/dependabot.yml from the files of the repository.",
    )
    p.add_argument("--dry-run", action="store_true",
                   help="Show the file; write nothing.")
    p.add_argument("--yes", "-y", action="store_true",
                   help="Write the file without a question.")
    p.add_argument("--target-branch", metavar="BRANCH",
                   help="Branch that gets the pull requests. Default: dev if the remote "
                        "has it, else the default branch.")
    return p.parse_args(argv)


def _init(repo_root: Path, *, dry_run: bool, yes: bool, branch: str | None = None) -> int:
    """Propose a dependabot.yml, write it on a yes, and say what to do next."""
    text = scaffold.propose(repo_root, branch)
    if text is None:
        print("Found nothing that Dependabot can update in this repository.")
        return 1
    path = repo_root / scaffold.CONFIG_PATH
    print(f"Proposed {scaffold.CONFIG_PATH}:\n")
    print(text)
    if dry_run:
        print("Dry run: wrote nothing.")
        return 0
    if not yes:
        if not sys.stdin.isatty():
            print("Run `dependabot-squash init --yes` to write it.")
            return 1
        if input(f"Write {scaffold.CONFIG_PATH}? [y/N] ").strip().lower() not in {"y", "yes"}:
            print("Wrote nothing.")
            return 1
    path.parent.mkdir(exist_ok=True)
    path.write_text(text)
    print(f"✓ wrote {path}\n")
    print(scaffold.next_steps(repo_root))
    return 0


def _main_init(argv: list[str]) -> int:
    args = _parse_init_args(argv)
    repo_root = _repo_root()
    for name in ("dependabot.yml", "dependabot.yaml"):
        if (repo_root / ".github" / name).is_file():
            print(f".github/{name} exists already. Nothing to do.")
            return 0
    return _init(repo_root, dry_run=args.dry_run, yes=args.yes, branch=args.target_branch)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["init"]:
        return _main_init(argv[1:])
    args = _parse_args(argv)

    if not shutil.which("gh"):
        sys.exit("gh CLI is required.")
    repo_root = _repo_root()
    try:
        targets = load_targets(repo_root)
    except FileNotFoundError as exc:
        # Without the file Dependabot opened no pull request: there is nothing to squash yet.
        print(f"{exc}\n")
        return _init(repo_root, dry_run=args.dry_run, yes=False)

    print("Refreshing remote refs...")
    subprocess.run(["git", "fetch", "--all", "--prune"], capture_output=True)

    prs = gh.list_open_prs()
    if not prs:
        print("No open dependabot PRs. Nothing to consolidate.")
        return 0

    action_prs = [pr for pr in prs if actions.is_diff_pr(pr)]
    dep_prs = [pr for pr in prs if not actions.is_diff_pr(pr)]
    pr_deps = _gather_pr_deps(dep_prs)
    action_diffs = {pr.number: actions.pr_diff(pr) for pr in action_prs}
    handlers = [(t, h) for t in targets for h in t.handlers]

    print("\n=== Consolidating dependabot updates ===")
    updated, skipped, touched = _apply_updates(pr_deps, handlers, args.dry_run)
    applied = _apply_actions(action_prs, action_diffs, repo_root, args.dry_run)
    print(f"\nManifest changes: {updated} updated, {skipped} skipped, "
          f"{applied} PR diff(s) applied")

    if args.dry_run:
        print("\n=== DRY RUN — exiting before installs and PR closures ===")
        return 0

    if not args.skip_install and updated:
        print("\n=== Regenerating lockfiles ===")
        warnings = [w for target in touched for w in lockfiles.regenerate_for(target, repo_root)]
        for warning in warnings:
            print(f"  ⚠ {warning}")
        if warnings:
            print("\nLockfile regeneration failed. Manifest edits are in your working tree;")
            print("fix the lockfile(s) by hand, then rerun with --skip-install to close the PRs.")
            return 1

    closable, hold = _classify(dep_prs, pr_deps, handlers, repo_root, args.close_removed)
    action_closable, action_hold = _classify_actions(action_prs, action_diffs, repo_root)
    closable += action_closable
    hold += action_hold
    _report(closable, hold)

    if not closable:
        print("\nNo PRs to close. Manifest edits remain in your working tree.")
        return 0
    if not args.yes and not _confirm(len(closable)):
        print("Aborted. No PRs were closed.")
        return 0

    _close_and_write_msg(closable, repo_root)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
