"""Filing reports and following tickets, as a requester and as the owner."""

from decimal import Decimal
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from cuttlefish.api.routes.tickets import state_label
from cuttlefish.config import Settings
from cuttlefish.db.models import (
    ModelCall,
    Rejection,
    RejectionStatus,
    Screenshot,
    Ticket,
    TimelineEvent,
    User,
    Visibility,
)
from cuttlefish.lifecycle.states import Actor, Stage, State
from cuttlefish.lifecycle.transitions import transition
from tests.api.conftest import OWNER_ID, sign_in

REPORT = {
    "title": "Saving a task loses its due date",
    "steps_to_reproduce": "1. Open a task\n2. Set a due date\n3. Save",
    "expected_result": "The due date is kept",
    "actual_result": "The due date is empty after saving",
    "page_url": "https://app.example.org/tasks/12",
}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


async def file_report(
    client: AsyncClient,
    fields: dict[str, str] | None = None,
    files: dict[str, Any] | None = None,
) -> Any:
    data = REPORT if fields is None else fields
    return await client.post("/api/tickets", data=data, files=files)


async def _ticket(session_factory: async_sessionmaker[AsyncSession], ticket_id: int) -> Ticket:
    async with session_factory() as session:
        ticket = await session.get(Ticket, ticket_id)
        assert ticket is not None
        return ticket


# Request types


async def test_request_type_gives_the_form_fields(requester: AsyncClient) -> None:
    response = await requester.get("/api/request-types/bug")
    assert response.status_code == 200
    body = response.json()
    assert body["name"] == "bug"
    assert "triage_rules" not in body
    assert [field["name"] for field in body["fields"]] == [
        "title",
        "steps_to_reproduce",
        "expected_result",
        "actual_result",
        "page_url",
        "screenshot",
    ]
    assert body["fields"][5] == {
        "name": "screenshot",
        "label": "Screenshot",
        "kind": "image",
        "required": False,
    }


async def test_unknown_request_type_is_404(requester: AsyncClient) -> None:
    assert (await requester.get("/api/request-types/feature")).status_code == 404


async def test_signed_out_requests_are_401(client: AsyncClient) -> None:
    assert (await client.get("/api/request-types/bug")).status_code == 401
    assert (await client.get("/api/tickets")).status_code == 401
    assert (await file_report(client)).status_code == 401


# Filing a report


