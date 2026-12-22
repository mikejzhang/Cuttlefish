import { screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { TicketDetail } from "../api";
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
  requester: null,
  cost: null,
  screenshot_ids: null,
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
