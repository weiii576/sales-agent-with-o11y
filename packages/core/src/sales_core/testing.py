import json
import uuid
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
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
from sales_core.fixes.forge import Issue, PullRequest, PullRequestState
from sales_core.fixes.reviews import FixStatus, RecordedReview, ReviewBatch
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
        self.cases_to_advance: list[uuid.UUID] = []

    def judge(self, task: JudgeTask) -> None:
        self.judge_tasks.append(task)

    def request_review(self, run_id: uuid.UUID) -> None:
        self.review_requests.append(run_id)

    def advance_case(self, run_id: uuid.UUID) -> None:
        self.cases_to_advance.append(run_id)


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


class ScriptedJsonModel:
    name = "scripted-json-model"

    def __init__(self, replies: Mapping[str, str | list[str]]) -> None:
        self._replies = {
            system_prompt: [reply] if isinstance(reply, str) else list(reply)
            for system_prompt, reply in replies.items()
        }
        self.user_prompts: dict[str, list[str]] = {}

    def complete(self, system_prompt: str, user_prompt: str) -> Completion:
        self.user_prompts.setdefault(system_prompt, []).append(user_prompt)
        replies = self._replies.get(system_prompt)
        if not replies:
            raise AssertionError("the model was asked something the script does not answer")
        return Completion(text=replies.pop(0) if len(replies) > 1 else replies[0], cost_usd=0.0)

    def calls(self, system_prompt: str) -> int:
        return len(self.user_prompts.get(system_prompt, []))


@dataclass
class OpenedPullRequest:
    branch: str
    title: str
    body: str
    files: dict[str, str]
    state: PullRequestState = PullRequestState.OPEN
    merged_at: datetime | None = None

    @property
    def url(self) -> str:
        return f"https://forge.test/pull/{self.branch}"


@dataclass
class OpenedIssue:
    title: str
    body: str
    number: int

    @property
    def url(self) -> str:
        return f"https://forge.test/issues/{self.number}"


@dataclass
class LocalForge:
    root: Path
    pull_requests: dict[str, OpenedPullRequest] = field(default_factory=dict)
    issues: list[OpenedIssue] = field(default_factory=list)
    unreachable: bool = False

    def read_file(self, path: str) -> str | None:
        self._reach()
        target = self.root / path
        return target.read_text(encoding="utf-8") if target.is_file() else None

    def pull_request_for(self, branch: str) -> PullRequest | None:
        self._reach()
        opened = self.pull_requests.get(branch)
        return None if opened is None else PullRequest(opened.url, opened.state, opened.merged_at)

    def open_pull_request(
        self, branch: str, title: str, body: str, files: Mapping[str, str]
    ) -> PullRequest:
        self._reach()
        if branch in self.pull_requests:
            raise AssertionError(f"a second pull request was opened for {branch}")
        opened = OpenedPullRequest(branch, title, body, dict(files))
        self.pull_requests[branch] = opened
        return PullRequest(opened.url, opened.state)

    def issue_for(self, marker: str) -> Issue | None:
        self._reach()
        return next((Issue(issue.url) for issue in self.issues if marker in issue.body), None)

    def open_issue(self, title: str, body: str) -> Issue:
        self._reach()
        opened = OpenedIssue(title, body, len(self.issues) + 1)
        self.issues.append(opened)
        return Issue(opened.url)

    def merge(self, branch: str) -> None:
        opened = self.pull_requests[branch]
        for path, content in opened.files.items():
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding="utf-8")
        opened.state = PullRequestState.MERGED
        opened.merged_at = datetime.now(UTC)

    def close(self, branch: str) -> None:
        self.pull_requests[branch].state = PullRequestState.CLOSED

    def _reach(self) -> None:
        if self.unreachable:
            raise ConnectionError("the forge is unreachable")


@dataclass
class ScriptedReviews:
    batch: ReviewBatch = field(default_factory=lambda: ReviewBatch((), ()))
    reported: list[tuple[uuid.UUID, int, FixStatus, str | None]] = field(default_factory=list)
    mirrored: list[RecordedReview] = field(default_factory=list)
    report_failures: int = 0
    mirror_failures: int = 0
    unreachable: bool = False

    def reviews(self) -> ReviewBatch:
        if self.unreachable:
            raise ConnectionError("LangSmith is unreachable")
        return self.batch

    def trace_url(self, run_id: uuid.UUID) -> str:
        return f"https://langsmith.test/trace/{run_id}"

    def mirror(self, review: RecordedReview) -> None:
        if self.mirror_failures > 0:
            self.mirror_failures -= 1
            raise ConnectionError("LangSmith is unreachable")
        self.mirrored.append(review)

    def report(
        self, run_id: uuid.UUID, revision: int, status: FixStatus, detail: str | None
    ) -> None:
        if self.report_failures > 0:
            self.report_failures -= 1
            raise ConnectionError("LangSmith is unreachable")
        self.reported.append((run_id, revision, status, detail))

    def statuses(self, run_id: uuid.UUID) -> list[FixStatus]:
        return [status for reported, _, status, _ in self.reported if reported == run_id]
