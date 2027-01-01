import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, type Preview, type TicketDetail } from "../api";
import { formatDateTime } from "../format";
import { ticketKey } from "../live";

// The states whose fix has a preview (7.6).
const PREVIEW_STATES = ["preview_ready", "expired_no_response"];

/** The ticket's preview: a link while it runs, when it expires, why it stopped, and a
 * button to start it again (7.6). Every change to a preview adds a timeline event, so the
 * preview is fetched again whenever the live timeline grows. */
export function PreviewPanel({ ticket }: { ticket: TicketDetail }) {
  const lastEvent = ticket.timeline.at(-1)?.id ?? 0;
  const preview = useQuery({
    queryKey: [...ticketKey(ticket.id), "preview", lastEvent],
    queryFn: () => api.preview(ticket.id),
    placeholderData: keepPreviousData,
  });
  const inPreviewState = PREVIEW_STATES.includes(ticket.state);

  if (!preview.data) return null;
  const data = preview.data;
  if (data.state === "none" && !inPreviewState) return null;

  return (
    <section className="preview" aria-label="Preview">
      <h2>Preview</h2>
      <PreviewStatus preview={data} waiting={inPreviewState} />
      {data.error && <pre>{data.error}</pre>}
      {data.can_recreate && <RecreateButton ticketId={ticket.id} />}
    </section>
  );
}

function PreviewStatus({ preview, waiting }: { preview: Preview; waiting: boolean }) {
  switch (preview.state) {
    case "running":
      return (
        <>
          <p>
            <a href={preview.open_url ?? undefined} target="_blank" rel="noreferrer">
              Open the preview
            </a>
          </p>
          <p>
            Try the fix in a copy of the app, signed in to a test account with sample data, not your own.
            {preview.expires_at && ` It stays open until ${formatDateTime(preview.expires_at)}.`}
          </p>
        </>
      );
    case "requested":
    case "starting":
      return <p>The preview is starting. It takes a few minutes to be ready.</p>;
    case "stopped":
      return <p>{preview.stop_reason ?? "The preview has stopped."}</p>;
    case "failed":
      return <p>The preview couldn't start.</p>;
    case "none":
      return waiting ? <p>The preview will start shortly.</p> : null;
  }
}

function RecreateButton({ ticketId }: { ticketId: number }) {
  const queryClient = useQueryClient();
  const recreate = useMutation({
    mutationFn: () => api.recreatePreview(ticketId),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ticketKey(ticketId) }),
  });
  return (
    <>
      <button
        type="button"
        onClick={() => {
          recreate.mutate();
        }}
        disabled={recreate.isPending}
      >
        Start the preview again
      </button>
      {recreate.isError && <p className="error">Couldn't start it: {recreate.error.message}</p>}
    </>
  );
}
