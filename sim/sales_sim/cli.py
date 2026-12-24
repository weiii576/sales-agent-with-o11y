import argparse
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx
from sales_core.deepinfra import make_client
from sales_core.feedback.langsmith import connect_tracing
from sales_core.settings import Settings

from sales_sim.api import ChatApi, Clock, Pacer, Sleep
from sales_sim.customer import (
    CustomerVoice,
    DeepInfraJsonModel,
    JsonModel,
    ModelCustomer,
    ModelTruthCheck,
    TruthCheck,
    VerbatimCustomer,
)
from sales_sim.plan import ReactionRules, RunLimits, RunPlan, build_plan
from sales_sim.report import ModelSpend, RunReport, describe_plan, describe_report, totals
from sales_sim.review import LangSmithReviewBoard, ReviewBoard, ReviewReport, simulate_review
from sales_sim.run import Simulator
from sales_sim.scenarios import REPO_ROOT, Catalogue, UnknownScenarioError, load_catalogue

DEFAULT_BASE_URL = "http://localhost:8000"
DEFAULT_CUSTOMER_MODEL = "google/gemini-2.5-flash"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "sim" / "output"
CUSTOMER_TEMPERATURE = 0.9
TRUTH_TEMPERATURE = 0.0

type ModelFactory = Callable[[str, float], JsonModel]


class SetupError(RuntimeError):
    pass


def _langsmith_board(settings: Settings) -> ReviewBoard | None:
    tracing = connect_tracing(settings)
    return None if tracing is None else LangSmithReviewBoard(tracing)


def _deepinfra_models(settings: Settings) -> ModelFactory | None:
    if settings.deepinfra_api_key is None:
        return None
    client = make_client(settings.deepinfra_api_key.get_secret_value())
    return lambda name, temperature: DeepInfraJsonModel(client, name, temperature)


@dataclass(frozen=True)
class Wiring:
    settings: Callable[[], Settings] = Settings
    catalogue: Callable[[], Catalogue] = load_catalogue
    api_transport: httpx.BaseTransport | None = None
    models: Callable[[Settings], ModelFactory | None] = _deepinfra_models
    review_board: Callable[[Settings], ReviewBoard | None] = _langsmith_board
    clock: Clock = time.monotonic
    sleep: Sleep = time.sleep
    now: Callable[[], datetime] = lambda: datetime.now(UTC)


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    limits = RunLimits()
    rules = ReactionRules()
    parser = argparse.ArgumentParser(
        prog="sales_sim",
        description="Simulated customers that talk to the chat API over HTTP.",
    )
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--seed", type=int, default=1)
    parser.add_argument("--turns", type=int, default=limits.max_turns)
    parser.add_argument("--conversations", type=int, default=limits.max_conversations)
    parser.add_argument("--time-limit", type=float, default=limits.time_limit_seconds)
    parser.add_argument("--per-minute", type=int, default=limits.chat_requests_per_minute)
    parser.add_argument("--only", default="", help="comma-separated scenario ids, in order")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--verbatim", action="store_true")
    parser.add_argument("--no-truth-check", action="store_true")
    parser.add_argument("--customer-model", default=DEFAULT_CUSTOMER_MODEL)
    parser.add_argument("--truth-model", default=None)
    parser.add_argument("--simulate-review", action="store_true")
    parser.add_argument("--review-wait", type=float, default=45.0)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument(
        "--thumbs-down", type=float, default=rules.thumbs_down_when_answer_differs_from_truth
    )
    parser.add_argument("--rephrase", type=float, default=rules.rephrase_when_abstained)
    parser.add_argument("--escalate", type=float, default=rules.escalate_when_abstained)
    parser.add_argument("--thumbs-up", type=float, default=rules.thumbs_up_when_answer_is_right)
    parser.add_argument("--follow-up", type=float, default=rules.follow_up)
    return parser.parse_args(argv)


def _plan(arguments: argparse.Namespace, catalogue: Catalogue) -> RunPlan:
    return build_plan(
        catalogue,
        seed=arguments.seed,
        limits=RunLimits(
            max_turns=arguments.turns,
            max_conversations=arguments.conversations,
            time_limit_seconds=arguments.time_limit,
            chat_requests_per_minute=arguments.per_minute,
        ),
        rules=ReactionRules(
            thumbs_down_when_answer_differs_from_truth=arguments.thumbs_down,
            rephrase_when_abstained=arguments.rephrase,
            escalate_when_abstained=arguments.escalate,
            thumbs_up_when_answer_is_right=arguments.thumbs_up,
            follow_up=arguments.follow_up,
        ),
        only=[scenario_id for scenario_id in arguments.only.split(",") if scenario_id],
    )


