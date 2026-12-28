import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { Action, RequestType, TicketDetail } from "../api";
import { json, OWNER, renderRoute, REQUESTER, stubApi, type Responder } from "../test/render";

const TICKET: TicketDetail = {
  id: 4,
  request_type: "bug",
  state: "failed",
  queued_for: null,
  state_label: "Failed",
  triage_reason: null,
  duplicate_of_id: null,
  created_at: "2026-11-28T10:00:00Z",
  updated_at: "2026-11-28T10:01:00Z",
  mine: false,
  fields: [
    { name: "title", label: "Title", value: "Due date lost" },
    { name: "steps_to_reproduce", label: "Steps to reproduce", value: "Save a task" },
  ],
  timeline: [],
  actions: [],
  requester: { name: "Rita Requester", email: "rita@example.com" },
  cost: { spent_usd: "2.000000", limit_usd: "2.000000" },
  screenshot_ids: [],
  stages: [],
  acceptance_test: null,
  needs_owner_evidence: null,
  system_fault: null,
};

const BUG: RequestType = {
  name: "bug",
  version: 1,
  description: "Something in the app doesn't work as it should.",
  fields: [
    { name: "title", label: "Title", kind: "text", required: true },
    { name: "steps_to_reproduce", label: "Steps to reproduce", kind: "long_text", required: true },
    { name: "screenshot", label: "Screenshot", kind: "image", required: false },
  ],
};

interface Sent {
  path: string;
  body: BodyInit | null | undefined;
  contentType: string | null;
}

/** The ticket, the bug type, and any POST to the ticket, answered with `answer`. */
function api(ticket: TicketDetail, sent: Sent[], answer: () => Response = () => json({ id: 4, state: "queued" })) {
  const respond: Responder = (url, init) => {
    if (url.pathname === "/api/request-types/bug") return json(BUG);
    if (url.pathname === `/api/tickets/${ticket.id}`) return json(ticket);
    if (init?.method === "POST" && url.pathname.startsWith(`/api/tickets/${ticket.id}/`)) {
      sent.push({ path: url.pathname, body: init.body, contentType: new Headers(init.headers).get("Content-Type") });
      return answer();
    }
    return undefined;
  };
  return respond;
}

function withActions(...actions: Action[]): TicketDetail {
  return { ...TICKET, actions };
}

describe("the owner's controls", () => {
  it("offers only the actions the API allows", async () => {
    stubApi(OWNER, api(withActions("retry"), []));
    renderRoute("/tickets/4");

    const controls = await screen.findByRole("region", { name: "Owner controls" });
    expect(within(controls).getAllByRole("button").map((b) => b.textContent)).toEqual(["Retry"]);
  });

  it("shows nothing when no action applies", async () => {
    stubApi(OWNER, api(withActions(), []));
    renderRoute("/tickets/4");
    await screen.findByRole("heading", { name: "Due date lost" });
    expect(screen.queryByRole("region", { name: "Owner controls" })).not.toBeInTheDocument();
  });

  it("needs a reason to cancel, then sends it as JSON", async () => {
    const sent: Sent[] = [];
    stubApi(OWNER, api(withActions("cancel"), sent));
    renderRoute("/tickets/4");

    await userEvent.click(await screen.findByRole("button", { name: "Cancel ticket" }));
    const form = screen.getByRole("form", { name: "Cancel ticket" });
    const submit = within(form).getByRole("button", { name: "Cancel ticket" });
    expect(submit).toBeDisabled();

    await userEvent.type(within(form).getByLabelText("Reason"), "  Fixed by hand  ");
    await userEvent.click(submit);

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]).toEqual({
      path: "/api/tickets/4/cancel",
      body: JSON.stringify({ reason: "Fixed by hand" }),
      contentType: "application/json",
    });
    await waitFor(() => {
      expect(screen.queryByRole("form", { name: "Cancel ticket" })).not.toBeInTheDocument();
    });
  });

  it("retries with an optional note and a new spend limit", async () => {
    const sent: Sent[] = [];
    stubApi(OWNER, api(withActions("retry"), sent));
    renderRoute("/tickets/4");

    await userEvent.click(await screen.findByRole("button", { name: "Retry" }));
    const form = screen.getByRole("form", { name: "Retry" });
    await userEvent.type(within(form).getByLabelText("New spend limit (US$)"), "5.50");
    await userEvent.click(within(form).getByRole("button", { name: "Retry" }));

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.path).toBe("/api/tickets/4/retry");
    expect(sent[0]?.body).toBe(JSON.stringify({ spend_limit_usd: "5.50" }));
  });

  it("needs a note to send a blocked ticket back", async () => {
    const sent: Sent[] = [];
    stubApi(OWNER, api({ ...withActions("send_back", "cancel"), state: "needs_owner" }, sent));
    renderRoute("/tickets/4");

    await userEvent.click(await screen.findByRole("button", { name: "Send back to implementing" }));
    const form = screen.getByRole("form", { name: "Send back to implementing" });
    expect(within(form).getByRole("button", { name: "Send back to implementing" })).toBeDisabled();
    await userEvent.type(within(form).getByLabelText("Note for the agent"), "I removed the old test");
    await userEvent.click(within(form).getByRole("button", { name: "Send back to implementing" }));

    await waitFor(() => {
      expect(sent[0]?.body).toBe(JSON.stringify({ note: "I removed the old test" }));
    });
    expect(sent[0]?.path).toBe("/api/tickets/4/send-back");
  });

  it("overrides triage with a reason", async () => {
    const sent: Sent[] = [];
    stubApi(OWNER, api({ ...withActions("override_triage"), state: "out_of_scope" }, sent));
    renderRoute("/tickets/4");

    await userEvent.click(await screen.findByRole("button", { name: "Treat as a bug" }));
    const form = screen.getByRole("form", { name: "Treat as a bug" });
    await userEvent.type(within(form).getByLabelText("Reason"), "A real bug");
    await userEvent.click(within(form).getByRole("button", { name: "Treat as a bug" }));

    await waitFor(() => {
      expect(sent[0]).toMatchObject({ path: "/api/tickets/4/override-triage", body: '{"reason":"A real bug"}' });
    });
  });

  it("says why when the API refuses", async () => {
    stubApi(
      OWNER,
      api(withActions("cancel"), [], () => json({ detail: "Can't move ticket from cancelled to cancelled" }, 409)),
    );
    renderRoute("/tickets/4");

    await userEvent.click(await screen.findByRole("button", { name: "Cancel ticket" }));
    const form = screen.getByRole("form", { name: "Cancel ticket" });
    await userEvent.type(within(form).getByLabelText("Reason"), "Tidy up");
    await userEvent.click(within(form).getByRole("button", { name: "Cancel ticket" }));

    expect(await within(form).findByRole("alert")).toHaveTextContent(
      "Couldn't do that: Can't move ticket from cancelled to cancelled",
    );
  });

  it("links a duplicate only while the ticket is a duplicate", async () => {
    stubApi(OWNER, api({ ...withActions(), state: "queued", duplicate_of_id: 2 }, []));
    renderRoute("/tickets/4");
    await screen.findByRole("heading", { name: "Due date lost" });
    expect(screen.queryByText(/Duplicate of/)).not.toBeInTheDocument();
  });
});

