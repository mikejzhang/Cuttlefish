"""Re-verifying an approved change on the latest code (spec 7.7, interface J).

Approval may come days after the preview, and other changes may have merged since. So
before the pull request, the worker moves the change onto the latest code and runs
every check in 7.5 again with `verify()`, the same plain code Implement uses:

1. **Save the change**, once per re-verify run: the verified commit (`HEAD`, interface I)
   and the base it was made on go into refs under `refs/cuttlefish/reverify-<run>/`.
2. **Fetch** `HEAD` of `CUTTLEFISH_TARGET_APP_SOURCE`, which is the API's mirror in
   deployment, so the worker never talks to GitHub (ARCHITECTURE.md 6).
3. **Rebase**: the working copy is reset to the latest code and the saved change, as one
   diff, is applied with a three-way merge and committed. The ticket's base commit moves
   to the latest code either way, so verify's first check runs there: the frozen
   acceptance test must still fail on the latest code.
4. **Check** with `verify()`, then one outcome:
   - everything passes: the `approved_changes` row and the move to *Approved*, in one
     transaction;
   - the rebase conflicts: *Queued, to implement*, on the latest code with only the
     frozen test, the conflicting files named in the reason (interface A');
   - a check fails: *Queued, to implement*, keeping the rebased change so the agent can
     fix what broke, the failed checks named in the reason;
   - the frozen test no longer fails on the latest code (the bug seems fixed already),
     or the latest code no longer allows it: *Needs owner*, with that as the evidence
     (7.4a), since implementing again could never pass.

There is no LangGraph graph: each step can be repeated, so after a crash, a pause or a
shutdown the run simply starts again from the saved change. The pause flag, the
shutdown signal and the ticket's state are checked between steps (7.9). If a step keeps
raising, the system-fault watch fails the ticket (`worker/faults.py`).
"""

import logging
from typing import TYPE_CHECKING, Any

from opentelemetry.context import Context
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from cuttlefish.changes import change_size, is_large
from cuttlefish.db.models import ApprovedChange, Ticket, TicketTransition, Visibility
from cuttlefish.lifecycle.settings import load_owner_settings
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from cuttlefish.sandbox import (
    FAILS_ON_ORIGINAL,
    FULL_SUITE,
    LINT_AND_TYPECHECK,
    PASSES_WITH_CHANGE,
    FrozenTest,
    VerifyResult,
    WorkingCopy,
)
from cuttlefish.sandbox.git import GitError, git, git_bytes
from cuttlefish.sandbox.verify import write_frozen_test
from cuttlefish.sandbox.working_copy import BASE_REF
from cuttlefish.target_app import TargetAppConfigError
from cuttlefish.tracing import get_tracer, record_step

if TYPE_CHECKING:
    from cuttlefish.worker.agent import WorkerDeps

__all__ = ["APPROVED_REASON", "STAGE", "run_reverify"]

logger = logging.getLogger(__name__)

STAGE = "re_verify"
APPROVED_REASON = "Every check passed again on the latest code. A pull request will be opened."

# As the requester reads them, and the next Implement run is told (interface A').
CHECK_NAMES = {
    FAILS_ON_ORIGINAL: "the acceptance test failing on the original code",
    PASSES_WITH_CHANGE: "the acceptance test passing with the change",
    FULL_SUITE: "the full test suite",
    LINT_AND_TYPECHECK: "lint and type checks",
}
OUTPUT_CHARS = 4_000  # of each failed check's output kept for the owner


