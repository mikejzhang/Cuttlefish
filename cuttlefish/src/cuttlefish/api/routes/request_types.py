"""Request types, for building the intake form (spec 7.1)."""

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from cuttlefish.api.deps import CurrentUser, ServicesDep
from cuttlefish.request_types import FieldKind

router = APIRouter(prefix="/api")


class FieldOut(BaseModel):
    name: str
    label: str
    kind: FieldKind
    required: bool


class RequestTypeOut(BaseModel):
    """A type's form. Its triage rules are for the model, not the form, so they're left out."""

    name: str
    version: int
    description: str
    fields: list[FieldOut]


@router.get("/request-types/{name}")
async def get_request_type(name: str, services: ServicesDep, _: CurrentUser) -> RequestTypeOut:
    request_type = services.request_types.get(name)
    if request_type is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, f"No request type {name!r}")
    return RequestTypeOut(
        name=request_type.name,
        version=request_type.version,
        description=request_type.description,
        fields=[
            FieldOut.model_validate(field, from_attributes=True) for field in request_type.fields
        ],
    )
