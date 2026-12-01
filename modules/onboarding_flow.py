"""Pure state machine for the Phase 1 conversational onboarding.

No Streamlit imports here: the UI layer (ui/onboarding.py) drives this module,
and unit tests can exercise it directly.

State shape:
    {
        "step": str,          # current step id, or "review"
        "answers": dict,      # collected answers (serialisable to JSON)
        "draft": dict|None,   # income source being filled in, or None
        "history": [ {step, display} ],  # transcript of answered steps, in order
    }
"""

import json

NO_INCOME = "No fixed income"

INCOME_TYPES = [
    "Monthly pocket money",
    "Stipend or salary",
    "Freelancing income",
    "Part-time job income",
    "Irregular income",
    NO_INCOME,
]

FREQUENCIES = ["Weekly", "Monthly", "Yearly", "One-time", "Irregular"]

SPENDING_CATEGORIES = [
    "Food",
    "Transportation",
    "Shopping",
    "Entertainment",
    "Education",
    "Subscriptions",
    "Accommodation",
    "Healthcare",
    "Other",
]

# kind: "text" | "number" | "choice" | "multiselect" | "date"
STEPS = [
    {
        "id": "name",
        "section": "Profile",
        "kind": "text",
        "question": "First things first — what's your name?",
        "why": None,
        "optional": False,
    },
    {
        "id": "institution",
        "section": "Profile",
        "kind": "text",
        "question": "Which college or institution do you study at?",
        "why": "Optional — it helps tailor later insights to student life.",
        "optional": True,
    },
    {
        "id": "course",
        "section": "Profile",
        "kind": "text",
        "question": "And your course or field of study?",
        "why": "Optional, and only used to personalise your profile.",
        "optional": True,
    },
    {
        "id": "income_intro",
        "section": "Income",
        "kind": "choice",
        "options": INCOME_TYPES,
        "question": "How do you receive money? Pick the main way for now.",
        "why": "This is the only money coming in. Irregular income is completely fine — we won't force a fixed amount.",
        "optional": False,
    },
    {
        "id": "income_amount",
        "section": "Income",
        "kind": "number",
        "question": "Roughly how much do you receive from this source?",
        "why": "Leave it as-is or skip if the amount varies too much (irregular income).",
        "optional": True,
    },
    {
        "id": "income_frequency",
        "section": "Income",
        "kind": "choice",
        "options": FREQUENCIES,
        "question": "How often does that money come in?",
        "why": None,
        "optional": False,
    },
    {
        "id": "income_date",
        "section": "Income",
        "kind": "date",
        "question": "When is the next payment expected, if you know?",
        "why": "Optional — an expected date helps with cash-flow hints later.",
        "optional": True,
    },
    {
        "id": "income_desc",
        "section": "Income",
        "kind": "text",
        "question": "Anything to describe this income source?",
        "why": "Optional, e.g. \"freelance design gigs\".",
        "optional": True,
    },
    {
        "id": "income_more",
        "section": "Income",
        "kind": "choice",
        "options": ["Yes, add another", "No, that's all"],
        "question": "Do you receive money from any other source?",
        "why": None,
        "optional": False,
    },
    {
        "id": "balance",
        "section": "Balance",
        "kind": "number",
        "question": "How much money do you currently have available?",
        "why": "This is what's in your account or wallet right now — savings from previous months count, even with no fixed income. It's stored separately from your recurring income.",
        "optional": False,
    },
    {
        "id": "savings_target",
        "section": "Preferences",
        "kind": "number",
        "question": "Do you have a monthly savings target?",
        "why": "Optional — a target we can nudge you towards later.",
        "optional": True,
    },
    {
        "id": "min_balance",
        "section": "Preferences",
        "kind": "number",
        "question": "What's the minimum balance you prefer to keep in hand?",
        "why": "Optional — used to warn you before spending pushes you below it.",
        "optional": True,
    },
    {
        "id": "priorities",
        "section": "Preferences",
        "kind": "multiselect",
        "options": SPENDING_CATEGORIES,
        "question": "Which categories are your spending priorities?",
        "why": "Pick all that matter — these get first claim on your money.",
        "optional": False,
    },
    {
        "id": "goals",
        "section": "Preferences",
        "kind": "text",
        "question": "What's your main financial goal right now?",
        "why": "Optional — e.g. \"emergency fund\", \"new laptop\", \"travel\".",
        "optional": True,
    },
    {
        "id": "top_categories",
        "section": "Preferences",
        "kind": "multiselect",
        "options": SPENDING_CATEGORIES,
        "question": "Which categories do you actually spend the most on?",
        "why": "Optional, and honest answers make insights better.",
        "optional": True,
    },
    {
        "id": "csv_pref",
        "section": "History",
        "kind": "choice",
        "options": ["Yes, I want to import my previous transactions", "No, I'll start fresh"],
        "question": "Would you like SpendWise AI to analyse your previous transactions?",
        "why": "Your choice is saved for now — the actual CSV importer arrives in Phase 4, nothing is imported today.",
        "optional": False,
    },
]

