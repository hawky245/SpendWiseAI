# SpendWise AI

A local-first personal finance assistant for students: track money in and out, import bank
statements, watch budgets and savings goals, and ask an AI chatbot questions in plain English —
all stored in a SQLite file on your own machine.

Built with **Streamlit + SQLite**, with a **provider-independent AI layer** (NVIDIA NIM, OpenAI,
Gemini, Groq, OpenRouter or any OpenAI-compatible endpoint, switched by environment variables).

Currency is Indian Rupees (₹). No account, no cloud database, no telemetry.

---

## Features

| Area | What works today |
|---|---|
| **Onboarding** | Conversational setup (name, institution, income sources, current balance, savings target, minimum balance, priorities, CSV preference). Back / skip / edit-before-confirm, resumes mid-flow, saved to SQLite. |
| **Transactions** | Income, expense, refund (linkable to the original expense) and transfer entries; edit, two-step delete, search, type/category/date filters, sorting. Deterministic natural-language quick add (“got 2000 from parents, spent 200 on lunch and 100 on petrol”) with an editable review card — nothing saves until you confirm. |
| **CSV import** | Adaptive bank-statement importer: scores column aliases (never hardcoded formats), handles debit/credit, withdrawal/deposit, signed, Dr/Cr and single-amount layouts, infers DD/MM vs MM/DD, excludes balance columns, classifies transfers (TRF/FDRL/ATM) and refunds, flags unevidenced deposits, previews in an editable grid, detects duplicates, requires an explicit confirm. Multi-account statements are reported with masked account numbers. |
| **AI assistant** | Balance, spending and category questions; **affordability** (single or several purchases in one question); **monthly savings capacity**; transaction capture with confirmation. All money maths is computed in Python from SQLite; the model only classifies intent and explains computed figures. |
| **Budgets** | Per-category monthly limits with 75 / 90 / 100 % alert tiers, actual spend vs limit, create/edit/delete, dashboard summary. Each category is independent — one category's remaining amount is never used as a limit for another. |
| **Savings goals** | Goals with targets and deadlines, contributions (internal allocations that never move the real balance), progress charts, auto-complete at target. |
| **Insights** | Rule-based monthly analytics: category breakdown and trends, daily and weekday patterns, top merchants, recurring-payment detection, large-expense outliers, plus AI-written insight summaries when a key is configured. Thin data is reported honestly instead of being guessed. |
| **Settings** | Read-only view of the active provider, model, endpoint and whether a key is set, plus **Demo Data Management** — a confirmed, backed-up `Reset Demo User` that returns the app to a fresh onboarding state. Keys are never displayed, stored in the database or logged. |

## Technology stack

- Python 3.14 · Streamlit 1.67 · pandas · plotly · python-dotenv
- `openai` SDK used purely as an **OpenAI-compatible client** (`base_url` + Bearer key) — this is
  what makes provider switching a config change rather than a code change.
- SQLite (`database/spendwise.db`), created idempotently with `CREATE TABLE IF NOT EXISTS`.
- Tests: `unittest` + `streamlit.testing.v1.AppTest` (headless UI tests). No network in unit tests.

## Architecture

```
app.py            entry: page config → theme → init_db() → sidebar → page router (+ dashboard)
config.py         BASE_DIR, paths, theme colours, dotenv loading
database/         db.py (connection + schema) · profiles.py (onboarding CRUD) · transactions.py (SQL)
modules/          business logic, no Streamlit imports (unit-testable):
                    transaction_manager   validation gate for every write
                    balance_calculator    the balance engine and month ranges
                    transaction_parser    deterministic NL quick-add
                    csv_import            adaptive statement importer
                    onboarding_flow       pure onboarding state machine
                    insights              rule-based analytics engine
                    budget_manager / savings_manager
                    financial_analysis    affordability + savings-capacity maths (Python)
                    purchase_parser       splits "X for 50000 and Y for 2000" into items
                    question_router       deterministic rescue of mis-classified questions
                    intent_handler        validated contract → local action
                    financial_context     the ledger snapshot given to the model
                    ai_contracts / ai_exceptions
ai/               provider_config · api_keys · openai_compat_client · prompts · ai_client
ui/               styles · sidebar · onboarding · transactions · budgets · savings · insights · ai_assistant
sample_statements/ SYNTHETIC bank-statement fixtures used by the tests, together with
                    spendwise_student_bank_statement_test.csv in the project root — none of them
                    contain real customer data (the company-style file is a widely circulated
                    public forensic-training sample with deliberately fictional account numbers)
tests/            21 files, 437 tests (435 offline + 2 live provider checks)
```

