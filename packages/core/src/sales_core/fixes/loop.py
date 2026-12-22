import logging
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from typing import Any, Protocol

from sqlalchemy import Engine, select, text
from sqlalchemy.dialects.postgresql import insert

from sales_core.db.models import CaseState, Chunk, FailureType, QaEntry, QaStatus
from sales_core.feedback.turns import reviewed_turn
from sales_core.fixes.case import (
    KNOWLEDGE_TYPES,
    AnswerFix,
    Approved,
    Confirmed,
    DocumentEdit,
    DocumentFix,
    FixTarget,
    IllegalTransitionError,
    Indexed,
    Progress,
    Proposed,
    Returned,
    ReviewCase,
    Ticketed,
    Verified,
)
from sales_core.fixes.drafting import (
    Drafter,
    DraftRejectedError,
    EditRejectedError,
    NoEdit,
    Passage,
    apply_edit,
)
from sales_core.fixes.forge import Forge, ForgeError, PullRequestState
from sales_core.fixes.proposals import (
    case_marker,
    edit_proposal,
    fix_branch,
    regression_proposal,
    ticket_proposal,
)
from sales_core.fixes.regression import example_path, regression_example, render_example
from sales_core.fixes.reviews import (
    FixStatus,
    IncompleteReview,
    Review,
    ReviewSource,
    StatusSink,
)
from sales_core.fixes.store import ReviewCaseStore, StaleCaseError
from sales_core.fixes.verification import Verifier
from sales_core.index.chunks import chunk_markdown, plan_chunks, qa_drafts
from sales_core.retrieval.search import RetrievedChunk, Retriever

logger = logging.getLogger(__name__)

_SAFE_TO_PRINT = (
    ForgeError,
    DraftRejectedError,
    EditRejectedError,
    IllegalTransitionError,
    StaleCaseError,
)

LOOP_LOCK_KEY = 7_301_002
DRAFT_AUTHOR = "bridge"
CANDIDATE_DOCUMENTS = 3
DUPLICATES_KEPT = 5
EXCERPT_CHARACTERS = 200
_STATUS_OF: dict[CaseState, FixStatus] = {
    CaseState.PROPOSED: FixStatus.PROPOSED,
    CaseState.APPROVED: FixStatus.APPROVED,
    CaseState.INDEXED: FixStatus.INDEXED,
    CaseState.VERIFIED: FixStatus.VERIFIED,
    CaseState.RETURNED: FixStatus.RETURNED,
    CaseState.TICKETED: FixStatus.TICKETED,
}


@dataclass(frozen=True)
class GateResult:
    name: str
    passed: bool
    summary: str


class RegressionGates(Protocol):
    def run(self) -> list[GateResult]: ...


@dataclass(frozen=True)
class Move:
    run_id: uuid.UUID
    before: CaseState
    after: CaseState
    detail: str


@dataclass
class LoopReport:
    opened: list[uuid.UUID] = field(default_factory=list)
    reopened: list[uuid.UUID] = field(default_factory=list)
    incomplete: list[IncompleteReview] = field(default_factory=list)
    moves: list[Move] = field(default_factory=list)
    regression_pull_requests: list[str] = field(default_factory=list)
    gates: list[GateResult] = field(default_factory=list)
    waiting: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    skipped: str | None = None


def _is_document(doc_id: str) -> bool:
    return not doc_id.startswith("qa/")


