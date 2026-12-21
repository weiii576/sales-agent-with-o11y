import argparse
import json
import statistics
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel
from sales_core.db.engine import make_engine
from sales_core.deepinfra import make_client
from sales_core.index.embeddings import DeepInfraEmbedder, Embedder
from sales_core.retrieval.rerank import DeepInfraReranker, Reranker
from sales_core.retrieval.search import RetrievalConfig, Retriever
from sales_core.settings import Settings
from sqlalchemy import Engine, text

GOLDEN = Path(__file__).parent / "golden.yaml"
BASELINE = Path(__file__).parent / "retrieval_baseline.json"

VARIANTS: dict[str, RetrievalConfig] = {
    "vector": RetrievalConfig(use_reranker=False),
    "vector+rerank": RetrievalConfig(),
}
PRODUCTION = "vector+rerank"


class GoldenExample(BaseModel):
    id: str
    question: str
    expected_doc_ids: list[str]


class CachingEmbedder:
    def __init__(self, inner: Embedder) -> None:
        self._inner = inner
        self._cache: dict[str, list[float]] = {}

    @property
    def model(self) -> str:
        return self._inner.model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        missing = [text for text in texts if text not in self._cache]
        if missing:
            self._cache.update(zip(missing, self._inner.embed(missing), strict=True))
        return [self._cache[text] for text in texts]


@dataclass(frozen=True)
class Score:
    variant: str
    questions: int
    hits_at_top: int
    hits_in_results: int
    hits_in_candidates: int
    mean_reciprocal_rank: float
    median_seconds: float
    missed: list[str]


def evaluate(
    variant: str,
    config: RetrievalConfig,
    engine: Engine,
    embedder: Embedder,
    reranker: Reranker,
    examples: list[GoldenExample],
) -> Score:
    retriever = Retriever(engine, embedder, reranker, config)
    hits = top_hits = candidate_hits = 0
    reciprocal_ranks: list[float] = []
    durations: list[float] = []
    missed: list[str] = []
    for example in examples:
        expected = set(example.expected_doc_ids)
        started = time.perf_counter()
        result = retriever.search(example.question)
        durations.append(time.perf_counter() - started)
        rank = next(
            (i for i, doc_id in enumerate(result.doc_ids, start=1) if doc_id in expected), None
        )
        reciprocal_ranks.append(1.0 / rank if rank else 0.0)
        if rank == 1:
            top_hits += 1
        if rank:
            hits += 1
        else:
            missed.append(example.id)
        if expected & set(result.candidate_doc_ids):
            candidate_hits += 1
    return Score(
        variant=variant,
        questions=len(examples),
        hits_at_top=top_hits,
        hits_in_results=hits,
        hits_in_candidates=candidate_hits,
        mean_reciprocal_rank=round(statistics.fmean(reciprocal_ranks), 3),
        median_seconds=round(statistics.median(durations), 2),
        missed=missed,
    )


def regressions(baseline: dict[str, Any], production: Score) -> list[str]:
    found = [
        f"{label} fell from {baseline[field]} to {getattr(production, field)}"
        for field, label in (("hits_in_results", "top 5"), ("hits_at_top", "top 1"))
        if getattr(production, field) < baseline[field]
    ]
    newly_missed = sorted(set(production.missed) - set(baseline["missed"]))
    if newly_missed:
        found.append(f"questions the baseline found in the top 5 are now missed: {newly_missed}")
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description="Score retrieval against evals/golden.yaml")
    parser.add_argument("--all-variants", action="store_true")
    parser.add_argument("--check-baseline", action="store_true")
    parser.add_argument("--write-baseline", action="store_true")
    arguments = parser.parse_args()

    settings = Settings()
    if settings.deepinfra_api_key is None:
        raise SystemExit("DEEPINFRA_API_KEY is not set")
    key = settings.deepinfra_api_key.get_secret_value()
    engine = make_engine(settings)
    with engine.connect() as connection:
        chunk_count = connection.execute(text("select count(*) from chunks")).scalar_one()
    if chunk_count == 0:
        raise SystemExit("the index is empty, run make reindex first")
    client = make_client(key)
    embedder = CachingEmbedder(DeepInfraEmbedder(key, settings.embedding_model, client=client))
    reranker = DeepInfraReranker(key, settings.rerank_model, client=client)
    examples = [
        GoldenExample.model_validate(item)
        for item in yaml.safe_load(GOLDEN.read_text(encoding="utf-8"))
    ]

    names = list(VARIANTS) if arguments.all_variants else [PRODUCTION]
    scores = [
        evaluate(name, VARIANTS[name], engine, embedder, reranker, examples) for name in names
    ]
    print(
        f"index: {chunk_count} chunks, embedding {settings.embedding_model}, "
        f"reranker {settings.rerank_model}"
    )
    for score in scores:
        print(
            f"{score.variant:20s} top1 {score.hits_at_top:2d}/{score.questions} "
            f"top5 {score.hits_in_results:2d}/{score.questions} "
            f"top30 {score.hits_in_candidates:2d}/{score.questions} "
            f"mrr {score.mean_reciprocal_rank:.3f} median {score.median_seconds:.2f}s "
            f"missed {' '.join(score.missed) or 'none'}"
        )

    production = next(score for score in scores if score.variant == PRODUCTION)
    if arguments.write_baseline:
        stable = {
            key: value for key, value in asdict(production).items() if key != "median_seconds"
        }
        BASELINE.write_text(json.dumps(stable, indent=2) + "\n", encoding="utf-8")
        print(f"wrote {BASELINE}")
    if arguments.check_baseline:
        regressed = regressions(json.loads(BASELINE.read_text(encoding="utf-8")), production)
        if regressed:
            raise SystemExit(f"retrieval regressed: {'; '.join(regressed)}")
        print(
            f"no regression: top 1 {production.hits_at_top}, top 5 {production.hits_in_results} "
            f"of {production.questions}"
        )


if __name__ == "__main__":
    main()
