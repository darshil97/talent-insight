"""Review initial DDL without connecting to any database."""

import io
from pathlib import Path

from alembic.config import Config
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from alembic import command
from app.models import CallRequest


def test_offline_migration_preview_needs_no_credentials() -> None:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.output_buffer = io.StringIO()
    command.upgrade(config, "head", sql=True)
    output = config.output_buffer.getvalue()
    assert "CREATE SCHEMA talent_insight" in output
    assert "CREATE TABLE talent_insight.demo_candidates" in output
    assert "DROP TABLE" not in output
    assert "ALTER TABLE talent_insight.demo_candidates ADD COLUMN notice_status" in output
    assert "ADD COLUMN last_working_day DATE" in output
    assert "ADD COLUMN notice_days INTEGER" in output
    assert "ck_demo_candidates_notice_fields" in output
    assert "DROP COLUMN" not in output
    assert "CREATE TABLE talent_insight.usage_events" in output
    assert "ck_usage_events_category" in output
    assert "CREATE INDEX ix_usage_events_category_created_at" in output
    assert "ALTER TABLE talent_insight.usage_events ADD COLUMN candidate_ref VARCHAR(64)" in output
    assert "CREATE TABLE talent_insight.call_requests" in output
    assert "CREATE UNIQUE INDEX uq_call_requests_open_user" in output
    assert "WHERE status IN ('requested','approved')" in output


def test_call_request_model_matches_its_migrations() -> None:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.output_buffer = io.StringIO()
    command.upgrade(config, "0004_usage_candidate_ref:0006_phone_calls", sql=True)
    migrated = " ".join(config.output_buffer.getvalue().split())
    dialect = postgresql.dialect()
    table = CallRequest.__table__
    for column in table.columns:
        kind = column.type.compile(dialect)
        default = f" DEFAULT {column.server_default.arg}" if column.server_default else ""
        required = "" if column.nullable else " NOT NULL"
        assert f"{column.name} {kind}{default}{required}" in migrated
    for constraint in table.constraints:
        assert str(constraint.name) in migrated
        if hasattr(constraint, "sqltext"):
            assert f"CHECK ({constraint.sqltext})" in migrated
    for index in table.indexes:
        assert str(CreateIndex(index).compile(dialect=dialect)) in migrated
