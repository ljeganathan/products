"""baseline_identity_tenancy_audit

Revision ID: 0613779532f0
Revises: 
Create Date: 2026-12-14 08:30:19.444261
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = '0613779532f0'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    # --- hand-written: extensions and shared trigger functions (must precede tables) ---
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    op.execute(
        "CREATE FUNCTION set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$ "
        "BEGIN NEW.updated_at = now(); RETURN NEW; END $$"
    )
    op.execute(
        "CREATE FUNCTION forbid_modification() RETURNS trigger LANGUAGE plpgsql AS $$ "
        "BEGIN RAISE EXCEPTION '% on % is not allowed (append-only table)', TG_OP, TG_TABLE_NAME; END $$"
    )

    op.create_table('families',
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('base_currency', sa.String(length=3), server_default='INR', nullable=False),
    sa.Column('settings', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_families'))
    )
    op.create_table('users',
    sa.Column('email', postgresql.CITEXT(), nullable=False),
    sa.Column('password_hash', sa.String(length=255), nullable=False),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('last_login_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('failed_logins', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('locked_until', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('email', name=op.f('uq_users_email'))
    )
    op.create_table('audit_logs',
    sa.Column('at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('user_id', sa.UUID(), nullable=True),
    sa.Column('family_id', sa.UUID(), nullable=True),
    sa.Column('entity_type', sa.String(length=60), nullable=False),
    sa.Column('entity_id', sa.String(length=64), nullable=True),
    sa.Column('action', sa.String(length=40), nullable=False),
    sa.Column('before', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('after', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('request_id', sa.String(length=64), nullable=True),
    sa.Column('ip', postgresql.INET(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.ForeignKeyConstraint(['family_id'], ['families.id'], name=op.f('fk_audit_logs_family_id_families'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_audit_logs_user_id_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_logs'))
    )
    op.create_index(op.f('ix_audit_logs_family_id'), 'audit_logs', ['family_id'], unique=False)
    op.create_index(op.f('ix_audit_logs_user_id'), 'audit_logs', ['user_id'], unique=False)
    op.create_table('family_access',
    sa.Column('user_id', sa.UUID(), nullable=False),
    sa.Column('family_id', sa.UUID(), nullable=False),
    sa.Column('role', sa.String(length=10), nullable=False),
    sa.Column('member_scope', sa.String(length=10), server_default='ALL', nullable=False),
    sa.Column('granted_by', sa.UUID(), nullable=True),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("member_scope IN ('ALL','LISTED')", name=op.f('ck_family_access_member_scope_valid')),
    sa.CheckConstraint("role IN ('OWNER','EDITOR','VIEWER')", name=op.f('ck_family_access_role_valid')),
    sa.ForeignKeyConstraint(['family_id'], ['families.id'], name=op.f('fk_family_access_family_id_families'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['granted_by'], ['users.id'], name=op.f('fk_family_access_granted_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['user_id'], ['users.id'], name=op.f('fk_family_access_user_id_users'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_family_access')),
    sa.UniqueConstraint('user_id', 'family_id', name='uq_family_access_user_family')
    )
    op.create_index(op.f('ix_family_access_family_id'), 'family_access', ['family_id'], unique=False)
    op.create_index(op.f('ix_family_access_granted_by'), 'family_access', ['granted_by'], unique=False)
    op.create_index(op.f('ix_family_access_user_id'), 'family_access', ['user_id'], unique=False)
    op.create_table('family_members',
    sa.Column('family_id', sa.UUID(), nullable=False),
    sa.Column('display_name', sa.String(length=120), nullable=False),
    sa.Column('relationship', sa.String(length=40), nullable=True),
    sa.Column('pan_enc', sa.LargeBinary(), nullable=True),
    sa.Column('pan_hash', sa.LargeBinary(), nullable=True),
    sa.Column('pan_last4', sa.String(length=4), nullable=True),
    sa.Column('dob', sa.Date(), nullable=True),
    sa.Column('is_active', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('id', sa.UUID(), server_default=sa.text('gen_random_uuid()'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint('pan_enc IS NULL OR octet_length(pan_enc) >= 29', name=op.f('ck_family_members_pan_enc_not_plaintext')),
    sa.ForeignKeyConstraint(['family_id'], ['families.id'], name=op.f('fk_family_members_family_id_families'), ondelete='RESTRICT'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_family_members')),
    sa.UniqueConstraint('family_id', 'pan_hash', name='uq_family_members_family_pan'),
    sa.UniqueConstraint('id', 'family_id', name='uq_family_members_id_family')
    )
    op.create_index(op.f('ix_family_members_family_id'), 'family_members', ['family_id'], unique=False)
    op.create_table('family_access_members',
    sa.Column('access_id', sa.UUID(), nullable=False),
    sa.Column('member_id', sa.UUID(), nullable=False),
    sa.ForeignKeyConstraint(['access_id'], ['family_access.id'], name=op.f('fk_family_access_members_access_id_family_access'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['member_id'], ['family_members.id'], name=op.f('fk_family_access_members_member_id_family_members'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('access_id', 'member_id', name=op.f('pk_family_access_members'))
    )
    op.create_index(op.f('ix_family_access_members_member_id'), 'family_access_members', ['member_id'], unique=False)

    # --- hand-written: updated_at maintenance and append-only audit log ---
    for table in ("families", "users", "family_members", "family_access"):
        op.execute(
            f"CREATE TRIGGER trg_{table}_set_updated_at BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION set_updated_at()"
        )
    op.execute(
        "CREATE TRIGGER trg_audit_logs_append_only BEFORE UPDATE OR DELETE ON audit_logs "
        "FOR EACH ROW EXECUTE FUNCTION forbid_modification()"
    )


def downgrade() -> None:
    for table in ("families", "users", "family_members", "family_access"):
        op.execute(f"DROP TRIGGER IF EXISTS trg_{table}_set_updated_at ON {table}")
    op.execute("DROP TRIGGER IF EXISTS trg_audit_logs_append_only ON audit_logs")
    op.drop_index(op.f('ix_family_access_members_member_id'), table_name='family_access_members')
    op.drop_table('family_access_members')
    op.drop_index(op.f('ix_family_members_family_id'), table_name='family_members')
    op.drop_table('family_members')
    op.drop_index(op.f('ix_family_access_user_id'), table_name='family_access')
    op.drop_index(op.f('ix_family_access_granted_by'), table_name='family_access')
    op.drop_index(op.f('ix_family_access_family_id'), table_name='family_access')
    op.drop_table('family_access')
    op.drop_index(op.f('ix_audit_logs_user_id'), table_name='audit_logs')
    op.drop_index(op.f('ix_audit_logs_family_id'), table_name='audit_logs')
    op.drop_table('audit_logs')
    op.drop_table('users')
    op.drop_table('families')
    op.execute("DROP FUNCTION IF EXISTS forbid_modification()")
    op.execute("DROP FUNCTION IF EXISTS set_updated_at()")
    # extensions are intentionally left installed (shared, harmless)
