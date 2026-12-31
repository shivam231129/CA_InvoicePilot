import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import admin_only, current_user, get_owned, reviewer
from app.db.session import get_db
from app.db.tenant import firm_select
from app.models import Client, Document, Invoice, TallyParty, User
from app.schemas.api import ClientDelete, ClientIn, ClientOut, ClientPatch, TallyPartyIn, TallyPartyOut
from app.services.audit import record
from app.services.deletion import delete_client, lock_documents, remove_files
from app.services.invoices import EDITABLE
from app.services.tally import DEFAULT_LEDGERS, RATE_KEYS, party_key, valid_gstin

router = APIRouter(prefix="/clients", tags=["clients"])


def _ledgers(values: dict) -> dict:
    if unknown := values.keys() - DEFAULT_LEDGERS.keys() - RATE_KEYS:
        raise HTTPException(422, f"Unknown ledger setting: {', '.join(sorted(unknown))}")
    return {k: v for k, v in values.items() if v and v != DEFAULT_LEDGERS.get(k)}


def _save(db: Session) -> None:
    try:
        db.flush()
    except IntegrityError as exc:
        raise HTTPException(409, "Another client already has this GSTIN") from exc


@router.get("/ledger-defaults", response_model=dict[str, str])
def ledger_defaults(_: User = Depends(current_user)):
    return DEFAULT_LEDGERS


@router.get("", response_model=list[ClientOut])
def list_clients(user: User = Depends(current_user), db: Session = Depends(get_db)):
    documents = dict(db.execute(select(Document.client_id, func.count())
                                .where(Document.firm_id == user.firm_id)
                                .group_by(Document.client_id)).all())
    waiting = dict(db.execute(select(Invoice.client_id, func.count())
                              .where(Invoice.firm_id == user.firm_id, Invoice.status.in_(EDITABLE))
                              .group_by(Invoice.client_id)).all())
    result = []
    for client in db.scalars(firm_select(Client, user.firm_id).order_by(func.lower(Client.name))):
        row = ClientOut.model_validate(client)
        row.document_count, row.to_review = documents.get(client.id, 0), waiting.get(client.id, 0)
        result.append(row)
    return result


@router.post("", response_model=ClientOut, status_code=201)
def create_client(body: ClientIn, user: User = Depends(reviewer), db: Session = Depends(get_db)):
    values = body.model_dump()
    values["tally_ledgers"] = _ledgers(values["tally_ledgers"])
    client = Client(firm_id=user.firm_id, **values)
    db.add(client)
    _save(db)
    record(db, user.firm_id, user.id, "client_created", client, f"Added client {client.name}")
    db.commit()
    return client


@router.patch("/{client_id}", response_model=ClientOut)
def update_client(client_id: uuid.UUID, body: ClientPatch, user: User = Depends(reviewer),
                  db: Session = Depends(get_db)):
    client = get_owned(db, Client, user.firm_id, client_id, lock=True)
    changes = body.model_dump(exclude_unset=True)
    for field in ("name", "is_active", "tally_ledgers"):
        if changes.get(field, 0) is None:
            del changes[field]
    if "tally_ledgers" in changes:
        changes["tally_ledgers"] = _ledgers(changes["tally_ledgers"])
    before = {f: getattr(client, f) for f in changes}
    for field, value in changes.items():
        setattr(client, field, value)
    _save(db)
    changed = {f: {"from": before[f], "to": v} for f, v in changes.items() if v != before[f]}
    if changed:
        record(db, user.firm_id, user.id, "client_updated", client,
               f"Updated client {client.name}", {"changes": changed})
    db.commit()
    return client


@router.post("/{client_id}/delete", status_code=204)
def remove_client(client_id: uuid.UUID, body: ClientDelete, user: User = Depends(admin_only),
                  db: Session = Depends(get_db)):
    """Delete a client with all its files, invoices, tax work and Tally settings, for good."""
    client = get_owned(db, Client, user.firm_id, client_id, lock=True)
    if body.confirm_name != client.name:
        raise HTTPException(400, "The name you typed does not match this client's name")
    documents, invoices = lock_documents(db, user.firm_id, Document.client_id == client.id)
    keys = [d.storage_key for d in documents]
    record(db, user.firm_id, user.id, "client_deleted", client,
           f"Deleted client {client.name} with {len(documents)} documents and {len(invoices)} invoices")
    delete_client(db, client, documents, invoices)
    db.commit()
    remove_files(keys)


@router.get("/{client_id}/tally-parties", response_model=list[TallyPartyOut])
def list_tally_parties(client_id: uuid.UUID, user: User = Depends(current_user),
                       db: Session = Depends(get_db)):
    get_owned(db, Client, user.firm_id, client_id)
    return db.scalars(firm_select(TallyParty, user.firm_id).where(TallyParty.client_id == client_id)
                      .order_by(func.lower(TallyParty.party_name))).all()


@router.put("/{client_id}/tally-parties", status_code=204)
def save_tally_parties(client_id: uuid.UUID, body: list[TallyPartyIn],
                       user: User = Depends(reviewer), db: Session = Depends(get_db)):
    """Add or change mappings. A party is recognised by its GSTIN, or by its name without one."""
    client = get_owned(db, Client, user.firm_id, client_id, lock=True)
    saved = {p.party_key: p for p in db.scalars(
        firm_select(TallyParty, user.firm_id).where(TallyParty.client_id == client.id))}
    accounts = DEFAULT_LEDGERS | (client.tally_ledgers or {})
    reserved = {v.casefold() for k, v in accounts.items() if k != "company"}
    changes = []
    for row in body:
        if row.ledger_name.casefold() in reserved:
            raise HTTPException(422, f"{row.ledger_name} is an account ledger, not a party")
        key, values = party_key(row.party_name, row.gstin), row.model_dump()
        values["gstin"] = valid_gstin(row.gstin)
        party = saved.get(key)
        if party is None:
            saved[key] = party = TallyParty(firm_id=user.firm_id, client_id=client.id, party_key=key)
            db.add(party)
        before = {f: getattr(party, f) for f in values}
        if before != values:
            changes.append({"party": row.party_name, "from": before["ledger_name"], "to": row.ledger_name})
        for name, value in values.items():
            setattr(party, name, value)
    if changes:
        record(db, user.firm_id, user.id, "tally_mapping", client,
               f"Set {len(changes)} Tally party ledgers for {client.name}", {"parties": changes})
    db.commit()


@router.delete("/{client_id}/tally-parties/{party_id}", status_code=204)
def delete_tally_party(client_id: uuid.UUID, party_id: uuid.UUID, user: User = Depends(reviewer),
                       db: Session = Depends(get_db)):
    client = get_owned(db, Client, user.firm_id, client_id)
    party = get_owned(db, TallyParty, user.firm_id, party_id)
    if party.client_id != client.id:
        raise HTTPException(404, "TallyParty not found")
    record(db, user.firm_id, user.id, "tally_mapping", client,
           f"Removed the Tally ledger of {party.party_name}", {"ledger": party.ledger_name})
    db.delete(party)
    db.commit()
