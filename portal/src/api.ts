// The Cuttlefish API, as the portal uses it. Types mirror cuttlefish/src/cuttlefish/api/.
// Requests go to the portal's own origin, so the session cookie goes with them.

export type Role = "requester" | "owner";

export interface Me {
  id: number;
  name: string;
  email: string;
  role: Role;
}

export type FieldKind = "text" | "long_text" | "image";

export interface FieldSpec {
  name: string;
  label: string;
  kind: FieldKind;
  required: boolean;
}

export interface RequestType {
  name: string;
  version: number;
  description: string;
  fields: FieldSpec[];
}

export interface TicketSummary {
  id: number;
  title: string;
  request_type: string;
  state: string;
  queued_for: string | null;
  state_label: string;
  created_at: string;
  updated_at: string;
  mine: boolean;
  requester_name: string | null;
  system_fault: boolean | null; // owner only: failed because the system couldn't run it (7.4)
  comment_to_review: boolean | null; // owner only: a rejection comment is flagged for them (7.7)
}

export interface TimelineEntry {
  id: number;
  kind: string;
  message: string;
  visibility: "requester" | "owner";
  created_at: string;
  data: Record<string, unknown> | null;
}

/** What the viewer may do to a ticket now, as the API's lifecycle rules decide (7.2, 7.9). */
export type Action = "cancel" | "retry" | "send_back" | "override_triage" | "resubmit";

/** Time spent in one stage (7.8). The current stage counts on from `running_since`. */
export interface StageTime {
  state: string;
  label: string;
  seconds: number;
  running_since: string | null;
  cost_usd: string | null; // owner only, and only for stages that call the model
}

export interface AcceptanceTest {
  version: number;
  path: string;
  content: string;
  failed_on_original: boolean;
  frozen: boolean;
  created_at: string;
}

export interface TicketDetail {
  id: number;
  request_type: string;
  state: string;
  queued_for: string | null;
  state_label: string;
  triage_reason: string | null;
  duplicate_of_id: number | null;
  created_at: string;
  updated_at: string;
  mine: boolean;
  fields: { name: string; label: string; value: string }[];
  timeline: TimelineEntry[];
  actions: Action[];
  stages: StageTime[];
  // Owner only; null for requesters.
  requester: { name: string; email: string } | null;
  cost: { spent_usd: string; limit_usd: string } | null;
  screenshot_ids: number[] | null;
  acceptance_test: AcceptanceTest | null;
  needs_owner_evidence: string | null; // while the ticket waits on the owner (7.4a)
  system_fault: boolean | null; // owner only: failed because the system couldn't run it (7.4)
}

/** The `ticket` event on a ticket's live stream: its state and, for the owner, its cost. */
export interface TicketStatus {
  state: string;
  queued_for: string | null;
  state_label: string;
  updated_at: string;
  cost: TicketDetail["cost"];
}

export interface Pipeline {
  paused: boolean;
}

/** A ticket after an action: the page refetches it for the rest. */
export interface Done {
  id: number;
  state: string;
}

/** A rejection comment and what became of it (7.7). */
export interface RejectionView {
  id: number;
  author: Role;
  comment: string;
  status: "waiting" | "flagged" | "sent_back" | "final" | "dismissed" | "dropped";
  classification: "fix_is_wrong" | "misunderstood" | "other" | null;
  classification_reason: string | null;
  route: "implement" | "specify" | null;
  // The owner's message to the requester (dismissed), or, for the owner, their note for
  // the agent.
  owner_note: string | null;
  created_at: string;
  settled_at: string | null;
}

/** Deciding on a verified change (7.7): who decides, what the viewer may do, and the
 * rejections so far. */
/** The verified change's size, without the acceptance test (7.7). The owner's only. */
export interface ChangeSize {
  files: number;
  lines: number;
  large: boolean;
  large_change_files: number;
  large_change_lines: number;
}

export interface Decision {
  state: string;
  approval_mode: "requester_confirms" | "owner_alone" | "either";
  who_decides: string | null;
  can_approve: boolean;
  can_reject: boolean;
  can_resolve: boolean;
  can_reroute: boolean;
  rejections_used: number;
  rejection_limit: number;
  rejections: RejectionView[];
  change_size: ChangeSize | null;
}

export type Resolution =
  | { route: "implement" | "specify"; note?: string }
  | { route: "dismiss"; message: string };

/** A ticket's latest preview: a running copy of the app with the fix (7.6). */
export type PreviewState = "none" | "requested" | "starting" | "running" | "stopped" | "failed";

export interface Preview {
  state: PreviewState;
  open_url: string | null; // the link that signs the visitor in; set while it runs
  address: string | null;
  started_at: string | null;
  ready_at: string | null;
  expires_at: string | null;
  stopped_at: string | null;
  stop_reason: string | null; // in plain words
  can_recreate: boolean;
  error: string | null; // owner only: why it failed
}

export interface FieldError {
  field: string;
  message: string;
}

export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;

  constructor(status: number, message: string, body: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
  }
}

