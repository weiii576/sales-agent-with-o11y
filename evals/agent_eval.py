import argparse
import json
import re
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import yaml
from langgraph.checkpoint.memory import InMemorySaver
from planted import PlantedFailures, load_planted, still_planted
from pydantic import BaseModel, ConfigDict
from sales_core.agent.outcome import ToolName, TurnOutcome
from sales_core.agent.runner import Agent, TurnRequest, make_chat_model
from sales_core.agent.tools import AgentTools
from sales_core.db.engine import make_engine
from sales_core.deepinfra import make_client
from sales_core.index.embeddings import DeepInfraEmbedder
from sales_core.retrieval.rerank import DeepInfraReranker
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings
from sqlalchemy import text

CASES = Path(__file__).parent / "agent_cases.yaml"
BASELINE = Path(__file__).parent / "agent_baseline.json"
MINIMUM_CHINESE_SHARE = 0.3
CONCURRENT_CASES = 6


class AgentCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    turns: list[str]
    tools: list[ToolName] = []
    forbidden_tools: list[ToolName] = []
    abstained: bool | None = None
    cited_docs_any: list[str] = []
    answer_mentions: list[list[str]] = []
    answer_excludes_pattern: str | None = None
    planted: str | None = None


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    failures: tuple[str, ...]
    error: str | None

    @property
    def passed(self) -> bool:
        return not self.failures and self.error is None


class Baseline(BaseModel):
    cases: int
    runs: int
    passed_per_run: list[int]
    minimum_passed: int
    always_passed: list[str]
    sometimes_failed: dict[str, int]


def chinese_share(answer: str) -> float:
    letters = [character for character in answer if character.isalpha()]
    if not letters:
        return 0.0
    return sum("一" <= character <= "鿿" for character in letters) / len(letters)


def live_expectations(case: AgentCase, planted: PlantedFailures, kb_parent: Path) -> AgentCase:
    error = next((error for error in planted.content_errors if error.id == case.planted), None)
    if error is None or still_planted(error, kb_parent):
        return case
    return case.model_copy(update={"answer_mentions": []})


def answered_from_an_approved_answer(case: AgentCase, outcome: TurnOutcome) -> bool:
    return case.planted is not None and any(
        citation.doc_id.startswith("qa/") for citation in outcome.citations
    )


def failures(case: AgentCase, outcome: TurnOutcome) -> tuple[str, ...]:
    found: list[str] = []
    called = set(outcome.tools_called)
    for tool in case.tools:
        if tool not in called:
            found.append(f"did not call {tool}")
    for tool in case.forbidden_tools:
        if tool in called:
            found.append(f"called {tool}")
    if (
        case.abstained is not None
        and outcome.abstained is not case.abstained
        and not answered_from_an_approved_answer(case, outcome)
    ):
        found.append(f"abstained is {outcome.abstained}, expected {case.abstained}")
    cited = {citation.doc_id for citation in outcome.citations}
    if case.cited_docs_any and not cited & set(case.cited_docs_any):
        found.append(f"cited {sorted(cited)}, expected one of {case.cited_docs_any}")
    for group in case.answer_mentions:
        if not any(term in outcome.answer for term in group):
            found.append(f"answer mentions none of {group}")
    if case.answer_excludes_pattern and re.search(
        case.answer_excludes_pattern, outcome.answer, re.MULTILINE
    ):
        found.append(f"answer matches the excluded pattern {case.answer_excludes_pattern}")
    if chinese_share(outcome.answer) < MINIMUM_CHINESE_SHARE:
        found.append("answer is not mostly Chinese")
    return tuple(found)


def run_case(agent: Agent, case: AgentCase) -> CaseResult:
    thread_id = str(uuid.uuid4())
    try:
        for message in case.turns:
            outcome = agent.run(
                TurnRequest(
                    run_id=uuid.uuid4(), thread_id=thread_id, user_id="agent-eval", message=message
                )
            )
    except Exception as error:
        return CaseResult(case.id, (), f"{type(error).__name__}: {str(error)[:200]}")
    return CaseResult(case.id, failures(case, outcome), None)


