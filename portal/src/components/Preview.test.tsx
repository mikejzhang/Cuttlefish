import { act, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Preview, TicketDetail, TimelineEntry } from "../api";
import { FakeEventSource } from "../test/eventSource";
import { json, OWNER, renderRoute, REQUESTER, stubApi, type Responder } from "../test/render";

const STARTING_EVENT: TimelineEntry = {
  id: 7,
  kind: "preview_starting",
  message: "Starting a preview of the fix.",
  visibility: "requester",
  created_at: "2027-01-01T10:58:00Z",
  data: null,
};

const TICKET: TicketDetail = {
  id: 4,
  request_type: "bug",
  state: "preview_ready",
  queued_for: null,
  state_label: "Preview ready",
  triage_reason: null,
  duplicate_of_id: null,
  created_at: "2027-01-01T10:00:00Z",
  updated_at: "2027-01-01T11:00:00Z",
  mine: true,
  fields: [{ name: "title", label: "Title", value: "Due date lost" }],
  timeline: [STARTING_EVENT],
  actions: [],
  requester: null,
  cost: null,
  screenshot_ids: null,
  stages: [],
  acceptance_test: null,
  needs_owner_evidence: null,
  system_fault: null,
};

const NONE: Preview = {
  state: "none",
  open_url: null,
  address: null,
  started_at: null,
  ready_at: null,
  expires_at: null,
  stopped_at: null,
  stop_reason: null,
  can_recreate: false,
  error: null,
};

const RUNNING: Preview = {
  ...NONE,
  state: "running",
  open_url: "/api/tickets/4/preview/open",
  address: "http://preview-4.cuttlefish.localhost:8080",
  started_at: "2027-01-01T10:58:00Z",
  ready_at: "2027-01-01T11:00:00Z",
  expires_at: "2027-01-04T11:00:00Z",
};

const STOPPED: Preview = {
  ...RUNNING,
  state: "stopped",
  open_url: null,
  stopped_at: "2027-01-04T11:00:00Z",
  stop_reason: "The preview expired. It can be started again from this page.",
  can_recreate: true,
};

/** The ticket and its preview; `previews` answers each GET in turn (the last one
 * repeats), and the body of each POST to the preview goes in `posted`. */
function api(ticket: TicketDetail, previews: Preview[], posted: string[] = []): Responder {
  let served = 0;
  return (url, init) => {
    if (url.pathname === `/api/tickets/${ticket.id}`) return json(ticket);
    if (url.pathname === `/api/tickets/${ticket.id}/preview`) {
      if (init?.method === "POST") {
        posted.push(typeof init.body === "string" ? init.body : "");
        return json({ ...NONE, state: "requested" }, 202);
      }
      const preview = previews[Math.min(served, previews.length - 1)];
      served += 1;
      return json(preview);
    }
    return undefined;
  };
}

async function panel() {
  return screen.findByRole("region", { name: "Preview" });
}

describe("the preview on the ticket page", () => {
  it("links to a running preview and says when it expires", async () => {
    stubApi(REQUESTER, api(TICKET, [RUNNING]));
    renderRoute("/tickets/4");

    const region = await panel();
    const link = within(region).getByRole("link", { name: "Open the preview" });
    expect(link.getAttribute("href")).toBe("/api/tickets/4/preview/open");
    expect(link.getAttribute("target")).toBe("_blank");
    expect(region.textContent).toContain("a test account with sample data, not your own");
    expect(region.textContent).toMatch(/stays open until 4 Jan 2027/);
    expect(within(region).queryByRole("button")).toBeNull();
  });

  it("says a preview is starting", async () => {
    stubApi(REQUESTER, api(TICKET, [{ ...RUNNING, state: "starting", open_url: null, expires_at: null }]));
    renderRoute("/tickets/4");

    const region = await panel();
    expect(region.textContent).toContain("The preview is starting");
    expect(within(region).queryByRole("link")).toBeNull();
  });

  it("says why a preview stopped, and starts it again when asked", async () => {
    const posted: string[] = [];
    stubApi(REQUESTER, api(TICKET, [STOPPED, { ...NONE, state: "requested" }], posted));
    renderRoute("/tickets/4");

    const region = await panel();
    expect(region.textContent).toContain("The preview expired. It can be started again from this page.");
    await userEvent.click(within(region).getByRole("button", { name: "Start the preview again" }));

    expect(posted).toEqual(["{}"]);
    expect(await within(region).findByText(/The preview is starting/)).toBeTruthy();
  });

  it("offers no button to someone who may not start it again", async () => {
    stubApi(REQUESTER, api(TICKET, [{ ...STOPPED, can_recreate: false }]));
    renderRoute("/tickets/4");

    const region = await panel();
    expect(within(region).queryByRole("button")).toBeNull();
  });

  it("shows the owner why a preview failed", async () => {
    stubApi(OWNER, api(TICKET, [{ ...STOPPED, state: "failed", stop_reason: null, error: "pnpm build failed" }]));
    renderRoute("/tickets/4");

    const region = await panel();
    expect(region.textContent).toContain("The preview couldn't start.");
    expect(region.textContent).toContain("pnpm build failed");
  });

  it("says a preview will start soon when the fix has none yet", async () => {
    stubApi(REQUESTER, api(TICKET, [NONE]));
    renderRoute("/tickets/4");
    expect((await panel()).textContent).toContain("The preview will start shortly.");
  });

  it("shows nothing for a ticket that never had a preview", async () => {
    stubApi(REQUESTER, api({ ...TICKET, state: "implementing", state_label: "Implementing" }, [NONE]));
    renderRoute("/tickets/4");

    await screen.findByRole("heading", { name: "Due date lost" });
    expect(screen.queryByRole("region", { name: "Preview" })).toBeNull();
  });

  it("refreshes when the live timeline reports a change", async () => {
    stubApi(REQUESTER, api(TICKET, [{ ...RUNNING, state: "starting", open_url: null }, RUNNING]));
    renderRoute("/tickets/4");

    const region = await panel();
    expect(region.textContent).toContain("The preview is starting");
    const ready: TimelineEntry = { ...STARTING_EVENT, id: 8, kind: "preview_ready", message: "The preview is ready." };
    act(() => {
      FakeEventSource.open().emit("timeline", ready, ready.id);
    });

    expect(await within(region).findByRole("link", { name: "Open the preview" })).toBeTruthy();
  });
});
