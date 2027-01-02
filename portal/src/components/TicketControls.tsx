import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, type Action, type TicketDetail } from "../api";

interface Control {
  action: Action;
  label: string;
  /** The text box: its name in the request, its label and whether it must be filled in. */
  text: { label: string; required: boolean; hint: string };
  submit: (id: number, text: string, spendLimit: string) => Promise<unknown>;
}

// The owner's controls (7.9), in the order the API lists them. Each is one lifecycle move;
// the API decides which apply, so the page shows only those.
const CONTROLS: Control[] = [
  {
    action: "retry",
    label: "Retry",
    text: {
      label: "Note for the agent",
      required: false,
      hint: "Optional. The agent reads it when it starts again.",
    },
    submit: (id, note, spendLimit) =>
      api.retry(id, { ...(note && { note }), ...(spendLimit && { spend_limit_usd: spendLimit }) }),
  },
  {
    action: "send_back",
    label: "Send back to implementing",
    text: { label: "Note for the agent", required: true, hint: "For example, what you changed so it can go on." },
    submit: (id, note) => api.sendBack(id, note),
  },
  {
    action: "override_triage",
    label: "Treat as a bug",
    text: { label: "Reason", required: true, hint: "Why triage was wrong. The agent reads it too." },
    submit: (id, reason) => api.overrideTriage(id, reason),
  },
  {
    action: "cancel",
    label: "Cancel ticket",
    text: { label: "Reason", required: true, hint: "The requester sees it." },
    submit: (id, reason) => api.cancel(id, reason),
  },
];

/** The owner's controls for this ticket, if any apply now. */
export function TicketControls({ ticket }: { ticket: TicketDetail }) {
  const [open, setOpen] = useState<Action | null>(null);
  const controls = CONTROLS.filter((control) => ticket.actions.includes(control.action));
  if (!controls.length) return null;
  const current = controls.find((control) => control.action === open);

  return (
    <section className="controls" aria-label="Owner controls">
      <div className="control-buttons">
        {controls.map((control) => (
          <button
            key={control.action}
            type="button"
            className="secondary"
            aria-expanded={open === control.action}
            onClick={() => {
              setOpen(open === control.action ? null : control.action);
            }}
          >
            {control.label}
          </button>
        ))}
      </div>
      {current && (
        <ControlForm
          key={current.action}
          ticket={ticket}
          control={current}
          onDone={() => {
            setOpen(null);
          }}
        />
      )}
    </section>
  );
}

function ControlForm({ ticket, control, onDone }: { ticket: TicketDetail; control: Control; onDone: () => void }) {
  const queryClient = useQueryClient();
  const [text, setText] = useState("");
  const [spendLimit, setSpendLimit] = useState("");
  const act = useMutation({
    mutationFn: () => control.submit(ticket.id, text.trim(), spendLimit.trim()),
    onSuccess: async () => {
      onDone();
      await queryClient.invalidateQueries({ queryKey: ["tickets"] });
    },
  });

  function onSubmit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    act.mutate();
  }

  const id = `control-${control.action}`;
  const missing = control.text.required && !text.trim();
  return (
    <form className="control-form" onSubmit={onSubmit} aria-label={control.label}>
      <div className="field">
        <label htmlFor={id}>{control.text.label}</label>
        <textarea
          id={id}
          rows={3}
          value={text}
          onChange={(event) => {
            setText(event.target.value);
          }}
        />
        <p className="hint">{control.text.hint}</p>
      </div>
      {control.action === "retry" && ticket.cost && (
        <div className="field">
          <label htmlFor="control-spend-limit">New spend limit (US$)</label>
          <input
            id="control-spend-limit"
            type="text"
            inputMode="decimal"
            value={spendLimit}
            placeholder={ticket.cost.limit_usd}
            onChange={(event) => {
              setSpendLimit(event.target.value);
            }}
          />
          <p className="hint">Optional. Spend so far carries over, so raise it if the ticket failed on spend.</p>
        </div>
      )}
      {act.error && (
        <p className="error" role="alert">
          Couldn't do that: {act.error.message}
        </p>
      )}
      <button type="submit" disabled={missing || act.isPending} aria-busy={act.isPending}>
        {act.isPending ? "Working…" : control.label}
      </button>
    </form>
  );
}
