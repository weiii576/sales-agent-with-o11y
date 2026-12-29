import argparse
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import Engine, select, update

from sales_core.db.engine import make_engine
from sales_core.db.models import QaEntry, QaStatus
from sales_core.deepinfra import make_client
from sales_core.fixes.approval_check import (
    ApprovalCheck,
    ApprovalCheckUnavailableError,
    DisplacedQuestion,
    production_approval_check,
)
from sales_core.index.embeddings import DeepInfraEmbedder, Embedder
from sales_core.index.sync import SyncResult, sync_index
from sales_core.retrieval.rerank import DeepInfraReranker
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings


class AnswerStateError(ValueError):
    pass


class AnswerIndexSyncError(RuntimeError):
    pass


class AnswerWouldRegressError(ValueError):
    def __init__(self, entry_id: uuid.UUID, displaced: list[DisplacedQuestion]) -> None:
        self.displaced = displaced
        listed = ", ".join(question.id for question in displaced)
        super().__init__(
            f"answer {entry_id} stays a draft: with it in the index, retrieval gets worse "
            f"on {len(displaced)} golden questions ({listed})"
        )


@dataclass(frozen=True)
class AnswerIndex:
    engine: Engine
    embedder: Embedder
    kb_dir: Path
    source_version: str
    approval_check: ApprovalCheck | None = None

    def sync(self, entry_id: uuid.UUID) -> SyncResult:
        return sync_index(
            self.engine,
            self.embedder,
            self.kb_dir,
            source_version=self.source_version,
            only_doc_ids=[f"qa/{entry_id}"],
        )


def _move(
    engine: Engine,
    entry_id: uuid.UUID,
    allowed_from: tuple[QaStatus, ...],
    values: dict[str, object],
) -> None:
    statement = (
        update(QaEntry)
        .where(QaEntry.id == entry_id, QaEntry.status.in_(allowed_from))
        .values(**values)
    )
    with engine.begin() as connection:
        if connection.execute(statement).rowcount == 1:
            return
        status = connection.execute(
            select(QaEntry.status).where(QaEntry.id == entry_id)
        ).scalar_one_or_none()
    if status is None:
        raise AnswerStateError(f"there is no answer {entry_id}")
    raise AnswerStateError(f"answer {entry_id} is {status}, it cannot become {values['status']}")


def _draft(engine: Engine, entry_id: uuid.UUID) -> QaEntry:
    with engine.connect() as connection:
        row = connection.execute(select(QaEntry).where(QaEntry.id == entry_id)).one_or_none()
    if row is None:
        raise AnswerStateError(f"there is no answer {entry_id}")
    entry = QaEntry(**row._mapping)
    if entry.status is not QaStatus.DRAFT:
        raise AnswerStateError(
            f"answer {entry_id} is {entry.status}, it cannot become {QaStatus.APPROVED}"
        )
    return entry


def _sync_after_move(index: AnswerIndex, entry_id: uuid.UUID, status: QaStatus) -> SyncResult:
    try:
        return index.sync(entry_id)
    except Exception as error:
        raise AnswerIndexSyncError(
            f"answer {entry_id} is now {status} but the index sync failed"
        ) from error


def approve_answer(index: AnswerIndex, entry_id: uuid.UUID, approved_by: str) -> SyncResult:
    approver = approved_by.strip()
    if not approver:
        raise AnswerStateError("approved_by is required")
    if index.approval_check is not None:
        displaced = index.approval_check.displaced_by(_draft(index.engine, entry_id))
        if displaced:
            raise AnswerWouldRegressError(entry_id, displaced)
    _move(
        index.engine,
        entry_id,
        (QaStatus.DRAFT,),
        {"status": QaStatus.APPROVED, "approved_by": approver, "approved_at": datetime.now(UTC)},
    )
    return _sync_after_move(index, entry_id, QaStatus.APPROVED)


def retire_answer(index: AnswerIndex, entry_id: uuid.UUID) -> SyncResult:
    _move(index.engine, entry_id, (QaStatus.DRAFT, QaStatus.APPROVED), {"status": QaStatus.RETIRED})
    return _sync_after_move(index, entry_id, QaStatus.RETIRED)


def list_answers(engine: Engine, status: QaStatus | None = None) -> list[QaEntry]:
    statement = select(QaEntry).order_by(QaEntry.created_at, QaEntry.id)
    if status is not None:
        statement = statement.where(QaEntry.status == status)
    with engine.connect() as connection:
        return [QaEntry(**row._mapping) for row in connection.execute(statement)]


def describe(entry: QaEntry) -> str:
    lines = [
        f"{entry.id}  {entry.status}  created by {entry.created_by}"
        + (f", approved by {entry.approved_by}" if entry.approved_by else ""),
        *(f"  問：{variant}" for variant in entry.question_variants),
        f"  答：{entry.answer}",
    ]
    if entry.source_trace_id:
        lines.append(f"  source trace: {entry.source_trace_id}")
    if entry.status is QaStatus.DRAFT:
        lines.append(
            "  possible duplicates:" if entry.possible_duplicates else "  possible duplicates: none"
        )
        lines.extend(
            f"    {found['score']:.2f}  {found['doc_id']}  {' '.join(found['excerpt'].split())}"
            for found in entry.possible_duplicates
        )
    return "\n".join(lines)


def _production_index(settings: Settings) -> AnswerIndex:
    if settings.deepinfra_api_key is None:
        raise SystemExit("DEEPINFRA_API_KEY is not set, the answer cannot be indexed")
    key = settings.deepinfra_api_key.get_secret_value()
    engine = make_engine(settings)
    client = make_client(key)
    embedder = DeepInfraEmbedder(key, settings.embedding_model, client=client)
    reranker = DeepInfraReranker(key, settings.rerank_model, client=client)
    return AnswerIndex(
        engine,
        embedder,
        settings.kb_dir,
        settings.app_version,
        production_approval_check(settings, Retriever(engine, embedder, reranker), reranker),
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="List, approve, or retire answer entries")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list")
    listing.add_argument("--status", type=QaStatus, choices=list(QaStatus))
    approving = commands.add_parser("approve")
    approving.add_argument("--id", type=uuid.UUID, required=True)
    approving.add_argument("--by", required=True)
    retiring = commands.add_parser("retire")
    retiring.add_argument("--id", type=uuid.UUID, required=True)
    arguments = parser.parse_args()

    settings = Settings()
    try:
        if arguments.command == "list":
            entries = list_answers(make_engine(settings), arguments.status)
            print("\n\n".join(describe(entry) for entry in entries) or "no answers")
            return
        index = _production_index(settings)
        if arguments.command == "approve":
            result = approve_answer(index, arguments.id, arguments.by)
            print(f"approved {arguments.id} by {arguments.by.strip()}")
        else:
            result = retire_answer(index, arguments.id)
            print(f"retired {arguments.id}")
    except AnswerWouldRegressError as error:
        lines = [str(error)]
        lines.extend(
            f"  {question.id}  rank {question.rank_before} -> "
            f"{question.rank_after or 'not in the results'}  {question.question}"
            for question in error.displaced
        )
        raise SystemExit("\n".join(lines)) from error
    except ApprovalCheckUnavailableError as error:
        raise SystemExit(f"{error}. Nothing was approved, try again.") from error
    except AnswerStateError as error:
        raise SystemExit(str(error)) from error
    print(f"index_version={result.index_version} added={result.added} removed={result.removed}")


if __name__ == "__main__":
    main()
