"""Golden synthetic dataset: every transaction has a known expected outcome.

``data/golden/transactions.csv`` is a fixed, fully synthetic import file (ids
``GOLD-*``). ``data/golden/expected_results.csv`` holds, per transaction, the
score, risk level, reasons (in the order the engine lists them) and whether a
case must be opened. The expected values were worked out by hand from the rule
table in the README, not copied from the engine's output, so a change to any
weight, threshold, list or pattern makes a row fail here.

The checks run in three layers:

1. the rule engine alone;
2. the explanations: the points of the listed reasons add up to the score;
3. the API: import, cases, analyst decisions, history, re-import and reports.
"""

from __future__ import annotations

import csv
from pathlib import Path

import pytest
from app import models
from app.database import SessionLocal
from app.fraud_engine import score_transaction
from app.security import hash_password
from fastapi.testclient import TestClient

GOLDEN = Path(__file__).parents[1] / "data" / "golden"
TRANSACTIONS_CSV = GOLDEN / "transactions.csv"
EXPECTED_CSV = GOLDEN / "expected_results.csv"

# Points per reason, copied from the README rule table (rule set 2026-11).
# Kept separate from the engine on purpose: it is the documented contract.
REASON_POINTS = {
    "High amount": 25,
    "Foreign transaction": 15,
    "Night transaction": 10,
    "Multiple previous failed attempts": 20,
    "Low device trust score": 20,
    "Suspicious merchant category": 10,
    "FATF high-risk jurisdiction (call for action)": 20,
    "Sanctioned jurisdiction": 15,
    "FATF jurisdiction under increased monitoring": 10,
    "Unknown location": 10,
    "First payment to a new payee": 15,
    "Recipient account opened recently (possible money mule)": 15,
    "Remote-access or screen-sharing tool active during session": 25,
    "Customer on an active phone call during payment": 15,
    "SIM card swapped recently": 20,
    "Pattern: possible bank-impersonation (safe account) scam": 15,
    "Pattern: possible account takeover": 10,
    "Pattern: BLIK payment to new recipient (friend-impersonation scam)": 10,
    "Pattern: possible investment scam": 10,
}
# Reasons that explain the result but carry no points.
ZERO_POINT_REASONS = {"No significant risk indicators"}
MANUAL_REVIEW_PREFIX = "Amount rule unavailable for "


