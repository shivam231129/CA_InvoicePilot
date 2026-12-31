"""B2B details: tax rows, other charges, discount, TCS, reverse charge, document type

Revision ID: 0003
Revises: 0002
"""
from alembic import op
import sqlalchemy as sa
revision = '0003'
down_revision = '0002'
branch_labels = None
depends_on = None

MONEY = sa.Numeric(precision=18, scale=2)
RATE = sa.Numeric(precision=5, scale=2)


def _child_table(name, *columns):
    op.create_table(name,
        sa.Column('invoice_id', sa.Uuid(), nullable=False),
        sa.Column('line_number', sa.Integer(), nullable=False),
        *columns,
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('firm_id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['firm_id'], ['firms.id'], name=op.f(f'fk_{name}_firm_id'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['invoice_id', 'firm_id'], ['invoices.id', 'invoices.firm_id'], name=op.f(f'fk_{name}_invoice_id_firm_id'), ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id', name=op.f(f'pk_{name}')),
        sa.UniqueConstraint('invoice_id', 'line_number', name=op.f(f'uq_{name}_invoice_id_line_number')),
    )
    op.create_index(op.f(f'ix_{name}_firm_id'), name, ['firm_id'])
    op.create_index(f'ix_{name}_firm_id_invoice_id', name, ['firm_id', 'invoice_id'])


def upgrade() -> None:
    op.add_column('invoices', sa.Column('document_type', sa.String(length=15), server_default='invoice', nullable=False))
    op.create_check_constraint(op.f('ck_invoices_document_type_allowed'), 'invoices',
                               "document_type IN ('invoice', 'credit_note', 'debit_note')")
    op.add_column('invoices', sa.Column('reverse_charge', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('invoices', sa.Column('is_sez', sa.Boolean(), server_default='false', nullable=False))
    op.add_column('invoices', sa.Column('discount_amount', MONEY, nullable=True))
    op.add_column('invoices', sa.Column('tcs_amount', MONEY, nullable=True))
    op.add_column('invoice_items', sa.Column('discount_amount', MONEY, nullable=True))
    _child_table('invoice_tax_lines',
        sa.Column('hsn_sac', sa.String(length=8), nullable=True),
        sa.Column('tax_rate', RATE, nullable=True),
        *(sa.Column(f'{c}_amount', MONEY, nullable=True) for c in ('taxable', 'cgst', 'sgst', 'igst', 'cess')))
    _child_table('invoice_charges',
        sa.Column('label', sa.String(length=100), nullable=True),
        sa.Column('amount', MONEY, nullable=True),
        sa.Column('is_taxable', sa.Boolean(), nullable=True),
        sa.Column('tax_rate', RATE, nullable=True))


def downgrade() -> None:
    op.drop_table('invoice_charges')
    op.drop_table('invoice_tax_lines')
    op.drop_column('invoice_items', 'discount_amount')
    op.drop_constraint(op.f('ck_invoices_document_type_allowed'), 'invoices', type_='check')
    for column in ('tcs_amount', 'discount_amount', 'is_sez', 'reverse_charge', 'document_type'):
        op.drop_column('invoices', column)
