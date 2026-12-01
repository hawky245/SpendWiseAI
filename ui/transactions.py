"""Transactions page: add/edit/delete, filters, and chat-style quick entry (Phase 2).

Layout is a single scrolling page (no tabs): quick add, then the add/edit form
directly above the history, so clicking Edit in the history visibly switches
the form into edit mode.
"""

import datetime

import pandas as pd
import streamlit as st

from database import profiles, transactions as db_txns
from database import transactions
from modules import balance_calculator as calc
from modules import transaction_manager as tm
from modules.transaction_parser import parse_transactions
from modules.csv_import import (
    analyze_csv,
    detect_duplicates,
    generate_csv_template,
    import_transactions,
    suggest_categories,
)

_ALL_CATEGORIES = sorted(set(tm.EXPENSE_CATEGORIES) | set(tm.INCOME_CATEGORIES))
_TYPE_ORDER = ("income", "expense", "refund", "transfer")
_CHOOSE_TYPE = "— choose type —"
_TYPE_BY_LABEL = {tm.TypeLabels[t]: t for t in _TYPE_ORDER}


def inr(value):
    return f"₹{value:,.2f}"


def _context():
    """(profile_id, opening_balance) from the completed onboarding, or (None, None)."""
    summary = profiles.get_active_profile_summary()
    if not summary or not summary.get("preference"):
        return None, None
    return summary["id"], summary["preference"].get("current_balance") or 0.0


def _header(profile_id, opening):
    breakdown = calc.balance_breakdown(profile_id, opening)
    m_start, m_end = calc.current_month_range()
    month = calc.month_summary(profile_id, m_start, m_end)
    cols = st.columns(4)
    cols[0].metric("Current balance", inr(breakdown["balance"]))
    cols[1].metric("Income this month", inr(month["income"]))
    cols[2].metric("Expenses this month", inr(month["expenses"]))
    cols[3].metric("Transactions this month", month["count"])
    if breakdown["balance"] < 0:
        st.warning(
            "Your balance is negative — expenses have exceeded the money you actually have. "
            "Transactions are still allowed, but keep it in mind."
        )
    st.caption(
        f"Opening balance {inr(breakdown['opening'])} + income {inr(breakdown['income'])} "
        f"− expenses {inr(breakdown['expenses'])} + refunds {inr(breakdown['refunds'])} "
        f"(transfers of {inr(breakdown['transfers'])} excluded)."
    )


def _after_change(profile_id, opening, verb):
    balance, _ = tm.balance_after(profile_id, opening)
    if balance < 0:
        st.success(f"{verb}. Warning: your balance is now negative ({inr(balance)}).")
    else:
        st.success(f"{verb}. New balance: {inr(balance)}.")


