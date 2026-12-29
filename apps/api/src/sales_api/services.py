from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sales_core.agent.runner import Agent, make_chat_model
from sales_core.agent.tools import AgentTools
from sales_core.checkpoint import open_checkpointer
from sales_core.db.engine import make_engine
from sales_core.deepinfra import make_client
from sales_core.detection.jobs import DetectionJobs, QueuedDetectionJobs, make_job_app
from sales_core.feedback.flags import RecordedFlags
from sales_core.feedback.langsmith import LangSmithFeedbackSink, Tracing, connect_tracing
from sales_core.feedback.signals import DiscardingFeedbackSink, FeedbackSink
from sales_core.feedback.turns import TurnLog
from sales_core.fixes.answers import AnswerIndex
from sales_core.fixes.approval_check import production_approval_check
from sales_core.index.embeddings import DeepInfraEmbedder
from sales_core.retrieval.rerank import DeepInfraReranker
from sales_core.retrieval.search import Retriever
from sales_core.settings import Settings


@dataclass(frozen=True)
class Services:
    agent: Agent
    turn_log: TurnLog
    feedback: FeedbackSink
    jobs: DetectionJobs
    answers: AnswerIndex
    retriever: Retriever
    tracing: Tracing | None


@asynccontextmanager
async def production_services(settings: Settings) -> AsyncIterator[Services]:
    if settings.deepinfra_api_key is None:
        raise RuntimeError("DEEPINFRA_API_KEY is not set, the agent cannot call its models")
    key = settings.deepinfra_api_key.get_secret_value()
    engine = make_engine(settings)
    client = make_client(key)
    embedder = DeepInfraEmbedder(key, settings.embedding_model, client=client)
    reranker = DeepInfraReranker(key, settings.rerank_model, client=client)
    tracing = connect_tracing(settings)
    retriever = Retriever(engine, embedder, reranker)
    job_app = make_job_app(settings)
    try:
        async with open_checkpointer(settings) as checkpointer:
            with job_app.open():
                yield Services(
                    agent=Agent.build(
                        settings=settings,
                        engine=engine,
                        model=make_chat_model(settings),
                        tools=AgentTools(engine, retriever),
                        checkpointer=checkpointer,
                        tracing=tracing,
                    ),
                    turn_log=TurnLog(engine, embedder, settings.rephrase_similarity_threshold),
                    feedback=RecordedFlags(
                        engine,
                        LangSmithFeedbackSink(tracing) if tracing else DiscardingFeedbackSink(),
                    ),
                    jobs=QueuedDetectionJobs(job_app),
                    answers=AnswerIndex(
                        engine,
                        embedder,
                        settings.kb_dir,
                        settings.app_version,
                        production_approval_check(settings, retriever, reranker),
                    ),
                    retriever=retriever,
                    tracing=tracing,
                )
    finally:
        if tracing is not None:
            tracing.client.flush()
        client.close()
        engine.dispose()
