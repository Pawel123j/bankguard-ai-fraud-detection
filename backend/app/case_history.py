"""Append-only history of fraud cases: who changed what, when, and why."""

from app import models
from app.time_utils import utc_now_naive


def open_case(*, actor: str | None, **fields) -> models.FraudCase:
    """A new case together with its CREATED history entry (add it to the session)."""
    now = utc_now_naive()
    fraud_case = models.FraudCase(created_at=now, updated_at=now, **fields)
    fraud_case.events.append(
        models.CaseEvent(
            event_type="CREATED",
            new_status=fraud_case.status,
            new_assignee=fraud_case.assigned_to,
            notes=fraud_case.notes or None,
            actor=actor,
            created_at=now,
        )
    )
    return fraud_case
