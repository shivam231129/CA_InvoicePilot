import logging
import smtplib
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import SESSION_COOKIE, admin_only, current_user, get_owned
from app.core.config import get_settings
from app.core.security import (
    hash_password, hash_token, login_limiter, new_token, reset_limiter, verify_password)
from app.db.session import get_db, get_engine
from app.db.tenant import firm_select
from app.models import Firm, User, UserSession
from app.schemas.api import (
    ForgotIn, LoginIn, MeOut, PasswordChangeIn, RegisterIn, ResetIn, UserIn, UserOut, UserPatch)
from app.services import mailer
from app.services.audit import record

logger = logging.getLogger("invoicepilot")
router = APIRouter()
RESET_MINUTES = 30
EMAIL_TAKEN = "An account with this email already exists"


def _start_session(db: Session, user: User, response: Response) -> None:
    settings = get_settings()
    now, token = datetime.now(UTC), new_token()
    db.execute(delete(UserSession).where(UserSession.expires_at < now))
    db.add(UserSession(firm_id=user.firm_id, user_id=user.id, token_hash=hash_token(token),
                       expires_at=now + timedelta(hours=settings.session_hours)))
    response.set_cookie(SESSION_COOKIE, token, max_age=settings.session_hours * 3600,
                        httponly=True, samesite="strict", secure=settings.cookie_secure)


def _end_sessions(db: Session, user: User) -> None:
    db.execute(delete(UserSession).where(UserSession.user_id == user.id))


def _set_password(user: User, password: str) -> None:
    user.password_hash = hash_password(password)
    user.reset_token_hash = user.reset_expires_at = None  # an old link must not undo this


def _me(db: Session, user: User) -> MeOut:
    firm = db.get_one(Firm, user.firm_id)
    return MeOut(**UserOut.model_validate(user).model_dump(), firm_name=firm.name,
                 engine=get_settings().engine)


@router.post("/auth/register", response_model=MeOut, status_code=201, tags=["auth"])
def register(body: RegisterIn, response: Response, db: Session = Depends(get_db)):
    if not get_settings().allow_registration:
        raise HTTPException(403, "Registration is closed. Ask your firm's administrator")
    firm = Firm(name=body.firm_name)
    db.add(firm)
    db.flush()
    user = User(firm_id=firm.id, email=body.email, full_name=body.full_name, role="admin",
                password_hash=hash_password(body.password))
    db.add(user)
    try:
        db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, EMAIL_TAKEN) from exc
    record(db, firm.id, user.id, "registered", firm, f"Created firm {firm.name}")
    _start_session(db, user, response)
    db.commit()
    return _me(db, user)


@router.post("/auth/login", response_model=MeOut, tags=["auth"])
def login(body: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)):
    email = body.email.strip().lower()
    key = f"{request.client.host if request.client else ''}|{email}"
    if login_limiter.blocked(key):
        raise HTTPException(429, "Too many failed attempts. Try again in 15 minutes")
    user = db.scalar(select(User).where(func.lower(User.email) == email))
    valid = verify_password(body.password, user.password_hash if user else None)
    if not valid or not user.is_active or not db.get_one(Firm, user.firm_id).is_active:
        login_limiter.fail(key)
        raise HTTPException(401, "Email or password is incorrect")
    login_limiter.reset(key)
    _start_session(db, user, response)
    record(db, user.firm_id, user.id, "signed_in", user, f"{user.full_name} signed in")
    db.commit()
    return _me(db, user)


@router.post("/auth/logout", status_code=204, tags=["auth"])
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    if token := request.cookies.get(SESSION_COOKIE):
        db.execute(delete(UserSession).where(UserSession.token_hash == hash_token(token)))
        db.commit()
    response.delete_cookie(SESSION_COOKIE)


@router.get("/auth/me", response_model=MeOut, tags=["auth"])
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return _me(db, user)


@router.post("/auth/password", response_model=MeOut, tags=["auth"])
def change_password(body: PasswordChangeIn, response: Response,
                    user: User = Depends(current_user), db: Session = Depends(get_db)):
    key = f"password|{user.id}"
    if login_limiter.blocked(key):
        raise HTTPException(429, "Too many failed attempts. Try again in 15 minutes")
    if not verify_password(body.current_password, user.password_hash):
        login_limiter.fail(key)
        raise HTTPException(400, "Current password is incorrect")
    _set_password(user, body.new_password)
    _end_sessions(db, user)  # signs out every other browser
    _start_session(db, user, response)
    record(db, user.firm_id, user.id, "password_changed", user, f"{user.full_name} changed password")
    db.commit()
    return _me(db, user)


