"""phase one: sessions, audit log, manager role, review workflow

Revision ID: 0002
Revises: 0001
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None

# table, constraint, column, new values, old values
CHECKS = [
    ("users", "ck_users_role_allowed", "role", ("admin", "manager", "staff"), ("admin", "staff")),
    ("invoices", "ck_invoices_status_allowed", "status",
     ("pending_review", "corrected", "returned", "approved", "rejected", "exported"),
     ("pending_review", "approved", "rejected")),
    ("approvals", "ck_approvals_decision_allowed", "decision",
     ("approved", "returned", "rejected", "reopened"), ("approved", "rejected", "reopened")),
]


def _set_check(table, name, column, values):
    allowed = ", ".join(f"'{v}'" for v in values)
    op.drop_constraint(op.f(name), table, type_="check")
    op.create_check_constraint(op.f(name), table, f"{column} IN ({allowed})")


def _base_columns():
    return [
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('firm_id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    ]


def upgrade() -> None:
    for table, name, column, new, _ in CHECKS:
        _set_check(table, name, column, new)

    op.add_column('clients', sa.Column('phone', sa.String(length=20), nullable=True))
    op.add_column('clients', sa.Column('tally_ledgers', postgresql.JSONB(), server_default='{}', nullable=False))

    op.add_column('documents', sa.Column('invoice_type', sa.String(length=10), server_default='purchase', nullable=False))
    op.add_column('documents', sa.Column('page_count', sa.Integer(), server_default='1', nullable=False))
    op.add_column('documents', sa.Column('attempts', sa.Integer(), server_default='0', nullable=False))
    op.add_column('documents', sa.Column('error_message', sa.String(length=500), nullable=True))
    op.create_check_constraint(op.f('ck_documents_invoice_type_allowed'), 'documents', "invoice_type IN ('purchase', 'sales')")

    op.add_column('invoices', sa.Column('invoice_type', sa.String(length=10), server_default='purchase', nullable=False))
    op.add_column('invoices', sa.Column('buyer_name', sa.String(length=200), nullable=True))
    op.add_column('invoices', sa.Column('round_off_amount', sa.Numeric(precision=18, scale=2), nullable=True))
    op.add_column('invoices', sa.Column('ledger_name', sa.String(length=100), nullable=True))
    op.add_column('invoices', sa.Column('version', sa.Integer(), server_default='1', nullable=False))
    op.create_check_constraint(op.f('ck_invoices_invoice_type_allowed'), 'invoices', "invoice_type IN ('purchase', 'sales')")

    op.create_table('user_sessions',
        sa.Column('user_id', sa.Uuid(), nullable=False),
        sa.Column('token_hash', sa.String(length=64), nullable=False),
        sa.Column('expires_at', sa.DateTime(timezone=True), nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(['firm_id'], ['firms.id'], name=op.f('fk_user_sessions_firm_id'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['user_id', 'firm_id'], ['users.id', 'users.firm_id'], name=op.f('fk_user_sessions_user_id_firm_id'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_user_sessions')),
        sa.UniqueConstraint('token_hash', name=op.f('uq_user_sessions_token_hash')),
    )
    op.create_index(op.f('ix_user_sessions_firm_id'), 'user_sessions', ['firm_id'])

    op.create_table('audit_logs',
        sa.Column('user_id', sa.Uuid(), nullable=True),
        sa.Column('action', sa.String(length=50), nullable=False),
        sa.Column('entity_type', sa.String(length=30), nullable=False),
        sa.Column('entity_id', sa.Uuid(), nullable=False),
        sa.Column('summary', sa.String(length=500), nullable=False),
        sa.Column('details', postgresql.JSONB(), server_default='{}', nullable=False),
        *_base_columns(),
        sa.ForeignKeyConstraint(['firm_id'], ['firms.id'], name=op.f('fk_audit_logs_firm_id'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['user_id', 'firm_id'], ['users.id', 'users.firm_id'], name=op.f('fk_audit_logs_user_id_firm_id'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_logs')),
    )
    op.create_index(op.f('ix_audit_logs_firm_id'), 'audit_logs', ['firm_id'])
    op.create_index('ix_audit_logs_firm_id_created_at', 'audit_logs', ['firm_id', 'created_at'])
    op.create_index('ix_audit_logs_firm_id_entity_id', 'audit_logs', ['firm_id', 'entity_id'])


def downgrade() -> None:
    op.drop_table('audit_logs')
    op.drop_table('user_sessions')
    op.drop_constraint(op.f('ck_invoices_invoice_type_allowed'), 'invoices', type_='check')
    for column in ('version', 'ledger_name', 'round_off_amount', 'buyer_name', 'invoice_type'):
        op.drop_column('invoices', column)
    op.drop_constraint(op.f('ck_documents_invoice_type_allowed'), 'documents', type_='check')
    for column in ('error_message', 'attempts', 'page_count', 'invoice_type'):
        op.drop_column('documents', column)
    op.drop_column('clients', 'tally_ledgers')
    op.drop_column('clients', 'phone')

    # Map values that the old schema does not know before restoring its checks.
    op.execute("UPDATE users SET role = 'staff' WHERE role = 'manager'")
    op.execute("UPDATE invoices SET status = 'pending_review' WHERE status IN ('corrected', 'returned')")
    op.execute("UPDATE invoices SET status = 'approved' WHERE status = 'exported'")
    op.execute("UPDATE approvals SET decision = 'reopened' WHERE decision = 'returned'")
    for table, name, column, _, old in CHECKS:
        _set_check(table, name, column, old)
