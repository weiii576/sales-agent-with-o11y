import enum
import uuid
from dataclasses import dataclass

import httpx
from pydantic import BaseModel, ConfigDict
from sales_core.agent.text import mask_contact_details
from sales_core.db.models import FailureType

from sales_sim.api import Answered, ApiError, ChatApi, ChatOutcome, Clock, Failed
from sales_sim.customer import CustomerVoice, TruthCheck
from sales_sim.plan import ConversationPlan, RunPlan
from sales_sim.reactions import (
    Escalate,
    Reaction,
    Rephrase,
    ThumbsDown,
    ThumbsUp,
    Verdict,
    react,
)
from sales_sim.scenarios import (
    KnownTruth,
    LeadCapture,
    PlantedContentError,
    PlantedGap,
    Scenario,
    ScenarioKind,
)
from sales_sim.sse import ChatProtocolError


class Purpose(enum.StrEnum):
    QUESTION = "question"
    REPHRASE = "rephrase"
    FOLLOW_UP = "follow_up"
    CONTACT = "contact"


class ReactionKind(enum.StrEnum):
    THUMBS_DOWN = "thumbs_down"
    THUMBS_UP = "thumbs_up"
    ESCALATE = "escalate"
    REPHRASE = "rephrase"


class SentReaction(BaseModel):
    model_config = ConfigDict(frozen=True)

    kind: ReactionKind
    delivered: bool
    comment: str | None = None


class TurnResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    purpose: Purpose
    message: str
    run_id: uuid.UUID | None
    answer: str | None
    abstained: bool | None
    cited_doc_ids: tuple[str, ...]
    tools: tuple[str, ...]
    verdict: Verdict
    verdict_reason: str | None
    reactions: tuple[SentReaction, ...]
    failure: str | None

    @property
    def flagged_by_what_the_customer_saw(self) -> bool:
        return bool(self.abstained) or any(
            reaction.delivered
            and reaction.kind in (ReactionKind.THUMBS_DOWN, ReactionKind.ESCALATE)
            for reaction in self.reactions
        )


class ConversationResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    scenario_id: str
    kind: ScenarioKind
    expected_failure_type: FailureType | None
    client_id: str
    thread_id: uuid.UUID | None
    turns: tuple[TurnResult, ...]

    @property
    def expected_failure_showed_up(self) -> bool:
        wanted = {
            FailureType.CONTENT_ERROR: Verdict.DIFFERS_FROM_TRUTH,
            FailureType.KNOWLEDGE_GAP: Verdict.ABSTAINED,
        }
        return self.expected_failure_type in wanted and any(
            turn.verdict is wanted[self.expected_failure_type]
            for turn in self.turns
            if turn.purpose in (Purpose.QUESTION, Purpose.REPHRASE)
        )


@dataclass(frozen=True)
class RunResult:
    conversations: tuple[ConversationResult, ...]
    stopped_early: str | None


class _TimeLimitPassedError(Exception):
    pass


@dataclass
class Simulator:
    api: ChatApi
    voice: CustomerVoice
    truth: TruthCheck | None
    clock: Clock

    def run(self, plan: RunPlan) -> RunResult:
        deadline = self.clock() + plan.limits.time_limit_seconds
        finished: list[ConversationResult] = []
        for conversation in plan.conversations:
            talk = _Conversation(self, conversation, deadline)
            try:
                talk.hold()
            except _TimeLimitPassedError:
                stopped = f"the time limit of {plan.limits.time_limit_seconds:g} seconds passed"
            except (ApiError, ChatProtocolError, httpx.HTTPError) as error:
                stopped = f"{type(error).__name__}: {error}"
            else:
                finished.append(talk.result())
                continue
            if talk.started:
                finished.append(talk.result())
            return RunResult(tuple(finished), stopped)
        return RunResult(tuple(finished), None)


