import hashlib
import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from langchain_core.messages import AIMessage
from langgraph.checkpoint.memory import InMemorySaver
from sales_core.agent.runner import Agent
from sales_core.agent.tools import AgentTools
from sales_core.db.models import (
    EMBEDDING_DIMENSIONS,
    CaseState,
    Chunk,
    FailureType,
    QaEntry,
    QaStatus,
    ReviewCaseRow,
    ReviewRequest,
    Turn,
)
from sales_core.feedback.turns import SourceRef, TurnRecord
from sales_core.fixes.answers import AnswerIndex, AnswerStateError, approve_answer, retire_answer
from sales_core.fixes.case import Returned, Verified
from sales_core.fixes.drafting import (
    ANSWER_PROMPT,
    CONTRADICTION_PROMPT,
    EDIT_PROMPT,
    QUESTION_PROMPT,
    Drafter,
)
from sales_core.fixes.loop import FixLoop, GateResult
from sales_core.fixes.metrics import loop_metrics
from sales_core.fixes.reviews import FixStatus, Review, ReviewBatch, WrongAnswer
from sales_core.fixes.store import ReviewCaseStore
from sales_core.fixes.verification import AgentVerifier
from sales_core.index.sync import sync_index
from sales_core.judging import correctness
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings
from sales_core.testing import (
    PASS,
    LocalForge,
    ScoresByContent,
    ScriptedChatModel,
    ScriptedJsonModel,
    ScriptedReviews,
    fail,
    tool_call_reply,
)
from sqlalchemy import Engine, insert, select, update
from sqlalchemy.exc import IntegrityError

WARRANTY_DOC = "kb/policies/warranty-earphones.md"
SHIPPING_DOC = "kb/policies/shipping.md"
WARRANTY_TEXT = (
    "# 耳機類產品保固\n\n## 保固期限\n\n耳機類產品保固 12 個月，自發票日起算。\n\n"
    "## 申請方式\n\n請準備發票。\n"
)
SHIPPING_TEXT = "# 配送說明\n\n## 運費\n\n單筆訂單滿新台幣 1,000 元免運費。\n"
CUSTOMER_WARRANTY = "我上個月買的耳機壞了啦，到底保固多久？我電話 0912-345-678"
CUSTOMER_COD = "欸我想貨到付款可以嗎"
WARRANTY_TRUTH = "耳機類產品保固 18 個月，自發票日起算。"
COD_TRUTH = "單筆訂單 10,000 元以下可選擇宅配貨到付款，需加收 30 元手續費。"
WARRANTY_QUESTION = "耳機類產品的保固期限是多久？"
COD_QUESTION = "是否提供貨到付款？"
NO_CONTRADICTION = '{"contradicts": false, "doc_id": null, "reason": "沒有段落提到貨到付款。"}'
WARRANTY_EDIT = json.dumps(
    {
        "doc_id": WARRANTY_DOC,
        "old_text": "耳機類產品保固 12 個月",
        "new_text": "耳機類產品保固 18 個月",
        "reason": "保固期限與正確答案不同。",
    },
    ensure_ascii=False,
)
COD_ANSWER = json.dumps(
    {"canonical_question": "可以貨到付款嗎？", "answer": f"貨到付款：{COD_TRUTH}"},
    ensure_ascii=False,
)
GATES = [GateResult("retrieval", True, "no regression"), GateResult("agent", True, "no regression")]


class HashEmbedder:
    model = "fake-embedding-model"

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vector = [0.0] * EMBEDDING_DIMENSIONS
            vector[int(hashlib.sha256(text.encode()).hexdigest(), 16) % EMBEDDING_DIMENSIONS] = 1.0
            vectors.append(vector)
        return vectors


class PassingGates:
    def __init__(self) -> None:
        self.runs = 0

    def run(self) -> list[GateResult]:
        self.runs += 1
        return GATES


def _question(text: str) -> str:
    return json.dumps({"question": text}, ensure_ascii=False)


