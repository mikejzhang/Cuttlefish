import { useQuery } from "@tanstack/react-query";

import { api, type PullRequest, type TicketDetail } from "../api";

/** The states in which a ticket has, or is about to have, a pull request (7.7). */
const WITH_PULL_REQUEST = new Set(["approved", "merged", "not_merged"]);

/** The ticket's pull request (7.7): its link and where it stands. It is fetched again
 * whenever the live timeline gains an entry, since every change to it is on the
 * timeline (interface L). */
export function PullRequestPanel({ ticket }: { ticket: TicketDetail }) {
  const latest = ticket.timeline.at(-1)?.id ?? 0;
  const shown = WITH_PULL_REQUEST.has(ticket.state);
  const pull = useQuery({
    queryKey: ["tickets", "pull-request", ticket.id, latest],
    queryFn: () => api.pullRequest(ticket.id),
    enabled: shown,
  });
  if (!shown || pull.isError || pull.isPending) return null;

  return (
    <section aria-labelledby="pull-request-heading">
      <h2 id="pull-request-heading">Pull request</h2>
      {pull.data ? <Details pull={pull.data} /> : <p>A pull request is being opened for the developer.</p>}
    </section>
  );
}

function Details({ pull }: { pull: PullRequest }) {
  const name = pull.number === null ? "The pull request" : `Pull request #${pull.number}`;
  return (
    <>
      <p>
        {pull.url ? <a href={pull.url}>{name}</a> : name} {SENTENCES[pull.status]}
      </p>
      {pull.status === "closed" && pull.closed_reason && (
        <blockquote>{pull.closed_reason}</blockquote>
      )}
      {pull.large && (
        <p className="explanation">
          <span className="tag">Large change</span> The developer will review it carefully.
        </p>
      )}
    </>
  );
}

const SENTENCES: Record<PullRequest["status"], string> = {
  opening: "is being opened for the developer.",
  open: "is waiting for the developer to review and merge it.",
  merged: "was merged by the developer.",
  closed: "was closed by the developer without merging it.",
};
