import asyncio
import hashlib
import uuid
from collections.abc import AsyncIterator
from dataclasses import asdict, dataclass
from typing import Any, cast

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.base import BaseCheckpointSaver
from langsmith.run_helpers import tracing_context
from sqlalchemy import Engine, select

from sales_core.agent.graph import ANSWER_NODE, AgentGraph, build_agent_graph
from sales_core.agent.outcome import ToolName, TurnOutcome, turn_outcome
from sales_core.agent.prompt import prompt_version
from sales_core.agent.text import to_traditional
from sales_core.agent.tools import AgentTools
from sales_core.db.models import IndexState
from sales_core.deepinfra import BASE_URL
from sales_core.feedback.langsmith import Tracing
from sales_core.settings import Settings

RUN_NAME = "sales_agent_turn"
MODEL_STEP_LIMIT = 8


@dataclass(frozen=True)
class TurnRequest:
    run_id: uuid.UUID
    thread_id: str
    user_id: str
    message: str


@dataclass(frozen=True)
class TraceMetadata:
    thread_id: str
    tenant_id: str
    user_id: str
    app_version: str
    prompt_version: str
    index_version: int


@dataclass(frozen=True)
class AnswerToken:
    text: str


@dataclass(frozen=True)
class ToolStarted:
    name: ToolName


type TurnEvent = AnswerToken | ToolStarted | TurnOutcome


def hashed_user_id(identifier: str, salt: str) -> str:
    return hashlib.blake2b(
        identifier.encode("utf-8"), key=salt.encode("utf-8")[:64], digest_size=16
    ).hexdigest()


def make_chat_model(settings: Settings) -> BaseChatModel:
    if settings.deepinfra_api_key is None:
        raise ValueError("DEEPINFRA_API_KEY is not set")
    return ChatOpenAI(
        base_url=f"{BASE_URL}/v1/openai",
        api_key=settings.deepinfra_api_key,
        model=settings.chat_model,
        temperature=0,
        timeout=60,
        max_retries=3,
    )


class Agent:
    def __init__(
        self,
        *,
        engine: Engine,
        graph: AgentGraph,
        tenant_id: str,
        app_version: str,
        prompt_version: str,
        tracing: Tracing | None,
    ) -> None:
        self._engine = engine
        self._graph = graph
        self._tenant_id = tenant_id
        self._app_version = app_version
        self._prompt_version = prompt_version
        self._tracing = tracing

    @classmethod
    def build(
        cls,
        *,
        settings: Settings,
        engine: Engine,
        model: BaseChatModel,
        tools: AgentTools,
        checkpointer: BaseCheckpointSaver[Any],
        tracing: Tracing | None,
    ) -> "Agent":
        langchain_tools = tools.as_langchain_tools()
        return cls(
            engine=engine,
            graph=build_agent_graph(model, langchain_tools, checkpointer),
            tenant_id=settings.tenant_id,
            app_version=settings.app_version,
            prompt_version=prompt_version(langchain_tools),
            tracing=tracing,
        )

    def run(self, request: TurnRequest) -> TurnOutcome:
        config = self._config(request)
        with tracing_context(enabled=self._tracing is not None):
            state = self._graph.invoke({"messages": [HumanMessage(request.message)]}, config)
        return turn_outcome(state["messages"], state["abstained"])

    async def astream(self, request: TurnRequest) -> AsyncIterator[TurnEvent]:
        config = await asyncio.to_thread(self._config, request)
        async for item in self._graph.astream(
            {"messages": [HumanMessage(request.message)]},
            config,
            stream_mode=["messages", "updates"],
        ):
            mode, payload = cast(tuple[str, Any], item)
            if mode == "messages":
                chunk, metadata = payload
                if (
                    metadata.get("langgraph_node") == ANSWER_NODE
                    and isinstance(chunk, AIMessageChunk)
                    and chunk.text
                ):
                    yield AnswerToken(to_traditional(str(chunk.text)))
            elif ANSWER_NODE in payload:
                reply = payload[ANSWER_NODE]["messages"][-1]
                assert isinstance(reply, AIMessage), "the answer node returns a model reply"
                for call in reply.tool_calls:
                    if call["name"] in ToolName:
                        yield ToolStarted(ToolName(call["name"]))
        state = await self._graph.aget_state(config)
        yield turn_outcome(state.values["messages"], state.values["abstained"])

    def _config(self, request: TurnRequest) -> RunnableConfig:
        metadata = TraceMetadata(
            thread_id=request.thread_id,
            tenant_id=self._tenant_id,
            user_id=request.user_id,
            app_version=self._app_version,
            prompt_version=self._prompt_version,
            index_version=self._index_version(),
        )
        return RunnableConfig(
            run_id=request.run_id,
            run_name=RUN_NAME,
            configurable={"thread_id": request.thread_id},
            metadata=asdict(metadata),
            callbacks=self._tracing.callbacks() if self._tracing else None,
            recursion_limit=MODEL_STEP_LIMIT * 2 + 1,
        )

    def _index_version(self) -> int:
        with self._engine.connect() as connection:
            return connection.execute(select(IndexState.index_version)).scalar_one()
