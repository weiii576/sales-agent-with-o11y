import logging
import secrets
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sales_core.db.models import IndexState, QaEntry, QaStatus, ReviewCaseRow
from sales_core.detection.jobs import DetectionJobs
from sales_core.feedback.langsmith import Tracing
from sales_core.fixes.answers import (
    AnswerIndex,
    AnswerIndexSyncError,
    AnswerStateError,
    AnswerWouldRegressError,
    approve_answer,
    list_answers,
    retire_answer,
)
from sales_core.fixes.approval_check import ApprovalCheckUnavailableError
from sales_core.fixes.metrics import loop_metrics
from sales_core.fixes.review_log import ReviewLog, apply_review
from sales_core.fixes.review_queue import ReviewQueueReader
from sales_core.fixes.store import ReviewCaseStore
from sales_core.index.sync import SyncResult
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings
from sqlalchemy import Engine, select

from sales_api.admin_views import (
    AnswerChangeView,
    AnswersView,
    AnswerView,
    ApproveAnswerRequest,
    CaseDetailView,
    CasesView,
    KnowledgeSearchRequest,
    KnowledgeSearchView,
    OverviewView,
    ReviewQueueView,
    ReviewSubmittedView,
    ReviewTurnView,
    SpotCheckView,
    SubmitReviewRequest,
    answer_view,
    case_detail_view,
    case_summary_view,
    index_sync_view,
    knowledge_search_view,
    overview_view,
    pending_review_view,
    review_turn_view,
    review_view,
)

logger = logging.getLogger(__name__)

INTERNAL_PREFIX = "/internal"
ADMIN_PREFIX = f"{INTERNAL_PREFIX}/admin"
PROXY_HEADERS = (
    "x-forwarded-for",
    "x-forwarded-proto",
    "x-forwarded-port",
    "x-forwarded-host",
    "x-amzn-trace-id",
    "forwarded",
    "via",
)
INDEX_SYNC_FAILED = "index_sync_failed"
APPROVAL_CHECK_UNAVAILABLE = "approval_check_unavailable"
ANSWER_WOULD_REGRESS = "answer_would_regress"
KNOWLEDGE_SEARCH_PASSAGES = 12


def _case_run_ids(engine: Engine) -> frozenset[uuid.UUID]:
    with engine.connect() as connection:
        return frozenset(connection.execute(select(ReviewCaseRow.run_id)).scalars())


def _answer_statuses(engine: Engine) -> dict[uuid.UUID, QaStatus]:
    with engine.connect() as connection:
        return {
            row.id: row.status for row in connection.execute(select(QaEntry.id, QaEntry.status))
        }


def _answer(engine: Engine, answer_id: uuid.UUID) -> AnswerView:
    with engine.connect() as connection:
        row = connection.execute(select(QaEntry).where(QaEntry.id == answer_id)).one()
    return answer_view(QaEntry(**row._mapping), _case_run_ids(engine))


def refuse_proxied_request(request: Request) -> None:
    if any(header in request.headers for header in PROXY_HEADERS):
        raise HTTPException(status.HTTP_404_NOT_FOUND)


