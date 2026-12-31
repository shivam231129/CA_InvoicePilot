"""Needs PostgreSQL running and `alembic upgrade head` done. Changes are rolled back."""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.db.tenant import firm_select
from app.models import Client, Document, Firm, User
from main import app

TABLES = {
    "firms", "users", "clients", "documents", "invoices", "invoice_items",
    "invoice_tax_lines", "invoice_charges", "validation_issues", "duplicate_matches", "approvals", "export_logs", "tally_parties",
    "tax_reviews", "gstr2b_imports", "gstr2b_entries",
}


@pytest.fixture
def db():
    with get_engine().connect() as connection:
        transaction = connection.begin()
        with Session(connection) as session:
            yield session
        if transaction.is_active:
            transaction.rollback()


def two_firms(db):
    a, b = Firm(name="Test Firm A"), Firm(name="Test Firm B")
    db.add_all([a, b])
    db.flush()
    return a, b


def test_database_health():
    response = TestClient(app).get("/api/v1/health/db")
    assert response.json() == {"status": "healthy", "database": "connected"}


def test_all_tables_migrated():
    assert TABLES <= set(inspect(get_engine()).get_table_names())


def test_firm_select_hides_other_firms(db):
    a, b = two_firms(db)
    db.add_all([Client(firm_id=a.id, name="A client"), Client(firm_id=b.id, name="B client")])
    db.flush()
    assert [c.name for c in db.scalars(firm_select(Client, a.id))] == ["A client"]


def test_database_rejects_cross_firm_link(db):
    a, b = two_firms(db)
    client_b = Client(firm_id=b.id, name="B client")
    user_a = User(firm_id=a.id, email=f"{uuid.uuid4()}@test.invalid",
                  full_name="A user", password_hash="not-a-real-hash")
    db.add_all([client_b, user_a])
    db.flush()
    db.add(Document(firm_id=a.id, client_id=client_b.id, uploaded_by=user_a.id,
                    original_filename="x.pdf", storage_key=str(uuid.uuid4()),
                    mime_type="application/pdf", size_bytes=1, sha256="0" * 64))
    with pytest.raises(IntegrityError):
        db.flush()
