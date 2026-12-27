/** The owner's badge on a *Failed* ticket the system couldn't run (spec 7.4, 7.9): the
 * cause was outside the agent, so retrying once it's fixed may well succeed. */
export function SystemFaultTag() {
  return (
    <span className="tag system-fault" title="Cuttlefish couldn't run this ticket's work. Fix the cause, then retry it.">
      System fault
    </span>
  );
}
