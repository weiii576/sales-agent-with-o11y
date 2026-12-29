import logging
from collections.abc import Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import yaml

from sales_core.db.models import QaEntry, SourceType
from sales_core.index.chunks import qa_drafts
from sales_core.retrieval.rerank import Reranker
from sales_core.retrieval.search import RetrievedChunk, Retriever, rank
from sales_core.settings import Settings

logger = logging.getLogger(__name__)

GOLDEN_FILE = "golden.yaml"
REGRESSION_DIR = "regression"


class ApprovalCheckUnavailableError(RuntimeError):
    pass


@dataclass(frozen=True)
class GoldenQuestion:
    id: str
    question: str
    expected_doc_ids: frozenset[str]


@dataclass(frozen=True)
class DisplacedQuestion:
    id: str
    question: str
    rank_before: int
    rank_after: int | None


def load_golden_questions(evals_dir: Path) -> list[GoldenQuestion]:
    items = list(yaml.safe_load((evals_dir / GOLDEN_FILE).read_text(encoding="utf-8")))
    items.extend(
        yaml.safe_load(path.read_text(encoding="utf-8"))
        for path in sorted((evals_dir / REGRESSION_DIR).glob("*.yaml"))
    )
    return [
        GoldenQuestion(item["id"], item["question"], frozenset(item["expected_doc_ids"]))
        for item in items
        if item.get("expected_doc_ids")
    ]


def _rank_of_expected(chunks: Sequence[RetrievedChunk], expected: frozenset[str]) -> int | None:
    doc_ids = list(dict.fromkeys(chunk.doc_id for chunk in chunks))
    return next((i for i, doc_id in enumerate(doc_ids, start=1) if doc_id in expected), None)


@dataclass(frozen=True)
class ApprovalCheck:
    retriever: Retriever
    reranker: Reranker
    questions: Sequence[GoldenQuestion]
    workers: int = 4

    def displaced_by(self, entry: QaEntry) -> list[DisplacedQuestion]:
        passages = list(dict.fromkeys(draft.content for draft in qa_drafts(entry)))
        doc_id = f"qa/{entry.id}"

        def check(question: GoldenQuestion) -> DisplacedQuestion | None:
            config = self.retriever.config
            found = self.retriever.search(
                question.question, entry.tenant_id, result_count=config.candidate_count
            )
            scores = self.reranker.score(question.question, passages)
            proposed = [
                RetrievedChunk(
                    chunk_id=f"{doc_id}#{position}",
                    doc_id=doc_id,
                    source_type=SourceType.QA,
                    content=passage,
                    score=score,
                )
                for position, (passage, score) in enumerate(zip(passages, scores, strict=True))
            ]
            before = _rank_of_expected(rank(found.chunks, config), question.expected_doc_ids)
            after = _rank_of_expected(
                rank([*found.chunks, *proposed], config), question.expected_doc_ids
            )
            if before is None or after == before or (after is not None and before > 1):
                return None
            return DisplacedQuestion(question.id, question.question, before, after)

        try:
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                outcomes = list(pool.map(check, self.questions))
        except Exception as error:
            raise ApprovalCheckUnavailableError(
                f"the retrieval check for answer {entry.id} could not run: {type(error).__name__}"
            ) from error
        return [outcome for outcome in outcomes if outcome is not None]


def production_approval_check(
    settings: Settings, retriever: Retriever, reranker: Reranker
) -> ApprovalCheck | None:
    if not settings.approval_runs_retrieval_check:
        logger.warning("answers are approved without the retrieval check: it is switched off")
        return None
    if not (settings.evals_dir / GOLDEN_FILE).is_file():
        logger.warning(
            "answers are approved without the retrieval check: %s is missing",
            settings.evals_dir / GOLDEN_FILE,
        )
        return None
    return ApprovalCheck(retriever, reranker, load_golden_questions(settings.evals_dir))
