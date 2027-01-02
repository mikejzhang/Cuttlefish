import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Decision, RejectionView, TicketDetail } from "../api";
import { json, OWNER, renderRoute, REQUESTER, stubApi, type Responder } from "../test/render";

const TICKET: TicketDetail = {
  id: 7,
  request_type: "bug",
  state: "preview_ready",
  queued_for: null,
  state_label: "Preview ready",
  triage_reason: null,
  duplicate_of_id: null,
  created_at: "2026-12-30T10:00:00Z",
  updated_at: "2026-12-30T11:00:00Z",
  mine: true,
  fields: [{ name: "title", label: "Title", value: "Due date lost" }],
  timeline: [],
  actions: [],
  requester: null,
  cost: null,
  screenshot_ids: null,
  stages: [],
  acceptance_test: null,
  needs_owner_evidence: null,
  system_fault: null,
};

const DECISION: Decision = {
  state: "preview_ready",
  approval_mode: "requester_confirms",
  who_decides: "The person who reported the bug decides.",
  can_approve: false,
  can_reject: false,
  can_resolve: false,
  can_reroute: false,
  rejections_used: 0,
  rejection_limit: 2,
  rejections: [],
  change_size: null,
};

const FLAGGED: RejectionView = {
  id: 3,
  author: "requester",
  comment: "Can you also add a dark mode?",
  status: "flagged",
  classification: "other",
  classification_reason: "This asks for something new.",
  route: null,
  owner_note: null,
  created_at: "2026-12-30T12:00:00Z",
  settled_at: null,
};

interface Sent {
  path: string;
  body: unknown;
}

function api(ticket: TicketDetail, decision: Decision, sent: Sent[] = []): Responder {
  return (url, init) => {
    if (url.pathname === `/api/tickets/${ticket.id}`) return json(ticket);
    if (url.pathname === `/api/tickets/${ticket.id}/decision`) return json(decision);
    if (init?.method === "POST" && url.pathname.startsWith(`/api/tickets/${ticket.id}/`)) {
      sent.push({ path: url.pathname, body: JSON.parse(init.body as string) as unknown });
      return json({ ...FLAGGED, status: "waiting" }, 201);
    }
    return undefined;
  };
}

