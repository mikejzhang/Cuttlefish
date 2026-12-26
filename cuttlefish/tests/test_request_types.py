from pathlib import Path

import pytest

from cuttlefish.request_types import (
    DEFINITIONS,
    FieldKind,
    InvalidSubmission,
    RequestTypeError,
    load_request_type,
    load_request_types,
    validate_submission,
)

VALID_BUG = {
    "title": "Saving a task loses its due date",
    "steps_to_reproduce": "1. Open a task\n2. Set a due date\n3. Save",
    "expected_result": "The due date is kept",
    "actual_result": "The due date is empty after saving",
    "page_url": "/tasks/12",
}

FEATURE_YML = """
name: feature
version: 1
description: Something new the app should do.
fields:
  - {name: title, label: Title, kind: text, required: true}
  - {name: user_story, label: "What should it let you do?", kind: long_text, required: true}
  - {name: mockup, label: Mockup, kind: image, required: false}
triage_rules: |
  Actionable if it describes one change a user could try out.
"""


def test_bug_type_loads_with_the_spec_fields() -> None:
    bug = load_request_types()["bug"]
    assert bug.version == 2
    assert [(f.label, f.required) for f in bug.fields] == [
        ("Title", True),
        ("Steps to reproduce", True),
        ("Expected result", True),
        ("Actual result", True),
        ("Page or URL", True),
        ("Screenshot", False),
    ]
    assert bug.fields[-1].kind is FieldKind.IMAGE
    assert "needs_more_info" in bug.triage_rules


def test_valid_bug_submission_is_accepted() -> None:
    bug = load_request_types()["bug"]
    assert validate_submission(bug, VALID_BUG) == VALID_BUG


def test_values_are_trimmed_and_blank_optional_fields_dropped() -> None:
    bug = load_request_types()["bug"]
    submitted = {**VALID_BUG, "title": "  Saving loses the due date  ", "screenshot": "  "}
    values = validate_submission(bug, submitted)
    assert values["title"] == "Saving loses the due date"
    assert "screenshot" not in values


def test_optional_screenshot_is_kept_when_given() -> None:
    bug = load_request_types()["bug"]
    values = validate_submission(bug, {**VALID_BUG, "screenshot": "uploads/abc.png"})
    assert values["screenshot"] == "uploads/abc.png"


def test_each_missing_or_blank_required_field_is_named() -> None:
    bug = load_request_types()["bug"]
    submitted = {**VALID_BUG, "expected_result": "   "}
    del submitted["title"]
    with pytest.raises(InvalidSubmission) as raised:
        validate_submission(bug, submitted)
    assert [(e.field, e.message) for e in raised.value.errors] == [
        ("title", "Title is required"),
        ("expected_result", "Expected result is required"),
    ]


def test_an_empty_submission_names_every_required_field() -> None:
    bug = load_request_types()["bug"]
    with pytest.raises(InvalidSubmission) as raised:
        validate_submission(bug, {})
    assert [e.field for e in raised.value.errors] == [
        "title",
        "steps_to_reproduce",
        "expected_result",
        "actual_result",
        "page_url",
    ]


def test_unknown_fields_and_non_text_values_are_refused() -> None:
    bug = load_request_types()["bug"]
    with pytest.raises(InvalidSubmission) as raised:
        validate_submission(bug, {**VALID_BUG, "title": 42, "priority": "high"})
    assert [(e.field, e.message) for e in raised.value.errors] == [
        ("title", "Title must be text"),
        ("priority", "priority is not a field of a bug"),
    ]


def test_a_new_type_is_added_by_a_file_alone(tmp_path: Path) -> None:
    """Spec section 10, *Ready for features*: no code changes for a new type."""
    (tmp_path / "bug.yml").write_text((DEFINITIONS / "bug.yml").read_text())
    (tmp_path / "feature.yml").write_text(FEATURE_YML)

    types = load_request_types(tmp_path)
    assert sorted(types) == ["bug", "feature"]

    feature = types["feature"]
    assert validate_submission(feature, {"title": "Dark mode", "user_story": "Read at night"})
    with pytest.raises(InvalidSubmission, match="What should it let you do\\? is required"):
        validate_submission(feature, {"title": "Dark mode"})


@pytest.mark.parametrize(
    ("file_name", "content", "problem"),
    [
        ("feature.yml", "name: feature\nversion: 1\n", "Field required"),
        ("feature.yml", FEATURE_YML.replace("version: 1", "version: 0"), "greater than"),
        ("other.yml", FEATURE_YML, "name it to match"),
        ("feature.yml", FEATURE_YML.replace("name: mockup", "name: title"), "duplicate"),
        ("feature.yml", FEATURE_YML.replace("kind: image", "kind: video"), "kind"),
        ("feature.yml", "name: [unclosed", "Can't load"),
    ],
)
def test_invalid_type_files_are_refused(
    tmp_path: Path, file_name: str, content: str, problem: str
) -> None:
    path = tmp_path / file_name
    path.write_text(content)
    with pytest.raises(RequestTypeError, match=problem):
        load_request_type(path)


def test_an_empty_directory_is_an_error(tmp_path: Path) -> None:
    with pytest.raises(RequestTypeError, match="No request types"):
        load_request_types(tmp_path)
