"""Tenant isolation helper. All queries on firm-owned data should start here."""

import uuid

from sqlalchemy import Select, select

from app.db.base import FirmMixin


def firm_select(model: type[FirmMixin], firm_id: uuid.UUID) -> Select:
    # firm_id must come from the authenticated user (Milestone 2), never from the request.
    if not issubclass(model, FirmMixin):
        raise TypeError(f"{model.__name__} is not a firm-owned model")
    if firm_id is None:
        raise ValueError("firm_id is required")
    return select(model).where(model.firm_id == firm_id)