def _add_edit_form(profile_id, opening):
    edit_id = st.session_state.get("tx_edit_id")
    editing = edit_id is not None
    current = None
    if editing:
        current = transactions.get_transaction(edit_id, profile_id)
        if current is None:
            editing = False
            st.session_state.pop("tx_edit_id", None)
            edit_id = None

    st.subheader(
        f":material/edit: Edit transaction #{edit_id}" if editing
        else ":material/add_circle: Add a transaction"
    )
    if editing:
        st.info(
            f"You're editing **“{current['description']}”** ({inr(current['amount'])}, "
            f"{tm.TypeLabels[current['type']]}). Saving updates the existing record — "
            "it will not create a duplicate.",
            icon=":material/edit_note:",
        )

    tx_type = st.segmented_control(
        "Transaction type",
        [tm.TypeLabels[t] for t in _TYPE_ORDER],
        default=tm.TypeLabels[current["type"]] if current else "Expense",
        key=f"tx_type_{edit_id}",
    )
    tx_type = tx_type.lower() if tx_type else "expense"

    with st.form(key=f"tx_form_{edit_id or 'new'}"):
        category = st.selectbox(
            "Category",
            tm.categories_for(tx_type),
            index=(
                tm.categories_for(tx_type).index(current["category"])
                if current and current["category"] in tm.categories_for(tx_type)
                else 0
            ),
            key=f"tx_category_{edit_id}",
        )
        amount = st.number_input(
            "Amount (₹)",
            min_value=0.0,
            step=10.0,
            format="%.2f",
            value=float(current["amount"]) if current else 0.0,
            key=f"tx_amount_{edit_id}",
        )
        description = st.text_input(
            "Description",
            value=current["description"] if current else "",
            placeholder="e.g. lunch with friends",
            key=f"tx_desc_{edit_id}",
        )
        day_col, method_col = st.columns(2)
        date_value = day_col.date_input(
            "Date",
            value=(
                datetime.date.fromisoformat(current["date"]) if current else datetime.date.today()
            ),
            max_value=datetime.date.today(),
            key=f"tx_date_{edit_id}",
        )
        payment = method_col.selectbox(
            "Payment method",
            tm.PAYMENT_METHODS,
            index=tm.PAYMENT_METHODS.index(current["payment_method"]) if current else 0,
            key=f"tx_method_{edit_id}",
        )
        notes = st.text_area(
            "Notes (optional)",
            value=current["notes"] or "" if current else "",
            height=68,
            key=f"tx_notes_{edit_id}",
        )

        linked = None
        if tx_type == "refund":
            expenses = transactions.list_transactions(
                profile_id, tx_types=["expense"], order="newest"
            )
            options = {f"#{e['id']} · {e['description']} · {inr(e['amount'])}": e["id"] for e in expenses}
            labels = ["Not linked to a specific expense"] + list(options)
            default_idx = 0
            if current and current.get("linked_expense_id"):
                for i, lab in enumerate(labels[1:], start=1):
                    if options[lab] == current["linked_expense_id"]:
                        default_idx = i
            picked = st.selectbox(
                "Link to an earlier expense (optional)",
                labels,
                index=default_idx,
                key=f"tx_link_{edit_id}",
            )
            linked = options.get(picked)

        submitted = st.form_submit_button(
            "Save changes" if editing else "Add transaction", type="primary"
        )

    if submitted:
        args = (
            profile_id, tx_type, amount, description, category, date_value, payment,
            notes or None, linked,
        )
        if editing:
            ok, error = tm.update(edit_id, *args)
            if ok:
                st.session_state.pop("tx_edit_id", None)
                _after_change(profile_id, opening, "Transaction updated")
                st.rerun()
        else:
            tx_id, error = tm.create(*args)
            if tx_id:
                _after_change(profile_id, opening, "Transaction added")
                st.rerun()
        if error:
            st.error(error)

    if editing:
        if st.button("Cancel edit", key="tx_cancel_edit"):
            st.session_state.pop("tx_edit_id", None)
            st.rerun()


