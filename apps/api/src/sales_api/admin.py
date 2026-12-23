import logging
import secrets
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sales_core.db.models import IndexState, QaEntry, QaStatus, ReviewCaseRow
from sales_core.fixes.answers import (
    AnswerIndex,
    AnswerIndexSyncError,
    AnswerStateError,
    approve_answer,
    list_answers,
    retire_answer,
)
from sales_core.fixes.metrics import loop_metrics
from sales_core.fixes.store import ReviewCaseStore
from sales_core.index.sync import SyncResult
from sales_core.settings import Settings
from sqlalchemy import Engine, select

from sales_api.admin_views import (
    AnswerChangeView,
    AnswersView,
    AnswerView,
    ApproveAnswerRequest,
    CaseDetailView,
    CasesView,
    OverviewView,
    answer_view,
    case_detail_view,
    case_summary_view,
    index_sync_view,
    overview_view,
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

    Index = Annotated[AnswerIndex, Depends(answer_index)]
    Database = Annotated[Engine, Depends(engine)]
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
    def overview(database: Database) -> OverviewView:
        with database.connect() as connection:
            index_version = connection.execute(select(IndexState.index_version)).scalar_one()
            trace_urls = list(
                connection.execute(
                    select(ReviewCaseRow.trace_url)
                    .order_by(ReviewCaseRow.confirmed_at.desc())
                    .limit(1)
                ).scalars()
            )
        return overview_view(loop_metrics(database), index_version, trace_urls)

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
