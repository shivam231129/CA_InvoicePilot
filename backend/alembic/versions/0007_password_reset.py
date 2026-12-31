"""Password reset links

Revision ID: 0007
Revises: 0006
"""
from alembic import op
import sqlalchemy as sa
revision = '0007'
down_revision = '0006'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('users', sa.Column('reset_token_hash', sa.String(64), nullable=True))
    op.add_column('users', sa.Column('reset_expires_at', sa.DateTime(timezone=True), nullable=True))
    op.create_unique_constraint(op.f('uq_users_reset_token_hash'), 'users', ['reset_token_hash'])


def downgrade() -> None:
    op.drop_constraint(op.f('uq_users_reset_token_hash'), 'users', type_='unique')
    op.drop_column('users', 'reset_expires_at')
    op.drop_column('users', 'reset_token_hash')