def _history(profile_id, opening):
    st.subheader(":material/history: History")
    with st.container(horizontal=True):
        search = st.text_input(
            "Search description", key="tx_search", placeholder="e.g. lunch"
        )
        order = st.segmented_control(
            "Order", ["Newest", "Oldest"], default="Newest", key="tx_order"
        )
    with st.container(horizontal=True):
        types_sel = st.pills(
            "Type",
            [tm.TypeLabels[t] for t in ("income", "expense", "refund", "transfer")],
            selection_mode="multi",
            key="tx_filter_types",
        )
        cats_sel = st.multiselect(
            "Categories", _ALL_CATEGORIES, key="tx_filter_cats", placeholder="All categories"
        )
        dates = st.date_input(
            "Date range", value=(), key="tx_filter_dates", format="YYYY-MM-DD"
        )

    date_from = date_to = None
    if isinstance(dates, (list, tuple)) and len(dates) == 2:
        date_from, date_to = (d.isoformat() for d in sorted(dates))

    rows = tm.list_for_profile(
        profile_id,
        tx_types=[t.lower() for t in (types_sel or [])] or None,
        categories=cats_sel or None,
        date_from=date_from,
        date_to=date_to,
        search=search or None,
        order=(order or "Newest").lower(),
    )

    if not rows:
        st.info("No transactions match — add one above or relax the filters.", icon=":material/receipt_long:")
        return

    st.dataframe(
        [
            {
                "Date": r["date"],
                "Type": tm.TypeLabels[r["type"]],
                "Description": r["description"],
                "Category": r["category"],
                "Method": r["payment_method"],
                "Amount": inr(r["amount"]),
            }
            for r in rows
        ],
        hide_index=True,
        alt="Transaction history matching the current filters",
    )

    editing_id = st.session_state.get("tx_edit_id")
    pending = st.session_state.get("tx_delete_pending")
    for r in rows[:50]:
        with st.container(border=True):
            with st.container(horizontal=True):
                st.markdown(
                    f"<span style='color:#94A3B8'>{r['date']}</span>  "
                    f"<b>{r['description']}</b>  "
                    f"<span style='color:#94A3B8'>{r['category']} · {r['payment_method']}</span>",
                    unsafe_allow_html=True,
                )
                st.badge(tm.TypeLabels[r["type"]])
                st.markdown(f"**{inr(r['amount'])}**")
                if editing_id == r["id"]:
                    st.badge("Editing", color="orange")
                if st.button(
                    "Edit",
                    key=f"tx_edit_{r['id']}",
                    disabled=editing_id == r["id"],
                    help="Loads this transaction into the form above for editing",
                ):
                    st.session_state.tx_edit_id = r["id"]
                    st.rerun()
                if pending == r["id"]:
                    st.warning("Delete this transaction?", icon=":material/delete:")
                    if st.button("Confirm delete", key=f"tx_del_yes_{r['id']}"):
                        ok, error = tm.delete(r["id"], profile_id)
                        st.session_state.pop("tx_delete_pending", None)
                        if ok:
                            _after_change(profile_id, opening, "Transaction deleted")
                            st.rerun()
                        if error:
                            st.error(error)
                    if st.button("Keep", key=f"tx_del_no_{r['id']}"):
                        st.session_state.pop("tx_delete_pending", None)
                        st.rerun()
                elif st.button("Delete", key=f"tx_del_{r['id']}"):
                    st.session_state.tx_delete_pending = r["id"]
                    st.rerun()


def _persist_candidate_widgets(i, rev):
    """Copy current widget values of candidate row i into the stored item."""
    items = st.session_state.get("tx_candidates") or []
    if i >= len(items):
        return
    item = items[i]
    type_label = st.session_state.get(f"txc_{rev}_{i}_type")
    if type_label and type_label != _CHOOSE_TYPE:
        item["type"] = _TYPE_BY_LABEL[type_label]
    for field, suffix in (
        ("amount", "amt"),
        ("description", "desc"),
        ("category", "cat"),
        ("payment_method", "pay"),
    ):
        value = st.session_state.get(f"txc_{rev}_{i}_{suffix}")
        if value is not None and value != "":
            item[field] = value


def _persist_all_candidates(rev):
    items = st.session_state.get("tx_candidates") or []
    for i in range(len(items)):
        _persist_candidate_widgets(i, rev)


def _on_candidate_type_change(i, rev):
    """Category options depend on type: store, then bump the revision to rebuild rows."""
    _persist_candidate_widgets(i, rev)
    item = st.session_state.tx_candidates[i]
    if item.get("type") == "transfer":
        item["category"] = "Transfer"
    elif item.get("category") not in tm.categories_for(item.get("type")):
        item["category"] = None
    st.session_state.tx_cand_rev = rev + 1


