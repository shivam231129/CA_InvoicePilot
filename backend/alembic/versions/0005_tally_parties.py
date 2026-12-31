"""Party names and GSTINs mapped to Tally ledgers

Revision ID: 0005
Revises: 0004
"""
from alembic import op
import sqlalchemy as sa
revision = '0005'
down_revision = '0004'
branch_labels = None
depends_on = None

T = 'tally_parties'


def upgrade() -> None:
    op.create_table(T,
        sa.Column('client_id', sa.Uuid(), nullable=False),
        sa.Column('party_key', sa.String(length=210), nullable=False),
        sa.Column('party_name', sa.String(length=200), nullable=False),
        sa.Column('gstin', sa.String(length=15), nullable=True),
        sa.Column('ledger_name', sa.String(length=100), nullable=False),
        sa.Column('parent_group', sa.String(length=100), nullable=False),
        sa.Column('in_tally', sa.Boolean(), nullable=False),
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('firm_id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.ForeignKeyConstraint(['firm_id'], ['firms.id'], name=op.f(f'fk_{T}_firm_id'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['client_id', 'firm_id'], ['clients.id', 'clients.firm_id'], name=op.f(f'fk_{T}_client_id_firm_id'), ondelete='RESTRICT'),
        sa.PrimaryKeyConstraint('id', name=op.f(f'pk_{T}')),
        sa.UniqueConstraint('client_id', 'party_key', name=op.f(f'uq_{T}_client_id_party_key')),
    )
    op.create_index(op.f(f'ix_{T}_firm_id'), T, ['firm_id'])
    op.create_index(f'ix_{T}_firm_id_client_id', T, ['firm_id', 'client_id'])


def downgrade() -> None:
    op.drop_table(T)