async def test_a_report_creates_a_received_ticket_with_its_requester(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    response = await file_report(requester)

    assert response.status_code == 201
    ticket = await _ticket(session_factory, response.json()["id"])
    assert ticket.state is State.RECEIVED
    assert ticket.intake == REPORT
    async with session_factory() as session:
        user = await session.scalar(select(User).where(User.external_id == "requester-1"))
    assert user is not None
    assert ticket.requester_id == user.id


async def test_a_missing_field_is_named_in_the_error(requester: AsyncClient) -> None:
    fields = {**REPORT, "expected_result": "  "}
    del fields["page_url"]

    response = await file_report(requester, fields)

    assert response.status_code == 422
    assert response.json() == {
        "errors": [
            {"field": "expected_result", "message": "Expected result is required"},
            {"field": "page_url", "message": "Page or URL is required"},
        ]
    }


async def test_an_unknown_field_is_refused(requester: AsyncClient) -> None:
    response = await file_report(requester, {**REPORT, "severity": "high"})
    assert response.status_code == 422
    assert response.json()["errors"][0]["field"] == "severity"


async def test_a_report_for_an_unknown_type_is_404(requester: AsyncClient) -> None:
    response = await requester.post("/api/tickets?type=feature", data=REPORT)
    assert response.status_code == 404


async def test_personal_data_in_a_report_is_stored_redacted(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    fields = {
        **REPORT,
        "steps_to_reproduce": "Log in as Ada Lovelace (ada@example.com), open a task, save",
        "actual_result": "An email went to grace@example.com instead",
    }

    response = await file_report(requester, fields)

    ticket = await _ticket(session_factory, response.json()["id"])
    assert ticket.intake["steps_to_reproduce"] == (
        "Log in as <PERSON> (<EMAIL_ADDRESS>), open a task, save"
    )
    assert ticket.intake["actual_result"] == "An email went to <EMAIL_ADDRESS> instead"
    assert ticket.intake["page_url"] == REPORT["page_url"]
    stored = repr(ticket.intake)
    assert "Ada" not in stored
    assert "example.com)" not in stored


async def test_a_screenshot_is_stored_as_is(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    response = await file_report(requester, files={"screenshot": ("shot.png", PNG, "image/png")})

    assert response.status_code == 201
    ticket_id = response.json()["id"]
    async with session_factory() as session:
        [shot] = await session.scalars(select(Screenshot).where(Screenshot.ticket_id == ticket_id))
        assert (shot.content_type, shot.size_bytes) == ("image/png", len(PNG))
    assert "screenshot" not in (await _ticket(session_factory, ticket_id)).intake


async def test_an_empty_file_input_counts_as_no_screenshot(requester: AsyncClient) -> None:
    response = await file_report(
        requester, files={"screenshot": ("", b"", "application/octet-stream")}
    )
    assert response.status_code == 201


@pytest.mark.parametrize(
    ("upload", "message"),
    [
        (("page.html", b"<html><script>alert(1)</script>", "image/png"), "PNG, JPEG or WebP"),
        (("big.png", PNG + b"\x00" * 2048, "image/png"), "at most"),
    ],
    ids=["not an image", "too large"],
)
async def test_a_bad_screenshot_is_refused(
    requester: AsyncClient, settings: Settings, upload: tuple[str, bytes, str], message: str
) -> None:
    settings.screenshot_max_bytes = 1024
    response = await file_report(requester, files={"screenshot": upload})
    assert response.status_code == 422
    [error] = response.json()["errors"]
    assert error["field"] == "screenshot"
    assert message in error["message"]


async def test_a_screenshot_sent_as_text_is_refused(requester: AsyncClient) -> None:
    response = await file_report(requester, {**REPORT, "screenshot": "shot.png"})
    assert response.status_code == 422
    assert response.json()["errors"] == [
        {"field": "screenshot", "message": "Screenshot must be an image file"}
    ]


# Listing


async def test_everyone_sees_every_ticket_newest_first(client: AsyncClient) -> None:
    await sign_in(client, sub="requester-1")
    first = (await file_report(client)).json()["id"]
    await sign_in(client, sub="requester-2", name="Grace Hopper")
    second = (await file_report(client, {**REPORT, "title": "Other"})).json()["id"]

    tickets = (await client.get("/api/tickets")).json()

    assert [ticket["id"] for ticket in tickets] == [second, first]
    assert [ticket["mine"] for ticket in tickets] == [True, False]
    assert tickets[1]["title"] == REPORT["title"]
    assert tickets[1]["state_label"] == "Received"
    assert all(ticket["requester_name"] is None for ticket in tickets)
    assert all(ticket["system_fault"] is None for ticket in tickets)  # owner only
    assert all(ticket["comment_to_review"] is None for ticket in tickets)  # owner only


async def test_the_owner_sees_who_filed_each_ticket(client: AsyncClient) -> None:
    await sign_in(client, sub="requester-1", name="Rita Requester")
    await file_report(client)
    await sign_in(client, sub=OWNER_ID)

    [ticket] = (await client.get("/api/tickets")).json()
    assert ticket["requester_name"] == "Rita Requester"


async def test_tickets_filter_by_state_and_type(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    received = (await file_report(requester)).json()["id"]
    triaging = (await file_report(requester)).json()["id"]
    async with session_factory() as session, session.begin():
        await transition(
            session, await _ticket(session_factory, triaging), State.TRIAGING, "test", Actor.SYSTEM
        )

    async def ids(query: str) -> list[int]:
        return [ticket["id"] for ticket in (await requester.get(f"/api/tickets?{query}")).json()]

    assert await ids("state=received") == [received]
    assert await ids("state=received&state=triaging") == [triaging, received]
    assert await ids("type=bug") == [triaging, received]
    assert await ids("type=feature") == []
    assert (await requester.get("/api/tickets?state=nonsense")).status_code == 422


async def _reject(
    session_factory: async_sessionmaker[AsyncSession], ticket_id: int, status: RejectionStatus
) -> None:
    """A rejection comment by the ticket's requester, already at `status`."""
    async with session_factory() as session, session.begin():
        ticket = await session.get_one(Ticket, ticket_id)
        assert ticket.requester_id is not None
        session.add(
            Rejection(
                ticket_id=ticket_id,
                author_id=ticket.requester_id,
                actor=Actor.REQUESTER,
                from_state=ticket.state,
                comment="This isn't what I asked for",
                status=status,
            )
        )


async def test_the_owner_sees_and_filters_comments_to_review(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(client, sub="requester-1")
    plain = (await file_report(client)).json()["id"]
    settled = (await file_report(client)).json()["id"]
    flagged = (await file_report(client)).json()["id"]
    await _reject(session_factory, settled, RejectionStatus.DISMISSED)
    await _reject(session_factory, flagged, RejectionStatus.FLAGGED)
    await sign_in(client, sub=OWNER_ID)

    tickets = (await client.get("/api/tickets")).json()
    assert {ticket["id"]: ticket["comment_to_review"] for ticket in tickets} == {
        plain: False,
        settled: False,
        flagged: True,
    }

    filtered = (await client.get("/api/tickets?comment_to_review=true")).json()
    assert [ticket["id"] for ticket in filtered] == [flagged]
    combined = await client.get("/api/tickets?comment_to_review=true&state=failed")
    assert combined.json() == []


async def test_only_the_owner_filters_by_comments_to_review(requester: AsyncClient) -> None:
    await file_report(requester)

    response = await requester.get("/api/tickets?comment_to_review=true")

    assert response.status_code == 403
    assert len((await requester.get("/api/tickets?comment_to_review=false")).json()) == 1


# A ticket's page


async def _ticket_with_owner_detail(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> int:
    """A report with a screenshot, an owner-only event, a requester event and some spend."""
    response = await file_report(client, files={"screenshot": ("shot.png", PNG, "image/png")})
    ticket_id = response.json()["id"]
    async with session_factory() as session, session.begin():
        session.add_all(
            [
                TimelineEvent(
                    ticket_id=ticket_id,
                    kind="tool_run",
                    visibility=Visibility.OWNER,
                    message="Read src/tasks.ts",
                    data={"path": "src/tasks.ts"},
                ),
                TimelineEvent(
                    ticket_id=ticket_id,
                    kind="something_new",
                    visibility=Visibility.REQUESTER,
                    message="A step the portal has never seen",
                    data={"detail": "owner eyes only"},
                ),
                ModelCall(
                    ticket_id=ticket_id,
                    stage="triage",
                    model="fake",
                    input_tokens=100,
                    output_tokens=10,
                    cost_usd=Decimal("0.0125"),
                    duration_ms=5,
                ),
            ]
        )
    return ticket_id


async def test_a_requester_sees_a_simplified_ticket(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(client, sub="requester-1")
    ticket_id = await _ticket_with_owner_detail(client, session_factory)

    response = await client.get(f"/api/tickets/{ticket_id}")

    assert response.status_code == 200
    body = response.json()
    assert body["state_label"] == "Received"
    assert body["mine"] is True
    assert [field["label"] for field in body["fields"]] == [
        "Title",
        "Steps to reproduce",
        "Expected result",
        "Actual result",
        "Page or URL",
    ]
    assert [event["kind"] for event in body["timeline"]] == ["state_changed", "something_new"]
    assert all(event["visibility"] == "requester" for event in body["timeline"])
    assert all(event["data"] is None for event in body["timeline"])
    assert (body["requester"], body["cost"], body["screenshot_ids"]) == (None, None, None)
    assert "owner eyes only" not in response.text
    assert "src/tasks.ts" not in response.text


async def test_the_owner_sees_the_full_ticket(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(client, sub="requester-1", name="Rita Requester", email="rita@example.com")
    ticket_id = await _ticket_with_owner_detail(client, session_factory)
    await sign_in(client, sub=OWNER_ID)

    body = (await client.get(f"/api/tickets/{ticket_id}")).json()

    assert body["mine"] is False
    assert [event["kind"] for event in body["timeline"]] == [
        "state_changed",
        "tool_run",
        "something_new",
    ]
    assert body["timeline"][1]["data"] == {"path": "src/tasks.ts"}
    assert body["requester"] == {"name": "Rita Requester", "email": "rita@example.com"}
    assert Decimal(body["cost"]["spent_usd"]) == Decimal("0.0125")
    assert Decimal(body["cost"]["limit_usd"]) == Decimal("2")
    [screenshot_id] = body["screenshot_ids"]

    shot = await client.get(f"/api/tickets/{ticket_id}/screenshots/{screenshot_id}")
    assert shot.status_code == 200
    assert shot.content == PNG
    assert shot.headers["content-type"] == "image/png"
    assert shot.headers["x-content-type-options"] == "nosniff"


async def test_a_requester_cannot_fetch_a_screenshot(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(client, sub="requester-1")
    ticket_id = await _ticket_with_owner_detail(client, session_factory)
    async with session_factory() as session:
        screenshot_id = await session.scalar(select(Screenshot.id))

    response = await client.get(f"/api/tickets/{ticket_id}/screenshots/{screenshot_id}")

    assert response.status_code == 403
    assert PNG not in response.content


async def test_a_screenshot_is_found_only_under_its_own_ticket(
    client: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    await sign_in(client, sub=OWNER_ID)
    ticket_id = await _ticket_with_owner_detail(client, session_factory)
    other = (await file_report(client)).json()["id"]
    async with session_factory() as session:
        screenshot_id = await session.scalar(select(Screenshot.id))

    assert (
        await client.get(f"/api/tickets/{ticket_id}/screenshots/{screenshot_id}")
    ).status_code == 200
    assert (
        await client.get(f"/api/tickets/{other}/screenshots/{screenshot_id}")
    ).status_code == 404


async def test_an_unknown_ticket_is_404(requester: AsyncClient) -> None:
    assert (await requester.get("/api/tickets/999")).status_code == 404


async def test_the_triage_reason_is_shown(
    requester: AsyncClient, session_factory: async_sessionmaker[AsyncSession]
) -> None:
    ticket_id = (await file_report(requester)).json()["id"]
    async with session_factory() as session, session.begin():
        ticket = await session.get(Ticket, ticket_id)
        assert ticket is not None
        ticket.triage_reason = "The report names the page and the steps."

    body = (await requester.get(f"/api/tickets/{ticket_id}")).json()
    assert body["triage_reason"] == "The report names the page and the steps."


@pytest.mark.parametrize(
    ("state", "queued_for", "label"),
    [
        (State.QUEUED, Stage.IMPLEMENT, "Queued, to implement"),
        (State.QUEUED, Stage.RE_VERIFY, "Queued, to re-verify"),
        (State.PREVIEW_READY, None, "Preview ready"),
        (State.EXPIRED_NO_RESPONSE, None, "Expired, no response"),
    ],
)
def test_state_labels_read_as_the_spec_writes_them(
    state: State, queued_for: Stage | None, label: str
) -> None:
    assert state_label(state, queued_for) == label