describe("the decision panel", () => {
  it("says who decides, and offers the reject form to whoever may decide", async () => {
    const sent: Sent[] = [];
    stubApi(REQUESTER, api(TICKET, { ...DECISION, can_reject: true }, sent));
    renderRoute("/tickets/7");

    const panel = await screen.findByRole("region", { name: "Decision" });
    expect(within(panel).getByText("The person who reported the bug decides.")).toBeInTheDocument();
    expect(within(panel).getByText(/Rejections: 0 of 2/)).toBeInTheDocument();

    await userEvent.click(within(panel).getByRole("button", { name: "Reject" }));
    const form = within(panel).getByRole("form", { name: "Reject" });
    const submit = within(form).getByRole("button", { name: "Reject" });
    expect(submit).toBeDisabled(); // a comment is required

    await userEvent.type(within(form).getByLabelText("What's wrong?"), "  The date is still empty.  ");
    await userEvent.click(submit);

    await waitFor(() => {
      expect(sent).toEqual([{ path: "/api/tickets/7/reject", body: { comment: "The date is still empty." } }]);
    });
  });

  it("offers no approve or reject to someone who doesn't decide", async () => {
    stubApi(REQUESTER, api(TICKET, DECISION));
    renderRoute("/tickets/7");

    const panel = await screen.findByRole("region", { name: "Decision" });
    expect(within(panel).queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
    expect(within(panel).queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("puts approve beside reject for whoever may decide, and approves in one click", async () => {
    const sent: Sent[] = [];
    stubApi(REQUESTER, api(TICKET, { ...DECISION, can_approve: true, can_reject: true }, sent));
    renderRoute("/tickets/7");

    const panel = await screen.findByRole("region", { name: "Decision" });
    expect(within(panel).getByRole("button", { name: "Reject" })).toBeInTheDocument();
    expect(within(panel).getByText(/re-checks the change on the latest code/)).toBeInTheDocument();
    await userEvent.click(within(panel).getByRole("button", { name: "Approve" }));

    await waitFor(() => {
      expect(sent).toEqual([{ path: "/api/tickets/7/approve", body: {} }]);
    });
  });

  it("marks a large change prominently for the owner", async () => {
    const size = { files: 7, lines: 312, large: true, large_change_files: 5, large_change_lines: 150 };
    stubApi(OWNER, api(TICKET, { ...DECISION, who_decides: "The owner decides.", change_size: size }));
    renderRoute("/tickets/7");

    const mark = await screen.findByRole("note", { name: "Large change" });
    expect(within(mark).getByText(/7 files and 312 lines changed, not counting the acceptance test/)).toBeInTheDocument();
    expect(within(mark).getByText(/more than 5 files or 150 lines/)).toBeInTheDocument();
  });

  it("gives a change under the threshold its size without the warning", async () => {
    const size = { files: 1, lines: 2, large: false, large_change_files: 5, large_change_lines: 150 };
    stubApi(OWNER, api(TICKET, { ...DECISION, who_decides: "The owner decides.", change_size: size }));
    renderRoute("/tickets/7");

    expect(await screen.findByText("1 file and 2 lines changed, not counting the acceptance test.")).toBeInTheDocument();
    expect(screen.queryByRole("note", { name: "Large change" })).not.toBeInTheDocument();
  });

  it("shows nothing when no decision is due and none was made", async () => {
    stubApi(OWNER, api({ ...TICKET, state: "implementing" }, { ...DECISION, who_decides: null }));
    renderRoute("/tickets/7");

    await screen.findByRole("heading", { name: "Due date lost" });
    expect(screen.queryByRole("region", { name: "Decision" })).not.toBeInTheDocument();
  });

  it("lets the owner dismiss a flagged comment only with a message for the requester", async () => {
    const sent: Sent[] = [];
    const decision = { ...DECISION, can_resolve: true, rejections: [FLAGGED] };
    stubApi(OWNER, api(TICKET, decision, sent));
    renderRoute("/tickets/7");

    const review = await screen.findByRole("group", { name: "Comment to review" });
    expect(within(review).getByText("Can you also add a dark mode?")).toBeInTheDocument();
    await userEvent.click(within(review).getByRole("button", { name: "Dismiss" }));
    const form = within(review).getByRole("form", { name: "Dismiss" });
    const submit = within(form).getByRole("button", { name: "Dismiss" });
    expect(submit).toBeDisabled();

    await userEvent.type(within(form).getByLabelText("Message for the requester"), "Please file it as a new request.");
    await userEvent.click(submit);

    await waitFor(() => {
      expect(sent).toEqual([
        {
          path: "/api/tickets/7/rejections/3/resolve",
          body: { route: "dismiss", message: "Please file it as a new request." },
        },
      ]);
    });
  });

  it("lets the owner approve anyway over a flagged comment", async () => {
    const sent: Sent[] = [];
    stubApi(OWNER, api(TICKET, { ...DECISION, can_approve: true, can_resolve: true, rejections: [FLAGGED] }, sent));
    renderRoute("/tickets/7");

    const review = await screen.findByRole("group", { name: "Comment to review" });
    await userEvent.click(within(review).getByRole("button", { name: "Approve anyway" }));

    await waitFor(() => {
      expect(sent).toEqual([{ path: "/api/tickets/7/approve", body: {} }]);
    });
  });

  it("lets the owner treat a flagged comment as a rejection, with an optional note", async () => {
    const sent: Sent[] = [];
    stubApi(OWNER, api(TICKET, { ...DECISION, can_resolve: true, rejections: [FLAGGED] }, sent));
    renderRoute("/tickets/7");

    const review = await screen.findByRole("group", { name: "Comment to review" });
    await userEvent.click(within(review).getByRole("button", { name: "The bug was misunderstood" }));
    const form = within(review).getByRole("form", { name: "The bug was misunderstood" });
    await userEvent.click(within(form).getByRole("button", { name: "The bug was misunderstood" }));

    await waitFor(() => {
      expect(sent).toEqual([{ path: "/api/tickets/7/rejections/3/resolve", body: { route: "specify" } }]);
    });
  });

  it("lets the owner switch a queued rejection to the other stage", async () => {
    const sent: Sent[] = [];
    const queued = { ...TICKET, state: "queued", queued_for: "implement", state_label: "Queued, to implement" };
    const sentBack: RejectionView = {
      ...FLAGGED,
      comment: "Still broken",
      status: "sent_back",
      classification: "fix_is_wrong",
      route: "implement",
    };
    stubApi(OWNER, api(queued, { ...DECISION, who_decides: null, can_reroute: true, rejections: [sentBack] }, sent));
    renderRoute("/tickets/7");

    await userEvent.click(await screen.findByRole("button", { name: "Switch to specifying" }));
    const form = screen.getByRole("form", { name: "Switch to specifying" });
    await userEvent.type(within(form).getByLabelText("Note for the agent"), "The test checks the wrong page.");
    await userEvent.click(within(form).getByRole("button", { name: "Switch to specifying" }));

    await waitFor(() => {
      expect(sent).toEqual([
        { path: "/api/tickets/7/reroute", body: { stage: "specify", note: "The test checks the wrong page." } },
      ]);
    });
  });

  it("lists the rejections with their classification and the owner's reply", async () => {
    const dismissed: RejectionView = { ...FLAGGED, status: "dismissed", owner_note: "Please file it separately." };
    stubApi(REQUESTER, api(TICKET, { ...DECISION, rejections: [dismissed] }));
    renderRoute("/tickets/7");

    const list = await screen.findByRole("list", { name: "Rejections" });
    expect(within(list).getByText("Dismissed by the owner")).toBeInTheDocument();
    expect(within(list).getByText(/Neither: for the owner to review: This asks for something new./)).toBeInTheDocument();
    expect(within(list).getByText(/The owner's reply: Please file it separately./)).toBeInTheDocument();
  });
});
