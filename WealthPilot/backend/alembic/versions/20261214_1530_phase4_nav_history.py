"""phase4_nav_history

Revision ID: a4c9e1b7d2f3
Revises: f31fdd9d4fb4
Create Date: 2026-12-14 15:30:00
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = 'a4c9e1b7d2f3'
down_revision = 'f31fdd9d4fb4'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('amcs', sa.Column('amfi_portal_id', sa.Integer(), nullable=True))
    op.create_table('nav_update_logs',
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('source', sa.String(length=20), server_default='AMFI', nullable=False),
    sa.Column('status', sa.String(length=10), server_default='RUNNING', nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('progress', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('rows_total', sa.Integer(), server_default='0', nullable=False),
    sa.Column('rows_inserted', sa.Integer(), server_default='0', nullable=False),
    sa.Column('rows_unchanged', sa.Integer(), server_default='0', nullable=False),
    sa.Column('rows_corrected', sa.Integer(), server_default='0', nullable=False),
    sa.Column('error', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.CheckConstraint("kind IN ('BACKFILL','DAILY')", name=op.f('ck_nav_update_logs_kind_valid')),
    sa.CheckConstraint("status IN ('RUNNING','SUCCEEDED','FAILED')", name=op.f('ck_nav_update_logs_status_valid')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_nav_update_logs'))
    )
    op.create_table('nav_history',
    sa.Column('scheme_id', sa.UUID(), nullable=False),
    sa.Column('nav_date', sa.Date(), nullable=False),
    sa.Column('nav', sa.Numeric(precision=18, scale=6), nullable=False),
    sa.Column('source', sa.String(length=20), server_default='AMFI', nullable=False),
    sa.Column('log_id', sa.UUID(), nullable=True),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('is_current', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('recorded_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.ForeignKeyConstraint(['log_id'], ['nav_update_logs.id'], name=op.f('fk_nav_history_log_id_nav_update_logs'), ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['scheme_id'], ['mutual_fund_schemes.id'], name=op.f('fk_nav_history_scheme_id_mutual_fund_schemes'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_nav_history'))
    )
    op.create_index(op.f('ix_nav_history_log_id'), 'nav_history', ['log_id'], unique=False)
    op.create_index('uq_nav_history_current', 'nav_history', ['scheme_id', 'nav_date'], unique=True, postgresql_where=sa.text('is_current'))
    # Append-only: no deletes; an update may only retire a row (is_current true -> false).
    op.execute("""
    CREATE FUNCTION nav_history_guard() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'nav_history is append-only (delete refused)';
      END IF;
      IF NEW.is_current = false AND OLD.is_current = true
         AND NEW.scheme_id = OLD.scheme_id AND NEW.nav_date = OLD.nav_date
         AND NEW.nav = OLD.nav AND NEW.version = OLD.version THEN
        RETURN NEW;
      END IF;
      RAISE EXCEPTION 'nav_history is append-only (only is_current true->false is allowed)';
    END $$;
    """)
    op.execute("CREATE TRIGGER trg_nav_history_guard BEFORE UPDATE OR DELETE ON nav_history FOR EACH ROW EXECUTE FUNCTION nav_history_guard()")


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS trg_nav_history_guard ON nav_history")
    op.execute("DROP FUNCTION IF EXISTS nav_history_guard()")
    op.drop_index('uq_nav_history_current', table_name='nav_history', postgresql_where=sa.text('is_current'))
    op.drop_index(op.f('ix_nav_history_log_id'), table_name='nav_history')
    op.drop_table('nav_history')
    op.drop_table('nav_update_logs')
    op.drop_column('amcs', 'amfi_portal_id')
