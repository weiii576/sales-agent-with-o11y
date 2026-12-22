import enum
import uuid
from dataclasses import dataclass
from typing import Any

from langsmith import Client
from langsmith.schemas import AnnotationQueueRubricItem, FeedbackConfig

from sales_core.feedback.langsmith import connect_tracing, find_queue_id
from sales_core.settings import Settings

IS_WRONG = "is_wrong"
FAILURE_TYPE = "failure_type"
CORRECTION = "correction"
EXPECTED_DOC = "expected_doc"
KB_FIX_STATUS = "kb_fix_status"
KB_FIX_STATUSES = ("proposed", "approved", "indexed", "verified", "returned", "ticketed")

FAILURE_TYPES: dict[str, str] = {
    "A": "知識缺口：知識庫沒有這個資訊，要新增一筆問答。",
    "B": "內容錯誤：有撈到，但文件本身寫錯或過時，要修改原文件。",
    "C": "檢索沒撈到：知識庫有這個資訊，但沒有被撈出來，要改切塊、查詢改寫或補問法變體。",
    "D": "生成錯誤：撈到的內容正確，模型仍然答錯，要改 prompt 或模型。",
    "E": "超出範圍：這題本來就該拒答，要改 prompt 或護欄。",
}

FEEDBACK_CONFIGS: dict[str, FeedbackConfig] = {
    IS_WRONG: {
        "type": "categorical",
        "categories": [{"value": 1, "label": "是"}, {"value": 0, "label": "否"}],
    },
    FAILURE_TYPE: {
        "type": "categorical",
        "categories": [
            {"value": number, "label": label} for number, label in enumerate(FAILURE_TYPES, start=1)
        ],
    },
    CORRECTION: {"type": "freeform"},
    EXPECTED_DOC: {"type": "freeform"},
    KB_FIX_STATUS: {
        "type": "categorical",
        "categories": [
            {"value": number, "label": label} for number, label in enumerate(KB_FIX_STATUSES)
        ],
    },
}

REVIEW_RUBRIC: list[AnnotationQueueRubricItem] = [
    {
        "feedback_key": IS_WRONG,
        "description": "答案真的錯誤或不足嗎？",
        "value_descriptions": {
            "是": "答案錯誤或不足。",
            "否": "答案沒有問題，是評審誤判或使用者誤按。到此結束，不必填其他欄位。",
        },
        "is_required": True,
    },
    {
        "feedback_key": FAILURE_TYPE,
        "description": "失敗類型。is_wrong 為「是」時必填，依說明裡的判定順序決定。",
        "value_descriptions": FAILURE_TYPES,
        "is_required": False,
        "required_if": {"join": "all", "rules": [{"key": IS_WRONG, "op": "is", "values": [1]}]},
    },
    {
        "feedback_key": CORRECTION,
        "description": "正確答案。A 類會用它起草問答，B 類會用它修正文件。",
        "is_required": False,
    },
    {
        "feedback_key": EXPECTED_DOC,
        "description": "選填。應該被撈到的文件 ID，例如 kb/policies/warranty-earphones.md。",
        "is_required": False,
    },
]

REVIEW_INSTRUCTIONS = """每一筆是一輪顧客對話。先看顧客的問題、工具撈到的段落與答案，再看 feedback 裡 `needs_review` 的 comment，上面寫了這一筆被送審的原因。三個 LLM 評審的分數（`context_sufficiency`、`groundedness`、`answer_relevance`）與理由是初步診斷，不是結論。

## 判定順序

1. 答案真的錯或不足嗎？不是就把 `is_wrong` 標「否」，結束。這一筆同時是評審誤判的校準資料。
2. 這題該回答嗎？不該就是 E。
3. 檢索片段裡有回答所需的資訊嗎？沒有就跳到第 5 步。
4. 片段裡的資訊正確嗎？不正確是 B，正確是 D。
5. 知識庫其他地方有這個資訊嗎？有是 C，沒有是 A。

## 失敗類型

| 類型 | 現象 | 修法 | 改知識庫 |
| --- | --- | --- | --- |
| A 知識缺口 | 知識庫沒有這個資訊 | 新增一筆問答 | 是，新增 |
| B 內容錯誤 | 撈到了，但文件本身錯誤或過時 | 修改原文件 | 是，修改 |
| C 檢索沒撈到 | 知識庫有，但沒被撈出來 | 改切塊、查詢改寫，或補問法變體 | 否 |
| D 生成錯誤 | 撈對了，模型仍答錯 | 改 prompt 或模型 | 否 |
| E 超出範圍 | 這題本來就該拒答 | 改 prompt 或護欄 | 否 |

不分類就把正確答案塞進知識庫，C 類會造成重複內容，B 類會讓新舊內容互相矛盾。

## 欄位

- `is_wrong`：必填。
- `failure_type`：`is_wrong` 為「是」時必填。
- `correction`：正確答案。
- `expected_doc`：選填，應該被撈到的文件 ID。

## 評審看不到的錯

知識庫本身寫錯時，答案忠實引用了錯誤內容，三個評審都會通過。這類案例只會因為使用者倒讚、重問、轉真人，或隨機抽查而出現在這裡。看到三項都通過的案例時，要對照事實判斷，不要因為評審通過就標「否」。"""

