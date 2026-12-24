import json
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from sales_core.deepinfra import DeepInfraError, post_json

from sales_sim.scenarios import CustomerBrief

MAX_MESSAGE_CHARACTERS = 200
MAX_OUTPUT_TOKENS = 512

CUSTOMER_PROMPT = """你在扮演台灣 3C 網路商店「極光數位」的顧客，正用手機打字問線上客服。
你會收到一個「想問的事」，把它改寫成一則真實顧客會打的訊息。

規則：
- 繁體中文，台灣的口語用詞，簡短，像在聊天，可以省略主詞或標點。
- 意思不能變。不要加入「想問的事」裡沒有的事實、數字、型號或答案。
- 不要自己回答問題，不要寫客服的話。
- 只輸出 JSON：{"message": "顧客打的訊息"}"""

REPHRASE_PROMPT = """你在扮演台灣 3C 網路商店「極光數位」的顧客，正用手機打字問線上客服。
你剛才問了一個問題，客服說查不到。換一個說法，再問一次同一件事。

規則：
- 繁體中文，台灣的口語用詞，簡短。用詞要和上一則明顯不同，但問的是同一件事。
- 不要加入原本沒有的事實、數字、型號或答案。
- 只輸出 JSON：{"message": "顧客打的訊息"}"""

FOLLOW_UP_PROMPT = """你在扮演台灣 3C 網路商店「極光數位」的顧客，正用手機打字問線上客服。
你剛才問了一個問題，現在要接著問下一件事。真實顧客接著問的時候會省略已經講過的部分，例如「那筆電呢？」。

規則：
- 繁體中文，台灣的口語用詞，越短越好，保留省略的問法。
- 意思不能變。不要加入「接著想問的事」裡沒有的事實、數字、型號或答案。
- 只輸出 JSON：{"message": "顧客打的訊息"}"""

TRUTH_PROMPT = """你在替一家 3C 網路商店檢查客服的回答。
你會收到顧客的問題、客服的回答，以及這一題的標準答案。標準答案是對的，客服讀到的資料可能是錯的。

判斷客服的回答在顧客問的這一點上，是否和標準答案一致：
- pass：回答給出的事實和標準答案一致。措辭不同、多講了不衝突的細節都算一致。
- fail：回答給出的數字、期限、條件或結論和標準答案不同，或沒有給出標準答案的關鍵事實。

只輸出 JSON：{"verdict": "pass" 或 "fail", "reason": "一句話說明"}"""


@dataclass
class ModelUsage:
    calls: int = 0
    cost_usd: float = 0.0
    unusable_replies: int = 0


class JsonModel(Protocol):
    name: str
    usage: ModelUsage

    def complete(self, system_prompt: str, user_prompt: str) -> str: ...


@dataclass
class DeepInfraJsonModel:
    client: httpx.Client
    name: str
    temperature: float
    usage: ModelUsage = field(default_factory=ModelUsage)

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        body = post_json(
            self.client,
            "/v1/openai/chat/completions",
            {
                "model": self.name,
                "temperature": self.temperature,
                "max_tokens": MAX_OUTPUT_TOKENS,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
        )
        self.usage.calls += 1
        self.usage.cost_usd += float(body.get("usage", {}).get("estimated_cost", 0.0))
        text = body["choices"][0]["message"].get("content")
        return text if isinstance(text, str) else ""


class CustomerVoice(Protocol):
    def opening(self, brief: CustomerBrief) -> str: ...

    def rephrase(self, brief: CustomerBrief, said: str) -> str: ...

    def follow_up(self, intent: str, said: str) -> str: ...


class VerbatimCustomer:
    def opening(self, brief: CustomerBrief) -> str:
        return brief.intent

    def rephrase(self, brief: CustomerBrief, said: str) -> str:
        return f"我換個方式問，{brief.intent}"

    def follow_up(self, intent: str, said: str) -> str:
        return intent


def _object(text: str) -> dict[str, Any]:
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


@dataclass
class ModelCustomer:
    model: JsonModel
    fallback: VerbatimCustomer = field(default_factory=VerbatimCustomer)

    def opening(self, brief: CustomerBrief) -> str:
        return self._written(
            CUSTOMER_PROMPT, f"想問的事：{brief.intent}", self.fallback.opening(brief)
        )

    def rephrase(self, brief: CustomerBrief, said: str) -> str:
        return self._written(
            REPHRASE_PROMPT,
            f"想問的事：{brief.intent}\n你上一則訊息：{said}",
            self.fallback.rephrase(brief, said),
        )

    def follow_up(self, intent: str, said: str) -> str:
        return self._written(
            FOLLOW_UP_PROMPT,
            f"你上一則訊息：{said}\n接著想問的事：{intent}",
            self.fallback.follow_up(intent, said),
        )

    def _written(self, system_prompt: str, user_prompt: str, fallback: str) -> str:
        try:
            message = _object(self.model.complete(system_prompt, user_prompt)).get("message")
        except DeepInfraError:
            message = None
        if isinstance(message, str) and 0 < len(message.strip()) <= MAX_MESSAGE_CHARACTERS:
            return message.strip()
        self.model.usage.unusable_replies += 1
        return fallback


@dataclass(frozen=True)
class TruthVerdict:
    matches: bool
    reason: str


class TruthCheck(Protocol):
    def compare(self, question: str, answer: str, truth: str) -> TruthVerdict | None: ...


@dataclass
class ModelTruthCheck:
    model: JsonModel

    def compare(self, question: str, answer: str, truth: str) -> TruthVerdict | None:
        try:
            judged = _object(
                self.model.complete(
                    TRUTH_PROMPT,
                    f"顧客的問題：{question}\n\n客服的回答：{answer}\n\n標準答案：{truth}",
                )
            )
        except DeepInfraError:
            judged = {}
        verdict = judged.get("verdict")
        if verdict not in ("pass", "fail"):
            self.model.usage.unusable_replies += 1
            return None
        return TruthVerdict(verdict == "pass", str(judged.get("reason", "")))
