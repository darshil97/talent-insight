"""Let a call request be scheduled, dialled and settled.

Revision ID: 0006_phone_calls
Revises: 0005_call_requests
"""

import sqlalchemy as sa

from alembic import op

revision = "0006_phone_calls"
down_revision = "0005_call_requests"
branch_labels = None
depends_on = None

TABLE = {"table_name": "call_requests", "schema": "talent_insight"}
OLD_OPEN = "status IN ('requested','approved')"
OPEN = "status IN ('requested','approved','calling')"
OLD_STATUS = "status IN ('requested','approved','denied','cancelled')"
STATUS = (
    "status IN ('requested','approved','calling','completed','failed','declined',"
    "'denied','cancelled')"
)


def _replace_rules(status: str, open_only: str) -> None:
    op.drop_constraint(op.f("ck_call_requests_status"), type_="check", **TABLE)
    op.create_check_constraint(op.f("ck_call_requests_status"), condition=status, **TABLE)
    op.drop_constraint(op.f("ck_call_requests_resume_open_only"), type_="check", **TABLE)
    op.create_check_constraint(
        op.f("ck_call_requests_resume_open_only"),
        condition=f"resume_context IS NULL OR {open_only}",
        **TABLE,
    )
    op.drop_index("uq_call_requests_open_user", **TABLE)
    op.create_index(
        "uq_call_requests_open_user",
        columns=["user_id"],
        unique=True,
        postgresql_where=sa.text(open_only),
        **TABLE,
    )


def upgrade() -> None:
    time = sa.DateTime(timezone=True)
    for column in (
        # Unset means "never dial": requests approved before calling was switched on stay put.
        sa.Column("call_at", time, nullable=True),
        sa.Column("called_at", time, nullable=True),
        sa.Column("attempts", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("outcome", sa.String(24), nullable=True),
    ):
        op.add_column(column=column, **TABLE)
    _replace_rules(STATUS, OPEN)


def downgrade() -> None:
    _replace_rules(OLD_STATUS, OLD_OPEN)
    for name in ("outcome", "attempts", "called_at", "call_at"):
        op.drop_column(column_name=name, **TABLE)
