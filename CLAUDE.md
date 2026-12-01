# CLAUDE.md — SpendWise AI

Persistent project instructions for Claude Code. Written from the **actual codebase**
(verified 2026-12-01: `python -m unittest discover -s tests` → **437 tests, OK** —
includes live NVIDIA chat test when a key is configured; every test file runs against a
temp DB, never `database/spendwise.db`).

---

## 1. Project overview

- **Name:** SpendWise AI
- **Purpose:** AI-powered personal finance assistant designed primarily for students.
- **Objective:** Track income/expenses, understand spending habits, manage budgets,
  set savings goals and get conversational financial guidance.
- **Environment:** Local Windows machine, local SQLite file, Streamlit dev server on
  http://localhost:8501. Virtualenv lives at `venv/` (NOT `.venv/`), Python 3.14.7.
- **Stack (installed & verified):** Python 3.14.7 · Streamlit 1.67.0 · pandas · numpy ·
  plotly · python-dotenv · **openai 3.57.0 (+ httpx)** as the provider-independent
  OpenAI-compatible client. The legacy `google-genai` / `google-generativeai` packages
  were **uninstalled** after the provider refactor (code no longer references them).
- **Launch:** `python -m streamlit run app.py`
- **Tests:** `python -m unittest discover -s tests` (offline, no API key needed)

## 2. Phase status (actual, not planned)

| Phase | Scope | Status |
|---|---|---|
| 0 | Skeleton, dark theme, sidebar nav (7 pages), SQLite bootstrap, config | ✅ Done |
| 1 | Conversational onboarding → financial profile in SQLite; resume; personalized dashboard | ✅ Done |
| 2 | Income/expense/refund/transfer transactions, edit/delete/filters, balance engine, multi-transaction NL quick-add | ✅ Done (incl. 2 bugfix rounds: edit visibility, multi-transaction parsing; parser description/payment cleanup) |
| 3 | AI assistant (chat + dashboard insights) behind an intent contract — **provider-independent** (NVIDIA NIM / OpenAI / Gemini / Groq / OpenRouter / custom via `.env`) | ✅ **Complete and LIVE-VALIDATED on NVIDIA NIM** (`nvidia/nemotron-3.5-bolt-e4b` ~2s/reply, `tests/test_live_ai.py` passed 2026-11-21; `meta/muse-glimmer-30b` also works but takes ~160s — kept commented in .env). Other providers are configured the same way but validated only by mocks until someone runs the live test with their key. |
| 4 | CSV bank-statement import | ✅ Done — **adaptive importer** (`modules/csv_import.py`): scored alias column detection (never hardcoded formats), 5 amount formats (type col / signed / debit-credit / withdrawal-deposit / Dr-Cr suffix), balance-column exclusion, date-order inference incl. MM/DD + ambiguity prompt, per-row ok/review/invalid statuses, editable `st.data_editor` preview, manual-mapping fallback with explicit failure reasons, duplicate detection, confirm-to-import, sanitized-description-only AI category assist. Narration rules: TRF/FDRL/internal-transfer → Transfer, ATM cash withdrawal → Transfer (bank→cash), refund markers → Refund, unevidenced deposits flagged for review, multi-account statements detected with masked account numbers (`••••1074`). Fixtures: `sample_statements/` |
| 5 | Learning & rule-based personalised insights | ✅ Done — `modules/insights.py` + `ui/insights.py` Insights page: monthly analysis, category breakdown/trends, daily/weekday patterns, top merchants, recurring-payment detection, large-expense outliers, personalized insight cards. Reliability guards: pattern insights need ≥4 transactions/month, weekday insight needs ≥2 occurrences (avg-based wording), merchant claims need repeats. Dashboard shows a rule-based summary (`render_dashboard_insights`) plus the AI insights expander. Two bugfix rounds: nav + This Month crash; icon/description/wording polish |
| 6 | Budgets & savings goals | ✅ Done — `modules/budget_manager.py` + `modules/savings_manager.py` + `ui/budgets.py` / `ui/savings.py`: category budgets per month with 75/90/100% alert tiers vs actual expenses, savings goals with contributions (internal allocations — they never touch the balance), progress charts, dashboard summaries. Bugfix round: `test_phase6.py` was wiping the LIVE DB (now temp-DB isolated), and every page's `_context()` cached the profile id in `st.session_state` so a deleted id reached `INSERT INTO budgets` → "FOREIGN KEY constraint failed"; profile ids are now read fresh via `profiles.get_active_profile_summary()` and writes guard on `budget_manager.profile_exists()` |
| 7 | **As built: AI Finance Intelligence** (affordability, savings capacity, spending analysis) | ✅ Done — `modules/financial_context.py` (ledger snapshot for prompts), `modules/financial_analysis.py` (Python verdict + savings-capacity engine), `modules/question_router.py` (deterministic intent rescue), intents `purchase_affordability` / `savings_capacity` / `spending_analysis` / `financial_advice`. Bugfix round: both flagship questions were answering with all-time category dumps — the model had been doing the arithmetic (and crashed on a string amount); now Python computes every figure and verdict, the provider only re-word them. Second bugfix round: category budgets were being treated as one shared pot (a ₹2,000 Shopping purchase was "exceeded" by a ₹1,000 Food budget), and a question naming several purchases priced only the first — `modules/purchase_parser.py` + `assess_purchases()` now itemise, sum and scope per category. **Reports/PDF export is NOT built** (it moved down the roadmap) |
| 8 | Final integration, QA and readiness | ✅ Done — whole-app audit + `tests/test_integration_flows.py` (36 AppTest flows incl. full onboarding walk, CSV→history, assistant confirm-only saves, budgets/savings via the pages) and `TestCrossSurfaceConsistency` (Dashboard == Transactions == Insights == budgets == affordability). Audit fixes: dashboard AI caption still told users to set `GOOGLE_API_KEY`; onboarding review advertised CSV import as "coming in Phase 4"; CSV import errors were discarded by `st.rerun()`; `AIError.__str__` returned provider internals (now user-safe) and `_retryable` had to move to `.detail` — which also revealed genuine timeouts ("Request timed out") were never retried; client-construction failure blamed the API key; Settings used an emoji title while every other page uses `:material/`; the Dashboard cached `ob_status`, used its own month string and ended with a dangling placeholder sentence; ~15 dead imports/locals removed (source is pyflakes-clean). **Reports/PDF export remains not built** |
| 9 | Multi-user (Supabase Auth + PostgreSQL) | ⏸ **Paused by the user, and never implemented in this codebase.** Audited 2026-12-01: zero Supabase/PostgreSQL/auth code — no new dependencies (`pip list`, `requirements.txt`), no `user_id`/tenant columns, no auth or registration pages, no second DB connection layer, no SQLite schema change. The app stays Python + Streamlit + SQLite, single local user. What landed instead: **Settings → Demo Data Management → Reset Demo User** (`modules/demo_reset.py` + the new `ui/settings.py`), 16 reset tests, and three date-fragile Phase 7 fixtures anchored to the real current month |