def create_admin_router(settings: Settings) -> APIRouter:
    def require_service_credential(
        authorization: Annotated[str | None, Header()] = None,
    ) -> None:
        expected = settings.admin_service_token
        if expected is None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "the admin API is off because ADMIN_SERVICE_TOKEN is not set",
            )
        supplied = (authorization or "").removeprefix("Bearer ")
        if not secrets.compare_digest(supplied.encode(), expected.get_secret_value().encode()):
            raise HTTPException(
                status.HTTP_401_UNAUTHORIZED,
                "the admin API needs the service credential",
                headers={"WWW-Authenticate": "Bearer"},
            )

    def answer_index(request: Request) -> AnswerIndex:
        index: AnswerIndex = request.app.state.services.answers
        return index

    def engine(index: Annotated[AnswerIndex, Depends(answer_index)]) -> Engine:
        return index.engine

    def tracing(request: Request) -> Tracing | None:
        connected: Tracing | None = request.app.state.services.tracing
        return connected

    def jobs(request: Request) -> DetectionJobs:
        queued: DetectionJobs = request.app.state.services.jobs
        return queued

    def retriever(request: Request) -> Retriever:
        found: Retriever = request.app.state.services.retriever
        return found

    Index = Annotated[AnswerIndex, Depends(answer_index)]
    Database = Annotated[Engine, Depends(engine)]
    Traces = Annotated[Tracing | None, Depends(tracing)]
    router = APIRouter(
        prefix=ADMIN_PREFIX,
        dependencies=[Depends(refuse_proxied_request), Depends(require_service_credential)],
        include_in_schema=False,
    )

    def changed(index: AnswerIndex, answer_id: uuid.UUID, result: SyncResult) -> AnswerChangeView:
        return AnswerChangeView(
            answer=_answer(index.engine, answer_id), index=index_sync_view(result)
        )

    def index_sync_failure(
        action: str, answer_id: uuid.UUID, error: AnswerIndexSyncError
    ) -> HTTPException:
        logger.error(
            "%s of answer %s changed its status but the index sync failed: %s",
            action,
            answer_id,
            type(error.__cause__).__name__,
        )
        return HTTPException(status.HTTP_502_BAD_GATEWAY, INDEX_SYNC_FAILED)

    @router.get("/overview")
    def overview(database: Database, traces: Traces) -> OverviewView:
        with database.connect() as connection:
            index_version = connection.execute(select(IndexState.index_version)).scalar_one()
        return overview_view(
            loop_metrics(database), index_version, traces.project_url if traces else None
        )

    @router.get("/cases")
    def cases(database: Database) -> CasesView:
        answer_statuses = _answer_statuses(database)
        return CasesView(
            cases=[
                case_summary_view(record, answer_statuses)
                for record in ReviewCaseStore(database).records()
            ]
        )

    @router.get("/cases/{run_id}")
    def case(run_id: uuid.UUID, database: Database) -> CaseDetailView:
        record = ReviewCaseStore(database).record(run_id)
        if record is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "there is no such case")
        return case_detail_view(record, _answer_statuses(database))

    @router.get("/reviews")
    def reviews(database: Database) -> ReviewQueueView:
        reader = ReviewQueueReader(database)
        return ReviewQueueView(
            pending=[pending_review_view(pending) for pending in reader.pending()],
            spot_check_available=reader.spot_check_candidate() is not None,
        )

    @router.get("/reviews/spot-check")
    def spot_check(database: Database) -> SpotCheckView:
        return SpotCheckView(run_id=ReviewQueueReader(database).spot_check_candidate())

    @router.get("/reviews/{run_id}")
    def review_turn(run_id: uuid.UUID, database: Database, traces: Traces) -> ReviewTurnView:
        turn = ReviewQueueReader(database).turn(run_id)
        if turn is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "there is no such turn")
        return review_turn_view(turn, traces.trace_url(run_id) if traces else None)

    @router.post("/reviews/{run_id}")
    def submit_review(
        run_id: uuid.UUID,
        body: SubmitReviewRequest,
        database: Database,
        traces: Traces,
        queued: Annotated[DetectionJobs, Depends(jobs)],
    ) -> ReviewSubmittedView:
        reader = ReviewQueueReader(database)
        if reader.turn(run_id) is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "there is no such turn")
        review = ReviewLog(database).record_admin(run_id, body.review.finding, body.reviewed_by)
        applied = apply_review(database, review, traces)
        try:
            queued.advance_case(run_id)
        except Exception as error:
            logger.error(
                "the review of %s is recorded but its job was not queued: %s",
                run_id,
                type(error).__name__,
            )
        case = ReviewCaseStore(database).get(run_id)
        return ReviewSubmittedView(
            review=review_view(review),
            applied=applied,
            case_state=case.state if case else None,
            next_run_id=reader.next_pending(),
        )

    @router.post("/knowledge-search")
    def knowledge_search(
        body: KnowledgeSearchRequest, found: Annotated[Retriever, Depends(retriever)]
    ) -> KnowledgeSearchView:
        result = found.search(
            body.query, tenant_id=settings.tenant_id, result_count=KNOWLEDGE_SEARCH_PASSAGES
        )
        return knowledge_search_view(body.query, result.chunks)

    @router.get("/answers")
    def answers(database: Database) -> AnswersView:
        case_run_ids = _case_run_ids(database)
        return AnswersView(
            answers=[answer_view(entry, case_run_ids) for entry in list_answers(database)]
        )

    @router.post("/answers/{answer_id}/approve")
    def approve(answer_id: uuid.UUID, body: ApproveAnswerRequest, index: Index) -> AnswerChangeView:
        try:
            result = approve_answer(index, answer_id, body.approved_by)
        except AnswerWouldRegressError as error:
            logger.warning("%s", error)
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                {
                    "code": ANSWER_WOULD_REGRESS,
                    "questions": [
                        {
                            "id": question.id,
                            "question": question.question,
                            "rank_before": question.rank_before,
                            "rank_after": question.rank_after,
                        }
                        for question in error.displaced
                    ],
                },
            ) from error
        except ApprovalCheckUnavailableError as error:
            logger.error("%s, caused by %s", error, type(error.__cause__).__name__)
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, APPROVAL_CHECK_UNAVAILABLE) from error
        except AnswerStateError as error:
            raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
        except AnswerIndexSyncError as error:
            raise index_sync_failure("approval", answer_id, error) from error
        return changed(index, answer_id, result)

    @router.post("/answers/{answer_id}/retire")
    def retire(answer_id: uuid.UUID, index: Index) -> AnswerChangeView:
        try:
            result = retire_answer(index, answer_id)
        except AnswerStateError as error:
            raise HTTPException(status.HTTP_409_CONFLICT, str(error)) from error
        except AnswerIndexSyncError as error:
            raise index_sync_failure("retirement", answer_id, error) from error
        return changed(index, answer_id, result)

    return router
