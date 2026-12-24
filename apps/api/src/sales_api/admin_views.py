import enum
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import AfterValidator, BaseModel, Field
from sales_core.agent.text import mask_contact_details
from sales_core.db.models import CaseState, FailureType, QaEntry, QaStatus
from sales_core.fixes.case import (
    AnswerFix,
    Approved,
    Confirmed,
    DocumentFix,
    FixTarget,
    Indexed,
    Proposed,
    Returned,
    ReviewCase,
    Ticketed,
    Verification,
    Verified,
)
from sales_core.fixes.metrics import LoopMetrics
from sales_core.fixes.store import CaseRecord
from sales_core.index.sync import SyncResult

MaskedText = Annotated[str, AfterValidator(mask_contact_details)]


class NextStep(enum.StrEnum):
    LOOP_DRAFTS_FIX = "loop_drafts_fix"
    OWNER_APPROVES_ANSWER = "owner_approves_answer"
    OWNER_MERGES_PULL_REQUEST = "owner_merges_pull_request"
    OWNER_REINDEXES = "owner_reindexes"
    LOOP_CONFIRMS_INDEX = "loop_confirms_index"
    LOOP_RETURNS_CASE = "loop_returns_case"
    LOOP_VERIFIES = "loop_verifies"
    REVIEWER_REVIEWS_AGAIN = "reviewer_reviews_again"


_BY_DRAFT_STATUS: dict[QaStatus, NextStep] = {
    QaStatus.DRAFT: NextStep.OWNER_APPROVES_ANSWER,
    QaStatus.APPROVED: NextStep.LOOP_CONFIRMS_INDEX,
    QaStatus.RETIRED: NextStep.LOOP_RETURNS_CASE,
}

type AnswerStatuses = Mapping[uuid.UUID, QaStatus]


def next_step(case: ReviewCase, answer_statuses: AnswerStatuses) -> NextStep | None:
    match case.progress:
        case Confirmed():
            return NextStep.LOOP_DRAFTS_FIX
        case Proposed(fix=fix):
            if isinstance(fix, DocumentFix):
                return NextStep.OWNER_MERGES_PULL_REQUEST
            return _BY_DRAFT_STATUS[answer_statuses.get(fix.qa_entry_id, QaStatus.RETIRED)]
        case Approved(fix=fix):
            if isinstance(fix, DocumentFix):
                return NextStep.OWNER_REINDEXES
            return NextStep.LOOP_CONFIRMS_INDEX
        case Indexed():
            return NextStep.LOOP_VERIFIES
        case Returned():
            return NextStep.REVIEWER_REVIEWS_AGAIN
        case Verified() | Ticketed():
            return None


class OverviewView(BaseModel):
    index_version: int
    case_count: int
    failure_types: dict[FailureType, int]
    states: dict[CaseState, int]
    review_backlog: int
    oldest_unreviewed_at: datetime | None
    verified_count: int
    median_lead_time_days: float | None
    recurred_count: int
    recurrence_rate: float | None
    annotation_queues_url: str | None


class CaseSummaryView(BaseModel):
    run_id: uuid.UUID
    failure_type: FailureType
    state: CaseState
    state_since: datetime
    question: MaskedText | None
    next_step: NextStep | None
    gate_failed: bool
    simulated_review: bool


class CasesView(BaseModel):
    cases: list[CaseSummaryView]


class TimelineStepView(BaseModel):
    state: CaseState
    at: datetime


class AnswerTargetView(BaseModel):
    kind: Literal["answer"] = "answer"
    answer_id: uuid.UUID


class DocumentTargetView(BaseModel):
    kind: Literal["document"] = "document"
    doc_id: str
    old_text: MaskedText
    new_text: MaskedText
    pull_request_url: str


class IssueTargetView(BaseModel):
    kind: Literal["issue"] = "issue"
    issue_url: str


type TargetView = AnswerTargetView | DocumentTargetView | IssueTargetView


class VerificationView(BaseModel):
    passed: bool
    retrieval_passed: bool
    correctness_passed: bool
    correctness_reason: MaskedText
    question: MaskedText
    answer: MaskedText
    expected_doc_id: str
    retrieved_doc_ids: list[str]
    judge_model: str
    index_version: int


class GateView(BaseModel):
    name: str
    passed: bool
    summary: MaskedText


class CaseDetailView(CaseSummaryView):
    revision: int
    correction: MaskedText | None
    expected_doc: MaskedText | None
    trace_url: str
    cited_doc_ids: list[str]
    flagged_at: datetime | None
    reviewed_at: datetime
    timeline: list[TimelineStepView]
    target: Annotated[TargetView, Field(discriminator="kind")] | None
    regression_pull_request_url: str | None
    verification: VerificationView | None
    gates: list[GateView]
    returned_reason: MaskedText | None


class DuplicateView(BaseModel):
    doc_id: str
    score: float
    excerpt: MaskedText


class AnswerView(BaseModel):
    id: uuid.UUID
    status: QaStatus
    question_variants: list[MaskedText]
    answer: MaskedText
    possible_duplicates: list[DuplicateView]
    source_case_run_id: uuid.UUID | None
    created_by: str
    created_at: datetime
    approved_by: str | None
    approved_at: datetime | None
    updated_at: datetime


class AnswersView(BaseModel):
    answers: list[AnswerView]


