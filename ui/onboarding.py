"""Conversational onboarding UI for SpendWise AI (Phase 1).

Uses st.chat_message for the transcript and st.chat_input for free-text
answers; choice/number/date steps render their widget in a card below the
last message. All flow logic lives in modules/onboarding_flow.py.
"""

import datetime

import streamlit as st

from database import profiles
from modules import onboarding_flow as flow

_WIDGET_KEY = "onb_widget"


def get_state():
    """Return the onboarding state for this session, resuming from the DB if needed."""
    if "onb" in st.session_state:
        return st.session_state.onb

    status = profiles.get_onboarding_status()
    if status and status["status"] == "in_progress":
        state = flow.state_from_answers(status["answers_json"], status["current_step"])
        st.session_state.onb_resumed = True
    else:
        state = flow.initial_state()
    st.session_state.onb = state
    return state


def _persist(state):
    profiles.save_onboarding_progress(state["step"], state["answers"])


def _render_transcript(state):
    with st.chat_message("assistant", avatar=":material/smart_toy:"):
        st.write(
            "Hi! I'm your SpendWise setup assistant. I'll ask a few questions to build "
            "your financial profile. Everything stays on this machine, and you can go "
            "back or skip optional questions anytime."
        )
    for entry in state["history"]:
        sd = flow.step_def(entry["step"])
        with st.chat_message("assistant", avatar=":material/smart_toy:"):
            st.write(sd["question"])
            if sd.get("why"):
                st.caption(sd["why"])
        with st.chat_message("user"):
            st.write(entry["display"])


def _prefill_value(step_id, state):
    """Value to prefill a widget with when re-answering an earlier step."""
    answers, draft = state["answers"], state["draft"]
    if step_id == "name":
        return answers.get("name", "")
    if step_id in ("institution", "course", "goals"):
        return answers.get({"institution": "institution", "course": "course", "goals": "financial_goals"}[step_id], "") or ""
    if step_id in ("income_amount", "income_frequency", "income_date", "income_desc"):
        if draft is None:
            return None
        return {
            "income_amount": draft.get("amount"),
            "income_frequency": draft.get("frequency"),
            "income_date": draft.get("expected_date"),
            "income_desc": draft.get("description"),
        }[step_id]
    if step_id == "income_intro":
        return draft.get("type") if draft else None
    if step_id == "priorities":
        return answers.get("spending_priorities")
    if step_id == "top_categories":
        return answers.get("top_categories")
    if step_id == "balance":
        return answers.get("current_balance")
    if step_id == "savings_target":
        return answers.get("savings_target")
    if step_id == "min_balance":
        return answers.get("min_balance")
    return None


def _back_button(state, key):
    if st.button("← Back", key=key, disabled=not state["history"]):
        flow.go_back(state)
        _persist(state)
        st.rerun()


def _render_input(state, sd):
    """Render the input for the current step; returns True when an answer was given."""
    step_id = sd["id"]
    kind = sd["kind"]

    if kind == "text":
        with st.container(horizontal=True):
            _back_button(state, f"onb_back_{step_id}")
            if sd["optional"]:
                if st.button("Skip", key=f"onb_skip_{step_id}"):
                    return _submit(state, step_id, None, skipped=True)
        answer = st.chat_input("Type your answer…", key=f"onb_chat_{step_id}")
        if answer is not None:
            return _submit(state, step_id, answer.strip() or None, skipped=not answer.strip())
        return False

    if state.get("widget_step") != step_id:
        st.session_state.pop(_WIDGET_KEY, None)
        state["widget_step"] = step_id

    with st.container(border=True):
        prefill = _prefill_value(step_id, state)

        if kind == "number":
            value = st.number_input(
                "Amount",
                min_value=0.0,
                step=10.0,
                value=float(prefill) if prefill is not None else 0.0,
                key=_WIDGET_KEY,
                label_visibility="collapsed",
            )
        elif kind == "choice":
            value = st.pills(
                "Choose one",
                sd["options"],
                default=prefill if prefill in sd["options"] else None,
                key=_WIDGET_KEY,
                selection_mode="single",
            )
        elif kind == "multiselect":
            value = st.pills(
                "Choose all that apply",
                sd["options"],
                default=[p for p in (prefill or []) if p in sd["options"]],
                key=_WIDGET_KEY,
                selection_mode="multi",
            )
        elif kind == "date":
            parsed = None
            if isinstance(prefill, str):
                try:
                    parsed = datetime.date.fromisoformat(prefill)
                except ValueError:
                    parsed = None
            value = st.date_input(
                "Expected payment date",
                value=parsed or datetime.date.today(),
                key=_WIDGET_KEY,
            )
        else:
            raise ValueError(f"Unknown step kind: {kind}")

        with st.container(horizontal=True):
            submitted = st.button("Send", type="primary", key=f"onb_send_{step_id}")
            if sd["optional"]:
                if st.button("Skip", key=f"onb_skip_{step_id}"):
                    return _submit(state, step_id, None, skipped=True)
            _back_button(state, f"onb_back_{step_id}")

    if submitted:
        return _submit(state, step_id, value, skipped=False)
    return False