STEP_BY_ID = {s["id"]: s for s in STEPS}
ORDER = [s["id"] for s in STEPS]
REVIEW = "review"

SECTIONS = ["Profile", "Income", "Balance", "Preferences", "History"]
SECTION_FIRST_STEP = {
    "Profile": "name",
    "Income": "income_intro",
    "Balance": "balance",
    "Preferences": "savings_target",
    "History": "csv_pref",
}


def step_def(step_id):
    return STEP_BY_ID[step_id]


def initial_state():
    return {
        "step": "name",
        "answers": {
            "income_sources": [],
            "no_fixed_income": False,
        },
        "draft": None,
        "history": [],
    }


def _money(value):
    if value is None:
        return "Skipped"
    return f"{value:,.2f}"


def _display_for(step_id, value, skipped, state):
    if skipped:
        return "Skipped"
    if step_id == "income_amount":
        state["draft"]["amount"] = value
        return _money(value) if value is not None else "Skipped"
    if step_id == "income_frequency":
        state["draft"]["frequency"] = value
        return value
    if step_id == "income_date":
        state["draft"]["expected_date"] = value
        return value
    if step_id == "income_desc":
        state["draft"]["description"] = value
        return value or "Skipped"
    if step_id == "balance":
        return _money(value)
    if step_id in ("savings_target", "min_balance"):
        return _money(value)
    if step_id in ("priorities", "top_categories"):
        return ", ".join(value) if value else "Skipped"
    if step_id == "csv_pref":
        return value
    return str(value)


def _next_step(step_id, state, value=None):
    answers = state["answers"]
    if step_id == "income_intro":
        if answers.get("no_fixed_income"):
            return "balance"
        return "income_amount"
    if step_id == "income_more":
        return "income_intro" if str(value).startswith("Yes") else "balance"
    if step_id == "csv_pref":
        return REVIEW
    idx = ORDER.index(step_id)
    return ORDER[idx + 1]


def apply_answer(state, value, skipped=False):
    """Record the answer for the current step and move to the next one.

    Returns an error string if the answer is invalid, else None.
    """
    step_id = state["step"]
    sd = STEP_BY_ID[step_id]
    answers, draft = state["answers"], state["draft"]

    if not skipped:
        if step_id == "name" and not str(value).strip():
            return "Please tell me your name — it's the one thing I need."
        if step_id == "priorities" and not value:
            return "Pick at least one priority category, or skip if you'd rather decide later."
        if step_id == "balance" and (value is None or value < 0):
            return "Enter the amount you currently have available (0 is fine)."
    elif not sd["optional"]:
        return f"This one is {sd['section'].lower()} info that can't be skipped."

    if skipped:
        display = "Skipped"
    else:
        display = _display_for(step_id, value, False, state)

    if step_id == "name":
        answers["name"] = str(value).strip()
    elif step_id == "institution":
        answers["institution"] = None if skipped else (str(value).strip() or None)
    elif step_id == "course":
        answers["course"] = None if skipped else (str(value).strip() or None)
    elif step_id == "income_intro":
        if value == NO_INCOME:
            answers["no_fixed_income"] = True
            answers["income_sources"] = []
            state["draft"] = None
            display = NO_INCOME
        else:
            answers["no_fixed_income"] = False
            state["draft"] = {"type": value, "amount": None, "frequency": None,
                              "expected_date": None, "description": None}
    elif step_id == "income_desc":
        if draft is not None:
            draft["description"] = None if skipped else (str(value).strip() or None)
    elif step_id == "income_more":
        if value.startswith("Yes"):
            answers["income_sources"].append(state["draft"])
            state["draft"] = None
        else:
            if state["draft"] is not None:
                answers["income_sources"].append(state["draft"])
                state["draft"] = None
    elif step_id == "balance":
        answers["current_balance"] = value
    elif step_id == "savings_target":
        answers["savings_target"] = None if skipped else value
    elif step_id == "min_balance":
        answers["min_balance"] = None if skipped else value
    elif step_id == "priorities":
        answers["spending_priorities"] = None if skipped else list(value)
    elif step_id == "goals":
        answers["financial_goals"] = None if skipped else (str(value).strip() or None)
    elif step_id == "top_categories":
        answers["top_categories"] = None if skipped else list(value)
    elif step_id == "csv_pref":
        answers["csv_pref"] = "import" if value.startswith("Yes") else "fresh"

    state["history"].append({"step": step_id, "display": display})
    state["step"] = _next_step(step_id, state, value)
    # Persist the in-progress income source so a mid-loop restart can resume it.
    state["answers"]["_draft"] = state["draft"]
    return None


