import json
import os
import re
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langsmith import Client
from pydantic import ValidationError
from sales_api.admin import ADMIN_PREFIX, INTERNAL_PREFIX, PROXY_HEADERS
from sales_api.admin_views import NextStep
from sales_api.main import create_app
from sales_api.services import Services
from sales_core.agent.runner import Agent
from sales_core.agent.tools import AgentTools
from sales_core.db.models import (
    CaseState,
    Chunk,
    FailureType,
    QaEntry,
    QaStatus,
    ReviewCaseRow,
    ReviewRequest,
    ReviewRow,
    ReviewSource,
    ReviewTriggerRow,
    SourceType,
    TriggerKind,
    Turn,
)
from sales_core.db.models import JudgeVerdict as JudgeVerdictRow
from sales_core.feedback.langsmith import Tracing
from sales_core.feedback.turns import TurnLog
from sales_core.fixes.answers import AnswerIndex
from sales_core.fixes.approval_check import ApprovalCheck, GoldenQuestion
from sales_core.fixes.metrics import loop_metrics
from sales_core.fixes.review_log import ReviewLog
from sales_core.fixes.store import ReviewCaseStore
from sales_core.retrieval.rerank import Reranker
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings
from sales_core.testing import (
    RecordingDetectionJobs,
    RecordingFeedbackSink,
    ScoresByContent,
    ScriptedChatModel,
    VectorsByText,
    direction,
)
from sqlalchemy import Engine, create_engine, insert, select

FIXTURES = Path(__file__).resolve().parents[3] / "contracts" / "admin"
SERVICE_TOKEN = "test-service-token-0123456789abcdef"
START = datetime(2026, 12, 20, 2, 0, tzinfo=UTC)
PROJECT_ID = uuid.UUID("00000000-0000-4000-8000-0000000000bb")
PROJECT_URL = f"https://aws.smith.langchain.com/o/00000000-0000-4000-8000-0000000000aa/projects/p/{PROJECT_ID}"
TRACE_URL = PROJECT_URL + "/trace/{run_id}/run/{run_id}"
REVIEWER = "weiii576"
WARRANTY_DOC = "kb/policies/warranty-earphones.md"
WARRANTY_EDIT = {
    "doc_id": WARRANTY_DOC,
    "old_text": "耳機類產品保固 12 個月。",
    "new_text": "耳機類產品保固 18 個月。",
}
PULL_REQUEST = "https://github.com/weiii576/sales-agent-with-o11y/pull/12"
REGRESSION_PULL_REQUEST = "https://github.com/weiii576/sales-agent-with-o11y/pull/14"
ISSUE = "https://github.com/weiii576/sales-agent-with-o11y/issues/13"
GATES = [
    {"name": "retrieval", "passed": True, "summary": "no regression: top 1 82, top 5 83 of 84"},
    {"name": "agent", "passed": False, "summary": "regression: 33 of 37, baseline minimum 34"},
]


def _id(number: int) -> uuid.UUID:
    return uuid.UUID(f"0194f3a0-0000-7000-8000-{number:012d}")


def _hours(count: float) -> datetime:
    return START + timedelta(hours=count)


def _verification(*, correct: bool) -> dict[str, Any]:
    return {
        "question": "請問耳機類商品的保固期限有多長？",
        "answer": "耳機類產品保固 18 個月。" if correct else "耳機類產品保固 12 個月。",
        "expected_doc_id": WARRANTY_DOC,
        "retrieved_doc_ids": [WARRANTY_DOC, "kb/policies/returns.md"],
        "retrieval_passed": True,
        "correctness_passed": correct,
        "correctness_reason": (
            "回覆指出保固 18 個月，與正確答案一致。"
            if correct
            else "回覆仍說 12 個月，顧客可撥 0912-345-678 詢問。"
        ),
        "judge_model": "Qwen/Qwen4-Max",
        "prompt_version": "correctness-1",
        "index_version": 3,
    }


DRAFT_ANSWER = _id(101)
APPROVED_ANSWER = _id(102)
RETIRED_ANSWER = _id(103)

CONFIRMED = _id(1)
PROPOSED_ANSWER = _id(2)
PROPOSED_DOCUMENT = _id(3)
APPROVED_WITH_ANSWER = _id(4)
APPROVED_DOCUMENT = _id(5)
INDEXED = _id(6)
VERIFIED = _id(7)
RETURNED = _id(8)
TICKETED = _id(9)

CASES: dict[str, dict[str, Any]] = {
    "confirmed": {
        "run_id": CONFIRMED,
        "failure_type": FailureType.KNOWLEDGE_GAP,
        "state": CaseState.CONFIRMED,
        "correction": "可以寄到離島，運費另計。",
        "confirmed_at": _hours(9),
    },
    "proposed-answer": {
        "run_id": PROPOSED_ANSWER,
        "failure_type": FailureType.KNOWLEDGE_GAP,
        "state": CaseState.PROPOSED,
        "question": "請問訂單可以選擇宅配貨到付款嗎？",
        "correction": "單筆訂單 10,000 元以下可選擇宅配貨到付款。",
        "qa_entry_id": DRAFT_ANSWER,
        "simulated_review": True,
        "regression_pull_request_url": REGRESSION_PULL_REQUEST,
        "flagged_at": _hours(7),
        "confirmed_at": _hours(8),
        "proposed_at": _hours(8.5),
    },
    "proposed-document": {
        "run_id": PROPOSED_DOCUMENT,
        "failure_type": FailureType.CONTENT_ERROR,
        "state": CaseState.PROPOSED,
        "question": "請問耳機類商品的保固期限有多長？",
        "correction": "耳機類產品保固 18 個月。",
        "expected_doc": WARRANTY_DOC,
        "cited_doc_ids": [WARRANTY_DOC],
        "document_edit": WARRANTY_EDIT,
        "pull_request_url": PULL_REQUEST,
        "regression_pull_request_url": PULL_REQUEST,
        "confirmed_at": _hours(7),
        "proposed_at": _hours(7.5),
    },
    "approved-answer": {
        "run_id": APPROVED_WITH_ANSWER,
        "failure_type": FailureType.KNOWLEDGE_GAP,
        "state": CaseState.APPROVED,
        "question": "請問可以開立三聯式發票嗎？",
        "correction": "可以，結帳時填寫統一編號。",
        "qa_entry_id": APPROVED_ANSWER,
        "confirmed_at": _hours(6),
        "proposed_at": _hours(6.5),
        "approved_at": _hours(10),
    },
    "approved-document": {
        "run_id": APPROVED_DOCUMENT,
        "failure_type": FailureType.CONTENT_ERROR,
        "state": CaseState.APPROVED,
        "question": "請問耳機類商品的保固期限有多長？",
        "correction": "耳機類產品保固 18 個月。",
        "document_edit": WARRANTY_EDIT,
        "pull_request_url": PULL_REQUEST,
        "confirmed_at": _hours(5),
        "proposed_at": _hours(5.5),
        "approved_at": _hours(11),
    },
    "indexed": {
        "run_id": INDEXED,
        "failure_type": FailureType.CONTENT_ERROR,
        "state": CaseState.INDEXED,
        "question": "請問耳機類商品的保固期限有多長？",
        "correction": "耳機類產品保固 18 個月。",
        "document_edit": WARRANTY_EDIT,
        "pull_request_url": PULL_REQUEST,
        "confirmed_at": _hours(4),
        "proposed_at": _hours(4.5),
        "approved_at": _hours(12),
        "indexed_at": _hours(12.5),
    },
    "verified": {
        "run_id": VERIFIED,
        "failure_type": FailureType.CONTENT_ERROR,
        "state": CaseState.VERIFIED,
        "question": "請問耳機類商品的保固期限有多長？",
        "correction": "耳機類產品保固 18 個月。",
        "expected_doc": WARRANTY_DOC,
        "cited_doc_ids": [WARRANTY_DOC],
        "document_edit": WARRANTY_EDIT,
        "pull_request_url": PULL_REQUEST,
        "regression_pull_request_url": PULL_REQUEST,
        "verification": _verification(correct=True),
        "gates": GATES,
        "flagged_at": _hours(2),
        "confirmed_at": _hours(3),
        "proposed_at": _hours(3.5),
        "approved_at": _hours(13),
        "indexed_at": _hours(13.5),
        "verified_at": _hours(14),
    },
    "returned": {
        "run_id": RETURNED,
        "failure_type": FailureType.CONTENT_ERROR,
        "state": CaseState.RETURNED,
        "question": "請問耳機類商品的保固期限有多長？",
        "correction": "耳機類產品保固 18 個月，有疑問請寄 owner@example.com。",
        "returned_reason": "the answer does not match the correction: 回覆仍說 12 個月",
        "verification": _verification(correct=False),
        "confirmed_at": _hours(2),
        "proposed_at": _hours(2.5),
        "approved_at": _hours(14),
        "indexed_at": _hours(14.5),
        "returned_at": _hours(15),
    },
    "ticketed": {
        "run_id": TICKETED,
        "failure_type": FailureType.GENERATION_ERROR,
        "state": CaseState.TICKETED,
        "question": "AX-100 是入耳式還是耳罩式？",
        "correction": "規格表沒有列出配戴形式。",
        "issue_url": ISSUE,
        "regression_pull_request_url": REGRESSION_PULL_REQUEST,
        "confirmed_at": _hours(1),
        "ticketed_at": _hours(1.5),
    },
}

