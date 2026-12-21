import hashlib
import json
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from sales_core.db.models import QaEntry, SourceType

INDEX_FORMAT_VERSION = 1
MAX_SECTION_CHARACTERS = 800
_HEADING = re.compile(r"^## +(.+)$", re.MULTILINE)


@dataclass(frozen=True)
class ChunkDraft:
    doc_id: str
    source_type: SourceType
    tenant_id: str | None
    embedded_text: str
    content: str


@dataclass(frozen=True)
class PlannedChunk:
    chunk_id: str
    content_hash: str
    ordinal: int
    draft: ChunkDraft


def _pack_paragraphs(body: str) -> list[str]:
    pieces: list[str] = []
    current = ""
    for paragraph in (p.strip() for p in re.split(r"\n\s*\n", body)):
        if not paragraph:
            continue
        candidate = f"{current}\n\n{paragraph}" if current else paragraph
        if current and len(candidate) > MAX_SECTION_CHARACTERS:
            pieces.append(current)
            current = paragraph
        else:
            current = candidate
    if current:
        pieces.append(current)
    return pieces


def chunk_markdown(doc_id: str, text: str) -> list[ChunkDraft]:
    lines = text.strip().splitlines()
    if not lines or not lines[0].startswith("# "):
        raise ValueError(f"{doc_id} must start with a level-one title")
    title = lines[0][2:].strip()
    remainder = "\n".join(lines[1:])
    parts = _HEADING.split(remainder)
    sections = [(None, parts[0]), *zip(parts[1::2], parts[2::2], strict=True)]

    drafts: list[ChunkDraft] = []
    for heading, body in sections:
        label = f"{title}｜{heading.strip()}" if heading else title
        for piece in _pack_paragraphs(body):
            text_with_context = f"{label}\n{piece}"
            drafts.append(
                ChunkDraft(
                    doc_id=doc_id,
                    source_type=SourceType.DOC,
                    tenant_id=None,
                    embedded_text=text_with_context,
                    content=text_with_context,
                )
            )
    return drafts


def qa_doc_id(entry: QaEntry) -> str:
    return f"qa/{entry.id}"


def qa_drafts(entry: QaEntry) -> list[ChunkDraft]:
    content = f"問：{entry.question_variants[0]}\n答：{entry.answer}"
    return [
        ChunkDraft(
            doc_id=qa_doc_id(entry),
            source_type=SourceType.QA,
            tenant_id=entry.tenant_id,
            embedded_text=variant,
            content=content,
        )
        for variant in dict.fromkeys(entry.question_variants)
    ]


def kb_drafts(kb_dir: Path) -> list[ChunkDraft]:
    drafts: list[ChunkDraft] = []
    for path in sorted(kb_dir.rglob("*.md")):
        doc_id = f"{kb_dir.name}/{path.relative_to(kb_dir).as_posix()}"
        drafts.extend(chunk_markdown(doc_id, path.read_text(encoding="utf-8")))
    return drafts


def _digest(*parts: object) -> str:
    encoded = json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def plan_chunks(drafts: Iterable[ChunkDraft], embedding_model: str) -> list[PlannedChunk]:
    seen: Counter[tuple[str, str]] = Counter()
    ordinals: Counter[str] = Counter()
    planned: list[PlannedChunk] = []
    for draft in drafts:
        content_hash = _digest(
            INDEX_FORMAT_VERSION,
            embedding_model,
            draft.source_type.value,
            draft.tenant_id,
            draft.embedded_text,
            draft.content,
        )
        occurrence = seen[(draft.doc_id, content_hash)]
        seen[(draft.doc_id, content_hash)] += 1
        planned.append(
            PlannedChunk(
                chunk_id=_digest(draft.doc_id, content_hash, occurrence)[:32],
                content_hash=content_hash,
                ordinal=ordinals[draft.doc_id],
                draft=draft,
            )
        )
        ordinals[draft.doc_id] += 1
    return planned
