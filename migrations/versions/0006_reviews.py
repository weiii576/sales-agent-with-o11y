"""reviews of record, review triggers, the evidence of every turn"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

REVIEW_SOURCES = ("admin", "langsmith", "simulator")
TRIGGER_KINDS = (
    "thumbs_down",
    "rephrased",
    "escalated",
    "abstained",
    "context_insufficient",
    "ungrounded",
    "irrelevant",
)

BACKFILL_REVIEWS_FROM_CASES = """
INSERT INTO reviews
    (id, run_id, is_wrong, failure_type, correction, expected_doc, source, reviewed_at, recorded_at)
SELECT gen_random_uuid(), run_id, true, failure_type, correction, expected_doc,
    (CASE WHEN simulated_review THEN 'simulator' ELSE 'langsmith' END)::review_source,
    reviewed_at, reviewed_at
FROM review_cases
"""

BACKFILL_TRIGGERS_FROM_VERDICTS = """
INSERT INTO review_triggers (run_id, kind, reason)
SELECT requested.run_id, 'context_insufficient'::trigger_kind, verdict.reason
FROM review_requests requested
JOIN judge_verdicts verdict ON verdict.run_id = requested.run_id
WHERE verdict.judge = 'context_sufficiency' AND NOT verdict.passed
UNION ALL
SELECT requested.run_id, 'ungrounded'::trigger_kind, verdict.reason
FROM review_requests requested
JOIN judge_verdicts verdict ON verdict.run_id = requested.run_id
JOIN judge_verdicts sufficiency ON sufficiency.run_id = requested.run_id
WHERE verdict.judge = 'groundedness' AND NOT verdict.passed
    AND sufficiency.judge = 'context_sufficiency' AND sufficiency.passed
UNION ALL
SELECT requested.run_id, 'irrelevant'::trigger_kind, verdict.reason
FROM review_requests requested
JOIN judge_verdicts verdict ON verdict.run_id = requested.run_id
WHERE verdict.judge = 'answer_relevance' AND NOT verdict.passed
UNION ALL
SELECT requested.run_id, 'abstained'::trigger_kind, NULL
FROM review_requests requested
JOIN turns ON turns.run_id = requested.run_id
WHERE (turns.outcome ->> 'abstained')::boolean
"""


def upgrade() -> None:
    failure_type = postgresql.ENUM(name="failure_type", create_type=False)
    op.create_table(
        "reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("is_wrong", sa.Boolean(), nullable=False),
        sa.Column("failure_type", failure_type),
        sa.Column("correction", sa.Text()),
        sa.Column("expected_doc", sa.Text()),
        sa.Column("source", sa.Enum(*REVIEW_SOURCES, name="review_source"), nullable=False),
        sa.Column("reviewed_by", sa.Text()),
        sa.Column("spot_check", sa.Boolean(), server_default="false", nullable=False),
        sa.Column(
            "reviewed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.Column(
            "recorded_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.Column("mirrored_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "is_wrong OR (failure_type IS NULL AND correction IS NULL AND expected_doc IS NULL)",
            name="ck_reviews_not_wrong_has_no_finding",
        ),
        sa.CheckConstraint(
            "NOT is_wrong OR failure_type IS NOT NULL", name="ck_reviews_wrong_has_failure_type"
        ),
        sa.CheckConstraint(
            "source <> 'admin' OR failure_type IS NULL OR failure_type NOT IN ('A', 'B') "
            "OR correction IS NOT NULL",
            name="ck_reviews_admin_knowledge_fix_has_correction",
        ),
        sa.CheckConstraint(
            "(source = 'admin') = (reviewed_by IS NOT NULL)",
            name="ck_reviews_reviewer_only_for_admin",
        ),
        sa.CheckConstraint(
            "source = 'admin' OR NOT spot_check", name="ck_reviews_spot_check_by_admin"
        ),
        sa.CheckConstraint(
            "source = 'admin' OR mirrored_at IS NULL", name="ck_reviews_mirror_only_for_admin"
        ),
        sa.UniqueConstraint("run_id", "source", "reviewed_at", name="uq_reviews_run_source_time"),
    )
    op.create_index("ix_reviews_run_id", "reviews", ["run_id"])
    op.create_table(
        "review_triggers",
        sa.Column("run_id", sa.Uuid(), primary_key=True),
        sa.Column("kind", sa.Enum(*TRIGGER_KINDS, name="trigger_kind"), primary_key=True),
        sa.Column("reason", sa.Text()),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
    )
    op.add_column("turns", sa.Column("evidence", postgresql.JSONB()))
    op.alter_column("review_cases", "trace_url", nullable=True)
    op.add_column("review_cases", sa.Column("review_id", sa.Uuid()))
    op.add_column(
        "review_cases",
        sa.Column("waits_for_github", sa.Boolean(), server_default="false", nullable=False),
    )
    op.execute(BACKFILL_REVIEWS_FROM_CASES)
    op.execute(
        "UPDATE review_cases SET review_id = reviews.id FROM reviews "
        "WHERE reviews.run_id = review_cases.run_id"
    )
    op.alter_column("review_cases", "review_id", nullable=False)
    op.create_foreign_key(
        "fk_review_cases_review", "review_cases", "reviews", ["review_id"], ["id"]
    )
    op.execute(BACKFILL_TRIGGERS_FROM_VERDICTS)
    op.execute(
        "UPDATE turns SET evidence = held.task -> 'turn' FROM held_judge_tasks held "
        "WHERE held.run_id = turns.run_id"
    )


def downgrade() -> None:
    op.drop_constraint("fk_review_cases_review", "review_cases", type_="foreignkey")
    op.drop_column("review_cases", "waits_for_github")
    op.drop_column("review_cases", "review_id")
    op.execute("UPDATE review_cases SET trace_url = '' WHERE trace_url IS NULL")
    op.alter_column("review_cases", "trace_url", nullable=False)
    op.drop_column("turns", "evidence")
    op.drop_table("review_triggers")
    op.drop_index("ix_reviews_run_id", table_name="reviews")
    op.drop_table("reviews")
    op.execute("DROP TYPE trigger_kind")
    op.execute("DROP TYPE review_source")
