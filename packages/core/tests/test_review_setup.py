import uuid
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any, cast

from langsmith import Client
from sales_core.feedback.langsmith import Tracing, find_queue_id
from sales_core.feedback.review_setup import (
    FEEDBACK_CONFIGS,
    REVIEW_INSTRUCTIONS,
    REVIEW_RUBRIC,
    Change,
    QueueSpec,
    ensure_feedback_config,
    ensure_queue,
)

SPEC = QueueSpec("待審核", "說明", REVIEW_INSTRUCTIONS, REVIEW_RUBRIC)


@dataclass
class FakeLangSmith:
    configs: dict[str, Any] = field(default_factory=dict)
    queues: dict[uuid.UUID, SimpleNamespace] = field(default_factory=dict)
    writes: list[str] = field(default_factory=list)

    def list_feedback_configs(self, *, feedback_key: list[str]) -> list[SimpleNamespace]:
        return [
            SimpleNamespace(id=uuid.uuid5(uuid.NAMESPACE_OID, key), feedback_config=config)
            for key, config in self.configs.items()
            if key in feedback_key
        ]

    def create_feedback_config(self, key: str, *, feedback_config: Any) -> None:
        self.writes.append(f"create config {key}")
        self.configs[key] = {**feedback_config, "min": None, "max": None}

    def update_feedback_config(self, key: str, *, feedback_config: Any, config_id: Any) -> None:
        self.writes.append(f"update config {key}")
        self.configs[key] = feedback_config

    def list_annotation_queues(self, *, name: str) -> list[SimpleNamespace]:
        return [queue for queue in self.queues.values() if name in queue.name]

    def create_annotation_queue(self, *, name: str, **details: Any) -> None:
        self.writes.append(f"create queue {name}")
        queue_id = uuid.uuid4()
        self.queues[queue_id] = SimpleNamespace(id=queue_id, name=name, **self._stored(details))

    def read_annotation_queue(self, queue_id: uuid.UUID) -> SimpleNamespace:
        return self.queues[queue_id]

    def update_annotation_queue(self, queue_id: uuid.UUID, **details: Any) -> None:
        self.writes.append(f"update queue {self.queues[queue_id].name}")
        self.queues[queue_id].__dict__.update(self._stored(details))

    @staticmethod
    def _stored(details: dict[str, Any]) -> dict[str, Any]:
        items = [
            {**item, "score_descriptions": {}, "feedback_config_id": uuid.uuid4()}
            for item in details["rubric_items"]
        ]
        return {**details, "rubric_items": items}


def _tracing(fake: FakeLangSmith) -> Tracing:
    return Tracing(client=cast(Client, fake), project_name="test", project_id=uuid.uuid4())


def _apply(fake: FakeLangSmith) -> list[Change]:
    client = cast(Client, fake)
    changes = [
        ensure_feedback_config(client, key, config) for key, config in FEEDBACK_CONFIGS.items()
    ]
    return [*changes, ensure_queue(client, find_queue_id(_tracing(fake), SPEC.name), SPEC)]


def test_first_run_creates_the_feedback_keys_and_the_queue() -> None:
    fake = FakeLangSmith()

    assert _apply(fake) == [Change.CREATED] * 6
    [queue] = fake.queues.values()
    assert queue.name == "待審核"
    assert queue.rubric_instructions == REVIEW_INSTRUCTIONS


def test_second_run_changes_nothing() -> None:
    fake = FakeLangSmith()
    _apply(fake)
    fake.writes.clear()

    assert _apply(fake) == [Change.UNCHANGED] * 6
    assert fake.writes == []
    assert len(fake.queues) == 1


def test_rubric_lists_the_four_keys_in_review_order_with_the_required_ones() -> None:
    assert [item["feedback_key"] for item in REVIEW_RUBRIC] == [
        "is_wrong",
        "failure_type",
        "correction",
        "expected_doc",
    ]
    assert REVIEW_RUBRIC[0]["is_required"] is True
    assert REVIEW_RUBRIC[1]["required_if"] == {
        "join": "all",
        "rules": [{"key": "is_wrong", "op": "is", "values": [1]}],
    }
    assert set(REVIEW_RUBRIC[1]["value_descriptions"] or {}) == {"A", "B", "C", "D", "E"}
    labels = [
        category["label"] for category in FEEDBACK_CONFIGS["failure_type"]["categories"] or []
    ]
    assert labels == ["A", "B", "C", "D", "E"]


def test_rubric_edited_by_hand_is_put_back() -> None:
    fake = FakeLangSmith()
    _apply(fake)
    [queue] = fake.queues.values()
    queue.rubric_items = queue.rubric_items[:1]
    fake.writes.clear()

    assert _apply(fake)[-1] is Change.UPDATED
    assert fake.writes == ["update queue 待審核"]
    assert [item["feedback_key"] for item in queue.rubric_items] == [
        "is_wrong",
        "failure_type",
        "correction",
        "expected_doc",
    ]


def test_key_that_feedback_already_created_as_a_number_becomes_its_review_type() -> None:
    fake = FakeLangSmith(configs={"correction": {"type": "continuous", "min": None, "max": None}})

    change = ensure_feedback_config(
        cast(Client, fake), "correction", FEEDBACK_CONFIGS["correction"]
    )

    assert change is Change.UPDATED
    assert fake.configs["correction"]["type"] == "freeform"


def test_queue_whose_name_only_contains_the_wanted_name_is_not_reused() -> None:
    fake = FakeLangSmith()
    other = uuid.uuid4()
    fake.queues[other] = SimpleNamespace(id=other, name="待審核（舊）")

    assert find_queue_id(_tracing(fake), "待審核") is None
