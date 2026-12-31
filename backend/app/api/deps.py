import uuid
from datetime import UTC, datetime

from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_token
from app.db.session import get_db
from app.db.tenant import firm_select
from app.models import Firm, User, UserSession

SESSION_COOKIE = "invoicepilot_session"


def current_user(request: Request, db: Session = Depends(get_db)) -> User:
    token = request.cookies.get(SESSION_COOKIE)
    user = token and db.scalar(
        select(User)
        .join(UserSession, UserSession.user_id == User.id)
        .join(Firm, Firm.id == User.firm_id)
        .where(
            UserSession.token_hash == hash_token(token),
            UserSession.expires_at > datetime.now(UTC),
            User.is_active,
            Firm.is_active,
        )
    )
    if not user:
        raise HTTPException(401, "Please sign in")
    return user


def require(*roles: str):
    def check(user: User = Depends(current_user)) -> User:
        if user.role not in roles:
            raise HTTPException(403, "Your role does not allow this action")
        return user

    return check


admin_only = require("admin")
reviewer = require("admin", "manager")


def get_owned(db: Session, model, firm_id: uuid.UUID, item_id: uuid.UUID, *, lock: bool = False):
    """Load one record of this firm, or 404. Other firms' records look like missing ones."""
    query = firm_select(model, firm_id).where(model.id == item_id)
    item = db.scalar(query.with_for_update() if lock else query)
    if item is None:
        raise HTTPException(404, f"{model.__name__} not found")
    return item