async def run_reverify(deps: WorkerDeps, ticket_id: int) -> None:
    """Re-verify the ticket's approved change on the latest code, ending in one
    transition, or stopping early (paused, shutting down, or moved on) to run again."""
    from cuttlefish.worker.agent import frozen_test  # agent imports this module

    async with deps.sessions() as session:
        ticket = await session.get_one(Ticket, ticket_id)
        if ticket.state is not State.RE_VERIFYING:
            return
        run = await _run_number(session, ticket_id)
        frozen = await frozen_test(session, ticket_id)
    if frozen is None:
        raise RuntimeError(f"Ticket {ticket_id} is re-verifying without a frozen test")

    attributes = {
        "cuttlefish.ticket_id": ticket_id,
        "cuttlefish.stage": STAGE,
        "cuttlefish.run": run,
    }
    # An empty context: the run is always the root of a new trace, like a stage run.
    with get_tracer().start_as_current_span(
        f"stage {STAGE}", context=Context(), attributes=attributes
    ):
        await _reverify(deps, ticket_id, run, frozen)


async def _reverify(deps: WorkerDeps, ticket_id: int, run: int, frozen: FrozenTest) -> None:
    copy = await deps.backend.open_working_copy(ticket_id)
    old_base, change = await _save_change(copy, run)

    if await _should_stop(deps, ticket_id):
        return
    source = deps.settings.target_app_source
    if source is None:
        raise RuntimeError("CUTTLEFISH_TARGET_APP_SOURCE is not set")
    new_base = await _fetch_latest(copy, source)
    conflicts = await _rebase(copy, old_base, change, new_base)
    copy = await _move_base(deps, ticket_id, copy, new_base)
    logger.info(
        "Ticket %s: re-verifying on %s%s",
        ticket_id, new_base[:12], f", conflicts in {conflicts}" if conflicts else "",
    )  # fmt: skip

    if conflicts:
        await _start_over(copy, frozen)
        await _queue_implement(
            deps,
            ticket_id,
            "The fix conflicts with changes made to the app since it was tested, in "
            f"{_join(conflicts)}. It will be made again on the latest code.",
            {"base_commit": new_base, "conflicts": conflicts, "previous_change": change},
        )
        return

    problem = await _frozen_test_problem(copy, frozen)
    if problem is not None:
        await _needs_owner(deps, ticket_id, {"reason": problem, "base_commit": new_base})
        return

    if await _should_stop(deps, ticket_id):
        return
    result = await deps.backend.verify(copy, frozen)
    if result.passed:
        await _approve(deps, ticket_id, copy, result)
    elif not result.check(FAILS_ON_ORIGINAL).passed:
        evidence = {
            "reason": "The acceptance test no longer fails on the latest code: the bug may "
            "have been fixed by another change.",
            "base_commit": new_base,
            "output": result.check(FAILS_ON_ORIGINAL).output[-OUTPUT_CHARS:],
        }
        await _needs_owner(deps, ticket_id, evidence)
    else:
        failed = [CHECK_NAMES[check.name] for check in result.checks if not check.passed]
        if result.protected_paths_changed:
            failed.append("protected files changed: " + ", ".join(result.protected_paths_changed))
        await _queue_implement(
            deps,
            ticket_id,
            f"Re-checking the fix on the latest code failed: {_join(failed)}.",
            {"base_commit": new_base, "checks": _check_details(result)},
        )


async def _run_number(session: AsyncSession, ticket_id: int) -> int:
    """How many times the ticket has entered *Re-verifying*, counting this run."""
    count = await session.scalar(
        select(func.count()).where(
            TicketTransition.ticket_id == ticket_id,
            TicketTransition.to_state == State.RE_VERIFYING,
        )
    )
    return max(1, count or 0)


async def _save_change(copy: WorkingCopy, run: int) -> tuple[str, str]:
    """The base the change was verified on, and the verified commit, saved the first
    time this run starts, so a repeated run starts from them and not from a
    half-rebased working copy."""
    base_ref = f"refs/cuttlefish/reverify-{run}/base"
    change_ref = f"refs/cuttlefish/reverify-{run}/change"
    if not await _ref_exists(copy, change_ref):
        await git("update-ref", base_ref, copy.base_commit, cwd=copy.path)
        await git("update-ref", change_ref, await copy.head(), cwd=copy.path)
    return await _resolve(copy, base_ref), await _resolve(copy, change_ref)


