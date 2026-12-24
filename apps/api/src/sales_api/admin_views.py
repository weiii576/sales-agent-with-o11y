import enum
import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    model_validator,
)
from sales_core.agent.outcome import ToolOutput
from sales_core.agent.text import mask_contact_details
from sales_core.db.models import (
    CaseState,
    FailureType,
    QaEntry,
    QaStatus,
    ReviewSource,
    SourceType,
    TriggerKind,
)
from sales_core.feedback.signals import SignalKey
from sales_core.fixes.case import (
    KNOWLEDGE_TYPES,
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
from sales_core.fixes.review_log import Applied
from sales_core.fixes.review_queue import PendingReview, Trigger, TurnUnderReview
from sales_core.fixes.reviews import RecordedReview, WrongAnswer
from sales_core.fixes.store import CaseRecord
from sales_core.index.sync import SyncResult
from sales_core.retrieval.search import RetrievedChunk

MaskedText = Annotated[str, AfterValidator(mask_contact_details)]


class NextStep(enum.StrEnum):
    LOOP_DRAFTS_FIX = "loop_drafts_fix"
    OWNER_SETS_GITHUB_TOKEN = "owner_sets_github_token"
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


def next_step(
    case: ReviewCase, answer_statuses: AnswerStatuses, github_configured: bool
) -> NextStep | None:
    match case.progress:
        case Confirmed():
            if case.failure_type is FailureType.KNOWLEDGE_GAP or github_configured:
                return NextStep.LOOP_DRAFTS_FIX
            return NextStep.OWNER_SETS_GITHUB_TOKEN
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
    review_source: ReviewSource
    reviewed_by: str | None
    spot_check: bool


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
    trace_url: str | None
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


def annotation_queues_url(project_url: str | None) -> str | None:
    parts = urlsplit(project_url or "")
    segments = parts.path.split("/")
    if parts.scheme == "https" and len(segments) > 2 and segments[1] == "o":
        return f"https://{parts.netloc}/o/{segments[2]}/annotation-queues"
    return None


def overview_view(
    metrics: LoopMetrics, index_version: int, project_url: str | None
) -> OverviewView:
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
        annotation_queues_url=annotation_queues_url(project_url),
    )


def _summary_fields(
    record: CaseRecord, answer_statuses: AnswerStatuses, github_configured: bool
) -> dict[str, object]:
    case = record.case
    return {
        "run_id": case.run_id,
        "failure_type": case.failure_type,
        "state": case.state,
        "state_since": record.state_since,
        "question": case.question,
        "next_step": next_step(case, answer_statuses, github_configured),
        "gate_failed": any(not gate["passed"] for gate in record.gates),
        "simulated_review": case.simulated_review,
        "review_source": record.review.source,
        "reviewed_by": record.review.reviewed_by,
        "spot_check": record.review.spot_check,
    }


def case_summary_view(
    record: CaseRecord, answer_statuses: AnswerStatuses, github_configured: bool
) -> CaseSummaryView:
    return CaseSummaryView.model_validate(
        _summary_fields(record, answer_statuses, github_configured)
    )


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


def case_detail_view(
    record: CaseRecord, answer_statuses: AnswerStatuses, github_configured: bool
) -> CaseDetailView:
    case = record.case
    progress = case.progress
    return CaseDetailView.model_validate(
        {
            **_summary_fields(record, answer_statuses, github_configured),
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


GitHubLogin = Annotated[str, Field(min_length=1, max_length=39, pattern=r"^[A-Za-z0-9-]+$")]
ReviewText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
DocumentId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=300)]


class NotWrongVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["not_wrong"]

    @property
    def finding(self) -> None:
        return None


class WrongVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["wrong"]
    failure_type: FailureType
    correction: ReviewText | None = None
    expected_doc: DocumentId | None = None

    @model_validator(mode="after")
    def _knowledge_fix_needs_the_correction(self) -> "WrongVerdict":
        if self.failure_type in KNOWLEDGE_TYPES and self.correction is None:
            raise ValueError(
                f"a type {self.failure_type.value} review needs the correction, "
                "the fix is drafted from it"
            )
        return self

    @property
    def finding(self) -> WrongAnswer:
        return WrongAnswer(self.failure_type, self.correction, self.expected_doc)


class SubmitReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reviewed_by: GitHubLogin
    review: Annotated[NotWrongVerdict | WrongVerdict, Field(discriminator="verdict")]


class KnowledgeSearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: ReviewText


class ReviewView(BaseModel):
    source: ReviewSource
    reviewed_by: str | None
    reviewed_at: datetime
    simulated: bool
    spot_check: bool
    is_wrong: bool
    failure_type: FailureType | None
    correction: MaskedText | None
    expected_doc: MaskedText | None


class TriggerView(BaseModel):
    kind: TriggerKind
    reason: MaskedText | None


class PendingReviewView(BaseModel):
    run_id: uuid.UUID
    flagged_at: datetime
    message: MaskedText | None
    answer: MaskedText | None
    triggers: list[TriggerView]


