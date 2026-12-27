import { act, screen, waitFor, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { TicketDetail, TimelineEntry } from "../api";
import { FakeEventSource } from "../test/eventSource";
import { json, OWNER, renderRoute, REQUESTER, stubApi } from "../test/render";

const BASE: TicketDetail = {
  id: 4,
  request_type: "bug",
  state: "triaging",
  queued_for: null,
  state_label: "Triaging",
  triage_reason: null,
  duplicate_of_id: null,
  created_at: "2026-11-28T10:00:00Z",
  updated_at: "2026-11-28T10:01:00Z",
  mine: true,
  fields: [
    { name: "title", label: "Title", value: "Due date lost" },
    { name: "steps_to_reproduce", label: "Steps to reproduce", value: "Log in as <PERSON>, save" },
  ],
  timeline: [
    {
      id: 1,
      kind: "state_changed",
      message: "Received: Report received",
      visibility: "requester",
      created_at: "2026-11-28T10:00:00Z",
      data: null,
    },
    {
      id: 2,
      kind: "a_kind_nobody_planned_for",
      message: "Something new happened",
      visibility: "requester",
      created_at: "2026-11-28T10:00:30Z",
      data: null,
    },
  ],
  actions: [],
  requester: null,
  cost: null,
  screenshot_ids: null,
  stages: [],
  acceptance_test: null,
  needs_owner_evidence: null,
  system_fault: null,
};

function serve(detail: TicketDetail) {
  return (url: URL) => (url.pathname === `/api/tickets/${detail.id}` ? json(detail) : undefined);
}

describe("the ticket page", () => {
  it("shows a requester the report, status and timeline, with no owner details", async () => {
    stubApi(REQUESTER, serve({ ...BASE, triage_reason: "Clear steps and a page." }));
    renderRoute("/tickets/4");

    expect(await screen.findByRole("heading", { name: "Due date lost" })).toBeInTheDocument();
    expect(screen.getByText("Triaging")).toBeInTheDocument();
    expect(screen.getByText("Clear steps and a page.")).toBeInTheDocument();
    expect(screen.getByText("Log in as <PERSON>, save")).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Owner details" })).not.toBeInTheDocument();
    expect(screen.queryByText("Details")).not.toBeInTheDocument();
  });

  it("draws any kind of timeline event the same way", async () => {
    stubApi(REQUESTER, serve(BASE));
    renderRoute("/tickets/4");

    const events = within(await screen.findByRole("list")).getAllByRole("listitem");
    expect(events).toHaveLength(2);
    expect(within(events[1] as HTMLElement).getByText("A kind nobody planned for")).toBeInTheDocument();
    expect(within(events[1] as HTMLElement).getByText("Something new happened")).toBeInTheDocument();
  });

  it("shows the owner the cost, requester, screenshots and each event's data", async () => {
    stubApi(
      OWNER,
      serve({
        ...BASE,
        mine: false,
        requester: { name: "Rita Requester", email: "rita@example.com" },
        cost: { spent_usd: "0.012500", limit_usd: "2.000000" },
        screenshot_ids: [9],
        timeline: [
          ...BASE.timeline,
          {
            id: 3,
            kind: "tool_run",
            message: "Read src/tasks.ts",
            visibility: "owner",
            created_at: "2026-11-28T10:00:40Z",
            data: { path: "src/tasks.ts" },
          },
        ],
      }),
    );
    renderRoute("/tickets/4");

    const panel = await screen.findByRole("region", { name: "Owner details" });
    expect(within(panel).getByText("Filed by Rita Requester (rita@example.com)")).toBeInTheDocument();
    expect(within(panel).getByText("Spent US$0.0125 of US$2.00")).toBeInTheDocument();
    expect(within(panel).getByRole("img")).toHaveAttribute("src", "/api/tickets/4/screenshots/9");
    expect(screen.getByText("Owner only")).toBeInTheDocument();
    expect(screen.getByText(/"path": "src\/tasks.ts"/)).toBeInTheDocument();
  });

  it("says when a ticket doesn't exist", async () => {
    stubApi(REQUESTER);
    renderRoute("/tickets/404");
    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  });
});

const NEW_EVENT: TimelineEntry = {
  id: 7,
  kind: "agent_message",
  message: "Writing a failing test",
  visibility: "requester",
  created_at: "2026-11-28T10:02:00Z",
  data: null,
};

describe("the ticket page, live", () => {
  it("follows the ticket's stream from the newest event it has", async () => {
    stubApi(REQUESTER, serve(BASE));
    renderRoute("/tickets/4");
    await screen.findByRole("heading", { name: "Due date lost" });

    await waitFor(() => {
      expect(FakeEventSource.open().url).toBe("/api/tickets/4/events?after=2");
    });
  });

  it("adds new timeline events as they arrive, once each", async () => {
    stubApi(REQUESTER, serve(BASE));
    renderRoute("/tickets/4");
    await screen.findByRole("heading", { name: "Due date lost" });
    await waitFor(() => {
      FakeEventSource.open();
    });
    const stream = FakeEventSource.open();

    act(() => {
      stream.emit("timeline", NEW_EVENT, NEW_EVENT.id);
      stream.emit("timeline", NEW_EVENT, NEW_EVENT.id); // a repeat, after a reconnect
      stream.emit("timeline", BASE.timeline[0], 1); // one the page loaded with
    });

    // Query updates reach the page on the next tick, so wait for them.
    expect(await screen.findByText("Writing a failing test")).toBeInTheDocument();
    const events = within(screen.getByRole("list")).getAllByRole("listitem");
    expect(events).toHaveLength(3);
    expect(within(events[2] as HTMLElement).getByText("Writing a failing test")).toBeInTheDocument();
  });

  it("updates the state and running cost, fetching the ticket again when either changes", async () => {
    let detail: TicketDetail = { ...BASE, cost: { spent_usd: "0.010000", limit_usd: "2.000000" } };
    const fetchMock = stubApi(OWNER, (url) => (url.pathname === "/api/tickets/4" ? json(detail) : undefined));
    renderRoute("/tickets/4");
    await screen.findByText("Spent US$0.01 of US$2.00");
    await waitFor(() => {
      FakeEventSource.open();
    });
    const detailFetches = () =>
      fetchMock.mock.calls.filter(([input]) => input === "/api/tickets/4").length;
    expect(detailFetches()).toBe(1);

    const unchanged = {
      state: "triaging",
      queued_for: null,
      state_label: "Triaging",
      updated_at: BASE.updated_at,
      cost: { spent_usd: "0.010000", limit_usd: "2.000000" },
    };
    act(() => {
      FakeEventSource.open().emit("ticket", unchanged); // as sent when a stream opens
    });
    await screen.findByText("Spent US$0.01 of US$2.00");
    expect(detailFetches()).toBe(1); // nothing changed: nothing more to fetch

    detail = { ...detail, cost: { spent_usd: "0.250000", limit_usd: "2.000000" } };
    act(() => {
      FakeEventSource.open().emit("ticket", { ...unchanged, cost: detail.cost });
    });
    expect(await screen.findByText("Spent US$0.25 of US$2.00")).toBeInTheDocument();
    await waitFor(() => {
      expect(detailFetches()).toBe(2); // more spend: fetch the cost per stage
    });

    const queued = {
      state: "queued",
      queued_for: "specify",
      state_label: "Queued, to specify",
      updated_at: "2026-11-28T10:03:00Z",
      cost: { spent_usd: "0.250000", limit_usd: "2.000000" },
    };
    detail = { ...detail, ...queued, triage_reason: "A clear bug with steps." };
    act(() => {
      FakeEventSource.open().emit("ticket", queued);
    });
    expect(await screen.findByText("Queued, to specify")).toBeInTheDocument();
    await waitFor(() => {
      expect(detailFetches()).toBe(3);
    });
    expect(await screen.findByText("A clear bug with steps.")).toBeInTheDocument(); // from the refetch
  });

  it("fetches the ticket again when the server refuses the stream", async () => {
    let found = true;
    stubApi(REQUESTER, (url) =>
      url.pathname === "/api/tickets/4" ? (found ? json(BASE) : json({ detail: "No ticket 4" }, 404)) : undefined,
    );
    renderRoute("/tickets/4");
    await screen.findByRole("heading", { name: "Due date lost" });
    await waitFor(() => {
      FakeEventSource.open();
    });

    found = false;
    act(() => {
      FakeEventSource.open().fail();
    });

    expect(await screen.findByRole("heading", { name: "Page not found" })).toBeInTheDocument();
  });

  it("closes the stream when the page is left", async () => {
    stubApi(REQUESTER, serve(BASE));
    const router = renderRoute("/tickets/4");
    await screen.findByRole("heading", { name: "Due date lost" });
    await waitFor(() => {
      FakeEventSource.open();
    });
    const stream = FakeEventSource.open();

    await act(() => router.navigate("/new"));

    expect(stream.readyState).toBe(FakeEventSource.CLOSED);
  });
});
