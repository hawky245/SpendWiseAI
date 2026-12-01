"""AI Finance Assistant chat page (Phase 7).

Conversation runs through the provider-independent AIOrchestrator + intent
contract (NVIDIA NIM, OpenAI, Gemini, Groq, OpenRouter or any custom
OpenAI-compatible endpoint — configured purely through .env). Transactions
the AI extracts are only ever PROPOSED — they are saved exclusively when the
user clicks Confirm on the proposal card. Money figures come from the local
balance calculator, never from the model.

New in Phase 7:
- Financial advice based on actual data
- Purchase affordability analysis
- Spending pattern analysis
- Context-aware responses with calculations
"""

import datetime

import streamlit as st

from ai import ai_client
from database import profiles
from modules import intent_handler, transaction_manager
from modules.ai_exceptions import AIError
from modules.transaction_manager import TypeLabels
from ui.transactions import _context, inr


SUGGESTIONS = [
    ":green[:material/payments:] How much money do I have?",
    ":blue[:material/receipt_long:] I spent 150 on lunch",
    ":orange[:material/query_stats:] Where is my money going?",
    ":violet[:material/lightbulb:] How can I reduce my monthly expenses?",
    ":red[:material/shopping_cart:] Can I afford headphones worth 2000?",
    ":grey[:material/analytics:] Am I spending too much on subscriptions?",
]


def _assistant_message(text, extra=None):
    st.session_state.ai_messages.append(
        {"role": "assistant", "content": text, "extra": extra or None}
    )


def _reset_for_key_problem(message):
    st.session_state.ai_error = message


def render_ai_assistant():
    st.title(":material/smart_toy: AI Finance Assistant")
    profile_id, opening = _context()
    if profile_id is None:
        st.info(
            "Complete the onboarding on the Dashboard first — the assistant reads your "
            "financial profile and ledger.",
            icon=":material/person_add:",
        )
        return

    name = (profiles.get_active_profile_summary() or {}).get("name", "there")

    try:
        orchestrator = ai_client.get_orchestrator()
    except AIError as e:
        st.error(e.user_message, icon=":material/key:")
        st.code(
            "AI_PROVIDER=nvidia\nAI_API_KEY=your_api_key\n"
            "AI_BASE_URL=https://integrate.api.nvidia.com/v1\nAI_MODEL=your_model_id",
            language="ini",
        )
        st.caption("Set these in .env at the project root (see .env.example), then restart the app.")
        return

    messages = st.session_state.setdefault("ai_messages", [])
    if not messages:
        _assistant_message(
            f"Hi {name}! I'm your SpendWise assistant. I can:\n"
            "- Record transactions from a sentence\n"
            "- Tell you your balance\n"
            "- Analyse your spending patterns\n"
            "- Help evaluate if you can afford a purchase\n"
            "- Give personalized financial advice\n\n"
            "I never save anything without your confirmation."
        )

    with st.container():
        for message in messages:
            with st.chat_message(
                message["role"],
                avatar=":material/smart_toy:" if message["role"] == "assistant" else None,
            ):
                st.write(message["content"])
                extra = message.get("extra")
                if extra == "spending_table":
                    _render_spending_table(message.get("table") or [])
                elif extra == "financial_advice":
                    _render_advice_card(message)
                elif extra == "purchase_affordability":
                    _render_affordability_card(message)
                elif extra == "savings_capacity":
                    _render_savings_capacity_card(message)
                elif extra == "spending_analysis":
                    _render_analysis_card(message)

    pending = st.session_state.get("ai_pending")
    if pending:
        _render_proposal_card(pending, profile_id, opening)

    if len(messages) <= 1:
        picked = st.pills("Try one of these", SUGGESTIONS, key="ai_suggestions", label_visibility="collapsed")
        if picked:
            _process(picked, orchestrator, profile_id, name)
            st.rerun()

    # Clear conversation button
    if len(messages) > 1:
        if st.button(":material/clear_all: Clear conversation", key="ai_clear_chat"):
            st.session_state.ai_messages = []
            st.rerun()

    user_text = st.chat_input(
        "Ask anything, or just say \"spent 150 on lunch\"…",
        key="ai_chat_input",
        submit_mode="disable",
    )
    if user_text:
        _process(user_text, orchestrator, profile_id, name)
        st.rerun()