EXPECTED_NEXT_STEP = {
    "confirmed": NextStep.LOOP_DRAFTS_FIX,
    "proposed-answer": NextStep.OWNER_APPROVES_ANSWER,
    "proposed-document": NextStep.OWNER_MERGES_PULL_REQUEST,
    "approved-answer": NextStep.LOOP_CONFIRMS_INDEX,
    "approved-document": NextStep.OWNER_REINDEXES,
    "indexed": NextStep.LOOP_VERIFIES,
    "verified": None,
    "returned": NextStep.REVIEWER_REVIEWS_AGAIN,
    "ticketed": None,
}

ANSWERS: list[dict[str, Any]] = [
    {
        "id": DRAFT_ANSWER,
        "question_variants": ["可以貨到付款嗎？", "請問訂單可以選擇宅配貨到付款嗎？"],
        "answer": "單筆訂單 10,000 元以下可選擇宅配貨到付款，洽 0912-345-678。",
        "status": QaStatus.DRAFT,
        "source_trace_id": PROPOSED_ANSWER,
        "possible_duplicates": [
            {
                "doc_id": "kb/policies/payment.md",
                "source_type": "doc",
                "score": 0.812,
                "excerpt": "付款方式｜信用卡\n接受信用卡一次付清與分期。",
            }
        ],
        "created_by": "bridge",
        "created_at": _hours(8.5),
        "updated_at": _hours(8.5),
    },
    {
        "id": APPROVED_ANSWER,
        "question_variants": ["可以開三聯式發票嗎？"],
        "answer": "可以，結帳時填寫統一編號。",
        "status": QaStatus.APPROVED,
        "source_trace_id": APPROVED_WITH_ANSWER,
        "created_by": "bridge",
        "approved_by": "weiii576",
        "approved_at": _hours(10),
        "created_at": _hours(6.5),
        "updated_at": _hours(10),
    },
    {
        "id": RETIRED_ANSWER,
        "question_variants": ["門市營業時間？"],
        "answer": "沒有實體門市。",
        "status": QaStatus.RETIRED,
        "created_by": "weiii576",
        "created_at": _hours(0),
        "updated_at": _hours(1),
    },
]


REVIEWED_IN_CONSOLE: dict[uuid.UUID, dict[str, Any]] = {
    PROPOSED_DOCUMENT: {"source": ReviewSource.ADMIN, "reviewed_by": REVIEWER},
    TICKETED: {"source": ReviewSource.ADMIN, "reviewed_by": REVIEWER, "spot_check": True},
}


def _review_of(case: dict[str, Any]) -> dict[str, Any]:
    imported_from = (
        ReviewSource.SIMULATOR if case.get("simulated_review") else ReviewSource.LANGSMITH
    )
    return {
        "id": uuid.uuid5(case["run_id"], "review"),
        "run_id": case["run_id"],
        "is_wrong": True,
        "failure_type": case["failure_type"],
        "correction": case.get("correction"),
        "expected_doc": case.get("expected_doc"),
        "reviewed_at": case["confirmed_at"] - timedelta(minutes=5),
        "source": imported_from,
        **REVIEWED_IN_CONSOLE.get(case["run_id"], {}),
    }


@dataclass
class AdminBench:
    engine: Engine
    kb_dir: Path
    answer_engine: Engine | None = None
    tracing: Tracing | None = None
    jobs: RecordingDetectionJobs = field(default_factory=RecordingDetectionJobs)
    reranker: Reranker = field(default_factory=lambda: ScoresByContent({}))
    golden: list[GoldenQuestion] = field(default_factory=list)

    @property
    def embedder(self) -> VectorsByText:
        return VectorsByText({}, default=direction(1.0))

    @asynccontextmanager
    async def services(self) -> AsyncIterator[Services]:
        settings = Settings(_env_file=None)
        retriever = Retriever(self.engine, self.embedder, self.reranker)
        yield Services(
            agent=Agent.build(
                settings=settings,
                engine=self.engine,
                model=ScriptedChatModel(replies=[], verdicts=[]),
                tools=AgentTools(self.engine, retriever),
                checkpointer=InMemorySaver(),
                tracing=None,
            ),
            turn_log=TurnLog(self.engine, self.embedder, 0.87),
            feedback=RecordingFeedbackSink(),
            jobs=self.jobs,
            answers=AnswerIndex(
                self.answer_engine or self.engine,
                self.embedder,
                self.kb_dir,
                "test",
                ApprovalCheck(retriever, self.reranker, self.golden) if self.golden else None,
            ),
            retriever=retriever,
            tracing=self.tracing,
        )

    def client(
        self,
        token: str | None = SERVICE_TOKEN,
        *,
        authorized: bool = True,
        raise_server_exceptions: bool = True,
    ) -> TestClient:
        settings = Settings(_env_file=None, admin_service_token=token)
        client = TestClient(
            create_app(settings, self.services()),
            raise_server_exceptions=raise_server_exceptions,
        )
        if authorized:
            client.headers["Authorization"] = f"Bearer {SERVICE_TOKEN}"
        return client

    def seed(
        self,
        cases: Sequence[str] = tuple(CASES),
        extra_cases: Sequence[dict[str, Any]] = (),
    ) -> None:
        with self.engine.begin() as connection:
            for answer in ANSWERS:
                connection.execute(insert(QaEntry).values(**answer))
            for case in [*(CASES[name] for name in cases), *extra_cases]:
                review = _review_of(case)
                connection.execute(insert(ReviewRow).values(**review))
                connection.execute(
                    insert(ReviewCaseRow).values(
                        trace_url=TRACE_URL.format(run_id=case["run_id"]),
                        reviewed_at=review["reviewed_at"],
                        review_id=review["id"],
                        **case,
                    )
                )
            connection.execute(
                insert(ReviewRequest),
                [
                    {"run_id": _id(201), "requested_at": _hours(16), "reviewed_at": None},
                    {"run_id": _id(202), "requested_at": _hours(15.5), "reviewed_at": None},
                    {"run_id": _id(203), "requested_at": _hours(1), "reviewed_at": _hours(2)},
                ],
            )

    def answer(self, answer_id: uuid.UUID) -> QaEntry:
        with self.engine.connect() as connection:
            row = connection.execute(select(QaEntry).where(QaEntry.id == answer_id)).one()
        return QaEntry(**row._mapping)

    def indexed_doc_ids(self) -> set[str]:
        with self.engine.connect() as connection:
            return set(connection.execute(select(Chunk.doc_id)).scalars())


@pytest.fixture
def bench(clean_database: Engine, tmp_path: Path) -> AdminBench:
    return AdminBench(
        clean_database,
        tmp_path,
        tracing=Tracing(
            client=cast(Client, object()),
            project_name="test",
            project_id=PROJECT_ID,
            project_url=PROJECT_URL,
        ),
    )