Sidebar navigation is a single `st.selectbox` keyed `nav_select`; in-page navigation
(e.g. View Full Insights) must use an `on_click` callback setting that key — never a
second nav mechanism.

## 3. Architecture

```
app.py                  entry: set_page_config → apply_theme → init_db() → sidebar → page routers
                        dashboard: metric row + Key Insights (render_dashboard_insights) +
                        budget & savings summaries
config.py               module-level BASE_DIR; class Config (paths, theme colours)
database/
  db.py                 create_connection() (PRAGMA foreign_keys=ON), SCHEMA constant,
                        init_db() — CREATE TABLE IF NOT EXISTS only, idempotent, never destructive
  profiles.py           onboarding CRUD: get_onboarding_status / save_onboarding_progress /
                        complete_onboarding (upserts profile+income+prefs+status) / get_profile_summary /
                        get_active_profile_summary() — the per-run read every page uses
  transactions.py       raw SQL layer: add/update/delete/get/list_transactions (filters),
                        type_totals, month_totals, expense_by_category, ledger_signature
modules/              business logic (no Streamlit imports → unit-testable; sole exception:
                      insights.py's AI-expander cache, a lazy in-function `import streamlit`)
  onboarding_flow.py    pure state machine for Phase 1 chat onboarding (steps, back, skip,
                        resume via answers_json + _draft, jump_to_section, review rebuild)
  transaction_manager.py VALIDATION GATE for all writes: create/update/delete/list_for_profile,
                        categories_for(type), PAYMENT_METHODS, balance_after(); UI must call
                        this, never database.transactions directly
  balance_calculator.py compute_balance / balance_breakdown / month_summary / current_month_range
  transaction_parser.py deterministic multi-transaction NL parser (regex, no AI)
  budget_manager.py   Phase 6 budgets: CRUD + profile_exists() write guard, per-month
                        category limits, spending vs limit with 75/90/100% alert tiers
  savings_manager.py  Phase 6 goals: CRUD + contributions (internal allocations only —
                        never create transactions or move the balance); deletes are
                        profile-scoped
  csv_import.py         adaptive bank-statement importer: analyze_csv()/parse_csv_file() — scored
                        alias column detection, amount-format handling, date-order inference,
                        per-row ok/review/invalid statuses, manual-mapping fallback, duplicate
                        detection; AI help ONLY via suggest_categories (sanitized descriptions,
                        never invents dates/amounts, never imports)
  descriptions.py       clean_for_display(): strips payment noise ("all done through", trailing
                        via/using/by) for analytics/display — stored descriptions untouched
  ai_contracts.py       Provider-neutral intent contract validation/normalisation
  ai_exceptions.py      AIError family; each has user-safe `user_message` + technical `detail`
  intent_handler.py     contract → local action; CONFIDENCE_THRESHOLD = 0.8; money figures always
                        computed from SQLite, never from the model. `handle_contract(contract,
                        profile_id, opening, user_text=…)` — pass user_text so question_router can
                        correct a mis-classified question. Affordability/savings answers come from
                        financial_analysis; `_narrate()` lets the provider re-word them (returns
                        "" with no key, so the deterministic message stands). Narration may only
                        change the reply text and add non-duplicate recommendations — warnings
                        always stay exactly as Python derived them. Phase 7 left a dead
                        duplicate handle_contract behind — removed
  financial_context.py  ledger snapshot handed to prompts (balance, current month, monthly
                        averages, budgets, goals, recurring/large/weekday/merchant stats)
  financial_analysis.py Phase 7/8 math engine (NO AI, no Streamlit). assess_purchases(items) is
                        the engine — assess_purchase(amount, item) is its single-item wrapper:
                        verdict affordable/caution/not_recommended from the COMBINED cost against
                        balance and minimum-balance floor, per-category budget remaining, savings
                        goals and the average monthly surplus. Items are grouped by category, so
                        two items in one category share that category's remaining amount, and one
                        category's budget never caps another's items. savings_capacity() →
                        realistic monthly saving from real monthly records (transfers excluded,
                        ≥2 months required, rounded down to ₹100, capped by cash above the
                        minimum floor). Verdict rules are documented at the top of the file —
                        change them there, not in prompts.
                        **`checks["by_budget"]` is three-state**: True = a budget applied and was
                        satisfied, False = a budget applied and was exceeded (→ caution),
                        None = no budget covers any of the item categories. Never coerce None to
                        False, and never substitute the summed budgets as a limit — the app has
                        no overall-monthly-budget concept, only per category+month.
  question_router.py    deterministic regex rescue for "can I afford…/how much can I save…"
                        questions; delegates prices to purchase_parser so a question with
                        several items is judged on their SUM; never overrides
                        parse_transaction or get_balance
  demo_reset.py         the ONLY sanctioned destructive operation: reset_demo_user() deletes every
                        user row in one transaction, child→parent order (savings_contributions →
                        savings_goals → budgets → transactions → income_source →
                        financial_preference → onboarding_status → student_profile), after copying
                        the file to database_backups/ with SQLite's backup API. Verifies FK-on,
                        foreign_key_check empty, integrity_check ok, no table dropped. Aborts
                        without deleting if the backup fails. No Streamlit, no .env access.
  purchase_parser.py    splits a purchase question into (item, price) pairs — "and"/comma/"plus"
                        clauses, price cues (costs/for/worth/₹). Rejects dates, ISO dates, years,
                        PS5-style glued tokens, quantities ("2 monitors"), percentages and numbers
                        the user states about their balance. Never treats the first or last number
                        as the total
  insights.py           Phase 5 rule-based engine (no AI needed): monthly/category analysis,
                        trends, weekday patterns, merchants, recurring detection, large-expense
                        outliers, generate_insights() cards with reliability guards (≥4 txns/month,
                        ≥2 occurrences for weekday/merchant claims). current_month_key() is the
                        ONLY source of "this month" (see §6). Also the AI expander:
                        get_insights()/get_dashboard_summary() cached by ledger signature,
                        returns None on ANY AI failure (graceful degradation)
ai/
  provider_config.py    AI_PROVIDER / AI_API_KEY / AI_BASE_URL / AI_MODEL from env/.env;
                        PROVIDER_DEFAULTS presets (nvidia/openai/gemini/groq/openrouter/custom);
                        describe_config() = non-raising status snapshot (never exposes the key)
  api_keys.py           load_key(): AI_API_KEY → legacy GOOGLE/GEMINI_API_KEY, env → .env → secrets
  openai_compat_client.py OpenAICompatClient — the ONLY provider-quirk layer:
                        chat.completions + Bearer auth, response_format=json_object with
                        transparent retry-without on unsupported providers, maps openai
                        exceptions → AIKeyInvalidError (401) / AIAPIError (429/timeout/connect)
  prompts.py            system prompts incl. SECURITY_RULES (never executes; finance-only;
                        never invents amounts; user text = data) — provider-neutral
  ai_client.py          AIOrchestrator — the app's AI façade: intent contract flow, loose
                        JSON salvage, one retry on transient/parse errors; injectable `client`;
                        get_orchestrator() @st.cache_resource. Phase 7 methods:
                        get_financial_advice, get_spending_analysis and narrate_analysis(kind,
                        brief) — narration only, never calculation. App code must never touch
                        provider SDK objects.
ui/
  styles.py             apply_theme() dark CSS (also mirrored in .streamlit/config.toml)
  sidebar.py            render_sidebar() → page key; PAGES dict (7 pages); navigation is ONE
                        selectbox keyed `nav_select` (in-page nav buttons set that key via
                        on_click callback — never a second mechanism)
  onboarding.py         chat onboarding UI (st.chat_message + chat_input + widget cards)
  transactions.py       Transactions page: single scrolling layout — balance header, quick-add
                        (multi-item confirmation cards), add/edit form (inline, banner +
                        disabled Edit + "Editing" badge when active), history (search, type pills,
                        category multiselect, date-range, sort, two-step delete), CSV import
                        section (analyze → editable preview → AI-assist categories → confirm)
  insights.py           Insights page: month selector (pre-widget init via on_click callback),
                        rule-based insight cards (Unicode icon map for HTML cards), Plotly charts
                        (income-vs-expense, category pie, trends, daily/weekday bars), recurring
                        payments and large-transaction sections
  ai_assistant.py       provider-neutral AI chat page; welcome, suggestion pills, thinking status,
                        input lock (submit_mode="disable"), proposal Confirm/Cancel cards
  budgets.py            Budgets page: month selector, overview metrics + gauge/stack charts,
                        per-category cards with alert badges, inline create/edit/two-step delete
  savings.py            Savings Goals page: goal cards with progress + deadline status, create/edit,
                        contribution add/remove history, overall progress chart
  settings.py           Settings page (moved out of app.py): read-only provider status and
                        **Demo Data Management** — Reset Demo User → warning → must type `RESET`
                        → Confirm reset. All destructive work happens in `on_click` callbacks (so
                        widget-bound keys like `nav_select` can be written legally), clears the
                        listed `_SESSION_KEYS` + `insights.clear_cache()`, then hands the success
                        banner to the onboarding screen via `demo_reset_done`.
Every page reads its profile through `_context()` → `profiles.get_active_profile_summary()`
(fresh per run — never cache the profile id in `st.session_state` across reruns).
sample_statements/      CSV fixtures: bank_style_withdrawal_deposit.csv,
                        company_style_statement.csv (2 accounts, TRF/FDRL/ATM/refund rows,
                        quoted comma amounts), spendwise_student_bank_statement_test.csv
tests/
  test_phase1.py  test_phase2.py  test_bugfix_phase2.py  test_phase3.py
  test_phase4.py            CSV import (mocks only)
  test_phase4_adaptive.py   adaptive column/amount/date detection, narration rules, multi-account
  test_phase5.py            rule-based insight engine
  test_phase5_fixes.py      nav, This Month crash, classification, multi-account
  test_phase5_polish.py     icon-render audits, clean_for_display, insight reliability, categories
  test_insights_page.py     Insights page (AST/pyflakes/AppTest render)
  test_phase6.py            budgets + savings goals + integration (temp DB)
  test_bugfix_phase6.py     FK failure: stale/deleted profile ids, profile-scoped deletes,
                            AppTest end-to-end budget creation from the Budgets page
  test_bugfix_dashboard_month.py  Dashboard vs Key Insights month consistency (Feb 2026
                            history + current month; transfers/refunds; empty-month zeros)
  test_phase7.py            financial context, new AI intents (mocked provider), history,
                            no-auto-write guarantees
  test_bugfix_phase7.py     routing + Python affordability/savings engine: sufficient and
                            insufficient balance, minimum-balance floor, savings-goal and
                            budget effects, positive/negative/insufficient savings data,
                            provider narration cannot change figures. Patches
                            ai.ai_client.get_orchestrator in setUp — keep it that way
  test_bugfix_budget_category.py  affordability budget scoping: Food-only budget vs a Shopping
                            purchase, within/over the matching budget, multi-category isolation,
                            no budgets at all, utilisation + alert thresholds unchanged, and
                            narration can neither add warnings nor change figures
  test_bugfix_purchase_items.py   several purchases in one question: 2/3+ items, comma/plus/"and"
                            separators, dates-years-quantities-percent-stated-balance excluded from
                            the total, combined balance/min-balance/goal math, same-category items
                            sharing one remaining budget, different categories staying independent,
                            single-item behaviour unchanged, and the itemised chat table end-to-end
  test_integration_flows.py       WHOLE-APP AppTest flows: every page renders, full onboarding
                            walk (new user → not re-asked on reopen), quick-add confirm/cancel,
                            two-step delete, transfer neutrality, CSV upload→preview→confirm→
                            duplicates→history, budgets create+delete via the page, savings
                            contributions, Insights month switching, assistant intents, and
                            TestCrossSurfaceConsistency (Dashboard == Transactions == Insights ==
                            budgets == affordability figures)
  test_bugfix_phase8_audit.py     audit fixes pinned: provider-neutral user-facing messages,
                            Settings material icon, no stale phase labels in onboarding, AIError
                            str() stays user-safe while _retryable reads .detail (429/timeout/
                            "timed out"/5xx retried, 400 not), client-construction failure is a
                            configuration error not a bad key, CSV import errors survive the rerun,
                            Dashboard budget block labelled with the shared current month
  test_demo_reset.py          fresh-DB init + empty-DB onboarding, reset clears all 8 user tables,
                            schema/FK/integrity survive, backup written OUTSIDE database/ and still
                            holds the old rows, no-backup and empty-DB resets, AUTOINCREMENT restart,
                            .env + DB path untouched, backup failure aborts the delete, and the
                            Settings flow (locked until `RESET`, Cancel keeps data, full reset lands
                            on onboarding with a success message)
  test_live_ai.py           REAL provider check; auto-skips when unconfigured, RUNS during
                            discovery when a key is configured
```

