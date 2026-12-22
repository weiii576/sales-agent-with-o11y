import httpx

from sales_core.deepinfra import post_json
from sales_core.judging.judges import Completion, JudgeOutputError

MAX_OUTPUT_TOKENS = 1024


class DeepInfraJudgeModel:
    def __init__(self, client: httpx.Client, model: str) -> None:
        self._client = client
        self._model = model

    @property
    def name(self) -> str:
        return self._model

    def complete(self, system_prompt: str, user_prompt: str) -> Completion:
        body = post_json(
            self._client,
            "/v1/openai/chat/completions",
            {
                "model": self._model,
                "temperature": 0,
                "max_tokens": MAX_OUTPUT_TOKENS,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            },
        )
        text = body["choices"][0]["message"].get("content")
        if not isinstance(text, str):
            raise JudgeOutputError(f"{self._model} returned no text")
        return Completion(text=text, cost_usd=float(body["usage"].get("estimated_cost", 0.0)))