def model_family(model: str) -> str:
    return model.split("/")[0].lower()


@dataclass(frozen=True)
class Cast:
    voice: CustomerVoice
    truth: TruthCheck | None
    customer_model: JsonModel | None
    truth_model: JsonModel | None


def _cast(arguments: argparse.Namespace, settings: Settings, wiring: Wiring) -> Cast:
    needs_models = not (arguments.verbatim and arguments.no_truth_check)
    models = wiring.models(settings) if needs_models else None
    if needs_models and models is None:
        raise SetupError(
            "DEEPINFRA_API_KEY is not set. The customer model and the truth check need it. "
            "Run without models with --verbatim --no-truth-check"
        )
    customer_model: JsonModel | None = None
    truth_model: JsonModel | None = None
    if not arguments.verbatim:
        assert models is not None
        if model_family(arguments.customer_model) == model_family(settings.chat_model):
            raise SetupError(
                f"the customer model {arguments.customer_model} is from the same family as the "
                f"agent's model {settings.chat_model}, choose another with --customer-model"
            )
        customer_model = models(arguments.customer_model, CUSTOMER_TEMPERATURE)
    if not arguments.no_truth_check:
        assert models is not None
        truth_model = models(arguments.truth_model or settings.judge_model, TRUTH_TEMPERATURE)
    return Cast(
        voice=VerbatimCustomer() if customer_model is None else ModelCustomer(customer_model),
        truth=None if truth_model is None else ModelTruthCheck(truth_model),
        customer_model=customer_model,
        truth_model=truth_model,
    )


def _spend(model: JsonModel | None) -> ModelSpend | None:
    return None if model is None else ModelSpend.of(model.name, model.usage)


def main(argv: Sequence[str] | None = None, wiring: Wiring | None = None) -> int:
    wiring = wiring or Wiring()
    arguments = _arguments(argv)
    try:
        plan = _plan(arguments, wiring.catalogue())
    except (UnknownScenarioError, ValueError) as error:
        print(f"the simulator did not start: {error}")
        return 2
    print(describe_plan(plan, arguments.base_url))
    if arguments.dry_run:
        print("dry run: no request was sent and no model was called")
        return 0
    settings = wiring.settings()
    try:
        cast = _cast(arguments, settings, wiring)
    except SetupError as error:
        print(f"the simulator did not start: {error}")
        return 2
    started_at = wiring.now()
    simulator_run = f"sim-{started_at:%Y%m%dT%H%M%SZ}-s{plan.seed}"
    began = wiring.clock()
    pacer = Pacer(plan.limits.chat_requests_per_minute, wiring.clock, wiring.sleep)
    with httpx.Client(base_url=arguments.base_url, transport=wiring.api_transport) as client:
        api = ChatApi(client, pacer, wiring.sleep)
        result = Simulator(api, cast.voice, cast.truth, wiring.clock).run(plan)
    review: ReviewReport | None = None
    if arguments.simulate_review:
        board = wiring.review_board(settings)
        if board is None:
            review = ReviewReport(available=False)
        else:
            wiring.sleep(arguments.review_wait)
            review = simulate_review(board, wiring.catalogue(), result.conversations, simulator_run)
    report = RunReport(
        simulator_run=simulator_run,
        started_at=started_at,
        base_url=arguments.base_url,
        seed=plan.seed,
        limits=plan.limits,
        rules=plan.rules,
        planned_conversations=len(plan.conversations),
        planned_max_turns=plan.max_turns,
        fixed_content_errors_skipped=plan.fixed_content_errors,
        customer_model=_spend(cast.customer_model),
        truth_check_model=_spend(cast.truth_model),
        stopped_early=result.stopped_early,
        totals=totals(result, api.counts, pacer.busiest_minute, wiring.clock() - began),
        conversations=result.conversations,
        review=review,
    )
    arguments.output_dir.mkdir(parents=True, exist_ok=True)
    written = arguments.output_dir / f"{simulator_run}.json"
    written.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    print(describe_report(report))
    print(f"report: {written}")
    return 1 if result.stopped_early else 0