def _process(user_text, orchestrator, profile_id, name):
    st.session_state.ai_messages.append({"role": "user", "content": user_text})
    history = list(st.session_state.ai_messages[:-1])

    try:
        with st.status(":shimmer[Thinking]", type="compact") as status:
            contract = orchestrator.process_message(user_text, history=history, profile_name=name)
            status.update(label="Thought about your message", state="complete")
    except AIError as e:
        _assistant_message(e.user_message)
        return
    except Exception:
        _assistant_message(
            "Something went wrong while thinking about that — please try again."
        )
        return

    action = intent_handler.handle_contract(
        contract, profile_id, _opening_balance(), user_text=user_text
    )

    if action["action"] == "propose_transaction":
        st.session_state.ai_pending = action["proposal"]
        _assistant_message(action["message"], extra="proposal")
    elif action["action"] == "spending_report":
        st.session_state.ai_messages.append(
            {"role": "assistant", "content": action["message"],
             "extra": "spending_table", "table": action["table"]}
        )
    elif action["action"] == "financial_advice":
        st.session_state.ai_messages.append(
            {"role": "assistant", "content": action["message"],
             "extra": "financial_advice",
             "recommendations": action.get("recommendations", []),
             "warnings": action.get("warnings", []),
             "calculations": action.get("calculations", {}),
            }
        )
    elif action["action"] == "purchase_affordability":
        st.session_state.ai_messages.append(
            {"role": "assistant", "content": action["message"],
             "extra": "purchase_affordability",
             "items": action.get("items", []),
             "budget_groups": action.get("budget_groups", []),
             "purchase_amount": action.get("purchase_amount"),
             "item_description": action.get("item_description"),
             "verdict": action.get("verdict"),
             "verdict_label": action.get("verdict_label"),
             "reasons": action.get("reasons", []),
             "current_balance": action.get("current_balance"),
             "minimum_balance": action.get("minimum_balance"),
             "estimated_balance_after": action.get("estimated_balance_after"),
             "affordable_by_balance": action.get("affordable_by_balance"),
             "affordable_by_minimum_balance": action.get("affordable_by_minimum_balance"),
             "affordable_by_budget": action.get("affordable_by_budget"),
             "affordable_by_savings_goals": action.get("affordable_by_savings_goals"),
             "budget_impact": action.get("budget_impact"),
             "savings_impact": action.get("savings_impact"),
             "recommendations": action.get("recommendations", []),
             "warnings": action.get("warnings", []),
             "calculations": action.get("calculations", {}),
            }
        )
    elif action["action"] == "savings_capacity":
        st.session_state.ai_messages.append(
            {"role": "assistant", "content": action["message"],
             "extra": "savings_capacity",
             "verdict": action.get("verdict"),
             "suggested_monthly": action.get("suggested_monthly"),
             "months_used": action.get("months_used"),
             "month_keys": action.get("month_keys", []),
             "avg_income": action.get("avg_income"),
             "avg_expenses": action.get("avg_expenses"),
             "avg_net": action.get("avg_net"),
             "minimum_balance": action.get("minimum_balance"),
             "monthly_savings_target": action.get("monthly_savings_target"),
             "goals_needed_per_month": action.get("goals_needed_per_month"),
             "reasons": action.get("reasons", []),
             "recommendations": action.get("recommendations", []),
             "warnings": action.get("warnings", []),
             "calculations": action.get("calculations", {}),
            }
        )
    elif action["action"] == "spending_analysis":
        st.session_state.ai_messages.append(
            {"role": "assistant", "content": action["message"],
             "extra": "spending_analysis",
             "focus": action.get("focus"),
             "confirmed_patterns": action.get("confirmed_patterns", []),
             "possible_patterns": action.get("possible_patterns", []),
             "insufficient_data": action.get("insufficient_data", []),
             "key_numbers": action.get("key_numbers", {}),
             "recommendations": action.get("recommendations", []),
            }
        )
    elif action["action"] == "clarify":
        _assistant_message(action["message"])
    else:
        _assistant_message(action["message"])


def _opening_balance():
    _pid, opening = _context()
    return opening or 0.0


