import enum
import uuid
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

EMBEDDING_DIMENSIONS = 1024


class Base(DeclarativeBase):
    pass


class SourceType(enum.StrEnum):
    DOC = "doc"
    QA = "qa"


class QaStatus(enum.StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    RETIRED = "retired"


class FailureType(enum.StrEnum):
    KNOWLEDGE_GAP = "A"
    CONTENT_ERROR = "B"
    RETRIEVAL_MISS = "C"
    GENERATION_ERROR = "D"
    OUT_OF_SCOPE = "E"


class CaseState(enum.StrEnum):
    CONFIRMED = "confirmed"
    PROPOSED = "proposed"
    APPROVED = "approved"
    INDEXED = "indexed"
    VERIFIED = "verified"
    RETURNED = "returned"
    TICKETED = "ticketed"


class ReviewSource(enum.StrEnum):
    ADMIN = "admin"
    LANGSMITH = "langsmith"
    SIMULATOR = "simulator"


class TriggerKind(enum.StrEnum):
    THUMBS_DOWN = "thumbs_down"
    REPHRASED = "rephrased"
    ESCALATED = "escalated"
    ABSTAINED = "abstained"
    CONTEXT_INSUFFICIENT = "context_insufficient"
    UNGROUNDED = "ungrounded"
    IRRELEVANT = "irrelevant"


def _enum(enum_class: type[enum.StrEnum], name: str) -> Enum:
    return Enum(enum_class, name=name, values_callable=lambda members: [m.value for m in members])


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (
        CheckConstraint("price_twd >= 0", name="ck_products_price_not_negative"),
        CheckConstraint("stock >= 0", name="ck_products_stock_not_negative"),
    )

    model_number: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(Text, index=True)
    price_twd: Mapped[int] = mapped_column(Integer)
    stock: Mapped[int] = mapped_column(Integer)
    specs: Mapped[dict[str, Any]] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class QaEntry(Base):
    __tablename__ = "qa_entries"
    __table_args__ = (
        CheckConstraint(
            "status <> 'approved' OR (approved_by IS NOT NULL AND approved_at IS NOT NULL)",
            name="ck_qa_entries_approved_has_approver",
        ),
        CheckConstraint("cardinality(question_variants) >= 1", name="ck_qa_entries_has_question"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    tenant_id: Mapped[str | None] = mapped_column(Text)
    question_variants: Mapped[list[str]] = mapped_column(ARRAY(Text))
    answer: Mapped[str] = mapped_column(Text)
    status: Mapped[QaStatus] = mapped_column(
        _enum(QaStatus, "qa_status"), server_default=QaStatus.DRAFT.value
    )
    source_trace_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    possible_duplicates: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, server_default="[]")
    created_by: Mapped[str] = mapped_column(Text)
    approved_by: Mapped[str | None] = mapped_column(Text)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Chunk(Base):
    __tablename__ = "chunks"
    __table_args__ = (
        Index(
            "ix_chunks_embedding",
            "embedding",
            postgresql_using="hnsw",
            postgresql_ops={"embedding": "vector_cosine_ops"},
        ),
    )

    chunk_id: Mapped[str] = mapped_column(Text, primary_key=True)
    doc_id: Mapped[str] = mapped_column(Text, index=True)
    source_type: Mapped[SourceType] = mapped_column(_enum(SourceType, "chunk_source_type"))
    tenant_id: Mapped[str | None] = mapped_column(Text)
    ordinal: Mapped[int] = mapped_column(Integer)
    embedded_text: Mapped[str] = mapped_column(Text)
    content: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float]] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    content_hash: Mapped[str] = mapped_column(Text)
    source_version: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class IndexState(Base):
    __tablename__ = "index_state"
    __table_args__ = (CheckConstraint("id", name="ck_index_state_single_row"),)

    id: Mapped[bool] = mapped_column(Boolean, primary_key=True, server_default="true")
    index_version: Mapped[int] = mapped_column(Integer, server_default="0")
    source_version: Mapped[str | None] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