def _submit(state, step_id, value, skipped):
    # Date widgets can return a (start, end) tuple in range mode — take the first.
    if isinstance(value, tuple):
        value = value[0]
    if step_id == "income_date" and value is not None:
        value = value.isoformat()
    error = flow.apply_answer(state, value, skipped=skipped)
    if error:
        st.session_state.pop(_WIDGET_KEY, None)
        state["widget_step"] = None
        st.error(error)
        return False
    _persist(state)
    st.rerun()
    return True


def _render_review(state):
    answers = state["answers"]
    st.markdown("### Your profile at a glance")

    st.markdown(f"**Name:** {answers.get('name', '—')}")
    st.markdown(f"**Institution:** {answers.get('institution') or '—'}")
    st.markdown(f"**Course:** {answers.get('course') or '—'}")
    st.markdown("---")

    st.markdown("**Income sources**")
    sources = answers.get("income_sources") or []
    if answers.get("no_fixed_income") or not sources:
        st.markdown(":grey[No fixed income — that's completely fine.]")
    for i, source in enumerate(sources):
        cols = st.columns([5, 1], vertical_alignment="center")
        detail = f"{source['type']} · {source['amount']:,.2f}" if source.get("amount") else source["type"]
        bits = [detail, f"frequency: {source.get('frequency') or 'irregular'}"]
        if source.get("expected_date"):
            bits.append(f"next: {source['expected_date']}")
        if source.get("description"):
            bits.append(source["description"])
        cols[0].markdown(" · ".join(bits))
        if cols[1].button("Delete", key=f"onb_del_src_{i}", width="stretch"):
            flow.delete_income_source(state, i)
            _persist(state)
            st.rerun()
    st.markdown("---")

    st.markdown(f"**Current available balance:** {answers.get('current_balance', 0):,.2f}")
    st.markdown("---")

    st.markdown("**Financial preferences**")
    st.markdown(f"- Monthly savings target: {answers.get('savings_target') if answers.get('savings_target') is not None else '—'}")
    st.markdown(f"- Minimum balance: {answers.get('min_balance') if answers.get('min_balance') is not None else '—'}")
    st.markdown(f"- Spending priorities: {', '.join(answers.get('spending_priorities') or []) or '—'}")
    st.markdown(f"- Main financial goal: {answers.get('financial_goals') or '—'}")
    st.markdown(f"- Top spending categories: {', '.join(answers.get('top_categories') or []) or '—'}")
    st.markdown("---")

    pref_label = (
        "Yes — analyse my previous statements (CSV import is on the Transactions page)"
        if answers.get("csv_pref") == "import"
        else "No — start fresh"
    )
    st.markdown(f"**Transaction history:** {pref_label}")
    st.markdown("---")

    with st.container(horizontal=True):
        if st.button("Confirm & finish", type="primary"):
            profile_id = profiles.complete_onboarding(answers)
            if profile_id is None:
                st.error("Couldn't save your profile — check the console for the database error.")
            else:
                st.session_state.pop("onb", None)
                st.session_state.onb_completed = True
                st.rerun()
        for section in flow.SECTIONS:
            if st.button(f"Edit {section}", key=f"onb_edit_{section}"):
                flow.jump_to_section(state, section)
                _persist(state)
                st.rerun()


def render_onboarding():
    state = get_state()
    if state is None:
        return

    if st.session_state.pop("onb_resumed", False):
        st.info("Picking up where you left off.", icon=":material/history:")

    frac, label = flow.progress(state)
    st.progress(frac, text=f"Onboarding progress: {label}")

    _render_transcript(state)

    if state["step"] == flow.REVIEW:
        _render_review(state)
        return

    sd = flow.step_def(state["step"])
    with st.chat_message("assistant", avatar=":material/smart_toy:"):
        st.write(sd["question"])
        if sd.get("why"):
            st.caption(sd["why"])
    _render_input(state, sd)