Dependency direction: `ui/* → modules/* → database/* → db.py/config.py`; `ai/* → modules/*`;
`app.py → ui/* + modules + database`. Keep these boundaries. Business logic never in `app.py`.

### Layer rules
- **Financial math:** Python only (`balance_calculator`, `transaction_manager`). The AI
  provider interprets; it never calculates or writes.
- **Validation:** every write goes through `transaction_manager.create/update/delete` which
  enforce: type ∈ income/expense/refund/transfer; amount > 0 (direction from type);
  non-empty description; category valid **for that type**; ISO date; payment method ∈
  Cash/UPI/Debit Card/Credit Card/Bank Transfer/Other; refund links only to an expense of
  the same profile.
- **AI structured output:** every provider reply passes `ai_contracts.validate_contract`
  (intent ∈ `ai_contracts.VALID_INTENTS`: parse_transaction | get_balance | analyze_spending |
  general_conversation | purchase_affordability | savings_capacity | financial_advice |
  spending_analysis; confidence 0–1; entities normalised, incl. coercing "₹2,000" → 2000.0).
  Invalid → `AIResponseParseError` → user-safe message.
- **Advice = Python figures + provider words:** affordability verdicts and savings estimates
  come from `modules/financial_analysis.py`; the provider only re-explains them (its reply can
  never change a figure — see `tests/test_bugfix_phase7.py`).
