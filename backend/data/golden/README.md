# Golden synthetic dataset

Every record here is invented (`GOLD-*` transaction ids, `GOLD-CUST-*` customers, `Synthetic *` merchants). Nothing comes from a real bank, card or customer.

| File | What it holds |
| --- | --- |
| `transactions.csv` | 23 transactions in the normal import format. It can be imported in the app like any other CSV. |
| `expected_results.csv` | For each transaction: the scenario, the expected score, risk level, whether a case is opened (`yes` only for HIGH and CRITICAL), and the expected reasons, separated by `|`, in the order the engine lists them. |

The expected values were worked out by hand from the rule table in the main README, not copied from the engine's output. `backend/tests/test_golden_dataset.py` checks them at three levels: the rule engine alone, the explanations (the documented points of the listed reasons add up to the score, capped at 100), and the API (import, auto-created cases, analyst decisions, case history, read-only viewer, re-import, report counts).

The set covers every documented signal and pattern, all four risk levels, the exact level boundaries (30 = MEDIUM, 60 = HIGH, 80 = CRITICAL), the score cap, the per-currency amount thresholds (at the limit and one cent above), values just below each signal threshold, a jurisdiction removed from the FATF grey list and a currency with no threshold.

When a rule changes on purpose, update the README rule table, the `REASON_POINTS` table in the test and the affected rows of `expected_results.csv` in the same change. A row that changes without a rule change is a regression.

This is a test of the rules against their own documentation, not a measure of fraud detection quality: the labels say what the rules should do, not whether a transaction was really fraud.
