from datetime import UTC, datetime

from fastapi.testclient import TestClient
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.security import login_limiter
from app.db.session import get_engine
from app.models import UserSession
from conftest import PASSWORD
from main import app
from make_samples import CLIENT, invoice_pdf


def test_sign_in_and_out(firm):
    assert firm.admin.get("/api/v1/auth/me").json()["role"] == "admin"
    browser = TestClient(app)
    reply = browser.post("/api/v1/auth/login",
                         json={"email": firm.email.upper(), "password": PASSWORD})
    cookie = reply.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=strict" in cookie
    assert "password" not in reply.text
    token = dict(browser.cookies)
    browser.post("/api/v1/auth/logout")
    assert TestClient(app, cookies=token).get("/api/v1/auth/me").status_code == 401


def test_every_data_route_needs_sign_in():
    public = {"/health", "/api/v1/health/db", "/api/v1/auth/register", "/api/v1/auth/login",
              "/api/v1/auth/logout", "/api/v1/auth/forgot", "/api/v1/auth/reset"}
    anonymous, checked = TestClient(app), 0
    for path, methods in app.openapi()["paths"].items():
        if path in public:
            continue
        url = path
        for part in ("client_id", "user_id", "invoice_id", "document_id", "match_id"):
            url = url.replace(f"{{{part}}}", "00000000-0000-0000-0000-000000000000")
        for method in methods:
            assert anonymous.request(method, url.replace("{page}", "1")).status_code == 401, path
            checked += 1
    assert checked > 20


def test_login_is_limited_after_failures(firm):
    browser = TestClient(app)
    bad = {"email": firm.email, "password": "wrong-password"}
    assert [browser.post("/api/v1/auth/login", json=bad).status_code
            for _ in range(6)] == [401] * 5 + [429]
    login_limiter.reset(f"testclient|{firm.email}")


def test_expired_session_is_refused(firm):
    user_id = firm.admin.get("/api/v1/auth/me").json()["id"]
    with Session(get_engine()) as db:
        db.execute(update(UserSession).where(UserSession.user_id == user_id)
                   .values(expires_at=datetime.now(UTC)))
        db.commit()
    assert firm.admin.get("/api/v1/auth/me").status_code == 401


def test_other_sites_cannot_send_changes(firm):
    reply = firm.admin.post("/api/v1/clients", json={"name": "X"},
                            headers={"Origin": "https://evil.example"})
    assert reply.status_code == 403


def test_roles(firm):
    staff, manager = firm.member("staff"), firm.member("manager")
    assert staff.post("/api/v1/clients", json={"name": "X"}).status_code == 403
    assert manager.post("/api/v1/clients", json={"name": "X"}).status_code == 201
    assert staff.get("/api/v1/activity").status_code == 403
    for member in (staff, manager):
        assert member.get("/api/v1/users").status_code == 403
        assert member.post("/api/v1/users", json={}).status_code == 403


def test_deactivating_a_user_signs_them_out(firm):
    staff = firm.member("staff")
    assert staff.get("/api/v1/clients").status_code == 200
    firm.admin.patch(f"/api/v1/users/{staff.user_id}", json={"is_active": False})
    assert staff.get("/api/v1/clients").status_code == 401


def test_admin_cannot_lock_themselves_out(firm):
    own = firm.admin.get("/api/v1/auth/me").json()["id"]
    assert firm.admin.patch(f"/api/v1/users/{own}", json={"role": "staff"}).status_code == 400


def test_password_change(firm):
    other = TestClient(app)
    other.post("/api/v1/auth/login", json={"email": firm.email, "password": PASSWORD})
    new = {"current_password": PASSWORD, "new_password": "another-long-password"}
    assert firm.admin.post("/api/v1/auth/password",
                           json=new | {"current_password": "no"}).status_code == 400
    assert firm.admin.post("/api/v1/auth/password", json=new).status_code == 200
    assert firm.admin.get("/api/v1/auth/me").status_code == 200
    assert other.get("/api/v1/auth/me").status_code == 401


def test_duplicate_email_and_gstin_are_refused(firm, make_firm):
    body = {"full_name": "B", "email": firm.email.upper(), "password": PASSWORD}
    assert firm.admin.post("/api/v1/users", json=body).status_code == 409
    firm.client(gstin=CLIENT)
    assert firm.admin.post("/api/v1/clients",
                           json={"name": "Again", "gstin": CLIENT}).status_code == 409
    make_firm().client(gstin=CLIENT)  # another firm may have the same client
    bad = firm.admin.post("/api/v1/clients", json={"name": "Bad", "gstin": "27ABC"})
    assert bad.status_code == 422 and "GSTIN" in bad.text


def test_firms_cannot_see_each_other(firm, make_firm):
    client = firm.client()
    invoice = firm.invoice(client["id"], invoice_pdf())
    other = make_firm().admin
    document = invoice["document"]["id"]
    assert other.get("/api/v1/clients").json() == []
    assert other.get("/api/v1/invoices").json()["total"] == 0
    assert other.get("/api/v1/documents").json()["total"] == 0
    assert other.get("/api/v1/dashboard").json()["total_invoices"] == 0
    for path in (f"invoices/{invoice['id']}", f"documents/{document}/file",
                 f"documents/{document}/pages/1"):
        assert firm.admin.get(f"/api/v1/{path}").status_code == 200
        assert other.get(f"/api/v1/{path}").status_code == 404
    assert other.patch(f"/api/v1/clients/{client['id']}", json={"name": "X"}).status_code == 404
    assert other.patch(f"/api/v1/invoices/{invoice['id']}", json={"version": 1}).status_code == 404
    assert other.post(f"/api/v1/invoices/{invoice['id']}/decision",
                      json={"version": 1, "decision": "approved"}).status_code == 404
    assert other.post("/api/v1/documents", data={"client_id": client["id"]},
                      files=[("files", ("a.pdf", b"x"))]).status_code == 404
    assert other.post("/api/v1/exports",
                      json={"format": "csv", "client_id": client["id"]}).status_code == 404
