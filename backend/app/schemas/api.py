import re
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.invoice_processing.schema import DocumentType, to_text
from app.utils.gst import PAN_RE, gstin_problem

InvoiceType = Literal["purchase", "sales"]
Role = Literal["admin", "manager", "staff"]


def _blank_to_none(value):
    return to_text(value, 10_000) if isinstance(value, str) else value


def _code(value):
    value = _blank_to_none(value)
    return value.replace(" ", "").upper() if isinstance(value, str) else value


def _gstin(value: str) -> str:
    if problem := gstin_problem(value):
        raise ValueError(f"GSTIN {problem}")
    return value


def _pan(value: str) -> str:
    if not PAN_RE.match(value):
        raise ValueError("PAN should look like ABCDE1234F")
    return value


def _email(value: str) -> str:
    value = value.strip().lower()
    if len(value) > 254 or not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", value):
        raise ValueError("Enter a valid email address")
    return value


def Text(limit: int):
    return Annotated[str | None, Field(max_length=limit), BeforeValidator(_blank_to_none)]


def RequiredText(limit: int):
    return Annotated[str, Field(min_length=1, max_length=limit), BeforeValidator(_blank_to_none)]


Email = Annotated[str, AfterValidator(_email)]
OptionalEmail = Annotated[Email | None, BeforeValidator(_blank_to_none)]
OptionalGstin = Annotated[Annotated[str, AfterValidator(_gstin)] | None, BeforeValidator(_code)]
OptionalPan = Annotated[Annotated[str, AfterValidator(_pan)] | None, BeforeValidator(_code)]
Password = Annotated[str, Field(min_length=10, max_length=128)]
def _number(value):
    """People type 1,25,000.00 as it is printed."""
    value = _blank_to_none(value)
    return value.replace(",", "").removeprefix("₹").strip() if isinstance(value, str) else value


def Number(digits: int, places: int):
    return Annotated[Annotated[Decimal, Field(max_digits=digits, decimal_places=places)] | None,
                     BeforeValidator(_number)]


Money = Number(18, 2)
Rate = Annotated[Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)] | None,
                 BeforeValidator(_number)]
Hsn = Annotated[Annotated[str, Field(pattern=r"^\d{1,8}$")] | None, BeforeValidator(_code)]
Irn = Annotated[Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")] | None,
                BeforeValidator(lambda value: (_code(value) or "").lower() or None)]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- sign-in and users ---
class RegisterIn(BaseModel):
    firm_name: RequiredText(200)
    full_name: RequiredText(200)
    email: Email
    password: Password


class LoginIn(BaseModel):
    email: Annotated[str, Field(max_length=254)]
    password: Annotated[str, Field(max_length=128)]


class ForgotIn(BaseModel):
    email: Annotated[str, Field(max_length=254)]


class ResetIn(BaseModel):
    token: Annotated[str, Field(max_length=200)]
    new_password: Password


class PasswordChangeIn(BaseModel):
    current_password: Annotated[str, Field(max_length=128)]
    new_password: Password


class UserIn(BaseModel):
    full_name: RequiredText(200)
    email: Email
    password: Password
    role: Role = "staff"


class UserPatch(BaseModel):
    full_name: RequiredText(200) = None
    role: Role = None
    is_active: bool = None
    password: Password = None


class UserOut(Out):
    id: uuid.UUID
    full_name: str
    email: str
    role: str
    is_active: bool


class MeOut(UserOut):
    firm_name: str
    engine: str


# --- clients ---
class ClientIn(BaseModel):
    name: RequiredText(200)
    gstin: OptionalGstin = None
    pan: OptionalPan = None
    email: OptionalEmail = None
    phone: Text(20) = None
    tally_ledgers: dict[Annotated[str, Field(max_length=20)], Text(100)] = {}
    deducts_tds: Annotated[bool | None, BeforeValidator(_blank_to_none)] = None
    turnover_over_10cr: Annotated[bool | None, BeforeValidator(_blank_to_none)] = None


class ClientPatch(ClientIn):
    name: RequiredText(200) = None
    is_active: bool = None


class ClientDelete(BaseModel):
    confirm_name: RequiredText(200)


class ClientOut(Out):
    id: uuid.UUID
    name: str
    gstin: str | None
    pan: str | None
    email: str | None
    phone: str | None
    tally_ledgers: dict
    deducts_tds: bool | None
    turnover_over_10cr: bool | None
    is_active: bool
    document_count: int = 0
    to_review: int = 0


# --- documents and invoices ---
class DocumentOut(Out):
    id: uuid.UUID
    client_id: uuid.UUID
    client_name: str = ""
    original_filename: str
    mime_type: str
    size_bytes: int
    page_count: int
    invoice_type: str
    status: str
    error_message: str | None
    created_at: datetime
    invoice_ids: list[uuid.UUID] = []
    # Only for a PDF of several pages.
    pages_read: int | None = None
    to_check: int = 0