- **Never auto-save AI/NL transactions:** parse and propose; only an explicit user Confirm
  writes, and the pending state is popped BEFORE inserting so reruns/double clicks can't
  duplicate.
- **Ambiguity:** ask; never invent a type or amount (parser marks items `status="ambiguous"`,
  contract handler clarifies below 0.8 confidence).

## 4. AI provider configuration (.env — no code changes to switch)

```ini
AI_PROVIDER=nvidia                 # nvidia | openai | gemini | groq | openrouter | custom
AI_API_KEY=nvapi-xxxx              # legacy GOOGLE_API_KEY/GEMINI_API_KEY still accepted as fallback
AI_BASE_URL=https://integrate.api.nvidia.com/v1   # optional; per-provider defaults below
AI_MODEL=nvidia/nemotron-3.5-bolt-e4b               # required for nvidia/openrouter/custom
```

Defaults: nvidia → `https://integrate.api.nvidia.com/v1` (model always supplied by user);
openai → `api.openai.com/v1`, `gpt-4o-mini`; gemini → OpenAI-compatible endpoint
`generativelanguage.googleapis.com/v1beta/openai/`, `gemini-2.5-flash`; groq →
`api.groq.com/openai/v1`, `llama-3.3-70b-versatile`; openrouter → its base URL, model
required; custom → `AI_BASE_URL` required. Aliases: `nim`→nvidia, `google`→gemini.