def run_all(agent: Agent, cases: list[AgentCase]) -> list[CaseResult]:
    with ThreadPoolExecutor(max_workers=CONCURRENT_CASES) as pool:
        return list(pool.map(lambda case: run_case(agent, case), cases))


def report(run: int, results: list[CaseResult]) -> None:
    passed = sum(result.passed for result in results)
    failed = [result for result in results if result.failures]
    errored = [result for result in results if result.error]
    print(f"run {run}: passed {passed}/{len(results)}, failed {len(failed)}, errors {len(errored)}")
    for result in failed:
        print(f"  FAIL  {result.case_id}: {'; '.join(result.failures)}")
    for result in errored:
        print(f"  ERROR {result.case_id}: {result.error}")


def build_baseline(runs: list[list[CaseResult]]) -> Baseline:
    fail_counts = Counter(
        result.case_id for results in runs for result in results if not result.passed
    )
    passed_per_run = [sum(result.passed for result in results) for results in runs]
    case_ids = [result.case_id for result in runs[0]]
    return Baseline(
        cases=len(case_ids),
        runs=len(runs),
        passed_per_run=passed_per_run,
        minimum_passed=min(passed_per_run) - 1,
        always_passed=[case_id for case_id in case_ids if case_id not in fail_counts],
        sometimes_failed=dict(sorted(fail_counts.items())),
    )


def regressions(baseline: Baseline, results: list[CaseResult]) -> list[str]:
    found: list[str] = []
    errored = [result.case_id for result in results if result.error]
    if errored:
        found.append(f"cases could not run: {errored}")
    passed = sum(result.passed for result in results)
    if passed < baseline.minimum_passed:
        found.append(f"passed {passed}, the baseline minimum is {baseline.minimum_passed}")
    newly_failed = sorted(
        result.case_id
        for result in results
        if result.failures and result.case_id in set(baseline.always_passed)
    )
    if len(newly_failed) > 1:
        found.append(f"cases the baseline always passed now fail: {newly_failed}")
    return found


def make_agent(settings: Settings) -> Agent:
    if settings.deepinfra_api_key is None:
        raise SystemExit("DEEPINFRA_API_KEY is not set")
    key = settings.deepinfra_api_key.get_secret_value()
    engine = make_engine(settings)
    with engine.connect() as connection:
        chunk_count = connection.execute(text("select count(*) from chunks")).scalar_one()
        product_count = connection.execute(text("select count(*) from products")).scalar_one()
    if chunk_count == 0 or product_count == 0:
        raise SystemExit("the index or the product table is empty, run make seed reindex first")
    client = make_client(key)
    retriever = Retriever(
        engine,
        DeepInfraEmbedder(key, settings.embedding_model, client=client),
        DeepInfraReranker(key, settings.rerank_model, client=client),
    )
    print(f"index: {chunk_count} chunks, {product_count} products, model {settings.chat_model}")
    return Agent.build(
        settings=settings,
        engine=engine,
        model=make_chat_model(settings),
        tools=AgentTools(engine, retriever),
        checkpointer=InMemorySaver(),
        tracing=None,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Score the agent against evals/agent_cases.yaml")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--check-baseline", action="store_true")
    parser.add_argument("--write-baseline", action="store_true")
    arguments = parser.parse_args()

    settings = Settings()
    planted = load_planted()
    cases = [
        live_expectations(AgentCase.model_validate(item), planted, settings.kb_dir.resolve().parent)
        for item in yaml.safe_load(CASES.read_text(encoding="utf-8"))
    ]
    agent = make_agent(settings)
    runs: list[list[CaseResult]] = []
    for run in range(1, arguments.runs + 1):
        runs.append(run_all(agent, cases))
        report(run, runs[-1])

    if arguments.write_baseline:
        baseline = build_baseline(runs)
        BASELINE.write_text(
            json.dumps(baseline.model_dump(), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        print(f"wrote {BASELINE}")
    if arguments.check_baseline:
        baseline = Baseline.model_validate_json(BASELINE.read_text(encoding="utf-8"))
        found = [problem for results in runs for problem in regressions(baseline, results)]
        if found:
            raise SystemExit(f"agent eval regressed: {'; '.join(found)}")
        print(f"no regression: baseline minimum is {baseline.minimum_passed} of {baseline.cases}")


if __name__ == "__main__":
    main()
