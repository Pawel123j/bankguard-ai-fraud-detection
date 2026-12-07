from datetime import datetime
from typing import Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.time_utils import utc_iso

Channel = Literal["CARD", "TRANSFER", "ATM", "ONLINE", "BLIK"]
RiskLevel = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]
TransactionStatus = Literal["NEW", "REVIEWED", "ESCALATED", "CLEARED"]
OPTIONAL_SIGNALS = {
    "is_new_payee",
    "payee_account_age_days",
    "remote_access_detected",
    "active_call_during_session",
    "recent_sim_swap",
}
CaseStatus = Literal["NEW", "INVESTIGATING", "RESOLVED", "FALSE_POSITIVE"]


class TransactionBase(BaseModel):
    transaction_id: str = Field(min_length=3, max_length=64)
    customer_id: str = Field(min_length=3, max_length=64)
    amount: float = Field(gt=0, allow_inf_nan=False)
    currency: str = Field(default="USD", min_length=3, max_length=3)
    merchant: str = Field(min_length=2, max_length=160)
    merchant_category: str = Field(min_length=2, max_length=100)
    country: str = Field(min_length=2, max_length=80)
    city: str = Field(min_length=2, max_length=80)
    channel: Channel
    transaction_date: datetime
    is_foreign: bool = False
    is_night_transaction: bool = False
    previous_failed_attempts: int = Field(default=0, ge=0)
    device_trust_score: int = Field(default=100, ge=0, le=100)
    # Rule set 2026-11 signals. Optional, so CSVs without these columns still import.
    is_new_payee: bool = False
    payee_account_age_days: int | None = Field(default=None, ge=0)
    remote_access_detected: bool = False
    active_call_during_session: bool = False
    recent_sim_swap: bool = False

    @model_validator(mode="before")
    @classmethod
    def blank_optional_signals_use_defaults(cls, data):
        # A CSV with the new columns but an empty cell means "not reported".
        if isinstance(data, dict):
            return {
                key: value for key, value in data.items()
                if not (key in OPTIONAL_SIGNALS and isinstance(value, str) and not value.strip())
            }
        return data

    @field_validator("currency")
    @classmethod
    def currency_code(cls, value: str) -> str:
        value = value.upper()
        if not value.isascii() or not value.isalpha():
            raise ValueError("Use a three-letter currency code")
        return value

    @field_validator("currency", mode="before")
    @classmethod
    def currency_present(cls, value):
        # Leaving the field out still means USD (validators do not run on defaults).
        # Sending it without a value is a missing value, not a value of the wrong type.
        if value is None or (isinstance(value, str) and not value.strip()):
            from pydantic_core import PydanticCustomError

            raise PydanticCustomError(
                "missing", "Currency has no value: send a three-letter code, or leave the field out for USD"
            )
        return value


class TransactionCreate(TransactionBase):
    status: TransactionStatus = "NEW"


class TransactionRead(TransactionBase):
    model_config = ConfigDict(from_attributes=True)

    id: int
    risk_score: int
    risk_level: RiskLevel
    reasons: list[str]
    status: TransactionStatus

    @field_serializer("transaction_date")
    def serialize_date(self, value: datetime) -> str:
        return utc_iso(value)


class FraudCaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    transaction_id: int
    assigned_to: str
    status: CaseStatus
    priority: RiskLevel
    notes: str
    created_at: datetime
    updated_at: datetime
    updated_by: str | None = None
    transaction: TransactionRead | None = None

    @field_serializer("created_at", "updated_at")
    def serialize_date(self, value: datetime) -> str:
        return utc_iso(value)


class FraudCaseUpdate(BaseModel):
    assigned_to: str | None = Field(default=None, min_length=1, max_length=120)
    status: CaseStatus | None = None
    notes: str | None = Field(default=None, max_length=5000)
    # Why the change was made. Stored only in the case history, never on the case.
    reason: str | None = Field(default=None, max_length=1000)

    @field_validator("assigned_to")
    @classmethod
    def assignee_not_blank(cls, value: str | None) -> str | None:
        if value is not None:
            value = value.strip()
            if not value:
                raise ValueError("Assignee cannot be blank")
        return value

    @field_validator("reason")
    @classmethod
    def blank_reason_is_none(cls, value: str | None) -> str | None:
        return value.strip() or None if value is not None else None


class CaseEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int | None
    event_type: Literal["CREATED", "UPDATED"]
    previous_status: CaseStatus | None = None
    new_status: CaseStatus | None = None
    previous_assignee: str | None = None
    new_assignee: str | None = None
    notes: str | None = None
    reason: str | None = None
    actor: str | None = None
    created_at: datetime
    # False for an entry the server reconstructed for a case older than the history log.
    recorded: bool = True

    @field_serializer("created_at")
    def serialize_date(self, value: datetime) -> str:
        return utc_iso(value)


class CaseHistory(BaseModel):
    case_id: int
    # False when the case predates the history log: changes before the first
    # recorded entry are unknown (only the case's creation time is).
    complete: bool
    events: list[CaseEventRead]


class DashboardStats(BaseModel):
    total_transactions: int
    high_risk_transactions: int
    critical_alerts: int
    open_fraud_cases: int
    risk_distribution: dict[str, int]
    channel_distribution: dict[str, int]
    recent_alerts: list[TransactionRead]

