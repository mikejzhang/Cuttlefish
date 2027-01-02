// Deciding on a verified change (spec 7.7, PLAN.md interface L): who decides, approve and
// the reject form, the large-change mark, the owner's view of a flagged comment, switching
// a queued rejection's route, and the rejections so far. What the viewer may do comes
// from the API's `/decision`.
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import {
  api,
  type ChangeSize,
  type Decision,
  type RejectionView,
  type Resolution,
  type TicketDetail,
} from "../api";
import { formatDateTime } from "../format";

const CLASSIFICATIONS: Record<NonNullable<RejectionView["classification"]>, string> = {
  fix_is_wrong: "The fix is wrong",
  misunderstood: "The bug was misunderstood",
  other: "Neither: for the owner to review",
};

const STATUSES: Record<RejectionView["status"], string> = {
  waiting: "Being read",
  flagged: "Waiting for the owner",
  sent_back: "Sent back to the agent",
  final: "Reached the rejection limit",
  dismissed: "Dismissed by the owner",
  dropped: "Not acted on",
};

const STAGES = { implement: "implementing", specify: "specifying" } as const;

/** The decision on the ticket's change, when there is anything to show. */
export function DecisionPanel({ ticket }: { ticket: TicketDetail }) {
  // Keyed on the latest timeline event, so a classification arriving on the live stream
  // refreshes the panel even when the ticket's state hasn't changed.
  const latest = ticket.timeline.at(-1)?.id ?? 0;
  const decision = useQuery({
    queryKey: ["tickets", "decision", ticket.id, latest],
    queryFn: () => api.decision(ticket.id),
    placeholderData: keepPreviousData,
  });
  const data = decision.data;
  if (!data) return null;
  const flagged = data.rejections.find((rejection) => rejection.status === "flagged");
  if (data.who_decides === null && !data.rejections.length && !data.can_reroute) return null;

  return (
    <section className="controls" aria-labelledby="decision-heading">
      <h2 id="decision-heading">Decision</h2>
      {data.who_decides && <p>{data.who_decides}</p>}
      {data.change_size && <Size size={data.change_size} />}
      {(data.rejections_used > 0 || data.can_reject) && (
        <p className="muted">
          Rejections: {data.rejections_used} of {data.rejection_limit}. At the limit the ticket is rejected for good.
        </p>
      )}
      {(data.can_approve || data.can_reject) && (
        <Decide ticketId={ticket.id} canApprove={data.can_approve} canReject={data.can_reject} />
      )}
      {data.can_resolve && flagged && (
        <FlaggedComment ticketId={ticket.id} rejection={flagged} canApprove={data.can_approve} />
      )}
      {data.can_reroute && <Reroute ticket={ticket} />}
      <History decision={data} />
    </section>
  );
}

function useDecisionMutation<T>(run: (value: T) => Promise<unknown>, onDone: () => void) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: run,
    onSuccess: async () => {
      onDone();
      await queryClient.invalidateQueries({ queryKey: ["tickets"] });
    },
  });
}

/** The change's size, and a prominent warning when it is large (7.7). */
function Size({ size }: { size: ChangeSize }) {
  const counted = `${plural(size.files, "file")} and ${plural(size.lines, "line")} changed, not counting the acceptance test.`;
  if (!size.large) return <p className="muted">{counted}</p>;
  return (
    <div className="evidence" role="note" aria-label="Large change">
      <h3>
        <span className="tag system-fault">Large change</span>
      </h3>
      <p>
        {counted} That is more than {plural(size.large_change_files, "file")} or {plural(size.large_change_lines, "line")}
        , your threshold for a large change.
      </p>
      <p>Review it carefully: a large fix for a small bug can mean the agent rewrote or removed more than it should.</p>
    </div>
  );
}

function plural(count: number, noun: string) {
  return `${count} ${noun}${count === 1 ? "" : "s"}`;
}

function ApproveButton({ ticketId, label = "Approve" }: { ticketId: number; label?: string }) {
  const approve = useDecisionMutation(
    () => api.approve(ticketId),
    () => undefined,
  );
  return (
    <>
      <button
        type="button"
        disabled={approve.isPending}
        onClick={() => {
          approve.mutate(undefined);
        }}
      >
        {approve.isPending ? "Approving…" : label}
      </button>
      {approve.error && (
        <p className="error" role="alert">
          Couldn't approve: {approve.error.message}
        </p>
      )}
    </>
  );
}

function Decide({ ticketId, canApprove, canReject }: { ticketId: number; canApprove: boolean; canReject: boolean }) {
  const [open, setOpen] = useState(false);
  const [comment, setComment] = useState("");
  const reject = useDecisionMutation(
    (text: string) => api.reject(ticketId, text),
    () => {
      setOpen(false);
      setComment("");
    },
  );

  return (
    <>
      {canApprove && (
        <p className="hint">
          Approving re-checks the change on the latest code, then opens a pull request for the owner to merge.
        </p>
      )}
      <div className="control-buttons">
        {canApprove && <ApproveButton ticketId={ticketId} />}
        {canReject && (
          <button
            type="button"
            className="secondary"
            aria-expanded={open}
            onClick={() => {
              setOpen(!open);
            }}
          >
            Reject
          </button>
        )}
      </div>
      {open && (
        <TextForm
          label="Reject"
          field={{
            id: "reject-comment",
            label: "What's wrong?",
            hint: "Required. Say what still goes wrong, or what you expected instead. The agent reads it.",
            required: true,
          }}
          value={comment}
          onChange={setComment}
          pending={reject.isPending}
          error={reject.error}
          onSubmit={() => {
            reject.mutate(comment.trim());
          }}
        />
      )}
    </>
  );
}

