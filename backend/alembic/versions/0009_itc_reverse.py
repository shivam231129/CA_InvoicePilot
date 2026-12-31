"""Tax decision "reverse" for credit notes

Revision ID: 0009
Revises: 0008
"""
from alembic import op
revision = '0009'
down_revision = '0008'
branch_labels = None
depends_on = None

NAME = 'ck_tax_reviews_itc_allowed'


def upgrade() -> None:
    op.drop_constraint(op.f(NAME), 'tax_reviews', type_='check')
    op.create_check_constraint(op.f(NAME), 'tax_reviews', "itc IN ('claim', 'blocked', 'hold', 'none', 'reverse')")


def downgrade() -> None:
    # Before this version a confirmed credit note was stored as "claim", and it reduced the credit all the same.
    op.execute("UPDATE tax_reviews SET itc = 'claim' WHERE itc = 'reverse'")
    op.drop_constraint(op.f(NAME), 'tax_reviews', type_='check')
    op.create_check_constraint(op.f(NAME), 'tax_reviews', "itc IN ('claim', 'blocked', 'hold', 'none')")