@dataclass
class Bench:
    engine: Engine
    root: Path
    forge: LocalForge
    reviews: ScriptedReviews = field(default_factory=ScriptedReviews)
    embedder: HashEmbedder = field(default_factory=HashEmbedder)
    gates: PassingGates = field(default_factory=PassingGates)
    drafting: ScriptedJsonModel = field(
        default_factory=lambda: ScriptedJsonModel(
            {
                QUESTION_PROMPT: _question(WARRANTY_QUESTION),
                EDIT_PROMPT: WARRANTY_EDIT,
                CONTRADICTION_PROMPT: NO_CONTRADICTION,
                ANSWER_PROMPT: COD_ANSWER,
            }
        )
    )
    chat: ScriptedChatModel = field(default_factory=lambda: ScriptedChatModel(replies=[]))
    judge: ScriptedJsonModel = field(
        default_factory=lambda: ScriptedJsonModel({correctness.SYSTEM_PROMPT: PASS})
    )

    @property
    def store(self) -> ReviewCaseStore:
        return ReviewCaseStore(self.engine)

    @property
    def answer_index(self) -> AnswerIndex:
        return AnswerIndex(self.engine, self.embedder, self.root / "kb", "test")

    def reindex(self) -> None:
        sync_index(self.engine, self.embedder, self.root / "kb", source_version="test")

    def loop(self) -> FixLoop:
        retriever = Retriever(self.engine, self.embedder, ScoresByContent({}))
        agent = Agent.build(
            settings=Settings(_env_file=None, app_version="test"),
            engine=self.engine,
            model=self.chat,
            tools=AgentTools(self.engine, retriever),
            checkpointer=InMemorySaver(),
            tracing=None,
        )
        return FixLoop(
            engine=self.engine,
            reviews=self.reviews,
            status=self.reviews,
            forge=self.forge,
            drafter=Drafter(self.drafting),
            retriever=retriever,
            verifier=AgentVerifier(self.engine, agent, self.judge),
            gates=self.gates,
            embedding_model=self.embedder.model,
            tenant_id="aurora",
        )

    def review(
        self,
        failure_type: FailureType,
        correction: str | None,
        *,
        message: str = CUSTOMER_WARRANTY,
        cited: tuple[str, ...] = (WARRANTY_DOC,),
        expected_doc: str | None = None,
        with_turn: bool = True,
        reviewed_at: datetime | None = None,
        simulated: bool = False,
    ) -> uuid.UUID:
        run_id = uuid.uuid4()
        record = TurnRecord(
            answer="客服當時的回覆",
            abstained=False,
            cited=tuple(SourceRef(chunk_id=f"chunk-{doc_id}", doc_id=doc_id) for doc_id in cited),
            retrieved=(),
        )
        with self.engine.begin() as connection:
            if with_turn:
                connection.execute(
                    insert(Turn).values(
                        run_id=run_id,
                        thread_id=str(uuid.uuid4()),
                        message=message,
                        outcome=record.model_dump(mode="json"),
                    )
                )
            connection.execute(insert(ReviewRequest).values(run_id=run_id))
        self.add_review(run_id, failure_type, correction, expected_doc, reviewed_at, simulated)
        return run_id

    def add_review(
        self,
        run_id: uuid.UUID,
        failure_type: FailureType,
        correction: str | None,
        expected_doc: str | None = None,
        reviewed_at: datetime | None = None,
        simulated: bool = False,
    ) -> None:
        review = Review(
            run_id,
            reviewed_at or datetime.now(UTC),
            WrongAnswer(failure_type, correction, expected_doc),
            simulated,
        )
        kept = tuple(held for held in self.reviews.batch.reviews if held.run_id != run_id)
        self.reviews.batch = ReviewBatch((*kept, review), ())

    def state(self, run_id: uuid.UUID) -> CaseState:
        case = self.store.get(run_id)
        assert case is not None
        return case.state

    def answers(self) -> list[QaEntry]:
        with self.engine.connect() as connection:
            return [QaEntry(**row._mapping) for row in connection.execute(select(QaEntry))]

    def indexed_doc_ids(self) -> set[str]:
        with self.engine.connect() as connection:
            return set(connection.execute(select(Chunk.doc_id)).scalars())

    def script_verification_answer(self, answer: str, *, searches: bool = True) -> None:
        if searches:
            self.chat.replies.append(tool_call_reply("search_knowledge", query=WARRANTY_QUESTION))
        self.chat.replies.append(AIMessage(answer))