type ResolveChoice = "implement" | "specify" | "dismiss";

const RESOLVE_CHOICES: { choice: ResolveChoice; label: string }[] = [
  { choice: "implement", label: "The fix is wrong" },
  { choice: "specify", label: "The bug was misunderstood" },
  { choice: "dismiss", label: "Dismiss" },
];

interface FlaggedProps {
  ticketId: number;
  rejection: RejectionView;
  canApprove: boolean;
}

function FlaggedComment({ ticketId, rejection, canApprove }: FlaggedProps) {
  const [choice, setChoice] = useState<ResolveChoice | null>(null);
  const [text, setText] = useState("");
  const resolve = useDecisionMutation(
    (resolution: Resolution) => api.resolve(ticketId, rejection.id, resolution),
    () => {
      setChoice(null);
      setText("");
    },
  );
  const current = RESOLVE_CHOICES.find((each) => each.choice === choice);

  return (
    <div className="evidence" role="group" aria-label="Comment to review">
      <h3>A comment to review</h3>
      <blockquote>{rejection.comment}</blockquote>
      {rejection.classification_reason && <p className="muted">{rejection.classification_reason}</p>}
      <p>
        Until you act, only you can decide. Treat it as one of the two rejections, dismiss it and say why, or approve the
        change anyway.
      </p>
      <div className="control-buttons">
        {canApprove && <ApproveButton ticketId={ticketId} label="Approve anyway" />}
        {RESOLVE_CHOICES.map((each) => (
          <button
            key={each.choice}
            type="button"
            className="secondary"
            aria-expanded={choice === each.choice}
            onClick={() => {
              setChoice(choice === each.choice ? null : each.choice);
              setText("");
            }}
          >
            {each.label}
          </button>
        ))}
      </div>
      {current && (
        <TextForm
          key={current.choice}
          label={current.label}
          field={
            current.choice === "dismiss"
              ? {
                  id: "resolve-message",
                  label: "Message for the requester",
                  hint: "Required. Why the comment won't be acted on; they can then decide again.",
                  required: true,
                }
              : {
                  id: "resolve-note",
                  label: "Note for the agent",
                  hint: "Optional. The agent reads it with the comment.",
                  required: false,
                }
          }
          value={text}
          onChange={setText}
          pending={resolve.isPending}
          error={resolve.error}
          onSubmit={() => {
            const value = text.trim();
            resolve.mutate(
              current.choice === "dismiss"
                ? { route: "dismiss", message: value }
                : { route: current.choice, ...(value && { note: value }) },
            );
          }}
        />
      )}
    </div>
  );
}

function Reroute({ ticket }: { ticket: TicketDetail }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  const other = ticket.queued_for === "specify" ? "implement" : "specify";
  const label = `Switch to ${STAGES[other]}`;
  const reroute = useDecisionMutation(
    (text: string) => api.reroute(ticket.id, other, text),
    () => {
      setOpen(false);
      setNote("");
    },
  );

  return (
    <>
      <div className="control-buttons">
        <button
          type="button"
          className="secondary"
          aria-expanded={open}
          onClick={() => {
            setOpen(!open);
          }}
        >
          {label}
        </button>
      </div>
      {open && (
        <TextForm
          label={label}
          field={{
            id: "reroute-note",
            label: "Note for the agent",
            hint: "Required. Why the rejection belongs there. You can switch until the agent starts.",
            required: true,
          }}
          value={note}
          onChange={setNote}
          pending={reroute.isPending}
          error={reroute.error}
          onSubmit={() => {
            reroute.mutate(note.trim());
          }}
        />
      )}
    </>
  );
}

interface TextField {
  id: string;
  label: string;
  hint: string;
  required: boolean;
}

interface TextFormProps {
  label: string;
  field: TextField;
  value: string;
  onChange: (value: string) => void;
  pending: boolean;
  error: Error | null;
  onSubmit: () => void;
}

function TextForm({ label, field, value, onChange, pending, error, onSubmit }: TextFormProps) {
  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    onSubmit();
  }
  const missing = field.required && !value.trim();
  return (
    <form className="control-form" onSubmit={submit} aria-label={label}>
      <div className="field">
        <label htmlFor={field.id}>{field.label}</label>
        <textarea
          id={field.id}
          rows={3}
          value={value}
          onChange={(event) => {
            onChange(event.target.value);
          }}
        />
        <p className="hint">{field.hint}</p>
      </div>
      {error && (
        <p className="error" role="alert">
          Couldn't do that: {error.message}
        </p>
      )}
      <button type="submit" disabled={missing || pending}>
        {pending ? "Working…" : label}
      </button>
    </form>
  );
}

function History({ decision }: { decision: Decision }) {
  if (!decision.rejections.length) return null;
  return (
    <>
      <h3>Rejections</h3>
      <ol className="timeline" aria-label="Rejections">
        {decision.rejections.map((rejection) => (
          <li key={rejection.id} className="event">
            <p className="event-head">
              <span className="kind">{rejection.author === "owner" ? "The owner" : "The requester"}</span>{" "}
              <span className="muted">{formatDateTime(rejection.created_at)}</span>{" "}
              <span className="tag">{STATUSES[rejection.status]}</span>
            </p>
            <blockquote className="event-message">{rejection.comment}</blockquote>
            {rejection.classification && (
              <p>
                {CLASSIFICATIONS[rejection.classification]}
                {rejection.classification_reason && `: ${rejection.classification_reason}`}
              </p>
            )}
            {rejection.owner_note && (
              <p>
                {rejection.status === "dismissed" ? "The owner's reply: " : "Note for the agent: "}
                {rejection.owner_note}
              </p>
            )}
          </li>
        ))}
      </ol>
    </>
  );
}
