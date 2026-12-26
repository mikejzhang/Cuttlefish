"""What the stage graphs share: their state, their runtime context and their outcomes
(ARCHITECTURE.md 4.2).

**State** is what LangGraph checkpoints after every node: the conversation in
Anthropic's native format, counters, and the working copy's commit after the last step
(4.3). It holds only plain data, so it serialises and survives a restart.

**Context** is what a run needs but must never be checkpointed: the gateway, the
sandbox, the database sessions. The worker builds it for each run (and again on
resume) and passes it to `astream(..., context=...)`.

**Outcome**: a run ends with exactly one. The worker turns it into a lifecycle
transition; nothing here writes ticket state (ADR-0004). Its `summary` is technical,
for the owner: when a run ends as *Needs owner* or *Failed*, the requester gets a plain
reason instead, and the summary goes into an owner-only event.
"""

import operator
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal, NotRequired, TypedDict

from anthropic.types import TextBlockParam
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.gateway import Effort, ModelGateway
from cuttlefish.harness.sandbox import SandboxBackend, StageSandbox
from cuttlefish.harness.tools import Claim, ToolLimits
from cuttlefish.sandbox import FrozenTest, WorkingCopy

__all__ = [
    "AcceptanceTestRun",
    "Outcome",
    "OutcomeKind",
    "StageContext",
    "StageState",
    "thread_id",
]

type OutcomeKind = Literal[
    "test_fails_on_original",  # Specify: a test that fails on the original code (7.3)
    "no_failing_test",  # Specify: none within the try limit (7.3)
    "verified",  # Implement: all four checks passed (7.5)
    "attempts_exhausted",  # Implement: verify failed on the last attempt (7.4)
    "needs_owner",  # Implement: blocked, with accepted evidence (7.4a)
    "out_of_budget",  # either: the next model call could exceed the spend limit (7.4)
    "model_stopped",  # either: the model refused, or the conversation outgrew its context
]


class AcceptanceTestRun(TypedDict):
    """An acceptance test Specify ran on the original code, for `acceptance_tests`."""

    path: str
    content: str
    sha256: str
    failed_on_original: bool
    observed: str  # what running it showed, for the requester if no test fails (7.3)


class Outcome(TypedDict):
    kind: OutcomeKind
    summary: str  # readable, for the timeline and the transition's reason
    test: NotRequired[AcceptanceTestRun]  # test_fails_on_original
    evidence: NotRequired[dict[str, Any]]  # needs_owner: kind, path, detail
    # The facts behind a failure, for the owner only (never shown to the requester):
    # failed checks, spend, the model's stop reason. JSON-serialisable.
    detail: NotRequired[dict[str, Any]]


class StageState(TypedDict):
    ticket_id: int
    messages: Annotated[list[dict[str, Any]], operator.add]
    commit: str  # the working copy's commit after the last step
    turns: NotRequired[int]  # model turns in the current pass of the loop
    cut_off: NotRequired[int]  # model turns in a row that hit the output limit
    claim: NotRequired[Claim | None]  # how the current pass ended
    tries: NotRequired[int]  # Specify: tries used in this run
    attempts: NotRequired[int]  # Implement: the ticket's attempts used
    tested: NotRequired[Annotated[list[AcceptanceTestRun], operator.add]]  # Specify
    last_verify: NotRequired[dict[str, Any] | None]  # Implement: the latest verify result
    outcome: NotRequired[Outcome | None]


@dataclass(frozen=True)
class StageContext:
    ticket_id: int
    gateway: ModelGateway
    sessions: async_sessionmaker[AsyncSession]  # for timeline events
    backend: SandboxBackend
    copy: WorkingCopy
    # Started by the worker with the stage's write policy. None while `verify` runs:
    # verify starts its own read-only sandboxes, and the stage's must not be running on
    # the same working copy then (its node_modules volume is mounted inside it).
    sandbox: StageSandbox | None
    # The stage's instructions and the repository overview, the cached prefix.
    system: str | Sequence[TextBlockParam]
    limits: ToolLimits
    turn_limit: int
    specify_try_limit: int = 3
    attempt_limit: int = 3  # the owner's setting (7.9)
    frozen_test: FrozenTest | None = None  # Implement: the frozen acceptance test
    effort: Effort | None = None  # None: the model's default

    def require_sandbox(self) -> StageSandbox:
        if self.sandbox is None:
            raise RuntimeError("this node needs the stage's sandbox, and none is running")
        return self.sandbox


def thread_id(ticket_id: int, stage: str, run: int) -> str:
    """A stage run's checkpoint thread, for example `ticket-42-implement-2` (4.2)."""
    return f"ticket-{ticket_id}-{stage}-{run}"