REVIEW_DESCRIPTION = "needs_review = 1 的對話輪次，由 worker 加入。"
ERROR_DESCRIPTION = "執行失敗的 run，用來排查程式問題，不走知識庫修正流程。沒有 rubric。"


class Change(enum.StrEnum):
    CREATED = "created"
    UPDATED = "updated"
    UNCHANGED = "unchanged"


@dataclass(frozen=True)
class QueueSpec:
    name: str
    description: str
    instructions: str | None
    rubric: list[AnnotationQueueRubricItem]


def _config_shape(config: FeedbackConfig) -> dict[str, Any]:
    return {
        "type": config["type"],
        "categories": [
            (float(category["value"]), category.get("label"))
            for category in config.get("categories") or []
        ],
    }


def _rubric_shape(items: list[AnnotationQueueRubricItem] | None) -> list[dict[str, Any]]:
    return [
        {
            "feedback_key": item["feedback_key"],
            "description": item.get("description"),
            "value_descriptions": item.get("value_descriptions") or {},
            "is_required": bool(item.get("is_required")),
            "required_if": item.get("required_if"),
        }
        for item in items or []
    ]


def ensure_feedback_config(client: Client, key: str, desired: FeedbackConfig) -> Change:
    existing = list(client.list_feedback_configs(feedback_key=[key]))
    if not existing:
        client.create_feedback_config(key, feedback_config=desired)
        return Change.CREATED
    if _config_shape(existing[0].feedback_config) == _config_shape(desired):
        return Change.UNCHANGED
    client.update_feedback_config(key, feedback_config=desired, config_id=existing[0].id)
    return Change.UPDATED


def ensure_queue(client: Client, queue_id: uuid.UUID | None, spec: QueueSpec) -> Change:
    if queue_id is None:
        client.create_annotation_queue(
            name=spec.name,
            description=spec.description,
            rubric_instructions=spec.instructions,
            rubric_items=spec.rubric,
        )
        return Change.CREATED
    current = client.read_annotation_queue(queue_id)
    if (
        current.description == spec.description
        and (current.rubric_instructions or None) == spec.instructions
        and _rubric_shape(current.rubric_items) == _rubric_shape(spec.rubric)
    ):
        return Change.UNCHANGED
    client.update_annotation_queue(
        queue_id,
        description=spec.description,
        rubric_instructions=spec.instructions,
        rubric_items=spec.rubric,
    )
    return Change.UPDATED


def queue_specs(settings: Settings) -> list[QueueSpec]:
    return [
        QueueSpec(
            settings.review_queue_name, REVIEW_DESCRIPTION, REVIEW_INSTRUCTIONS, REVIEW_RUBRIC
        ),
        QueueSpec(settings.error_queue_name, ERROR_DESCRIPTION, None, []),
    ]


def main() -> None:
    settings = Settings()
    tracing = connect_tracing(settings)
    if tracing is None:
        print("LANGSMITH_API_KEY is not set, there is nothing to set up")
        return
    for key, config in FEEDBACK_CONFIGS.items():
        print(f"feedback config {key}: {ensure_feedback_config(tracing.client, key, config)}")
    for spec in queue_specs(settings):
        change = ensure_queue(tracing.client, find_queue_id(tracing, spec.name), spec)
        print(f"annotation queue {spec.name}: {change}")


if __name__ == "__main__":
    main()
