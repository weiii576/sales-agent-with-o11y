from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict

REPO_ROOT = Path(__file__).resolve().parents[1]
MANIFEST = REPO_ROOT / "sim" / "planted_failures.yaml"


class ContentError(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    doc_id: str
    question: str
    kb_says: str
    truth: str


class KnowledgeGap(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    question: str
    truth: str


class PlantedFailures(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content_errors: list[ContentError]
    knowledge_gaps: list[KnowledgeGap]

    @property
    def ids(self) -> list[str]:
        return [error.id for error in self.content_errors] + [gap.id for gap in self.knowledge_gaps]


def load_planted(manifest: Path = MANIFEST) -> PlantedFailures:
    return PlantedFailures.model_validate(yaml.safe_load(manifest.read_text(encoding="utf-8")))


def still_planted(error: ContentError, repo_root: Path = REPO_ROOT) -> bool:
    return error.kb_says in (repo_root / error.doc_id).read_text(encoding="utf-8")
