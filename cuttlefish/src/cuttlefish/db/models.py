"""SQLAlchemy models. Alembic reads `Base.metadata` from here.

The first tables (`tickets`, `ticket_transitions`, `timeline_events`, `model_calls`,
`settings`) arrive with task 1.5.
"""

from cuttlefish.db.base import Base

__all__ = ["Base"]