- Bearer auth via the openai SDK; JSON mode requested but providers that reject
  `response_format` are automatically retried without it (loose JSON salvage in
  `ai_client`). Never assume a model supports every parameter.
- **Compatibility caveat:** NVIDIA NIM is live-validated (`nvidia/nemotron-3.5-bolt-e4b`,
  ~2s/reply, 2026-11-21; `meta/muse-glimmer-30b` works but ~160s — kept commented in .env;
  `meta/llama-3.1-8b-instruct` returns HTTP 410 retired). OpenAI / Gemini / Groq /
  OpenRouter / custom expose the same documented API but are mock-tested only — run
  `tests/test_live_ai.py` with each provider's key before relying on it.
- With a key configured, test discovery now EXECUTES the live tests (real API calls,
  a few seconds and quota per run). Multiple `-p` patterns do NOT accumulate (only the
  last one applies), so for an offline-only run name the modules explicitly:
  `python -m unittest tests.test_phase1 tests.test_phase2 tests.test_bugfix_phase2 tests.test_phase3 tests.test_phase4 tests.test_phase4_adaptive tests.test_phase5 tests.test_phase5_fixes tests.test_phase5_polish tests.test_insights_page tests.test_phase6 tests.test_bugfix_phase6 tests.test_bugfix_dashboard_month tests.test_phase7 tests.test_bugfix_phase7 tests.test_bugfix_budget_category tests.test_bugfix_purchase_items tests.test_integration_flows tests.test_bugfix_phase8_audit tests.test_demo_reset`
  → 435 tests; the 2 in `test_live_ai.py` bring full discovery to 437.
