"""The control (spec 10): one model call with the report and the code, asking for a fix.

It answers one question: does Cuttlefish's pipeline beat simply asking a model? So it
gets no tools, no acceptance-test step and no second try. The call goes through the
model gateway like every other (ARCHITECTURE.md 11), on a ticket of its own in the eval
database, so its cost is recorded and capped the same way. That ticket never enters the
pipeline: it is created while the worker is stopped and cancelled straight after.

The answer is full replacement contents for the files it changes. Only paths the target
app's rules let the agent edit are applied; others are noted and ignored, so the
control is held to the same protected paths as Cuttlefish.
"""

import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from anthropic.types import Message
from pydantic import BaseModel, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.db.models import Ticket
from cuttlefish.gateway import BudgetExceeded, ModelGateway, ModelRequest, ticket_spend
from cuttlefish.lifecycle.states import Actor, State
from cuttlefish.lifecycle.transitions import create_ticket, transition
from cuttlefish.request_types import RequestType
from cuttlefish.sandbox.git import git
from cuttlefish.target_app import InvalidPath, PathRules, normalise_path

STAGE = "control"
MAX_FILE_BYTES = 100_000  # larger files (lockfiles, images) are left out of the prompt

SYSTEM = (
    "You fix bugs in a web application. You are given a bug report written by a user "
    "and the application's source files. Reply with the complete new contents of each "
    "file you change, and nothing else. Change as little as you can."
)

ANSWER_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {
        "files": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["path", "content"],
                "additionalProperties": False,
            },
        },
        "summary": {"type": "string"},
    },
    "required": ["files", "summary"],
    "additionalProperties": False,
}


class _File(BaseModel):
    path: str
    content: str


class _Answer(BaseModel):
    files: list[_File]
    summary: str


@dataclass(frozen=True)
class ControlFix:
    """What the control did: its commit if it changed anything, and its cost."""

    commit: str | None
    cost_usd: Decimal
    note: str


async def run_control(
    gateway: ModelGateway,
    sessions: async_sessionmaker[AsyncSession],
    *,
    request_type: RequestType,
    report: Mapping[str, str],
    repo: Path,
    buggy: str,
    rules: PathRules,
    branch: str,
    spend_limit_usd: Decimal,
) -> ControlFix:
    """Ask for a fix of the code at `buggy` in `repo`, and commit it on `branch`. The
    call is held to `spend_limit_usd`, the control ticket's own limit."""
    async with sessions() as session, session.begin():
        ticket = await create_ticket(session, request_type, report, "Control run (evaluation only)")
        ticket.spend_limit_usd = spend_limit_usd
    try:
        files = await _editable_files(repo, buggy, rules)
        try:
            message = await gateway.call(ticket.id, STAGE, _request(report, files))
        except BudgetExceeded as error:
            return ControlFix(None, await _spend(sessions, ticket.id), f"not called: {error}")
        try:
            answer = _answer(message)
        except ValueError as error:
            return ControlFix(None, await _spend(sessions, ticket.id), f"unusable answer: {error}")
        commit, note = await _apply(repo, buggy, branch, rules, answer)
        return ControlFix(commit, await _spend(sessions, ticket.id), note)
    finally:
        async with sessions() as session, session.begin():
            stored = await session.get_one(Ticket, ticket.id)
            await transition(session, stored, State.CANCELLED, "Control run finished", Actor.OWNER)


def _request(report: Mapping[str, str], files: Mapping[str, str]) -> ModelRequest:
    sources = "\n\n".join(
        f'<file path="{path}">\n{content}\n</file>' for path, content in sorted(files.items())
    )
    text = (
        f"<report>\n{json.dumps(dict(report), indent=2, ensure_ascii=False)}\n</report>\n\n"
        f"The files you may change:\n\n{sources}"
    )
    return ModelRequest(
        messages=[{"role": "user", "content": text}],
        system=SYSTEM,
        output_config={"format": {"type": "json_schema", "schema": ANSWER_SCHEMA}},
    )


def _answer(message: Message) -> _Answer:
    if message.stop_reason not in ("end_turn", "stop_sequence"):
        raise ValueError(f"the model stopped with {message.stop_reason!r}")
    text = "".join(block.text for block in message.content if block.type == "text")
    try:
        return _Answer.model_validate_json(text)
    except ValidationError as error:
        raise ValueError(str(error).splitlines()[0]) from error


async def _editable_files(repo: Path, commit: str, rules: PathRules) -> dict[str, str]:
    """The editable text files at `commit`, by path."""
    listing = await git("ls-tree", "-r", "-z", "--name-only", commit, cwd=repo)
    files: dict[str, str] = {}
    for path in filter(None, listing.split("\0")):
        if not rules.is_editable(path):
            continue
        size = int((await git("cat-file", "-s", f"{commit}:{path}", cwd=repo)).strip())
        if size > MAX_FILE_BYTES:
            continue
        try:
            files[path] = await git("show", f"{commit}:{path}", cwd=repo)
        except UnicodeDecodeError:
            continue  # a binary file
    return files


async def _apply(
    repo: Path, buggy: str, branch: str, rules: PathRules, answer: _Answer
) -> tuple[str | None, str]:
    await git("checkout", "--quiet", "-B", branch, buggy, cwd=repo)
    applied: list[str] = []
    refused: list[str] = []
    for file in answer.files:
        path = _allowed_path(repo, rules, file.path)
        if path is None:
            refused.append(file.path)
            continue
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file.content, encoding="utf-8")
        applied.append(path)
    note = f"changed {len(applied)} file(s)"
    if refused:
        note += f"; ignored paths it may not change: {', '.join(refused)}"
    if not applied:
        return None, note
    await git("add", "--", *applied, cwd=repo)
    await git("commit", "--quiet", "--allow-empty", "-m", "Control fix", cwd=repo)
    return (await git("rev-parse", "HEAD", cwd=repo)).strip(), note


def _allowed_path(repo: Path, rules: PathRules, path: str) -> str | None:
    """`path`, normalised, if the control may write it: editable under the target app's
    rules and, once resolved, still inside the repository. This runs on the host, not
    in a sandbox, so a symlink out of the repository must not be followed."""
    try:
        path = normalise_path(path)
    except InvalidPath:
        return None
    if not rules.is_editable(path):
        return None
    root = repo.resolve()
    if not (repo / path).resolve().is_relative_to(root):
        return None
    return path


async def _spend(sessions: async_sessionmaker[AsyncSession], ticket_id: int) -> Decimal:
    async with sessions() as session:
        return await ticket_spend(session, ticket_id)
