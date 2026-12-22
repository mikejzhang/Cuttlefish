"""The redactor on the kind of text bug reports contain (spec 9, ADR-0012)."""

import pytest

from cuttlefish.api.redaction import Redactor


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (
            "My name is Ada Lovelace and my email is ada@example.com",
            "My name is <PERSON> and my email is <EMAIL_ADDRESS>",
        ),
        ("Call me on 07700 900123", "Call me on <PHONE_NUMBER>"),
        ("Paid with 4111 1111 1111 1111", "Paid with <CREDIT_CARD>"),
        # Pages, steps and dates are what makes a report reproducible: they stay.
        (
            "https://app.example.org/tasks/12?tab=notes",
            "https://app.example.org/tasks/12?tab=notes",
        ),
        ("/tasks/12", "/tasks/12"),
        ("It broke since Tuesday, 3 March", "It broke since Tuesday, 3 March"),
        (
            "1. Open a task\n2. Set a due date\n3. Save",
            "1. Open a task\n2. Set a due date\n3. Save",
        ),
        # A server's IP address in a URL is not personal data; a bare one may be.
        ("http://127.0.0.1:8766/tasks", "http://127.0.0.1:8766/tasks"),
        ("My IP is 203.0.113.7", "My IP is <IP_ADDRESS>"),
        # Only the address inside a URL goes, not the whole URL.
        (
            "https://app.example.org/tasks?user=ada@example.com",
            "https://app.example.org/tasks?user=<EMAIL_ADDRESS>",
        ),
    ],
)
def test_redacts_personal_data_and_keeps_the_rest(
    redactor: Redactor, text: str, expected: str
) -> None:
    assert redactor.redact(text) == expected


def test_redact_all_keeps_the_field_names(redactor: Redactor) -> None:
    redacted = redactor.redact_all({"title": "Ada can't save", "page_url": "/tasks/12"})
    assert redacted == {"title": "<PERSON> can't save", "page_url": "/tasks/12"}
