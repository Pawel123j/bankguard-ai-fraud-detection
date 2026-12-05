"""BG-01 (rola tylko do odczytu, rozliczalność zmian) i BG-02 (limity list)."""

import sqlite3

import pytest
from app import database, models
from app.database import SessionLocal
from app.security import hash_password
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text

VIEWER_EMAIL = "viewer@example.com"
VIEWER_PASSWORD = "viewer-password-for-tests"
TX = {
    "transaction_id": "TX-RBAC-1", "customer_id": "C-1", "amount": 25000, "currency": "USD",
    "merchant": "Shop", "merchant_category": "electronics", "country": "Nigeria", "city": "Lagos",
    "channel": "ONLINE", "transaction_date": "2026-06-10T02:00:00Z", "is_foreign": True,
    "is_night_transaction": True, "previous_failed_attempts": 4, "device_trust_score": 10,
}


def _viewer_headers(client: TestClient) -> dict[str, str]:
    db = SessionLocal()
    try:
        db.add(models.Analyst(email=VIEWER_EMAIL, full_name="Viewer",
                              password_hash=hash_password(VIEWER_PASSWORD), role="viewer"))
        db.commit()
    finally:
        db.close()
    token = client.post("/api/auth/login", json={"email": VIEWER_EMAIL, "password": VIEWER_PASSWORD})
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def test_viewer_can_read_but_not_write(client: TestClient, auth_headers):
    created = client.post("/api/transactions", json=TX, headers=auth_headers)
    assert created.status_code == 201
    viewer = _viewer_headers(client)
    assert client.get("/api/transactions", headers=viewer).status_code == 200
    assert client.post("/api/transactions", json={**TX, "transaction_id": "TX-2"}, headers=viewer).status_code == 403
    case_id = client.get("/api/cases", headers=auth_headers).json()[0]["id"]
    assert client.patch(f"/api/cases/{case_id}", json={"status": "RESOLVED"}, headers=viewer).status_code == 403
    upload = client.post("/api/transactions/import", files={"file": ("t.csv", b"a\n1\n")}, headers=viewer)
    assert upload.status_code == 403


def test_case_update_records_the_acting_analyst(client: TestClient, auth_headers, analyst):
    client.post("/api/transactions", json=TX, headers=auth_headers)
    case_id = client.get("/api/cases", headers=auth_headers).json()[0]["id"]
    updated = client.patch(f"/api/cases/{case_id}", json={"status": "INVESTIGATING"}, headers=auth_headers)
    assert updated.status_code == 200
    assert updated.json()["updated_by"] == analyst.email


def _second_writer_headers(client: TestClient) -> dict[str, str]:
    db = SessionLocal()
    try:
        db.add(models.Analyst(email="second@example.com", full_name="Second",
                              password_hash=hash_password(VIEWER_PASSWORD)))
        db.commit()
    finally:
        db.close()
    token = client.post("/api/auth/login", json={"email": "second@example.com", "password": VIEWER_PASSWORD})
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def test_repeating_a_case_change_is_idempotent(client: TestClient, auth_headers, analyst):
    """A retried PATCH that changes nothing must not rewrite who changed the case, or when.

    The console resends the same body when a response is lost; a second analyst may
    also pick the value already set. Only a real change moves `updated_by`/`updated_at`.
    """
    client.post("/api/transactions", json=TX, headers=auth_headers)
    case_id = client.get("/api/cases", headers=auth_headers).json()[0]["id"]
    body = {"status": "INVESTIGATING", "notes": "Called the cardholder."}
    first = client.patch(f"/api/cases/{case_id}", json=body, headers=auth_headers).json()

    second_writer = _second_writer_headers(client)
    for headers in (auth_headers, second_writer):  # retry, then the same value by someone else
        repeated = client.patch(f"/api/cases/{case_id}", json=body, headers=headers)
        assert repeated.status_code == 200
        assert repeated.json() == first

    changed = client.patch(f"/api/cases/{case_id}", json={"status": "RESOLVED"}, headers=second_writer).json()
    assert changed["status"] == "RESOLVED"
    assert changed["transaction"]["status"] == "REVIEWED"
    assert changed["notes"] == body["notes"]
    assert changed["updated_by"] == "second@example.com"
    assert changed["updated_at"] > first["updated_at"]