def _quick_add(profile_id, opening):
    st.subheader(":material/chat: Quick add (chat)")
    st.caption(
        "One or many at a time — try “I spent 150 on lunch”, “Got 3000 from parents and "
        "spent 150 on lunch”, “I got 2000 from parents, spent 200 on lunch and 100 on petrol”."
    )
    prompt = st.chat_input("Describe one or more transactions…", key="tx_chat_input")
    if prompt:
        result = parse_transactions(prompt)
        if result["items"]:
            st.session_state.tx_candidates = result["items"]
            st.session_state.tx_candidates_text = prompt
            st.session_state.tx_cand_rev = st.session_state.get("tx_cand_rev", 0) + 1
        else:
            st.session_state.tx_candidate_question = result["question"]

    question = st.session_state.pop("tx_candidate_question", None)
    if question:
        st.info(question, icon=":material/help:")

    items = st.session_state.get("tx_candidates")
    if not items:
        return

    rev = st.session_state.get("tx_cand_rev", 0)
    st.markdown(
        f"Found **{len(items)} transaction(s)** in: *{st.session_state.get('tx_candidates_text')}* "
        "— review, fix or remove any of them. **Nothing is saved until you confirm.**"
    )
    for i, item in enumerate(items):
        with st.container(border=True):
            st.markdown(f"**Transaction {i + 1}**")
            if item.get("type") is None:
                st.warning(
                    "I found this amount but couldn't tell whether it's money in or out — "
                    "please choose a type.",
                    icon=":material/help:",
                )
            if not item.get("amount"):
                st.warning("This one has no amount yet — enter it.", icon=":material/help:")
            with st.container(horizontal=True):
                type_label = st.selectbox(
                    "Type",
                    [_CHOOSE_TYPE] + [tm.TypeLabels[t] for t in _TYPE_ORDER],
                    index=(
                        1 + _TYPE_ORDER.index(item["type"])
                        if item.get("type") in _TYPE_ORDER
                        else 0
                    ),
                    key=f"txc_{rev}_{i}_type",
                    on_change=_on_candidate_type_change,
                    args=(i, rev),
                    label_visibility="collapsed",
                )
                current_type = _TYPE_BY_LABEL.get(type_label)
                cat_options = tm.categories_for(current_type) if current_type else _ALL_CATEGORIES
                st.selectbox(
                    "Category",
                    cat_options,
                    index=(
                        cat_options.index(item["category"])
                        if item.get("category") in cat_options
                        else 0
                    ),
                    key=f"txc_{rev}_{i}_cat",
                    label_visibility="collapsed",
                )
                st.number_input(
                    "Amount",
                    min_value=0.0,
                    step=10.0,
                    format="%.2f",
                    value=float(item.get("amount") or 0.0),
                    key=f"txc_{rev}_{i}_amt",
                    label_visibility="collapsed",
                )
                st.text_input(
                    "Description",
                    value=item.get("description") or "",
                    key=f"txc_{rev}_{i}_desc",
                    label_visibility="collapsed",
                )
                st.selectbox(
                    "Payment method",
                    tm.PAYMENT_METHODS,
                    index=(
                        tm.PAYMENT_METHODS.index(item["payment_method"])
                        if item.get("payment_method") in tm.PAYMENT_METHODS
                        else 0
                    ),
                    key=f"txc_{rev}_{i}_pay",
                    label_visibility="collapsed",
                )
                if st.button("Remove", key=f"txc_{rev}_{i}_del"):
                    _persist_all_candidates(rev)
                    remaining = st.session_state.tx_candidates
                    remaining.pop(i)
                    st.session_state.tx_cand_rev = rev + 1
                    if not remaining:
                        st.session_state.pop("tx_candidates", None)
                    st.rerun()

    with st.container(horizontal=True):
        if st.button("Confirm & save all", type="primary"):
            _persist_all_candidates(rev)
            to_save = st.session_state.get("tx_candidates") or []
            errors = []
            for i, it in enumerate(to_save):
                label = f"Transaction {i + 1}"
                if not it.get("type"):
                    errors.append(f"{label}: choose a type.")
                    continue
                if not it.get("amount"):
                    errors.append(f"{label}: enter a positive amount.")
                    continue
                category = it.get("category") or (
                    "Transfer" if it["type"] == "transfer" else "Other"
                )
                error = tm.validate(
                    profile_id, it["type"], it["amount"],
                    it.get("description") or label, category,
                    datetime.date.today(),
                    it.get("payment_method") or "Cash",
                )
                if error:
                    errors.append(f"{label}: {error}")
            if errors:
                st.error(" ".join(errors))
            else:
                # Pop BEFORE saving: reruns or double clicks can never save twice.
                st.session_state.pop("tx_candidates", None)
                st.session_state.pop("tx_candidates_text", None)
                st.session_state.tx_cand_rev = rev + 1
                saved = 0
                for it in to_save:
                    tx_id, _ = tm.create(
                        profile_id, it["type"], it["amount"], it["description"],
                        it["category"], datetime.date.today(),
                        it.get("payment_method") or "Cash",
                    )
                    saved += 1 if tx_id else 0
                _after_change(profile_id, opening, f"Saved {saved} transaction(s)")
                st.rerun()
        if st.button("Cancel all"):
            st.session_state.pop("tx_candidates", None)
            st.session_state.pop("tx_candidates_text", None)
            st.session_state.tx_cand_rev = rev + 1
            st.rerun()


