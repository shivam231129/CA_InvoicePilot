import re
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import current_user, get_owned, reviewer
from app.db.session import get_db
from app.db.tenant import firm_select
from app.models import Client, ExportLog, Invoice, TallyParty, User
from app.schemas.api import ExportIn, ExportOut, TallyCheckOut, TallyMastersIn
from app.services import exports, tally
from app.services.audit import record
from app.services.invoices import LISTS

router = APIRouter(prefix="/exports", tags=["exports"])
MAX_ROWS = 10_000
TYPES = {
    "xlsx": ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "csv": ("csv", "text/csv; charset=utf-8"),
    "tally_xml": ("xml", "application/xml"),
}


def _query(body: ExportIn, user: User):
    statuses = ["approved", "exported"] if body.include_exported else ["approved"]
    query = firm_select(Invoice, user.firm_id).where(Invoice.status.in_(statuses))
    if body.client_id:
        query = query.where(Invoice.client_id == body.client_id)
    if body.invoice_type:
        query = query.where(Invoice.invoice_type == body.invoice_type)
    if body.date_from:
        query = query.where(Invoice.invoice_date >= body.date_from)
    if body.date_to:
        query = query.where(Invoice.invoice_date <= body.date_to)
    return query


@router.post("/preview", response_model=dict[str, int])
def preview(body: ExportIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    return {"count": db.scalar(select(func.count()).select_from(_query(body, user).subquery()))}


def _load(body: ExportIn, user: User, db: Session, lock: bool = False):
    """(invoices with their client, their lists)."""
    query = _query(body, user).order_by(Invoice.invoice_date, Invoice.id).limit(MAX_ROWS + 1)
    invoices = db.scalars(query.with_for_update() if lock else query).all()
    if len(invoices) > MAX_ROWS:
        raise HTTPException(400, f"More than {MAX_ROWS:,} invoices match. Choose a shorter period")
    clients = {c.id: c for c in db.scalars(firm_select(Client, user.firm_id))}
    lists: dict = {name: {} for name in LISTS}
    for name, model in LISTS.items():
        for row in db.scalars(firm_select(model, user.firm_id)
                              .where(model.invoice_id.in_([i.id for i in invoices]))
                              .order_by(model.line_number)):
            lists[name].setdefault(row.invoice_id, []).append(row)
    return [(i, clients[i.client_id]) for i in invoices], lists


def _tally_client(body, user: User, db: Session, lock: bool = False) -> Client:
    if not body.client_id:
        raise HTTPException(400, "Choose one client: each client is a separate Tally company")
    return get_owned(db, Client, user.firm_id, body.client_id, lock=lock)


def _parties(db: Session, user: User, client: Client) -> dict[str, TallyParty]:
    return {p.party_key: p for p in db.scalars(
        firm_select(TallyParty, user.firm_id).where(TallyParty.client_id == client.id)
        .order_by(TallyParty.created_at, TallyParty.id))}


def _file(content: bytes, name: str, client: Client | None, kind: str) -> Response:
    extension, mime = TYPES[kind]
    who = re.sub(r"[^A-Za-z0-9]+", "-", client.name if client else "all-clients").strip("-") or "client"
    name = f"{name}-{who}-{datetime.now(UTC):%Y%m%d-%H%M%S}.{extension}"
    return Response(content, media_type=mime, headers={
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.post("/tally/check", response_model=TallyCheckOut)
def tally_check(body: ExportIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """What a Tally export would contain, and which parties still need a ledger."""
    client = _tally_client(body, user, db)
    plan = tally.plan(*_load(body, user, db))
    saved = _parties(db, user, client)
    known = {tally.plain_name(p.party_name): (p.ledger_name, p.gstin) for p in saved.values()}
    parties: dict[str, dict] = {}
    for voucher in plan.vouchers:
        key = voucher.party_key
        if key not in parties:
            row = {"party_name": voucher.party_name, "gstin": voucher.party_gstin, "invoices": 0}
            if match := saved.get(key):
                row |= {"mapped": True, "ledger_name": match.ledger_name, "similar_to": None,
                        "parent_group": match.parent_group, "in_tally": match.in_tally}
            else:
                ledger, similar = tally.suggest(voucher.party_name, voucher.party_gstin, known)
                sale = voucher.invoice.invoice_type == "sales"
                row |= {"mapped": False, "ledger_name": ledger, "similar_to": similar, "in_tally": None,
                        "parent_group": tally.DEBTORS if sale else tally.CREDITORS}
            parties[key] = row
        parties[key]["invoices"] += 1
    ledgers = {ledger for v in plan.vouchers for role, ledger, _ in v.lines if role != "party"}
    return {"ready": len(plan.vouchers), "ledgers": sorted(ledgers),
            "parties": sorted(parties.values(), key=lambda p: (p["mapped"], p["party_name"].casefold())),
            "new_parties": sum(not p.in_tally for p in saved.values()),
            "skipped": [{"id": i.id, "invoice_number": i.invoice_number, "reason": reason}
                        for i, reason in plan.skipped]}


@router.post("/tally/masters")
def tally_masters(body: TallyMastersIn, user: User = Depends(reviewer), db: Session = Depends(get_db)):
    """Ledgers that Tally does not have yet. Each new party is written once, then marked as in Tally."""
    client = _tally_client(body, user, db, lock=True)
    parties = [p for p in _parties(db, user, client).values() if not p.in_tally]
    accounts = {}
    if body.accounting_ledgers:
        every = ExportIn(format="tally_xml", client_id=client.id, include_exported=True)
        accounts = {ledger: role for v in tally.plan(*_load(every, user, db)).vouchers
                    for role, ledger, _ in v.lines if role != "party"}
    if not parties and not accounts:
        raise HTTPException(404, "There are no new ledgers to create")
    since = db.scalar(select(func.min(Invoice.invoice_date)).where(
        Invoice.firm_id == user.firm_id, Invoice.client_id == client.id)) or date.today()
    company = (client.tally_ledgers or {}).get("company", "")
    content = tally.masters_xml(parties, accounts, since, company)
    for party in parties:
        party.in_tally = True
    record(db, user.firm_id, user.id, "tally_masters", client,
           f"Downloaded {len(parties)} new party and {len(accounts)} other Tally ledgers for {client.name}",
           {"parties": [p.ledger_name for p in parties], "accounts": list(accounts)})
    db.commit()
    return _file(content, "tally-1-masters", client, "tally_xml")


@router.post("")
def create_export(body: ExportIn, user: User = Depends(current_user),
                  db: Session = Depends(get_db)):
    client = None
    if body.format == "tally_xml":
        client = _tally_client(body, user, db)
    elif body.client_id:
        client = get_owned(db, Client, user.firm_id, body.client_id)
    # Locked so that nobody can reopen or export the same rows at the same time.
    rows, lists = _load(body, user, db, lock=True)
    if not rows:
        raise HTTPException(404, "No approved invoices match these filters")
    if body.format == "tally_xml":
        plan = tally.plan(rows, lists)
        if not plan.vouchers:
            raise HTTPException(422, "; ".join(
                f"Invoice {i.invoice_number or '(no number)'}: {why}" for i, why in plan.skipped[:5]))
        saved = _parties(db, user, client)
        missing = sorted({v.party_name for v in plan.vouchers if v.party_key not in saved})
        if missing:
            raise HTTPException(422, "Choose a Tally ledger first for: " + ", ".join(missing[:10])
                                + (f" and {len(missing) - 10} more" if len(missing) > 10 else ""))
        content = tally.vouchers_xml(plan.vouchers, {k: p.ledger_name for k, p in saved.items()},
                                     (client.tally_ledgers or {}).get("company", ""))
        invoices, name = [v.invoice for v in plan.vouchers], "tally-2-vouchers"
    else:
        build = {"csv": exports.to_csv, "xlsx": exports.to_xlsx}
        content, invoices, name = build[body.format](rows, lists), [i for i, _ in rows], "invoices"

    log = ExportLog(firm_id=user.firm_id, user_id=user.id, export_format=body.format,
                    invoice_ids=[str(i.id) for i in invoices], status="success")
    db.add(log)
    for invoice in invoices:
        if invoice.status != "exported":
            invoice.status = "exported"
            invoice.version += 1
        record(db, user.firm_id, user.id, "exported", invoice,
               f"Exported invoice {invoice.invoice_number or '(no number)'} as {body.format}")
    db.commit()

    return _file(content, name, client, body.format)


@router.get("", response_model=list[ExportOut])
def list_exports(user: User = Depends(current_user), db: Session = Depends(get_db)):
    rows = db.execute(firm_select(ExportLog, user.firm_id).add_columns(User.full_name)
                      .join(User, User.id == ExportLog.user_id)
                      .order_by(ExportLog.created_at.desc()).limit(50))
    return [ExportOut(id=e.id, created_at=e.created_at, user_name=name,
                      export_format=e.export_format, invoice_count=len(e.invoice_ids))
            for e, name in rows]