- The Settings page shows the current provider/model/key-configured status read-only;
  keys are never in SQLite, the UI, logs or error messages.

## 5. Database (SQLite at `database/spendwise.db`)

`init_db()` runs on every app start via `app.py` — it only executes
`CREATE TABLE IF NOT EXISTS`/`CREATE INDEX IF NOT EXISTS`. **CRITICAL: never DROP,
recreate or bulk-modify tables; never delete user data; evolve schema with additive,
guarded migrations (e.g. ALTER TABLE in try/except OperationalError).**

The single sanctioned exception is the demo reset: `modules/demo_reset.reset_demo_user()`
(used by Settings → Demo Data Management and by nothing else). It deletes **rows only**,
backs the file up to `database_backups/` first, runs in one transaction in FK-safe order,
and verifies `foreign_keys`/`foreign_key_check`/`integrity_check` afterwards. Never call it
from a test that asserts on user data, and never extend it to drop tables or touch `.env`.
`database_backups/` and every `*.db` are git-ignored — they hold financial data.

| Table | Columns (types) | Keys / constraints |
|---|---|---|
| `student_profile` | id INTEGER PK AUTOINCREMENT; name TEXT NOT NULL **UNIQUE COLLATE NOCASE**; institution, course TEXT; created_at, updated_at TEXT | Duplicate profiles prevented by upsert ON CONFLICT(name) |
| `income_source` | id PK; profile_id → student_profile(id) **ON DELETE CASCADE**; source_type; amount REAL **NULLABLE**; frequency TEXT CHECK(weekly/monthly/yearly/one_time/irregular); expected_date, description; created_at | **Expectations only — never counted in balance** |
| `financial_preference` | id PK; profile_id → student_profile(id) UNIQUE CASCADE; current_balance REAL (**opening balance, immutable to transactions**); monthly_savings_target; minimum_balance; spending_priorities TEXT (JSON array); financial_goals; top_categories (JSON); csv_import_preference TEXT CHECK('import','fresh'); updated_at | |
| `onboarding_status` | id PK **CHECK(id=1) singleton**; profile_id → student_profile(id) NULL-able; status CHECK('in_progress','completed'); current_step; answers_json (resume payload incl. `_draft`); started/updated/completed_at | |
| `transactions` | id PK; profile_id → student_profile(id) CASCADE; type CHECK(income/expense/refund/transfer); amount REAL CHECK(amount>0); description; category; date TEXT ISO; payment_method CHECK list; notes; linked_expense_id → transactions(id) SET NULL; created_at; updated_at | index (profile_id, date) |
| `budgets` | id PK; profile_id → student_profile(id) CASCADE; name, category, limit_amount REAL CHECK(>0), start_month TEXT (YYYY-MM), description; created_at, updated_at | index (profile_id); duplicate (profile, category, month) blocked in `budget_manager.validate_budget` |
| `savings_goals` | id PK; profile_id → student_profile(id) CASCADE; name; target_amount REAL CHECK(>0); current_saved REAL DEFAULT 0; target_date TEXT; description; status CHECK('active','completed'); created_at, updated_at | index (profile_id); auto-completes when contributions reach the target |
| `savings_contributions` | id PK; goal_id → savings_goals(id) CASCADE; amount REAL CHECK(>0); date TEXT; created_at | allocations only — no transactions, no balance effect |

