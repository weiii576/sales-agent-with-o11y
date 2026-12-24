import uuid
from dataclasses import dataclass, replace

from pydantic import BaseModel, ConfigDict

from sales_core.db.models import CaseState, FailureType

KNOWLEDGE_TYPES = frozenset({FailureType.KNOWLEDGE_GAP, FailureType.CONTENT_ERROR})


class DocumentEdit(BaseModel):
    model_config = ConfigDict(frozen=True)

    doc_id: str
    old_text: str
    new_text: str


class Verification(BaseModel):
    model_config = ConfigDict(frozen=True)

    question: str
    answer: str
    expected_doc_id: str
    retrieved_doc_ids: tuple[str, ...]
    retrieval_passed: bool
    correctness_passed: bool
    correctness_reason: str
    judge_model: str
    prompt_version: str
    index_version: int

    @property
    def passed(self) -> bool:
        return self.retrieval_passed and self.correctness_passed

    @property
    def failure(self) -> str:
        problems = []
        if not self.retrieval_passed:
            problems.append(
                f"{self.expected_doc_id} was not among the retrieved sources "
                f"{list(self.retrieved_doc_ids)}"
            )
        if not self.correctness_passed:
            problems.append(f"the answer does not match the correction: {self.correctness_reason}")
        return "; ".join(problems)


@dataclass(frozen=True)
class AnswerFix:
    qa_entry_id: uuid.UUID

    @property
    def indexed_doc_id(self) -> str:
        return f"qa/{self.qa_entry_id}"


@dataclass(frozen=True)
class DocumentFix:
    edit: DocumentEdit
    pull_request_url: str

    @property
    def indexed_doc_id(self) -> str:
        return self.edit.doc_id


type FixTarget = AnswerFix | DocumentFix


@dataclass(frozen=True)
class Confirmed:
    edit: DocumentEdit | None = None


@dataclass(frozen=True)
class Proposed:
    fix: FixTarget


@dataclass(frozen=True)
class Approved:
    fix: FixTarget


@dataclass(frozen=True)
class Indexed:
    fix: FixTarget


@dataclass(frozen=True)
class Verified:
    fix: FixTarget
    verification: Verification


@dataclass(frozen=True)
class Returned:
    reason: str
    verification: Verification | None = None


@dataclass(frozen=True)
class Ticketed:
    issue_url: str


type Progress = Confirmed | Proposed | Approved | Indexed | Verified | Returned | Ticketed

STATE_OF: dict[type[Progress], CaseState] = {
    Confirmed: CaseState.CONFIRMED,
    Proposed: CaseState.PROPOSED,
    Approved: CaseState.APPROVED,
    Indexed: CaseState.INDEXED,
    Verified: CaseState.VERIFIED,
    Returned: CaseState.RETURNED,
    Ticketed: CaseState.TICKETED,
}

TRANSITIONS: dict[CaseState, frozenset[CaseState]] = {
    CaseState.CONFIRMED: frozenset({CaseState.PROPOSED, CaseState.RETURNED, CaseState.TICKETED}),
    CaseState.PROPOSED: frozenset({CaseState.APPROVED, CaseState.RETURNED}),
    CaseState.APPROVED: frozenset({CaseState.INDEXED, CaseState.RETURNED}),
    CaseState.INDEXED: frozenset({CaseState.VERIFIED, CaseState.RETURNED}),
    CaseState.RETURNED: frozenset({CaseState.CONFIRMED}),
    CaseState.VERIFIED: frozenset(),
    CaseState.TICKETED: frozenset(),
}

FIX_KIND: dict[FailureType, type[FixTarget]] = {
    FailureType.KNOWLEDGE_GAP: AnswerFix,
    FailureType.CONTENT_ERROR: DocumentFix,
}


class IllegalTransitionError(ValueError):
    pass


@dataclass(frozen=True)
class ReviewCase:
    run_id: uuid.UUID
    revision: int
    failure_type: FailureType
    correction: str | None
    expected_doc: str | None
    trace_url: str | None
    cited_doc_ids: tuple[str, ...]
    question: str | None
    progress: Progress
    simulated_review: bool = False

    @property
    def state(self) -> CaseState:
        return STATE_OF[type(self.progress)]

    @property
    def is_waiting_or_done(self) -> bool:
        return not TRANSITIONS[self.state] or self.state is CaseState.RETURNED

    def moved_to(self, progress: Progress) -> "ReviewCase":
        target = STATE_OF[type(progress)]
        if target not in TRANSITIONS[self.state]:
            raise IllegalTransitionError(f"a {self.state} case cannot become {target}")
        if isinstance(progress, Ticketed) and self.failure_type in KNOWLEDGE_TYPES:
            raise IllegalTransitionError(
                f"a type {self.failure_type} case is fixed in the knowledge base, not ticketed"
            )
        if isinstance(progress, Proposed | Approved | Indexed | Verified):
            expected = FIX_KIND.get(self.failure_type)
            if expected is None or not isinstance(progress.fix, expected):
                raise IllegalTransitionError(
                    f"a type {self.failure_type} case cannot hold {type(progress.fix).__name__}"
                )
            held = getattr(self.progress, "fix", progress.fix)
            if held != progress.fix:
                raise IllegalTransitionError("a case keeps the fix it proposed")
        return replace(self, progress=progress)
