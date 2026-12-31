"""Tests use their own database, never the one in .env.

Set TEST_DB_SUFFIX to run several pytest processes at once, one database each.
"""

import os
import sys
import tempfile
import uuid
from pathlib import Path

import psycopg
import pytest
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "backend"), str(ROOT / "scripts")]

from app.core.config import get_settings  # noqa: E402

suffix = os.environ.get("TEST_DB_SUFFIX", "")
if suffix and not suffix.isalnum():
    raise RuntimeError("TEST_DB_SUFFIX must be letters and digits")
name = "invoicepilot_test" + (f"_{suffix}" if suffix else "")
url = make_url(get_settings().database_url.get_secret_value()).set(database=name)
with psycopg.connect(host=url.host, port=url.port, user=url.username, password=url.password,
                     dbname="postgres", autocommit=True) as connection:
    if not connection.execute("SELECT 1 FROM pg_database WHERE datname = %s", (name,)).fetchone():
        connection.execute(f'CREATE DATABASE "{name}"')

_storage = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
os.environ |= {
    "DATABASE_URL": url.render_as_string(hide_password=False),
    "STORAGE_DIR": _storage.name, "EXTRACTION_ENGINE": "local", "WORKER_THREADS": "0",
    "ALLOW_REGISTRATION": "true", "COOKIE_SECURE": "false", "EMAIL_ADDRESS": "", "EMAIL_APP_PASSWORD": "",
}
get_settings.cache_clear()

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.invoice_processing import ocr  # noqa: E402
from app.services import storage, worker  # noqa: E402
from main import app  # noqa: E402

PASSWORD = "correct-horse-battery"


def pytest_configure(config):
    config.addinivalue_line("markers", "real_ocr: run the real OCR, which takes seconds for each page")


@pytest.fixture(autouse=True)
def quick_ocr(request, monkeypatch):
    """Elsewhere the OCR "reads" a PDF's own text at once, and nothing in a scan or photo."""
    if request.node.get_closest_marker("real_ocr"):
        return

    def read_pages(data, mime):
        texts = storage.pdf_text(data).split("\f") if mime == "application/pdf" else [""]
        pages = []
        for n, text in enumerate(texts, 1):
            lines = [ocr.Line(t.strip(), 0.99, None) for t in text.splitlines() if t.strip()]
            pages.append(ocr.Page(n, lines, b"", text=text, is_exact=bool(lines)))
        return pages

    def read_page(data, number):
        page = read_pages(storage.pick_pages(data, [number]), "application/pdf")[0]
        page.number, page.is_blank = number, not page.lines
        return page

    monkeypatch.setattr(ocr, "read_pages", read_pages)
    monkeypatch.setattr(ocr, "read_page", read_page)


@pytest.fixture(scope="session", autouse=True)
def migrated():
    command.upgrade(Config(ROOT / "backend" / "alembic.ini"), "head")


class Firm:
    """A new firm with an administrator, and shortcuts for common steps."""

    def __init__(self):
        self.admin = TestClient(app)
        self.email = f"{uuid.uuid4().hex}@example.com"
        reply = self.admin.post("/api/v1/auth/register", json={
            "firm_name": "Firm", "full_name": "Asha Admin", "email": self.email,
            "password": PASSWORD})
        assert reply.status_code == 201, reply.text

    def member(self, role):
        email = f"{uuid.uuid4().hex}@example.com"
        reply = self.admin.post("/api/v1/users", json={
            "full_name": f"A {role}", "email": email, "password": PASSWORD, "role": role})
        assert reply.status_code == 201, reply.text
        member = TestClient(app)
        assert member.post("/api/v1/auth/login",
                           json={"email": email, "password": PASSWORD}).status_code == 200
        member.user_id = reply.json()["id"]
        return member

    def client(self, **values):
        reply = self.admin.post("/api/v1/clients", json={"name": "Demo Client", **values})
        assert reply.status_code == 201, reply.text
        return reply.json()

    def upload(self, client_id, *files, invoice_type="purchase"):
        """files are (name, bytes). Returns the upload results after processing."""
        reply = self.admin.post(
            "/api/v1/documents", data={"client_id": client_id, "invoice_type": invoice_type},
            files=[("files", f) for f in files])
        assert reply.status_code == 201, reply.text
        while worker.process_next():
            pass
        return reply.json()

    def invoice(self, client_id, data, **options):
        document = self.upload(client_id, ("invoice.pdf", data), **options)[0]["document"]["id"]
        documents = self.admin.get("/api/v1/documents").json()["documents"]
        ids = next(d["invoice_ids"] for d in documents if d["id"] == document)
        return self.get(ids[0])

    def get(self, invoice_id):
        return self.admin.get(f"/api/v1/invoices/{invoice_id}").json()

    def decide(self, invoice, decision, comment=None, by=None):
        return (by or self.admin).post(f"/api/v1/invoices/{invoice['id']}/decision", json={
            "version": self.get(invoice["id"])["version"], "decision": decision, "comment": comment})


@pytest.fixture
def firm():
    return Firm()


@pytest.fixture
def make_firm():
    return Firm
