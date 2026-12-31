from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, reviewer
from app.api.v1.invoices import history
from app.db.session import get_db
from app.models import AuditLog, Document, DuplicateMatch, Invoice, User
from app.schemas.api import HistoryOut

router = APIRouter(tags=["reports"])


@router.get("/dashboard")
def dashboard(user: User = Depends(current_user), db: Session = Depends(get_db)):
    def by_status(model):
        return dict(db.execute(select(model.status, func.count())
                               .where(model.firm_id == user.firm_id).group_by(model.status)).all())

    invoices = by_status(Invoice)
    corrected = db.scalar(select(func.count(func.distinct(AuditLog.entity_id)))
                          .join(Invoice, Invoice.id == AuditLog.entity_id).where(  # not deleted ones
        AuditLog.firm_id == user.firm_id, AuditLog.action == "corrected"))
    duplicates = db.scalar(select(func.count()).select_from(DuplicateMatch).where(
        DuplicateMatch.firm_id == user.firm_id, DuplicateMatch.status == "open"))
    # Each reading of a file, or of one bill of a longer file, has one log. It is repeated for every
    # invoice found in it.
    log = AuditLog.details["processing"]
    readings = select(func.distinct(func.coalesce(log["page_group_id"].astext, log["document_id"].astext)), log["fallback_used"].astext.label("used")).where(
        AuditLog.firm_id == user.firm_id, AuditLog.action.in_(("extracted", "processing_failed")),
        log["document_id"].astext.is_not(None)).subquery()
    fallback = dict(db.execute(select(readings.c.used, func.count()).group_by(readings.c.used)).all())
    return {"ocr": {"processed": sum(fallback.values()), "used_vision": fallback.get("true", 0)},
            "invoices": invoices, "documents": by_status(Document), "open_duplicates": duplicates,
            "total_invoices": sum(invoices.values()), "corrected_invoices": corrected}


@router.get("/activity", response_model=list[HistoryOut])
def activity(q: str | None = None, limit: int = 50, offset: int = 0,
             user: User = Depends(reviewer), db: Session = Depends(get_db)):
    conditions = [AuditLog.summary.icontains(q.strip(), autoescape=True)] if q and q.strip() else []
    return history(db, user.firm_id, *conditions, limit=min(max(limit, 1), 200),
                   offset=max(offset, 0))
