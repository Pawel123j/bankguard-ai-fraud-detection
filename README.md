# BankGuard — analyst fraud dashboard demo

BankGuard is a portfolio demo for transaction review and case handling. An analyst can import a CSV, inspect explainable risk signals, update fraud cases, and export a summary. Its score comes from a transparent rule engine; there is no trained machine-learning model or confirmed-fraud ground truth.

## Start here

One local run from a clean checkout to a scored transaction and its case, checked end to end in the running app on 2026-12-04 with the synthetic boundary sample.

1. **Start the app.** Follow [Run locally](#run-locally): seed, start the API, start the frontend, then sign in at `http://localhost:5173` with the analyst account from the seed.
2. **Import the sample.** In *Transactions*, choose [`backend/data/demo_currency_boundary.csv`](backend/data/demo_currency_boundary.csv) and click *Import*: 5 transactions imported, 2 cases created.
3. **Read the score.** Search `DEMO-PLN-ABOVE` and select it: HIGH, 70/100, with its reasons listed (High amount, Foreign transaction, Night transaction, Multiple previous failed attempts). `DEMO-PLN-AT`, at exactly PLN 40,000.00, stays at 45.
4. **Work the case.** In *Cases*, the HIGH transaction has its own case under *NEW*. Move it to *INVESTIGATING* and save a note; both are still there after a page reload. Open *History* on the card to see each change with its author, time and reason.

![Transaction detail: DEMO-PLN-ABOVE scored HIGH 70/100 with its fraud reasons](docs/screenshots/start-here-transaction.png)

![Case board: the auto-created case moved to INVESTIGATING with an analyst note](docs/screenshots/start-here-case.png)

*Screenshots of the running app after the steps above. Every record is synthetic.*

![Fraud analyst dashboard with synthetic transactions](docs/screenshots/browser-dashboard.png)

![Risk report with per-currency totals and no FX conversion](docs/screenshots/browser-reports.png)

## Run locally

Requirements: Python 3.12 and Node.js 24, matching the tested CI runtimes.

### 1. Start the API and load demo data

```bash
cd backend
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export BANKGUARD_JWT_SECRET="$(python -c 'import secrets; print(secrets.token_urlsafe(48))')"
python seed.py
uvicorn app.main:app --reload
```

On Windows PowerShell, activate with `\.venv\Scripts\Activate.ps1` and set the secret with `$env:BANKGUARD_JWT_SECRET = (python -c "import secrets; print(secrets.token_urlsafe(48))")`.

The API runs at `http://127.0.0.1:8000`. The seed adds missing synthetic transactions and an analyst account; it does not delete existing transactions, cases or analyst notes. It prints a generated demo password once. Set `BANKGUARD_DEMO_PASSWORD` before seeding if you prefer to choose the password yourself. Set `BANKGUARD_DATABASE_URL` to store the SQLite database in another location.

### 2. Start the frontend

In another terminal:

Use Node.js 24, matching the frontend CI jobs. Install the locked dependencies:

```bash
cd frontend
npm ci
npm run dev
```

Open `http://localhost:5173`. Sign in with the email and password printed or configured during seeding. The session token lives in `sessionStorage` and is cleared on sign-out or when the API rejects it.

## What the demo demonstrates

- Protected analyst API routes with expiring JWTs and bcrypt password hashes
- Login throttling per client address: 10 attempts per 5-minute sliding window in one process. A blocked attempt gets `429` with `Retry-After`, the smallest whole number of seconds after which the next attempt is accepted. The oldest attempt leaves the window exactly when the window ends.
- CSV transaction import with UTC-normalized timestamps
- Rule-based scoring with a reason attached to each signal
- Searchable transaction monitoring and a case workflow with analyst notes
- Dashboard and report exports that keep currency amounts separate
- Repeatable local SQLite setup without Docker

CSV timestamps with an explicit offset are converted to UTC. Timestamps without an offset are interpreted as UTC. The report does not perform foreign exchange conversion: 100 USD and 100 PLN remain separate totals. The summary always lists every risk level and channel, at 0 when there are none; with no transactions it has no currency totals at all. The CSV export has three columns, `metric,value,currency`, in every row, with `currency` left empty for counts.

High-amount rules use illustrative thresholds of USD 10,000, EUR 9,000, GBP 8,000 and PLN 40,000. An amount is flagged only when it is strictly above the threshold for its own currency: PLN 40,000.00 is not flagged, PLN 40,000.01 is. These are policy examples, not live exchange rates or calibrated fraud thresholds. Other currencies are marked for manual review. Alerts are not proof of fraud.

## Rule set 2026-11

The scoring rules were reviewed against public 2026 fraud reporting: the FATF plenary of 28–30 October 2026, the UK Finance Annual Fraud Report 2026 (authorised push payment losses up 19%, investment scams the largest category), the BIK Raport Antyfraudowy 2026 (BLIK-code requests from hijacked social-media accounts are the most common scam in Poland) and Europol IOCTA 2026 (SIM-swap account takeover, mule networks).

| Signal | Points |
| --- | --- |
| High amount (per-currency threshold) | 25 |
| Foreign transaction | 15 |
| Night transaction | 10 |
| 3+ previous failed attempts | 20 |
| Device trust score below 40 | 20 |
| Suspicious merchant category (incl. crypto ATM, investment platform, gift cards) | 10 |
| FATF call for action: Iran, North Korea, Myanmar | 20 |
| Sanctioned jurisdiction: Russia, Belarus | 15 |
| FATF increased monitoring (18 jurisdictions, Oct 2026) or unknown location | 10 |
| `is_new_payee` – first payment to this payee | 15 |
| `payee_account_age_days` < 30 – possible money mule | 15 |
| `remote_access_detected` – remote-access/screen-sharing tool in session | 25 |
| `active_call_during_session` – customer on a call while paying | 15 |
| `recent_sim_swap` – SIM changed recently | 20 |
| Pattern: safe-account scam (call or remote access + new payee, TRANSFER/BLIK) | +15 |
| Pattern: account takeover (SIM swap + weak device or failed logins) | +10 |
| Pattern: BLIK to a new recipient (friend-impersonation scam) | +10 |
| Pattern: investment scam (new payee + crypto/investment merchant) | +10 |

Scores are capped at 100. The five new CSV columns and the `BLIK` channel are optional: older CSVs import unchanged, and existing SQLite databases get the new columns at startup. Nigeria, Bulgaria, Côte d'Ivoire, DR Congo and Monaco no longer carry a jurisdiction penalty because they left the FATF grey list. Jurisdiction lists change after each FATF plenary (February, June, October) and must be reviewed then.

## Docker Compose

Docker is optional for local use. To run the container demo, create `.env` from `.env.example`, set a private `BANKGUARD_JWT_SECRET` and choose `BANKGUARD_DEMO_PASSWORD`, then seed the named volume and start both services:

```bash
cp .env.example .env
docker compose run --rm backend python seed.py
docker compose up --build
```

The seed runs only when explicitly requested. Compose binds ports to loopback and stores SQLite data in the `bankguard-data` volume. Keep that volume when recreating containers.

## Checks

Backend tests use a temporary SQLite database:

```bash
cd backend
python -m pip install -r requirements-dev.txt
ruff check .
python -m pytest -q
```

The suite covers the scoring rules, API, authentication, backup, timestamp/currency contracts, import handling and idempotent seeding; `pytest` prints the current count. The quickest single check is the currency amount boundary, which needs no server, browser or network:

```bash
cd backend
python -m pytest -q tests/test_fraud_engine.py -k amount_threshold
```

All selected tests pass: 9,999.99 and 10,000.00 USD are not flagged, 10,000.01 is.

### Golden synthetic dataset

[`backend/data/golden/`](backend/data/golden/README.md) holds 23 synthetic transactions with a known expected result each: score, risk level, reasons in order and whether a case is opened. The expectations were derived by hand from the rule table above. One command checks the engine, the explanations and the analyst case flow against them, with no server, browser or network:

```bash
cd backend
python -m pytest -q tests/test_golden_dataset.py
```

Expected: 52 passed. The test also imports the file through the API and checks that exactly the 5 HIGH/CRITICAL transactions get a case, that INVESTIGATING keeps a case open while RESOLVED and FALSE_POSITIVE close it, that each decision is in the case history with its author and reason, that a `viewer` cannot change a case, and that a second import of the same file changes nothing. The same CSV can be imported in the app to see these results on screen.

**What the score is.** BankGuard scores with fixed, hand-written rules. "AI" is only part of the project name: there is no trained machine-learning model, no training data and no confirmed-fraud labels. The golden set checks that the rules do what this README says; it does not measure how well they catch real fraud.

The frontend checks and production build need the locked dependencies first:

```bash
cd frontend
npm ci
npm run lint
npm run build
```

The Playwright scenario signs in, imports the sample CSV, saves case notes and status, exercises a failed-write retry, then checks logout and invalid-token behavior. It refreshes the screenshots shown above:

Chromium runs with its sandbox enabled. CI uses the runner's installed Google
Chrome; local runs can use a compatible sandboxed Chromium executable.

```bash
cd frontend
VITE_API_BASE_URL=http://127.0.0.1:18321 npm run build
cd ..
backend/.venv/bin/python -m pip install -r e2e/requirements.txt
E2E_API_PYTHON="$(pwd)/backend/.venv/bin/python" PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/path/to/chromium backend/.venv/bin/python -m pytest -q e2e
```

## Boundaries

Recovery checks (2026-11-16): 105 backend tests (154 after the 2026-11 rule set update), frontend clean install/types/build
and the real FastAPI/SQLite browser scenario passed locally. Dependency checks
reported zero known vulnerabilities in 61 installed Python packages and the npm
lockfile. CI repeats both dependency audits and builds/runs the Compose images
with a disposable seeded volume. The recovery branch preserves the frontend
dependency changes from PR #3 and the currency/seed fixes already merged by PR #4.
Final CI evidence belongs to the recovery PR's exact commit; a Compose health
smoke test does not establish production hosting or detector accuracy.

### Demo data, access and visibility

| Element | Source | What is written, and where | Who can see it |
|---|---|---|---|
| Transactions | `backend/data/sample_transactions.csv` (synthetic) or a CSV you import | rows in the SQLite file from `BANKGUARD_DATABASE_URL` (`backend/bankguard.db` by default, git-ignored) | any signed-in account |
| Boundary sample | `backend/data/demo_currency_boundary.csv` (synthetic, `DEMO-*` ids) | same database once imported | any signed-in account |
| Analyst account | `seed.py`: `BANKGUARD_DEMO_EMAIL`, `BANKGUARD_DEMO_PASSWORD` | bcrypt hash in `analysts`. A generated password is printed **once** to the terminal that ran the seed | whoever sees that terminal |
| Signing key | `BANKGUARD_JWT_SECRET` (environment or `.env`, git-ignored) | nowhere | process environment only |
| Session token | `POST /api/auth/login` | browser `sessionStorage`. The payload (email, name, expiry) is signed, not encrypted | the browser tab |
| Case notes and decisions | analyst input | `fraud_cases`, with `updated_by` | any signed-in account |
| Case history | every case creation and saved change | `fraud_case_events`, append-only: previous/new status and assignee, saved notes, optional reason, author e-mail, UTC time | any signed-in account, including `viewer` |
| Request log | uvicorn | stdout: method, path **and query string** (e.g. `?search=`), status. No bodies, passwords or tokens | whoever reads the server output |
| Report export | Reports page | a file downloaded by the browser | the person exporting |
| Snapshots | `python -m app.backup` | a new file with mode 0600 | the file owner |

Imported, the boundary sample gives PLN 39,999.99 and 40,000.00 → MEDIUM (45), PLN 40,000.01 → HIGH (70, "High amount"), and the same 9,000.01 as USD → MEDIUM but as EUR → HIGH.

Minimal access for the demo is one `analyst` account (import and case updates). A `viewer` account can read everything but write nothing; there is no command that creates one, so add it in the database if needed. Use only synthetic data: search terms reach the request log, and every signed-in account sees every transaction.

The country rule adds points for a transaction's *location*. It is a scoring input, not evidence of fraud, and it says nothing about a customer's nationality. Its effect on different groups of customers has not been measured.

The included transactions are synthetic. Risk thresholds are illustrative, reports do not convert currencies, and this project is not a bank service or a validated fraud model. The browser stores the short-lived session token in `sessionStorage`; use a server-managed `httpOnly` cookie and a production database before any real deployment.

`currency` is optional: a transaction (or a CSV without a `currency` column) that leaves it out is USD. Sent without a value (`null`, `""`, blank) it is rejected as `missing`, and a non-string value such as `978` as `string_type`, so neither is silently scored against the USD threshold. The CSV import reports any invalid row only by its number.

## License

All rights reserved. © 2026 Paweł Jankowicz. No use, copying, modification or distribution without written permission. See [LICENSE](LICENSE).

## Role i rozliczalność (2026-11)

- `analysts.role`: `analyst` (pełny dostęp) lub `viewer` (tylko odczyt — import, nowe transakcje i decyzje w sprawach zwracają 403). Istniejące konta dostają `analyst` automatycznie przy starcie (dodanie kolumny jest idempotentne).
- Każda zmiana sprawy zapisuje `updated_by` (e-mail analityka). `PATCH` z wartościami, które sprawa już ma (np. ponowienie po zgubionej odpowiedzi), zwraca 200 i sprawę bez zmian — nie przepisuje `updated_by` ani `updated_at`.
- Historia sprawy: każde utworzenie sprawy i każda zapisana zmiana (status, osoba przypisana, notatki) dopisuje wpis do `fraud_case_events` z poprzednim i nowym statusem oraz przypisaniem, autorem (e-mail), czasem UTC i opcjonalnym uzasadnieniem (`reason` w `PATCH /api/cases/{id}`, do 1000 znaków; trafia tylko do historii). `GET /api/cases/{id}/history` zwraca wpisy chronologicznie, także dla roli `viewer`. Ponowienie `PATCH` bez zmiany i samo uzasadnienie bez zmiany nie tworzą wpisu.
- Sprawy sprzed dziennika historii pozostają dostępne bez zmian. Ich historia ma `complete: false` i jeden odtworzony wpis `CREATED` (`recorded: false`) z samym czasem utworzenia; stan sprzed pierwszej zapisanej zmiany widać w polach `previous_*` tej zmiany. Wcześniejszych zmian nie da się odtworzyć i API ich nie zmyśla.
- W panelu *Cases* każda karta ma pole osoby przypisanej (przekazanie sprawy), pole uzasadnienia zmiany i rozwijaną sekcję *History*. Scenariusz Playwright sprawdza przekazanie sprawy między dwiema osobami, jej zamknięcie przez drugą osobę i odtworzenie historii po przeładowaniu strony.

  ![Historia sprawy: przekazanie i zamknięcie przez drugą osobę, z autorem, czasem i uzasadnieniem](docs/screenshots/case-history.png)
- Listy `/api/transactions` i `/api/cases` przyjmują `limit` (domyślnie 500, maks. 1000) i `offset`.
- `/api/transactions` sortuje po `sort_by`/`sort_order`, a remisy (np. ta sama `transaction_date`) rozstrzyga `id` rosnąco — kolejne strony `offset` nie powtarzają ani nie pomijają wierszy.
- Frontend (nginx) wysyła CSP i nagłówki bezpieczeństwa — `connect-src` musi obejmować adres API z `VITE_API_BASE_URL` (`frontend/nginx.conf`).
