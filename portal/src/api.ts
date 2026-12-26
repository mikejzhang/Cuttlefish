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
}

export interface TimelineEntry {
  id: number;
  kind: string;
  message: string;
  visibility: "requester" | "owner";
  created_at: string;
  data: Record<string, unknown> | null;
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
  // Owner only; null for requesters.
  requester: { name: string; email: string } | null;
  cost: { spent_usd: string; limit_usd: string } | null;
  screenshot_ids: number[] | null;
}

/** The `ticket` event on a ticket's live stream: its state and, for the owner, its cost. */
export interface TicketStatus {
  state: string;
  queued_for: string | null;
  state_label: string;
  updated_at: string;
  cost: TicketDetail["cost"];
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

export interface TicketFilters {
  state?: string[];
  type?: string;
}

export const api = {
  me: () => request<Me>("/api/me"),

  requestType: (name: string) => request<RequestType>(`/api/request-types/${encodeURIComponent(name)}`),

  tickets: (filters: TicketFilters = {}) => {
    const query = new URLSearchParams();
    for (const state of filters.state ?? []) query.append("state", state);
    if (filters.type) query.set("type", filters.type);
    const suffix = query.size ? `?${query.toString()}` : "";
    return request<TicketSummary[]>(`/api/tickets${suffix}`);
  },

  ticket: (id: number) => request<TicketDetail>(`/api/tickets/${id}`),

  fileReport: async (type: string, form: FormData): Promise<{ id: number }> => {
    try {
      return await request<{ id: number }>(`/api/tickets?type=${encodeURIComponent(type)}`, {
        method: "POST",
        body: form,
      });
    } catch (error) {
      const errors = error instanceof ApiError && error.status === 422 ? fieldErrors(error.body) : null;
      throw errors ? new SubmissionError(errors) : error;
    }
  },

  /** The ticket's live stream (server-sent events), starting after the given event. */
  ticketEventsUrl: (id: number, after: number) => `/api/tickets/${id}/events?after=${after}`,

  screenshotUrl: (ticketId: number, screenshotId: number) =>
    `/api/tickets/${ticketId}/screenshots/${screenshotId}`,
};