def _csv_import_section(profile_id, opening):
    """Adaptive CSV import: auto column detection, review/edit, AI assist, confirm."""
    pref = (profiles.get_active_profile_summary() or {}).get("preference") or {}
    wants_import = pref.get("csv_import_preference") == "import"
    st.subheader(":material/upload: CSV Import")
    with st.expander(
        "Upload a bank statement CSV — columns are detected automatically",
        expanded=wants_import,
    ):
        uploaded_file = st.file_uploader(
            "Choose a CSV file from any bank app",
            type=["csv"],
            key="csv_uploader",
        )
        if not uploaded_file:
            st.info(
                "No fixed template needed: withdrawal/deposit pairs, debit/credit "
                "columns, signed amounts, Dr/Cr markers and running-balance columns "
                "are all handled automatically."
            )
            return

        file_bytes = uploaded_file.read()
        if not file_bytes:
            st.error("Empty file.")
            return

        dayfirst = st.session_state.get("csv_dayfirst")
        result = analyze_csv(file_bytes,
                             mapping=st.session_state.get("csv_manual_mapping"),
                             dayfirst=dayfirst)

        if not result["ok"]:
            _csv_failure_help(result)
            return

        _csv_report_detection(result)

        if result["multi_account"]:
            st.warning(
                f"This statement spans {len(result['accounts'])} of your accounts "
                f"({', '.join(result['accounts'])} — full numbers are hidden). "
                "Review the rows below before importing.",
                icon=":material/account_balance:",
            )

        if result["date_ambiguous"] and dayfirst is None:
            choice = st.radio(
                "The dates could be day-first or month-first — which is it?",
                ["DD/MM/YYYY", "MM/DD/YYYY"],
                horizontal=True,
                key="csv_dayfirst_radio",
            )
            st.session_state.csv_dayfirst = choice == "DD/MM/YYYY"
            st.rerun()

        rows = [t for t in result["transactions"] if t["status"] != "invalid"]
        invalid = [t for t in result["transactions"] if t["status"] == "invalid"]
        summary = result["summary"]
        st.markdown(
            f"**{summary['ok']} ready · {summary['review']} need review · "
            f"{summary['invalid']} invalid** — edit anything below; nothing is saved "
            "until you confirm the import."
        )

        if invalid:
            with st.expander(f"Invalid rows ({len(invalid)}) — not importable"):
                for t in invalid:
                    raw = t.get("raw", {})
                    st.markdown(
                        f"- `{raw.get(result['detected'].get('date', ''), '?')}` — "
                        + "; ".join(t["issues"])
                    )

        editor_df = pd.DataFrame(
            [{k: t[k] for k in ("date", "type", "description", "category",
                                "amount", "payment_method")} for t in rows]
        )
        type_options = list(tm.TypeLabels)
        edited = st.data_editor(
            editor_df,
            key="csv_editor",
            hide_index=True,
            width="stretch",
            column_config={
                "date": st.column_config.TextColumn("Date (YYYY-MM-DD)"),
                "type": st.column_config.SelectboxColumn("Type", options=type_options),
                "description": st.column_config.TextColumn("Description"),
                "category": st.column_config.SelectboxColumn(
                    "Category", options=_ALL_CATEGORIES
                ),
                "amount": st.column_config.NumberColumn("Amount", min_value=0.01,
                                                        format="%.2f"),
                "payment_method": st.column_config.SelectboxColumn(
                    "Payment method", options=tm.PAYMENT_METHODS
                ),
            },
        )

        with st.container(horizontal=True):
            unknown = [t["description"] for t in rows if t.get("ai_candidate")]
            if unknown and st.button(
                f"Suggest categories for {len(unknown)} unknown description(s)",
                key="csv_ai_assist",
            ):
                with st.spinner("Asking the AI provider (descriptions only)…"):
                    suggestions = suggest_categories(unknown)
                if suggestions:
                    st.session_state.csv_ai_suggestions = suggestions
                    st.rerun()
                else:
                    st.info("AI assist unavailable (no API key) or had no suggestions — "
                            "edit the categories in the table instead.")
            if st.button("Discard this file", key="csv_discard"):
                st.session_state.pop("csv_uploader", None)
                st.session_state.pop("csv_dayfirst", None)
                st.rerun()

        suggestions = st.session_state.get("csv_ai_suggestions") or {}
        if suggestions:
            st.caption("AI suggestions (review before applying): "
                       + "; ".join(f"{d} → {c}" for d, c in list(suggestions.items())[:5]))

        _csv_import_confirm(edited, profile_id, opening)


