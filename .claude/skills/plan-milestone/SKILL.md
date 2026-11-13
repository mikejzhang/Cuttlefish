---
name: plan-milestone
description: Plan a Cuttlefish milestone - split it into parallel work packages, update docs/PLAN.md through a pull request, then create its GitHub milestone and issues. Run by the owner before each milestone starts.
argument-hint: <milestone number>
disable-model-invocation: true
---

# Plan milestone $ARGUMENTS

You are planning milestone $ARGUMENTS of Cuttlefish. You produce a reviewed plan, not code. Read `docs/PLAN.md` ("How work is organised") first; it defines milestones, work packages and tasks.

## 1. Start from the latest main

- `git fetch`, then create a branch `docs/plan-m$ARGUMENTS` from `origin/main`. If this folder has uncommitted changes or another session's branch checked out, stop and ask the owner where to work.
- Check the previous milestone is finished: its GitHub milestone has no open issues, or the owner says what is left. If not, say so and ask whether to continue.

## 2. Learn what exists

- Read the milestone's outline in `docs/PLAN.md`, and the SPEC, ARCHITECTURE and ADR sections it touches.
- Read the code merged so far, especially the interfaces the new work will build on. Plan from the code as it is, not as earlier docs expected it to be.
- Read the previous milestone's closed issues and pull requests for anything learned or left over.
- Note anything that no longer matches the plan or the spec. Don't fix it silently; raise it in step 4.

## 3. Draft the plan

Split the milestone into work packages, each one session's work (hours, not minutes). For each package write, following `.github/ISSUE_TEMPLATE/work-package.md`:
- Goal, Read first, Owns, Must not touch, Interfaces, Tasks with ⇒ pull request checkpoints, Done when, Out of scope.

Check the split before showing it:
- [ ] Packages run in parallel: none depends on another package's unfinished work, only on earlier milestones.
- [ ] Every path is owned by exactly one package. Shared files are only those PLAN.md allows (`pyproject.toml`, `uv.lock`, CLAUDE.md Commands).
- [ ] Every interface between packages is written down with exact names and behaviour, and says which package provides it.
- [ ] Packages can run side by side on one computer: no fixed ports, database names or container names that two worktrees would both use.
- [ ] Stand-in work, if any, is its own package with its issue in `mikejzhang/cuttlefish-standin`.
- [ ] Together the packages meet the milestone's "Ends with".

## 4. Review with the owner

Show the owner, before changing any file:
- the work packages, with their Owns lists and interfaces
- anything from step 2 that doesn't match the plan or spec, with a recommendation
- any new tool or dependency (needs an ADR; see CLAUDE.md)

Wait for approval. Change the plan until the owner approves it.

## 5. Update the docs through a pull request

On the `docs/plan-m$ARGUMENTS` branch:
- In `docs/PLAN.md`: shrink the finished milestone to a short summary with anything learned; move "Current milestone" to milestone $ARGUMENTS and write it in full (goal, done when, work packages, tasks); update the date and the Status column.
- Update CLAUDE.md or other docs only where the plan requires it.
- Commit, push, and open a pull request titled `Docs: plan milestone $ARGUMENTS`. Tell the owner it is ready and wait for it to be merged.

## 6. Create the milestone and issues

Only after the pull request has merged:
- Create the GitHub milestone `M$ARGUMENTS: <name>` in `mikejzhang/Cuttlefish` (and one in the stand-in repository if it has a package).
- Create one issue per work package from the approved text, with the `work package` label and the milestone. Link to `docs/PLAN.md` on `main`.
- Give the owner the issue links and, for each, the command to start its session:
  ```bash
  git -C ~/Projects/Cuttlefish worktree add ../Cuttlefish-<package> -b feat/m$ARGUMENTS-<package> origin/main
  cd ~/Projects/Cuttlefish-<package> && claude
  > Work on issue #N. Read it and the docs it lists, show me your plan, then wait.
  ```
