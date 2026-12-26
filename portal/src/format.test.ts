import { describe, expect, it } from "vitest";

import { formatDuration } from "./format";
import { explainState } from "./states";

describe("formatDuration", () => {
  it.each([
    [0, "0 s"],
    [45.9, "45 s"],
    [125, "2 min 5 s"],
    [3780, "1 h 3 min"],
    [-3, "0 s"],
  ])("reads %s seconds as %s", (seconds, text) => {
    expect(formatDuration(seconds)).toBe(text);
  });
});

describe("explainState", () => {
  const waitingOrFinal = [
    "needs_owner",
    "expired_no_response",
    "preview_ready",
    "duplicate",
    "out_of_scope",
    "failed",
    "rejected_final",
    "cancelled",
    "merged",
    "not_merged",
  ];

  it.each(waitingOrFinal)("explains %s", (state) => {
    expect(explainState(state, false)).toMatch(/\.$/);
  });

  it("says whether a ticket needing more info can still be sent again", () => {
    expect(explainState("needs_more_info", true)).toMatch(/Add it below/);
    expect(explainState("needs_more_info", false)).toMatch(/closed/);
  });

  it("tells feature requests that features are coming later (7.2)", () => {
    expect(explainState("out_of_scope", false)).toMatch(/coming later/);
  });
});
