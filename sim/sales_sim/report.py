from collections import Counter
from datetime import datetime

from pydantic import BaseModel, ConfigDict
from sales_core.db.models import FailureType

from sales_sim.api import ApiCounts
from sales_sim.customer import ModelUsage
from sales_sim.plan import AfterAbstention, ReactionRules, RunLimits, RunPlan
from sales_sim.review import ReviewReport
from sales_sim.run import ConversationResult, Purpose, RunResult
from sales_sim.scenarios import Declined, ScenarioKind


class ModelSpend(BaseModel):
    model_config = ConfigDict(frozen=True)

    model: str
    calls: int
    unusable_replies: int
    estimated_cost_usd: float

    @classmethod
    def of(cls, model: str, usage: ModelUsage) -> "ModelSpend":
        return cls(
            model=model,
            calls=usage.calls,
            unusable_replies=usage.unusable_replies,
            estimated_cost_usd=round(usage.cost_usd, 6),
        )


class FailureTypeTally(BaseModel):
    model_config = ConfigDict(frozen=True)

    scenarios: int
    showed_up: int


class Totals(BaseModel):
    model_config = ConfigDict(frozen=True)

    conversations: int
    turns: int
    traces: int
    follow_up_turns: int
    scenario_kinds: dict[ScenarioKind, int]
    expected_failure_types: dict[FailureType, FailureTypeTally]
    verdicts: dict[str, int]
    reactions: dict[str, int]
    runs_the_customer_saw_flagged: int
    chat_requests: int
    rate_limited_responses: int
    waited_for_rate_limit_seconds: float
    most_chat_requests_in_any_minute: int
    elapsed_seconds: float


class RunReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    simulator_run: str
    started_at: datetime
    base_url: str
    seed: int
    limits: RunLimits
    rules: ReactionRules
    planned_conversations: int
    planned_max_turns: int
    fixed_content_errors_skipped: tuple[str, ...]
    customer_model: ModelSpend | None
    truth_check_model: ModelSpend | None
    stopped_early: str | None
    totals: Totals
    conversations: tuple[ConversationResult, ...]
    review: ReviewReport | None = None

    @property
    def model_spend_usd(self) -> float:
        return sum(
            spend.estimated_cost_usd
            for spend in (self.customer_model, self.truth_check_model)
            if spend is not None
        )


def totals(
    result: RunResult, counts: ApiCounts, busiest_minute: int, elapsed_seconds: float
) -> Totals:
    turns = [turn for conversation in result.conversations for turn in conversation.turns]
    tallies = {
        failure_type: FailureTypeTally(
            scenarios=len(expecting),
            showed_up=sum(conversation.expected_failure_showed_up for conversation in expecting),
        )
        for failure_type in (FailureType.KNOWLEDGE_GAP, FailureType.CONTENT_ERROR)
        if (
            expecting := [
                conversation
                for conversation in result.conversations
                if conversation.expected_failure_type is failure_type
            ]
        )
    }
    return Totals(
        conversations=len(result.conversations),
        turns=len(turns),
        traces=sum(turn.run_id is not None for turn in turns),
        follow_up_turns=sum(turn.purpose is Purpose.FOLLOW_UP for turn in turns),
        scenario_kinds=dict(Counter(conversation.kind for conversation in result.conversations)),
        expected_failure_types=tallies,
        verdicts=dict(Counter(turn.verdict.value for turn in turns)),
        reactions=dict(
            Counter(
                reaction.kind.value
                for turn in turns
                for reaction in turn.reactions
                if reaction.delivered
            )
        ),
        runs_the_customer_saw_flagged=sum(turn.flagged_by_what_the_customer_saw for turn in turns),
        chat_requests=counts.chat_requests,
        rate_limited_responses=counts.rate_limited,
        waited_for_rate_limit_seconds=counts.waited_for_rate_limit_seconds,
        most_chat_requests_in_any_minute=busiest_minute,
        elapsed_seconds=round(elapsed_seconds, 1),
    )


