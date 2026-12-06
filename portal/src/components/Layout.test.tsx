import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { json, OWNER, renderRoute, stubApi } from "../test/render";

describe("the layout", () => {
  it("asks a signed-out visitor to come through the app's button", async () => {
    stubApi(null);
    renderRoute("/");
    expect(await screen.findByRole("heading", { name: "Sign in through the app" })).toBeInTheDocument();
  });

  it("names the signed-in user and marks the owner", async () => {
    stubApi(OWNER, (url) => (url.pathname === "/api/tickets" ? json([]) : undefined));
    renderRoute("/");
    expect(await screen.findByText("Olive Owner")).toBeInTheDocument();
    expect(screen.getByText("Owner")).toBeInTheDocument();
  });
});
