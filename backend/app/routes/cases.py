from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session, joinedload

from app import models, schemas
from app.database import get_db
from app.security import get_current_analyst, require_writer
from app.time_utils import utc_now_naive

router = APIRouter(
    prefix="/api/cases", tags=["cases"],
    # Zależność na routerze, nie na pojedynczych trasach: nowy endpoint
    # nie może przez przeoczenie zostać bez uwierzytelnienia.
    dependencies=[Depends(get_current_analyst)],
)


@router.get("", response_model=list[schemas.FraudCaseRead])
def list_cases(
    limit: int = Query(default=500, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    return (
        db.query(models.FraudCase)
        .options(joinedload(models.FraudCase.transaction))
        .order_by(models.FraudCase.created_at.desc())
        .offset(offset)
        .limit(limit)
        .all()
    )


@router.patch("/{case_id}", response_model=schemas.FraudCaseRead)
def update_case(
    case_id: int,
    payload: schemas.FraudCaseUpdate,
    db: Session = Depends(get_db),
    analyst: models.Analyst = Depends(require_writer),
):
    fraud_case = (
        db.query(models.FraudCase)
        .options(joinedload(models.FraudCase.transaction))
        .filter(models.FraudCase.id == case_id)
        .first()
    )
    if not fraud_case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")

    # Ponowienie tego samego PATCH (np. po zgubionej odpowiedzi) niczego nie zmienia,
    # więc nie może też przepisać `updated_by`/`updated_at` — to nie była zmiana sprawy.
    # `reason` należy do wpisu w historii, nie do samej sprawy; bez zmiany pola
    # sprawy samo uzasadnienie nie tworzy wpisu.
    changes = {
        field: value
        for field, value in payload.model_dump(exclude_unset=True, exclude={"reason"}).items()
        if value is not None and getattr(fraud_case, field) != value
    }
    if not changes:
        return fraud_case
    previous_status, previous_assignee = fraud_case.status, fraud_case.assigned_to
    for field, value in changes.items():
        setattr(fraud_case, field, value)

    if payload.status == "INVESTIGATING" and fraud_case.transaction:
        fraud_case.transaction.status = "ESCALATED"
    elif payload.status == "RESOLVED" and fraud_case.transaction:
        fraud_case.transaction.status = "REVIEWED"
    elif payload.status == "FALSE_POSITIVE" and fraud_case.transaction:
        fraud_case.transaction.status = "CLEARED"

    now = utc_now_naive()
    fraud_case.updated_at = now
    fraud_case.updated_by = analyst.email
    db.add(
        models.CaseEvent(
            case_id=fraud_case.id,
            event_type="UPDATED",
            previous_status=previous_status,
            new_status=fraud_case.status,
            previous_assignee=previous_assignee,
            new_assignee=fraud_case.assigned_to,
            notes=changes.get("notes"),
            reason=payload.reason,
            actor=analyst.email,
            created_at=now,
        )
    )
    db.commit()
    db.refresh(fraud_case)
    return fraud_case


@router.get("/{case_id}/history", response_model=schemas.CaseHistory)
def case_history(case_id: int, db: Session = Depends(get_db)):
    """Chronological history of one case, oldest first. Readable by every signed-in role."""
    fraud_case = db.get(models.FraudCase, case_id)
    if not fraud_case:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Case not found")
    events = (
        db.query(models.CaseEvent)
        .filter(models.CaseEvent.case_id == case_id)
        .order_by(models.CaseEvent.created_at, models.CaseEvent.id)
        .all()
    )
    entries = [schemas.CaseEventRead.model_validate(event) for event in events]
    complete = any(event.event_type == "CREATED" for event in events)
    if not complete:
        # Sprawa sprzed dziennika historii: znany jest tylko czas utworzenia.
        # Stan sprzed pierwszej zapisanej zmiany widać w jej polach previous_*.
        entries.insert(
            0,
            schemas.CaseEventRead(
                id=None,
                event_type="CREATED",
                created_at=fraud_case.created_at,
                recorded=False,
            ),
        )
    return schemas.CaseHistory(case_id=case_id, complete=complete, events=entries)

