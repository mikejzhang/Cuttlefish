import type { TimelineEntry } from "../api";
import { formatDateTime, humanise } from "../format";

/**
 * A ticket's activity timeline (spec 7.8), drawn the same way for every kind of event:
 * the portal must not depend on which kinds the agent writes. The API sends requesters
 * only their events, without data; the owner's view shows each event's data on demand.
 */
export function Timeline({ events }: { events: TimelineEntry[] }) {
  if (events.length === 0) return <p className="muted">Nothing has happened yet.</p>;
  return (
    <ol className="timeline">
      {events.map((event) => (
        <li key={event.id} className={`event event-${event.visibility}`}>
          <div className="event-head">
            <time dateTime={event.created_at}>{formatDateTime(event.created_at)}</time>
            <span className="kind">{humanise(event.kind)}</span>
            {event.visibility === "owner" && <span className="tag">Owner only</span>}
          </div>
          <p className="event-message">{event.message}</p>
          {event.data && Object.keys(event.data).length > 0 && (
            <details>
              <summary>Details</summary>
              <pre>{JSON.stringify(event.data, null, 2)}</pre>
            </details>
          )}
        </li>
      ))}
    </ol>
  );
}