class ReviewQueueView(BaseModel):
    pending: list[PendingReviewView]
    spot_check_available: bool


class SpotCheckView(BaseModel):
    run_id: uuid.UUID | None


class ToolOutputView(BaseModel):
    tool: str
    arguments: MaskedText
    content: MaskedText


class PassageRefView(BaseModel):
    marker: str
    doc_id: str
    chunk_id: str
    title: MaskedText
    score: float
    cited: bool


class JudgeOpinionView(BaseModel):
    judge: SignalKey
    passed: bool
    reason: MaskedText
    judge_model: str


class ReviewTurnView(BaseModel):
    run_id: uuid.UUID
    asked_at: datetime
    flagged_at: datetime | None
    waits_for_review: bool
    message: MaskedText
    earlier_messages: list[MaskedText]
    answer: MaskedText | None
    abstained: bool | None
    cited_doc_ids: list[str]
    retrieved_doc_ids: list[str]
    evidence_stored: bool
    tool_outputs: list[ToolOutputView]
    earlier_tool_outputs: list[ToolOutputView]
    passages: list[PassageRefView]
    opinions: list[JudgeOpinionView]
    triggers: list[TriggerView]
    trace_url: str | None
    reviews: list[ReviewView]
    case_state: CaseState | None


class ReviewSubmittedView(BaseModel):
    review: ReviewView
    applied: Applied
    case_state: CaseState | None
    next_run_id: uuid.UUID | None


class KnowledgePassageView(BaseModel):
    doc_id: str
    chunk_id: str
    source_type: SourceType
    score: float
    content: MaskedText


class KnowledgeSearchView(BaseModel):
    query: MaskedText
    passages: list[KnowledgePassageView]


def review_view(review: RecordedReview) -> ReviewView:
    finding = review.finding
    return ReviewView(
        source=review.source,
        reviewed_by=review.reviewed_by,
        reviewed_at=review.reviewed_at,
        simulated=review.simulated,
        spot_check=review.spot_check,
        is_wrong=finding is not None,
        failure_type=finding.failure_type if finding else None,
        correction=finding.correction if finding else None,
        expected_doc=finding.expected_doc if finding else None,
    )


def _trigger_view(trigger: Trigger) -> TriggerView:
    return TriggerView(kind=trigger.kind, reason=trigger.reason)


def pending_review_view(pending: PendingReview) -> PendingReviewView:
    return PendingReviewView(
        run_id=pending.run_id,
        flagged_at=pending.flagged_at,
        message=pending.message,
        answer=pending.answer,
        triggers=[_trigger_view(trigger) for trigger in pending.triggers],
    )


def _tool_output_views(outputs: tuple[ToolOutput, ...]) -> list[ToolOutputView]:
    return [
        ToolOutputView(tool=output.tool, arguments=output.arguments, content=output.content)
        for output in outputs
    ]


def review_turn_view(turn: TurnUnderReview, trace_url: str | None) -> ReviewTurnView:
    record, evidence = turn.record, turn.evidence
    cited_chunk_ids = {ref.chunk_id for ref in record.cited} if record else set()
    return ReviewTurnView(
        run_id=turn.run_id,
        asked_at=turn.asked_at,
        flagged_at=turn.flagged_at,
        waits_for_review=turn.waits_for_review,
        message=turn.message,
        earlier_messages=list(turn.earlier_messages),
        answer=record.answer if record else None,
        abstained=record.abstained if record else None,
        cited_doc_ids=list(dict.fromkeys(ref.doc_id for ref in record.cited)) if record else [],
        retrieved_doc_ids=(
            list(dict.fromkeys(ref.doc_id for ref in record.retrieved)) if record else []
        ),
        evidence_stored=evidence is not None,
        tool_outputs=_tool_output_views(evidence.tool_outputs) if evidence else [],
        earlier_tool_outputs=_tool_output_views(evidence.earlier_tool_outputs) if evidence else [],
        passages=[
            PassageRefView(
                marker=passage.marker,
                doc_id=passage.doc_id,
                chunk_id=passage.chunk_id,
                title=passage.title,
                score=passage.score,
                cited=passage.chunk_id in cited_chunk_ids,
            )
            for passage in (evidence.passages if evidence else ())
        ],
        opinions=[
            JudgeOpinionView(
                judge=opinion.judge,
                passed=opinion.passed,
                reason=opinion.reason,
                judge_model=opinion.judge_model,
            )
            for opinion in turn.opinions
        ],
        triggers=[_trigger_view(trigger) for trigger in turn.triggers],
        trace_url=trace_url,
        reviews=[review_view(review) for review in turn.reviews],
        case_state=turn.case_state,
    )


def knowledge_search_view(query: str, chunks: list[RetrievedChunk]) -> KnowledgeSearchView:
    return KnowledgeSearchView(
        query=query,
        passages=[
            KnowledgePassageView(
                doc_id=chunk.doc_id,
                chunk_id=chunk.chunk_id,
                source_type=chunk.source_type,
                score=chunk.score,
                content=chunk.content,
            )
            for chunk in chunks
        ],
    )