class FixLoop:
    def __init__(
        self,
        *,
        engine: Engine,
        reviews: ReviewSource,
        status: StatusSink,
        forge: Forge,
        drafter: Drafter,
        retriever: Retriever,
        verifier: Verifier,
        gates: RegressionGates | None,
        embedding_model: str,
        tenant_id: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._store = ReviewCaseStore(engine)
        self._reviews = reviews
        self._status = status
        self._forge = forge
        self._drafter = drafter
        self._retriever = retriever
        self._verifier = verifier
        self._gates = gates
        self._embedding_model = embedding_model
        self._tenant_id = tenant_id
        self._clock = clock

    def run(self) -> LoopReport:
        report = LoopReport()
        with self._exclusive() as acquired:
            if not acquired:
                report.skipped = "another run of the loop holds the lock"
                return report
            self._attempt(
                report, "read reviews from LangSmith", partial(self._read_reviews, report)
            )
            checked: list[uuid.UUID] = []
            for run_id in self._store.run_ids():
                self._attempt(
                    report,
                    f"advance case {run_id}",
                    partial(self._advance, run_id, report, checked),
                )
            self._attempt(
                report,
                "publish regression examples",
                partial(self._publish_regression_examples, report),
            )
            if checked and self._gates is not None:
                self._attempt(
                    report, "run the regression gates", partial(self._gate, report, checked)
                )
        return report

    @contextmanager
    def _exclusive(self) -> Iterator[bool]:
        with self._engine.connect() as connection:
            connection = connection.execution_options(isolation_level="AUTOCOMMIT")
            acquired = connection.execute(
                text("select pg_try_advisory_lock(:key)"), {"key": LOOP_LOCK_KEY}
            ).scalar_one()
            try:
                yield bool(acquired)
            finally:
                if acquired:
                    connection.execute(
                        text("select pg_advisory_unlock(:key)"), {"key": LOOP_LOCK_KEY}
                    )

    @staticmethod
    def _attempt(report: LoopReport, action: str, step: Callable[[], None]) -> None:
        try:
            step()
        except Exception as error:
            logger.warning("could not %s: %s", action, type(error).__name__)
            detail = f": {error}" if isinstance(error, _SAFE_TO_PRINT) else ""
            report.errors.append(f"could not {action}: {type(error).__name__}{detail}")

    def _read_reviews(self, report: LoopReport) -> None:
        batch = self._reviews.reviews()
        report.incomplete.extend(batch.incomplete)
        for review in batch.reviews:
            self._attempt(
                report,
                f"record the review of {review.run_id}",
                partial(self._record, review, report),
            )

    def _record(self, review: Review, report: LoopReport) -> None:
        self._store.record_review(review)
        if review.finding is None:
            return
        existing = self._store.get(review.run_id)
        if existing is None:
            turn = reviewed_turn(self._engine, review.run_id)
            self._store.open(
                review.run_id,
                review.reviewed_at,
                review.finding,
                trace_url=self._reviews.trace_url(review.run_id),
                cited_doc_ids=turn.record.source_doc_ids if turn and turn.record else (),
            )
            report.opened.append(review.run_id)
        elif self._store.reopen_if_reviewed_again(
            review.run_id, review.reviewed_at, review.finding
        ):
            report.reopened.append(review.run_id)

    def _advance(self, run_id: uuid.UUID, report: LoopReport, checked: list[uuid.UUID]) -> None:
        case = self._store.get(run_id)
        assert case is not None, "a listed case exists"
        while not case.is_waiting_or_done:
            moved = self._step(case)
            if moved is None:
                report.waiting.append(f"{case.run_id}  {case.state.value}, {_waits_for(case)}")
                return
            progress, detail, at = moved
            after = case.moved_to(progress)
            self._status.report(case.run_id, case.revision, _STATUS_OF[after.state], detail)
            self._store.save(case, after, at=at)
            report.moves.append(Move(case.run_id, case.state, after.state, detail))
            if case.state is CaseState.INDEXED:
                checked.append(case.run_id)
            case = after

    def _step(self, case: ReviewCase) -> tuple[Progress, str, datetime | None] | None:
        match case.progress:
            case Confirmed():
                return self._propose(case)
            case Proposed(fix=fix):
                return self._approval(case, fix)
            case Approved(fix=fix):
                return self._indexing(fix)
            case Indexed(fix=fix):
                return self._verification(case, fix)
            case _:
                return None

    def _propose(self, case: ReviewCase) -> tuple[Progress, str, None]:
        turn = reviewed_turn(self._engine, case.run_id)
        if case.question is None and turn is not None:
            question = self._drafter.standalone_question(
                turn.message, turn.earlier_messages, case.correction
            )
            self._store.save_question(case, question)
            case = self._store.get(case.run_id) or case
        if case.failure_type not in KNOWLEDGE_TYPES:
            return self._ticket(case)
        if case.question is None:
            return _returned("the turn is not in the database, so its question is unknown")
        if case.correction is None:
            return _returned(
                f"a type {case.failure_type.value} case needs the reviewer's correction"
            )
        if case.failure_type is FailureType.KNOWLEDGE_GAP:
            return self._propose_answer(case, case.question, case.correction)
        return self._propose_edit(case, case.question, case.correction)

    def _ticket(self, case: ReviewCase) -> tuple[Progress, str, None]:
        proposal = ticket_proposal(case)
        issue = self._forge.issue_for(case_marker(case)) or self._forge.open_issue(
            proposal.title, proposal.body
        )
        return Ticketed(issue.url), issue.url, None

    def _propose_answer(
        self, case: ReviewCase, question: str, correction: str
    ) -> tuple[Progress, str, None]:
        similar = self._similar(question, correction)
        contradiction = self._drafter.contradiction(
            correction, [Passage(chunk.doc_id, chunk.content) for chunk in similar]
        )
        if contradiction is not None:
            return _returned(
                f"{contradiction.doc_id} contradicts the correction, so this is a content error "
                f"(type B), not a knowledge gap: {contradiction.reason}"
            )
        entry_id = uuid.uuid5(case.run_id, f"qa:{case.revision}")
        draft = self._drafter.answer_entry(question, correction)
        statement = insert(QaEntry).values(
            id=entry_id,
            tenant_id=None,
            question_variants=list(dict.fromkeys([draft.canonical_question, question])),
            answer=draft.answer,
            status=QaStatus.DRAFT,
            source_trace_id=case.run_id,
            created_by=DRAFT_AUTHOR,
            possible_duplicates=[
                {
                    "doc_id": chunk.doc_id,
                    "source_type": chunk.source_type.value,
                    "score": round(chunk.score, 3),
                    "excerpt": chunk.content[:EXCERPT_CHARACTERS],
                }
                for chunk in similar
            ],
        )
        with self._engine.begin() as connection:
            connection.execute(statement.on_conflict_do_nothing(index_elements=[QaEntry.id]))
        return Proposed(AnswerFix(entry_id)), f"draft answer {entry_id}", None

    def _similar(self, question: str, correction: str) -> list[RetrievedChunk]:
        best: dict[str, RetrievedChunk] = {}
        for query in (question, correction):
            for chunk in self._retriever.search(query, tenant_id=self._tenant_id).chunks:
                if chunk.chunk_id not in best or chunk.score > best[chunk.chunk_id].score:
                    best[chunk.chunk_id] = chunk
        return sorted(best.values(), key=lambda chunk: -chunk.score)[:DUPLICATES_KEPT]

    def _propose_edit(
        self, case: ReviewCase, question: str, correction: str
    ) -> tuple[Progress, str, None]:
        branch = fix_branch(case)
        assert isinstance(case.progress, Confirmed), "only a confirmed case proposes an edit"
        edit = case.progress.edit
        if edit is None:
            drafted = self._draft_edit(case, question, correction)
            if isinstance(drafted, str):
                return _returned(drafted)
            edit = drafted
            self._store.save_drafted_edit(case, edit)
        example = regression_example(case, edit)
        pull_request = self._forge.pull_request_for(branch)
        if pull_request is None:
            current = self._forge.read_file(edit.doc_id)
            if current is None:
                return _returned(f"{edit.doc_id} is no longer on the base branch")
            try:
                corrected = apply_edit(current, edit)
            except EditRejectedError as error:
                return _returned(
                    f"{edit.doc_id} changed on the base branch after the edit was drafted: {error}"
                )
            proposal = edit_proposal(case, edit, example)
            pull_request = self._forge.open_pull_request(
                branch,
                proposal.title,
                proposal.body,
                {edit.doc_id: corrected, example_path(example): render_example(example)},
            )
        return Proposed(DocumentFix(edit, pull_request.url)), pull_request.url, None

    def _draft_edit(self, case: ReviewCase, question: str, correction: str) -> DocumentEdit | str:
        candidates = [
            doc_id
            for doc_id in dict.fromkeys(
                [*([case.expected_doc] if case.expected_doc else []), *case.cited_doc_ids]
            )
            if _is_document(doc_id)
        ]
        if not candidates:
            found = self._retriever.search(question, tenant_id=self._tenant_id)
            candidates = [doc_id for doc_id in found.doc_ids if _is_document(doc_id)]
        documents = [
            Passage(doc_id, content)
            for doc_id in candidates[:CANDIDATE_DOCUMENTS]
            if (content := self._forge.read_file(doc_id)) is not None
        ]
        if not documents:
            return "no source document was found, set expected_doc in the review"
        drafted = self._drafter.document_edit(question, correction, documents)
        if isinstance(drafted, NoEdit):
            shown = ", ".join(document.doc_id for document in documents)
            return f"no sentence in {shown} disagrees with the correction: {drafted.reason}"
        return drafted

    def _approval(
        self, case: ReviewCase, fix: FixTarget
    ) -> tuple[Progress, str, datetime | None] | None:
        if isinstance(fix, AnswerFix):
            entry = self._answer(fix)
            if entry is None or entry.status is QaStatus.RETIRED:
                return _returned("the drafted answer was retired or deleted before approval")
            if entry.status is QaStatus.DRAFT:
                return None
            return Approved(fix), f"approved by {entry.approved_by}", entry.approved_at
        pull_request = self._forge.pull_request_for(fix_branch(case))
        if pull_request is None or pull_request.state is PullRequestState.OPEN:
            return None
        if pull_request.state is PullRequestState.CLOSED:
            return _returned(f"{pull_request.url} was closed without a merge")
        return Approved(fix), f"merged {pull_request.url}", pull_request.merged_at

    def _indexing(self, fix: FixTarget) -> tuple[Progress, str, None] | None:
        with self._engine.connect() as connection:
            chunks = connection.execute(
                select(Chunk.chunk_id, Chunk.content).where(Chunk.doc_id == fix.indexed_doc_id)
            ).all()
        if isinstance(fix, AnswerFix):
            entry = self._answer(fix)
            if entry is None or entry.status is not QaStatus.APPROVED:
                return _returned("the answer was retired after approval")
            planned = {
                chunk.chunk_id for chunk in plan_chunks(qa_drafts(entry), self._embedding_model)
            }
            if not planned <= {chunk.chunk_id for chunk in chunks}:
                return None
        else:
            merged = self._forge.read_file(fix.edit.doc_id)
            if merged is None:
                return _returned(f"{fix.edit.doc_id} is no longer on the base branch")
            planned = {
                chunk.chunk_id
                for chunk in plan_chunks(
                    chunk_markdown(fix.edit.doc_id, merged), self._embedding_model
                )
            }
            if not planned <= {chunk.chunk_id for chunk in chunks}:
                return None
        return Indexed(fix), f"the index holds {fix.indexed_doc_id}", None

    def _verification(self, case: ReviewCase, fix: FixTarget) -> tuple[Progress, str, None]:
        assert case.question is not None and case.correction is not None, (
            "a proposed fix always has a question and a correction"
        )
        verification = self._verifier.verify(case.question, case.correction, fix.indexed_doc_id)
        if verification.passed:
            return Verified(fix, verification), verification.correctness_reason, None
        reason = verification.failure
        if isinstance(fix, AnswerFix):
            reason += (
                f". Answer {fix.qa_entry_id} is still approved and served. "
                f"Retire it with make qa-retire ID={fix.qa_entry_id} if it is wrong"
            )
        return Returned(reason, verification), reason, None

    def _answer(self, fix: AnswerFix) -> QaEntry | None:
        with self._engine.connect() as connection:
            row = connection.execute(select(QaEntry).where(QaEntry.id == fix.qa_entry_id)).first()
        return None if row is None else QaEntry(**row._mapping)

    def _publish_regression_examples(self, report: LoopReport) -> None:
        self._store.assign_regression_branch(f"regression-examples/{self._clock():%Y%m%d-%H%M%S}")
        for branch, cases in self._store.unpublished_regression_batches().items():
            pull_request = self._forge.pull_request_for(branch)
            if pull_request is None:
                proposal = regression_proposal(cases)
                examples = [regression_example(case) for case in cases]
                pull_request = self._forge.open_pull_request(
                    branch,
                    proposal.title,
                    proposal.body,
                    {example_path(example): render_example(example) for example in examples},
                )
            self._store.save_regression_pull_request(branch, pull_request.url)
            report.regression_pull_requests.append(pull_request.url)

    def _gate(self, report: LoopReport, checked: list[uuid.UUID]) -> None:
        assert self._gates is not None
        report.gates = self._gates.run()
        gates: list[dict[str, Any]] = [
            {"name": gate.name, "passed": gate.passed, "summary": gate.summary}
            for gate in report.gates
        ]
        self._store.save_gates(checked, gates)


def _waits_for(case: ReviewCase) -> str:
    match case.progress:
        case Proposed(fix=AnswerFix(qa_entry_id=entry_id)):
            return f"waits for make qa-approve ID={entry_id} BY=<approver>"
        case Proposed(fix=DocumentFix(pull_request_url=url)):
            return f"waits for a person to merge {url}"
        case Approved(fix=fix):
            return f"waits for the index to hold {fix.indexed_doc_id}, run make reindex"
        case _:
            return "waits"


def _returned(reason: str) -> tuple[Progress, str, None]:
    return Returned(reason), reason, None
