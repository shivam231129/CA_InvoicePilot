import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, FirmMixin, TimestampMixin, UUIDMixin
from app.models.common import fk_index, one_of, tenant_fk, tenant_key


class Firm(UUIDMixin, TimestampMixin, Base):
    __tablename__ = "firms"

    name: Mapped[str] = mapped_column(String(200))
    gstin: Mapped[str | None] = mapped_column(String(15))
    is_active: Mapped[bool] = mapped_column(default=True, server_default="true")


class User(UUIDMixin, FirmMixin, TimestampMixin, Base):
    __tablename__ = "users"

    email: Mapped[str] = mapped_column(String(254))
    full_name: Mapped[str] = mapped_column(String(200))
    password_hash: Mapped[str] = mapped_column(String(255))  # hash only, never the password
    role: Mapped[str] = mapped_column(String(20), default="staff", server_default="staff")
    is_active: Mapped[bool] = mapped_column(default=True, server_default="true")
    # The latest "forgot password" link. Only a hash is stored, and it is cleared once used.
    reset_token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    reset_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (tenant_key(), one_of("role", "admin", "manager", "staff"))


# One account per email address, ignoring upper/lower case.
Index("uq_users_email_lower", func.lower(User.email), unique=True)


class UserSession(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """A signed-in browser. Only a hash of the cookie is stored; deleting the row signs out."""

    __tablename__ = "user_sessions"

    user_id: Mapped[uuid.UUID]
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (tenant_fk("user_id", "users", ondelete="CASCADE"),)


class Client(UUIDMixin, FirmMixin, TimestampMixin, Base):
    __tablename__ = "clients"

    name: Mapped[str] = mapped_column(String(200))
    gstin: Mapped[str | None] = mapped_column(String(15))
    pan: Mapped[str | None] = mapped_column(String(10))
    email: Mapped[str | None] = mapped_column(String(254))
    phone: Mapped[str | None] = mapped_column(String(20))
    # Ledger names used in this client's Tally company; missing keys use the defaults.
    tally_ledgers: Mapped[dict] = mapped_column(JSONB, default=dict, server_default="{}")
    # Empty until someone answers: the tax page asks for it.
    deducts_tds: Mapped[bool | None]
    turnover_over_10cr: Mapped[bool | None]
    is_active: Mapped[bool] = mapped_column(default=True, server_default="true")

    __table_args__ = (
        tenant_key(),
        CheckConstraint("gstin IS NULL OR length(gstin) = 15", name="gstin_length"),
        Index("uq_clients_firm_id_gstin", "firm_id", "gstin", unique=True),
    )


class TallyParty(UUIDMixin, FirmMixin, TimestampMixin, Base):
    """The Tally ledger of one supplier or customer of a client."""

    __tablename__ = "tally_parties"

    client_id: Mapped[uuid.UUID]
    party_key: Mapped[str] = mapped_column(String(210))  # the GSTIN, or the simplified name
    party_name: Mapped[str] = mapped_column(String(200))
    gstin: Mapped[str | None] = mapped_column(String(15))
    ledger_name: Mapped[str] = mapped_column(String(100))
    parent_group: Mapped[str] = mapped_column(String(100))
    in_tally: Mapped[bool]  # False until the ledger is written to a masters file

    __table_args__ = (
        tenant_fk("client_id", "clients"),
        UniqueConstraint("client_id", "party_key"),
        fk_index("tally_parties", "client_id"),
    )
