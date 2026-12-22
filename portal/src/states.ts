// Groups of ticket states for the list's filter (spec section 8). The API sends each
// ticket's label; these are only the state values to ask for.

export interface StateFilter {
  value: string;
  label: string;
  states?: string[];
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
];
