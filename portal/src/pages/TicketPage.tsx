import { useQuery } from "@tanstack/react-query";
import { Link, useParams } from "react-router";

import { api, ApiError, type TicketDetail } from "../api";
import { DecisionPanel } from "../components/DecisionPanel";
import { PreviewPanel } from "../components/Preview";
import { PullRequestPanel } from "../components/PullRequest";
import { ResubmitForm } from "../components/ResubmitForm";
import { SystemFaultTag } from "../components/SystemFaultTag";
import { AcceptanceTestPanel, EvidencePanel, StageTimes } from "../components/RunDetails";
import { TicketControls } from "../components/TicketControls";
import { Timeline } from "../components/Timeline";
import { formatDateTime, formatUsd } from "../format";
import { ticketKey, useTicketEvents } from "../live";
import { useIsOwner } from "../me";
import { explainState } from "../states";
import { NotFound } from "./NotFound";

/** A ticket: its report, status and timeline, kept up to date live. The owner's view adds
 * cost, requester and images. */
export function TicketPage() {
  const id = Number(useParams().id);
  const ticket = useQuery({
    queryKey: ticketKey(id),
    queryFn: () => api.ticket(id),
    enabled: Number.isInteger(id),
  });
  useTicketEvents(id, ticket.isSuccess);
  const isOwner = useIsOwner();

  if (!Number.isInteger(id)) return <NotFound />;
  if (ticket.isPending) return <p>Loading…</p>;
  if (ticket.error instanceof ApiError && ticket.error.status === 404) return <NotFound />;
  if (ticket.isError) return <p className="error">Couldn't load the ticket: {ticket.error.message}</p>;

  const data = ticket.data;
  const title = data.fields.find((field) => field.name === "title")?.value ?? `Ticket ${data.id}`;
  return (
    <article className="ticket">
      <p className="breadcrumb">
        <Link to="/">Tickets</Link> / #{data.id}
      </p>
      <h1>{title}</h1>
      <p className="status-line">
        <span className={`state state-${data.state}`}>{data.state_label}</span>
        {data.system_fault && <SystemFaultTag />}
        <span className="muted">Filed {formatDateTime(data.created_at)}</span>
        {data.mine && <span className="tag">Yours</span>}
      </p>
      {!isOwner && <StateExplanation ticket={data} />}
      {data.triage_reason && <p className="triage-reason">{data.triage_reason}</p>}
      {data.state === "duplicate" && data.duplicate_of_id !== null && (
        <p>
          Duplicate of <Link to={`/tickets/${data.duplicate_of_id}`}>#{data.duplicate_of_id}</Link>
        </p>
      )}

      <OwnerPanel ticket={data} />
      <EvidencePanel evidence={data.needs_owner_evidence} />
      <PreviewPanel ticket={data} />
      <PullRequestPanel ticket={data} />
      <TicketControls ticket={data} />
      {data.actions.includes("resubmit") && <ResubmitForm ticket={data} />}
      <DecisionPanel ticket={data} />
      <StageTimes stages={data.stages} />
      <AcceptanceTestPanel test={data.acceptance_test} />

      <section>
        <h2>Report</h2>
        <dl className="report">
          {data.fields.map((field) => (
            <div key={field.name}>
              <dt>{field.label}</dt>
              <dd>{field.value}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section>
        <h2>Timeline</h2>
        <Timeline events={data.timeline} />
      </section>
    </article>
  );
}

/** What only the owner gets from the API. Requesters receive none of it, so nothing renders. */
function OwnerPanel({ ticket }: { ticket: TicketDetail }) {
  const { requester, cost, screenshot_ids: screenshots } = ticket;
  if (!requester && !cost && !screenshots?.length) return null;
  return (
    <section className="owner-panel" aria-label="Owner details">
      {requester && (
        <p>
          Filed by {requester.name} ({requester.email})
        </p>
      )}
      {cost && (
        <p>
          Spent {formatUsd(cost.spent_usd)} of {formatUsd(cost.limit_usd)}
        </p>
      )}
      {screenshots?.map((screenshotId) => (
        <a key={screenshotId} href={api.screenshotUrl(ticket.id, screenshotId)} target="_blank" rel="noreferrer">
          <img
            className="screenshot"
            src={api.screenshotUrl(ticket.id, screenshotId)}
            alt={`Screenshot ${screenshotId} attached to the report`}
          />
        </a>
      ))}
    </section>
  );
}

/** Where the ticket stands, in plain words, for the person who reported it (3.9). */
function StateExplanation({ ticket }: { ticket: TicketDetail }) {
  const text = explainState(ticket.state, ticket.actions.includes("resubmit"));
  return text ? <p className="explanation">{text}</p> : null;
}