def _matches_fixture(name: str, body: Any) -> None:
    fixture = FIXTURES / f"{name}.json"
    recorded = json.dumps(body, ensure_ascii=False, indent=2) + "\n"
    if os.environ.get("UPDATE_ADMIN_FIXTURES"):
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.write_text(recorded, encoding="utf-8")
    assert fixture.exists(), f"{fixture} is missing, run make admin-fixtures"
    assert recorded == fixture.read_text(encoding="utf-8"), (
        f"{fixture.name} no longer matches what the admin API returns. "
        "Run make admin-fixtures, then update apps/web/lib/admin/schema.ts to parse the new shape."
    )


APPROVAL = {"approved_by": "weiii576"}
LOAD_BALANCER_HEADERS = {
    "X-Forwarded-For": "203.0.113.9",
    "X-Forwarded-Proto": "https",
    "X-Forwarded-Port": "443",
    "X-Amzn-Trace-Id": "Root=1-67891233-abcdef012345678912345678",
}
KNOWN_ROUTES = {
    ("GET", "/internal/admin/overview"),
    ("GET", "/internal/admin/cases"),
    ("GET", "/internal/admin/cases/{run_id}"),
    ("GET", "/internal/admin/answers"),
    ("POST", "/internal/admin/answers/{answer_id}/approve"),
    ("POST", "/internal/admin/answers/{answer_id}/retire"),
    ("GET", "/internal/admin/reviews"),
    ("GET", "/internal/admin/reviews/spot-check"),
    ("GET", "/internal/admin/reviews/{run_id}"),
    ("POST", "/internal/admin/reviews/{run_id}"),
    ("POST", "/internal/admin/knowledge-search"),
}


def _internal_routes(app: FastAPI) -> list[tuple[str, str, str]]:
    found = []
    for route in iter_route_contexts(app.routes):
        template = route.path or ""
        if not template.startswith(INTERNAL_PREFIX):
            continue
        assert isinstance(route.original_route, APIRoute), (
            f"{template} is under {INTERNAL_PREFIX} but is not a plain API route, "
            "so this test cannot prove it is guarded"
        )
        path = re.sub(r"{[^}]+}", str(DRAFT_ANSWER), template)
        found.extend((method, template, path) for method in sorted(route.methods or ()))
    return found


def _status_codes(client: TestClient, headers: dict[str, str]) -> dict[tuple[str, str], int]:
    assert isinstance(client.app, FastAPI)
    return {
        (method, template): client.request(method, path, headers=headers, json=APPROVAL).status_code
        for method, template, path in _internal_routes(client.app)
    }


def test_every_route_under_internal_refuses_a_request_without_the_service_credential(
    bench: AdminBench,
) -> None:
    bench.seed()
    with bench.client(authorized=False) as client:
        missing = _status_codes(client, {})
        wrong = _status_codes(client, {"Authorization": "Bearer " + "x" * 40})

    assert set(missing) >= KNOWN_ROUTES
    assert {route: code for route, code in missing.items() if code != 401} == {}
    assert {route: code for route, code in wrong.items() if code != 401} == {}
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.DRAFT


def test_every_route_under_internal_is_off_when_the_api_has_no_service_credential(
    bench: AdminBench,
) -> None:
    bench.seed()
    with bench.client(token=None) as client:
        unset = _status_codes(client, {})
        empty = _status_codes(client, {"Authorization": "Bearer "})

    assert set(unset) >= KNOWN_ROUTES
    assert {route: code for route, code in unset.items() if code != 503} == {}
    assert {route: code for route, code in empty.items() if code != 503} == {}
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.DRAFT


def test_every_route_under_internal_refuses_a_request_that_came_through_the_load_balancer(
    bench: AdminBench,
) -> None:
    bench.seed()
    with bench.client() as client:
        forwarded = _status_codes(client, LOAD_BALANCER_HEADERS)
        direct = client.get(f"{ADMIN_PREFIX}/overview")

    assert set(forwarded) >= KNOWN_ROUTES
    assert {route: code for route, code in forwarded.items() if code != 404} == {}
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.DRAFT
    assert direct.status_code == 200


@pytest.mark.parametrize("header", PROXY_HEADERS)
def test_one_proxy_header_is_enough_to_refuse_even_with_the_right_credential(
    bench: AdminBench, header: str
) -> None:
    bench.seed()
    with bench.client() as client:
        response = client.post(
            f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/approve",
            json=APPROVAL,
            headers={header: "203.0.113.9"},
        )

    assert response.status_code == 404
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.DRAFT


def test_a_route_added_under_internal_without_the_guards_is_caught(bench: AdminBench) -> None:
    settings = Settings(_env_file=None, admin_service_token=SERVICE_TOKEN)
    app = create_app(settings, bench.services())

    @app.get(f"{INTERNAL_PREFIX}/forgotten")
    def forgotten() -> dict[str, bool]:
        return {"guarded": False}

    with TestClient(app) as client:
        anonymous = _status_codes(client, {})
        client.headers["Authorization"] = f"Bearer {SERVICE_TOKEN}"
        forwarded = _status_codes(client, LOAD_BALANCER_HEADERS)

    route = ("GET", "/internal/forgotten")
    assert {route: code for route, code in anonymous.items() if code != 401} == {route: 200}
    assert {route: code for route, code in forwarded.items() if code != 404} == {route: 200}


def test_a_service_credential_too_short_to_be_a_secret_is_rejected_at_startup() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, admin_service_token="short")


def test_an_empty_service_credential_counts_as_unset() -> None:
    assert Settings(_env_file=None, admin_service_token="").admin_service_token is None


def test_admin_routes_are_not_reachable_under_the_public_api_prefix(bench: AdminBench) -> None:
    assert ADMIN_PREFIX == "/internal/admin"
    with bench.client() as client:
        internal = client.get("/internal/admin/cases")
        public = [client.get(f"/api{path}") for path in ("/admin/cases", "/internal/admin/cases")]

    assert internal.status_code == 200
    assert [response.status_code for response in public] == [404, 404]


def test_overview_reports_the_loop_metrics_and_what_each_is_computed_from(
    bench: AdminBench,
) -> None:
    bench.seed()
    metrics = loop_metrics(bench.engine)
    with bench.client() as client:
        response = client.get(f"{ADMIN_PREFIX}/overview")

    assert response.status_code == 200
    body = response.json()
    assert body["case_count"] == len(CASES)
    assert body["failure_types"] == {"A": 3, "B": 5, "C": 0, "D": 1, "E": 0}
    assert body["states"]["proposed"] == 2
    assert (body["review_backlog"], body["oldest_unreviewed_at"]) == (2, "2026-12-20T17:30:00Z")
    assert body["verified_count"] == 1
    assert body["median_lead_time_days"] == metrics.median_lead_time_days == 0.5
    assert (body["recurred_count"], body["recurrence_rate"]) == (0, 0.0)
    assert body["index_version"] == 0
    assert body["annotation_queues_url"] == (
        "https://aws.smith.langchain.com/o/00000000-0000-4000-8000-0000000000aa/annotation-queues"
    )
    _matches_fixture("overview", body)


def test_queue_link_is_there_before_the_first_case_whenever_langsmith_is_configured(
    bench: AdminBench,
) -> None:
    with bench.client() as client:
        overview = client.get(f"{ADMIN_PREFIX}/overview").json()

    assert overview["case_count"] == 0
    assert overview["annotation_queues_url"] == (
        "https://aws.smith.langchain.com/o/00000000-0000-4000-8000-0000000000aa/annotation-queues"
    )


def test_queue_link_is_left_out_when_the_project_address_is_not_https(bench: AdminBench) -> None:
    assert bench.tracing is not None
    bench.tracing = replace(bench.tracing, project_url=PROJECT_URL.replace("https:", "http:"))
    with bench.client() as client:
        overview = client.get(f"{ADMIN_PREFIX}/overview").json()

    assert overview["annotation_queues_url"] is None


