import logging
import os
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver

from sales_core.agent.runner import Agent, make_chat_model
from sales_core.agent.tools import AgentTools
from sales_core.db.engine import make_engine
from sales_core.deepinfra import make_client
from sales_core.feedback.langsmith import connect_tracing
from sales_core.fixes.drafting import Drafter
from sales_core.fixes.forge import GitHubForge, make_github_client
from sales_core.fixes.loop import FixLoop, GateResult, LoopReport
from sales_core.fixes.metrics import describe_metrics, loop_metrics
from sales_core.fixes.reviews import LangSmithReviews
from sales_core.fixes.verification import AgentVerifier
from sales_core.index.embeddings import DeepInfraEmbedder
from sales_core.judging.deepinfra import DeepInfraJudgeModel
from sales_core.retrieval.rerank import DeepInfraReranker
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings

GATE_SCRIPTS = {
    "retrieval": Path("evals/retrieval_eval.py"),
    "agent": Path("evals/agent_eval.py"),
}
GATE_TIMEOUT_SECONDS = 900


@dataclass(frozen=True)
class EvalScriptGates:
    root: Path

    def run(self) -> list[GateResult]:
        environment = {**os.environ, "LANGSMITH_TRACING": "false"}
        results = []
        for name, script in GATE_SCRIPTS.items():
            finished = subprocess.run(
                [sys.executable, str(script), "--check-baseline"],
                cwd=self.root,
                env=environment,
                capture_output=True,
                text=True,
                timeout=GATE_TIMEOUT_SECONDS,
                check=False,
            )
            lines = (finished.stdout + finished.stderr).strip().splitlines()
            results.append(
                GateResult(name, finished.returncode == 0, lines[-1][:300] if lines else "")
            )
        return results


def missing_requirements(settings: Settings) -> list[str]:
    needs = {
        "LANGSMITH_API_KEY, to read the reviews and write kb_fix_status": (
            settings.langsmith_api_key
        ),
        "GITHUB_TOKEN, to open pull requests and issues": settings.github_token,
        "DEEPINFRA_API_KEY, to draft fixes and verify them": settings.deepinfra_api_key,
    }
    return [need for need, value in needs.items() if value is None]


@contextmanager
def production_loop(settings: Settings, root: Path) -> Iterator[FixLoop | None]:
    if missing_requirements(settings):
        yield None
        return
    assert settings.deepinfra_api_key and settings.github_token, "checked above"
    tracing = connect_tracing(settings)
    assert tracing is not None, "checked above"
    key = settings.deepinfra_api_key.get_secret_value()
    engine = make_engine(settings)
    models = make_client(key)
    github = make_github_client(settings.github_token.get_secret_value())
    retriever = Retriever(
        engine,
        DeepInfraEmbedder(key, settings.embedding_model, client=models),
        DeepInfraReranker(key, settings.rerank_model, client=models),
    )
    reviews = LangSmithReviews(tracing)
    gates_available = settings.loop_runs_regression_gates and all(
        (root / script).is_file() for script in GATE_SCRIPTS.values()
    )
    try:
        yield FixLoop(
            engine=engine,
            reviews=reviews,
            status=reviews,
            forge=GitHubForge(github, settings.github_repository, settings.github_base_branch),
            drafter=Drafter(DeepInfraJudgeModel(models, settings.drafting_model)),
            retriever=retriever,
            verifier=AgentVerifier(
                engine,
                Agent.build(
                    settings=settings,
                    engine=engine,
                    model=make_chat_model(settings),
                    tools=AgentTools(engine, retriever),
                    checkpointer=InMemorySaver(),
                    tracing=None,
                ),
                DeepInfraJudgeModel(models, settings.judge_model),
            ),
            gates=EvalScriptGates(root) if gates_available else None,
            embedding_model=settings.embedding_model,
            tenant_id=settings.tenant_id,
        )
    finally:
        github.close()
        models.close()
        engine.dispose()


def describe_report(report: LoopReport) -> str:
    if report.skipped:
        return f"the loop did nothing: {report.skipped}"
    lines = [
        f"new cases: {len(report.opened)}, reopened after a new review: {len(report.reopened)}"
    ]
    lines.extend(
        f"  incomplete review of {review.run_id}: {review.problem}" for review in report.incomplete
    )
    lines.extend(
        f"  {move.run_id}  {move.before.value} -> {move.after.value}  {move.detail}"
        for move in report.moves
    )
    if not report.moves:
        lines.append("  no case moved")
    lines.extend(f"  {line}" for line in report.waiting)
    lines.extend(f"  regression examples: {url}" for url in report.regression_pull_requests)
    lines.extend(
        f"  gate {gate.name}: {'pass' if gate.passed else 'FAIL'}  {gate.summary}"
        for gate in report.gates
    )
    lines.extend(f"  error: {error}" for error in report.errors)
    return "\n".join(lines)


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(name)s %(message)s")
    settings = Settings()
    missing = missing_requirements(settings)
    if missing:
        print("the loop did nothing. It needs:")
        for need in missing:
            print(f"  {need}")
    with production_loop(settings, Path.cwd()) as loop:
        if loop is not None:
            print(describe_report(loop.run()))
    engine = make_engine(settings)
    try:
        print(describe_metrics(loop_metrics(engine)))
    except Exception as error:
        print(f"metrics are unavailable: {type(error).__name__}")
    finally:
        engine.dispose()


if __name__ == "__main__":
    main()