async def _fetch_latest(copy: WorkingCopy, source: str) -> str:
    """Fetch the source's `HEAD` (its default branch) and return its commit."""
    if source.startswith("-"):
        raise ValueError(f"Invalid CUTTLEFISH_TARGET_APP_SOURCE {source!r}")
    await git("fetch", "--quiet", "--no-tags", "--", source, "HEAD", cwd=copy.path)
    return await _resolve(copy, "FETCH_HEAD")


async def _rebase(copy: WorkingCopy, old_base: str, change: str, new_base: str) -> list[str]:
    """Put the change on `new_base` as one commit. Returns the conflicting files, with
    the working copy reset to `new_base`, or an empty list on success."""
    diff = await git_bytes("diff", "--binary", old_base, change, cwd=copy.path)
    await copy.reset_to(new_base)
    if not diff.strip():
        return []
    try:
        await git("apply", "--3way", "--index", "--whitespace=nowarn", cwd=copy.path, input=diff)
    except GitError as error:
        conflicts = await _conflicting_files(copy, old_base, change, new_base)
        logger.info("Rebase onto %s failed: %s", new_base[:12], error.stderr.strip())
        await copy.reset_to(new_base)
        return conflicts
    await copy.commit(f"The approved change, on {new_base[:12]}")
    return []


async def _conflicting_files(
    copy: WorkingCopy, old_base: str, change: str, new_base: str
) -> list[str]:
    """The files a failed three-way apply left unmerged, or, if it stopped before
    merging (a file deleted upstream), the files both sides changed."""
    unmerged = await git("diff", "--name-only", "-z", "--diff-filter=U", cwd=copy.path)
    names = sorted({name for name in unmerged.split("\0") if name})
    if names:
        return names
    ours = await git("diff", "--name-only", "-z", old_base, change, cwd=copy.path)
    theirs = await git("diff", "--name-only", "-z", old_base, new_base, cwd=copy.path)
    both = {name for name in ours.split("\0") if name} & set(theirs.split("\0"))
    return sorted(both) or ["files the change could not be applied to"]


async def _move_base(
    deps: WorkerDeps, ticket_id: int, copy: WorkingCopy, new_base: str
) -> WorkingCopy:
    """The latest code becomes the ticket's base commit: in the working copy, where
    verify and the next Implement run read it, and on the ticket."""
    await git("update-ref", BASE_REF, new_base, cwd=copy.path)
    async with deps.sessions() as session, session.begin():
        await session.execute(
            update(Ticket).where(Ticket.id == ticket_id).values(base_commit=new_base)
        )
    return WorkingCopy(path=copy.path, base_commit=new_base)


async def _start_over(copy: WorkingCopy, frozen: FrozenTest) -> None:
    """The working copy as Specify leaves it, on the latest code: only the frozen test."""
    await copy.reset_to(copy.base_commit)
    await write_frozen_test(copy.path, frozen)
    await copy.commit("The frozen acceptance test, on the latest code")


async def _frozen_test_problem(copy: WorkingCopy, frozen: FrozenTest) -> str | None:
    """Why the latest code no longer allows the frozen test, if it doesn't: its
    configuration can't be read, or the test is outside the acceptance tests folder."""
    try:
        config = await copy.config()
    except (TargetAppConfigError, GitError) as error:
        return f"The app's .cuttlefish.yml on the latest code can't be read: {error}"
    if not config.rules.in_acceptance_tests_dir(frozen.path):
        return (
            f"The acceptance test {frozen.path} is no longer in the acceptance tests folder, "
            f"{config.rules.acceptance_tests_dir}, on the latest code."
        )
    return None