def test_empty_database_has_an_overview_cases_and_answers_with_nothing_in_them(
    bench: AdminBench,
) -> None:
    bench.tracing = None
    with bench.client() as client:
        overview = client.get(f"{ADMIN_PREFIX}/overview")
        cases = client.get(f"{ADMIN_PREFIX}/cases")
        answers = client.get(f"{ADMIN_PREFIX}/answers")

    assert (overview.status_code, cases.status_code, answers.status_code) == (200, 200, 200)
    assert overview.json()["case_count"] == 0
    assert overview.json()["median_lead_time_days"] is None
    assert overview.json()["recurrence_rate"] is None
    assert overview.json()["annotation_queues_url"] is None
    assert cases.json() == {"cases": []}
    assert answers.json() == {"answers": []}
    _matches_fixture("overview-empty", overview.json())
    _matches_fixture("cases-empty", cases.json())
    _matches_fixture("answers-empty", answers.json())


def test_cases_are_listed_newest_first_with_the_time_each_entered_its_state(
    bench: AdminBench,
) -> None:
    bench.seed()
    with bench.client() as client:
        response = client.get(f"{ADMIN_PREFIX}/cases")

    assert response.status_code == 200
    cases = response.json()["cases"]
    assert [case["run_id"] for case in cases] == [
        str(CASES[name]["run_id"])
        for name in sorted(CASES, key=lambda name: CASES[name]["confirmed_at"], reverse=True)
    ]
    by_run_id = {case["run_id"]: case for case in cases}
    assert by_run_id[str(VERIFIED)]["state_since"] == "2026-12-20T16:00:00Z"
    assert by_run_id[str(PROPOSED_ANSWER)]["next_step"] == "owner_approves_answer"
    assert [case["run_id"] for case in cases if case["gate_failed"]] == [str(VERIFIED)]
    assert [case["run_id"] for case in cases if case["simulated_review"]] == [str(PROPOSED_ANSWER)]
    _matches_fixture("cases", response.json())


@pytest.mark.parametrize("name", sorted(CASES))
def test_case_detail_says_what_the_case_waits_for(bench: AdminBench, name: str) -> None:
    bench.seed()
    with bench.client() as client:
        response = client.get(f"{ADMIN_PREFIX}/cases/{CASES[name]['run_id']}")

    assert response.status_code == 200
    body = response.json()
    assert body["next_step"] == EXPECTED_NEXT_STEP[name]
    assert [step["state"] for step in body["timeline"]][-1] == body["state"]
    assert body["timeline"][-1]["at"] == body["state_since"]
    assert body["simulated_review"] is (name == "proposed-answer")
    _matches_fixture(f"case-{name}", body)


def test_verified_case_carries_its_whole_timeline_fix_verification_and_gates(
    bench: AdminBench,
) -> None:
    bench.seed()
    with bench.client() as client:
        body = client.get(f"{ADMIN_PREFIX}/cases/{VERIFIED}").json()

    assert [step["state"] for step in body["timeline"]] == [
        "confirmed",
        "proposed",
        "approved",
        "indexed",
        "verified",
    ]
    assert body["target"] == {"kind": "document", **WARRANTY_EDIT, "pull_request_url": PULL_REQUEST}
    assert body["verification"]["passed"] is True
    assert [gate["passed"] for gate in body["gates"]] == [True, False]
    assert body["trace_url"] == TRACE_URL.format(run_id=VERIFIED)


def test_returned_case_carries_its_reason_and_the_failed_verification(bench: AdminBench) -> None:
    bench.seed()
    with bench.client() as client:
        body = client.get(f"{ADMIN_PREFIX}/cases/{RETURNED}").json()

    assert body["returned_reason"].startswith("the answer does not match the correction")
    assert body["verification"]["passed"] is False
    assert body["target"] is None


def test_contact_details_in_stored_text_are_masked(bench: AdminBench) -> None:
    bench.seed()
    with bench.client() as client:
        case = client.get(f"{ADMIN_PREFIX}/cases/{RETURNED}")
        answers = client.get(f"{ADMIN_PREFIX}/answers")

    for response in (case, answers):
        assert "0912-345-678" not in response.text
        assert "owner@example.com" not in response.text
    assert "[email 已遮蔽]" in case.json()["correction"]
    assert "[電話已遮蔽]" in case.json()["verification"]["correctness_reason"]
    assert any("[電話已遮蔽]" in answer["answer"] for answer in answers.json()["answers"])


def test_contact_details_in_a_document_fix_and_its_gates_are_masked(bench: AdminBench) -> None:
    run_id = _id(10)
    bench.seed(
        cases=(),
        extra_cases=[
            {
                **CASES["verified"],
                "run_id": run_id,
                "expected_doc": "王小明 wang@example.com 提供的保固文件",
                "document_edit": {
                    "doc_id": WARRANTY_DOC,
                    "old_text": "保固問題請撥 0912-345-678。",
                    "new_text": "保固問題請寄 owner@example.com。",
                },
                "gates": [
                    {
                        "name": "agent",
                        "passed": False,
                        "summary": "regression on「我的電話是 0912-345-678」",
                    }
                ],
            }
        ],
    )
    with bench.client() as client:
        response = client.get(f"{ADMIN_PREFIX}/cases/{run_id}")

    body = response.json()
    assert response.status_code == 200
    for leaked in ("0912-345-678", "owner@example.com", "wang@example.com"):
        assert leaked not in response.text
    assert body["target"]["old_text"] == "保固問題請撥 [電話已遮蔽]。"
    assert body["target"]["new_text"] == "保固問題請寄 [email 已遮蔽]。"
    assert body["expected_doc"] == "王小明 [email 已遮蔽] 提供的保固文件"
    assert body["gates"][0]["summary"] == "regression on「我的電話是 [電話已遮蔽]」"


def test_unknown_case_is_not_found(bench: AdminBench) -> None:
    with bench.client() as client:
        response = client.get(f"{ADMIN_PREFIX}/cases/{_id(999)}")

    assert response.status_code == 404


def test_answers_carry_their_duplicates_and_the_case_they_came_from(bench: AdminBench) -> None:
    bench.seed()
    with bench.client() as client:
        response = client.get(f"{ADMIN_PREFIX}/answers")

    assert response.status_code == 200
    draft, approved, retired = sorted(
        response.json()["answers"],
        key=lambda answer: ["draft", "approved", "retired"].index(answer["status"]),
    )
    assert draft["source_case_run_id"] == str(PROPOSED_ANSWER)
    assert draft["possible_duplicates"][0]["doc_id"] == "kb/policies/payment.md"
    assert approved["approved_by"] == "weiii576"
    assert retired["source_case_run_id"] is None
    _matches_fixture("answers", response.json())


def _with_fixed_times(change: dict[str, Any]) -> dict[str, Any]:
    stamp = "2026-12-21T00:00:00Z"
    answer = change["answer"]
    return {
        **change,
        "answer": {
            **answer,
            "updated_at": stamp,
            "approved_at": stamp if answer["approved_at"] else None,
        },
    }


def test_approving_a_draft_records_the_approver_and_puts_the_answer_in_the_index(
    bench: AdminBench,
) -> None:
    bench.seed()
    with bench.client() as client:
        response = client.post(
            f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/approve", json={"approved_by": "weiii576"}
        )

    assert response.status_code == 200
    body = response.json()
    assert body["index"] == {"added": 2, "removed": 0, "index_version": 1}
    assert (body["answer"]["status"], body["answer"]["approved_by"]) == ("approved", "weiii576")
    stored = bench.answer(DRAFT_ANSWER)
    assert (stored.status, stored.approved_by) == (QaStatus.APPROVED, "weiii576")
    assert stored.approved_at is not None
    assert bench.indexed_doc_ids() == {f"qa/{DRAFT_ANSWER}"}
    _matches_fixture("answer-change-approved", _with_fixed_times(body))


