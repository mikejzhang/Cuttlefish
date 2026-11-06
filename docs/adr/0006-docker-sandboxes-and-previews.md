# ADR-0006: Docker sandboxes and previews, Traefik, and network isolation

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

- Each ticket's work happens in its own isolated environment; a failed or misbehaving attempt can't affect other tickets or the real app (7.4).
- The sandbox where app code and tests run has **no outbound network access**; the agent process can reach the model provider's API and **nothing else** (section 9).
- Request text is data; injected instructions must never cause a forbidden action (section 9). The defence has to hold even if the model is fooled.
- Each verified change gets a running preview at a unique link, behind the app's login, with at most 3 at once and a 72-hour expiry (7.6).
- v1 runs on one machine (section 11).

## Decision

- **Docker** for both sandboxes (one per ticket) and previews (one per verified ticket), managed by the worker through the Docker API. **Docker Compose** runs the whole system.
- **Sandboxes and previews run on Docker networks with no outbound access** and hold no secrets.
- **Protected paths** (existing tests, CI, configuration, the frozen acceptance test) are mounted **read-only** in the sandbox, in addition to the tool-level path rules and the diff check in verify.
- **The worker reaches the internet only through an egress proxy** that allows the Claude API and nothing else.
- **GitHub access is in the API, not the worker.** The API maintains a local mirror of the target app's repository; the worker uses only the mirror.
- **Traefik** is the reverse proxy. It routes `preview-<id>.<domain>` to each preview container using Docker labels, provides HTTPS, and checks the portal session through *forward auth* before letting anyone reach a preview.

## Alternatives considered

- **Running tests directly on the host, in separate directories.** No isolation: agent-written code could reach the network, other tickets or the host.
- **Virtual machines or microVMs (Firecracker, gVisor).** Stronger isolation than containers, but much more setup. Docker with no network, no secrets and read-only mounts meets the spec's threats for v1; stronger isolation can come with the Scale phase.
- **Kubernetes.** Suited to many machines and parallel work (roadmap: Scale), not to one machine and one ticket at a time.
- **Nginx as the reverse proxy.** Mature, but each new preview would need its configuration rewritten and reloaded. Traefik discovers containers from their labels.
- **Allowing GitHub through the egress proxy for the worker.** Simpler, but breaks the spec's rule that the agent process reaches only the model provider.

## Consequences

- The worker needs access to the Docker socket, which is effectively control of the host. Only the worker gets it, and the model never runs commands on the host: every tool runs inside a sandbox.
- Re-verify after approval needs the API to refresh the mirror before the ticket is queued.
- Previews need a wildcard DNS record and a shared parent domain with the portal (for the session cookie).
- Sandbox and preview start-up time adds to every attempt and preview, so the target app's image should start quickly.
