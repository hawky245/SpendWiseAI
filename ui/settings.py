"""Settings page: AI provider status (read-only) and demo data management."""

import streamlit as st

from modules import demo_reset
from modules import insights

# Every session key that holds user-derived state. Cleared on reset so nothing stale
# (pending proposals, half-edited CSV previews, review flags) survives the wipe.
_SESSION_KEYS = (
    "onb", "onb_completed", "onb_resumed",
    "ai_messages", "ai_pending", "ai_error",
    "tx_candidates", "tx_candidates_text", "tx_cand_rev", "tx_candidate_question",
    "tx_edit_id", "tx_delete_pending",
    "csv_uploader", "csv_dayfirst", "csv_manual_mapping", "csv_ai_suggestions",
    "csv_confirm_import",
    "budgets_month_select", "budget_edit_id", "budget_delete_pending",
    "goal_contrib_id", "goal_edit_id", "goal_delete_pending", "contrib_delete_pending",
    "insights_month_select",
)


def _start_reset():
    # Callbacks run before widgets are instantiated, so nav/widget keys may be written
    # here — a mid-script assignment would raise.
    st.session_state.demo_reset_stage = "confirm"


def _cancel_reset():
    st.session_state.pop("demo_reset_stage", None)
    st.session_state.pop("demo_reset_phrase", None)


def _run_reset():
    result = demo_reset.reset_demo_user()
    if not result["ok"]:
        st.session_state.demo_reset_error = result["error"] or "Reset failed."
        return
    for key in _SESSION_KEYS:
        st.session_state.pop(key, None)
    st.session_state.pop("demo_reset_stage", None)
    st.session_state.pop("demo_reset_phrase", None)
    insights.clear_cache()          # cached AI summaries described the old ledger
    st.session_state.demo_reset_done = result   # rendered by the onboarding screen
    st.session_state.nav_select = "Dashboard"


def _demo_data_section():
    st.markdown("---")
    st.subheader(":material/database: Demo Data Management")
    st.caption(
        "This app keeps everything in one local SQLite file for a single demo user. "
        "Resetting deletes that user's financial records so the app can be shown from the "
        "very first onboarding question. Your `.env`, AI provider configuration, secrets and "
        "the database schema are never touched, and each reset writes a backup first."
    )

    counts = demo_reset.row_counts()
    if not counts:
        st.error("Could not read the database — check the console output.",
                 icon=":material/error:")
        return

    st.caption("Currently stored: " + " · ".join(
        f"{table.replace('_', ' ')} {rows}" for table, rows in counts.items()))
    st.caption(f"Active database file: `{demo_reset.database_path()}`")
    error = st.session_state.pop("demo_reset_error", None)
    if error:
        st.error(error, icon=":material/error:")

    empty = not any(counts.values())
    st.button(":material/delete_forever: Reset Demo User", key="demo_reset_start",
              on_click=_start_reset, disabled=empty)

    if empty:
        st.info("Nothing to reset — the demo user has no records yet.",
                icon=":material/check_circle:")
        return

    if st.session_state.get("demo_reset_stage") != "confirm":
        return

    st.warning(
        "**This permanently deletes all current demo financial data** — profile, income "
        "sources, transactions, budgets, savings goals and contributions, financial "
        "preferences and onboarding progress. It cannot be undone from inside the app; a "
        "backup is written to `database_backups/` immediately before the deletion.",
        icon=":material/warning:",
    )
    typed = st.text_input("Type RESET to unlock the final action",
                          key="demo_reset_phrase", placeholder="RESET")
    unlocked = (typed or "").strip() == "RESET"

    col_yes, col_no = st.columns(2)
    col_no.button("Cancel", key="demo_reset_cancel", on_click=_cancel_reset)
    if unlocked:
        col_yes.button(":material/delete_forever: Confirm reset", type="primary",
                       key="demo_reset_confirm", on_click=_run_reset)
    else:
        st.button(":material/lock: Confirm reset (type RESET above)", disabled=True)


def render_settings():
    st.title(":material/settings: Settings")

    from ai.provider_config import describe_config

    status = describe_config()
    st.markdown("#### AI provider (read-only)")
    st.caption("Configure by editing .env and restarting the app. API keys are never stored "
               "in the database or shown here.")
    cols = st.columns(4)
    cols[0].metric("Provider", status["provider"])
    cols[1].metric("Model", status["model"] or "—")
    cols[2].metric("API key set", "Yes" if status["key_configured"] else "No")
    cols[3].metric("Status", "Ready" if status["configured"] else "Not configured")
    st.caption(f"Endpoint: {status['base_url'] or '—'}")
    if not status["configured"]:
        st.warning(status["reason"])

    _demo_data_section()
