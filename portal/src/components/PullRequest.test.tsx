import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import type { PullRequest, TicketDetail } from "../api";
import { json, OWNER, renderRoute, REQUESTER, stubApi } from "../test/render";

const TICKET: TicketDetail = {
  id: 7,
  request_type: "bug",
  state: "approved",
  queued_for: null,
  state_label: "Approved",
  triage_reason: null,
  duplicate_of_id: null,
  created_at: "2027-01-01T09:00:00Z",
  updated_at: "2027-01-01T10:00:00Z",
  mine: true,
  fields: [{ name: "title", label: "Title", value: "The answer is wrong" }],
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

const OPEN: PullRequest = {
  status: "open",
  number: 12,
  url: "https://github.com/owner/app/pull/12",
  branch: "cuttlefish/ticket-7",
  large: false,
  closed_reason: null,
  updated_at: "2027-01-01T10:00:00Z",
};

function serve(ticket: TicketDetail, pull: PullRequest | null) {
  return (url: URL) => {
    if (url.pathname === "/api/tickets/7") return json(ticket);
    if (url.pathname === "/api/tickets/7/pull-request") return json(pull);
    return undefined;
  };
}

describe("the pull request on the ticket page", () => {
  it("links to an open pull request", async () => {
    stubApi(REQUESTER, serve(TICKET, OPEN));
    renderRoute("/tickets/7");

    const section = await screen.findByRole("region", { name: "Pull request" });
    expect(section).toHaveTextContent("Pull request #12 is waiting for the developer to review and merge it.");
    expect(screen.getByRole("link", { name: "Pull request #12" })).toHaveAttribute("href", OPEN.url);
    expect(section).not.toHaveTextContent("Large change");
  });

  it("says one is on its way before GitHub has it", async () => {
    stubApi(REQUESTER, serve(TICKET, null));
    renderRoute("/tickets/7");

    expect(await screen.findByRole("region", { name: "Pull request" })).toHaveTextContent(
      "A pull request is being opened for the developer.",
    );
  });

  it("shows a merged pull request and a large change", async () => {
    const merged = { ...TICKET, state: "merged", state_label: "Merged" };
    stubApi(OWNER, serve(merged, { ...OPEN, status: "merged", large: true }));
    renderRoute("/tickets/7");

    const section = await screen.findByRole("region", { name: "Pull request" });
    expect(section).toHaveTextContent("Pull request #12 was merged by the developer.");
    expect(section).toHaveTextContent("Large change The developer will review it carefully.");
  });

  it("gives the developer's reason when it was closed without merging", async () => {
    const notMerged = { ...TICKET, state: "not_merged", state_label: "Not merged" };
    stubApi(REQUESTER, serve(notMerged, { ...OPEN, status: "closed", closed_reason: "Fixed by hand in #13." }));
    renderRoute("/tickets/7");

    const section = await screen.findByRole("region", { name: "Pull request" });
    expect(section).toHaveTextContent("was closed by the developer without merging it.");
    expect(section).toHaveTextContent("Fixed by hand in #13.");
  });

  it("isn't shown, or asked for, before approval", async () => {
    const fetchMock = stubApi(REQUESTER, serve({ ...TICKET, state: "preview_ready", state_label: "Preview ready" }, OPEN));
    renderRoute("/tickets/7");

    await screen.findByRole("heading", { name: "The answer is wrong" });
    expect(screen.queryByRole("region", { name: "Pull request" })).not.toBeInTheDocument();
    const urls = fetchMock.mock.calls.map(([input]) => (input instanceof Request ? input.url : input.toString()));
    const asked = urls.some((url) => url.includes("pull-request"));
    expect(asked).toBe(false);
  });
});
