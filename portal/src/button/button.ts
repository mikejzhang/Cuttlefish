// The "Report a bug" button (target app contract, section 4.1).
//
// The target app includes it on every page while a user is signed in:
//
//   <script src="{CUTTLEFISH_URL}/button.js" data-token-url="/api/cuttlefish/token" defer></script>
//
// On a click it asks the app for an identity token, then opens the portal in a new tab
// by posting a form to `{portal}/auth/token` with the token and the page to open next.
// A form keeps the token out of URLs, browser history and server logs.

export const PORTAL_WINDOW = "cuttlefish-portal";
const HOST_ID = "cuttlefish-report-a-bug";

const STYLE = `
  :host { all: initial; }
  .wrap {
    position: fixed; right: 16px; bottom: 16px; z-index: 2147483647;
    display: flex; flex-direction: column; align-items: flex-end; gap: 6px;
    font: 14px/1.3 system-ui, sans-serif;
  }
  button {
    font: inherit; font-weight: 600; color: #fff; background: #2f4858;
    border: 1px solid transparent; border-radius: 999px; padding: 10px 16px; cursor: pointer;
    box-shadow: 0 2px 8px rgb(0 0 0 / 25%);
  }
  @media (hover: hover) { button:hover { background: #22343f; } }
  button:focus-visible { outline: 3px solid #f2a541; outline-offset: 2px; }
  button[disabled] { opacity: 0.7; cursor: progress; }
  .message {
    margin: 0; max-width: 260px; padding: 8px 10px; border: 1px solid transparent; border-radius: 6px;
    color: #5c1010; background: #fde8e8; box-shadow: 0 1px 4px rgb(0 0 0 / 20%);
  }
`;

export interface ButtonOptions {
  /** The app's token endpoint, usually relative to the page. */
  tokenUrl: string;
  /** The portal's origin, for example `https://cuttlefish.example.org`. */
  portal: string;
}

/** Read the options from the script's own tag, or explain what is missing. */
export function optionsFromScript(script: Element | null): ButtonOptions | string {
  if (!(script instanceof HTMLScriptElement) || !script.src) {
    return "Cuttlefish's button.js must be loaded with a <script src> tag";
  }
  const tokenUrl = script.dataset.tokenUrl;
  if (!tokenUrl) return "Cuttlefish's button.js needs a data-token-url attribute";
  return { tokenUrl, portal: new URL(script.src).origin };
}

/** Draw the button. Inside a shadow root, so the app's styles and ours can't meet. */
export function install(options: ButtonOptions, doc: Document = document): HTMLButtonElement {
  doc.getElementById(HOST_ID)?.remove();
  const host = doc.createElement("div");
  host.id = HOST_ID;
  const shadow = host.attachShadow({ mode: "open" });

  const style = doc.createElement("style");
  style.textContent = STYLE;
  const wrap = doc.createElement("div");
  wrap.className = "wrap";
  const message = doc.createElement("p");
  message.className = "message";
  message.setAttribute("role", "status");
  message.hidden = true;
  const button = doc.createElement("button");
  button.type = "button";
  button.textContent = "Report a bug";

  button.addEventListener("click", () => {
    message.hidden = true;
    button.disabled = true;
    void openPortal(options, doc.defaultView ?? window).then((error) => {
      button.disabled = false;
      if (error) {
        message.textContent = error;
        message.hidden = false;
      }
    });
  });

  wrap.append(message, button);
  shadow.append(style, wrap);
  doc.body.append(host);
  return button;
}

/**
 * Fetch a token and post it to the portal in a new tab. Returns an error to show, or null.
 *
 * The tab is opened straight away, while the click still counts as the user's: opened
 * after waiting for the token, a pop-up blocker would stop it. The form then posts
 * into that tab by name.
 */
export async function openPortal(options: ButtonOptions, win: Window): Promise<string | null> {
  const tab = win.open("", PORTAL_WINDOW);
  try {
    const token = await fetchToken(options.tokenUrl, win);
    const next = `/new?page_url=${encodeURIComponent(win.location.href)}`;
    postForm(win.document, `${options.portal}/auth/token`, { token, next }, tab ? PORTAL_WINDOW : "_blank");
    return null;
  } catch (error) {
    tab?.close();
    console.error("Cuttlefish: couldn't open the bug report form.", error);
    return "Couldn't open the bug report form. Please try again, or sign in again if it keeps failing.";
  }
}

async function fetchToken(tokenUrl: string, win: Window): Promise<string> {
  const response = await win.fetch(tokenUrl, {
    method: "POST",
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
  if (!response.ok) throw new Error(`The token endpoint answered ${response.status}`);
  const body = (await response.json()) as { token?: unknown };
  if (typeof body.token !== "string" || !body.token) throw new Error("The token endpoint sent no token");
  return body.token;
}

function postForm(doc: Document, action: string, fields: Record<string, string>, target: string): void {
  const form = doc.createElement("form");
  form.method = "post";
  form.action = action;
  form.target = target;
  form.hidden = true;
  for (const [name, value] of Object.entries(fields)) {
    const input = doc.createElement("input");
    input.type = "hidden";
    input.name = name;
    input.value = value;
    form.append(input);
  }
  doc.body.append(form);
  form.submit();
  form.remove();
}
