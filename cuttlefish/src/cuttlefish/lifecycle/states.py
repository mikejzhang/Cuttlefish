"""Ticket states, who can move a ticket, and the stages a queued ticket waits for.

The states are those in spec section 8. They are the same for every request type.
"""

from enum import StrEnum


class State(StrEnum):
    RECEIVED = "received"
    TRIAGING = "triaging"
    QUEUED = "queued"
    SPECIFYING = "specifying"
    IMPLEMENTING = "implementing"
    VERIFYING = "verifying"
    PREVIEW_READY = "preview_ready"
    RE_VERIFYING = "re_verifying"
    APPROVED = "approved"
    MERGED = "merged"
    NOT_MERGED = "not_merged"
    DUPLICATE = "duplicate"
    NEEDS_MORE_INFO = "needs_more_info"
    OUT_OF_SCOPE = "out_of_scope"
    NEEDS_OWNER = "needs_owner"
    FAILED = "failed"
    REJECTED_FINAL = "rejected_final"
    EXPIRED_NO_RESPONSE = "expired_no_response"
    CANCELLED = "cancelled"


class Actor(StrEnum):
    """Who makes a state change (spec section 8: every change records it)."""

    SYSTEM = "system"
    REQUESTER = "requester"
    OWNER = "owner"


class Stage(StrEnum):
    """The agent stage a *Queued* ticket is waiting for (spec 7.4)."""

    SPECIFY = "specify"
    IMPLEMENT = "implement"
    RE_VERIFY = "re_verify"


# The state a ticket enters when it is taken from the queue for each stage.
STAGE_STATE: dict[Stage, State] = {
    Stage.SPECIFY: State.SPECIFYING,
    Stage.IMPLEMENT: State.IMPLEMENTING,
    Stage.RE_VERIFY: State.RE_VERIFYING,
}

# States in which a ticket holds the agent. Only one ticket may be in any of them (7.4).
AGENT_STATES = frozenset(
    {State.SPECIFYING, State.IMPLEMENTING, State.VERIFYING, State.RE_VERIFYING}
)
