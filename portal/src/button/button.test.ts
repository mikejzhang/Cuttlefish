import { afterEach, beforeEach, describe, expect, it, vi, type MockInstance } from "vitest";

import { install, openPortal, optionsFromScript, PORTAL_WINDOW, type ButtonOptions } from "./button";

const OPTIONS: ButtonOptions = { tokenUrl: "/api/cuttlefish/token", portal: "https://cuttlefish.example.org" };

interface Submitted {
  action: string;
  method: string;
  target: string;
  fields: Record<string, string>;
}

let submitted: Submitted[];
let tab: { close: ReturnType<typeof vi.fn> };
let openSpy: MockInstance<typeof window.open>;

beforeEach(() => {
  submitted = [];
  tab = { close: vi.fn() };
  openSpy = vi.spyOn(window, "open").mockReturnValue(tab as unknown as Window);
  // jsdom can't navigate, so record what the form would have posted.
  vi.spyOn(HTMLFormElement.prototype, "submit").mockImplementation(function (this: HTMLFormElement) {
    const fields = Object.fromEntries(
      [...new FormData(this).entries()].map(([name, value]) => [name, typeof value === "string" ? value : value.name]),
    );
    submitted.push({ action: this.action, method: this.method, target: this.target, fields });
  });
  vi.spyOn(console, "error").mockImplementation(() => undefined);
});

afterEach(() => {
  document.body.innerHTML = "";
});

function stubTokenEndpoint(response: Response) {
  const fetchMock = vi.fn(() => Promise.resolve(response));
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("openPortal", () => {
  it("posts the app's token and the current page to the portal, in the tab it opened", async () => {
    const fetchMock = stubTokenEndpoint(new Response(JSON.stringify({ token: "signed.jwt.token" })));

    const error = await openPortal(OPTIONS, window);

    expect(error).toBeNull();
    expect(openSpy).toHaveBeenCalledWith("", PORTAL_WINDOW);
    expect(fetchMock).toHaveBeenCalledWith("/api/cuttlefish/token", expect.objectContaining({ method: "POST" }));
    expect(submitted).toEqual([
      {
        action: "https://cuttlefish.example.org/auth/token",
        method: "post",
        target: PORTAL_WINDOW,
        fields: {
          token: "signed.jwt.token",
          next: `/new?page_url=${encodeURIComponent(window.location.href)}`,
        },
      },
    ]);
    expect(document.querySelector("form")).toBeNull();
  });

  it("opens the tab before waiting for the token, so pop-up blockers allow it", async () => {
    let resolve: (response: Response) => void = () => undefined;
    vi.stubGlobal("fetch", vi.fn(() => new Promise<Response>((r) => (resolve = r))));

    const pending = openPortal(OPTIONS, window);
    expect(openSpy).toHaveBeenCalled();
    resolve(new Response(JSON.stringify({ token: "t" })));
    await pending;
  });

  it.each([
    ["a 401 when signed out", new Response("", { status: 401 })],
    ["a 404 when Cuttlefish is off", new Response("", { status: 404 })],
    ["no token in the answer", new Response(JSON.stringify({}))],
  ])("closes the tab and explains on %s", async (_, response) => {
    stubTokenEndpoint(response);

    const error = await openPortal(OPTIONS, window);

    expect(error).toMatch(/Couldn't open the bug report form/);
    expect(tab.close).toHaveBeenCalled();
    expect(submitted).toEqual([]);
  });
});

describe("install", () => {
  it("draws one button in a shadow root, and shows a message when it fails", async () => {
    stubTokenEndpoint(new Response("", { status: 401 }));
    install(OPTIONS);
    const button = install(OPTIONS); // installing twice still leaves one button

    expect(document.querySelectorAll("#cuttlefish-report-a-bug")).toHaveLength(1);
    expect(button.textContent).toBe("Report a bug");
    expect(button.getRootNode()).toBeInstanceOf(ShadowRoot);

    button.click();
    const message = (button.getRootNode() as ShadowRoot).querySelector(".message") as HTMLElement;
    await vi.waitFor(() => {
      expect(message.hidden).toBe(false);
    });
    expect(message.textContent).toMatch(/Couldn't open the bug report form/);
    expect(button.disabled).toBe(false);
  });

  it("darkens on hover only for pointers that can hover, so a tap on a phone doesn't stick", () => {
    const button = install(OPTIONS);
    const css = (button.getRootNode() as ShadowRoot).querySelector("style")?.textContent ?? "";
    // Every :hover rule sits inside the hover media query, and there is at least one.
    const outside = css.replace(/@media \(hover: hover\) \{[^{}]*\{[^{}]*\}[^{}]*\}/g, "");
    expect(css).toMatch(/@media \(hover: hover\) \{\s*button:hover/);
    expect(outside).not.toMatch(/:hover/);
  });
});

describe("optionsFromScript", () => {
  it("takes the token URL from the tag and the portal from the script's address", () => {
    const script = document.createElement("script");
    script.src = "https://cuttlefish.example.org/button.js";
    script.dataset.tokenUrl = "/api/cuttlefish/token";
    expect(optionsFromScript(script)).toEqual(OPTIONS);
  });

  it("explains a tag without data-token-url", () => {
    const script = document.createElement("script");
    script.src = "https://cuttlefish.example.org/button.js";
    expect(optionsFromScript(script)).toMatch(/data-token-url/);
  });

  it("explains when it isn't loaded from a script tag", () => {
    expect(optionsFromScript(null)).toMatch(/<script src>/);
  });
});