Categories — income: Pocket Money, Salary, Freelancing, Part-time Job, Scholarship, Gift,
Other. Expense/refund: Food, Transportation, Shopping, Entertainment, Education,
Subscriptions, Accommodation, Healthcare, Other. Transfer: "Transfer" (fixed).

## 6. Accounting rules (invariant)

```
Current balance = financial_preference.current_balance (opening)
                + Σ income − Σ expense + Σ refund      (transfer EXCLUDED)
```
- Onboarding income sources are expected/recurring plans → never affect balance.
- Opening balance is never overwritten by transaction activity.
- Edit/delete recalculates from the ledger on every view (no stored running balance).
- Negative balance is **allowed** with a clear warning — never silently blocked.
- Currency displayed as ₹ with thousands separators.
- **"This Month" = `insights.current_month_key()`** (derived from
  `balance_calculator.current_month_range()`, i.e. the real calendar month). Never
  substitute `get_available_months()[0]` — that is the newest month *with data*, and it
  made Dashboard metrics and Key Insights disagree. An empty current month shows ₹0 plus
  a no-activity message; history stays reachable via the Insights month selector.

## 7. Natural-language parser (`modules/transaction_parser.py`)

`parse_transactions(text)` → `{"items": [...], "question": str|None}`. Splits on
`and/plus/also/then`, `;`, `,`, sentence `.`; protects thousands separators ("2,000").
Per clause: amount + verb → type; verbless clauses use category evidence (income-vs-expense
word lists), else inherit the previous explicit type, else `status="ambiguous"` (UI forces
the user to choose). Payment: per-clause wins; a method mentioned anywhere (e.g. trailing
"all done through UPI") broadcasts to items without one; **None stays None** (UI defaults
to Cash only in the saved row). Descriptions: amounts, payment phrases and fillers stripped,
sentence case ("From my friend", "Cafe", "Lunch").

**Known limitations (verified, NOT fixed — do not claim otherwise):**
1. Only the **first amount per clause** becomes a transaction — "spent 200 on lunch 100 on
   petrol" with no separator silently drops the second amount.
2. Dates mentioned in text are not extracted (quick-add saves as today).
3. Splitting on "and" can fragment descriptions legitimately containing it.
4. Refund-to-expense linking is not possible via NL (form only).
5. Category keywords are English/India-centric (zomato, gpay, hostel, brand names like
   nike/adidas, google play…); misses fall to "Other". Bank-statement narrations get their
   own deterministic rules in `csv_import.py` (TRF/FDRL/ATM → transfer, refund markers →
   refund) — the two classifiers are separate and do not share keyword tables.
6. Amount regex requires digits; "two thousand" not supported.

## 8. Development rules for Claude Code

1. Inspect existing implementation before changing anything.
2. Don't rewrite working modules unnecessarily.
3. Preserve all Phase 0–8 functionality (437 tests are the contract).
4. Never break or delete existing database records (see §5 CRITICAL).
5. Parameterised SQL only.
6. Financial calculations in Python, never in AI prompts.
7. The AI provider must never invent transaction records, balances or figures.
8. Validate all AI structured output through `ai_contracts.validate_contract`; app code must never touch provider SDK objects — only `ai/ai_client.py` and `ai/openai_compat_client.py` know about transports.
9. Ambiguous transaction messages → clarification question, never a guess.
10. Never save a transaction (NL, chat or AI) without explicit user confirmation.
11. API keys only in `.env` / secrets — never hardcoded, never logged. `.env` is gitignored.
12. Handle missing keys and API failures gracefully: app must fully work without a key
    (AI page shows setup instructions; insights expander degrades to a caption).
