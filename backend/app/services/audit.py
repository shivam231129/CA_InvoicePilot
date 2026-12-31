import uuid

from sqlalchemy.orm import Session

from app.models import AuditLog


def record(db: Session, firm_id: uuid.UUID, user_id: uuid.UUID | None, action: str,
           entity, summary: str, details: dict | None = None) -> None:
    """Add an audit row to the current transaction, so it is saved only if the change is."""
    db.flush()  # gives new entities their id
    db.add(AuditLog(firm_id=firm_id, user_id=user_id, action=action,
                    entity_type=entity.__tablename__, entity_id=entity.id,
                    summary=summary[:500], details=details or {}))
