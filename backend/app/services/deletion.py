"""Permanent deletion. The activity log keeps who deleted what; everything else goes."""

import logging
import uuid

from fastapi import HTTPException
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.db.tenant import firm_select
from app.models import Approval, Client, Document, Gstr2bEntry, Gstr2bImport, Invoice, TallyParty
from app.services import storage

logger = logging.getLogger("invoicepilot")


def _delete(db: Session, model, firm_id: uuid.UUID, column, ids: list) -> None:
    db.execute(delete(model).where(model.firm_id == firm_id, column.in_(ids))
               .execution_options(synchronize_session=False))


def lock_documents(db: Session, firm_id: uuid.UUID, condition) -> tuple[list[Document], list[Invoice]]:
    """The documents and the invoices read from them, locked so that nobody changes them meanwhile."""
    documents = list(db.scalars(firm_select(Document, firm_id).where(condition)
                                .order_by(Document.id).with_for_update()))
    if any(d.status == "processing" for d in documents):
        raise HTTPException(409, "A document is being read right now. Try again in a minute")
    invoices = list(db.scalars(firm_select(Invoice, firm_id).where(
        Invoice.document_id.in_([d.id for d in documents])).order_by(Invoice.id).with_for_update()))
    return documents, invoices


def delete_documents(db: Session, firm_id: uuid.UUID, documents: list[Document],
                     invoices: list[Invoice]) -> None:
    """Lines, flags, duplicate matches and tax decisions go with their invoice in the database."""
    ids = [i.id for i in invoices]
    # The GSTR-2B row stays, because it came from the portal and not from this document.
    db.execute(update(Gstr2bEntry).where(Gstr2bEntry.firm_id == firm_id,
                                         Gstr2bEntry.linked_invoice_id.in_(ids))
               .values(linked_invoice_id=None).execution_options(synchronize_session=False))
    _delete(db, Approval, firm_id, Approval.invoice_id, ids)
    _delete(db, Invoice, firm_id, Invoice.id, ids)
    _delete(db, Document, firm_id, Document.id, [d.id for d in documents])


def delete_client(db: Session, client: Client, documents: list[Document],
                  invoices: list[Invoice]) -> None:
    firm_id = client.firm_id
    delete_documents(db, firm_id, documents, invoices)
    for model in (Gstr2bImport, TallyParty):
        _delete(db, model, firm_id, model.client_id, [client.id])
    _delete(db, Client, firm_id, Client.id, [client.id])


def remove_files(keys: list[str]) -> None:
    """Call after the commit, so that a failed deletion never loses a file that is still in use."""
    for key in keys:
        try:
            storage.path_for(key).unlink(missing_ok=True)
        except OSError as exc:  # for example, open in another program
            logger.error("Could not delete the stored file %s: %s", key, type(exc).__name__)
