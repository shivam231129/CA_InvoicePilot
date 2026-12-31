import re
import smtplib
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.api.v1 import auth
from app.core.config import get_settings
from app.core.security import hash_token
from app.db.session import get_engine
from app.models import User
from app.services import mailer
from conftest import PASSWORD
from main import app

NEW = "a-brand-new-password"


@pytest.fixture
def outbox(monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "email_address", "firm@example.com")
    monkeypatch.setattr(settings, "email_app_password", type(settings.email_app_password)("abcd efgh ijkl mnop"))
    sent = []
    monkeypatch.setattr(mailer, "send", lambda *message: sent.append(message))
    return sent


def forgot(email):
    return TestClient(app).post("/api/v1/auth/forgot", json={"email": email})


def reset(token, password=NEW):
    return TestClient(app).post("/api/v1/auth/reset", json={"token": token, "new_password": password})


def sign_in(email, password):
    return TestClient(app).post("/api/v1/auth/login", json={"email": email, "password": password}).status_code


def token_in(message):
    return re.search(r"http://localhost:5173/reset-password#token=(\S+)", message[2])[1]


def test_reset_by_email(firm, outbox):
    assert forgot(f" {firm.email.upper()} ").status_code == 202
    assert [m[0] for m in outbox] == [firm.email]
    token = token_in(outbox[0])
    with Session(get_engine()) as db:  # only the hash is stored
        assert db.scalar(select(User.reset_token_hash).where(User.email == firm.email)) == hash_token(token)
    assert sign_in(firm.email, PASSWORD) == 200  # asking alone changes nothing

    assert reset(token, "short").status_code == 422
    assert reset(token).status_code == 204
    assert reset(token, "another-password-1").status_code == 400  # works once
    assert (sign_in(firm.email, PASSWORD), sign_in(firm.email, NEW)) == (401, 200)
    assert firm.admin.get("/api/v1/auth/me").status_code == 401  # other browsers are signed out


def test_unknown_and_inactive_people_get_the_same_reply(firm, outbox):
    staff = firm.member("staff")
    email = staff.get("/api/v1/auth/me").json()["email"]
    known, unknown = forgot(email), forgot("nobody@example.com")
    assert (known.status_code, known.content) == (unknown.status_code, unknown.content)
    assert len(outbox) == 1
    firm.admin.patch(f"/api/v1/users/{staff.user_id}", json={"is_active": False})
    assert reset(token_in(outbox[0])).status_code == 400
    assert forgot(email).status_code == 202 and len(outbox) == 1


def test_old_links_stop_working(firm, outbox):
    forgot(firm.email), forgot(firm.email)
    first, second = map(token_in, outbox)
    assert reset(first).status_code == 400  # replaced by the second
    with Session(get_engine()) as db:
        db.execute(update(User).where(User.email == firm.email)
                   .values(reset_expires_at=datetime.now(UTC) - timedelta(seconds=1)))
        db.commit()
    assert reset(second).status_code == 400  # expired
    forgot(firm.email)
    body = {"current_password": PASSWORD, "new_password": NEW}
    assert firm.admin.post("/api/v1/auth/password", json=body).status_code == 200
    assert reset(token_in(outbox[2])).status_code == 400  # the password was changed since
    assert reset("").status_code == 400
    assert forgot(firm.email).status_code == 429 and len(outbox) == 3


def test_without_email_set_up(firm):
    reply = forgot(firm.email)
    assert reply.status_code == 503 and "Team page" in reply.json()["error"]["message"]


def test_a_mail_problem_is_not_shown(firm, outbox, monkeypatch, caplog):
    def refuse(*_):
        raise smtplib.SMTPAuthenticationError(535, b"secret detail")

    monkeypatch.setattr(auth.mailer, "send", refuse)
    assert forgot(firm.email).status_code == 202
    assert "SMTPAuthenticationError" in caplog.text and "secret detail" not in caplog.text


def test_message_goes_out_through_gmail(monkeypatch):
    settings, calls = get_settings(), []
    monkeypatch.setattr(settings, "email_address", "firm@example.com")
    monkeypatch.setattr(settings, "email_app_password", type(settings.email_app_password)("abcd efgh"))

    class Server:
        def __init__(self, host, port, **options):
            calls.append((host, port, options["context"].check_hostname))
        def __enter__(self):
            return self
        def __exit__(self, *_):
            pass
        def login(self, *who):
            calls.append(who)
        def send_message(self, message):
            calls.append((message["To"], message.get_content().strip()))

    monkeypatch.setattr(smtplib, "SMTP_SSL", Server)
    mailer.send("asha@example.com", "Hi", "Text")
    assert calls == [("smtp.gmail.com", 465, True), ("firm@example.com", "abcdefgh"), ("asha@example.com", "Text")]