Dependency direction: `ui/* → modules/* → database/*`; `ai/* → modules/*`. Business logic never
lives in `app.py`, and nothing outside `ai/` touches a provider SDK.

### Money rules (invariants)

```
Current balance = opening balance (financial_preference.current_balance)
                + Σ income − Σ expenses + Σ refund          (transfers excluded)
```

- Onboarding income sources are *expectations* and never affect the balance.
- Savings contributions are internal allocations — they do not create transactions.
- A negative balance is allowed and warned about, never silently blocked.
- “This month” always means the real calendar month (`insights.current_month_key()`), never the
  newest month that happens to have data.
- Every figure the AI quotes was computed by Python first; the provider cannot change it.

## Installation

```powershell
# From the project root (a venv/ already exists in this checkout)
.\venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt      # only if dependencies are missing
```

On a machine without the venv:

```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

## Configuration

The app runs fully **without** any AI key — transactions, CSV import, budgets, savings and
rule-based insights all work. Copy `.env.example` to `.env` to enable the assistant:

```ini
AI_PROVIDER=nvidia                       # nvidia | openai | gemini | groq | openrouter | custom
AI_API_KEY=...                           # legacy GOOGLE_API_KEY / GEMINI_API_KEY still accepted
AI_BASE_URL=https://integrate.api.nvidia.com/v1    # optional; per-provider defaults exist
AI_MODEL=nvidia/nemotron-3.5-bolt-e4b    # required for nvidia / openrouter / custom
AI_TIMEOUT_SECONDS=90                    # optional
```

| Provider | Default base URL | Default model |
|---|---|---|
| `nvidia` (alias `nim`) | `https://integrate.api.nvidia.com/v1` | must be supplied |
| `openai` | `https://api.openai.com/v1` | `gpt-4o-mini` |
| `gemini` (alias `google`) | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-2.5-flash` |
| `groq` | `api.groq.com/openai/v1` | `llama-3.3-70b-versatile` |
| `openrouter` | `https://openrouter.ai/api/v1` | must be supplied |
| `custom` | must be supplied | must be supplied |

Switching provider or model is a `.env` edit plus an app restart — no code change. `.env` and
`database/*.db` are git-ignored; keys live only in the environment.

## Run

```powershell
python -m streamlit run app.py                                # http://localhost:8501
python -m streamlit run app.py --server.port 8502              # the demo port used in this project
```

`database/spendwise.db` is created on first launch. Restart the app after editing `.env`.

## Data model: one local user, one SQLite file

SpendWise AI is a **single-user, local-first** app. There is no registration, no login, no
session token and no server-side account: the entire ledger lives in one SQLite file
(`database/spendwise.db`) inside this project folder, and everything — balance maths, budgets,
insights — is computed locally in Python. Nothing is uploaded, and the only outbound network call
is the AI provider request you opt into via `.env` (and that request carries only the minimal
figures/descriptions needed to answer your question).

Because of that design, one database equals one demo user. To demonstrate the product from the
first onboarding question, use **Settings → Demo Data Management → Reset Demo User**.

## Resetting the demo (Settings → Demo Data Management)

`Reset Demo User` deletes every user-specific row — student profile, income sources, onboarding
status, financial preferences, transactions, budgets, savings goals and contributions — so the app
returns to the initial onboarding screen.

- Two-step confirmation: press **Reset Demo User**, read the warning, then **type `RESET`** to
  unlock **Confirm reset**. **Cancel** aborts and deletes nothing.
- Before deleting, the database is copied with SQLite's online-backup API to
  `database_backups/spendwise_<timestamp>.db` (a git-ignored directory). If the backup fails, the
  reset aborts and nothing is deleted.
- Deletions run in one transaction, in foreign-key-safe child → parent order. No table is dropped,
  no schema is rebuilt and foreign-key enforcement stays on.
- Stale Streamlit session state and cached AI insights are cleared, then a success message confirms
  what was deleted and where the backup was written.
- `.env`, API keys, secrets, the theme and the rest of the app configuration are never touched.
- The feature is UI-only (`modules/demo_reset.py` → `ui/settings.py`); there is no HTTP endpoint or
  public API exposing it.

