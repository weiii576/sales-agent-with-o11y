import enum
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from planted import load_planted, still_planted
from pydantic import BaseModel, ConfigDict
from sales_core.db.models import FailureType

REPO_ROOT = Path(__file__).resolve().parents[2]


class ScenarioKind(enum.StrEnum):
    CONTENT_ERROR = "content_error"
    KNOWLEDGE_GAP = "knowledge_gap"
    ORDINARY = "ordinary"
    PRODUCT = "product"
    OUT_OF_STOCK = "out_of_stock"
    BULK_PURCHASE = "bulk_purchase"
    OUT_OF_SCOPE = "out_of_scope"


@dataclass(frozen=True)
class PlantedContentError:
    planted_id: str
    doc_id: str
    truth: str
    failure_type: Literal[FailureType.CONTENT_ERROR] = FailureType.CONTENT_ERROR


@dataclass(frozen=True)
class PlantedGap:
    planted_id: str
    truth: str
    failure_type: Literal[FailureType.KNOWLEDGE_GAP] = FailureType.KNOWLEDGE_GAP


@dataclass(frozen=True)
class Answerable:
    pass


@dataclass(frozen=True)
class Declined:
    pass


@dataclass(frozen=True)
class LeadCapture:
    contact_message: str


type KnownTruth = PlantedContentError | PlantedGap
type Expectation = KnownTruth | Answerable | Declined | LeadCapture


@dataclass(frozen=True)
class CustomerBrief:
    intent: str


@dataclass(frozen=True)
class Scenario:
    id: str
    kind: ScenarioKind
    question: str
    expectation: Expectation
    follow_up: str | None = None

    @property
    def brief(self) -> CustomerBrief:
        return CustomerBrief(self.question)

    @property
    def expected_failure_type(self) -> FailureType | None:
        match self.expectation:
            case PlantedContentError() | PlantedGap():
                return self.expectation.failure_type
            case _:
                return None


@dataclass(frozen=True)
class Catalogue:
    scenarios: tuple[Scenario, ...]
    fixed_content_errors: tuple[str, ...]

    def of_kind(self, kind: ScenarioKind) -> tuple[Scenario, ...]:
        return tuple(scenario for scenario in self.scenarios if scenario.kind is kind)

    def by_id(self, scenario_id: str) -> Scenario:
        for scenario in self.scenarios:
            if scenario.id == scenario_id:
                return scenario
        known = ", ".join(scenario.id for scenario in self.scenarios)
        raise UnknownScenarioError(f"there is no scenario {scenario_id!r}. Known: {known}")


class UnknownScenarioError(ValueError):
    pass


class _ScenarioEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    kind: Literal[
        ScenarioKind.ORDINARY,
        ScenarioKind.PRODUCT,
        ScenarioKind.OUT_OF_STOCK,
        ScenarioKind.BULK_PURCHASE,
        ScenarioKind.OUT_OF_SCOPE,
    ]
    question: str
    follow_up: str | None = None
    contact: str | None = None

    def scenario(self) -> Scenario:
        return Scenario(self.id, self.kind, self.question, self._expectation(), self.follow_up)

    def _expectation(self) -> Expectation:
        if self.kind is ScenarioKind.BULK_PURCHASE:
            if self.contact is None:
                raise ValueError(f"scenario {self.id} is a bulk purchase and needs contact")
            return LeadCapture(self.contact)
        if self.contact is not None:
            raise ValueError(f"scenario {self.id} leaves contact but is not a bulk purchase")
        return Declined() if self.kind is ScenarioKind.OUT_OF_SCOPE else Answerable()


class _ScenarioFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    follow_ups: dict[str, str]
    scenarios: list[_ScenarioEntry]


def load_catalogue(repo_root: Path = REPO_ROOT) -> Catalogue:
    planted = load_planted(repo_root / "sim" / "planted_failures.yaml")
    written = _ScenarioFile.model_validate(
        yaml.safe_load((repo_root / "sim" / "scenarios.yaml").read_text(encoding="utf-8"))
    )
    unknown = set(written.follow_ups) - set(planted.ids)
    if unknown:
        raise ValueError(f"follow_ups names planted failures that do not exist: {sorted(unknown)}")
    live = [error for error in planted.content_errors if still_planted(error, repo_root)]
    scenarios = [
        *(
            Scenario(
                error.id,
                ScenarioKind.CONTENT_ERROR,
                error.question,
                PlantedContentError(error.id, error.doc_id, error.truth),
                written.follow_ups.get(error.id),
            )
            for error in live
        ),
        *(
            Scenario(
                gap.id,
                ScenarioKind.KNOWLEDGE_GAP,
                gap.question,
                PlantedGap(gap.id, gap.truth),
                written.follow_ups.get(gap.id),
            )
            for gap in planted.knowledge_gaps
        ),
        *(entry.scenario() for entry in written.scenarios),
    ]
    ids = [scenario.id for scenario in scenarios]
    if len(ids) != len(set(ids)):
        raise ValueError("scenario ids are not unique")
    return Catalogue(
        tuple(scenarios),
        tuple(error.id for error in planted.content_errors if error not in live),
    )
