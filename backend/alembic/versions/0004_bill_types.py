"""More bill types, IRN, supplier PAN, and unit and tax amounts on line items

Revision ID: 0004
Revises: 0003
"""
from alembic import op
import sqlalchemy as sa
revision = '0004'
down_revision = '0003'
branch_labels = None
depends_on = None

CHECK = 'ck_invoices_document_type_allowed'
TAXES = ('cgst_amount', 'sgst_amount', 'igst_amount', 'cess_amount')


def upgrade() -> None:
    op.drop_constraint(op.f(CHECK), 'invoices', type_='check')
    op.alter_column('invoices', 'document_type', type_=sa.String(length=20), existing_type=sa.String(length=15),
                    existing_nullable=False, existing_server_default='invoice')
    op.create_check_constraint(op.f(CHECK), 'invoices',
        "document_type IN ('invoice', 'bill_of_supply', 'retail_receipt', 'unregistered_bill', "
        "'credit_note', 'debit_note')")
    op.add_column('invoices', sa.Column('irn', sa.String(length=64), nullable=True))
    op.add_column('invoices', sa.Column('supplier_pan', sa.String(length=10), nullable=True))
    op.add_column('invoice_items', sa.Column('unit', sa.String(length=20), nullable=True))
    for column in TAXES:
        op.add_column('invoice_items', sa.Column(column, sa.Numeric(precision=18, scale=2), nullable=True))


def downgrade() -> None:
    for column in (*TAXES, 'unit'):
        op.drop_column('invoice_items', column)
    op.drop_column('invoices', 'supplier_pan')
    op.drop_column('invoices', 'irn')
    op.drop_constraint(op.f(CHECK), 'invoices', type_='check')
    # The older version knows these only as invoices.
    op.execute("UPDATE invoices SET document_type = 'invoice' "
               "WHERE document_type NOT IN ('invoice', 'credit_note', 'debit_note')")
    op.alter_column('invoices', 'document_type', type_=sa.String(length=15), existing_type=sa.String(length=20),
                    existing_nullable=False, existing_server_default='invoice')
    op.create_check_constraint(op.f(CHECK), 'invoices',
                               "document_type IN ('invoice', 'credit_note', 'debit_note')")
