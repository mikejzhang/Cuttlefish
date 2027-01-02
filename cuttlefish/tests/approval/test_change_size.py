"""The change's size, recorded when a ticket reaches *Preview ready* (task 4.5, interface
H): an owner-visible `change_size` event in the same transaction as the move, marked
large on one side of the owner's threshold and not on the other."""

import pytest

from cuttlefish.db.models import Visibility
from cuttlefish.lifecycle.states import State
from cuttlefish.sandbox import open_working_copy
from cuttlefish.worker.agent import CHANGE_SIZE_EVENT, agent_step
from tests.approval.conftest import Sessions, events, load, set_owner
from tests.worker.conftest import MakeDeps
from tests.worker.test_agent import FINISH_FIX, FIX, SPECIFY_REPLIES
from tests.worker.test_agent import queued as queued

S = State


async def to_preview_ready(make_deps: MakeDeps, sessions: Sessions, ticket_id: int) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": [FIX, FINISH_FIX]})
    assert await agent_step(deps)  # Specify
    assert await agent_step(deps)  # Implement and verify
    assert (await load(sessions, ticket_id)).state is S.PREVIEW_READY


async def test_the_size_leaves_out_the_acceptance_test(
    make_deps: MakeDeps, session_factory: Sessions, queued: int
) -> None:
    await to_preview_ready(make_deps, session_factory, queued)

    [size] = await events(session_factory, queued, CHANGE_SIZE_EVENT)
    assert size.visibility is Visibility.OWNER
    # FIX changes one line of src/app.ts; the acceptance test Specify wrote isn't counted.
    assert (size.data["files_changed"], size.data["lines_changed"]) == (1, 2)
    assert size.data["large"] is False
    assert size.data["commit"] == await (await open_working_copy(queued)).head()
    assert (size.data["large_change_files"], size.data["large_change_lines"]) == (5, 150)


@pytest.mark.parametrize(
    ("files", "lines", "large"),
    [(1, 2, False), (1, 1, True), (0, 150, True)],
    ids=["at the threshold", "one line over", "one file over"],
)
async def test_the_mark_follows_the_owners_threshold(
    make_deps: MakeDeps,
    session_factory: Sessions,
    queued: int,
    files: int,
    lines: int,
    large: bool,
) -> None:
    await set_owner(session_factory, large_change_files=files, large_change_lines=lines)

    await to_preview_ready(make_deps, session_factory, queued)

    [size] = await events(session_factory, queued, CHANGE_SIZE_EVENT)
    assert size.data["large"] is large
    assert ("review it carefully" in size.message) is large


async def test_no_size_is_recorded_for_other_outcomes(
    make_deps: MakeDeps, session_factory: Sessions, queued: int
) -> None:
    deps, _ = make_deps({"specify": SPECIFY_REPLIES, "implement": []})
    assert await agent_step(deps)  # Specify only: Implementing, no verified change yet
    assert (await load(session_factory, queued)).state is S.IMPLEMENTING
    assert await events(session_factory, queued, CHANGE_SIZE_EVENT) == []
