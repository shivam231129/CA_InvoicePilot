from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.db.session import get_engine
from app.models import (
    Approval, Client, Document, DuplicateMatch, Gstr2bEntry, Gstr2bImport, Invoice, InvoiceItem, TallyParty,
    TaxReview, ValidationIssue)
from app.services import storage
from make_samples import invoice_pdf
from test_tax_month import confirm, month, row, send, setup, statement  # noqa: F401  (setup is a fixture)

EVERYTHING = (Approval, Client, Document, DuplicateMatch, Gstr2bEntry, Gstr2bImport, Invoice, InvoiceItem,
              TallyParty, TaxReview, ValidationIssue)


def db(query):
    with Session(get_engine()) as session:
        return session.scalar(query)


def file_of(document_id):
    return storage.path_for(db(select(Document.storage_key).where(Document.id == document_id)))


def firm_of(client):
    return db(select(Client.firm_id).where(Client.id == client["id"]))


def count(model, firm_id):
    return db(select(func.count()).select_from(model).where(model.firm_id == firm_id))


def test_delete_a_bill(setup, make_firm):  # noqa: F811
    firm, client, purchase = setup
    bill, kept = purchase("SHREE-0045"), purchase("KEEP/1")
    confirm(firm, bill)
    send(firm, client, statement(row("45")))
    line = month(firm, client)["matching"][0]
    link = {"entry_id": line["entry_id"], "invoice_id": bill["id"]}
    assert firm.admin.post("/api/v1/tax/gstr2b/link", json=link).status_code == 204
    copy = firm.invoice(client["id"], invoice_pdf(number="SHREE0045"))
    firm_id, file, other = firm_of(client), file_of(bill["document"]["id"]), file_of(kept["document"]["id"])
    url = f"/api/v1/documents/{bill['document']['id']}"

    manager = firm.member("manager")
    assert make_firm().admin.delete(url).status_code == 404
    assert firm.member("staff").delete(url).status_code == 403
    assert manager.delete(url).status_code == 409  # approved
    assert file.exists() and firm.get(bill["id"])["status"] == "approved"

    firm.decide(bill, "reopened", "Uploaded by mistake")
    assert manager.delete(url).status_code == 204
    assert manager.delete(url).status_code == 404
    assert firm.admin.get(f"/api/v1/invoices/{bill['id']}").status_code == 404
    assert not file.exists() and other.exists()
    assert count(Invoice, firm_id) == 2 and count(TaxReview, firm_id) == 0 == count(DuplicateMatch, firm_id)
    assert firm.get(copy["id"])["duplicates"] == 0 and firm.get(kept["id"])["status"] == "approved"
    assert month(firm, client)["matching"][0]["linked"] is False  # the portal's row stays

    log = firm.admin.get("/api/v1/activity").json()
    assert log[0]["summary"] == "Deleted invoice.pdf, invoice SHREE-0045" and log[0]["user_name"] == "A manager"
    assert {a["has_invoice"] for a in log if a["entity_id"] == bill["id"]} == {False}
    assert {a["has_invoice"] for a in log if a["entity_id"] == kept["id"]} == {True}
    assert firm.admin.get("/api/v1/dashboard").json()["corrected_invoices"] == 1  # only KEEP/1 is left


def test_a_file_that_is_being_read_cannot_be_deleted(firm):
    client = firm.client()
    document = firm.invoice(client["id"], invoice_pdf())["document"]["id"]
    with Session(get_engine()) as session:
        session.execute(update(Document).where(Document.id == document).values(status="processing"))
        session.commit()
    assert firm.admin.delete(f"/api/v1/documents/{document}").status_code == 409
    body = {"confirm_name": client["name"]}
    assert firm.admin.post(f"/api/v1/clients/{client['id']}/delete", json=body).status_code == 409
    assert file_of(document).exists()


def test_delete_a_client_with_everything(setup, make_firm):  # noqa: F811
    firm, client, purchase = setup
    bill = purchase("A/1")
    confirm(firm, bill)
    firm.invoice(client["id"], invoice_pdf(number="A-1"))
    send(firm, client, statement(row("A/1")))
    party = {"party_name": "Shree Traders", "gstin": None, "ledger_name": "Shree", "parent_group": "Sundry Creditors",
             "in_tally": True}
    assert firm.admin.put(f"/api/v1/clients/{client['id']}/tally-parties", json=[party]).status_code == 204
    kept = firm.invoice(firm.client(name="Other")["id"], invoice_pdf())
    firm_id, file = firm_of(client), file_of(bill["document"]["id"])
    assert all(count(m, firm_id) for m in EVERYTHING)

    url, body = f"/api/v1/clients/{client['id']}/delete", {"confirm_name": client["name"]}
    assert make_firm().admin.post(url, json=body).status_code == 404
    assert firm.member("manager").post(url, json=body).status_code == 403
    assert firm.admin.post(url, json={"confirm_name": "Someone else"}).status_code == 400
    assert file.exists()
    assert firm.admin.post(url, json=body).status_code == 204

    left = {m.__name__: count(m, firm_id) for m in EVERYTHING if m not in (ValidationIssue, InvoiceItem)}
    assert left == {m: int(m in ("Client", "Document", "Invoice")) for m in left}
    assert not file.exists() and file_of(kept["document"]["id"]).exists()
    assert firm.get(kept["id"])["invoice_number"] == "INV/2025/001"
    assert "with 2 documents and 2 invoices" in firm.admin.get("/api/v1/activity").json()[0]["summary"]
