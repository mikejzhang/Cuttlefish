import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import type { RequestType } from "../api";
import { json, renderRoute, REQUESTER, stubApi, type Responder } from "../test/render";

const BUG: RequestType = {
  name: "bug",
  version: 1,
  description: "Something in the app doesn't work the way it should.",
  fields: [
    { name: "title", label: "Title", kind: "text", required: true },
    { name: "steps_to_reproduce", label: "Steps to reproduce", kind: "long_text", required: true },
    { name: "page_url", label: "Page or URL", kind: "text", required: true },
    { name: "screenshot", label: "Screenshot", kind: "image", required: false },
  ],
};

const requestType: Responder = (url) => (url.pathname === "/api/request-types/bug" ? json(BUG) : undefined);

describe("the intake form", () => {
  it("is built from the request type's fields, with the page filled in", async () => {
    stubApi(REQUESTER, requestType);
    renderRoute("/new?page_url=https%3A%2F%2Fapp.example.org%2Ftasks%2F12");

    expect(await screen.findByRole("heading", { name: "Report a bug" })).toBeInTheDocument();
    expect(screen.getByLabelText("Title")).toHaveProperty("tagName", "INPUT");
    expect(screen.getByLabelText("Steps to reproduce")).toHaveProperty("tagName", "TEXTAREA");
    expect(screen.getByLabelText("Page or URL")).toHaveValue("https://app.example.org/tasks/12");
    expect(screen.getByLabelText(/Screenshot/)).toHaveAttribute("type", "file");
    expect(screen.getByText("(optional)")).toBeInTheDocument();
  });

  it("shows the API's errors next to the fields they name", async () => {
    stubApi(REQUESTER, requestType, (url, init) =>
      url.pathname === "/api/tickets" && init?.method === "POST"
        ? json(
            {
              errors: [
                { field: "title", message: "Title is required" },
                { field: "steps_to_reproduce", message: "Steps to reproduce is required" },
              ],
            },
            422,
          )
        : undefined,
    );
    renderRoute("/new");
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Send report" }));

    const title = screen.getByLabelText("Title");
    expect(await screen.findByText("Title is required")).toBeInTheDocument();
    expect(title).toHaveAttribute("aria-invalid", "true");
    expect(title).toHaveAccessibleDescription("Title is required");
    expect(screen.getByLabelText("Steps to reproduce")).toHaveAccessibleDescription("Steps to reproduce is required");
    expect(screen.getByLabelText("Page or URL")).not.toHaveAttribute("aria-invalid");
  });

  it("sends the fields and opens the new ticket", async () => {
    let sent: FormData | undefined;
    stubApi(REQUESTER, requestType, (url, init) => {
      if (url.pathname === "/api/tickets" && init?.method === "POST") {
        sent = init.body as FormData;
        return json({ id: 7 }, 201);
      }
      return undefined;
    });
    const router = renderRoute("/new?page_url=%2Ftasks%2F12");
    const user = userEvent.setup();

    await user.type(await screen.findByLabelText("Title"), "Saving loses the due date");
    await user.type(screen.getByLabelText("Steps to reproduce"), "Open a task, save");
    await user.click(screen.getByRole("button", { name: "Send report" }));

    await waitFor(() => {
      expect(router.state.location.pathname).toBe("/tickets/7");
    });
    expect(sent?.get("title")).toBe("Saving loses the due date");
    expect(sent?.get("page_url")).toBe("/tasks/12");
  });
});