def _send_reset_link(email: str) -> None:
    """Runs after the reply is sent, so neither the reply nor its speed shows who has an account."""
    with Session(get_engine()) as db:
        user = db.scalar(select(User).where(func.lower(User.email) == email).with_for_update())
        if user is None or not user.is_active or not db.get_one(Firm, user.firm_id).is_active:
            return
        token = new_token()
        user.reset_token_hash = hash_token(token)
        user.reset_expires_at = datetime.now(UTC) + timedelta(minutes=RESET_MINUTES)
        record(db, user.firm_id, user.id, "reset_requested", user,
               f"Password reset link requested for {user.full_name}")
        to, name = user.email, user.full_name
        db.commit()
    link = f"{get_settings().app_url.rstrip('/')}/reset-password#token={token}"
    try:
        mailer.send(to, "Reset your InvoicePilot AI password",
                    f"Hello {name},\n\nOpen this link to choose a new password. It works once, for "
                    f"{RESET_MINUTES} minutes:\n\n{link}\n\nIf you did not ask for this, ignore this "
                    "email. Your password has not changed.\n")
    except (smtplib.SMTPException, OSError) as exc:
        logger.error("Could not send a password reset email: %s", type(exc).__name__)


@router.post("/auth/forgot", status_code=202, tags=["auth"])
def forgot_password(body: ForgotIn, tasks: BackgroundTasks) -> None:
    if not get_settings().email_ready:
        raise HTTPException(503, "Email is not set up yet. Your administrator can set a new password "
                                 "for you on the Team page")
    email = body.email.strip().lower()
    if reset_limiter.blocked(email):
        raise HTTPException(429, "A link was asked for several times. Check your email, or try again "
                                 "in 15 minutes")
    reset_limiter.fail(email)
    tasks.add_task(_send_reset_link, email)


@router.post("/auth/reset", status_code=204, tags=["auth"])
def reset_password(body: ResetIn, response: Response, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(
        User.reset_token_hash == hash_token(body.token), User.reset_expires_at > datetime.now(UTC),
        User.is_active).with_for_update())
    if user is None or not db.get_one(Firm, user.firm_id).is_active:
        raise HTTPException(400, "This link has expired or was already used. Ask for a new one")
    _set_password(user, body.new_password)
    _end_sessions(db, user)
    record(db, user.firm_id, user.id, "password_reset", user,
           f"{user.full_name} set a new password from an emailed link")
    db.commit()
    response.delete_cookie(SESSION_COOKIE)


@router.get("/users", response_model=list[UserOut], tags=["users"])
def list_users(user: User = Depends(admin_only), db: Session = Depends(get_db)):
    return db.scalars(firm_select(User, user.firm_id).order_by(User.full_name)).all()


@router.post("/users", response_model=UserOut, status_code=201, tags=["users"])
def create_user(body: UserIn, user: User = Depends(admin_only), db: Session = Depends(get_db)):
    created = User(firm_id=user.firm_id, email=body.email, full_name=body.full_name,
                   role=body.role, password_hash=hash_password(body.password))
    db.add(created)
    try:
        db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, EMAIL_TAKEN) from exc
    record(db, user.firm_id, user.id, "user_created", created,
           f"Added {created.full_name} as {created.role}")
    db.commit()
    return created


@router.patch("/users/{user_id}", response_model=UserOut, tags=["users"])
def update_user(user_id: uuid.UUID, body: UserPatch, user: User = Depends(admin_only),
                db: Session = Depends(get_db)):
    target = get_owned(db, User, user.firm_id, user_id, lock=True)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if target.id == user.id and ({"role", "is_active", "password"} & changes.keys()):
        # Also guarantees that a firm always keeps an active administrator.
        raise HTTPException(400, "You cannot change your own role, status or password here")
    password = changes.pop("password", None)
    if password:
        _set_password(target, password)
    for field, value in changes.items():
        setattr(target, field, value)
    if password or changes.get("is_active") is False:
        _end_sessions(db, target)
    changed = [*changes, *(["password"] if password else [])]
    record(db, user.firm_id, user.id, "user_updated", target,
           f"Updated {target.full_name}: {', '.join(changed)}", changes)
    db.commit()
    return target
