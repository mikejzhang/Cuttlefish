import { useQuery } from "@tanstack/react-query";
import { Link, useSearchParams } from "react-router";

import { api } from "../api";
import { CommentToReviewTag } from "../components/CommentToReviewTag";
import { SystemFaultTag } from "../components/SystemFaultTag";
import { formatDateTime } from "../format";
import { useIsOwner } from "../me";
import { STATE_FILTERS } from "../states";

const REFRESH_MS = 10_000;

/** Every ticket and its status (spec 7.1: requesters see all tickets, not only their own). */
export function TicketList() {
  const [params, setParams] = useSearchParams();
  const isOwner = useIsOwner();
  const options = STATE_FILTERS.filter((option) => isOwner || !option.ownerOnly);
  const selected = options.find((option) => option.value === (params.get("state") ?? "")) ?? options[0];
  const filter = selected?.value ?? "";

  const tickets = useQuery({
    queryKey: ["tickets", filter],
    queryFn: () => api.tickets({ state: selected?.states, commentToReview: selected?.commentToReview }),
    refetchInterval: REFRESH_MS,
  });

  return (
    <>
      <div className="heading-row">
        <h1>Tickets</h1>
        <label className="filter">
          Show{" "}
          <select
            value={filter}
            onChange={(event) => {
              setParams(event.target.value ? { state: event.target.value } : {});
            }}
          >
            {options.map((option) => (
              <option key={option.value} value={option.value}>
                {option.label}
              </option>
            ))}
          </select>
        </label>
      </div>

      {tickets.isPending && <p>Loading…</p>}
      {tickets.isError && <p className="error">Couldn't load the tickets: {tickets.error.message}</p>}
      {tickets.data?.length === 0 && <p>No tickets here yet.</p>}
      {tickets.data && tickets.data.length > 0 && (
        <table className="tickets">
          <thead>
            <tr>
              <th scope="col">#</th>
              <th scope="col">Title</th>
              <th scope="col">Status</th>
              {isOwner && <th scope="col">Filed by</th>}
              <th scope="col">Filed</th>
            </tr>
          </thead>
          <tbody>
            {tickets.data.map((ticket) => (
              <tr key={ticket.id}>
                <td>{ticket.id}</td>
                <td>
                  <Link to={`/tickets/${ticket.id}`}>{ticket.title}</Link>
                  {ticket.mine && <span className="tag">Yours</span>}
                </td>
                <td>
                  <span className={`state state-${ticket.state}`}>{ticket.state_label}</span>
                  {ticket.system_fault && <SystemFaultTag />}
                  {ticket.comment_to_review && <CommentToReviewTag />}
                </td>
                {isOwner && <td>{ticket.requester_name ?? "—"}</td>}
                <td>{formatDateTime(ticket.created_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}
