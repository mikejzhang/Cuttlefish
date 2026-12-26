// Live updates for the ticket page over server-sent events (task 3.7, ADR-0009).
//
// The page loads the ticket once, then follows `/api/tickets/{id}/events`:
// - `timeline` events are merged into the cached timeline by id. The server may send an
//   event the page already has (see cuttlefish/src/cuttlefish/api/routes/events.py), so
//   merging ignores ids it has.
// - `ticket` events update the state and running cost. When either changes, the ticket
//   is fetched again for what the stream doesn't carry, such as the time per stage.
// EventSource reconnects by itself and sends the last id it saw, so nothing is missed.
import { useQueryClient } from "@tanstack/react-query";
import { useEffect } from "react";

import { api, type TicketDetail, type TicketStatus, type TimelineEntry } from "./api";

export function ticketKey(id: number) {
  return ["tickets", "detail", id] as const;
}

/** The timeline with the entry added in id order, or unchanged if it's already there. */
export function mergeTimeline(timeline: TimelineEntry[], entry: TimelineEntry): TimelineEntry[] {
  if (timeline.some((existing) => existing.id === entry.id)) return timeline;
  return [...timeline, entry].sort((a, b) => a.id - b.id);
}

/** Follow a loaded ticket's live stream while the page is open. */
export function useTicketEvents(id: number, loaded: boolean) {
  const queryClient = useQueryClient();

  useEffect(() => {
    if (!loaded) return;
    const key = ticketKey(id);
    const update = (change: (ticket: TicketDetail) => TicketDetail) => {
      queryClient.setQueryData<TicketDetail>(key, (ticket) => ticket && change(ticket));
    };

    const timeline = queryClient.getQueryData<TicketDetail>(key)?.timeline ?? [];
    const after = Math.max(0, ...timeline.map((entry) => entry.id));
    const source = new EventSource(api.ticketEventsUrl(id, after));

    source.addEventListener("timeline", (event) => {
      const entry = JSON.parse((event as MessageEvent<string>).data) as TimelineEntry;
      update((ticket) => ({ ...ticket, timeline: mergeTimeline(ticket.timeline, entry) }));
    });
    source.addEventListener("ticket", (event) => {
      const status = JSON.parse((event as MessageEvent<string>).data) as TicketStatus;
      const before = queryClient.getQueryData<TicketDetail>(key);
      update((ticket) => ({ ...ticket, ...status }));
      // A new state or more spend changes what the stream doesn't carry: the triage
      // reason, the time and cost per stage, the acceptance test.
      const changed =
        before !== undefined &&
        (before.state !== status.state || before.cost?.spent_usd !== status.cost?.spent_usd);
      if (changed) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
    });
    source.addEventListener("error", () => {
      // CLOSED means the server refused the stream (signed out, or the ticket is gone):
      // fetch the ticket again so the page shows why. Otherwise it is reconnecting.
      if (source.readyState === EventSource.CLOSED) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
    });
    return () => {
      source.close();
    };
  }, [id, loaded, queryClient]);
}