class Lead(Base):
    __tablename__ = "leads"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[str] = mapped_column(Text, index=True)
    name: Mapped[str] = mapped_column(Text)
    contact: Mapped[str] = mapped_column(Text)
    interest: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Turn(Base):
    __tablename__ = "turns"

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    thread_id: Mapped[str] = mapped_column(Text, index=True)
    message: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(Vector(EMBEDDING_DIMENSIONS))
    outcome: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    evidence: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class JudgeVerdict(Base):
    __tablename__ = "judge_verdicts"

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    judge: Mapped[str] = mapped_column(Text, primary_key=True)
    passed: Mapped[bool] = mapped_column(Boolean)
    reason: Mapped[str] = mapped_column(Text)
    judge_model: Mapped[str] = mapped_column(Text)
    prompt_version: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class HeldJudgeTask(Base):
    __tablename__ = "held_judge_tasks"

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    task: Mapped[dict[str, Any]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReviewRequest(Base):
    __tablename__ = "review_requests"

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    requested_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ReviewTriggerRow(Base):
    __tablename__ = "review_triggers"

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    kind: Mapped[TriggerKind] = mapped_column(_enum(TriggerKind, "trigger_kind"), primary_key=True)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ReviewRow(Base):
    __tablename__ = "reviews"
    __table_args__ = (
        CheckConstraint(
            "is_wrong OR (failure_type IS NULL AND correction IS NULL AND expected_doc IS NULL)",
            name="ck_reviews_not_wrong_has_no_finding",
        ),
        CheckConstraint(
            "NOT is_wrong OR failure_type IS NOT NULL", name="ck_reviews_wrong_has_failure_type"
        ),
        CheckConstraint(
            "source <> 'admin' OR failure_type IS NULL OR failure_type NOT IN ('A', 'B') "
            "OR correction IS NOT NULL",
            name="ck_reviews_admin_knowledge_fix_has_correction",
        ),
        CheckConstraint(
            "(source = 'admin') = (reviewed_by IS NOT NULL)",
            name="ck_reviews_reviewer_only_for_admin",
        ),
        CheckConstraint(
            "source = 'admin' OR NOT spot_check", name="ck_reviews_spot_check_by_admin"
        ),
        CheckConstraint(
            "source = 'admin' OR mirrored_at IS NULL", name="ck_reviews_mirror_only_for_admin"
        ),
        UniqueConstraint("run_id", "source", "reviewed_at", name="uq_reviews_run_source_time"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    is_wrong: Mapped[bool] = mapped_column(Boolean)
    failure_type: Mapped[FailureType | None] = mapped_column(_enum(FailureType, "failure_type"))
    correction: Mapped[str | None] = mapped_column(Text)
    expected_doc: Mapped[str | None] = mapped_column(Text)
    source: Mapped[ReviewSource] = mapped_column(_enum(ReviewSource, "review_source"))
    reviewed_by: Mapped[str | None] = mapped_column(Text)
    spot_check: Mapped[bool] = mapped_column(Boolean, server_default="false")
    reviewed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    recorded_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    mirrored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


_HAS_FIX_TARGET = (
    "(failure_type = 'A' AND qa_entry_id IS NOT NULL) "
    "OR (failure_type = 'B' AND pull_request_url IS NOT NULL AND document_edit IS NOT NULL)"
)


class ReviewCaseRow(Base):
    __tablename__ = "review_cases"
    __table_args__ = (
        CheckConstraint(
            f"state NOT IN ('proposed', 'approved', 'indexed', 'verified') OR {_HAS_FIX_TARGET}",
            name="ck_review_cases_fix_in_progress_has_target",
        ),
        CheckConstraint(
            "failure_type = 'A' OR qa_entry_id IS NULL", name="ck_review_cases_answer_only_for_gap"
        ),
        CheckConstraint(
            "failure_type = 'B' OR (pull_request_url IS NULL AND document_edit IS NULL)",
            name="ck_review_cases_document_edit_only_for_content_error",
        ),
        CheckConstraint(
            "failure_type IN ('C', 'D', 'E') OR (issue_url IS NULL AND state <> 'ticketed')",
            name="ck_review_cases_ticket_only_for_engineering_types",
        ),
        CheckConstraint(
            "failure_type IN ('A', 'B') OR state IN ('confirmed', 'ticketed', 'returned')",
            name="ck_review_cases_engineering_types_have_no_knowledge_fix",
        ),
        CheckConstraint(
            "state <> 'ticketed' OR issue_url IS NOT NULL",
            name="ck_review_cases_ticketed_has_issue",
        ),
        CheckConstraint(
            "state <> 'verified' OR verification IS NOT NULL",
            name="ck_review_cases_verified_has_verification",
        ),
        CheckConstraint(
            "state <> 'returned' OR returned_reason IS NOT NULL",
            name="ck_review_cases_returned_has_reason",
        ),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, server_default="1")
    failure_type: Mapped[FailureType] = mapped_column(_enum(FailureType, "failure_type"))
    state: Mapped[CaseState] = mapped_column(
        _enum(CaseState, "review_case_state"), server_default=CaseState.CONFIRMED.value
    )
    correction: Mapped[str | None] = mapped_column(Text)
    expected_doc: Mapped[str | None] = mapped_column(Text)
    trace_url: Mapped[str | None] = mapped_column(Text)
    cited_doc_ids: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default="{}")
    question: Mapped[str | None] = mapped_column(Text)
    simulated_review: Mapped[bool] = mapped_column(Boolean, server_default="false")
    review_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("reviews.id", name="fk_review_cases_review")
    )
    waits_for_github: Mapped[bool] = mapped_column(Boolean, server_default="false")
    document_edit: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    qa_entry_id: Mapped[uuid.UUID | None] = mapped_column(Uuid)
    pull_request_url: Mapped[str | None] = mapped_column(Text)
    issue_url: Mapped[str | None] = mapped_column(Text)
    regression_branch: Mapped[str | None] = mapped_column(Text)
    regression_pull_request_url: Mapped[str | None] = mapped_column(Text)
    returned_reason: Mapped[str | None] = mapped_column(Text)
    verification: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    gates: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    flagged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    proposed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    returned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ticketed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