FREE_SHIPPING = GoldenQuestion("G20", "買多少錢可以免運？", frozenset({"kb/policies/shipping.md"}))
FREE_SHIPPING_PASSAGE = "# 配送說明\n\n單筆訂單滿新台幣 1,000 元免運費。"
DRAFT_PASSAGE = (
    "問：可以貨到付款嗎？\n答：單筆訂單 10,000 元以下可選擇宅配貨到付款，洽 0912-345-678。"
)


def _index_free_shipping(engine: Engine) -> None:
    with engine.begin() as connection:
        connection.execute(
            insert(Chunk).values(
                chunk_id="shipping-free",
                doc_id="kb/policies/shipping.md",
                source_type=SourceType.DOC,
                ordinal=0,
                embedded_text=FREE_SHIPPING_PASSAGE,
                content=FREE_SHIPPING_PASSAGE,
                embedding=direction(1.0),
                content_hash="shipping-free",
                source_version="test",
            )
        )


def test_approval_is_refused_when_the_draft_would_take_first_place_from_the_right_document(
    bench: AdminBench,
) -> None:
    bench.seed()
    _index_free_shipping(bench.engine)
    bench.golden = [FREE_SHIPPING]
    bench.reranker = ScoresByContent({FREE_SHIPPING_PASSAGE: 0.93, DRAFT_PASSAGE: 0.88})
    with bench.client() as client:
        response = client.post(f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/approve", json=APPROVAL)

    assert response.status_code == 409
    assert response.json()["detail"] == {
        "code": "answer_would_regress",
        "questions": [
            {"id": "G20", "question": "買多少錢可以免運？", "rank_before": 1, "rank_after": 2}
        ],
    }
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.DRAFT
    assert bench.indexed_doc_ids() == {"kb/policies/shipping.md"}
    _matches_fixture("answer-approval-refused", response.json())


def test_approval_goes_through_when_the_draft_leaves_every_golden_question_alone(
    bench: AdminBench,
) -> None:
    bench.seed()
    _index_free_shipping(bench.engine)
    bench.golden = [FREE_SHIPPING]
    bench.reranker = ScoresByContent({FREE_SHIPPING_PASSAGE: 0.93, DRAFT_PASSAGE: 0.41})
    with bench.client() as client:
        response = client.post(f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/approve", json=APPROVAL)

    assert response.status_code == 200
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.APPROVED


class BusyReranker:
    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        raise RuntimeError("HTTP 429: model busy")


def test_approval_is_refused_without_calling_it_a_regression_when_the_check_cannot_run(
    bench: AdminBench,
) -> None:
    bench.seed()
    _index_free_shipping(bench.engine)
    bench.golden = [FREE_SHIPPING]
    bench.reranker = BusyReranker()
    with bench.client() as client:
        response = client.post(f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/approve", json=APPROVAL)

    assert response.status_code == 502
    assert response.json() == {"detail": "approval_check_unavailable"}
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.DRAFT
    assert bench.indexed_doc_ids() == {"kb/policies/shipping.md"}


def test_retiring_an_approved_answer_removes_it_from_the_index(bench: AdminBench) -> None:
    bench.seed()
    with bench.client() as client:
        client.post(
            f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/approve", json={"approved_by": "weiii576"}
        )
        response = client.post(f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/retire")

    assert response.status_code == 200
    body = response.json()
    assert body["index"] == {"added": 0, "removed": 2, "index_version": 2}
    assert body["answer"]["status"] == "retired"
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.RETIRED
    assert bench.indexed_doc_ids() == set()
    _matches_fixture("answer-change-retired", _with_fixed_times(body))


def test_case_stops_waiting_for_the_owner_once_its_draft_is_approved_or_retired(
    bench: AdminBench,
) -> None:
    bench.seed()
    case_path = f"{ADMIN_PREFIX}/cases/{PROPOSED_ANSWER}"
    with bench.client() as client:
        waiting = client.get(case_path).json()
        client.post(
            f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/approve", json={"approved_by": "weiii576"}
        )
        approved = client.get(case_path).json()
        client.post(f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/retire")
        retired = client.get(case_path).json()
        listed = client.get(f"{ADMIN_PREFIX}/cases").json()["cases"]

    assert [case["state"] for case in (waiting, approved, retired)] == ["proposed"] * 3
    assert [case["next_step"] for case in (waiting, approved, retired)] == [
        "owner_approves_answer",
        "loop_confirms_index",
        "loop_returns_case",
    ]
    assert {case["run_id"]: case["next_step"] for case in listed}[str(PROPOSED_ANSWER)] == (
        "loop_returns_case"
    )
    _matches_fixture("case-proposed-answer-approved", approved)
    _matches_fixture("case-proposed-answer-retired", retired)


def test_approving_twice_or_approving_a_missing_answer_is_a_conflict(bench: AdminBench) -> None:
    bench.seed()
    with bench.client() as client:
        again = client.post(
            f"{ADMIN_PREFIX}/answers/{APPROVED_ANSWER}/approve", json={"approved_by": "weiii576"}
        )
        missing = client.post(
            f"{ADMIN_PREFIX}/answers/{_id(999)}/approve", json={"approved_by": "weiii576"}
        )
        retired_again = client.post(f"{ADMIN_PREFIX}/answers/{RETIRED_ANSWER}/retire")

    assert (again.status_code, missing.status_code, retired_again.status_code) == (409, 409, 409)
    assert bench.indexed_doc_ids() == set()


@pytest.mark.parametrize("approved_by", ["", "  ", "not a login", "a" * 40])
def test_approval_needs_a_github_login(bench: AdminBench, approved_by: str) -> None:
    bench.seed()
    with bench.client() as client:
        response = client.post(
            f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/approve", json={"approved_by": approved_by}
        )

    assert response.status_code == 422
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.DRAFT


def test_index_sync_failure_is_reported_without_the_text_of_the_answer(
    bench: AdminBench, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bench.seed()

    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("單筆訂單 10,000 元以下可選擇宅配貨到付款")

    monkeypatch.setattr("sales_core.fixes.answers.sync_index", broken)
    with bench.client() as client:
        response = client.post(
            f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/approve", json={"approved_by": "weiii576"}
        )

    assert response.status_code == 502
    assert response.json() == {"detail": "index_sync_failed"}
    assert "宅配" not in caplog.text
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.APPROVED


@pytest.mark.parametrize("action", ["approve", "retire"])
def test_failure_before_the_status_changes_is_not_reported_as_an_index_sync_failure(
    bench: AdminBench, action: str
) -> None:
    bench.seed()
    bench.answer_engine = create_engine(
        "postgresql+psycopg://nobody@127.0.0.1:1/nothing", connect_args={"connect_timeout": 2}
    )
    with bench.client(raise_server_exceptions=False) as client:
        response = client.post(f"{ADMIN_PREFIX}/answers/{DRAFT_ANSWER}/{action}", json=APPROVAL)

    assert response.status_code == 500
    assert "index_sync_failed" not in response.text
    assert bench.answer(DRAFT_ANSWER).status is QaStatus.DRAFT


def test_index_sync_failure_on_retirement_says_the_status_already_changed(
    bench: AdminBench, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    bench.seed()

    def broken(*_: object, **__: object) -> None:
        raise RuntimeError("index is unreachable")

    monkeypatch.setattr("sales_core.fixes.answers.sync_index", broken)
    with bench.client() as client:
        response = client.post(f"{ADMIN_PREFIX}/answers/{APPROVED_ANSWER}/retire", json={})

    assert (response.status_code, response.json()) == (502, {"detail": "index_sync_failed"})
    assert bench.answer(APPROVED_ANSWER).status is QaStatus.RETIRED
    assert "changed its status but the index sync failed: RuntimeError" in caplog.text


GAP_TURN = _id(301)
MIXED_TURN = _id(302)
OLD_TURN = _id(303)
CLEAN_TURN = _id(304)
EARLIER_TURN = _id(300)
SHIPPING_DOC = "kb/policies/shipping.md"
PAYMENT_DOC = "kb/policies/payment.md"
COD_TRUTH = "單筆訂單 10,000 元以下可選擇宅配貨到付款，需加收 30 元手續費。"
SHIPPING_PASSAGE = "# 配送說明\n\n單筆訂單滿新台幣 1,000 元免運費。客服信箱 help@example.com"
PAYMENT_PASSAGE = "# 付款方式\n\n接受信用卡、ATM 轉帳與超商代碼繳費。"
PRODUCT_ROWS = '[{"型號": "AX-200", "名稱": "極光 AX-200", "價格（新台幣）": 3290, "庫存": 64}]'


def _passage(marker: str, chunk_id: str, doc_id: str, title: str, score: float) -> dict[str, Any]:
    return {
        "marker": marker,
        "chunk_id": chunk_id,
        "doc_id": doc_id,
        "source_type": "doc",
        "title": title,
        "score": score,
    }


REVIEW_TURNS: list[dict[str, Any]] = [
    {
        "run_id": EARLIER_TURN,
        "thread_id": "thread-gap",
        "message": "我叫王小明，電話 0912-345-678，想問付款方式",
        "created_at": _hours(19),
        "outcome": {"answer": "接受信用卡。", "abstained": False, "cited": [], "retrieved": []},
    },
    {
        "run_id": GAP_TURN,
        "thread_id": "thread-gap",
        "message": "那可以貨到付款嗎？回信到 wang@example.com",
        "created_at": _hours(19.5),
        "outcome": {
            "answer": "很抱歉，目前的資料沒有提到貨到付款，需要幫您轉接真人客服嗎？",
            "abstained": True,
            "cited": [],
            "retrieved": [
                {"chunk_id": "payment-1", "doc_id": PAYMENT_DOC},
                {"chunk_id": "shipping-1", "doc_id": SHIPPING_DOC},
            ],
        },
        "evidence": {
            "tool_outputs": [
                {
                    "tool": "search_knowledge",
                    "arguments": '{"query": "是否提供貨到付款"}',
                    "content": f"[K1]\n{PAYMENT_PASSAGE}\n\n[K2]\n{SHIPPING_PASSAGE}",
                }
            ],
            "earlier_questions": ["我叫王小明，電話 [電話已遮蔽]，想問付款方式"],
            "earlier_tool_outputs": [
                {
                    "tool": "search_knowledge",
                    "arguments": '{"query": "付款方式"}',
                    "content": f"[K1]\n{PAYMENT_PASSAGE}",
                }
            ],
            "passages": [
                _passage("K1", "payment-1", PAYMENT_DOC, "付款方式", 0.41),
                _passage("K2", "shipping-1", SHIPPING_DOC, "配送說明", 0.12),
            ],
        },
    },
    {
        "run_id": MIXED_TURN,
        "thread_id": "thread-mixed",
        "message": "AX-200 多少錢？保固多久？",
        "created_at": _hours(20.5),
        "outcome": {
            "answer": "AX-200 售價 3,290 元，保固 24 個月 [K1]。",
            "abstained": False,
            "cited": [{"chunk_id": "warranty-1", "doc_id": WARRANTY_DOC}],
            "retrieved": [{"chunk_id": "warranty-1", "doc_id": WARRANTY_DOC}],
        },
        "evidence": {
            "tool_outputs": [
                {
                    "tool": "lookup_product",
                    "arguments": '{"model_number": "AX-200"}',
                    "content": PRODUCT_ROWS,
                },
                {
                    "tool": "search_knowledge",
                    "arguments": '{"query": "耳機保固期限"}',
                    "content": "[K1]\n# 耳機類產品保固\n\n耳機類產品保固 12 個月。",
                },
            ],
            "passages": [_passage("K1", "warranty-1", WARRANTY_DOC, "耳機類產品保固", 0.93)],
        },
    },
    {
        "run_id": OLD_TURN,
        "thread_id": "thread-old",
        "message": "發票可以開統編嗎",
        "created_at": _hours(17),
        "outcome": {"answer": "可以。", "abstained": False, "cited": [], "retrieved": []},
    },
    {
        "run_id": CLEAN_TURN,
        "thread_id": "thread-clean",
        "message": "耳機保固多久？",
        "created_at": _hours(22),
        "outcome": {
            "answer": "耳機類產品保固 12 個月 [K1]。",
            "abstained": False,
            "cited": [{"chunk_id": "warranty-1", "doc_id": WARRANTY_DOC}],
            "retrieved": [{"chunk_id": "warranty-1", "doc_id": WARRANTY_DOC}],
        },
        "evidence": {
            "tool_outputs": [
                {
                    "tool": "search_knowledge",
                    "arguments": '{"query": "耳機保固期限"}',
                    "content": "[K1]\n# 耳機類產品保固\n\n耳機類產品保固 12 個月。",
                }
            ],
            "passages": [_passage("K1", "warranty-1", WARRANTY_DOC, "耳機類產品保固", 0.93)],
        },
    },
]
FLAGGED_AT = {OLD_TURN: _hours(18), GAP_TURN: _hours(20), MIXED_TURN: _hours(21)}
TRIGGERS: list[tuple[uuid.UUID, TriggerKind, str | None]] = [
    (GAP_TURN, TriggerKind.THUMBS_DOWN, "根本沒回答，請打 0912-345-678"),
    (GAP_TURN, TriggerKind.REPHRASED, None),
    (GAP_TURN, TriggerKind.ESCALATED, None),
    (GAP_TURN, TriggerKind.ABSTAINED, None),
    (GAP_TURN, TriggerKind.CONTEXT_INSUFFICIENT, "段落沒有提到貨到付款。"),
    (MIXED_TURN, TriggerKind.UNGROUNDED, "段落寫 12 個月，回覆說 24 個月。"),
    (MIXED_TURN, TriggerKind.IRRELEVANT, "回覆沒有回答顧客問的事。"),
]
VERDICTS: list[tuple[uuid.UUID, str, bool, str]] = [
    (GAP_TURN, "context_sufficiency", False, "段落沒有提到貨到付款。"),
    (GAP_TURN, "groundedness", True, "回覆沒有超出段落。"),
    (GAP_TURN, "answer_relevance", True, "回覆有回應問題。"),
    (MIXED_TURN, "context_sufficiency", True, "段落與產品資料足以回答。"),
    (MIXED_TURN, "groundedness", False, "段落寫 12 個月，回覆說 24 個月。"),
    (MIXED_TURN, "answer_relevance", False, "回覆沒有回答顧客問的事。"),
    (CLEAN_TURN, "context_sufficiency", True, "段落寫明保固期限。"),
    (CLEAN_TURN, "groundedness", True, "回覆與段落一致。"),
    (CLEAN_TURN, "answer_relevance", True, "回覆有回答問題。"),
]


def _seed_review_turns(bench: AdminBench) -> None:
    with bench.engine.begin() as connection:
        connection.execute(insert(Turn), [{"evidence": None, **turn} for turn in REVIEW_TURNS])
        connection.execute(
            insert(ReviewRequest),
            [{"run_id": run_id, "requested_at": at} for run_id, at in FLAGGED_AT.items()],
        )
        connection.execute(
            insert(ReviewTriggerRow),
            [
                {"run_id": run_id, "kind": kind, "reason": reason}
                for run_id, kind, reason in TRIGGERS
            ],
        )
        connection.execute(
            insert(JudgeVerdictRow),
            [
                {
                    "run_id": run_id,
                    "judge": judge,
                    "passed": passed,
                    "reason": reason,
                    "judge_model": "Qwen/Qwen4-Max",
                    "prompt_version": "v1",
                }
                for run_id, judge, passed, reason in VERDICTS
            ],
        )
        connection.execute(
            insert(Chunk),
            [
                {
                    "chunk_id": chunk_id,
                    "doc_id": doc_id,
                    "source_type": SourceType.DOC,
                    "ordinal": 0,
                    "embedded_text": content,
                    "content": content,
                    "embedding": direction(1.0),
                    "content_hash": chunk_id,
                    "source_version": "test",
                }
                for chunk_id, doc_id, content in (
                    ("payment-1", PAYMENT_DOC, PAYMENT_PASSAGE),
                    ("shipping-1", SHIPPING_DOC, SHIPPING_PASSAGE),
                )
            ],
        )


def _wrong(failure_type: str, **fields: Any) -> dict[str, Any]:
    return {
        "reviewed_by": REVIEWER,
        "review": {"verdict": "wrong", "failure_type": failure_type, **fields},
    }


NOT_WRONG = {"reviewed_by": REVIEWER, "review": {"verdict": "not_wrong"}}


def _with_fixed_review_time(body: dict[str, Any]) -> dict[str, Any]:
    return {**body, "review": {**body["review"], "reviewed_at": "2026-12-21T04:00:00Z"}}


def test_review_queue_lists_what_waits_oldest_first_and_counts_what_the_overview_counts(
    bench: AdminBench,
) -> None:
    _seed_review_turns(bench)
    with bench.client() as client:
        queue = client.get(f"{ADMIN_PREFIX}/reviews")
        overview = client.get(f"{ADMIN_PREFIX}/overview")

    assert queue.status_code == 200
    body = queue.json()
    assert [item["run_id"] for item in body["pending"]] == [
        str(OLD_TURN),
        str(GAP_TURN),
        str(MIXED_TURN),
    ]
    assert len(body["pending"]) == overview.json()["review_backlog"] == 3
    assert body["pending"][0]["triggers"] == []
    assert [trigger["kind"] for trigger in body["pending"][1]["triggers"]] == [
        "thumbs_down",
        "rephrased",
        "escalated",
        "abstained",
        "context_insufficient",
    ]
    assert body["pending"][1]["triggers"][0]["reason"] == "根本沒回答，請打 [電話已遮蔽]"
    assert body["pending"][1]["message"] == "那可以貨到付款嗎？回信到 [email 已遮蔽]"
    assert body["spot_check_available"] is True
    _matches_fixture("reviews", body)


def test_review_queue_with_nothing_waiting_and_nothing_to_spot_check(bench: AdminBench) -> None:
    with bench.client() as client:
        queue = client.get(f"{ADMIN_PREFIX}/reviews")
        spot_check = client.get(f"{ADMIN_PREFIX}/reviews/spot-check")

    assert queue.json() == {"pending": [], "spot_check_available": False}
    assert spot_check.json() == {"run_id": None}
    _matches_fixture("reviews-empty", queue.json())
    _matches_fixture("spot-check-none", spot_check.json())


def test_turn_under_review_shows_what_the_reviewer_judges_from(bench: AdminBench) -> None:
    _seed_review_turns(bench)
    with bench.client() as client:
        response = client.get(f"{ADMIN_PREFIX}/reviews/{GAP_TURN}")
        mixed = client.get(f"{ADMIN_PREFIX}/reviews/{MIXED_TURN}").json()

    assert response.status_code == 200
    body = response.json()
    assert body["earlier_messages"] == ["我叫王小明，電話 [電話已遮蔽]，想問付款方式"]
    assert body["abstained"] is True
    assert body["retrieved_doc_ids"] == [PAYMENT_DOC, SHIPPING_DOC]
    assert [output["tool"] for output in body["tool_outputs"]] == ["search_knowledge"]
    assert "[email 已遮蔽]" in body["tool_outputs"][0]["content"]
    assert [(passage["marker"], passage["doc_id"]) for passage in body["passages"]] == [
        ("K1", PAYMENT_DOC),
        ("K2", SHIPPING_DOC),
    ]
    assert [(opinion["judge"], opinion["passed"]) for opinion in body["opinions"]] == [
        ("context_sufficiency", False),
        ("groundedness", True),
        ("answer_relevance", True),
    ]
    assert body["trace_url"] == TRACE_URL.format(run_id=GAP_TURN)
    assert (body["waits_for_review"], body["reviews"], body["case_state"]) == (True, [], None)
    assert [output["tool"] for output in mixed["tool_outputs"]] == [
        "lookup_product",
        "search_knowledge",
    ]
    assert [passage["cited"] for passage in mixed["passages"]] == [True]
    assert mixed["cited_doc_ids"] == [WARRANTY_DOC]
    _matches_fixture("review-turn-flagged", body)
    _matches_fixture("review-turn-product", mixed)


def test_turn_stored_before_evidence_was_kept_says_so_and_has_no_trace_without_langsmith(
    bench: AdminBench,
) -> None:
    _seed_review_turns(bench)
    bench.tracing = None
    with bench.client() as client:
        body = client.get(f"{ADMIN_PREFIX}/reviews/{OLD_TURN}").json()
        missing = client.get(f"{ADMIN_PREFIX}/reviews/{_id(999)}")

    assert (body["evidence_stored"], body["tool_outputs"], body["triggers"]) == (False, [], [])
    assert body["trace_url"] is None
    assert missing.status_code == 404
    _matches_fixture("review-turn-without-evidence", body)


@pytest.mark.parametrize(
    ("failure_type", "fields", "state_after"),
    [
        ("A", {"correction": COD_TRUTH}, CaseState.CONFIRMED),
        ("B", {"correction": COD_TRUTH, "expected_doc": SHIPPING_DOC}, CaseState.CONFIRMED),
        ("C", {"correction": COD_TRUTH, "expected_doc": PAYMENT_DOC}, CaseState.CONFIRMED),
        ("D", {}, CaseState.CONFIRMED),
        ("E", {}, CaseState.CONFIRMED),
    ],
)
def test_review_made_in_the_console_opens_the_case_and_asks_the_worker_to_advance_it(
    bench: AdminBench, failure_type: str, fields: dict[str, str], state_after: CaseState
) -> None:
    _seed_review_turns(bench)
    with bench.client() as client:
        response = client.post(
            f"{ADMIN_PREFIX}/reviews/{GAP_TURN}", json=_wrong(failure_type, **fields)
        )
        case = client.get(f"{ADMIN_PREFIX}/cases/{GAP_TURN}").json()
        queue = client.get(f"{ADMIN_PREFIX}/reviews").json()

    assert response.status_code == 200
    body = response.json()
    assert (body["applied"], body["case_state"]) == ("opened", state_after.value)
    assert body["next_run_id"] == str(OLD_TURN)
    assert body["review"]["reviewed_by"] == REVIEWER
    assert (body["review"]["source"], body["review"]["simulated"]) == ("admin", False)
    assert (case["failure_type"], case["correction"]) == (failure_type, fields.get("correction"))
    assert (case["review_source"], case["reviewed_by"], case["spot_check"]) == (
        "admin",
        REVIEWER,
        False,
    )
    assert case["cited_doc_ids"] == [PAYMENT_DOC, SHIPPING_DOC]
    assert case["trace_url"] == TRACE_URL.format(run_id=GAP_TURN)
    assert case["flagged_at"] == "2026-12-20T22:00:00Z"
    assert str(GAP_TURN) not in [item["run_id"] for item in queue["pending"]]
    assert bench.jobs.cases_to_advance == [GAP_TURN]
    if failure_type == "A":
        _matches_fixture("review-submitted-wrong", _with_fixed_review_time(body))


def test_not_wrong_review_closes_the_item_keeps_the_review_and_opens_no_case(
    bench: AdminBench,
) -> None:
    _seed_review_turns(bench)
    with bench.client() as client:
        response = client.post(f"{ADMIN_PREFIX}/reviews/{MIXED_TURN}", json=NOT_WRONG)
        turn = client.get(f"{ADMIN_PREFIX}/reviews/{MIXED_TURN}").json()
        cases = client.get(f"{ADMIN_PREFIX}/cases").json()
        overview = client.get(f"{ADMIN_PREFIX}/overview").json()

    body = response.json()
    assert response.status_code == 200
    assert (body["applied"], body["case_state"]) == ("unchanged", None)
    assert cases == {"cases": []}
    assert overview["review_backlog"] == 2
    assert turn["waits_for_review"] is False
    assert [(review["is_wrong"], review["failure_type"]) for review in turn["reviews"]] == [
        (False, None)
    ]
    assert bench.jobs.cases_to_advance == [MIXED_TURN]
    _matches_fixture("review-submitted-not-wrong", _with_fixed_review_time(body))


@pytest.mark.parametrize(
    "body",
    [
        {"reviewed_by": REVIEWER},
        {"reviewed_by": REVIEWER, "review": {}},
        {"reviewed_by": REVIEWER, "review": {"verdict": "wrong"}},
        _wrong("A"),
        _wrong("B", correction="   "),
        _wrong("B", expected_doc=SHIPPING_DOC),
        _wrong("F", correction=COD_TRUTH),
        {"reviewed_by": REVIEWER, "review": {"verdict": "not_wrong", "failure_type": "A"}},
        {"reviewed_by": REVIEWER, "review": {"verdict": "not_wrong", "correction": COD_TRUTH}},
        {"review": {"verdict": "not_wrong"}},
        {"reviewed_by": "not a login", "review": {"verdict": "not_wrong"}},
        {**NOT_WRONG, "spot_check": True},
        {**NOT_WRONG, "source": "langsmith"},
    ],
)
def test_review_that_breaks_a_rule_is_refused_and_nothing_is_recorded(
    bench: AdminBench, body: dict[str, Any]
) -> None:
    _seed_review_turns(bench)
    with bench.client() as client:
        response = client.post(f"{ADMIN_PREFIX}/reviews/{GAP_TURN}", json=body)

    assert response.status_code == 422
    assert ReviewLog(bench.engine).history(GAP_TURN) == []
    assert bench.jobs.cases_to_advance == []


def test_review_of_a_turn_that_does_not_exist_is_not_found(bench: AdminBench) -> None:
    with bench.client() as client:
        response = client.post(f"{ADMIN_PREFIX}/reviews/{_id(999)}", json=NOT_WRONG)

    assert response.status_code == 404
    assert bench.jobs.cases_to_advance == []


def test_reviewing_again_follows_the_latest_review(bench: AdminBench) -> None:
    _seed_review_turns(bench)
    with bench.client() as client:
        client.post(f"{ADMIN_PREFIX}/reviews/{GAP_TURN}", json=_wrong("D"))
        revised = client.post(
            f"{ADMIN_PREFIX}/reviews/{GAP_TURN}", json=_wrong("A", correction=COD_TRUTH)
        ).json()
        withdrawn = client.post(f"{ADMIN_PREFIX}/reviews/{GAP_TURN}", json=NOT_WRONG).json()
        turn = client.get(f"{ADMIN_PREFIX}/reviews/{GAP_TURN}").json()
        case = client.get(f"{ADMIN_PREFIX}/cases/{GAP_TURN}").json()

    assert (revised["applied"], revised["case_state"]) == ("revised", "confirmed")
    assert (withdrawn["applied"], withdrawn["case_state"]) == ("withdrawn", "returned")
    assert [review["failure_type"] for review in turn["reviews"]] == [None, "A", "D"]
    assert turn["case_state"] == "returned"
    assert case["revision"] == 2
    assert case["returned_reason"] == "the latest review says the answer is not wrong"


def test_case_the_loop_left_waiting_for_a_github_token_says_so(bench: AdminBench) -> None:
    _seed_review_turns(bench)
    store = ReviewCaseStore(bench.engine)
    with bench.client() as client:
        client.post(f"{ADMIN_PREFIX}/reviews/{GAP_TURN}", json=_wrong("D"))
        client.post(f"{ADMIN_PREFIX}/reviews/{MIXED_TURN}", json=_wrong("D"))
        blocked = store.get(GAP_TURN)
        assert blocked is not None
        store.mark_waiting_for_github(blocked)
        waits = {
            case["run_id"]: case["next_step"]
            for case in client.get(f"{ADMIN_PREFIX}/cases").json()["cases"]
        }

    assert waits == {
        str(GAP_TURN): NextStep.OWNER_SETS_GITHUB_TOKEN.value,
        str(MIXED_TURN): NextStep.LOOP_DRAFTS_FIX.value,
    }


def test_review_stands_when_its_job_cannot_be_queued(bench: AdminBench) -> None:
    class BrokenJobs(RecordingDetectionJobs):
        def advance_case(self, run_id: uuid.UUID) -> None:
            raise ConnectionError("the job queue is unreachable")

    _seed_review_turns(bench)
    bench.jobs = BrokenJobs()
    with bench.client() as client:
        response = client.post(f"{ADMIN_PREFIX}/reviews/{GAP_TURN}", json=_wrong("D"))

    assert response.status_code == 200
    assert ReviewCaseStore(bench.engine).get(GAP_TURN) is not None


def test_spot_check_offers_the_unflagged_turn_until_it_is_reviewed(bench: AdminBench) -> None:
    _seed_review_turns(bench)
    with bench.client() as client:
        offered = {
            client.get(f"{ADMIN_PREFIX}/reviews/spot-check").json()["run_id"] for _ in range(20)
        }
        turn = client.get(f"{ADMIN_PREFIX}/reviews/{CLEAN_TURN}").json()
        reviewed = client.post(f"{ADMIN_PREFIX}/reviews/{CLEAN_TURN}", json=NOT_WRONG).json()
        after = client.get(f"{ADMIN_PREFIX}/reviews/spot-check").json()
        queue = client.get(f"{ADMIN_PREFIX}/reviews").json()

    assert offered == {str(CLEAN_TURN), str(EARLIER_TURN)}
    assert (turn["flagged_at"], turn["waits_for_review"]) == (None, False)
    assert reviewed["review"]["spot_check"] is True
    assert reviewed["next_run_id"] == str(OLD_TURN)
    assert after == {"run_id": str(EARLIER_TURN)}
    assert queue["spot_check_available"] is True
    _matches_fixture("spot-check", after)
    _matches_fixture("review-turn-spot-check", turn)


def test_spot_checked_turn_found_wrong_opens_a_case_marked_as_a_spot_check(
    bench: AdminBench,
) -> None:
    _seed_review_turns(bench)
    with bench.client() as client:
        client.post(
            f"{ADMIN_PREFIX}/reviews/{CLEAN_TURN}",
            json=_wrong("B", correction="耳機類產品保固 18 個月。", expected_doc=WARRANTY_DOC),
        )
        case = client.get(f"{ADMIN_PREFIX}/cases/{CLEAN_TURN}").json()

    assert (case["failure_type"], case["spot_check"], case["flagged_at"]) == ("B", True, None)
    assert case["cited_doc_ids"] == [WARRANTY_DOC]


def test_knowledge_search_returns_the_closest_passages_with_their_documents(
    bench: AdminBench,
) -> None:
    _seed_review_turns(bench)
    bench.reranker = ScoresByContent({PAYMENT_PASSAGE: 0.31, SHIPPING_PASSAGE: 0.72})
    with bench.client() as client:
        response = client.post(
            f"{ADMIN_PREFIX}/knowledge-search",
            json={"query": f"{COD_TRUTH} 聯絡 0912-345-678"},
        )
        empty = client.post(f"{ADMIN_PREFIX}/knowledge-search", json={"query": "  "})

    assert response.status_code == 200
    body = response.json()
    assert [(passage["doc_id"], passage["score"]) for passage in body["passages"]] == [
        (SHIPPING_DOC, 0.72),
        (PAYMENT_DOC, 0.31),
    ]
    assert body["query"].endswith("聯絡 [電話已遮蔽]")
    assert "[email 已遮蔽]" in body["passages"][0]["content"]
    assert empty.status_code == 422
    _matches_fixture("knowledge-search", body)


def test_cases_say_where_their_review_came_from_and_who_made_it(bench: AdminBench) -> None:
    bench.seed()
    with bench.client() as client:
        cases = {
            case["run_id"]: case for case in client.get(f"{ADMIN_PREFIX}/cases").json()["cases"]
        }

    assert {
        (case["review_source"], case["reviewed_by"], case["simulated_review"], case["spot_check"])
        for case in cases.values()
    } == {
        ("langsmith", None, False, False),
        ("simulator", None, True, False),
        ("admin", REVIEWER, False, False),
        ("admin", REVIEWER, False, True),
    }
    assert cases[str(PROPOSED_ANSWER)]["review_source"] == "simulator"
