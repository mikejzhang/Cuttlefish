import { useEffect, useState } from "react";

import type { AcceptanceTest, StageTime } from "../api";
import { formatDateTime, formatDuration, formatUsd } from "../format";

/** The time now, updated every second while `ticking`, so a running stage counts up. */
function useNow(ticking: boolean): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    if (!ticking) return;
    const timer = setInterval(() => {
      setNow(Date.now());
    }, 1000);
    return () => {
      clearInterval(timer);
    };
  }, [ticking]);
  return now;
}

/** Time spent in each stage (7.8), the current one counting up; its cost for the owner. */
export function StageTimes({ stages }: { stages: StageTime[] }) {
  const running = stages.some((stage) => stage.running_since !== null);
  const now = useNow(running);
  if (!stages.length) return null;
  const showCost = stages.some((stage) => stage.cost_usd !== null);

  return (
    <section aria-labelledby="stages-heading">
      <h2 id="stages-heading">Time in each stage</h2>
      <table className="stages">
        <thead>
          <tr>
            <th scope="col">Stage</th>
            <th scope="col">Time</th>
            {showCost && <th scope="col">Cost</th>}
          </tr>
        </thead>
        <tbody>
          {stages.map((stage) => {
            const since = stage.running_since ? (now - Date.parse(stage.running_since)) / 1000 : 0;
            return (
              <tr key={stage.state} className={stage.running_since ? "running" : undefined}>
                <th scope="row">
                  {stage.label}
                  {stage.running_since && <span className="tag">Now</span>}
                </th>
                <td>{formatDuration(stage.seconds + Math.max(since, 0))}</td>
                {showCost && <td>{stage.cost_usd === null ? "" : formatUsd(stage.cost_usd)}</td>}
              </tr>
            );
          })}
        </tbody>
      </table>
    </section>
  );
}

/** The acceptance test (7.3), for the owner: the frozen one, or else the latest tried. */
export function AcceptanceTestPanel({ test }: { test: AcceptanceTest | null }) {
  if (!test) return null;
  return (
    <section aria-labelledby="acceptance-heading">
      <h2 id="acceptance-heading">Acceptance test</h2>
      <p className="muted">
        <code>{test.path}</code>, version {test.version}, written {formatDateTime(test.created_at)}.{" "}
        {test.frozen ? "Frozen: the fix must pass it." : "Not frozen: a try that didn't become the test."}{" "}
        {test.failed_on_original ? "It failed on the original code." : "It didn't fail on the original code."}
      </p>
      <pre className="code">
        <code>{test.content}</code>
      </pre>
    </section>
  );
}

/** Why a blocked ticket needs the owner (7.4a): the test or change named as evidence. */
export function EvidencePanel({ evidence }: { evidence: string | null }) {
  if (!evidence) return null;
  return (
    <section className="evidence" aria-labelledby="evidence-heading">
      <h2 id="evidence-heading">Why it needs you</h2>
      <p>{evidence}</p>
      <p className="muted">Send it back with a note once it can go on, or cancel it.</p>
    </section>
  );
}