## Tests

```powershell
python -m unittest discover -s tests        # everything (live AI tests run when a key is set)
python -m unittest tests.test_live_ai       # optional: real call to the CONFIGURED provider
```

The suite is offline by design: every test points `Config.DATABASE_DIR`/`DATABASE_FILE` at a
temporary database and fakes the provider, so it never touches your ledger or the network.
`tests/test_integration_flows.py` additionally drives the real pages through `AppTest`
(onboarding → transactions → CSV import → assistant → budgets → savings → insights) and asserts
that the same figures appear on every screen.

Console note (Windows): `set PYTHONIOENCODING=utf-8` before running tests in a cp1252 terminal,
otherwise ₹ and emoji output can raise UnicodeEncodeError.

## Manual QA checklist (for a demo)

1. Fresh DB → dashboard asks onboarding questions; use **Back**, **Skip** and **Edit …** once,
   then Confirm & finish. Reload the page — you should be greeted by name, not re-onboarded.
2. Add income, expense, refund and transfer. Check the four header metrics and the caption
   `opening + income − expenses + refunds (transfers excluded)`.
3. Quick add: “got 3000 from parents, spent 150 on lunch and 100 on petrol” → review card →
   confirm → verify one row each, then delete one via the two-step control.
4. Import `sample_statements/company_style_statement.csv`, edit a row in the preview, confirm;
   import the same file again and check the duplicate warning and that nothing double-counts.
5. Ask the assistant: “What is my balance?”, “How much did I spend on food this month?”,
   “Can I afford headphones for 2000 and a game for 500?”, “How much can I realistically save
   every month?” — each answer must quote only figures you can see on the Dashboard/Insights.
6. Create a Food budget and a Shopping purchase question: the assistant must not use the Food
   budget to cap a Shopping item.
7. Create a savings goal and add contributions: the current balance must not change.
8. Open Insights, switch months (including the current month with no activity → zeros plus a
   no-activity message), and confirm the charts match the transactions page.
9. Settings: provider/model/endpoint shown, key shown only as “API key set: Yes” — no key text.
10. Delete a whole month of data by editing/deleting rows and confirm the Dashboard, Insights and
    assistant all agree afterwards.
11. Settings → **Demo Data Management**: press *Reset Demo User*, press **Cancel** and verify nothing
    was deleted; then repeat, type `RESET`, press **Confirm reset**. The app should land back on the
    first onboarding question with a success message naming the new file in `database_backups/`.

## Known limitations (honest list)

- **NL quick-add**: only the first amount per clause becomes a transaction when there is no
  separator (“spent 200 on lunch 100 on petrol” drops the second); dates spoken in quick-add are
  not parsed (saved as today); refund-to-expense linking needs the form; worded amounts
  (“two thousand”) are not supported; keyword categories are English/India-centric.
- **Purchase parsing**: “2 monitors for 12000 each” is read as ₹12,000 — quantity multiplication
  is deliberately not guessed. Model names glued to digits (PS5, S24) stay in the item name and
  their digits are never treated as prices.
- **Categories**: the app's expense taxonomy has no Electronics/Phones category, so a PlayStation
  or phone is classified as `Other` unless you add the category.
- **Affordability** needs ≥2 months of records for the monthly-surplus check; with less history it
  says so instead of estimating. Savings-capacity suggestions refuse to run on <2 months.
- **Insights** deliberately suppresses pattern claims below 4 transactions in a month, and
  weekday/merchant claims without repeats.
- **AI quality depends on the configured model.** Small models misroute more often; the
  deterministic router and Python maths keep the *numbers* right, but wording quality varies.
  Non-NVIDIA providers have not been live-validated here — run `python -m unittest tests.test_live_ai`
  with your key before relying on one.
- No multi-currency, no recurring automatic entries, no cloud sync, no authentication
  (single local user), no PDF/Excel report export yet.
- **Multi-user accounts (Supabase/PostgreSQL auth) were considered and deliberately paused**: the
  project stays a single-user local SQLite app. Nothing in this codebase depends on a hosted
  database or an auth provider.
- Budget and savings summaries are rendered separately on the Dashboard and their own pages
  (duplicated presentation code, same underlying figures).

## Roadmap

Reports and export (PDF/Excel), recurring transactions, an optional overall monthly budget,
category management, and light multi-user support.
