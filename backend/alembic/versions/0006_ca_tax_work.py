"""Tax decisions per purchase, GSTR-2B statements and client TDS settings

Revision ID: 0006
Revises: 0005
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = '0006'
down_revision = '0005'
branch_labels = None
depends_on = None

MONEY = sa.Numeric(18, 2)


def base(table: str) -> list:
    return [
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('firm_id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['firm_id'], ['firms.id'], name=op.f(f'fk_{table}_firm_id'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f(f'pk_{table}')),
    ]


def link(table: str, column: str, parent: str, ondelete: str = 'RESTRICT'):
    return sa.ForeignKeyConstraint([column, 'firm_id'], [f'{parent}.id', f'{parent}.firm_id'],
                                   name=op.f(f'fk_{table}_{column}_firm_id'), ondelete=ondelete)


def upgrade() -> None:
    op.add_column('clients', sa.Column('deducts_tds', sa.Boolean(), nullable=True))
    op.add_column('clients', sa.Column('turnover_over_10cr', sa.Boolean(), nullable=True))

    t = 'tax_reviews'
    op.create_table(t,
        sa.Column('invoice_id', sa.Uuid(), nullable=False),
        sa.Column('decided_by', sa.Uuid(), nullable=False),
        sa.Column('itc', sa.String(10), nullable=False),
        sa.Column('claim_percent', sa.Numeric(5, 2), server_default='100', nullable=False),
        sa.Column('rcm_rate', sa.Numeric(5, 2), nullable=True),
        sa.Column('rcm_value', MONEY, nullable=True),
        sa.Column('rcm_interstate', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('tds_nature', sa.String(20), server_default='none', nullable=False),
        sa.Column('tds_rate', sa.Numeric(5, 2), nullable=True),
        sa.Column('tds_value', MONEY, nullable=True),
        sa.Column('note', sa.String(1000), nullable=True),
        sa.Column('basis', postgresql.JSONB(), nullable=False),
        *base(t),
        link(t, 'invoice_id', 'invoices', 'CASCADE'), link(t, 'decided_by', 'users'),
        sa.CheckConstraint("itc IN ('claim', 'blocked', 'hold', 'none')", name=op.f(f'ck_{t}_itc_allowed')),
        sa.CheckConstraint('claim_percent BETWEEN 0 AND 100', name=op.f(f'ck_{t}_claim_percent_range')),
        sa.UniqueConstraint('invoice_id', name=op.f(f'uq_{t}_invoice_id')),
    )
    op.create_index(op.f(f'ix_{t}_firm_id'), t, ['firm_id'])
    op.create_index(f'ix_{t}_firm_id_decided_by', t, ['firm_id', 'decided_by'])

    t = 'gstr2b_imports'
    op.create_table(t,
        sa.Column('client_id', sa.Uuid(), nullable=False),
        sa.Column('uploaded_by', sa.Uuid(), nullable=False),
        sa.Column('period', sa.Date(), nullable=False),
        sa.Column('filename', sa.String(255), nullable=False),
        sa.Column('not_read', postgresql.JSONB(), server_default='{}', nullable=False),
        *base(t),
        link(t, 'client_id', 'clients'), link(t, 'uploaded_by', 'users'),
        sa.CheckConstraint('extract(day from period) = 1', name=op.f(f'ck_{t}_period_first_day')),
        sa.UniqueConstraint('id', 'firm_id', name=op.f(f'uq_{t}_id_firm_id')),
        sa.UniqueConstraint('client_id', 'period', name=op.f(f'uq_{t}_client_id_period')),
    )
    op.create_index(op.f(f'ix_{t}_firm_id'), t, ['firm_id'])
    op.create_index(f'ix_{t}_firm_id_client_id', t, ['firm_id', 'client_id'])
    op.create_index(f'ix_{t}_firm_id_uploaded_by', t, ['firm_id', 'uploaded_by'])

    t = 'gstr2b_entries'
    op.create_table(t,
        sa.Column('import_id', sa.Uuid(), nullable=False),
        sa.Column('supplier_gstin', sa.String(15), nullable=False),
        sa.Column('supplier_name', sa.String(200), nullable=True),
        sa.Column('kind', sa.String(12), nullable=False),
        sa.Column('number', sa.String(64), nullable=False),
        sa.Column('document_date', sa.Date(), nullable=True),
        *(sa.Column(f'{name}_amount', MONEY, nullable=False)
          for name in ('total', 'taxable', 'igst', 'cgst', 'sgst', 'cess')),
        sa.Column('itc_available', sa.Boolean(), nullable=False),
        sa.Column('reason', sa.String(300), nullable=True),
        sa.Column('reverse_charge', sa.Boolean(), nullable=False),
        sa.Column('linked_invoice_id', sa.Uuid(), nullable=True),
        *base(t),
        link(t, 'import_id', 'gstr2b_imports', 'CASCADE'), link(t, 'linked_invoice_id', 'invoices'),
        sa.CheckConstraint("kind IN ('invoice', 'credit_note', 'debit_note')", name=op.f(f'ck_{t}_kind_allowed')),
    )
    op.create_index(op.f(f'ix_{t}_firm_id'), t, ['firm_id'])
    op.create_index(f'ix_{t}_firm_id_import_id', t, ['firm_id', 'import_id'])
    op.create_index(f'uq_{t}_linked_invoice_id', t, ['linked_invoice_id'], unique=True)


def downgrade() -> None:
    for table in ('gstr2b_entries', 'gstr2b_imports', 'tax_reviews'):
        op.drop_table(table)
    op.drop_column('clients', 'turnover_over_10cr')
    op.drop_column('clients', 'deducts_tds')
