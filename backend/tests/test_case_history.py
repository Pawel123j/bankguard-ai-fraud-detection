"""Chronological case history: who changed a case, from what to what, when and why."""

from datetime import datetime

from app import models
from app.database import SessionLocal
from app.main import app
from app.security import hash_password
from fastapi.testclient import TestClient

PASSWORD = "history-test-password"
TX = {
    "transaction_id": "TX-HIST-1", "customer_id": "C-1", "amount": 25000, "currency": "USD",
    "merchant": "Shop", "merchant_category": "electronics", "country": "Iran", "city": "Tehran",
    "channel": "ONLINE", "transaction_date": "2026-06-10T02:00:00Z", "is_foreign": True,
    "is_night_transaction": True, "previous_failed_attempts": 4, "device_trust_score": 10,
}


def _headers_for(client: TestClient, email: str, role: str = "analyst") -> dict[str, str]:
    db = SessionLocal()
    try:
        db.add(models.Analyst(email=email, full_name=email.split("@")[0],
                              password_hash=hash_password(PASSWORD), role=role))
        db.commit()
    finally:
        db.close()
    token = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert token.status_code == 200, token.text
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def _case_id(client: TestClient, headers) -> int:
    assert client.post("/api/transactions", json=TX, headers=headers).status_code == 201
    return client.get("/api/cases", headers=headers).json()[0]["id"]


def test_handover_and_closure_are_kept_in_order_with_author_time_and_reason(client: TestClient):
    anna = _headers_for(client, "anna@example.com")
    bartek = _headers_for(client, "bartek@example.com")
    case_id = _case_id(client, anna)

    steps = [
        (anna, {"status": "INVESTIGATING", "assigned_to": "anna@example.com", "reason": "Taking the alert"}),
        (anna, {"assigned_to": "bartek@example.com", "reason": "Handover: end of shift"}),
        (bartek, {"notes": "Customer confirmed the payment by phone."}),
        (bartek, {"status": "RESOLVED", "reason": "Confirmed genuine by the cardholder"}),
    ]
    for headers, body in steps:
        response = client.patch(f"/api/cases/{case_id}", json=body, headers=headers)
        assert response.status_code == 200, response.text

    history = client.get(f"/api/cases/{case_id}/history", headers=anna)
    assert history.status_code == 200
    body = history.json()
    assert body["complete"] is True
    events = body["events"]
    assert [e["event_type"] for e in events] == ["CREATED", "UPDATED", "UPDATED", "UPDATED", "UPDATED"]
    assert [e["actor"] for e in events] == [
        "anna@example.com", "anna@example.com", "anna@example.com", "bartek@example.com", "bartek@example.com",
    ]
    assert [(e["previous_status"], e["new_status"]) for e in events] == [
        (None, "NEW"),
        ("NEW", "INVESTIGATING"),
        ("INVESTIGATING", "INVESTIGATING"),
        ("INVESTIGATING", "INVESTIGATING"),
        ("INVESTIGATING", "RESOLVED"),
    ]
    handover = events[2]
    assert (handover["previous_assignee"], handover["new_assignee"]) == ("anna@example.com", "bartek@example.com")
    assert handover["reason"] == "Handover: end of shift"
    assert events[3]["notes"] == "Customer confirmed the payment by phone."
    assert events[3]["reason"] is None  # no reason given: stored as absent, not invented
    assert events[4]["reason"] == "Confirmed genuine by the cardholder"
    times = [datetime.fromisoformat(e["created_at"].replace("Z", "+00:00")) for e in events]
    assert times == sorted(times)
    assert all(e["created_at"].endswith("Z") and e["recorded"] for e in events)

    # Reopening the view (new client, new DB session) reconstructs the same history.
    again = TestClient(app).get(f"/api/cases/{case_id}/history", headers=bartek)
    assert again.json() == body
    # The reason belongs to the history, not to the case itself.
    case = client.get("/api/cases", headers=anna).json()[0]
    assert case["status"] == "RESOLVED" and case["assigned_to"] == "bartek@example.com"
    assert "reason" not in case


