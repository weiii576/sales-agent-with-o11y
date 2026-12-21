import hashlib
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sales_core.db.models import EMBEDDING_DIMENSIONS, Chunk, IndexState, QaEntry, QaStatus
from sales_core.index.sync import sync_index
from sqlalchemy import Engine, insert, select, update


class FakeEmbedder:
    def __init__(self, model: str = "fake-model") -> None:
        self._model = model
        self.embedded: list[str] = []

    @property
    def model(self) -> str:
        return self._model

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.embedded.extend(texts)
        vectors = []
        for text in texts:
            vector = [0.0] * EMBEDDING_DIMENSIONS
            vector[int(hashlib.sha256(text.encode()).hexdigest(), 16) % EMBEDDING_DIMENSIONS] = 1.0
            vectors.append(vector)
        return vectors


class FailingEmbedder(FakeEmbedder):
    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        raise RuntimeError("embedding service is down")


def _write(kb: Path, name: str, body: str) -> None:
    path = kb / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")


def _kb(tmp_path: Path) -> Path:
    kb = tmp_path / "kb"
    _write(
        kb, "warranty.md", "# 保固\n\n## 期限\n\n耳機保固 12 個月。\n\n## 申請\n\n請準備發票。\n"
    )
    _write(kb, "shipping.md", "# 配送\n\n## 運費\n\n滿 1,000 元免運。\n")
    return kb


def _contents(engine: Engine) -> dict[str, str]:
    with engine.connect() as connection:
        rows = connection.execute(select(Chunk.chunk_id, Chunk.content)).all()
    return {chunk_id: content for chunk_id, content in rows}


def _index_state(engine: Engine) -> tuple[int, str | None]:
    with engine.connect() as connection:
        row = connection.execute(select(IndexState.index_version, IndexState.source_version)).one()
    return row.index_version, row.source_version


def _approved_qa(engine: Engine, variants: list[str], answer: str) -> uuid.UUID:
    entry_id = uuid.uuid4()
    with engine.begin() as connection:
        connection.execute(
            insert(QaEntry).values(
                id=entry_id,
                question_variants=variants,
                answer=answer,
                status=QaStatus.APPROVED,
                created_by="bridge",
                approved_by="reviewer",
                approved_at=datetime.now(UTC),
            )
        )
    return entry_id


def test_first_sync_indexes_every_section_and_starts_version_one(
    clean_index: Engine, tmp_path: Path
) -> None:
    result = sync_index(clean_index, FakeEmbedder(), _kb(tmp_path), source_version="sha-1")

    assert (result.added, result.removed, result.kept) == (3, 0, 0)
    assert sorted(_contents(clean_index).values()) == [
        "保固｜期限\n耳機保固 12 個月。",
        "保固｜申請\n請準備發票。",
        "配送｜運費\n滿 1,000 元免運。",
    ]
    assert _index_state(clean_index) == (1, "sha-1")


def test_syncing_again_without_changes_embeds_nothing_and_keeps_the_version(
    clean_index: Engine, tmp_path: Path
) -> None:
    kb = _kb(tmp_path)
    sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-1")
    embedder = FakeEmbedder()

    result = sync_index(clean_index, embedder, kb, source_version="sha-2")

    assert (result.added, result.removed, result.kept) == (0, 0, 3)
    assert embedder.embedded == []
    assert _index_state(clean_index) == (1, "sha-1")


def test_editing_one_section_reembeds_only_that_section(
    clean_index: Engine, tmp_path: Path
) -> None:
    kb = _kb(tmp_path)
    sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-1")
    before = _contents(clean_index)
    _write(
        kb, "warranty.md", "# 保固\n\n## 期限\n\n耳機保固 18 個月。\n\n## 申請\n\n請準備發票。\n"
    )
    embedder = FakeEmbedder()

    result = sync_index(clean_index, embedder, kb, source_version="sha-2")

    after = _contents(clean_index)
    assert embedder.embedded == ["保固｜期限\n耳機保固 18 個月。"]
    assert (result.added, result.removed, result.kept) == (1, 1, 2)
    assert "保固｜期限\n耳機保固 12 個月。" not in after.values()
    assert len(before.keys() & after.keys()) == 2
    assert _index_state(clean_index) == (2, "sha-2")


