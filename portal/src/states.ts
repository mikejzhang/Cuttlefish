// The list's filters: groups of ticket states (spec section 8), and for the owner the
// tickets with a rejection comment to review (7.7, 7.9). The API sends each ticket's
// label; these are only what to ask for.

export interface StateFilter {
  value: string;
  label: string;
  states?: string[];
  commentToReview?: boolean;
  ownerOnly?: boolean;
}

export const STATE_FILTERS: StateFilter[] = [
  { value: "", label: "All tickets" },
  {
    value: "in-progress",
    label: "In progress",
    states: ["received", "triaging", "queued", "specifying", "implementing", "verifying", "re_verifying"],
  },
  {
    value: "waiting",
    label: "Waiting on a person",
    states: ["preview_ready", "needs_more_info", "needs_owner", "expired_no_response"],
  },
  {
    value: "closed",
    label: "Closed",
    states: [
      "approved",
      "merged",
      "not_merged",
      "duplicate",
      "out_of_scope",
      "failed",
      "rejected_final",
      "cancelled",
    ],
  },
  { value: "comment-to-review", label: "Comment to review", commentToReview: true, ownerOnly: true },
];

// What each state means for the person who reported it, in plain words (task 3.9). The
// timeline still says what happened; this says where things stand and what comes next.
const EXPLANATIONS: Record<string, string> = {
  received: "Your report has arrived. Cuttlefish will read it shortly.",
  triaging: "Cuttlefish is reading your report to decide whether it can work on it.",
  queued: "Your report is waiting its turn. Cuttlefish works on one report at a time.",
  specifying: "Cuttlefish is writing an automated test that shows the problem you reported.",
  implementing: "Cuttlefish is changing the app to fix the problem.",
  verifying: "Cuttlefish is checking its fix: your problem must be gone and nothing else broken.",
  re_verifying: "Cuttlefish is checking the fix again against the latest version of the app.",
  preview_ready: "Cuttlefish has a fix that passed every check. The app's developer will review it.",
  approved: "The fix was approved and handed to the app's developer to merge.",
  merged: "The fix is now part of the app.",
  not_merged: "The app's developer decided not to use this fix.",
  needs_owner: "This fix needs the app's developer, who has been told. You don't need to do anything.",
  expired_no_response: "The fix waited a week without a decision. The app's developer will decide.",
  duplicate: "This problem was already reported. Follow the original report to see how it goes.",
  out_of_scope:
    "Cuttlefish fixes bugs only. Requests for new features aren't taken yet; they are coming later.",
  failed: "Cuttlefish couldn't fix this within its limits. The app's developer can try it again.",
  rejected_final: "The fix was turned down too many times, so this report is closed. The developer has been told.",
  cancelled: "The app's developer closed this report.",
};

const NEEDS_MORE_INFO_OPEN = "Cuttlefish needs more detail to work on this. Add it below and send your report again.";
const NEEDS_MORE_INFO_CLOSED =
  "This report is closed: it still lacked the details needed after being sent again. You can file a new one.";

/** The plain-language meaning of a ticket's state for its requester. */
export function explainState(state: string, canResubmit: boolean): string | undefined {
  if (state === "needs_more_info") return canResubmit ? NEEDS_MORE_INFO_OPEN : NEEDS_MORE_INFO_CLOSED;
  return EXPLANATIONS[state];
}
