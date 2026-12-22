// Entry point of dist/button.js. `document.currentScript` is only set while the
// script first runs, so it is read straight away; the button is drawn once the page
// has loaded (the tag uses `defer`, but this also works without it).
import { install, optionsFromScript } from "./button";

const options = optionsFromScript(document.currentScript);

if (typeof options === "string") {
  console.error(options);
} else if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", () => install(options), { once: true });
} else {
  install(options);
}