def _render_spending_table(rows):
    if not rows:
        return
    st.bar_chart(
        {name: total for name, total, _ in rows[:8]},
        horizontal=True,
        height=220,
        color="#14B8A6",
        alt="Spending by category",
    )


def _render_advice_card(message):
    """Render financial advice with recommendations and warnings."""
    with st.container(border=True):
        st.caption(":material/lightbulb: **Financial Advice**")
        if message.get("recommendations"):
            st.markdown("**Recommendations:**")
            for rec in message["recommendations"]:
                st.markdown(f"- {rec}")
        if message.get("warnings"):
            st.markdown("**⚠️ Warnings:**")
            for warn in message["warnings"]:
                st.markdown(f"- {warn}")
        if message.get("calculations"):
            with st.expander(":material/calculate: Show calculations"):
                for k, v in message["calculations"].items():
                    st.caption(f"{k}: {v}")


_VERDICT_STYLES = {
    "affordable": (":material/check_circle:", "green"),
    "caution": (":material/report:", "orange"),
    "not_recommended": (":material/block:", "red"),
}


def _render_affordability_card(message):
    """Render purchase affordability analysis (figures computed by Python)."""
    with st.container(border=True):
        st.caption(":material/shopping_cart: **Purchase Affordability Analysis**")

        items = message.get("items") or []
        if items:
            rows = "\n".join(
                f"| {item['description']} | {inr(item['amount'])} | {item.get('category', '—')} |"
                for item in items
            )
            st.markdown(
                "| Item | Amount | Category |\n|---|---|---|\n"
                f"{rows}\n| **Total** | **{inr(message.get('purchase_amount') or 0)}** | |\n"
                + "\n".join(
                    f"| {group['category']} budget | needs {inr(group['subtotal'])} | "
                    + (f"{inr(group['budget']['remaining'])} left" if group.get("budget")
                       else "not set")
                    + " |"
                    for group in message.get("budget_groups") or []
                ),
            )

        verdict = message.get("verdict")
        label = message.get("verdict_label")
        if label:
            icon, color = _VERDICT_STYLES.get(verdict, (":material/help:", "gray"))
            st.badge(f"{label}", icon=icon, color=color)

        col1, col2, col3 = st.columns(3)
        with col1:
            st.metric("Balance after purchase", inr(message.get("estimated_balance_after") or 0))
        with col2:
            st.metric(
                "By balance",
                "✅ Yes" if message.get("affordable_by_balance") else "❌ No",
                help=f"Current balance {inr(message.get('current_balance') or 0)}",
            )
        with col3:
            st.metric(
                "By minimum balance",
                "✅ Yes" if message.get("affordable_by_minimum_balance") else "❌ No",
                help=f"Your floor: {inr(message.get('minimum_balance') or 0)}",
            )

        def _flag(value):
            return "— not set" if value is None else ("✅ Yes" if value else "⚠️ Tight")

        st.caption(
            f"By budget: {_flag(message.get('affordable_by_budget'))} · "
            f"By savings goals: {_flag(message.get('affordable_by_savings_goals'))}"
        )

        if message.get("reasons"):
            st.markdown("**Why:**")
            for reason in message["reasons"]:
                st.markdown(f"- {reason}")
        if message.get("budget_impact"):
            st.info(f"💰 **Budget impact:** {message['budget_impact']}")
        if message.get("savings_impact"):
            st.warning(f"🎯 **Savings impact:** {message['savings_impact']}")

        if message.get("warnings"):
            st.markdown("**⚠️ Watch out:**")
            for warn in message["warnings"]:
                st.markdown(f"- {warn}")

        if message.get("recommendations"):
            st.markdown("**Recommendations:**")
            for rec in message["recommendations"]:
                st.markdown(f"- {rec}")

        if message.get("calculations"):
            with st.expander(":material/calculate: Show calculations"):
                for k, v in message["calculations"].items():
                    st.caption(f"{k}: {v}")


