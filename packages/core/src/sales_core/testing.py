import json
import uuid
from collections.abc import Iterator, Sequence
from typing import Any

from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field

from sales_core.db.models import EMBEDDING_DIMENSIONS
from sales_core.detection.task import JudgeTask
from sales_core.feedback.signals import ReviewFlag, Signal, SignalKey
from sales_core.judging.judges import JUDGES, Completion


def direction(*weights: float) -> list[float]:
    vector = [0.0] * EMBEDDING_DIMENSIONS
    vector[: len(weights)] = weights
    return vector


class VectorsByText:
    model = "fake-embedding-model"

    def __init__(self, vectors: dict[str, list[float]], default: list[float]) -> None:
        self._vectors = vectors
        self._default = default

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vectors.get(text, self._default) for text in texts]


class ScoresByContent:
    def __init__(self, scores: dict[str, float]) -> None:
        self._scores = scores

    def score(self, query: str, documents: Sequence[str]) -> list[float]:
        return [self._scores.get(document, 0.0) for document in documents]


class RecordingFeedbackSink:
    def __init__(self) -> None:
        self.written: list[tuple[uuid.UUID, Signal]] = []

    def write(self, run_id: uuid.UUID, signal: Signal) -> None:
        self.written.append((run_id, signal))

    def flag(self, run_id: uuid.UUID, flag: ReviewFlag) -> None:
        self.written.append((run_id, flag.as_signal()))

    def for_run(self, run_id: uuid.UUID) -> list[Signal]:
        return [signal for written_run_id, signal in self.written if written_run_id == run_id]


class RecordingReviewQueue:
    def __init__(self) -> None:
        self.added: list[uuid.UUID] = []
        self.failures_before_success = 0

    def add(self, run_id: uuid.UUID) -> None:
        if self.failures_before_success > 0:
            self.failures_before_success -= 1
            raise ConnectionError("the review queue is unreachable")
        self.added.append(run_id)


class RecordingDetectionJobs:
    def __init__(self) -> None:
        self.judge_tasks: list[JudgeTask] = []
        self.review_requests: list[uuid.UUID] = []

    def judge(self, task: JudgeTask) -> None:
        self.judge_tasks.append(task)

    def request_review(self, run_id: uuid.UUID) -> None:
        self.review_requests.append(run_id)


class ScriptedJudgeModel:
    name = "scripted-judge"

    def __init__(self, **replies: str | list[str]) -> None:
        self._replies = {
            SignalKey(key): [reply] if isinstance(reply, str) else list(reply)
            for key, reply in replies.items()
        }
        self.calls: list[SignalKey] = []
        self.user_prompts: dict[SignalKey, str] = {}

    def complete(self, system_prompt: str, user_prompt: str) -> Completion:
        key = next(judge.key for judge in JUDGES if judge.system_prompt == system_prompt)
        self.calls.append(key)
        self.user_prompts[key] = user_prompt
        replies = self._replies.get(key, [PASS])
        return Completion(text=replies.pop(0) if len(replies) > 1 else replies[0], cost_usd=0.0)


PASS = '{"reason": "符合條件。", "verdict": "pass"}'


def fail(reason: str) -> str:
    return json.dumps({"reason": reason, "verdict": "fail"}, ensure_ascii=False)


def tool_call_reply(tool: str, /, **arguments: Any) -> AIMessage:
    return AIMessage(
        content="", tool_calls=[{"name": tool, "args": arguments, "id": f"call_{uuid.uuid4().hex}"}]
    )


class ScriptedChatModel(BaseChatModel):
    replies: list[AIMessage]
    verdicts: list[bool] = Field(default_factory=list)
    prompts: list[list[BaseMessage]] = Field(default_factory=list)
    run_metadata: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools: Any, **kwargs: Any) -> Runnable[Any, AIMessage]:
        return self

    def _next_reply(
        self,
        messages: list[BaseMessage],
        run_manager: CallbackManagerForLLMRun | None,
        kwargs: dict[str, Any],
    ) -> AIMessage:
        if run_manager is not None:
            self.run_metadata.append(dict(run_manager.metadata))
        if "response_format" in kwargs:
            abstained = self.verdicts.pop(0) if self.verdicts else False
            return AIMessage(content='{"abstained": true}' if abstained else '{"abstained": false}')
        self.prompts.append(list(messages))
        if not self.replies:
            raise AssertionError("the model was called more times than the script has replies")
        return self.replies.pop(0)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(
            generations=[ChatGeneration(message=self._next_reply(messages, run_manager, kwargs))]
        )

    def _stream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> Iterator[ChatGenerationChunk]:
        reply = self._next_reply(messages, run_manager, kwargs)
        for character in str(reply.text):
            yield ChatGenerationChunk(message=AIMessageChunk(content=character))
        if reply.tool_calls:
            yield ChatGenerationChunk(
                message=AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        {
                            "name": call["name"],
                            "args": json.dumps(call["args"], ensure_ascii=False),
                            "id": call["id"],
                            "index": index,
                        }
                        for index, call in enumerate(reply.tool_calls)
                    ],
                )
            )