class _Conversation:
    def __init__(self, simulator: Simulator, plan: ConversationPlan, deadline: float) -> None:
        self._simulator = simulator
        self._plan = plan
        self._deadline = deadline
        self._thread_id: uuid.UUID | None = None
        self._turns: list[TurnResult] = []

    @property
    def started(self) -> bool:
        return bool(self._turns)

    def result(self) -> ConversationResult:
        scenario = self._plan.scenario
        return ConversationResult(
            scenario_id=scenario.id,
            kind=scenario.kind,
            expected_failure_type=scenario.expected_failure_type,
            client_id=self._plan.client_id,
            thread_id=self._thread_id,
            turns=tuple(self._turns),
        )

    def hold(self) -> None:
        scenario = self._plan.scenario
        voice = self._simulator.voice
        said = voice.opening(scenario.brief)
        first, reactions = self._ask(Purpose.QUESTION, said, asked_before=False)
        if isinstance(first, Failed):
            return
        if any(isinstance(reaction, Rephrase) for reaction in reactions):
            said = voice.rephrase(scenario.brief, said)
            again, _ = self._ask(Purpose.REPHRASE, said, asked_before=True)
            if isinstance(again, Failed):
                return
        if isinstance(scenario.expectation, LeadCapture):
            self._ask(Purpose.CONTACT, scenario.expectation.contact_message, asked_before=False)
        if self._plan.asks_follow_up and scenario.follow_up is not None:
            self._ask(
                Purpose.FOLLOW_UP, voice.follow_up(scenario.follow_up, said), asked_before=False
            )

    def _ask(
        self, purpose: Purpose, message: str, *, asked_before: bool
    ) -> tuple[ChatOutcome, tuple[Reaction, ...]]:
        if self._simulator.clock() >= self._deadline:
            raise _TimeLimitPassedError
        outcome = self._simulator.api.chat(message, self._plan.client_id, self._thread_id)
        if outcome.thread_id is not None:
            self._thread_id = outcome.thread_id
        probes = purpose in (Purpose.QUESTION, Purpose.REPHRASE)
        verdict, reason = (
            self._judge(self._plan.scenario, outcome) if probes else _unjudged(outcome)
        )
        reactions = (
            react(
                self._plan.scenario.expectation, verdict, self._plan.dice, asked_before=asked_before
            )
            if probes
            else ()
        )
        sent = tuple(self._send(outcome, reaction) for reaction in reactions)
        self._turns.append(_turn_result(purpose, message, outcome, verdict, reason, sent))
        return outcome, reactions

    def _judge(self, scenario: Scenario, outcome: ChatOutcome) -> tuple[Verdict, str | None]:
        if isinstance(outcome, Failed):
            return Verdict.FAILED, None
        if outcome.abstained:
            return Verdict.ABSTAINED, None
        expectation = scenario.expectation
        if not isinstance(expectation, PlantedContentError | PlantedGap):
            return Verdict.ANSWERED, None
        return self._compared(scenario, expectation, outcome)

    def _compared(
        self, scenario: Scenario, expectation: KnownTruth, outcome: Answered
    ) -> tuple[Verdict, str | None]:
        truth = self._simulator.truth
        if truth is None:
            return Verdict.UNCHECKED, None
        compared = truth.compare(scenario.question, outcome.answer, expectation.truth)
        if compared is None:
            return Verdict.UNCHECKED, None
        return (
            Verdict.MATCHES_TRUTH if compared.matches else Verdict.DIFFERS_FROM_TRUTH,
            compared.reason,
        )

    def _send(self, outcome: ChatOutcome, reaction: Reaction) -> SentReaction:
        assert isinstance(outcome, Answered), "a customer reacts only to an answer"
        api = self._simulator.api
        match reaction:
            case ThumbsDown(comment=comment):
                return SentReaction(
                    kind=ReactionKind.THUMBS_DOWN,
                    delivered=api.thumbs(outcome.run_id, 0, comment),
                    comment=comment,
                )
            case ThumbsUp():
                return SentReaction(
                    kind=ReactionKind.THUMBS_UP, delivered=api.thumbs(outcome.run_id, 1, None)
                )
            case Escalate():
                return SentReaction(
                    kind=ReactionKind.ESCALATE, delivered=api.escalate(outcome.run_id)
                )
            case Rephrase():
                return SentReaction(kind=ReactionKind.REPHRASE, delivered=True)


def _unjudged(outcome: ChatOutcome) -> tuple[Verdict, None]:
    if isinstance(outcome, Failed):
        return Verdict.FAILED, None
    return (Verdict.ABSTAINED if outcome.abstained else Verdict.ANSWERED), None


def _turn_result(
    purpose: Purpose,
    message: str,
    outcome: ChatOutcome,
    verdict: Verdict,
    reason: str | None,
    reactions: tuple[SentReaction, ...],
) -> TurnResult:
    answered = outcome if isinstance(outcome, Answered) else None
    return TurnResult(
        purpose=purpose,
        message=mask_contact_details(message),
        run_id=outcome.run_id,
        answer=mask_contact_details(answered.answer) if answered else None,
        abstained=answered.abstained if answered else None,
        cited_doc_ids=answered.cited_doc_ids if answered else (),
        tools=answered.tools if answered else (),
        verdict=verdict,
        verdict_reason=mask_contact_details(reason) if reason else None,
        reactions=reactions,
        failure=outcome.reason if isinstance(outcome, Failed) else None,
    )
