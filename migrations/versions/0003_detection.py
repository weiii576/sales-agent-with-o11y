"""judge verdicts, held judge tasks, review requests, job queue"""

import sqlalchemy as sa
from alembic import op
from procrastinate.schema import SchemaManager
from sqlalchemy.dialects import postgresql

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

JOB_SCHEMA = "procrastinate"


def upgrade() -> None:
    op.create_table(
        "judge_verdicts",
        sa.Column("run_id", sa.Uuid(), primary_key=True),
        sa.Column("judge", sa.Text(), primary_key=True),
        sa.Column("passed", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("judge_model", sa.Text(), nullable=False),
        sa.Column("prompt_version", sa.Text(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "held_judge_tasks",
        sa.Column("run_id", sa.Uuid(), primary_key=True),
        sa.Column("task", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.create_table(
        "review_requests",
        sa.Column("run_id", sa.Uuid(), primary_key=True),
        sa.Column(
            "requested_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.Column("queued_at", sa.DateTime(timezone=True)),
    )
    driver = op.get_bind().connection.driver_connection
    assert driver is not None, "the migration runs on an open database connection"
    driver.execute(f"CREATE SCHEMA {JOB_SCHEMA}")
    driver.execute(f"SET LOCAL search_path TO {JOB_SCHEMA}")
    driver.execute(SchemaManager.get_schema())
    driver.execute("SET LOCAL search_path TO DEFAULT")


def downgrade() -> None:
    op.get_bind().exec_driver_sql(f"DROP SCHEMA {JOB_SCHEMA} CASCADE")
    op.drop_table("review_requests")
    op.drop_table("held_judge_tasks")
    op.drop_table("judge_verdicts")
