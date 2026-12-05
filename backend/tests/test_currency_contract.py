"""Currency on POST /api/transactions: left out, sent without a value, or of the wrong type."""

import pytest

CURRENCY_BODY = {"transaction_id": "SYN-CUR", "customer_id": "CUST-SYN", "amount": 9000.01, "merchant": "Shop",
                 "merchant_category": "Groceries", "country": "Germany", "city": "Berlin", "channel": "CARD",
                 "transaction_date": "2026-03-01T10:00:00Z"}


@pytest.mark.parametrize("value,error_type", [
    (None, "missing"), ("", "missing"), ("   ", "missing"),          # present, but no value
    (978, "string_type"), (["EUR"], "string_type"), (True, "string_type"),  # a value of the wrong type
    ("EU", "string_too_short"), ("€UR", "value_error"),               # a string, but not a code
])
def test_currency_error_tells_missing_value_from_wrong_type(client, auth_headers, value, error_type):
    response = client.post("/api/transactions", json={**CURRENCY_BODY, "currency": value}, headers=auth_headers)

    assert response.status_code == 422
    assert [(e["loc"], e["type"]) for e in response.json()["detail"]] == [(["body", "currency"], error_type)]


@pytest.mark.parametrize("body,stored,flagged", [
    ({}, "USD", False),                 # field left out: the documented USD default, under USD 10 000
    ({"currency": "eur"}, "EUR", True),  # a valid code in any case: EUR 9 000.01 is above EUR 9 000
])
def test_currency_default_and_valid_codes_are_unchanged(client, auth_headers, body, stored, flagged):
    response = client.post("/api/transactions", json={**CURRENCY_BODY, **body}, headers=auth_headers)

    assert response.status_code == 201
    assert response.json()["currency"] == stored
    assert ("High amount" in response.json()["reasons"]) is flagged
