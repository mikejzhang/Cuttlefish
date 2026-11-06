# ADR-0010: A GitHub App for repository access and pull requests

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

Cuttlefish needs to:
- read the target app's repository and fetch its latest code, including before re-verify (7.7),
- push a branch for each approved fix and open a pull request with the summary, test, links, cost and large-change warning (7.7),
- learn when the owner merges or closes that pull request, to move the ticket to *Merged* or *Not merged* (7.7).

## Decision

- Cuttlefish acts on GitHub as a **GitHub App** installed on the target app's repository, with only the permissions it needs: read and write repository contents, read and write pull requests.
- The **API** holds the app's private key and does all GitHub work, through a local mirror of the repository shared with the worker ([ADR-0006](0006-docker-sandboxes-and-previews.md)).
- Merged and closed events arrive by **webhook** at the API, verified with the webhook secret. A periodic check of open pull requests catches any missed event.

## Alternatives considered

- **A personal access token.** Quick to set up, but acts as the owner's own account, with broader permissions and no separate identity on pull requests.
- **Polling only, no webhooks.** Simpler, since no public endpoint is needed, but slower to notice merges. The API is public anyway, so webhooks cost little; polling remains as a backup.

## Consequences

- Pull requests appear under Cuttlefish's own bot identity, clearly separate from the owner's work.
- Setting up a target app includes installing the GitHub App.
- The webhook endpoint must verify signatures and handle repeated deliveries safely.