def test_deleting_a_document_removes_its_chunks(clean_index: Engine, tmp_path: Path) -> None:
    kb = _kb(tmp_path)
    sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-1")
    (kb / "shipping.md").unlink()

    result = sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-2")

    assert (result.added, result.removed) == (0, 1)
    assert all(content.startswith("保固") for content in _contents(clean_index).values())


def test_renaming_a_document_moves_its_chunks_to_the_new_doc_id(
    clean_index: Engine, tmp_path: Path
) -> None:
    kb = _kb(tmp_path)
    sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-1")
    (kb / "shipping.md").rename(kb / "delivery.md")

    sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-2")

    with clean_index.connect() as connection:
        doc_ids = set(connection.execute(select(Chunk.doc_id)).scalars())
    assert doc_ids == {"kb/warranty.md", "kb/delivery.md"}


def test_approved_answer_is_indexed_once_per_question_and_returns_the_answer(
    clean_index: Engine, tmp_path: Path
) -> None:
    _approved_qa(clean_index, ["可以貨到付款嗎？", "能不能貨到付款"], "可以，手續費 30 元。")

    sync_index(clean_index, FakeEmbedder(), _kb(tmp_path), source_version="sha-1")

    with clean_index.connect() as connection:
        rows = connection.execute(
            select(Chunk.embedded_text, Chunk.content).where(Chunk.source_type == "qa")
        ).all()
    assert sorted(row.embedded_text for row in rows) == ["可以貨到付款嗎？", "能不能貨到付款"]
    assert {row.content for row in rows} == {"問：可以貨到付款嗎？\n答：可以，手續費 30 元。"}


def test_draft_answer_is_not_indexed_and_retiring_an_answer_removes_it(
    clean_index: Engine, tmp_path: Path
) -> None:
    kb = _kb(tmp_path)
    with clean_index.begin() as connection:
        connection.execute(
            insert(QaEntry).values(
                id=uuid.uuid4(), question_variants=["草稿問題"], answer="草稿", created_by="bridge"
            )
        )
    approved_id = _approved_qa(clean_index, ["可以貨到付款嗎？"], "可以。")
    sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-1")
    assert len(_contents(clean_index)) == 4

    with clean_index.begin() as connection:
        connection.execute(
            update(QaEntry).where(QaEntry.id == approved_id).values(status=QaStatus.RETIRED)
        )
    result = sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-2")

    assert (result.added, result.removed) == (0, 1)
    assert len(_contents(clean_index)) == 3


def test_failed_embedding_leaves_the_index_and_its_version_untouched(
    clean_index: Engine, tmp_path: Path
) -> None:
    kb = _kb(tmp_path)
    sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-1")
    before = _contents(clean_index)
    _write(kb, "warranty.md", "# 保固\n\n## 期限\n\n耳機保固 18 個月。\n")
    (kb / "shipping.md").unlink()

    with pytest.raises(RuntimeError, match="embedding service is down"):
        sync_index(clean_index, FailingEmbedder(), kb, source_version="sha-2")

    assert _contents(clean_index) == before
    assert _index_state(clean_index) == (1, "sha-1")


def test_scoped_sync_touches_only_the_named_document(clean_index: Engine, tmp_path: Path) -> None:
    kb = _kb(tmp_path)
    sync_index(clean_index, FakeEmbedder(), kb, source_version="sha-1")
    _write(kb, "warranty.md", "# 保固\n\n## 期限\n\n耳機保固 18 個月。\n")
    (kb / "shipping.md").unlink()

    result = sync_index(
        clean_index, FakeEmbedder(), kb, source_version="sha-2", only_doc_ids=["kb/warranty.md"]
    )

    assert (result.added, result.removed) == (1, 2)
    assert sorted(_contents(clean_index).values()) == [
        "保固｜期限\n耳機保固 18 個月。",
        "配送｜運費\n滿 1,000 元免運。",
    ]


def test_switching_the_embedding_model_rebuilds_every_chunk(
    clean_index: Engine, tmp_path: Path
) -> None:
    kb = _kb(tmp_path)
    sync_index(clean_index, FakeEmbedder("model-a"), kb, source_version="sha-1")
    embedder = FakeEmbedder("model-b")

    result = sync_index(clean_index, embedder, kb, source_version="sha-2")

    assert (result.added, result.removed, result.kept) == (3, 3, 0)
    assert len(embedder.embedded) == 3