@pytest.fixture
def bench(clean_database: Engine, tmp_path: Path) -> Bench:
    for doc_id, text in ((WARRANTY_DOC, WARRANTY_TEXT), (SHIPPING_DOC, SHIPPING_TEXT)):
        path = tmp_path / doc_id
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    bench = Bench(clean_database, tmp_path, LocalForge(tmp_path))
    bench.reindex()
    return bench


def _fix_branch(run_id: uuid.UUID) -> str:
    return f"kb-fix/{run_id}-r1"


def test_content_error_opens_a_pull_request_that_changes_one_sentence(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)

    bench.loop().run()

    opened = bench.forge.pull_requests[_fix_branch(run_id)]
    example_path = f"evals/regression/R-{run_id}.yaml"
    assert set(opened.files) == {WARRANTY_DOC, example_path}
    assert opened.files[WARRANTY_DOC] == WARRANTY_TEXT.replace("12 個月", "18 個月")
    assert yaml.safe_load(opened.files[example_path]) == {
        "id": f"R-{run_id}",
        "question": WARRANTY_QUESTION,
        "expected_doc_ids": [WARRANTY_DOC],
        "answer": WARRANTY_TRUTH,
        "should_abstain": False,
        "failure_type": "B",
        "source_trace_id": str(run_id),
    }
    assert bench.state(run_id) is CaseState.PROPOSED
    assert bench.reviews.statuses(run_id) == [FixStatus.PROPOSED]


def test_pull_request_carries_the_trace_and_the_correction_but_no_customer_text(
    bench: Bench,
) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)

    bench.loop().run()

    opened = bench.forge.pull_requests[_fix_branch(run_id)]
    published = opened.title + opened.body + "".join(opened.files.values())
    assert f"https://langsmith.test/trace/{run_id}" in opened.body
    assert WARRANTY_TRUTH in opened.body
    assert WARRANTY_DOC in opened.body
    assert CUSTOMER_WARRANTY not in published
    assert "到底保固多久" not in published
    assert "0912" not in published
    assert "客服當時的回覆" not in published


def test_customer_phone_number_is_masked_before_the_message_reaches_the_model(
    bench: Bench,
) -> None:
    bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)

    bench.loop().run()

    prompt = bench.drafting.user_prompts[QUESTION_PROMPT][0]
    assert "0912-345-678" not in prompt
    assert "[電話已遮蔽]" in prompt


def test_only_the_question_rewrite_ever_sees_the_customer_message(bench: Bench) -> None:
    bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())

    bench.loop().run()

    for system_prompt, prompts in bench.drafting.user_prompts.items():
        if system_prompt == QUESTION_PROMPT:
            continue
        for prompt in prompts:
            assert "到底保固多久" not in prompt
            assert CUSTOMER_COD not in prompt