describe("resubmitting after needs more info", () => {
  const needsInfo: TicketDetail = {
    ...TICKET,
    state: "needs_more_info",
    state_label: "Needs more info",
    mine: true,
    requester: null,
    cost: null,
    screenshot_ids: null,
    actions: ["resubmit"],
  };

  it("shows the report filled in, without the screenshot, and sends it again", async () => {
    const sent: Sent[] = [];
    stubApi(REQUESTER, api(needsInfo, sent, () => json({ id: 4, state: "triaging" })));
    renderRoute("/tickets/4");

    const form = (await screen.findByRole("heading", { name: "Add the missing details" })).closest("section");
    if (!form) throw new Error("no resubmit section");
    expect(within(form).getByLabelText("Title")).toHaveValue("Due date lost");
    expect(within(form).queryByLabelText(/Screenshot/)).not.toBeInTheDocument();

    const steps = within(form).getByLabelText("Steps to reproduce");
    await userEvent.clear(steps);
    await userEvent.type(steps, "1. Open a task 2. Save");
    await userEvent.click(within(form).getByRole("button", { name: "Send again" }));

    await waitFor(() => {
      expect(sent).toHaveLength(1);
    });
    expect(sent[0]?.path).toBe("/api/tickets/4/resubmit");
    const body = sent[0]?.body;
    expect(body).toBeInstanceOf(FormData);
    expect((body as FormData).get("steps_to_reproduce")).toBe("1. Open a task 2. Save");
    expect((body as FormData).get("title")).toBe("Due date lost");
  });

  it("shows the API's errors next to each field", async () => {
    stubApi(
      REQUESTER,
      api(needsInfo, [], () => json({ errors: [{ field: "title", message: "Title is required" }] }, 422)),
    );
    renderRoute("/tickets/4");

    await userEvent.click(await screen.findByRole("button", { name: "Send again" }));

    expect(await screen.findByText("Title is required")).toBeInTheDocument();
    expect(screen.getByLabelText("Title")).toHaveAttribute("aria-invalid", "true");
  });

  it("isn't offered without the resubmit action", async () => {
    stubApi(REQUESTER, api({ ...needsInfo, actions: [] }, []));
    renderRoute("/tickets/4");
    await screen.findByRole("heading", { name: "Due date lost" });
    expect(screen.queryByRole("heading", { name: "Add the missing details" })).not.toBeInTheDocument();
  });
});
