# ADR-0009: Intake button, separate portal, and login via signed token

- **Status:** Accepted
- **Date:** 2026-11-06

## Context

- Requests are filed from a "Report a bug" button in the target app, with *Page or URL* filled in; tickets are tracked in the Cuttlefish portal (7.1).
- Identity reuses the target app's own login; Cuttlefish has no separate accounts (7.1). Previews require a signed-in session (7.6).
- Requesters need ticket pages with a live timeline, preview links and approve and reject; the owner needs the controls in 7.9.
- Cuttlefish works on the target app's code, not on the running app, so integration with the running app should be as small as possible.

## Decision

- **The intake button** is a small script the target app includes. It opens the portal's intake form with the current page and the signed-in user's identity attached.
- **The portal** is a separate single-page app: **React + TypeScript built with Vite**, using **TanStack Query** for data fetching and **Server-Sent Events** for live timeline updates. The API serves its built files.
- **Login:** the target app signs a short-lived token naming the user; the API checks the signature with a shared key and sets its own session cookie. The owner is identified by user ID in Cuttlefish's configuration.
- The portal, previews and the target app's staging build share **one parent domain**, so the session cookie covers preview addresses.
- **Fallback** for apps without login: magic-link email sign-in (7.1).

## Alternatives considered

- **Building the intake form and ticket pages into the target app.** No separate site, but every target app would need Cuttlefish's UI added to its own code.
- **An embedded widget only, with no portal.** Fine for filing reports, too cramped for timelines, previews and owner controls.
- **Next.js for the portal.** A second server layer alongside FastAPI with nothing for it to do; the target app already uses Next.js.
- **Separate Cuttlefish accounts.** Ruled out by the spec (7.1).

## Consequences

- Integrating a target app means adding one script tag, a token-signing endpoint and the GitHub App installation.
- The exact token format depends on the target app's Auth.js setup and is settled when the stand-in's login is built.
- Cookies across subdomains must be configured carefully (scope, `Secure`, `SameSite`).