def test_content_error_is_verified_only_after_merge_and_reindex(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.script_verification_answer("耳機類產品保固 18 個月 [K1]。")
    bench.loop().run()

    bench.loop().run()
    assert bench.state(run_id) is CaseState.PROPOSED

    bench.forge.merge(_fix_branch(run_id))
    bench.loop().run()
    assert bench.state(run_id) is CaseState.APPROVED

    bench.reindex()
    report = bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None and isinstance(case.progress, Verified)
    assert case.progress.verification.retrieval_passed
    assert case.progress.verification.answer == "耳機類產品保固 18 個月 [K1]。"
    assert case.progress.verification.judge_model == "scripted-json-model"
    assert case.progress.verification.prompt_version == correctness.correctness_prompt_version()
    assert bench.reviews.statuses(run_id) == [
        FixStatus.PROPOSED,
        FixStatus.APPROVED,
        FixStatus.INDEXED,
        FixStatus.VERIFIED,
    ]
    assert report.gates == GATES
    with bench.engine.connect() as connection:
        stored = connection.execute(
            select(ReviewCaseRow.gates).where(ReviewCaseRow.run_id == run_id)
        ).scalar_one()
    assert [gate["name"] for gate in stored] == ["retrieval", "agent"]


def test_wrong_answer_after_the_fix_returns_the_case_with_the_judge_reason(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.judge = ScriptedJsonModel(
        {correctness.SYSTEM_PROMPT: fail("回覆說 12 個月，正確答案是 18 個月。")}
    )
    bench.script_verification_answer("耳機類產品保固 12 個月 [K1]。")
    bench.loop().run()
    bench.forge.merge(_fix_branch(run_id))
    bench.reindex()

    bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None and isinstance(case.progress, Returned)
    assert "回覆說 12 個月，正確答案是 18 個月。" in case.progress.reason
    assert case.progress.verification is not None
    assert case.progress.verification.retrieval_passed
    assert bench.reviews.statuses(run_id)[-1] is FixStatus.RETURNED


def test_fix_that_retrieval_does_not_surface_returns_the_case(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.script_verification_answer("耳機類產品保固 18 個月。", searches=False)
    bench.loop().run()
    bench.forge.merge(_fix_branch(run_id))
    bench.reindex()

    bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None and isinstance(case.progress, Returned)
    assert f"{WARRANTY_DOC} was not among the retrieved sources" in case.progress.reason
    assert case.progress.verification is not None
    assert case.progress.verification.correctness_passed


def test_pull_request_closed_without_a_merge_returns_the_case(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.loop().run()
    bench.forge.close(_fix_branch(run_id))

    bench.loop().run()

    assert bench.state(run_id) is CaseState.RETURNED


def test_knowledge_gap_becomes_a_draft_answer_with_its_possible_duplicates(bench: Bench) -> None:
    bench.drafting = ScriptedJsonModel(
        {
            QUESTION_PROMPT: _question(COD_QUESTION),
            CONTRADICTION_PROMPT: NO_CONTRADICTION,
            ANSWER_PROMPT: COD_ANSWER,
        }
    )
    run_id = bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())

    bench.loop().run()

    (entry,) = bench.answers()
    assert entry.status is QaStatus.DRAFT
    assert entry.question_variants == ["可以貨到付款嗎？", COD_QUESTION]
    assert entry.answer == f"貨到付款：{COD_TRUTH}"
    assert entry.source_trace_id == run_id
    assert entry.created_by == "bridge"
    assert {found["doc_id"] for found in entry.possible_duplicates} == {WARRANTY_DOC, SHIPPING_DOC}
    assert bench.state(run_id) is CaseState.PROPOSED
    assert not any(doc_id.startswith("qa/") for doc_id in bench.indexed_doc_ids())


def test_gap_that_an_existing_document_contradicts_is_returned_as_a_content_error(
    bench: Bench,
) -> None:
    bench.drafting = ScriptedJsonModel(
        {
            QUESTION_PROMPT: _question("訂單滿多少金額可以免運費？"),
            CONTRADICTION_PROMPT: json.dumps(
                {"contradicts": True, "doc_id": SHIPPING_DOC, "reason": "文件寫滿 1,000 元免運。"},
                ensure_ascii=False,
            ),
        }
    )
    run_id = bench.review(
        FailureType.KNOWLEDGE_GAP,
        "單筆訂單滿新台幣 1,500 元免運費。",
        message="免運門檻？",
        cited=(),
    )

    bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None and isinstance(case.progress, Returned)
    assert SHIPPING_DOC in case.progress.reason
    assert "type B" in case.progress.reason
    assert bench.answers() == []
    assert bench.reviews.statuses(run_id) == [FixStatus.RETURNED]


def test_approved_answer_is_indexed_then_verified(bench: Bench) -> None:
    bench.drafting = ScriptedJsonModel(
        {
            QUESTION_PROMPT: _question(COD_QUESTION),
            CONTRADICTION_PROMPT: NO_CONTRADICTION,
            ANSWER_PROMPT: COD_ANSWER,
        }
    )
    run_id = bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    bench.script_verification_answer("可以，10,000 元以下可貨到付款，加收 30 元 [K1]。")
    bench.loop().run()
    (entry,) = bench.answers()

    approve_answer(bench.answer_index, entry.id, "weiii576")
    bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None and isinstance(case.progress, Verified)
    assert case.progress.verification.expected_doc_id == f"qa/{entry.id}"
    assert f"qa/{entry.id}" in case.progress.verification.retrieved_doc_ids
    assert bench.reviews.statuses(run_id) == [
        FixStatus.PROPOSED,
        FixStatus.APPROVED,
        FixStatus.INDEXED,
        FixStatus.VERIFIED,
    ]


def test_approval_needs_an_approver_and_indexes_only_that_answer(bench: Bench) -> None:
    bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    bench.loop().run()
    (entry,) = bench.answers()

    with pytest.raises(AnswerStateError, match="approved_by is required"):
        approve_answer(bench.answer_index, entry.id, "  ")
    assert f"qa/{entry.id}" not in bench.indexed_doc_ids()

    result = approve_answer(bench.answer_index, entry.id, "weiii576")

    (approved,) = bench.answers()
    assert (approved.status, approved.approved_by) == (QaStatus.APPROVED, "weiii576")
    assert approved.approved_at is not None
    assert result.added == len(set(approved.question_variants))
    assert result.removed == 0
    assert f"qa/{entry.id}" in bench.indexed_doc_ids()
    with pytest.raises(AnswerStateError, match="is approved"):
        approve_answer(bench.answer_index, entry.id, "weiii576")


def test_retiring_an_answer_removes_its_chunks_and_leaves_documents_alone(bench: Bench) -> None:
    bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    bench.loop().run()
    (entry,) = bench.answers()
    approve_answer(bench.answer_index, entry.id, "weiii576")

    result = retire_answer(bench.answer_index, entry.id)

    assert result.removed == len(set(entry.question_variants))
    assert bench.indexed_doc_ids() == {WARRANTY_DOC, SHIPPING_DOC}
    assert bench.answers()[0].status is QaStatus.RETIRED


def test_draft_retired_before_approval_returns_the_case(bench: Bench) -> None:
    run_id = bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    bench.loop().run()
    retire_answer(bench.answer_index, bench.answers()[0].id)

    bench.loop().run()

    assert bench.state(run_id) is CaseState.RETURNED


@pytest.mark.parametrize(
    ("failure_type", "name"),
    [
        (FailureType.RETRIEVAL_MISS, "retrieval miss"),
        (FailureType.GENERATION_ERROR, "generation error"),
        (FailureType.OUT_OF_SCOPE, "out of scope"),
    ],
)
def test_engineering_case_becomes_one_issue_and_never_touches_the_knowledge_base(
    bench: Bench, failure_type: FailureType, name: str
) -> None:
    run_id = bench.review(failure_type, WARRANTY_TRUTH, expected_doc=WARRANTY_DOC)

    bench.loop().run()
    bench.loop().run()

    (issue,) = bench.forge.issues
    assert name in issue.title
    assert f"https://langsmith.test/trace/{run_id}" in issue.body
    assert WARRANTY_TRUTH in issue.body
    assert WARRANTY_DOC in issue.body
    assert CUSTOMER_WARRANTY not in issue.title + issue.body
    assert "0912" not in issue.body
    assert bench.state(run_id) is CaseState.TICKETED
    assert bench.reviews.statuses(run_id) == [FixStatus.TICKETED]
    assert bench.answers() == []
    assert not any(branch.startswith("kb-fix/") for branch in bench.forge.pull_requests)


def test_cases_without_a_document_edit_share_one_regression_pull_request(bench: Bench) -> None:
    gap = bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    refusal = bench.review(FailureType.OUT_OF_SCOPE, None, message="幫我寫作業")
    edit = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)

    report = bench.loop().run()
    bench.loop().run()

    (branch,) = [b for b in bench.forge.pull_requests if b.startswith("regression-examples/")]
    opened = bench.forge.pull_requests[branch]
    assert set(opened.files) == {
        f"evals/regression/R-{gap}.yaml",
        f"evals/regression/R-{refusal}.yaml",
    }
    assert yaml.safe_load(opened.files[f"evals/regression/R-{refusal}.yaml"])["should_abstain"]
    assert report.regression_pull_requests == [opened.url]
    assert "幫我寫作業" not in opened.body + "".join(opened.files.values())
    assert f"evals/regression/R-{edit}.yaml" in bench.forge.pull_requests[_fix_branch(edit)].files


def test_second_run_creates_nothing_new(bench: Bench) -> None:
    bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    bench.review(FailureType.GENERATION_ERROR, WARRANTY_TRUTH)
    bench.loop().run()
    pull_requests = dict(bench.forge.pull_requests)
    issues = list(bench.forge.issues)
    reported = list(bench.reviews.reported)
    answers = [entry.id for entry in bench.answers()]
    model_calls = {key: len(value) for key, value in bench.drafting.user_prompts.items()}

    report = bench.loop().run()

    assert report.opened == [] and report.moves == [] and report.errors == []
    assert bench.forge.pull_requests == pull_requests
    assert bench.forge.issues == issues
    assert bench.reviews.reported == reported
    assert [entry.id for entry in bench.answers()] == answers
    assert {key: len(value) for key, value in bench.drafting.user_prompts.items()} == model_calls
    assert len(bench.store.cases()) == 3


def test_crash_after_the_pull_request_opened_recovers_to_one_pull_request(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.reviews.report_failures = 1

    crashed = bench.loop().run()

    assert len(bench.forge.pull_requests) == 1
    assert bench.state(run_id) is CaseState.CONFIRMED
    assert any("ConnectionError" in error for error in crashed.errors)

    bench.loop().run()

    assert list(bench.forge.pull_requests) == [_fix_branch(run_id)]
    assert bench.state(run_id) is CaseState.PROPOSED
    assert bench.drafting.calls(EDIT_PROMPT) == 1
    assert bench.reviews.statuses(run_id) == [FixStatus.PROPOSED]


def test_document_that_changed_after_the_edit_was_drafted_returns_the_case(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.forge.unreachable = True
    bench.loop().run()
    bench.forge.unreachable = False
    drafted = bench.drafting.calls(EDIT_PROMPT)
    with bench.engine.begin() as connection:
        connection.execute(
            update(ReviewCaseRow)
            .where(ReviewCaseRow.run_id == run_id)
            .values(
                document_edit={
                    "doc_id": WARRANTY_DOC,
                    "old_text": "耳機類產品保固 9 個月",
                    "new_text": "耳機類產品保固 18 個月",
                }
            )
        )

    bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None and isinstance(case.progress, Returned)
    assert "changed on the base branch" in case.progress.reason
    assert bench.drafting.calls(EDIT_PROMPT) == drafted
    assert bench.forge.pull_requests == {}


def test_crash_after_the_issue_opened_recovers_to_one_issue(bench: Bench) -> None:
    run_id = bench.review(FailureType.GENERATION_ERROR, WARRANTY_TRUTH)
    bench.reviews.report_failures = 1

    bench.loop().run()
    bench.loop().run()

    assert len(bench.forge.issues) == 1
    assert bench.state(run_id) is CaseState.TICKETED


def test_crash_after_the_draft_was_saved_recovers_to_one_draft(bench: Bench) -> None:
    run_id = bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    bench.reviews.report_failures = 1

    bench.loop().run()
    bench.loop().run()

    assert len(bench.answers()) == 1
    assert bench.state(run_id) is CaseState.PROPOSED


def test_forge_outage_leaves_cases_in_place_and_the_next_run_continues(bench: Bench) -> None:
    edit = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    gap = bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    bench.forge.unreachable = True

    report = bench.loop().run()

    assert bench.state(edit) is CaseState.CONFIRMED
    assert bench.state(gap) is CaseState.PROPOSED
    assert any("ConnectionError" in error for error in report.errors)
    assert not any("unreachable" in error for error in report.errors)

    bench.forge.unreachable = False
    bench.loop().run()

    assert bench.state(edit) is CaseState.PROPOSED
    assert len(bench.forge.pull_requests) == 2
    assert len(bench.answers()) == 1


def test_langsmith_outage_is_reported_and_existing_cases_still_advance(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.loop().run()
    bench.forge.merge(_fix_branch(run_id))
    bench.reviews.unreachable = True

    report = bench.loop().run()

    assert any("read reviews from LangSmith" in error for error in report.errors)
    assert bench.state(run_id) is CaseState.APPROVED


def test_review_without_a_stored_turn_is_returned_for_a_knowledge_fix(bench: Bench) -> None:
    run_id = bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, with_turn=False)

    bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None and isinstance(case.progress, Returned)
    assert "not in the database" in case.progress.reason


def test_knowledge_fix_without_a_correction_is_returned(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, None)

    bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None and isinstance(case.progress, Returned)
    assert "needs the reviewer's correction" in case.progress.reason


def test_returned_case_reopens_when_the_reviewer_reviews_it_again(bench: Bench) -> None:
    earlier = datetime.now(UTC) - timedelta(hours=1)
    run_id = bench.review(FailureType.CONTENT_ERROR, None, reviewed_at=earlier)
    bench.loop().run()
    assert bench.state(run_id) is CaseState.RETURNED

    bench.loop().run()
    assert bench.state(run_id) is CaseState.RETURNED

    bench.add_review(run_id, FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    report = bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None
    assert (case.state, case.revision) == (CaseState.PROPOSED, 2)
    assert report.reopened == [run_id]
    assert list(bench.forge.pull_requests) == [f"kb-fix/{run_id}-r2"]


def test_case_from_a_simulated_review_says_so_in_the_database_and_on_github(
    bench: Bench,
) -> None:
    simulated = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH, simulated=True)
    by_a_person = bench.review(FailureType.GENERATION_ERROR, WARRANTY_TRUTH)

    bench.loop().run()

    marked = {case.run_id: case.simulated_review for case in bench.store.cases()}
    assert marked == {simulated: True, by_a_person: False}
    pull_request = bench.forge.pull_requests[_fix_branch(simulated)]
    assert "simulated review" in pull_request.body
    assert "no person reviewed" in pull_request.body
    assert CUSTOMER_WARRANTY not in pull_request.body
    (issue,) = bench.forge.issues
    assert "A reviewer confirmed" in issue.body
    assert "simulated" not in issue.body
    (regression,) = [
        opened
        for branch, opened in bench.forge.pull_requests.items()
        if branch.startswith("regression-examples/")
    ]
    assert f"| `R-{by_a_person}` | D | person |" in regression.body


def test_simulated_case_a_person_reviews_again_loses_the_simulated_mark(bench: Bench) -> None:
    earlier = datetime.now(UTC) - timedelta(hours=1)
    run_id = bench.review(FailureType.CONTENT_ERROR, None, reviewed_at=earlier, simulated=True)
    bench.loop().run()
    returned = bench.store.get(run_id)
    assert returned is not None and returned.simulated_review is True
    assert returned.state is CaseState.RETURNED

    bench.add_review(run_id, FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.loop().run()

    reopened = bench.store.get(run_id)
    assert reopened is not None
    assert (reopened.state, reopened.simulated_review) == (CaseState.PROPOSED, False)


def test_review_that_found_nothing_wrong_clears_the_backlog_without_a_case(bench: Bench) -> None:
    run_id = uuid.uuid4()
    with bench.engine.begin() as connection:
        connection.execute(insert(ReviewRequest).values(run_id=run_id))
        connection.execute(insert(ReviewRequest).values(run_id=uuid.uuid4()))
    bench.reviews.batch = ReviewBatch((Review(run_id, datetime.now(UTC), None),), ())

    bench.loop().run()

    assert bench.store.cases() == []
    assert loop_metrics(bench.engine).review_backlog == 1


def test_metrics_count_types_lead_time_and_recurrence(bench: Bench) -> None:
    fixed = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.review(FailureType.GENERATION_ERROR, WARRANTY_TRUTH, cited=(SHIPPING_DOC,))
    bench.script_verification_answer("耳機類產品保固 18 個月 [K1]。")
    bench.loop().run()
    bench.forge.merge(_fix_branch(fixed))
    bench.reindex()
    bench.loop().run()
    with bench.engine.begin() as connection:
        connection.execute(
            update(ReviewCaseRow)
            .where(ReviewCaseRow.run_id == fixed)
            .values(
                flagged_at=datetime(2026, 12, 1, tzinfo=UTC),
                verified_at=datetime(2026, 12, 3, 12, tzinfo=UTC),
            )
        )

    before = loop_metrics(bench.engine)
    bench.review(FailureType.GENERATION_ERROR, WARRANTY_TRUTH, cited=(WARRANTY_DOC,))
    bench.loop().run()
    after = loop_metrics(bench.engine)

    assert before.failure_types[FailureType.CONTENT_ERROR] == 1
    assert before.failure_types[FailureType.GENERATION_ERROR] == 1
    assert before.states[CaseState.VERIFIED] == 1
    assert before.median_lead_time_days == 2.5
    assert (before.verified, before.recurred, before.recurrence_rate) == (1, 0, 0.0)
    assert after.failure_types[FailureType.GENERATION_ERROR] == 2
    assert (after.recurred, after.recurrence_rate) == (1, 1.0)
    assert after.review_backlog == 0


def test_database_refuses_a_ticket_case_that_holds_an_answer(bench: Bench) -> None:
    run_id = bench.review(FailureType.GENERATION_ERROR, WARRANTY_TRUTH)
    bench.loop().run()

    with (
        pytest.raises(IntegrityError, match="ck_review_cases_answer_only_for_gap"),
        bench.engine.begin() as connection,
    ):
        connection.execute(
            update(ReviewCaseRow)
            .where(ReviewCaseRow.run_id == run_id)
            .values(qa_entry_id=uuid.uuid4())
        )


def test_database_refuses_a_proposed_case_without_a_fix_target(bench: Bench) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, None)
    bench.loop().run()

    with (
        pytest.raises(IntegrityError, match="ck_review_cases_fix_in_progress_has_target"),
        bench.engine.begin() as connection,
    ):
        connection.execute(
            update(ReviewCaseRow)
            .where(ReviewCaseRow.run_id == run_id)
            .values(state=CaseState.PROPOSED)
        )


def test_two_loops_at_once_do_not_both_run(bench: Bench) -> None:
    bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    first = bench.loop()

    with first._exclusive() as acquired:
        assert acquired
        report = bench.loop().run()

    assert report.skipped == "another run of the loop holds the lock"
    assert bench.store.cases() == []


def test_fix_whose_wording_the_reviewer_changed_before_the_merge_is_still_indexed(
    bench: Bench,
) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.script_verification_answer("耳機類產品保固 18 個月 [K1]。")
    bench.loop().run()
    opened = bench.forge.pull_requests[_fix_branch(run_id)]
    opened.files[WARRANTY_DOC] = WARRANTY_TEXT.replace("保固 12 個月", "享有 18 個月保固")
    bench.forge.merge(_fix_branch(run_id))

    waiting = bench.loop().run()
    assert bench.state(run_id) is CaseState.APPROVED
    assert any("run make reindex" in line for line in waiting.waiting)

    bench.reindex()
    bench.loop().run()

    assert bench.state(run_id) is CaseState.VERIFIED


def test_waiting_cases_say_what_they_wait_for(bench: Bench) -> None:
    edit = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    bench.loop().run()

    report = bench.loop().run()

    (entry,) = bench.answers()
    assert report.waiting == [
        f"{edit}  proposed, waits for a person to merge "
        f"https://forge.test/pull/{_fix_branch(edit)}",
        f"{report.waiting[1].split()[0]}  proposed, "
        f"waits for make qa-approve ID={entry.id} BY=<approver>",
    ]


def test_closed_pull_request_is_not_proposed_again_from_a_review_older_than_the_close(
    bench: Bench,
) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.loop().run()
    bench.add_review(run_id, FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.forge.close(_fix_branch(run_id))

    bench.loop().run()
    bench.loop().run()

    assert bench.state(run_id) is CaseState.RETURNED
    assert list(bench.forge.pull_requests) == [_fix_branch(run_id)]


def test_case_reviewed_again_as_another_type_publishes_its_regression_example_again(
    bench: Bench,
) -> None:
    run_id = bench.review(FailureType.CONTENT_ERROR, WARRANTY_TRUTH)
    bench.loop().run()
    bench.forge.close(_fix_branch(run_id))
    bench.loop().run()

    bench.add_review(
        run_id, FailureType.GENERATION_ERROR, WARRANTY_TRUTH, None, datetime.now(UTC) + timedelta(1)
    )
    report = bench.loop().run()

    assert report.errors == []
    assert bench.state(run_id) is CaseState.TICKETED
    (branch,) = [b for b in bench.forge.pull_requests if b.startswith("regression-examples/")]
    assert list(bench.forge.pull_requests[branch].files) == [f"evals/regression/R-{run_id}.yaml"]


def test_failed_verification_of_an_answer_says_the_answer_is_still_served(bench: Bench) -> None:
    run_id = bench.review(FailureType.KNOWLEDGE_GAP, COD_TRUTH, message=CUSTOMER_COD, cited=())
    bench.judge = ScriptedJsonModel({correctness.SYSTEM_PROMPT: fail("金額上限不同。")})
    bench.script_verification_answer("可以貨到付款 [K1]。")
    bench.loop().run()
    (entry,) = bench.answers()
    approve_answer(bench.answer_index, entry.id, "weiii576")

    bench.loop().run()

    case = bench.store.get(run_id)
    assert case is not None and isinstance(case.progress, Returned)
    assert f"make qa-retire ID={entry.id}" in case.progress.reason
