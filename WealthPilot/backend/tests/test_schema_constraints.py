import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError


def test_extensions_installed(db):
    names = {r[0] for r in db.execute(text("SELECT extname FROM pg_extension"))}
    assert {"citext", "pg_trgm", "pgcrypto"} <= names


def test_email_is_case_insensitive_unique(db):
    db.execute(text("INSERT INTO users (email, password_hash) VALUES ('A@Example.com', 'x')"))
    with pytest.raises(IntegrityError):
        db.execute(text("INSERT INTO users (email, password_hash) VALUES ('a@example.COM', 'x')"))


def test_updated_at_trigger(db):
    fid = db.execute(text("INSERT INTO families (name) VALUES ('F') RETURNING id")).scalar_one()
    before = db.execute(
        text("SELECT updated_at FROM families WHERE id=:i"), {"i": fid}
    ).scalar_one()
    db.commit()  # now() is fixed per transaction, so the update must be a new transaction
    db.execute(text("UPDATE families SET name='G' WHERE id=:i"), {"i": fid})
    after = db.execute(text("SELECT updated_at FROM families WHERE id=:i"), {"i": fid}).scalar_one()
    assert after > before
    db.execute(text("DELETE FROM families WHERE id=:i"), {"i": fid})
    db.commit()


def test_audit_log_is_append_only(db):
    db.execute(text("INSERT INTO audit_logs (entity_type, action) VALUES ('t','create')"))
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("UPDATE audit_logs SET action='x'"))
    db.rollback()
    db.execute(text("INSERT INTO audit_logs (entity_type, action) VALUES ('t','create')"))
    with pytest.raises(DBAPIError, match="append-only"):
        db.execute(text("DELETE FROM audit_logs"))


def test_plaintext_pan_is_rejected(db):
    fid = db.execute(text("INSERT INTO families (name) VALUES ('F') RETURNING id")).scalar_one()
    with pytest.raises(IntegrityError):  # < 29 bytes cannot be nonce+tag+data
        db.execute(
            text(
                "INSERT INTO family_members (family_id, display_name, pan_enc) "
                "VALUES (:f, 'M', convert_to('ABCDE1234F','UTF8'))"
            ),
            {"f": fid},
        )


def test_every_foreign_key_column_is_indexed(db):
    """Unindexed FKs hurt joins/deletes (lesson from earlier perf work)."""
    rows = db.execute(
        text("""
        SELECT c.conrelid::regclass::text AS tbl, a.attname AS col
        FROM pg_constraint c
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
        WHERE c.contype = 'f'
          AND NOT EXISTS (
            SELECT 1 FROM pg_index i
            WHERE i.indrelid = c.conrelid AND i.indkey[0] = c.conkey[1]
          )
    """)
    ).all()
    assert rows == [], f"FK columns without a leading index: {rows}"


def test_no_float_columns(db):
    rows = db.execute(
        text("""
        SELECT table_name, column_name, data_type FROM information_schema.columns
        WHERE table_schema='public' AND data_type IN ('real','double precision')
    """)
    ).all()
    assert rows == []
