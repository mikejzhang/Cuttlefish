"""The declarative base and the rules for what Alembic manages."""

from sqlalchemy import MetaData
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.schema import SchemaItem

# Fixed constraint names, so migrations can refer to them reliably.
NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


# LangGraph's Postgres checkpointer creates and migrates these itself (ARCHITECTURE.md 7).
LANGGRAPH_TABLES = frozenset(
    {"checkpoints", "checkpoint_blobs", "checkpoint_writes", "checkpoint_migrations"}
)


def include_in_migrations(
    obj: SchemaItem,
    name: str | None,
    type_: str,
    reflected: bool,
    compare_to: SchemaItem | None,
) -> bool:
    """Alembic `include_object` hook: leave LangGraph's tables and their indexes alone."""
    if type_ == "table":
        return name not in LANGGRAPH_TABLES
    table = getattr(obj, "table", None)
    table_name = getattr(table, "name", None)
    return table_name not in LANGGRAPH_TABLES
