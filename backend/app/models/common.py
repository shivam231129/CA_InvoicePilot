"""Shared constraint helpers.

Child rows point to their parent using (parent_id, firm_id), so PostgreSQL itself
rejects any row that links to another firm's data.
"""

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, Index, UniqueConstraint


def tenant_key() -> UniqueConstraint:
    return UniqueConstraint("id", "firm_id")


def tenant_fk(column: str, table: str, ondelete: str = "RESTRICT") -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        [column, "firm_id"], [f"{table}.id", f"{table}.firm_id"], ondelete=ondelete
    )


def fk_index(table: str, column: str) -> Index:
    return Index(f"ix_{table}_firm_id_{column}", "firm_id", column)


def one_of(column: str, *values: str) -> CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=f"{column}_allowed")