def go_back(state):
    """Undo the last answered step so the user can re-answer it."""
    if not state["history"]:
        return
    entry = state["history"].pop()
    state["step"] = entry["step"]
    if entry["step"] == "income_more" and state["draft"] is None:
        # The source had been committed when income_more was answered "No".
        if state["answers"]["income_sources"]:
            state["draft"] = state["answers"]["income_sources"].pop()
    state["answers"]["_draft"] = state["draft"]


def jump_to_section(state, section):
    """From review, jump back to the first step of a section for editing.

    Previous answers stay in place so widgets can prefill; re-answering
    overwrites them. Income is rebuilt by the loop, so its list is cleared.
    """
    state["history"] = [
        h for h in state["history"]
        if STEP_BY_ID[h["step"]]["section"] != section
    ]
    if section == "Income":
        state["answers"]["income_sources"] = []
        state["answers"]["no_fixed_income"] = False
        state["draft"] = None
        state["answers"]["_draft"] = None
    state["step"] = SECTION_FIRST_STEP[section]


def delete_income_source(state, index):
    sources = state["answers"]["income_sources"]
    if not (0 <= index < len(sources)):
        return
    sources.pop(index)
    rebuilt = [
        h for h in _history_from_answers(state["answers"])
        if STEP_BY_ID[h["step"]]["section"] == "Income"
    ]
    new_history, inserted = [], False
    for h in state["history"]:
        if STEP_BY_ID[h["step"]]["section"] == "Income":
            if not inserted:
                new_history.extend(rebuilt)
                inserted = True
            continue
        new_history.append(h)
    if not inserted and rebuilt:
        pos = 0
        for i, h in enumerate(new_history):
            if STEP_BY_ID[h["step"]]["section"] == "Profile":
                pos = i + 1
        new_history[pos:pos] = rebuilt
    state["history"] = new_history


def progress(state):
    """(fraction, label) for the progress indicator."""
    answered_sections = {
        STEP_BY_ID[h["step"]]["section"] for h in state["history"]
    }
    current_section = (
        "Review" if state["step"] == REVIEW
        else STEP_BY_ID[state["step"]]["section"]
    )
    total = len(SECTIONS) + 1
    done = len(answered_sections)
    frac = done / total
    steps_in_section = sum(
        1 for h in state["history"] if STEP_BY_ID[h["step"]]["section"] == current_section
    )
    return frac, f"{current_section} · question {steps_in_section + 1}"


def state_from_answers(answers_json, current_step):
    """Rebuild a resumable state from persisted progress (after an app restart)."""
    state = initial_state()
    try:
        answers = json.loads(answers_json) if answers_json else {}
    except (TypeError, ValueError):
        answers = {}
    state["answers"].update(answers)
    draft = state["answers"].pop("_draft", None)
    state["draft"] = draft
    if current_step in STEP_BY_ID:
        state["step"] = current_step
    elif current_step in (REVIEW, "done"):
        state["step"] = REVIEW
    if (
        state["step"] in ("income_amount", "income_frequency", "income_date", "income_desc")
        and not draft
    ):
        state["step"] = "income_intro"
    state["history"] = _history_from_answers(state["answers"])
    return state


def _history_from_answers(answers):
    history = []
    for key in ("name", "institution", "course"):
        if key in answers:
            display = answers[key] if answers[key] else "Skipped"
            history.append({"step": key, "display": display})
    if answers.get("no_fixed_income"):
        history.append({"step": "income_intro", "display": NO_INCOME})
    for source in answers.get("income_sources") or []:
        history.append({"step": "income_intro", "display": source.get("type")})
        history.append({
            "step": "income_amount",
            "display": _money(source.get("amount")),
        })
        history.append({"step": "income_frequency", "display": source.get("frequency")})
        history.append({
            "step": "income_date",
            "display": source.get("expected_date") or "Skipped",
        })
        history.append({
            "step": "income_desc",
            "display": source.get("description") or "Skipped",
        })
        history.append({"step": "income_more", "display": "Yes, add another"})
    if len(answers.get("income_sources") or []) > 0 and not answers.get("no_fixed_income"):
        history[-1]["display"] = "No, that's all"
    if "current_balance" in answers:
        history.append({"step": "balance", "display": _money(answers["current_balance"])})
    for key, step in (
        ("savings_target", "savings_target"),
        ("min_balance", "min_balance"),
    ):
        if key in answers:
            history.append({"step": step, "display": _money(answers[key])})
    for key, step in (
        ("spending_priorities", "priorities"),
        ("top_categories", "top_categories"),
    ):
        if key in answers:
            value = answers[key]
            history.append({
                "step": step,
                "display": ", ".join(value) if value else "Skipped",
            })
    if "financial_goals" in answers:
        history.append({
            "step": "goals",
            "display": answers["financial_goals"] or "Skipped",
        })
    if answers.get("csv_pref"):
        history.append({
            "step": "csv_pref",
            "display": "Yes, import" if answers["csv_pref"] == "import" else "No, fresh start",
        })
    return history