def _csv_report_detection(result):
    detected = result["detected"]
    st.markdown("**Detected columns**")
    st.dataframe(
        [{"Role": r.replace("_", " ").title(), "Column": c} for r, c in detected.items()],
        hide_index=True, width="content",
        alt="Detected column mapping",
    )
    st.caption(
        f"Amount format detected: {result['mode'].replace('_', ' ')} · "
        f"date order: {result['date_order']}"
    )
    unrecognized = result["unrecognized"]
    if unrecognized:
        st.caption("Ignored (unrecognised) columns: " + ", ".join(unrecognized))


def _csv_failure_help(result):
    st.error(" ".join(result["reasons"]) or "Could not interpret this file.")
    st.markdown("**Columns found in your file:** " + (", ".join(result["columns"]) or "none"))
    with st.expander("Map the columns manually"):
        cols = result["columns"]
        if not cols:
            return
        mapping = {
            "date": st.selectbox("Date column", cols, key="csv_map_date"),
            "description": st.selectbox("Description column", cols, key="csv_map_desc"),
            "amount": st.selectbox("Amount column (or none if debit/credit pair)",
                                   ["— none —"] + cols, key="csv_map_amount"),
            "debit": st.selectbox("Debit/withdrawal column (or none)",
                                  ["— none —"] + cols, key="csv_map_debit"),
            "credit": st.selectbox("Credit/deposit column (or none)",
                                   ["— none —"] + cols, key="csv_map_credit"),
        }
        if st.button("Retry with this mapping", type="primary", key="csv_map_retry"):
            st.session_state.csv_manual_mapping = {
                k: v for k, v in mapping.items() if v != "— none —"
            }
            st.rerun()
    with st.expander("CSV format template (if your file cannot be mapped)"):
        st.code(generate_csv_template(), language="csv")


def _csv_import_confirm(edited_df, profile_id, opening):
    existing = db_txns.list_transactions(profile_id)
    candidates = edited_df.to_dict("records")
    duplicates, unique_new = detect_duplicates(candidates, existing)
    if duplicates:
        st.warning(f"{len(duplicates)} transaction(s) look like they already exist "
                   "in your ledger (same date, amount and description) — they will be "
                   "skipped.")
        with st.expander(f"Potential duplicates ({len(duplicates)})"):
            st.dataframe(pd.DataFrame(duplicates)[["date", "description", "amount"]],
                         hide_index=True, width="stretch")

    if st.checkbox("I have reviewed these transactions and want to import the new ones",
                   key="csv_confirm_import"):
        if st.button("Import new transactions only", type="primary", key="csv_do_import"):
            saved, errors = import_transactions(unique_new, profile_id)
            if errors:
                # No rerun here: st.rerun() discards everything rendered in this pass,
                # which would silently swallow the failed-row message.
                st.error(
                    f"{len(errors)} row(s) could not be imported: "
                    + "; ".join(errors[:5])
                    + ("…" if len(errors) > 5 else "")
                )
            if saved:
                st.session_state.pop("csv_uploader", None)
                st.session_state.pop("csv_dayfirst", None)
                st.session_state.pop("csv_ai_suggestions", None)
                st.session_state.pop("csv_confirm_import", None)
                _after_change(profile_id, opening, f"Imported {saved} transaction(s)")
                if not errors:
                    st.rerun()

def render_transactions():
    st.title(":material/receipt_long: Transactions")
    profile_id, opening = _context()
    if profile_id is None:
        st.info(
            "Complete the quick onboarding on the Dashboard first — transactions attach to "
            "your financial profile.",
            icon=":material/person_add:",
        )
        return

    _header(profile_id, opening)
    _csv_import_section(profile_id, opening)
    _quick_add(profile_id, opening)
    _add_edit_form(profile_id, opening)
    _history(profile_id, opening)
