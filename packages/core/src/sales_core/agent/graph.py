from collections.abc import Sequence
from typing import Annotated, Any, Literal, TypedDict

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AnyMessage,
    HumanMessage,
    SystemMessage,
    ToolCall,
    ToolMessage,
)
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph, add_messages
from langgraph.graph.state import CompiledStateGraph
from pydantic import BaseModel, ValidationError

from sales_core.agent.outcome import ToolName, citations, current_turn, passages_issued
from sales_core.agent.prompt import ABSTENTION_PROMPT, SYSTEM_PROMPT
from sales_core.agent.text import to_traditional

ANSWER_NODE = "answer"
TOOLS_NODE: Literal["tools"] = "tools"
ASSESSMENT_NODE: Literal["assessment"] = "assessment"

type AgentGraph = CompiledStateGraph[AgentState, None, AgentState, AgentState]


class AgentState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    abstained: bool
    cited_chunk_ids: list[str]


class AbstentionVerdict(BaseModel):
    abstained: bool


def _transcript(turn: Sequence[AnyMessage]) -> str:
    labels = {HumanMessage: "顧客", ToolMessage: "工具", AIMessage: "客服"}
    return "\n\n".join(
        f"【{labels[type(message)]}】\n{message.text}"
        for message in turn
        if type(message) in labels and message.text
    )


def build_agent_graph(
    model: BaseChatModel,
    tools: list[BaseTool],
    checkpointer: BaseCheckpointSaver[Any],
) -> AgentGraph:
    tools_by_name = {tool.name: tool for tool in tools}
    answering_model = model.bind_tools(tools)
    verdict_model = model.bind(response_format={"type": "json_object"})

    def answer(state: AgentState, config: RunnableConfig) -> AgentState:
        reply = answering_model.invoke([SystemMessage(SYSTEM_PROMPT), *state["messages"]], config)
        if isinstance(reply.content, str):
            reply.content = to_traditional(reply.content)
        return {"messages": [reply]}

    def run_tool(call: ToolCall, first_marker_number: int, config: RunnableConfig) -> ToolMessage:
        tool = tools_by_name.get(call["name"])
        if tool is None:
            return ToolMessage(
                content=f"沒有名為 {call['name']} 的工具。",
                tool_call_id=call["id"],
                name=call["name"],
                status="error",
            )
        arguments = dict(call["args"])
        if call["name"] == ToolName.SEARCH_KNOWLEDGE:
            arguments["first_marker_number"] = first_marker_number
        try:
            message: ToolMessage = tool.invoke({**call, "args": arguments}, config)
        except ValidationError as error:
            return ToolMessage(
                content=f"參數不正確：{error.errors(include_url=False, include_input=False)}",
                tool_call_id=call["id"],
                name=call["name"],
                status="error",
            )
        return message

    def run_tools(state: AgentState, config: RunnableConfig) -> AgentState:
        request = state["messages"][-1]
        assert isinstance(request, AIMessage), "the tools node runs only after a model reply"
        results: list[AnyMessage] = []
        for call in request.tool_calls:
            next_marker = passages_issued([*state["messages"], *results]) + 1
            results.append(run_tool(call, next_marker, config))
        return {"messages": results}

    def assess(state: AgentState, config: RunnableConfig) -> AgentState:
        messages = state["messages"]
        verdict = verdict_model.invoke(
            [SystemMessage(ABSTENTION_PROMPT), HumanMessage(_transcript(current_turn(messages)))],
            config,
        )
        return {
            "abstained": AbstentionVerdict.model_validate_json(str(verdict.text)).abstained,
            "cited_chunk_ids": [
                citation.chunk_id for citation in citations(str(messages[-1].text), messages)
            ],
        }

    def after_answer(state: AgentState) -> Literal["tools", "assessment"]:
        reply = state["messages"][-1]
        return "tools" if isinstance(reply, AIMessage) and reply.tool_calls else "assessment"

    builder = StateGraph(AgentState)
    builder.add_node(ANSWER_NODE, answer)
    builder.add_node(TOOLS_NODE, run_tools)
    builder.add_node(ASSESSMENT_NODE, assess)
    builder.add_edge(START, ANSWER_NODE)
    builder.add_conditional_edges(ANSWER_NODE, after_answer)
    builder.add_edge(TOOLS_NODE, ANSWER_NODE)
    builder.add_edge(ASSESSMENT_NODE, END)
    return builder.compile(checkpointer=checkpointer)