def test_viewer_reads_history_but_unauthenticated_requests_do_not(client: TestClient):
    writer = _headers_for(client, "writer@example.com")
    viewer = _headers_for(client, "viewer@example.com", role="viewer")
    case_id = _case_id(client, writer)
    assert client.get(f"/api/cases/{case_id}/history", headers=viewer).status_code == 200
    assert client.get(f"/api/cases/{case_id}/history").status_code == 401
    denied = client.patch(f"/api/cases/{case_id}", json={"status": "RESOLVED", "reason": "x"}, headers=viewer)
    assert denied.status_code == 403
    assert len(client.get(f"/api/cases/{case_id}/history", headers=viewer).json()["events"]) == 1
    assert client.get("/api/cases/999999/history", headers=viewer).status_code == 404


def test_repeated_change_or_reason_alone_adds_no_entry(client: TestClient):
    headers = _headers_for(client, "repeat@example.com")
    case_id = _case_id(client, headers)
    body = {"status": "INVESTIGATING", "reason": "first"}
    client.patch(f"/api/cases/{case_id}", json=body, headers=headers)
    client.patch(f"/api/cases/{case_id}", json=body, headers=headers)  # retry after a lost response
    client.patch(f"/api/cases/{case_id}", json={"reason": "only a reason"}, headers=headers)
    events = client.get(f"/api/cases/{case_id}/history", headers=headers).json()["events"]
    assert [e["event_type"] for e in events] == ["CREATED", "UPDATED"]


def test_blank_assignee_is_rejected(client: TestClient):
    headers = _headers_for(client, "blank@example.com")
    case_id = _case_id(client, headers)
    assert client.patch(f"/api/cases/{case_id}", json={"assigned_to": "  "}, headers=headers).status_code == 422


def test_import_records_who_opened_each_case(client: TestClient):
    headers = _headers_for(client, "importer@example.com")
    csv_text = ",".join(TX) + "\n" + ",".join(str(v) for v in TX.values()) + "\n"
    imported = client.post("/api/transactions/import", files={"file": ("t.csv", csv_text.encode())}, headers=headers)
    assert imported.json()["created_cases"] == 1
    case_id = client.get("/api/cases", headers=headers).json()[0]["id"]
    created = client.get(f"/api/cases/{case_id}/history", headers=headers).json()["events"][0]
    assert (created["event_type"], created["actor"], created["new_status"]) == ("CREATED", "importer@example.com", "NEW")
    assert created["new_assignee"] == "Tier 2 Fraud Operations"


def test_case_older_than_the_history_log_stays_readable_and_says_what_is_unknown(client: TestClient):
    headers = _headers_for(client, "legacy@example.com")
    db = SessionLocal()
    try:
        tx = models.Transaction(**{**TX, "transaction_date": datetime(2026, 6, 10, 2), "risk_score": 90,
                                   "risk_level": "CRITICAL", "reasons": []})
        db.add(tx)
        db.flush()
        # Written the way cases were before the history log existed: no CaseEvent row.
        legacy = models.FraudCase(transaction_id=tx.id, assigned_to="Old Team", status="INVESTIGATING",
                                  priority="CRITICAL", notes="old note", updated_by="former@example.com",
                                  created_at=datetime(2026, 1, 5, 9, 30))
        db.add(legacy)
        db.commit()
        case_id = legacy.id
    finally:
        db.close()

    assert [c["id"] for c in client.get("/api/cases", headers=headers).json()] == [case_id]
    history = client.get(f"/api/cases/{case_id}/history", headers=headers).json()
    assert history["complete"] is False
    assert history["events"] == [{
        "id": None, "event_type": "CREATED", "previous_status": None, "new_status": None,
        "previous_assignee": None, "new_assignee": None, "notes": None, "reason": None, "actor": None,
        "created_at": "2026-01-05T09:30:00Z", "recorded": False,
    }]

    client.patch(f"/api/cases/{case_id}", json={"status": "FALSE_POSITIVE", "reason": "Known merchant"},
                 headers=headers)
    events = client.get(f"/api/cases/{case_id}/history", headers=headers).json()["events"]
    assert [e["recorded"] for e in events] == [False, True]
    # The first recorded change preserves the state the legacy case was in.
    assert (events[1]["previous_status"], events[1]["previous_assignee"]) == ("INVESTIGATING", "Old Team")
    assert events[1]["new_status"] == "FALSE_POSITIVE"
