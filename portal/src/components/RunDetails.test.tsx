import { act, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { StageTime, TicketDetail } from "../api";
import { json, OWNER, renderRoute, REQUESTER, stubApi } from "../test/render";
import { StageTimes } from "./RunDetails";

const NOW = Date.parse("2026-12-01T09:05:00Z");

const STAGES: StageTime[] = [
  { state: "triaging", label: "Triaging", seconds: 2, running_since: null, cost_usd: "0.010000" },
  { state: "queued", label: "Queued", seconds: 7, running_since: null, cost_usd: null },
  { state: "specifying", label: "Specifying", seconds: 60, running_since: null, cost_usd: "0.500000" },
  // Running for 65 s at NOW, after 30 s earlier.
  { state: "implementing", label: "Implementing", seconds: 30, running_since: "2026-12-01T09:03:55Z", cost_usd: "1.500000" },
];

function rows() {
  return within(screen.getByRole("table"))
    .getAllByRole("row")
    .slice(1)
    .map((row) => Array.from(row.querySelectorAll("th, td"), (cell) => cell.textContent));
}

describe("time in each stage", () => {
  afterEach(() => {
    vi.useRealTimers();
  });

  it("shows each stage's time and cost, the current one counting up", () => {
    vi.useFakeTimers({ now: NOW });
    render(<StageTimes stages={STAGES} />);

    expect(rows()).toEqual([
      ["Triaging", "2 s", "US$0.01"],
      ["Queued", "7 s", ""],
      ["Specifying", "1 min 0 s", "US$0.50"],
      ["ImplementingNow", "1 min 35 s", "US$1.50"],
    ]);

    act(() => {
      vi.advanceTimersByTime(10_000);
    });
    expect(rows()[3]).toEqual(["ImplementingNow", "1 min 45 s", "US$1.50"]);
  });

  it("has no cost column for a requester", () => {
    vi.useFakeTimers({ now: NOW });
    render(<StageTimes stages={STAGES.map((stage) => ({ ...stage, cost_usd: null }))} />);

    expect(screen.queryByRole("columnheader", { name: "Cost" })).not.toBeInTheDocument();
    expect(rows()[0]).toEqual(["Triaging", "2 s"]);
  });
});

const TICKET: TicketDetail = {
  id: 4,
  request_type: "bug",
  state: "needs_owner",
  queued_for: null,
  state_label: "Needs owner",
  triage_reason: null,
  duplicate_of_id: null,
  created_at: "2026-12-01T09:00:00Z",
  updated_at: "2026-12-01T09:04:00Z",
  mine: true,
  fields: [{ name: "title", label: "Title", value: "Due date lost" }],
  timeline: [],
  actions: [],
  stages: [],
  requester: null,
  cost: null,
  screenshot_ids: null,
  acceptance_test: null,
  needs_owner_evidence: null,
  system_fault: null,
};

function serve(ticket: TicketDetail) {
  return (url: URL) => (url.pathname === "/api/tickets/4" ? json(ticket) : undefined);
}

describe("the ticket page for a real run", () => {
  it("shows the owner the acceptance test and why a blocked ticket needs them", async () => {
    stubApi(
      OWNER,
      serve({
        ...TICKET,
        cost: { spent_usd: "2.000000", limit_usd: "2.000000" },
        acceptance_test: {
          version: 2,
          path: "e2e/cuttlefish/ticket-4.spec.ts",
          content: "test('the due date is kept', async () => {});",
          failed_on_original: true,
          frozen: true,
          created_at: "2026-12-01T09:02:00Z",
        },
        needs_owner_evidence: "Needs the developer: test tests/tasks.test.ts asserts the old format.",
      }),
    );
    renderRoute("/tickets/4");

    const evidence = await screen.findByRole("region", { name: "Why it needs you" });
    expect(evidence).toHaveTextContent("tests/tasks.test.ts asserts the old format");
    const test = screen.getByRole("region", { name: "Acceptance test" });
    expect(test).toHaveTextContent("e2e/cuttlefish/ticket-4.spec.ts, version 2");
    expect(test).toHaveTextContent("Frozen: the fix must pass it.");
    expect(within(test).getByText("test('the due date is kept', async () => {});")).toBeInTheDocument();
    // The owner reads the timeline and the evidence, not the requester's explanation.
    expect(screen.queryByText(/has been told/)).not.toBeInTheDocument();
  });

  it("tells a requester in plain words where their ticket stands", async () => {
    stubApi(REQUESTER, serve(TICKET));
    renderRoute("/tickets/4");

    expect(
      await screen.findByText("This fix needs the app's developer, who has been told. You don't need to do anything."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Why it needs you" })).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Acceptance test" })).not.toBeInTheDocument();
  });

  it("tells a requester whether they can still add details", async () => {
    stubApi(REQUESTER, serve({ ...TICKET, state: "needs_more_info", state_label: "Needs more info" }));
    renderRoute("/tickets/4");

    expect(await screen.findByText(/This report is closed: it still lacked the details/)).toBeInTheDocument();
  });
});
