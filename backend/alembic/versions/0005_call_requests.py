"""Add call requests: who asked for a call, their number, and short resume facts until it is made.

Revision ID: 0005_call_requests
Revises: 0004_usage_candidate_ref
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0005_call_requests"
down_revision = "0004_usage_candidate_ref"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # A new table only; no existing table or row changes.
    op.create_table(
        "call_requests",
        sa.Column("id", sa.String(32), nullable=False),
        sa.Column("user_id", sa.String(64), nullable=False),
        sa.Column("name", sa.String(254), nullable=False),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("phone", sa.String(16), nullable=False),
        sa.Column("job_id", sa.String(64), nullable=False),
        sa.Column("job_title", sa.String(120), nullable=False),
        sa.Column("candidate_kind", sa.String(8), nullable=False),
        sa.Column("candidate_ref", sa.String(64), nullable=True),
        sa.Column("resume_context", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("notice_version", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('requested','approved','denied','cancelled')",
            name=op.f("ck_call_requests_status"),
        ),
        sa.CheckConstraint(
            "candidate_kind IN ('demo','upload')", name=op.f("ck_call_requests_candidate_kind")
        ),
        sa.CheckConstraint(
            "resume_context IS NULL OR status IN ('requested','approved')",
            name=op.f("ck_call_requests_resume_open_only"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_call_requests")),
        schema="talent_insight",
    )
    op.create_index(
        "uq_call_requests_open_user",
        "call_requests",
        ["user_id"],
        unique=True,
        schema="talent_insight",
        postgresql_where=sa.text("status IN ('requested','approved')"),
    )
    op.create_index(
        "ix_call_requests_created_at", "call_requests", ["created_at"], schema="talent_insight"
    )


def downgrade() -> None:
    op.drop_index("ix_call_requests_created_at", "call_requests", schema="talent_insight")
    op.drop_index("uq_call_requests_open_user", "call_requests", schema="talent_insight")
    op.drop_table("call_requests", schema="talent_insight")
