"""API smoke tests. Auth-specific behaviour lives in test_auth.py."""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_health_endpoint_is_public(client: TestClient):
    """Health must stay reachable without a token — probes do not log in."""
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_dashboard_stats_on_an_empty_database(client: TestClient, auth_headers):
    response = client.get("/api/dashboard/stats", headers=auth_headers)

    assert response.status_code == 200
    payload = response.json()
    assert payload["total_transactions"] == 0
    assert payload["risk_distribution"] == {
        "LOW": 0,
        "MEDIUM": 0,
        "HIGH": 0,
        "CRITICAL": 0,
    }


# Six synthetic rows whose scores were counted by hand from the documented weights:
#   A  USD 25 000, foreign, night, 4 failures, trust 10, electronics, Nigeria -> 110, capped 100 CRITICAL
#   B  EUR 9 000.01 (> EUR 9 000), foreign, night, 3 failures                  ->  70 HIGH
#   C  PLN 40 000.00 (not > PLN 40 000), foreign, night, 3 failures            ->  45 MEDIUM
#   D  GBP 100, nothing                                                         ->   0 LOW
#   E  JPY 1 000 000 (no JPY rule: manual review, no points), foreign           ->  15 LOW
#   F  USD 50, night, 3 failures, trust 30, crypto exchange, Russia             ->  70 HIGH
HAND_COUNTED_BATCH = (
    "transaction_id,customer_id,amount,currency,merchant,merchant_category,country,city,channel,"
    "transaction_date,is_foreign,is_night_transaction,previous_failed_attempts,device_trust_score\n"
    "SYN-A,CUST-1,25000,USD,Shop,Electronics,Nigeria,Lagos,ONLINE,2026-03-01T02:00:00Z,true,true,4,10\n"
    "SYN-B,CUST-2,9000.01,EUR,Shop,Groceries,Germany,Berlin,CARD,2026-03-01T03:00:00Z,true,true,3,90\n"
    "SYN-C,CUST-3,40000.00,PLN,Shop,Groceries,Germany,Berlin,CARD,2026-03-01T04:00:00Z,true,true,3,90\n"
    "SYN-D,CUST-4,100,GBP,Shop,Groceries,United Kingdom,Leeds,CARD,2026-03-01T05:00:00Z,false,false,0,90\n"
    "SYN-E,CUST-5,1000000,JPY,Shop,Groceries,Japan,Osaka,TRANSFER,2026-03-01T06:00:00Z,true,false,0,90\n"
    "SYN-F,CUST-6,50,USD,Shop,Crypto Exchange,Russia,Kazan,ATM,2026-03-01T07:00:00Z,false,true,3,30\n"
).encode()


def test_alarm_counts_match_a_hand_counted_batch(client: TestClient, auth_headers):
    upload = {"file": ("batch.csv", HAND_COUNTED_BATCH, "text/csv")}
    # The console shows this verbatim: "Imported 6 transactions, skipped 0, created 3 cases."
    assert client.post("/api/transactions/import", headers=auth_headers, files=upload).json() == {
        "imported": 6, "skipped": 0, "created_cases": 3}
    assert client.post("/api/transactions/import", headers=auth_headers, files=upload).json() == {
        "imported": 0, "skipped": 6, "created_cases": 0}

    stats = client.get("/api/dashboard/stats", headers=auth_headers).json()
    assert stats["total_transactions"] == 6
    assert stats["high_risk_transactions"] == 3  # A, B, F
    assert stats["critical_alerts"] == 1  # A
    assert stats["open_fraud_cases"] == 3
    assert stats["risk_distribution"] == {"LOW": 2, "MEDIUM": 1, "HIGH": 2, "CRITICAL": 1}
    assert [t["transaction_id"] for t in stats["recent_alerts"]] == ["SYN-F", "SYN-B", "SYN-A"]
    # The "Critical alerts" card links to the CRITICAL filter; both must agree.
    critical = client.get("/api/transactions?risk_level=CRITICAL", headers=auth_headers).json()
    assert [t["transaction_id"] for t in critical] == ["SYN-A"]

    # Closing a case removes it from the open queue; the alert itself still counts.
    case_f = next(c for c in client.get("/api/cases", headers=auth_headers).json()
                  if c["transaction"]["transaction_id"] == "SYN-F")
    client.patch(f"/api/cases/{case_f['id']}", json={"status": "FALSE_POSITIVE"}, headers=auth_headers)
    after = client.get("/api/dashboard/stats", headers=auth_headers).json()
    assert (after["open_fraud_cases"], after["high_risk_transactions"], after["critical_alerts"]) == (2, 3, 1)
