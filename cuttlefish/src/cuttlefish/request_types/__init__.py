"""Request types: configuration for what a requester fills in and how triage treats it.

Each type is a versioned YAML file in `definitions/` (v1 ships only `bug`). Adding a
type means adding a file, not changing code (spec 7.1, and section 10 *Ready for
features*). The lifecycle never looks at the type.

    types = load_request_types()
    values = validate_submission(types["bug"], form_data)  # raises InvalidSubmission
"""

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    create_model,
    model_validator,
)

DEFINITIONS = Path(__file__).parent / "definitions"


class FieldKind(StrEnum):
    """How the intake form shows a field. Every kind is submitted as text."""

    TEXT = "text"
    LONG_TEXT = "long_text"
    IMAGE = "image"  # a reference to an uploaded file


class FieldSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
    label: str
    kind: FieldKind
    required: bool


class RequestType(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    name: Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]*$")]
    version: Annotated[int, Field(ge=1)]
    description: str
    fields: Annotated[tuple[FieldSpec, ...], Field(min_length=1)]
    triage_rules: str

    @model_validator(mode="after")
    def _field_names_are_unique(self) -> Self:
        names = [field.name for field in self.fields]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise ValueError(f"duplicate field names {duplicates}")
        return self


class RequestTypeError(Exception):
    """A request type file is missing or invalid."""


@dataclass(frozen=True)
class FieldError:
    field: str
    message: str  # names the field by its label, ready to show next to it


class InvalidSubmission(Exception):  # noqa: N818  (reads better at the raise site)
    def __init__(self, request_type: str, errors: list[FieldError]) -> None:
        self.errors = errors
        details = "; ".join(error.message for error in errors)
        super().__init__(f"Invalid {request_type} submission: {details}")


def load_request_type(path: Path) -> RequestType:
    try:
        data = yaml.safe_load(path.read_text())
        request_type = RequestType.model_validate(data)
    except (OSError, yaml.YAMLError, ValidationError) as error:
        raise RequestTypeError(f"Can't load request type from {path}: {error}") from error
    if request_type.name != path.stem:
        raise RequestTypeError(f"{path} defines type {request_type.name!r}; name it to match")
    return request_type


def load_request_types(directory: Path = DEFINITIONS) -> dict[str, RequestType]:
    """Load every `*.yml` file in `directory`, keyed by type name."""
    types = {path.stem: load_request_type(path) for path in sorted(directory.glob("*.yml"))}
    if not types:
        raise RequestTypeError(f"No request types found in {directory}")
    return types


type _Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


def _submission_model(request_type: RequestType) -> type[BaseModel]:
    definitions: dict[str, Any] = {
        field.name: (_Text, ...) if field.required else (_Text | None, None)
        for field in request_type.fields
    }
    return create_model(
        f"{request_type.name.title()}Submission",
        __config__=ConfigDict(extra="forbid"),
        **definitions,
    )


def validate_submission(request_type: RequestType, data: Mapping[str, object]) -> dict[str, str]:
    """Check a submission against its type and return the cleaned values.

    Raises `InvalidSubmission` listing every problem, in the type's field order: each
    required field that is missing or blank, each value that isn't text, and any field
    the type doesn't have. Optional fields left empty are left out of the result.
    """
    # A blank field is the same as a missing one.
    present = {key: value for key, value in data.items() if not _is_blank(value)}
    try:
        submission = _submission_model(request_type).model_validate(present)
    except ValidationError as error:
        raise InvalidSubmission(request_type.name, _field_errors(request_type, error)) from None
    return {key: value for key, value in submission.model_dump().items() if value is not None}


def _is_blank(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _field_errors(request_type: RequestType, error: ValidationError) -> list[FieldError]:
    labels = {field.name: field.label for field in request_type.fields}
    order = list(labels)
    errors: dict[str, FieldError] = {}
    for detail in error.errors():
        name = str(detail["loc"][0])
        if name not in labels:
            errors[name] = FieldError(name, f"{name} is not a field of a {request_type.name}")
        elif detail["type"] == "missing":
            errors[name] = FieldError(name, f"{labels[name]} is required")
        else:
            errors[name] = FieldError(name, f"{labels[name]} must be text")
    return sorted(
        errors.values(),
        key=lambda e: order.index(e.field) if e.field in order else len(order),
    )
