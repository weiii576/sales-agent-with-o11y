import uuid
from dataclasses import dataclass

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.tracers import LangChainTracer
from langsmith import Client
from langsmith.anonymizer import create_anonymizer

from sales_core.agent.text import mask_contact_details
from sales_core.feedback.signals import Signal, SignalKey
from sales_core.settings import Settings

_ANONYMIZER_DEPTH = 32


@dataclass(frozen=True)
class Tracing:
    client: Client
    project_name: str
    project_id: uuid.UUID

    def callbacks(self) -> list[BaseCallbackHandler]:
        return [LangChainTracer(project_name=self.project_name, client=self.client)]


def connect_tracing(settings: Settings) -> Tracing | None:
    if settings.langsmith_api_key is None:
        return None
    client = Client(
        api_url=settings.langsmith_endpoint,
        api_key=settings.langsmith_api_key.get_secret_value(),
        anonymizer=create_anonymizer(
            lambda text, _path: mask_contact_details(text), max_depth=_ANONYMIZER_DEPTH
        ),
    )
    project = client.create_project(settings.langsmith_project, upsert=True)
    return Tracing(client=client, project_name=settings.langsmith_project, project_id=project.id)


def _identity(signal: Signal) -> str:
    if signal.key is SignalKey.NEEDS_REVIEW:
        return f"{signal.key}:{signal.comment}"
    return signal.key


class LangSmithFeedbackSink:
    def __init__(self, tracing: Tracing) -> None:
        self._tracing = tracing

    def write(self, run_id: uuid.UUID, signal: Signal) -> None:
        self._tracing.client.create_feedback(
            key=signal.key,
            score=signal.score,
            comment=mask_contact_details(signal.comment) if signal.comment else None,
            trace_id=run_id,
            session_id=self._tracing.project_id,
            feedback_id=uuid.uuid5(run_id, _identity(signal)),
            extend_trace_retention=False,
        )
