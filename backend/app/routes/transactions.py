import csv
import io
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import ValidationError
from sqlalchemy import asc, desc, or_
from sqlalchemy.orm import Session

from app import models, schemas
from app.case_history import open_case
from app.database import get_db
from app.fraud_engine import score_transaction
from app.security import get_current_analyst, require_writer
from app.time_utils import utc_naive

router = APIRouter(
    prefix="/api/transactions", tags=["transactions"],
    # Zależność na routerze, nie na pojedynczych trasach: nowy endpoint
    # nie może przez przeoczenie zostać bez uwierzytelnienia.
    dependencies=[Depends(get_current_analyst)],
)

MAX_CSV_BYTES = 10 * 1024 * 1024


def _parse_bool(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in {"true", "1", "yes", "y"}


def _parse_datetime(value: Any) -> datetime:
    return utc_naive(value)


def _normalize_transaction_data(data: dict[str, Any]) -> dict[str, Any]:
    normalized = {
        "transaction_id": str(data["transaction_id"]).strip(),
        "customer_id": str(data["customer_id"]).strip(),
        "amount": float(data["amount"]),
        "currency": str(data.get("currency", "USD")).strip().upper(),
        "merchant": str(data["merchant"]).strip(),
        "merchant_category": str(data["merchant_category"]).strip(),
        "country": str(data["country"]).strip(),
        "city": str(data["city"]).strip(),
        "channel": str(data["channel"]).strip().upper(),
        "transaction_date": _parse_datetime(data["transaction_date"]),
        "is_foreign": _parse_bool(data.get("is_foreign", False)),
        "is_night_transaction": _parse_bool(data.get("is_night_transaction", False)),
        "previous_failed_attempts": int(data.get("previous_failed_attempts", 0)),
        "device_trust_score": int(data.get("device_trust_score", 100)),
        "status": str(data.get("status", "NEW")).strip().upper(),
        "is_new_payee": _parse_bool(data.get("is_new_payee", False)),
        "payee_account_age_days": data.get("payee_account_age_days"),
        "remote_access_detected": _parse_bool(data.get("remote_access_detected", False)),
        "active_call_during_session": _parse_bool(data.get("active_call_during_session", False)),
        "recent_sim_swap": _parse_bool(data.get("recent_sim_swap", False)),
    }
    normalized.update(score_transaction(normalized))
    return normalized


def _create_case_if_needed(db: Session, transaction: models.Transaction, actor: str | None) -> bool:
    """Open a case for a high/critical transaction; return whether one was added."""
    if transaction.risk_level not in {"HIGH", "CRITICAL"}:
        return False

    existing = (
        db.query(models.FraudCase)
        .filter(models.FraudCase.transaction_id == transaction.id)
        .first()
    )
    if existing:
        return False

    db.add(
        open_case(
            actor=actor,
            transaction_id=transaction.id,
            assigned_to="Tier 2 Fraud Operations",
            priority=transaction.risk_level,
            status="NEW",
            notes=f"Auto-created case for {transaction.risk_level.lower()} risk transaction.",
        )
    )
    return True


@router.get("", response_model=list[schemas.TransactionRead])
def list_transactions(
    risk_level: str | None = Query(default=None),
    search: str | None = Query(default=None),
    sort_by: str = Query(default="transaction_date"),
    sort_order: str = Query(default="desc"),
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    query = db.query(models.Transaction)

    if risk_level and risk_level.upper() != "ALL":
        query = query.filter(models.Transaction.risk_level == risk_level.upper())

    if search:
        pattern = f"%{search.strip()}%"
        query = query.filter(
            or_(
                models.Transaction.customer_id.ilike(pattern),
                models.Transaction.merchant.ilike(pattern),
                models.Transaction.transaction_id.ilike(pattern),
            )
        )

    sort_fields = {
        "amount": models.Transaction.amount,
        "risk_score": models.Transaction.risk_score,
        "date": models.Transaction.transaction_date,
        "transaction_date": models.Transaction.transaction_date,
    }
    sort_column = sort_fields.get(sort_by, models.Transaction.transaction_date)
    # `id` rozstrzyga remisy (np. ta sama data): bez tego kolejność zależy od planu
    # zapytania, a stronicowanie przez `offset` może powtórzyć lub pominąć wiersz.
    # Rosnąco w obu kierunkach — tak SQLite zwracał remisy dotąd.
    query = query.order_by(
        desc(sort_column) if sort_order.lower() == "desc" else asc(sort_column),
        asc(models.Transaction.id),
    )

    # BG-02: odpowiedź ograniczona (domyślnie 500, maks. 1000) zamiast całej tabeli.
    return query.offset(offset).limit(limit).all()


@router.get("/{transaction_id}", response_model=schemas.TransactionRead)
def get_transaction(transaction_id: int, db: Session = Depends(get_db)):
    transaction = db.get(models.Transaction, transaction_id)
    if not transaction:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Transaction not found")
    return transaction


@router.post(
    "",
    response_model=schemas.TransactionRead,
    status_code=status.HTTP_201_CREATED,
)
def create_transaction(
    payload: schemas.TransactionCreate,
    db: Session = Depends(get_db),
    analyst: models.Analyst = Depends(require_writer),
):
    data = _normalize_transaction_data(payload.model_dump())

    existing = (
        db.query(models.Transaction)
        .filter(models.Transaction.transaction_id == data["transaction_id"])
        .first()
    )
    if existing:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Transaction already exists")

    transaction = models.Transaction(**data)
    db.add(transaction)
    db.commit()
    db.refresh(transaction)

    _create_case_if_needed(db, transaction, analyst.email)
    db.commit()
    db.refresh(transaction)
    return transaction


@router.post("/import")
async def import_transactions(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    analyst: models.Analyst = Depends(require_writer),
):
    if not file.filename or not file.filename.lower().endswith(".csv"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only CSV files are supported")

    raw = await file.read(MAX_CSV_BYTES + 1)
    if len(raw) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="CSV exceeds the 10 MB limit.")
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status_code=400, detail="CSV must use UTF-8 encoding.") from None
    reader = csv.DictReader(io.StringIO(content), strict=True)
    required = {name for name, field in schemas.TransactionCreate.model_fields.items() if field.is_required()}
    if not reader.fieldnames or not required.issubset(reader.fieldnames):
        raise HTTPException(status_code=400, detail="CSV is missing required transaction columns.")
    # Validate the whole batch before writing; a bad row never leaves half an import.
    data_rows = []
    try:
        for row_number, row in enumerate(reader, start=2):
            try:
                payload = schemas.TransactionCreate.model_validate(row)
            except ValidationError:
                raise HTTPException(status_code=400, detail=f"Invalid transaction at CSV row {row_number}.") from None
            data_rows.append(_normalize_transaction_data(payload.model_dump()))
    except csv.Error:
        raise HTTPException(status_code=400, detail="CSV is malformed.") from None
    if not data_rows:
        raise HTTPException(status_code=400, detail="CSV contains no transactions.")
    imported = 0
    skipped = 0
    created_cases = 0

    for data in data_rows:
        duplicate = (
            db.query(models.Transaction)
            .filter(models.Transaction.transaction_id == data["transaction_id"])
            .first()
        )
        if duplicate:
            skipped += 1
            continue

        transaction = models.Transaction(**data)
        db.add(transaction)
        db.flush()
        # The session does not autoflush, so counting rows before and after
        # never saw the pending case and always reported 0.
        created_cases += _create_case_if_needed(db, transaction, analyst.email)
        imported += 1

    db.commit()
    return {"imported": imported, "skipped": skipped, "created_cases": created_cases}

