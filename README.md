# dependabot-squash

Consolidate every open Dependabot PR into a **single local commit**, then close the
superseded PRs. Instead of merging dependency bumps one PR (and one CI run) at a
time, you get one commit to review and merge.

It reads your repo's own `.github/dependabot.yml` to know which ecosystems and
directories to touch — no extra configuration.

## What it does

1. Parses `.github/dependabot.yml` to find the manifests to operate on.
2. Lists open Dependabot PRs (`gh`).
3. Reads each PR's `updated-dependencies:` trailer to learn the direct bumps.
4. Applies every bump to your working-tree manifests, preserving version specifiers.
5. Regenerates lockfiles.
6. Works out which PRs are now fully satisfied by the working tree.
7. Comments on and closes those PRs.
8. Writes a ready-to-use commit message to `.git/DEPENDABOT_SQUASH_MSG`.

Supported ecosystems: **npm**, **uv**, **Poetry**, and **pip** (`requirements*.txt`).

GitHub Actions and Docker image PRs (**github-actions**, **docker**,
**docker-compose**) are applied from the PR's own diff, because Dependabot pins
an action by commit SHA and an image by digest. Two PRs that change neighbouring
lines both apply. If the lines that a diff replaces changed, the tool changes
nothing and leaves that PR open. Major action bumps are applied as
Dependabot wrote them.

> **Tradeoff:** PRs are closed *before* your consolidation commit merges. If you
> abandon the consolidation, reopen them with `gh pr reopen <number>`.

## Requirements

- Python **3.11+**
- An authenticated [`gh`](https://cli.github.com/) CLI
- The package managers for your ecosystems on `PATH` (`npm`, `uv`, and/or
  `poetry`) — only needed for lockfile regeneration

## Install

```bash
uv tool install git+https://github.com/epfl-enac/dependabot-squash
```

This puts two equivalent commands on your `PATH`: `dependabot-squash` and the short
alias `dbsquash`.

## Usage

Run it from inside the target repo:

```bash
dependabot-squash            # interactive: review, confirm, close
dependabot-squash --dry-run  # show what would change, touch nothing
```

| Flag | Effect |
| --- | --- |
| `--dry-run` | Show what would change; make no edits, installs, or PR closures. |
| `--yes`, `-y` | Skip the confirmation prompt. |
| `--skip-install` | Skip lockfile regeneration (run it yourself afterward). |
| `--close-removed` | Also close PRs whose package is no longer in any manifest. |

The tool deletes the branch of each PR it closes. A PR that bumps only indirect
dependencies is closed when the lockfile already has the bump. The tool does not
apply such a bump itself. A uv git dependency is bumped by its `tag` in
`[tool.uv.sources]`.

After it finishes:

```bash
git add -u
git commit -F .git/DEPENDABOT_SQUASH_MSG
```

## Configuring Dependabot

`dependabot-squash` is driven entirely by your `.github/dependabot.yml`. If the
repo has none, `init` writes one from the files it finds:

```bash
dependabot-squash init --dry-run  # show the file, write nothing
dependabot-squash init            # show the file, ask, then write it
```

| Flag | Effect |
| --- | --- |
| `--dry-run` | Show the file; write nothing. |
| `--yes`, `-y` | Write the file without a question. |
| `--target-branch BRANCH` | Branch that gets the PRs. Default: `dev` if the remote has it, else the default branch. |

`init` adds one entry per ecosystem: `github-actions` for the workflows, `uv`,
`pip` and `npm` for each directory with a manifest, `docker` for each
`Dockerfile` and `docker-compose` for each Compose file. A bare
`dependabot-squash` in a repo without the file proposes the same file.

> **Note:** Dependabot reads the file on the default branch only. Merge the file
> there, wait for Dependabot to open its PRs, then run `dependabot-squash`.

This is an entry that `init` writes:

```yaml
version: 2
updates:
  - package-ecosystem: "uv" # "pip" for Poetry / requirements.txt
    directory: "/backend"
    schedule:
      interval: "daily"
    target-branch: "dev" # keep bump PRs off your release branch
    cooldown:
      default-days: 7
      semver-major-days: 30
      semver-minor-days: 7
      semver-patch-days: 3
    open-pull-requests-limit: 10 # absorb the burst after a cooldown window
    labels:
      - "dependencies"
    ignore:
      - dependency-name: "*"
        update-types: ["version-update:semver-major"]
```

The `cooldown` block is supply-chain defense-in-depth: newly published versions
are quarantined before Dependabot opens a PR, so most malicious releases
(compromised maintainer tokens, typosquats, worm republishes) get flagged or
yanked within days before they reach you. The tradeoff is that legitimate
releases lag a few days. Dependabot accepts the `semver-*-days` keys for package
managers only, so the `github-actions`, `docker` and `docker-compose` entries get
`default-days` alone.

The `ignore` block stops PRs for major versions. `init` leaves it out for
`github-actions`, because a workflow pinned at a major version gets no fix
without a major update.

## How specifiers are handled

Bumps preserve your existing specifier style — `^1.2.3` stays caret, `>=1.2.3`
stays a lower bound, `==1.2.3` stays pinned, a bare `1.2.3` stays bare. Only the
version number is rewritten.

## Out of scope

A reusable GitHub Action, other ecosystems, semver-major package upgrades,
and pip-tools (`requirements.in` → `requirements.txt`) compilation are not handled.

## Development

```bash
uv run --extra dev pytest      # run the test suite (no network; gh is mocked)
uv run --extra dev ruff check  # lint
```

## License

[MIT](LICENSE)