async def _approve(
    deps: WorkerDeps, ticket_id: int, copy: WorkingCopy, result: VerifyResult
) -> None:
    """The approved change and the move to *Approved*, in one transaction."""
    head = await copy.head()
    rules = (await copy.config()).rules
    size = await change_size(copy.path, copy.base_commit, head, exclude=rules.acceptance_tests_dir)
    diff = await git_bytes("diff", "--binary", copy.base_commit, head, cwd=copy.path)
    async with deps.sessions() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        if ticket.state is not State.RE_VERIFYING:
            logger.info("Ticket %s left Re-verifying before it was approved", ticket_id)
            return
        large = is_large(size, await load_owner_settings(session))
        session.add(
            ApprovedChange(
                ticket_id=ticket_id,
                base_commit=copy.base_commit,
                diff=diff,
                files_changed=size.files,
                lines_changed=size.lines,
                large=large,
                summary=await _summary(session, ticket_id),
            )
        )
        await transition(session, ticket, State.APPROVED, APPROVED_REASON, Actor.SYSTEM)
        data = {
            "base_commit": copy.base_commit,
            "files_changed": size.files,
            "lines_changed": size.lines,
            "large": large,
            "checks": _check_details(result),
        }
        message = (
            f"Re-verified on {copy.base_commit[:12]}: "
            f"{size.files} files and {size.lines} lines changed"
        )
        with record_step(session, ticket_id, "re_verified", message, Visibility.OWNER, data):
            pass


async def _summary(session: AsyncSession, ticket_id: int) -> str:
    """The plain-language summary of the cause and the change: the reason Implement
    gave when the ticket reached *Preview ready*."""
    reason = await session.scalar(
        select(TicketTransition.reason)
        .where(
            TicketTransition.ticket_id == ticket_id,
            TicketTransition.to_state == State.PREVIEW_READY,
        )
        .order_by(TicketTransition.id.desc())
        .limit(1)
    )
    return reason or ""


async def _queue_implement(
    deps: WorkerDeps, ticket_id: int, reason: str, details: dict[str, Any]
) -> None:
    async with deps.sessions() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        if ticket.state is not State.RE_VERIFYING:
            return
        await transition(
            session, ticket, State.QUEUED, reason, Actor.SYSTEM, queued_for=Stage.IMPLEMENT
        )
        with record_step(session, ticket_id, "re_verify_failed", reason, Visibility.OWNER, details):
            pass


async def _needs_owner(deps: WorkerDeps, ticket_id: int, evidence: dict[str, Any]) -> None:
    from cuttlefish.worker.agent import NEEDS_OWNER_REASON

    async with deps.sessions() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        if ticket.state is not State.RE_VERIFYING:
            return
        await transition(session, ticket, State.NEEDS_OWNER, NEEDS_OWNER_REASON, Actor.SYSTEM)
        with record_step(
            session, ticket_id, "needs_owner", evidence["reason"], Visibility.OWNER, evidence
        ):
            pass


async def _should_stop(deps: WorkerDeps, ticket_id: int) -> bool:
    if deps.stop.is_set():
        return True
    async with deps.sessions() as session:
        paused = (await load_owner_settings(session)).paused
        state = await session.scalar(select(Ticket.state).where(Ticket.id == ticket_id))
    return paused or state is not State.RE_VERIFYING


def _check_details(result: VerifyResult) -> list[dict[str, Any]]:
    return [
        {"name": check.name, "passed": check.passed}
        | ({} if check.passed else {"output": check.output[-OUTPUT_CHARS:]})
        for check in result.checks
    ]


def _join(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


async def _ref_exists(copy: WorkingCopy, ref: str) -> bool:
    try:
        await git("rev-parse", "--verify", "--quiet", ref, cwd=copy.path)
    except GitError:
        return False
    return True


async def _resolve(copy: WorkingCopy, ref: str) -> str:
    return (await git("rev-parse", "--verify", f"{ref}^{{commit}}", cwd=copy.path)).strip()
