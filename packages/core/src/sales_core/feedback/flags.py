import uuid

from sqlalchemy import Engine, func
from sqlalchemy.dialects.postgresql import insert

from sales_core.agent.text import mask_contact_details
from sales_core.db.models import ReviewTriggerRow
from sales_core.feedback.signals import FeedbackSink, ReviewFlag, Signal


class RecordedFlags:
    def __init__(self, engine: Engine, forward_to: FeedbackSink) -> None:
        self._engine = engine
        self._forward_to = forward_to

    def write(self, run_id: uuid.UUID, signal: Signal) -> None:
        self._forward_to.write(run_id, signal)

    def flag(self, run_id: uuid.UUID, flag: ReviewFlag) -> None:
        reason = mask_contact_details(flag.reason) if flag.reason else None
        statement = insert(ReviewTriggerRow).values(run_id=run_id, kind=flag.kind, reason=reason)
        with self._engine.begin() as connection:
            connection.execute(
                statement.on_conflict_do_update(
                    index_elements=[ReviewTriggerRow.run_id, ReviewTriggerRow.kind],
                    set_={
                        "reason": func.coalesce(statement.excluded.reason, ReviewTriggerRow.reason)
                    },
                )
            )
        self._forward_to.flag(run_id, flag)