/** A report the API refused, with one error per field (a 422 from `POST /api/tickets`). */
export class SubmissionError extends Error {
  readonly errors: FieldError[];

  constructor(errors: FieldError[]) {
    super(errors.map((error) => error.message).join("; "));
    this.name = "SubmissionError";
    this.errors = errors;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  headers.set("Accept", "application/json");
  const response = await fetch(path, { credentials: "same-origin", ...init, headers });
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    throw new ApiError(response.status, errorMessage(response.status, body), body);
  }
  return (await response.json()) as T;
}

/** Send JSON, as every control does: a cross-site page can't send it without the API's
 * permission, which it never gives. */
function sendJson<T>(path: string, method: "POST" | "PUT", body: unknown): Promise<T> {
  return request<T>(path, { method, body: JSON.stringify(body), headers: { "Content-Type": "application/json" } });
}

async function submitForm<T>(path: string, form: FormData): Promise<T> {
  try {
    return await request<T>(path, { method: "POST", body: form });
  } catch (error) {
    const errors = error instanceof ApiError && error.status === 422 ? fieldErrors(error.body) : null;
    throw errors ? new SubmissionError(errors) : error;
  }
}

function errorMessage(status: number, body: unknown): string {
  if (isRecord(body) && typeof body.detail === "string") return body.detail;
  return `The server answered ${status}`;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function fieldErrors(body: unknown): FieldError[] | null {
  if (!isRecord(body) || !Array.isArray(body.errors)) return null;
  return body.errors.filter(
    (error): error is FieldError =>
      isRecord(error) && typeof error.field === "string" && typeof error.message === "string",
  );
}

/** A ticket's pull request on the target app's repository (7.7). "opening" until GitHub
 * has numbered it; "closed" means closed without merging. */
export interface PullRequest {
  status: "opening" | "open" | "merged" | "closed";
  number: number | null;
  url: string | null;
  branch: string;
  large: boolean;
  closed_reason: string | null;
  updated_at: string;
}

export interface TicketFilters {
  state?: string[];
  type?: string;
  commentToReview?: boolean; // owner only
}

export const api = {
  me: () => request<Me>("/api/me"),

  requestType: (name: string) => request<RequestType>(`/api/request-types/${encodeURIComponent(name)}`),

  tickets: (filters: TicketFilters = {}) => {
    const query = new URLSearchParams();
    for (const state of filters.state ?? []) query.append("state", state);
    if (filters.type) query.set("type", filters.type);
    if (filters.commentToReview) query.set("comment_to_review", "true");
    const suffix = query.size ? `?${query.toString()}` : "";
    return request<TicketSummary[]>(`/api/tickets${suffix}`);
  },

  ticket: (id: number) => request<TicketDetail>(`/api/tickets/${id}`),

  fileReport: (type: string, form: FormData) =>
    submitForm<{ id: number }>(`/api/tickets?type=${encodeURIComponent(type)}`, form),

  pipeline: () => request<Pipeline>("/api/pipeline"),
  setPaused: (paused: boolean) => sendJson<Pipeline>("/api/pipeline", "PUT", { paused }),

  cancel: (id: number, reason: string) => sendJson<Done>(`/api/tickets/${id}/cancel`, "POST", { reason }),
  retry: (id: number, body: { note?: string; spend_limit_usd?: string }) =>
    sendJson<Done>(`/api/tickets/${id}/retry`, "POST", body),
  sendBack: (id: number, note: string) => sendJson<Done>(`/api/tickets/${id}/send-back`, "POST", { note }),
  overrideTriage: (id: number, reason: string) =>
    sendJson<Done>(`/api/tickets/${id}/override-triage`, "POST", { reason }),
  resubmit: (id: number, form: FormData) => submitForm<Done>(`/api/tickets/${id}/resubmit`, form),

  decision: (id: number) => request<Decision>(`/api/tickets/${id}/decision`),
  approve: (id: number) => sendJson<Decision>(`/api/tickets/${id}/approve`, "POST", {}),
  reject: (id: number, comment: string) =>
    sendJson<RejectionView>(`/api/tickets/${id}/reject`, "POST", { comment }),
  resolve: (id: number, rejectionId: number, resolution: Resolution) =>
    sendJson<RejectionView>(`/api/tickets/${id}/rejections/${rejectionId}/resolve`, "POST", resolution),
  reroute: (id: number, stage: "implement" | "specify", note: string) =>
    sendJson<RejectionView>(`/api/tickets/${id}/reroute`, "POST", { stage, note }),
  preview: (id: number) => request<Preview>(`/api/tickets/${id}/preview`),
  recreatePreview: (id: number) => sendJson<Preview>(`/api/tickets/${id}/preview`, "POST", {}),

  /** The ticket's live stream (server-sent events), starting after the given event. */
  ticketEventsUrl: (id: number, after: number) => `/api/tickets/${id}/events?after=${after}`,

  pullRequest: (id: number) => request<PullRequest | null>(`/api/tickets/${id}/pull-request`),

  screenshotUrl: (ticketId: number, screenshotId: number) =>
    `/api/tickets/${ticketId}/screenshots/${screenshotId}`,
};
