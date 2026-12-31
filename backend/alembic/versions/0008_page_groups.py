"""Pages and page groups of files that hold several bills

Revision ID: 0008
Revises: 0007
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
revision = '0008'
down_revision = '0007'
branch_labels = None
depends_on = None


def _common() -> list:
    return [
        sa.Column('id', sa.Uuid(), nullable=False),
        sa.Column('firm_id', sa.Uuid(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('document_id', sa.Uuid(), nullable=False),
    ]


def upgrade() -> None:
    op.add_column('documents', sa.Column('grouping_version', sa.Integer(), server_default='0', nullable=False))
    op.create_table(
        'page_groups', *_common(),
        sa.Column('position', sa.Integer(), nullable=False),
        sa.Column('status', sa.String(20), server_default='waiting', nullable=False),
        sa.Column('certainty', sa.String(10), server_default='sure', nullable=False),
        sa.Column('reason', sa.String(500)),
        sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
        sa.Column('error_message', sa.String(500)),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_page_groups')),
        sa.UniqueConstraint('id', 'firm_id', name=op.f('uq_page_groups_id_firm_id')),
        sa.ForeignKeyConstraint(['firm_id'], ['firms.id'], name=op.f('fk_page_groups_firm_id'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['document_id', 'firm_id'], ['documents.id', 'documents.firm_id'],
                                name=op.f('fk_page_groups_document_id_firm_id'), ondelete='CASCADE'),
        sa.CheckConstraint("status IN ('waiting', 'processing', 'extracted', 'failed')",
                           name=op.f('ck_page_groups_status_allowed')),
        sa.CheckConstraint("certainty IN ('sure', 'check', 'confirmed')", name=op.f('ck_page_groups_certainty_allowed')))
    op.create_index(op.f('ix_page_groups_firm_id'), 'page_groups', ['firm_id'])
    op.create_index('ix_page_groups_firm_id_document_id', 'page_groups', ['firm_id', 'document_id'])
    op.create_index('ix_page_groups_status', 'page_groups', ['status'])
    op.create_table(
        'document_pages', *_common(),
        sa.Column('page_number', sa.Integer(), nullable=False),
        sa.Column('ocr_status', sa.String(20), nullable=False),
        sa.Column('ocr_text', sa.Text(), server_default='', nullable=False),
        sa.Column('ocr_lines', postgresql.JSONB(), nullable=False),
        sa.Column('ocr_confidence', sa.Float(), nullable=False),
        sa.Column('is_exact', sa.Boolean(), nullable=False),
        sa.Column('rotation', sa.Integer(), nullable=False),
        sa.Column('assignment', sa.String(10), server_default='review', nullable=False),
        sa.Column('group_id', sa.Uuid()),
        sa.Column('certainty', sa.String(10), server_default='check', nullable=False),
        sa.Column('reason', sa.String(300)),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_document_pages')),
        sa.UniqueConstraint('document_id', 'page_number', name=op.f('uq_document_pages_document_id_page_number')),
        sa.ForeignKeyConstraint(['firm_id'], ['firms.id'], name=op.f('fk_document_pages_firm_id'), ondelete='RESTRICT'),
        sa.ForeignKeyConstraint(['document_id', 'firm_id'], ['documents.id', 'documents.firm_id'],
                                name=op.f('fk_document_pages_document_id_firm_id'), ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['group_id', 'firm_id'], ['page_groups.id', 'page_groups.firm_id'],
                                name=op.f('fk_document_pages_group_id_firm_id'), ondelete='NO ACTION'),
        sa.CheckConstraint("ocr_status IN ('read', 'little_text', 'unclear', 'blank', 'failed')",
                           name=op.f('ck_document_pages_ocr_status_allowed')),
        sa.CheckConstraint("assignment IN ('bill', 'review', 'not_a_bill')",
                           name=op.f('ck_document_pages_assignment_allowed')),
        sa.CheckConstraint("certainty IN ('sure', 'check', 'confirmed')",
                           name=op.f('ck_document_pages_certainty_allowed')),
        sa.CheckConstraint("(assignment = 'bill') = (group_id IS NOT NULL)",
                           name=op.f('ck_document_pages_group_matches_assignment')),
        sa.CheckConstraint('page_number > 0', name=op.f('ck_document_pages_page_number_positive')))
    op.create_index(op.f('ix_document_pages_firm_id'), 'document_pages', ['firm_id'])
    op.create_index('ix_document_pages_firm_id_group_id', 'document_pages', ['firm_id', 'group_id'])
    op.add_column('invoices', sa.Column('page_group_id', sa.Uuid(), nullable=True))
    op.create_foreign_key(op.f('fk_invoices_page_group_id_firm_id'), 'invoices', 'page_groups',
                          ['page_group_id', 'firm_id'], ['id', 'firm_id'], ondelete='RESTRICT')
    op.create_index('ix_invoices_firm_id_page_group_id', 'invoices', ['firm_id', 'page_group_id'])


def downgrade() -> None:
    op.drop_index('ix_invoices_firm_id_page_group_id', table_name='invoices')
    op.drop_constraint(op.f('fk_invoices_page_group_id_firm_id'), 'invoices', type_='foreignkey')
    op.drop_column('invoices', 'page_group_id')
    op.drop_table('document_pages')
    op.drop_table('page_groups')
    op.drop_column('documents', 'grouping_version')
