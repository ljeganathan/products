"""fd_bank_import: where a deposit came from, and how to recognise it in the next bank file

Revision ID: d7a3b5e8f241
Revises: c4f8a2d6e913
Create Date: 2026-12-17 14:00:00
"""
from alembic import op
import sqlalchemy as sa

revision = 'd7a3b5e8f241'
down_revision = 'c4f8a2d6e913'
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Additive and backward compatible: existing rows become source MANUAL with no import key.
    op.add_column('fixed_deposits', sa.Column('source', sa.String(length=8), server_default='MANUAL', nullable=False))
    op.add_column('fixed_deposits', sa.Column('account_last4', sa.String(length=4), nullable=True))
    op.add_column('fixed_deposits', sa.Column('import_key', sa.String(length=64), nullable=True))
    op.create_check_constraint(op.f('ck_fixed_deposits_source_valid'), 'fixed_deposits', "source IN ('MANUAL','IMPORT')")
    op.create_index('uq_fixed_deposits_import_key', 'fixed_deposits', ['family_id', 'import_key'], unique=True, postgresql_where=sa.text('import_key IS NOT NULL'))


def downgrade() -> None:
    op.drop_index('uq_fixed_deposits_import_key', table_name='fixed_deposits', postgresql_where=sa.text('import_key IS NOT NULL'))
    op.drop_constraint(op.f('ck_fixed_deposits_source_valid'), 'fixed_deposits', type_='check')
    op.drop_column('fixed_deposits', 'import_key')
    op.drop_column('fixed_deposits', 'account_last4')
    op.drop_column('fixed_deposits', 'source')
