// Render a route of the portal with a fresh query client and an in-memory router, and
// answer its API calls from a table of canned responses.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { vi } from "vitest";

import { routes } from "../routes";
import type { Me } from "../api";

export const REQUESTER: Me = { id: 1, name: "Rita Requester", email: "rita@example.com", role: "requester" };
export const OWNER: Me = { id: 2, name: "Olive Owner", email: "olive@example.com", role: "owner" };

export type Responder = (url: URL, init: RequestInit | undefined) => Response | undefined;

export function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

/** Stub `fetch`: each call goes to the first responder that answers it, else 404. The
 * pipeline isn't paused unless a responder says so. */
export function stubApi(me: Me | null, ...responders: Responder[]) {
  const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(input instanceof Request ? input.url : input.toString(), "http://portal.test");
    if (url.pathname === "/api/me") {
      return Promise.resolve(me ? json(me) : json({ detail: "Not signed in" }, 401));
    }
    for (const respond of responders) {
      const response = respond(url, init);
      if (response) return Promise.resolve(response);
    }
    if (url.pathname === "/api/pipeline") return Promise.resolve(json({ paused: false }));
    return Promise.resolve(json({ detail: "Not found" }, 404));
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

export function renderRoute(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>,
  );
  return router;
}
