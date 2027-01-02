import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "../api";

// Another tab, or the owner on another device, can pause it: check now and then.
const REFRESH_MS = 30_000;

function usePipeline() {
  return useQuery({ queryKey: ["pipeline"], queryFn: api.pipeline, refetchInterval: REFRESH_MS });
}

/** Shown to everyone while the pipeline is paused (7.9). */
export function PauseBanner() {
  const pipeline = usePipeline();
  if (!pipeline.data?.paused) return null;
  return (
    <p className="banner" role="status">
      Cuttlefish is paused. New reports are still accepted, but no work happens on them until the owner resumes
      it.
    </p>
  );
}

/** The owner's pause and resume button. */
export function PauseToggle() {
  const pipeline = usePipeline();
  const queryClient = useQueryClient();
  const toggle = useMutation({
    mutationFn: api.setPaused,
    onSuccess: (result) => {
      queryClient.setQueryData(["pipeline"], result);
    },
  });
  if (!pipeline.data) return null;
  const paused = pipeline.data.paused;
  return (
    <button
      type="button"
      className="secondary"
      disabled={toggle.isPending}
      aria-busy={toggle.isPending}
      title={toggle.error ? `Couldn't change it: ${toggle.error.message}` : undefined}
      onClick={() => {
        toggle.mutate(!paused);
      }}
    >
      {paused ? "Resume Cuttlefish" : "Pause Cuttlefish"}
    </button>
  );
}