def _render_savings_capacity_card(message):
    """Render the monthly savings-capacity estimate (figures computed by Python)."""
    with st.container(border=True):
        st.caption(":material/savings: **Monthly Savings Capacity**")

        if message.get("verdict") == "insufficient_data":
            st.info(
                "Not enough transaction history for a reliable estimate yet.",
                icon=":material/science:",
            )
        else:
            suggested = message.get("suggested_monthly")
            st.metric("Realistic monthly saving",
                      inr(suggested) if suggested is not None else "—")

        months = ", ".join(message.get("month_keys") or [])
        if months:
            st.caption(
                f"Averaged over {message.get('months_used')} month(s): {months} · "
                f"income {inr(message.get('avg_income') or 0)} vs expenses "
                f"{inr(message.get('avg_expenses') or 0)} "
                f"→ {inr(message.get('avg_net') or 0)} surplus. Transfers excluded."
            )
        if message.get("monthly_savings_target"):
            st.caption(f"Your onboarding savings target: {inr(message['monthly_savings_target'])}/month")
        if message.get("goals_needed_per_month"):
            st.caption(
                f"Your dated savings goals need about "
                f"{inr(message['goals_needed_per_month'])}/month to stay on schedule."
            )

        if message.get("reasons"):
            st.markdown("**Why:**")
            for reason in message["reasons"]:
                st.markdown(f"- {reason}")
        if message.get("warnings"):
            st.markdown("**⚠️ Watch out:**")
            for warn in message["warnings"]:
                st.markdown(f"- {warn}")
        if message.get("recommendations"):
            st.markdown("**Recommendations:**")
            for rec in message["recommendations"]:
                st.markdown(f"- {rec}")
        if message.get("calculations"):
            with st.expander(":material/calculate: Show calculations"):
                for k, v in message["calculations"].items():
                    st.caption(f"{k}: {v}")


def _render_analysis_card(message):
    """Render spending analysis results."""
    with st.container(border=True):
        st.caption(f":material/analytics: **Spending Analysis** ({message.get('focus', 'general')})")

        if message.get("confirmed_patterns"):
            st.markdown("**✅ Confirmed Patterns:**")
            for p in message["confirmed_patterns"]:
                st.markdown(f"- {p}")

        if message.get("possible_patterns"):
            st.markdown("**🔍 Possible Patterns (limited data):**")
            for p in message["possible_patterns"]:
                st.markdown(f"- {p}")

        if message.get("insufficient_data"):
            st.markdown("**❓ Insufficient Data:**")
            for i in message["insufficient_data"]:
                st.caption(f"- {i}")

        if message.get("key_numbers"):
            st.markdown("**Key Numbers:**")
            for k, v in message["key_numbers"].items():
                st.caption(f"- {k}: {v}")

        if message.get("recommendations"):
            st.markdown("**Recommendations:**")
            for rec in message["recommendations"]:
                st.markdown(f"- {rec}")


def _render_proposal_card(proposal, profile_id, opening):
    with st.container(border=True):
        st.markdown(
            "**Proposed transaction** — confirm or cancel; nothing is saved yet."
        )
        st.markdown(
            f"| Field | Value |\n|---|---|\n"
            f"| Type | {TypeLabels[proposal['type']]} |\n"
            f"| Amount | {inr(proposal['amount'])} |\n"
            f"| Description | {proposal['description']} |\n"
            f"| Category | {proposal['category']} |\n"
            f"| Date | {proposal['date'] or datetime.date.today().isoformat()} |\n"
            f"| Payment method | {proposal['payment_method']} |"
        )
        with st.container(horizontal=True):
            if st.button("Confirm & save", type="primary", key="ai_confirm_proposal"):
                # Pop BEFORE saving so a rerun or double click can never save twice.
                st.session_state.pop("ai_pending", None)
                tx_id, error = transaction_manager.create(
                    profile_id,
                    proposal["type"],
                    proposal["amount"],
                    proposal["description"],
                    proposal["category"],
                    proposal["date"] or datetime.date.today(),
                    proposal["payment_method"],
                )
                if tx_id:
                    balance, _ = transaction_manager.balance_after(profile_id, opening)
                    _assistant_message(
                        f"Saved — {proposal['description']} ({inr(proposal['amount'])}). "
                        f"Your balance is now {inr(balance)}."
                    )
                else:
                    _assistant_message(f"I couldn't save that: {error}")
                st.rerun()
            if st.button("Cancel", key="ai_cancel_proposal"):
                st.session_state.pop("ai_pending", None)
                _assistant_message("No problem — I've discarded that without saving.")
                st.rerun()