class PageOut(Out):
    page_number: int
    ocr_status: str
    ocr_confidence: float
    assignment: str
    group_id: uuid.UUID | None
    certainty: str
    reason: str | None


class PageGroupOut(Out):
    id: uuid.UUID
    position: int
    status: str
    certainty: str
    reason: str | None
    error_message: str | None
    pages: list[int] = []
    invoices: list["PageInvoice"] = []


class PageInvoice(BaseModel):
    id: uuid.UUID
    invoice_number: str | None
    supplier_name: str | None
    total_amount: Decimal | None
    status: str
    worked_on: bool  # reading its pages again would lose someone's work


class PageSummary(BaseModel):
    total_pages: int
    pages_read: int
    ocr_failed: list[int]
    invoices_detected: int
    pages_in_invoices: int
    unidentified: list[int]
    not_a_bill: list[int]
    not_processed: list[int]
    failures: int
    to_check: int
    waiting: int
    problems: list[str]


class DocumentPagesOut(BaseModel):
    document: DocumentOut
    version: int
    summary: PageSummary
    pages: list[PageOut]
    bills: list[PageGroupOut]


PageNumbers = Annotated[list[Annotated[int, Field(ge=1)]], Field(max_length=1000)]


class RegroupIn(BaseModel):
    """The whole sorting. A page that is in neither list is left for checking."""
    version: int
    bills: Annotated[list[PageNumbers], Field(max_length=1000)]
    not_a_bill: PageNumbers = []
    discard_changes: bool = False  # also replace bills that someone has corrected


class ItemIn(BaseModel):
    description: Text(500) = None
    hsn_sac: Hsn = None
    quantity: Number(18, 3) = None
    unit: Text(20) = None
    unit_price: Number(18, 4) = None
    discount_amount: Money = None
    tax_rate: Rate = None
    taxable_amount: Money = None
    cgst_amount: Money = None
    sgst_amount: Money = None
    igst_amount: Money = None
    cess_amount: Money = None
    total_amount: Money = None


class TaxLineIn(BaseModel):
    hsn_sac: Hsn = None
    tax_rate: Rate = None
    taxable_amount: Money = None
    cgst_amount: Money = None
    sgst_amount: Money = None
    igst_amount: Money = None
    cess_amount: Money = None


class ChargeIn(BaseModel):
    label: Text(100) = None
    amount: Money = None
    is_taxable: Annotated[bool | None, BeforeValidator(_blank_to_none)] = None
    tax_rate: Rate = None


class ItemOut(ItemIn, Out):
    pass


class TaxLineOut(TaxLineIn, Out):
    pass


class ChargeOut(ChargeIn, Out):
    pass


# Invoice GSTINs are not rejected when wrong: they are flagged, because the document may
# really carry a wrong GSTIN.
LooseGstin = Annotated[Annotated[str, Field(max_length=15)] | None, BeforeValidator(_code)]


class InvoicePatch(BaseModel):
    version: int
    invoice_type: InvoiceType = None
    document_type: DocumentType = None
    reverse_charge: bool = None
    is_sez: bool = None
    invoice_number: Text(64) = None
    invoice_date: Annotated[date | None, BeforeValidator(_blank_to_none)] = None
    irn: Irn = None
    supplier_name: Text(200) = None
    supplier_pan: OptionalPan = None
    supplier_gstin: LooseGstin = None
    buyer_name: Text(200) = None
    buyer_gstin: LooseGstin = None
    place_of_supply: Text(100) = None
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$"), BeforeValidator(_code)] = None
    taxable_amount: Money = None
    cgst_amount: Money = None
    sgst_amount: Money = None
    igst_amount: Money = None
    cess_amount: Money = None
    discount_amount: Money = None
    tcs_amount: Money = None
    round_off_amount: Money = None
    total_amount: Money = None
    ledger_name: Text(100) = None
    items: Annotated[list[ItemIn], Field(max_length=500)] = None
    tax_lines: Annotated[list[TaxLineIn], Field(max_length=100)] = None
    charges: Annotated[list[ChargeIn], Field(max_length=50)] = None


class DecisionIn(BaseModel):
    version: int
    decision: Literal["approved", "returned", "rejected", "reopened"]
    comment: Text(1000) = None


class DuplicateIn(BaseModel):
    status: Literal["confirmed", "dismissed", "open"]


class IssueOut(Out):
    field_name: str | None
    code: str
    message: str
    severity: str


class DuplicateOut(BaseModel):
    id: uuid.UUID
    score: Decimal
    reason: str
    status: str
    other_id: uuid.UUID
    other_number: str | None
    other_date: date | None
    other_total: Decimal | None
    other_status: str


class HistoryOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    user_name: str | None
    action: str
    entity_type: str
    entity_id: uuid.UUID
    summary: str
    details: dict
    has_invoice: bool  # False when it is about something else, or the invoice was deleted


class InvoiceRow(Out):
    id: uuid.UUID
    client_id: uuid.UUID
    client_name: str = ""
    invoice_type: str
    invoice_number: str | None
    invoice_date: date | None
    supplier_name: str | None
    buyer_name: str | None
    currency: str
    taxable_amount: Decimal | None
    total_amount: Decimal | None
    status: str
    created_at: datetime
    errors: int = 0
    warnings: int = 0
    duplicates: int = 0


class InvoicePage(BaseModel):
    total: int
    invoices: list[InvoiceRow]


class InvoiceOut(InvoiceRow):
    version: int
    document_type: str
    reverse_charge: bool
    is_sez: bool
    irn: str | None
    supplier_pan: str | None
    supplier_gstin: str | None
    buyer_gstin: str | None
    place_of_supply: str | None
    cgst_amount: Decimal | None
    sgst_amount: Decimal | None
    igst_amount: Decimal | None
    cess_amount: Decimal | None
    discount_amount: Decimal | None
    tcs_amount: Decimal | None
    round_off_amount: Decimal | None
    ledger_name: str | None
    extracted_data: dict | None
    document: DocumentOut
    page_group_id: uuid.UUID | None
    page_numbers: list[int] = []  # its own pages in a longer file
    items: list[ItemOut]
    tax_lines: list[TaxLineOut]
    charges: list[ChargeOut]
    issues: list[IssueOut]
    duplicate_matches: list[DuplicateOut]
    history: list[HistoryOut]


# --- export ---
class ExportIn(BaseModel):
    format: Literal["xlsx", "csv", "tally_xml"]
    client_id: uuid.UUID | None = None
    invoice_type: InvoiceType | None = None
    date_from: date | None = None
    date_to: date | None = None
    include_exported: bool = False


class ExportOut(BaseModel):
    id: uuid.UUID
    created_at: datetime
    user_name: str
    export_format: str
    invoice_count: int


# --- Tally ---
class TallyPartyIn(BaseModel):
    party_name: RequiredText(200)
    gstin: LooseGstin = None
    ledger_name: RequiredText(100)
    parent_group: RequiredText(100) = "Sundry Creditors"
    in_tally: bool


class TallyPartyOut(TallyPartyIn, Out):
    id: uuid.UUID


class TallyMastersIn(BaseModel):
    client_id: uuid.UUID
    accounting_ledgers: bool = False


class TallyCheckParty(BaseModel):
    party_name: str
    gstin: str | None
    ledger_name: str
    parent_group: str
    in_tally: bool | None  # empty until someone decides
    mapped: bool
    similar_to: str | None
    invoices: int


class TallySkipped(BaseModel):
    id: uuid.UUID
    invoice_number: str | None
    reason: str


class TallyCheckOut(BaseModel):
    ready: int
    ledgers: list[str]
    parties: list[TallyCheckParty]
    new_parties: int
    skipped: list[TallySkipped]


# --- tax ---
TdsNature = Literal["none", "contractor", "professional", "technical", "director", "commission",
                    "rent_property", "rent_machinery", "goods"]
Positive = Annotated[Annotated[Decimal, Field(ge=0, max_digits=18, decimal_places=2)] | None, BeforeValidator(_number)]


class TaxReviewIn(BaseModel):
    version: int
    itc: Literal["claim", "blocked", "hold", "none", "reverse"]
    claim_percent: Annotated[Decimal, Field(gt=0, le=100, max_digits=5, decimal_places=2)] = Decimal(100)
    rcm: bool = False
    rcm_rate: Rate = None
    rcm_value: Positive = None
    rcm_interstate: bool = False
    tds_nature: TdsNature = "none"
    tds_rate: Rate = None
    tds_value: Positive = None
    note: Text(1000) = None

    @model_validator(mode="after")
    def complete(self):
        if self.rcm and not self.rcm_rate:
            raise ValueError("Enter the GST rate for reverse charge")
        if self.tds_value and self.tds_nature == "none":
            raise ValueError("Choose the kind of payment for TDS")
        if self.tds_value and not self.tds_rate:
            raise ValueError("Enter the TDS rate")
        return self


class TaxMonthIn(BaseModel):
    client_id: uuid.UUID
    period: Annotated[str, Field(max_length=7)]


class TaxAcceptIn(TaxMonthIn):
    invoice_ids: Annotated[list[uuid.UUID], Field(max_length=1000)]


class TaxLinkIn(BaseModel):
    entry_id: uuid.UUID
    invoice_id: uuid.UUID | None
