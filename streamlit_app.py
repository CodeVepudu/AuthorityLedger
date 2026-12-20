from __future__ import annotations

from dataclasses import asdict
from datetime import timedelta
from pathlib import Path
import sys

import streamlit as st

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.fixtures import BASE_DATE, build_demo_state
from engine.machine import ROLE_RANKS, apply_event, approve_proposal, enforce_expiry

DISCLAIMER = (
    "Demo prototype. Sample data only, made up to show the governance concept. "
    "No real model, customer, or production data. Not a production tool."
)

SUBTITLE = (
    "The missing state kernel between engineering signals and governance records. "
    "Not a replacement for your GRC tool."
)

st.set_page_config(page_title="Approval Lifecycle Authority", layout="wide")


def init_demo() -> None:
    as_of = BASE_DATE
    models, ledger = build_demo_state(as_of)
    for model in models.values():
        enforce_expiry(model, ledger, as_of)
    st.session_state.as_of = as_of
    st.session_state.models = models
    st.session_state.ledger = ledger
    st.session_state.last_result = None


def sweep_expiry() -> None:
    for model in st.session_state.models.values():
        enforce_expiry(model, st.session_state.ledger, st.session_state.as_of)


if "models" not in st.session_state:
    init_demo()

sweep_expiry()

st.title("Approval Lifecycle Authority")
st.caption(SUBTITLE)
st.info(DISCLAIMER)

ctrl1, ctrl2, ctrl3 = st.columns([1, 1, 1])
with ctrl1:
    if st.button("Advance clock +7 days", use_container_width=True):
        st.session_state.as_of = st.session_state.as_of + timedelta(days=7)
        sweep_expiry()
        st.rerun()
with ctrl2:
    if st.button("Advance clock +20 days", use_container_width=True):
        st.session_state.as_of = st.session_state.as_of + timedelta(days=20)
        sweep_expiry()
        st.rerun()
with ctrl3:
    if st.button("Reset sample data", use_container_width=True):
        init_demo()
        st.rerun()

if st.session_state.last_result:
    res = st.session_state.last_result
    msg = (
        f"{'ALLOWED' if res['allowed'] else 'REFUSED'}: {res['reason']} "
        f"({res['previous_state']} -> {res['new_state']})"
    )
    if res["allowed"]:
        st.success(msg)
    else:
        st.error(msg)

st.header("1. Portfolio")
st.caption(f"Simulated reference date: {st.session_state.as_of.isoformat()}")

models = st.session_state.models
ledger = st.session_state.ledger

portfolio_rows = []
for m in models.values():
    days_left = (
        (m.expiry_date - st.session_state.as_of).days
        if m.expiry_date is not None
        else None
    )
    portfolio_rows.append(
        {
            "Model": m.name,
            "State": m.state,
            "Days to expiry": "No date" if days_left is None else days_left,
            "Pause authority": m.pause_authority,
            "Open watch reason": m.open_watch_reason,
        }
    )

st.dataframe(portfolio_rows, use_container_width=True, hide_index=True)

st.header("2. Model detail")
model_ids = list(models.keys())
selected_id = st.selectbox(
    "Select model",
    options=model_ids,
    format_func=lambda mid: f"{models[mid].name} ({models[mid].state})",
)
model = models[selected_id]

m1, m2, m3, m4 = st.columns(4)
m1.metric("State", model.state)
m2.metric(
    "Days to expiry",
    "No date" if model.expiry_date is None else (model.expiry_date - st.session_state.as_of).days,
)
m3.metric("Pause authority", model.pause_authority)
m4.metric("Evidence valid", "Yes" if model.evidence_valid else "Invalidated")

st.subheader("Resumption gates")
updated_flags = []
for idx, cond in enumerate(model.resumption_conditions):
    updated_flags.append(
        st.checkbox(cond.label, value=cond.met, key=f"gate_{model.model_id}_{idx}")
    )
refreshed = st.checkbox(
    "Evidence refreshed",
    value=model.evidence_refreshed,
    key=f"refreshed_{model.model_id}",
)
if st.button("Save resumption gates"):
    for cond, flag in zip(model.resumption_conditions, updated_flags):
        cond.met = flag
    model.evidence_refreshed = refreshed
    st.rerun()

st.header("3. Transition simulator")
roles = list(ROLE_RANKS.keys())
role_col, target_col = st.columns(2)
with role_col:
    actor_role = st.selectbox(
        "Acting role",
        options=roles,
        index=roles.index(model.pause_authority) if model.pause_authority in roles else 0,
    )
with target_col:
    resume_target = st.radio("Resume target", options=["RESTRICTED", "APPROVED"], horizontal=True)

b1, b2, b3, b4 = st.columns(4)
actions = [
    (b1, "Inject drift signal", "drift_signal"),
    (b1, "Inject vendor change notice", "vendor_change_notice"),
    (b2, "Inject material change", "material_change"),
    (b2, "Inject incident", "incident"),
    (b3, "Suspend (pause authority)", "pause_authority"),
    (b3, "Test blocked urgency override", "urgency_override"),
    (b4, "Sign off and resume", "resume_sign_off"),
]
for col, label, trigger in actions:
    with col:
        if st.button(label, use_container_width=True):
            result = apply_event(
                model=model,
                ledger=ledger,
                as_of=st.session_state.as_of,
                trigger=trigger,
                actor_role=actor_role,
                resume_target=resume_target,
            )
            st.session_state.last_result = asdict(result)
            st.rerun()

if model.state == "PROPOSED":
    with st.expander("Approve proposal (Rule 1 guard)"):
        exp_input = st.date_input("Expiry date", value=None)
        auth_input = st.selectbox("Pause authority", options=roles)
        ev_complete = st.checkbox("Evidence package complete", value=False)
        if st.button("Approve model"):
            result = approve_proposal(
                model=model,
                ledger=ledger,
                as_of=st.session_state.as_of,
                actor_role=actor_role,
                expiry_date=exp_input,
                pause_authority=auth_input,
                evidence_complete=ev_complete,
            )
            st.session_state.last_result = asdict(result)
            st.rerun()

st.header("4. Ledger")
l1, l2 = st.columns(2)
with l1:
    if st.button("Verify chain", use_container_width=True):
        st.session_state.last_verification = ledger.verify_chain()
with l2:
    if st.button("Flip 1 byte (tamper demo)", use_container_width=True):
        ledger.flip_byte_in_entry(1)
        st.session_state.last_verification = ledger.verify_chain()
        st.rerun()

verification = st.session_state.get("last_verification") or ledger.verify_chain()
if verification["intact"]:
    st.success(f"Chain intact ({verification['entry_count']} entries verified).")
else:
    st.error("Chain broken: " + " | ".join(e["reason"] for e in verification["errors"]))

ledger_rows = [
    {
        "Index": e.index,
        "Date": e.timestamp,
        "Model": e.model_name,
        "Actor role": e.actor_role,
        "Trigger": e.trigger,
        "Transition": f"{e.previous_state} -> {e.new_state}",
        "Evidence hash": e.evidence_hash[:12] + "...",
        "Previous hash": e.previous_ledger_hash[:12] + "...",
        "Entry hash": e.entry_hash[:12] + "...",
    }
    for e in ledger.entries
]
st.dataframe(ledger_rows, use_container_width=True, hide_index=True)

COPYRIGHT = "Copyright (c) 2026 Shreedhar Kala. Sample governance prototype; not for production use."

st.divider()
st.info(DISCLAIMER)
st.caption(COPYRIGHT)