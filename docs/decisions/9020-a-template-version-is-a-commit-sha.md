---
title: "ADR-9020: A template version is a commit SHA"
description: A template version is a commit SHA, not a release tag or a branch name
date: 2026-08-29
audience:
  - contributors
tags:
  - adr
  - template
---

# ADR-9020: A template version is a commit SHA

## Status
Accepted

## Decision
**A template version is a commit SHA.** Not a release tag, and not a branch name.

Both halves of the update path resolve to one:

| mechanism | accepts | resolves to |
| :--- | :--- | :--- |
| `bootstrap.py --sync` | `PYPROJECT_TEMPLATE_REF` — tag, branch or SHA; defaults to `main` | a commit SHA, fetched once for every file |
| `manage.py check --template-version` | a tag, a branch or a SHA; defaults to `main` | a commit SHA, one archive URL |

Consequences of that single definition:

1. **`main` is the default, stated rather than fallen into.** The template publishes no releases, so
   `releases/latest` 404s. The drift checker used to reach `main` only by *failing* that lookup
   first; now it names `main` as the default and says so.
2. **`get_latest_release()` is removed.** With releases out of the model it is a dead path that
   invites reintroducing the assumption.
3. **One archive URL shape**: `/archive/{sha}.zip`, for every ref kind.
4. **Resolution failure warns and continues in `bootstrap.py`** against the unresolved ref.
   Refusing to bootstrap because `api.github.com` is unreachable trades a small consistency gain
   for a hard outage. **The drift check fails closed instead** (amended by #1026): an extract of a
   moving ref cannot be recorded as a sync point, and continuing used to replace the reviewed extract
   `sync` needs, so `sync` then failed with no hint of why. `manage.py check` stops with the cause and
   the `GITHUB_TOKEN` remedy, and falls back to `gh auth token` when `GITHUB_TOKEN` is unset.
5. **The flag keeps its name.** `--template-version` was exposed hours before this decision (#779);
   renaming it to `--template-ref` twice in a day is churn for a cosmetic gain, and "version" is
   what a consumer calls the thing regardless of its form.

### What the commit does not pin

The decision stands: the version is a commit SHA. But a commit identifies the template's *code*, not
the live state of the template repository, and repository provisioning reads both.

| comes from | what |
| :--- | :--- |
| **The code in the commit** | `MAIN_RULESET` (the branch rules, #1403); `MANAGED_REPOSITORY_SETTINGS`, the list of setting names (#1408), and so which settings are copied at all; the Actions event policy (`doit repo_actions_policy`); disabling CodeQL default setup; enabling Pages; and `.github/labels.yml`, which `manage.py repo` reconciles through `update_all_repo_settings` and `doit repo_labels_sync` |
| **The live template repository** (`endavis/pyproject-template` as it is when the command runs, not at the commit) | the *values* of the managed settings (`GET repos/<template>`); `allow_forking` for organization owners; the `security_and_analysis` settings (secret scanning, push protection, Dependabot security updates); and the labels the setup wizard creates through `replicate_labels` (create-only), which `manage.py repo` also uses as its fallback when `uv` or `.github/labels.yml` is missing |

So a template commit does not fully identify those values: two runs from the same commit can
apply different setting values if the live template changed between them.

## Rationale
Releases were assumed by half the machinery and have never existed. `git tag` shows one entry,
`v0.0.0`, from the initial commit; `gh release list` is empty. So every drift check any downstream
project has ever run compared against `main` — whatever was merged most recently, including
half-finished sequences.

The two mechanisms also disagreed. `ai-sync-checklist.md` runs `bootstrap --sync` as Phase 1 and the
drift check as Phase 2; the first pinned a SHA and the second fetched the moving `main`, so **the
tooling a project synced and the template it then diffed against could be different commits.** Any
merge in the window landed in the gap, and fifteen PRs merged on the day this was found.

**Why SHA rather than cutting releases.** Both were viable:

- *Cut releases* would give consumers stable checkpoints and make staged upgrades possible
  ("adopt v2.2.0, then v2.3.0"). It costs an ongoing cadence and a judgement each time about what
  "ready" means for a template nobody installs as a package.
- *SHA-based* costs nothing ongoing, matches what `bootstrap.py` already does after #694/#740, and
  what the project already records: `TemplateState.commit` has stored a template commit SHA all
  along. The identity was already half-adopted; this finishes it.

The deciding factor is that `TemplateState.commit` exists. The repo had already chosen commits as
the thing it remembers about the template; only the drift checker's *fetch* disagreed.

Releases are not foreclosed. A tag is a ref, so `--template-version v2.2.0` keeps working if this
project starts cutting them — the difference is that nothing *depends* on their existence.

## Consequences
- **Staged upgrades remain unavailable** until releases exist. A project long behind still gets one
  large diff. This is the real cost of the decision and it is accepted: nothing in the template
  offered staged upgrades before either, because there were no tags to stage between.
- **Every drift check pins its own run.** Two runs against the same ref minutes apart can still
  resolve to different commits if `main` moves; each run is internally consistent, which is what
  `bootstrap.py` guarantees and no more.
- **Phase 1 and Phase 2 still resolve independently**, so the window is narrowed rather than closed.
  Closing it means Phase 1 handing Phase 2 its SHA — worth doing, deliberately not done here to keep
  this change to the decision it records.
- **`get_latest_release` disappears from the public surface** of `tools/pyproject_template`. It was
  exported from `__init__.py`; a downstream that imported it directly breaks. Judged acceptable —
  it returns `None` for this template in every case.
- **A commit does not pin the live-read parts.** Setting values, `allow_forking`, the security
  settings and the setup wizard's labels come from the live template repository when the command
  runs (see "What the commit does not pin"). Pinning them would mean recording them in code, which
  this decision does not do.
- A downstream can now answer "which template version am I on" with the SHA `bootstrap.py` prints
  and pass that same SHA to `manage.py check`. One identifier across the whole path.

## Related Issues
- Issue #1488: the recorded commit is also the base of the three-way comparison in `check --three-way`
- Issue #1467: records which provisioning inputs the commit fixes and which are read live
- Issue #1403: the branch rules moved into code (`MAIN_RULESET`), so the commit fixes them
- Issue #1408: the managed settings list is code, while the values stay live
- Issue #1026: a rate-limited drift check continued against the moving `main`, replaced the
  reviewed extract, and `sync` then failed without saying why. Consequence 4 now applies to
  `bootstrap.py` only; the drift check fails closed
- Issue #805: the archive root is named for the resolved commit, which this decision made true and
  `manage.py` was never updated for — it kept looking for a fixed `pyproject-template-main`, which
  silently killed the check -> sync handoff. The fix reads the reviewed commit off the archive root's
  own name, so the identity this ADR defines is now the one recorded as the sync point.
- Issue #781: the template has never cut a release, and half the update path assumed it had
- Issue #779: `--template-version` was documented in three places and reachable from none — the flag
  this decision gives a coherent meaning
- Issue #694 / PR #740: `bootstrap.py` ref pinning, the half of the model that was already right
- Issue #770: documented that pinning, and told users to record the SHA

## Related Documentation
- [Keeping Up to Date](../template/updates.md) — the consumer-facing description of what a run pins
- [Template Manager](../template/manage.md) — the troubleshooting entries for an unpinned check
- [AI Sync Checklist](../template/ai-sync-checklist.md) — the two phases this decision aligns
- [GitHub Repository Settings](../development/github-repository-settings.md) — what repository provisioning applies, and where each part comes from
- [Template Tooling](../template/tools-reference.md) — `manage.py check` and its flags
- [ADR-9018](9018-agentsmd-carries-only-shared-always-on-instructions.md) — the precedent for
  recording an allocation rule rather than re-deciding it per issue
