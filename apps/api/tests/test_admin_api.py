import json
import os
import re
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.routing import APIRoute, iter_route_contexts
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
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
)
from sales_core.feedback.turns import TurnLog
from sales_core.fixes.answers import AnswerIndex
from sales_core.fixes.metrics import loop_metrics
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
TRACE_URL = (
    "https://aws.smith.langchain.com/o/00000000-0000-4000-8000-0000000000aa"
    "/projects/p/00000000-0000-4000-8000-0000000000bb/r/{run_id}?trace_id={run_id}"
)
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


@dataclass
class AdminBench:
    engine: Engine
    kb_dir: Path
    answer_engine: Engine | None = None

    @property
    def embedder(self) -> VectorsByText:
        return VectorsByText({}, default=direction(1.0))

    @asynccontextmanager
    async def services(self) -> AsyncIterator[Services]:
        settings = Settings(_env_file=None)
        retriever = Retriever(self.engine, self.embedder, ScoresByContent({}))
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
            jobs=RecordingDetectionJobs(),
            answers=AnswerIndex(
                self.answer_engine or self.engine, self.embedder, self.kb_dir, "test"
            ),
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
                connection.execute(
                    insert(ReviewCaseRow).values(
                        trace_url=TRACE_URL.format(run_id=case["run_id"]),
                        reviewed_at=case["confirmed_at"] - timedelta(minutes=5),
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
    return AdminBench(clean_database, tmp_path)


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


def test_empty_database_has_an_overview_cases_and_answers_with_nothing_in_them(
    bench: AdminBench,
) -> None:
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
