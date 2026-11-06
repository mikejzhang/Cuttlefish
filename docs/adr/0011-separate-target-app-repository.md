# ADR-0011: The target app in its own repository, pinned for evaluation

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

- Cuttlefish changes the target app by opening pull requests against its repository, and tracks whether they are merged (7.7). The target app has its own CI (13.1).
- The agent never edits Cuttlefish itself (7.4).
- The evaluation's planted bugs, referee tests and hidden regression tests are written against a specific version of the target app (section 10). If the app changes, a planted-bug patch may no longer apply, or a referee test may check something that no longer exists.
- The target app will change often: approved fixes are merged into it, and the real target app's features are built over time (13.1, 13.2).
- The two repositories should be visibly connected.

The agent only sees what is placed in its sandbox, which is the target app's working copy ([ADR-0006](0006-docker-sandboxes-and-previews.md)). Hiding the evaluation material therefore doesn't depend on which repository it lives in; it depends on never putting it in a sandbox the agent works in.

## Decision

- **The target app lives in its own GitHub repository**, starting with the stand-in app (13.5). Cuttlefish opens pull requests there, and its CI runs there.
- **Hidden evaluation material stays in the Cuttlefish repository** under `eval/`. It is copied only into a fresh sandbox used for scoring, after the agent's run has ended.
- **The evaluation pins the target app version with a pin file**, `eval/target-app.lock`, holding the repository URL and an exact commit ID. The evaluation harness clones that commit for every run. Moving the evaluation to a newer version is a one-line, reviewed change.
- **The repositories link to each other** in their READMEs. They may later be grouped under a GitHub organization.

## Alternatives considered

- **The target app as a folder in the Cuttlefish repository.** Simpler to start, but Cuttlefish's pull requests and the target app's CI would land in Cuttlefish's own repository, every merged fix would become part of Cuttlefish's history, and the GitHub App would need write access to Cuttlefish itself. It would also hide the real integration with an independent app, which is the product's premise.
- **A git submodule.** Pins the version and shows as a clickable link on GitHub, but adds friction: special clone flags, a detached HEAD inside the submodule, and several steps to update. Nothing needs the target app inside the Cuttlefish folder, and the evaluation harness already clones it in code, so the pin file gives the same reproducibility more simply.

## Consequences

- Every evaluation run is reproducible: the pin file's history records which target app version each run used.
- When the target app changes in a way that breaks planted-bug patches or referee tests, those must be updated in the same change that moves the pin.
- The stand-in and the real target app can each have their own pin when the real one arrives.
- Setting up a target app includes creating its repository, its CI, its Cuttlefish configuration file and installing the GitHub App ([ADR-0010](0010-github-app.md)).