def _read(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8") as source:
        return list(csv.DictReader(source))


TRANSACTIONS = _read(TRANSACTIONS_CSV)
EXPECTED = {row["transaction_id"]: row for row in _read(EXPECTED_CSV)}
IDS = [row["transaction_id"] for row in TRANSACTIONS]


def _reasons(expected: dict[str, str]) -> list[str]:
    return expected["expected_reasons"].split("|")


def _points(reason: str) -> int:
    if reason in ZERO_POINT_REASONS or reason.startswith(MANUAL_REVIEW_PREFIX):
        return 0
    return REASON_POINTS[reason]


# --- the dataset itself ------------------------------------------------------


def test_dataset_is_synthetic_complete_and_unambiguous():
    assert len(TRANSACTIONS) == len(set(IDS)) == len(EXPECTED) == 23
    assert set(IDS) == set(EXPECTED)
    for row in TRANSACTIONS:
        assert row["transaction_id"].startswith("GOLD-")
        assert row["customer_id"].startswith("GOLD-CUST-")
        assert row["merchant"].startswith("Synthetic ")
    for expected in EXPECTED.values():
        assert expected["expected_level"] in {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
        assert expected["expected_case"] in {"yes", "no"}
        assert expected["scenario"].strip()


def test_dataset_covers_every_documented_signal_and_level():
    listed = {reason for expected in EXPECTED.values() for reason in _reasons(expected)}
    assert set(REASON_POINTS) <= listed, set(REASON_POINTS) - listed
    assert {e["expected_level"] for e in EXPECTED.values()} == {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
    assert any(reason.startswith(MANUAL_REVIEW_PREFIX) for reason in listed)


# --- layer 1: rule engine ----------------------------------------------------


@pytest.mark.parametrize("row", TRANSACTIONS, ids=IDS)
def test_engine_matches_expected_result(row):
    expected = EXPECTED[row["transaction_id"]]
    result = score_transaction(row)

    assert result["risk_score"] == int(expected["expected_score"]), expected["scenario"]
    assert result["risk_level"] == expected["expected_level"], expected["scenario"]
    assert result["reasons"] == _reasons(expected), expected["scenario"]


# --- layer 2: explanations ---------------------------------------------------


@pytest.mark.parametrize("transaction_id", IDS)
def test_listed_reasons_account_for_the_whole_score(transaction_id):
    """An analyst can rebuild the score from the reasons; nothing scores silently."""
    expected = EXPECTED[transaction_id]
    reasons = _reasons(expected)
    total = sum(_points(reason) for reason in reasons)
    score = int(expected["expected_score"])

    assert score == min(total, 100)
    if total == 0:
        # A zero score still explains itself: either "nothing found" or a manual-review note.
        assert len(reasons) == 1
    else:
        assert "No significant risk indicators" not in reasons


def test_engine_never_emits_an_undocumented_reason():
    for row in TRANSACTIONS:
        for reason in score_transaction(row)["reasons"]:
            _points(reason)  # KeyError for a reason missing from the README table


# --- layer 3: API and analyst case handling ----------------------------------


def _import(client: TestClient, headers: dict[str, str]):
    return client.post(
        "/api/transactions/import",
        headers=headers,
        files={"file": ("golden.csv", TRANSACTIONS_CSV.read_bytes(), "text/csv")},
    )


def _expected_case_ids() -> set[str]:
    return {tid for tid, e in EXPECTED.items() if e["expected_case"] == "yes"}


def _cases_by_transaction(client, headers) -> dict[str, dict]:
    cases = client.get("/api/cases", headers=headers).json()
    return {case["transaction"]["transaction_id"]: case for case in cases}


def test_import_scores_every_row_and_opens_cases_only_for_high_and_critical(client, auth_headers):
    response = _import(client, auth_headers)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "imported": len(TRANSACTIONS), "skipped": 0, "created_cases": len(_expected_case_ids()),
    }

    stored = client.get("/api/transactions", headers=auth_headers).json()
    assert {row["transaction_id"] for row in stored} == set(IDS)
    for row in stored:
        expected = EXPECTED[row["transaction_id"]]
        assert row["risk_score"] == int(expected["expected_score"]), row["transaction_id"]
        assert row["risk_level"] == expected["expected_level"], row["transaction_id"]
        assert row["reasons"] == _reasons(expected), row["transaction_id"]
        assert row["status"] == "NEW"

    cases = _cases_by_transaction(client, auth_headers)
    assert set(cases) == _expected_case_ids()
    for transaction_id, case in cases.items():
        assert case["priority"] == EXPECTED[transaction_id]["expected_level"]
        assert case["status"] == "NEW"
        assert case["assigned_to"] == "Tier 2 Fraud Operations"

    # The risk-level filter the analyst queue uses returns the same split.
    for level in ("LOW", "MEDIUM", "HIGH", "CRITICAL"):
        listed = client.get("/api/transactions", headers=auth_headers, params={"risk_level": level}).json()
        assert {row["transaction_id"] for row in listed} == {
            tid for tid, e in EXPECTED.items() if e["expected_level"] == level
        }


def test_reimport_changes_nothing_and_keeps_analyst_decisions(client, auth_headers):
    assert _import(client, auth_headers).status_code == 200
    case_id = _cases_by_transaction(client, auth_headers)["GOLD-10-SAFE-ACCOUNT"]["id"]
    assert client.patch(f"/api/cases/{case_id}", headers=auth_headers,
                        json={"status": "INVESTIGATING", "notes": "Customer called back."}).status_code == 200

    again = _import(client, auth_headers)

    assert again.json() == {"imported": 0, "skipped": len(TRANSACTIONS), "created_cases": 0}
    cases = _cases_by_transaction(client, auth_headers)
    assert set(cases) == _expected_case_ids()
    assert cases["GOLD-10-SAFE-ACCOUNT"]["status"] == "INVESTIGATING"
    assert cases["GOLD-10-SAFE-ACCOUNT"]["notes"] == "Customer called back."


def _viewer_headers(client: TestClient) -> dict[str, str]:
    with SessionLocal() as db:
        db.add(models.Analyst(email="viewer@example.com", full_name="Viewer",
                              password_hash=hash_password("viewer-golden-password"), role="viewer"))
        db.commit()
    token = client.post("/api/auth/login", json={"email": "viewer@example.com", "password": "viewer-golden-password"})
    assert token.status_code == 200, token.text
    return {"Authorization": f"Bearer {token.json()['access_token']}"}


def test_analyst_works_the_golden_cases_to_a_decision(client, auth_headers, analyst):
    assert _import(client, auth_headers).status_code == 200
    cases = _cases_by_transaction(client, auth_headers)
    open_before = client.get("/api/reports/summary", headers=auth_headers).json()["open_cases"]
    assert open_before == len(_expected_case_ids())

    # Each decision moves the case and the transaction to their documented states.
    decisions = [
        ("GOLD-10-SAFE-ACCOUNT", "INVESTIGATING", "ESCALATED", "Calling the customer on a known number"),
        ("GOLD-13-EVERYTHING", "RESOLVED", "REVIEWED", "Confirmed fraud, card blocked"),
        ("GOLD-08-HIGH-FLOOR", "FALSE_POSITIVE", "CLEARED", "Customer confirmed the purchase"),
    ]
    for transaction_id, case_status, transaction_status, reason in decisions:
        case = cases[transaction_id]
        response = client.patch(f"/api/cases/{case['id']}", headers=auth_headers,
                                json={"status": case_status, "reason": reason})
        assert response.status_code == 200, response.text
        assert response.json()["status"] == case_status
        assert response.json()["updated_by"] == analyst.email
        assert client.get(f"/api/transactions/{case['transaction_id']}",
                          headers=auth_headers).json()["status"] == transaction_status

        history = client.get(f"/api/cases/{case['id']}/history", headers=auth_headers).json()
        assert history["complete"] is True
        assert [e["event_type"] for e in history["events"]] == ["CREATED", "UPDATED"]
        update = history["events"][1]
        assert (update["previous_status"], update["new_status"]) == ("NEW", case_status)
        assert (update["actor"], update["reason"]) == (analyst.email, reason)

    summary = client.get("/api/reports/summary", headers=auth_headers).json()
    # INVESTIGATING is still open; RESOLVED and FALSE_POSITIVE are closed.
    assert summary["open_cases"] == open_before - 2

    # Scores never change because of an analyst decision.
    for row in client.get("/api/transactions", headers=auth_headers).json():
        assert row["risk_score"] == int(EXPECTED[row["transaction_id"]]["expected_score"])

    # A read-only viewer sees the decisions but cannot change them.
    viewer = _viewer_headers(client)
    target = cases["GOLD-09-ACCOUNT-TAKEOVER"]
    assert client.patch(f"/api/cases/{target['id']}", headers=viewer,
                        json={"status": "RESOLVED"}).status_code == 403
    assert client.get(f"/api/cases/{target['id']}/history", headers=viewer).status_code == 200
    assert _cases_by_transaction(client, viewer)["GOLD-09-ACCOUNT-TAKEOVER"]["status"] == "NEW"