def describe_plan(plan: RunPlan, base_url: str) -> str:
    lines = [
        f"plan: seed {plan.seed}, {len(plan.conversations)} conversations against {base_url}",
        f"  at most {plan.max_turns} chat turns (the cap is {plan.limits.max_turns}). "
        f"Each turn is one LangSmith trace when the server has tracing on, "
        f"so this run creates at most {plan.max_turns} traces",
        f"  at most {plan.limits.chat_requests_per_minute} chat requests a minute, "
        f"time limit {plan.limits.time_limit_seconds:g} seconds",
    ]
    if plan.fixed_content_errors:
        lines.append(
            "  planted content errors already corrected in kb/, not asked: "
            + ", ".join(plan.fixed_content_errors)
        )
    for conversation in plan.conversations:
        scenario = conversation.scenario
        expects = scenario.expected_failure_type
        extras = [
            name
            for name, planned in (
                (
                    "thumbs down if the answer differs from the truth",
                    conversation.dice.thumbs_down and expects is not None,
                ),
                ("thumbs up if the answer is right", conversation.dice.thumbs_up),
                ("rephrases if the agent abstains", conversation.may_rephrase),
                (
                    "escalates if the agent abstains",
                    conversation.dice.after_abstention is AfterAbstention.ESCALATE
                    and not isinstance(scenario.expectation, Declined),
                ),
                ("asks a follow-up", conversation.asks_follow_up),
            )
            if planned
        ]
        lines.append(
            f"  {conversation.client_id}  {scenario.kind.value:<14} {scenario.id:<26} "
            f"expects {'type ' + expects.value if expects else 'no failure':<10} "
            f"up to {conversation.max_turns} turn(s)"
            + (f"  ({', '.join(extras)})" if extras else "")
        )
    return "\n".join(lines)


def describe_report(report: RunReport) -> str:
    made = report.totals
    lines = [
        f"simulator run {report.simulator_run}",
        f"  {made.conversations} conversations, {made.turns} turns, {made.traces} traces, "
        f"{made.follow_up_turns} follow-up turn(s), {made.elapsed_seconds:g} seconds",
        "  scenarios: "
        + ", ".join(f"{kind.value} {count}" for kind, count in made.scenario_kinds.items()),
        "  expected failures that showed up: "
        + (
            ", ".join(
                f"type {failure_type.value} {tally.showed_up} of {tally.scenarios}"
                for failure_type, tally in made.expected_failure_types.items()
            )
            or "no scenario expected one"
        ),
        "  what the customer saw: "
        + ", ".join(f"{verdict} {count}" for verdict, count in made.verdicts.items()),
        "  reactions sent: "
        + (", ".join(f"{kind} {count}" for kind, count in made.reactions.items()) or "none"),
        f"  runs flagged for review as far as the customer can tell (abstained, thumbs down, "
        f"or escalated): {made.runs_the_customer_saw_flagged}. "
        "The judges and the rephrase check can flag more",
        f"  chat requests: {made.chat_requests}, at most "
        f"{made.most_chat_requests_in_any_minute} in any minute, "
        f"HTTP 429 answers: {made.rate_limited_responses}",
    ]
    for role, spend in (
        ("customer model", report.customer_model),
        ("truth check model", report.truth_check_model),
    ):
        lines.append(
            f"  {role}: none"
            if spend is None
            else f"  {role}: {spend.model}, {spend.calls} calls, "
            f"${spend.estimated_cost_usd:.4f}, {spend.unusable_replies} unusable replies"
        )
    lines.append(
        f"  simulator model spend: ${report.model_spend_usd:.4f}. "
        "The server's own model spend is not visible from here"
    )
    if report.stopped_early:
        lines.append(f"  stopped early: {report.stopped_early}")
    if report.review is not None:
        lines.extend(_describe_review(report.review))
    return "\n".join(lines)


def _describe_review(review: ReviewReport) -> list[str]:
    if not review.available:
        return ["  simulated review: LANGSMITH_API_KEY is not set, there is nothing to write to"]
    lines = [
        f"  simulated review: {review.runs_flagged} of the {review.runs_created} runs of this "
        f"simulator run are flagged, {len(review.written)} reviewed, "
        f"{len(review.skipped)} left for a person"
    ]
    lines.extend(
        f"    {written.run_id}  {written.scenario_id}  "
        + (
            f"is_wrong yes, type {written.failure_type.value}"
            if written.failure_type
            else "is_wrong no"
        )
        for written in review.written
    )
    lines.extend(
        f"    {skipped.run_id}  {skipped.scenario_id}  not reviewed: {skipped.reason}"
        for skipped in review.skipped
    )
    return lines
