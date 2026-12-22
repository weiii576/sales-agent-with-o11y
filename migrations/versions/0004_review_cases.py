"""review cases, stored turn outcomes, duplicates on drafted answers"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None

HAS_FIX_TARGET = (
    "(failure_type = 'A' AND qa_entry_id IS NOT NULL) "
    "OR (failure_type = 'B' AND pull_request_url IS NOT NULL AND document_edit IS NOT NULL)"
)


def _timestamp(name: str) -> sa.Column[sa.DateTime]:
    return sa.Column(name, sa.DateTime(timezone=True))


def upgrade() -> None:
    op.add_column("turns", sa.Column("outcome", postgresql.JSONB()))
    op.add_column(
        "qa_entries",
        sa.Column("possible_duplicates", postgresql.JSONB(), server_default="[]", nullable=False),
    )
    op.add_column("review_requests", _timestamp("reviewed_at"))
    op.create_table(
        "review_cases",
        sa.Column("run_id", sa.Uuid(), primary_key=True),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column(
            "failure_type", sa.Enum("A", "B", "C", "D", "E", name="failure_type"), nullable=False
        ),
        sa.Column(
            "state",
            sa.Enum(
                "confirmed",
                "proposed",
                "approved",
                "indexed",
                "verified",
                "returned",
                "ticketed",
                name="review_case_state",
            ),
            server_default="confirmed",
            nullable=False,
        ),
        sa.Column("correction", sa.Text()),
        sa.Column("expected_doc", sa.Text()),
        sa.Column("trace_url", sa.Text(), nullable=False),
        sa.Column(
            "cited_doc_ids", postgresql.ARRAY(sa.Text()), server_default="{}", nullable=False
        ),
        sa.Column("question", sa.Text()),
        sa.Column("document_edit", postgresql.JSONB()),
        sa.Column("qa_entry_id", sa.Uuid()),
        sa.Column("pull_request_url", sa.Text()),
        sa.Column("issue_url", sa.Text()),
        sa.Column("regression_branch", sa.Text()),
        sa.Column("regression_pull_request_url", sa.Text()),
        sa.Column("returned_reason", sa.Text()),
        sa.Column("verification", postgresql.JSONB()),
        sa.Column("gates", postgresql.JSONB()),
        _timestamp("flagged_at"),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "confirmed_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        _timestamp("proposed_at"),
        _timestamp("approved_at"),
        _timestamp("indexed_at"),
        _timestamp("verified_at"),
        _timestamp("returned_at"),
        _timestamp("ticketed_at"),
        sa.CheckConstraint(
            f"state NOT IN ('proposed', 'approved', 'indexed', 'verified') OR {HAS_FIX_TARGET}",
            name="ck_review_cases_fix_in_progress_has_target",
        ),
        sa.CheckConstraint(
            "failure_type = 'A' OR qa_entry_id IS NULL", name="ck_review_cases_answer_only_for_gap"
        ),
        sa.CheckConstraint(
            "failure_type = 'B' OR (pull_request_url IS NULL AND document_edit IS NULL)",
            name="ck_review_cases_document_edit_only_for_content_error",
        ),
        sa.CheckConstraint(
            "failure_type IN ('C', 'D', 'E') OR (issue_url IS NULL AND state <> 'ticketed')",
            name="ck_review_cases_ticket_only_for_engineering_types",
        ),
        sa.CheckConstraint(
            "failure_type IN ('A', 'B') OR state IN ('confirmed', 'ticketed', 'returned')",
            name="ck_review_cases_engineering_types_have_no_knowledge_fix",
        ),
        sa.CheckConstraint(
            "state <> 'ticketed' OR issue_url IS NOT NULL",
            name="ck_review_cases_ticketed_has_issue",
        ),
        sa.CheckConstraint(
            "state <> 'verified' OR verification IS NOT NULL",
            name="ck_review_cases_verified_has_verification",
        ),
        sa.CheckConstraint(
            "state <> 'returned' OR returned_reason IS NOT NULL",
            name="ck_review_cases_returned_has_reason",
        ),
    )


def downgrade() -> None:
    op.drop_table("review_cases")
    op.execute("DROP TYPE review_case_state")
    op.execute("DROP TYPE failure_type")
    op.drop_column("review_requests", "reviewed_at")
    op.drop_column("qa_entries", "possible_duplicates")
    op.drop_column("turns", "outcome")
