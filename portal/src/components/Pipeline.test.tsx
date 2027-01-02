import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";

import { json, OWNER, renderRoute, REQUESTER, stubApi, type Responder } from "../test/render";

const noTickets: Responder = (url) => (url.pathname === "/api/tickets" ? json([]) : undefined);

function pipeline(paused: boolean): Responder {
  return (url, init) => {
    if (url.pathname !== "/api/pipeline") return undefined;
    if (init?.method === "PUT") return json(JSON.parse(init.body as string));
    return json({ paused });
  };
}

describe("pausing the pipeline", () => {
  it("tells everyone while it is paused", async () => {
    stubApi(REQUESTER, noTickets, pipeline(true));
    renderRoute("/");
    expect(await screen.findByRole("status")).toHaveTextContent("Cuttlefish is paused");
    expect(screen.queryByRole("button", { name: /Cuttlefish/ })).not.toBeInTheDocument();
  });

  it("shows no banner while it runs", async () => {
    stubApi(REQUESTER, noTickets);
    renderRoute("/");
    await screen.findByText("Rita Requester");
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
  });

  it("lets the owner pause it, sending JSON", async () => {
    const fetchMock = stubApi(OWNER, noTickets, pipeline(false));
    renderRoute("/");

    await userEvent.click(await screen.findByRole("button", { name: "Pause Cuttlefish" }));

    expect(await screen.findByRole("status")).toHaveTextContent("Cuttlefish is paused");
    expect(screen.getByRole("button", { name: "Resume Cuttlefish" })).toBeInTheDocument();
    const put = fetchMock.mock.calls.find(([, init]) => init?.method === "PUT");
    expect(put?.[0]).toBe("/api/pipeline");
    expect(new Headers(put?.[1]?.headers).get("Content-Type")).toBe("application/json");
    expect(put?.[1]?.body).toBe(JSON.stringify({ paused: true }));
  });

  it("marks the button busy while the change is being sent", async () => {
    const fetchMock = stubApi(OWNER, noTickets, pipeline(false));
    const answer = fetchMock.getMockImplementation();
    if (!answer) throw new Error("stubApi should set an implementation");
    fetchMock.mockImplementation((input, init) =>
      init?.method === "PUT" ? new Promise<Response>(() => undefined) : answer(input, init),
    );
    renderRoute("/");

    const button = await screen.findByRole("button", { name: "Pause Cuttlefish" });
    expect(button).not.toHaveAttribute("aria-busy", "true");
    await userEvent.click(button);

    await waitFor(() => {
      expect(button).toBeDisabled();
    });
    expect(button).toHaveAttribute("aria-busy", "true");
  });

  it("lets the owner resume it", async () => {
    stubApi(OWNER, noTickets, pipeline(true));
    renderRoute("/");

    await userEvent.click(await screen.findByRole("button", { name: "Resume Cuttlefish" }));

    await waitFor(() => {
      expect(screen.queryByRole("status")).not.toBeInTheDocument();
    });
  });
});