def test_list_endpoints_are_bounded(client: TestClient, auth_headers):
    assert client.get("/api/transactions?limit=5000", headers=auth_headers).status_code == 422
    assert client.get("/api/cases?limit=0", headers=auth_headers).status_code == 422
    for i in range(3):
        client.post("/api/transactions", json={**TX, "transaction_id": f"TX-L{i}"}, headers=auth_headers)
    page = client.get("/api/transactions?limit=2&offset=1", headers=auth_headers)
    assert len(page.json()) == 2


@pytest.mark.parametrize("sort_by", ["transaction_date", "amount", "risk_score"])
@pytest.mark.parametrize("sort_order", ["desc", "asc"])
def test_pages_over_tied_sort_values_are_stable(client: TestClient, auth_headers, sort_by, sort_order):
    """Rows that tie on the sort column are ordered by `id` ascending.

    Without a tie-breaker the order of ties is whatever the query plan yields: on
    SQLite an index on the sort column flips it under DESC, so `offset` paging
    could repeat or skip rows. The index here stands in for such a plan change.
    """
    for i in range(5):  # identical date, amount and score: every row ties
        created = client.post("/api/transactions", json={**TX, "transaction_id": f"TX-TIE{i}"}, headers=auth_headers)
        assert created.status_code == 201
    ids = sorted(t["id"] for t in client.get("/api/transactions", headers=auth_headers).json())

    for with_index in (False, True):
        if with_index:
            with database.engine.begin() as connection:
                connection.execute(text(f"CREATE INDEX ix_test_tie ON transactions ({sort_by})"))
        paged = []
        for offset in range(0, len(ids), 2):
            page = client.get(f"/api/transactions?sort_by={sort_by}&sort_order={sort_order}"
                              f"&limit=2&offset={offset}", headers=auth_headers)
            paged += [t["id"] for t in page.json()]
        assert paged == ids, f"with_index={with_index}"


def test_case_notes_length_is_bounded(client: TestClient, auth_headers):
    client.post("/api/transactions", json=TX, headers=auth_headers)
    case_id = client.get("/api/cases", headers=auth_headers).json()[0]["id"]
    too_long = client.patch(f"/api/cases/{case_id}", json={"notes": "x" * 5001}, headers=auth_headers)
    assert too_long.status_code == 422


def test_existing_database_gets_new_columns(tmp_path, monkeypatch):
    path = tmp_path / "legacy.db"
    with sqlite3.connect(path) as legacy:
        legacy.execute("CREATE TABLE analysts (id INTEGER PRIMARY KEY, email VARCHAR(255) NOT NULL, "
                       "full_name VARCHAR(160) NOT NULL, password_hash VARCHAR(255) NOT NULL, "
                       "is_active BOOLEAN NOT NULL, created_at DATETIME NOT NULL)")
        legacy.execute("INSERT INTO analysts VALUES (1, 'a@b.c', 'A', 'x', 1, '2026-01-01')")
    legacy_engine = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(database, "engine", legacy_engine)
    database.init_db()
    database.init_db()  # idempotentne
    columns = {c["name"] for c in inspect(legacy_engine).get_columns("analysts")}
    assert "role" in columns
    with legacy_engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT role FROM analysts").scalar() == "analyst"
    assert "updated_by" in {c["name"] for c in inspect(legacy_engine).get_columns("fraud_cases")}


def test_existing_transactions_table_gets_2026_11_signal_columns(tmp_path, monkeypatch):
    path = tmp_path / "legacy-tx.db"
    with sqlite3.connect(path) as legacy:
        legacy.execute("CREATE TABLE transactions (id INTEGER PRIMARY KEY, transaction_id VARCHAR(64))")
        legacy.execute("INSERT INTO transactions VALUES (1, 'OLD-1')")
    legacy_engine = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(database, "engine", legacy_engine)
    database.init_db()
    database.init_db()
    columns = {c["name"] for c in inspect(legacy_engine).get_columns("transactions")}
    assert {"is_new_payee", "payee_account_age_days", "remote_access_detected",
            "active_call_during_session", "recent_sim_swap"} <= columns
    with legacy_engine.connect() as conn:
        assert conn.exec_driver_sql("SELECT is_new_payee, recent_sim_swap FROM transactions").one() == (0, 0)
