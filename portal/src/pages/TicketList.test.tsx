import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { TicketSummary } from "../api";
import { json, OWNER, renderRoute, REQUESTER, stubApi } from "../test/render";

function ticket(id: number, overrides: Partial<TicketSummary> = {}): TicketSummary {
  return {
    id,
    title: `Ticket ${id}`,
    request_type: "bug",
    state: "received",
    queued_for: null,
    state_label: "Received",
    created_at: "2026-11-28T10:00:00Z",
    updated_at: "2026-11-28T10:00:00Z",
    mine: false,
    requester_name: null,
    system_fault: null,
    comment_to_review: null,
    ...overrides,
  };
}

describe("the ticket list", () => {
  it("shows every ticket with its status, marking the requester's own", async () => {
    stubApi(REQUESTER, (url) =>
      url.pathname === "/api/tickets"
        ? json([
            ticket(2, { title: "Due date lost", mine: true }),
            ticket(1, { state: "queued", queued_for: "implement", state_label: "Queued, to implement" }),
          ])
        : undefined,
    );
    renderRoute("/");

    const rows = await screen.findAllByRole("row");
    expect(rows).toHaveLength(3);
    const [, first, second] = rows as [HTMLElement, HTMLElement, HTMLElement];
    expect(within(first).getByRole("link", { name: "Due date lost" })).toHaveAttribute("href", "/tickets/2");
    expect(within(first).getByText("Yours")).toBeInTheDocument();
    expect(within(second).getByText("Queued, to implement")).toBeInTheDocument();
    expect(screen.queryByRole("columnheader", { name: "Filed by" })).not.toBeInTheDocument();
  });

  it("shows the owner who filed each ticket", async () => {
    stubApi(OWNER, (url) =>
      url.pathname === "/api/tickets" ? json([ticket(1, { requester_name: "Rita Requester" })]) : undefined,
    );
    renderRoute("/");

    expect(await screen.findByRole("columnheader", { name: "Filed by" })).toBeInTheDocument();
    expect(screen.getByText("Rita Requester")).toBeInTheDocument();
  });

  it("badges a failed ticket the system couldn't run, for the owner", async () => {
    stubApi(OWNER, (url) =>
      url.pathname === "/api/tickets"
        ? json([
            ticket(2, { state: "failed", state_label: "Failed", system_fault: true }),
            ticket(1, { state: "failed", state_label: "Failed", system_fault: false }),
          ])
        : undefined,
    );
    renderRoute("/");

    const rows = await screen.findAllByRole("row");
    const [, faulted, gaveUp] = rows as [HTMLElement, HTMLElement, HTMLElement];
    expect(within(faulted).getByText("System fault")).toBeInTheDocument();
    expect(within(gaveUp).queryByText("System fault")).not.toBeInTheDocument();
  });

  it("badges a ticket with a rejection comment to review, for the owner", async () => {
    stubApi(OWNER, (url) =>
      url.pathname === "/api/tickets"
        ? json([
            ticket(2, { state: "preview_ready", state_label: "Preview ready", comment_to_review: true }),
            ticket(1, { state: "preview_ready", state_label: "Preview ready", comment_to_review: false }),
          ])
        : undefined,
    );
    renderRoute("/");

    const rows = await screen.findAllByRole("row");
    const [, flagged, plain] = rows as [HTMLElement, HTMLElement, HTMLElement];
    expect(within(flagged).getByText("Comment to review")).toBeInTheDocument();
    expect(within(plain).queryByText("Comment to review")).not.toBeInTheDocument();
  });

  it("lets the owner filter by comments to review", async () => {
    const fetchMock = stubApi(OWNER, (url) => (url.pathname === "/api/tickets" ? json([]) : undefined));
    const router = renderRoute("/");
    const user = userEvent.setup();

    await user.selectOptions(await screen.findByRole("combobox"), "Comment to review");

    expect(await screen.findByText("No tickets here yet.")).toBeInTheDocument();
    expect(router.state.location.search).toBe("?state=comment-to-review");
    const urls = fetchMock.mock.calls.map(([input]) => (input instanceof Request ? input.url : input.toString()));
    expect(urls).toContain("/api/tickets?comment_to_review=true");
  });

  it("doesn't offer requesters the comments filter, even from a link", async () => {
    const fetchMock = stubApi(REQUESTER, (url) => (url.pathname === "/api/tickets" ? json([]) : undefined));
    renderRoute("/?state=comment-to-review");

    expect(await screen.findByText("No tickets here yet.")).toBeInTheDocument();
    expect(screen.queryByRole("option", { name: "Comment to review" })).not.toBeInTheDocument();
    expect(screen.getByRole("combobox")).toHaveValue("");
    const urls = fetchMock.mock.calls.map(([input]) => (input instanceof Request ? input.url : input.toString()));
    expect(urls).toContain("/api/tickets");
    expect(urls.some((url) => url.includes("comment_to_review"))).toBe(false);
  });

  it("filters by state through the API", async () => {
    const fetchMock = stubApi(REQUESTER, (url) => (url.pathname === "/api/tickets" ? json([]) : undefined));
    const router = renderRoute("/");
    const user = userEvent.setup();

    await user.selectOptions(await screen.findByRole("combobox"), "Waiting on a person");

    expect(await screen.findByText("No tickets here yet.")).toBeInTheDocument();
    expect(router.state.location.search).toBe("?state=waiting");
    const urls = fetchMock.mock.calls.map(([input]) => (input instanceof Request ? input.url : input.toString()));
    expect(urls).toContain(
      "/api/tickets?state=preview_ready&state=needs_more_info&state=needs_owner&state=expired_no_response",
    );
  });
});