class IndexSyncView(BaseModel):
    added: int
    removed: int
    index_version: int


class AnswerChangeView(BaseModel):
    answer: AnswerView
    index: IndexSyncView


class ApproveAnswerRequest(BaseModel):
    approved_by: Annotated[str, Field(min_length=1, max_length=39, pattern=r"^[A-Za-z0-9-]+$")]


def annotation_queues_url(trace_urls: list[str]) -> str | None:
    for trace_url in trace_urls:
        parts = urlsplit(trace_url)
        segments = parts.path.split("/")
        if parts.scheme == "https" and len(segments) > 2 and segments[1] == "o":
            return f"https://{parts.netloc}/o/{segments[2]}/annotation-queues"
    return None


def overview_view(metrics: LoopMetrics, index_version: int, trace_urls: list[str]) -> OverviewView:
    return OverviewView(
        index_version=index_version,
        case_count=sum(metrics.states.values()),
        failure_types=metrics.failure_types,
        states=metrics.states,
        review_backlog=metrics.review_backlog,
        oldest_unreviewed_at=metrics.oldest_unreviewed_at,
        verified_count=metrics.verified,
        median_lead_time_days=metrics.median_lead_time_days,
        recurred_count=metrics.recurred,
        recurrence_rate=metrics.recurrence_rate,
        annotation_queues_url=annotation_queues_url(trace_urls),
    )


def _summary_fields(record: CaseRecord, answer_statuses: AnswerStatuses) -> dict[str, object]:
    case = record.case
    return {
        "run_id": case.run_id,
        "failure_type": case.failure_type,
        "state": case.state,
        "state_since": record.state_since,
        "question": case.question,
        "next_step": next_step(case, answer_statuses),
        "gate_failed": any(not gate["passed"] for gate in record.gates),
        "simulated_review": case.simulated_review,
    }


def case_summary_view(record: CaseRecord, answer_statuses: AnswerStatuses) -> CaseSummaryView:
    return CaseSummaryView.model_validate(_summary_fields(record, answer_statuses))


def _fix_view(fix: FixTarget) -> AnswerTargetView | DocumentTargetView:
    match fix:
        case AnswerFix(qa_entry_id=answer_id):
            return AnswerTargetView(answer_id=answer_id)
        case DocumentFix(edit=edit, pull_request_url=url):
            return DocumentTargetView(
                doc_id=edit.doc_id,
                old_text=edit.old_text,
                new_text=edit.new_text,
                pull_request_url=url,
            )


def _target_view(case: ReviewCase) -> TargetView | None:
    match case.progress:
        case Proposed(fix=fix) | Approved(fix=fix) | Indexed(fix=fix) | Verified(fix=fix):
            return _fix_view(fix)
        case Ticketed(issue_url=issue_url):
            return IssueTargetView(issue_url=issue_url)
        case Confirmed() | Returned():
            return None


def _verification_view(verification: Verification | None) -> VerificationView | None:
    if verification is None:
        return None
    return VerificationView(
        passed=verification.passed,
        retrieval_passed=verification.retrieval_passed,
        correctness_passed=verification.correctness_passed,
        correctness_reason=verification.correctness_reason,
        question=verification.question,
        answer=verification.answer,
        expected_doc_id=verification.expected_doc_id,
        retrieved_doc_ids=list(verification.retrieved_doc_ids),
        judge_model=verification.judge_model,
        index_version=verification.index_version,
    )


def case_detail_view(record: CaseRecord, answer_statuses: AnswerStatuses) -> CaseDetailView:
    case = record.case
    progress = case.progress
    return CaseDetailView.model_validate(
        {
            **_summary_fields(record, answer_statuses),
            "revision": case.revision,
            "correction": case.correction,
            "expected_doc": case.expected_doc,
            "trace_url": case.trace_url,
            "cited_doc_ids": list(case.cited_doc_ids),
            "flagged_at": record.flagged_at,
            "reviewed_at": record.reviewed_at,
            "timeline": [
                TimelineStepView(state=state, at=at)
                for state, at in sorted(record.reached_at.items(), key=lambda step: step[1])
            ],
            "target": _target_view(case),
            "regression_pull_request_url": record.regression_pull_request_url,
            "verification": _verification_view(
                progress.verification if isinstance(progress, Verified | Returned) else None
            ),
            "gates": [GateView.model_validate(gate) for gate in record.gates],
            "returned_reason": progress.reason if isinstance(progress, Returned) else None,
        }
    )


def answer_view(entry: QaEntry, case_run_ids: frozenset[uuid.UUID]) -> AnswerView:
    return AnswerView(
        id=entry.id,
        status=entry.status,
        question_variants=entry.question_variants,
        answer=entry.answer,
        possible_duplicates=[
            DuplicateView.model_validate(found) for found in entry.possible_duplicates
        ],
        source_case_run_id=(
            entry.source_trace_id if entry.source_trace_id in case_run_ids else None
        ),
        created_by=entry.created_by,
        created_at=entry.created_at,
        approved_by=entry.approved_by,
        approved_at=entry.approved_at,
        updated_at=entry.updated_at,
    )


def index_sync_view(result: SyncResult) -> IndexSyncView:
    return IndexSyncView(
        added=result.added, removed=result.removed, index_version=result.index_version
    )