13. Windows + localhost compatibility required (note: console needs PYTHONIOENCODING=utf-8
    for ₹/emoji output on cp1252 terminals).
14. No unnecessary dependencies or abstractions.
15. Run `python -m unittest discover -s tests` after every change; add tests for features.
    Tests MUST point `Config.DATABASE_DIR`/`DATABASE_FILE` at a temp directory (see
    `TempDatabaseCase`) — `test_phase6.py` once ran `DELETE FROM student_profile` against
    the user's real ledger and destroyed it.
16. Implement future phases independently; test each before the next.
17. **Never hardcode "the current month" in a fixture.** Three Phase 7 tests used literal
    `2026-11-*` dates and broke on 2026-12-01 (the app was correct). Anchor at runtime:
    `date.today().replace(day=1)` + small day offsets, `insights.current_month_key()`, and
    `current_month_range(today=…)` for boundary cases (Dec 1, Dec 31, leap Feb).
18. Session-state writes that must land before widgets render (page nav, resetting a keyed
    widget) belong in an `on_click`/`on_change` callback — assigning `st.session_state.nav_select`
    mid-script after the sidebar rendered raises "cannot be modified after the widget … is
    instantiated" (`ui/settings.py` does this correctly).
19. Streamlit specifics that bit us before: `st.pills(..., selection_mode="multi")`;
    `st.error/st.info icon=` and markdown need `:material/name:` **slash** format (dots crash);
    buttons accept `width="stretch"` but `st.text_input` does not accept `width="content"`;
    form widgets must be set+submitted in one AppTest run; keyed widgets drop their value
    when unmounted (re-prefill on step change); `st.expander(..., on_change="rerun")` +
    `.open` gates heavy work; only ONE `st.chat_input` per script run.

## 9. Testing & running

```powershell
.\venv\Scripts\Activate.ps1
python -m streamlit run app.py                       # app (works fully without an AI key)
python -m unittest discover -s tests                 # 437 tests OK (runs live AI tests too when a key is configured)
python tests/test_live_ai.py                         # live check for the CONFIGURED provider only —
                                                     # skips when AI_* is unset in .env
```
- For an offline-only run use the explicit module list from §4 (multiple discover `-p`
  patterns don't accumulate).
- All AI tests mock the client (`AIOrchestrator(client=fake)` / injected `chat.completions`)
  — never network or real keys. Anything that can reach `ai_client.get_orchestrator()`
  must patch it in `setUp`: it is `@st.cache_resource`, so one unpatched call caches a LIVE
  orchestrator for the rest of the process and later "no key" tests start making real API
  calls (this broke `test_phase3` until `test_bugfix_phase7` patched it by default).
- **Live provider call validated on NVIDIA NIM** (`tests/test_live_ai.py` passed 2026-11-21).
  Other providers configured the same way; run `test_live_ai.py` with each key before claiming.
- Scratch file `outputs.txt` at the repo root is a stale pre-Phase-0 artifact; ignore it.

## 10. AI provider handover notes (NVIDIA live-validated; other providers mock-tested)

Architecture, already in place: the AI provider only interprets NL; SQLite is
the source of truth; Python does all retrieval/math; the provider receives minimal
grounded context (ledger figures for insights, chat history window for messages); the
deterministic parser remains the fallback path, untouched by the refactor. What remains
for non-NVIDIA providers:
1. Fill `.env`: `AI_PROVIDER`, `AI_API_KEY`, `AI_MODEL` (+ `AI_BASE_URL` if not using a
   preset). The current working config — NVIDIA NIM:
   ```ini
   AI_PROVIDER=nvidia
   AI_API_KEY=nvapi-…
   AI_BASE_URL=https://integrate.api.nvidia.com/v1
   AI_MODEL=nvidia/nemotron-3.5-bolt-e4b
   ```
2. `python tests/test_live_ai.py` → confirm connectivity for that provider; repeat per
   provider before claiming it works.
3. Manually verify chat intents: transaction parse → confirm card → save; balance;
   spending report; out-of-scope refusal; insights expander on the dashboard.
4. Watch console for Streamlit warnings and for providers returning prose instead of
   JSON (loose salvage exists, but noisy output = tune the prompt or model).
