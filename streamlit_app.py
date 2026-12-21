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
from engine.machine import (
    ROLE_RANKS,
    apply_event,
    approve_proposal,
    enforce_expiry,
    expire_delegation,
    save_resumption_gates,
    supersede_delegation,
)

DISCLAIMER = (
    "Demo prototype. Sample data only, made up to show the governance concept. "
    "No real model, customer, or production data. Not a production tool."
)
COPYRIGHT = "Copyright (c) 2026 Shreedhar Kala. Sample governance prototype; not for production use."
SUBTITLE = (
    "The missing state kernel between engineering signals and governance records. "
    "Not a replacement for your GRC tool."
)

REQUIRED_MODEL_ATTRS = (
    "state",
    "pause_authority",
    "resume_authority",
    "owner_name",
    "evidence_valid",
    "delegation",
    "resumption_conditions",
)

st.set_page_config(page_title="Approval Lifecycle Authority", layout="wide")


def init_demo(is_reset: bool = False) -> None:
    as_of = BASE_DATE
    models, ledger = build_demo_state(as_of)
    for model in models.values():
        enforce_expiry(model, ledger, as_of)
    st.session_state.as_of = as_of
    st.session_state.models = models
    st.session_state.ledger = ledger
    st.session_state.selected_model_id = "payments_fraud"
    st.session_state.last_result = None
    st.session_state.gate_notice = None
    st.session_state.reset_banner = "Demo reset: sample state restored." if is_reset else None


def _session_is_compatible() -> bool:
    models = st.session_state.get("models")
    ledger = st.session_state.get("ledger")
    as_of = st.session_state.get("as_of")
    if not isinstance(models, dict) or not models or ledger is None or as_of is None:
        return False
    if not hasattr(ledger, "quarantined") or not hasattr(ledger, "forensic_snapshot"):
        return False
    first_model = next(iter(models.values()))
    return all(hasattr(first_model, attr) for attr in REQUIRED_MODEL_ATTRS)


def sweep_expiry() -> None:
    for model in st.session_state.models.values():
        enforce_expiry(model, st.session_state.ledger, st.session_state.as_of)


def render_result_banner(res: dict | None) -> None:
    if not res:
        return
    msg = (
        f"{'ALLOWED' if res['allowed'] else 'REFUSED'}: {res['reason']} "
        f"({res['previous_state']} -> {res['new_state']})"
    )
    if res["allowed"]:
        st.success(msg)
    else:
        st.error(msg)


if not _session_is_compatible():
    init_demo(is_reset=False)

sweep_expiry()
models = st.session_state.models
ledger = st.session_state.ledger
verification = ledger.verify_chain()

st.title("Approval Lifecycle Authority")
st.caption(SUBTITLE)
st.info(DISCLAIMER)

if st.session_state.get("reset_banner"):
    st.info(st.session_state.reset_banner)

if ledger.quarantined or not verification["intact"]:
    broken_idx = verification["errors"][0]["index"] if verification["errors"] else "unknown"
    st.error(
        f"QUARANTINED: Hash chain broken at entry #{broken_idx}. "
        f"{ledger.quarantine_reason} All transitions are locked."
    )

c1, c2, c3 = st.columns(3)
with c1:
    if st.button("Advance clock +7 days", width="stretch"):
        st.session_state.last_result = None
        st.session_state.reset_banner = None
        st.session_state.as_of = st.session_state.as_of + timedelta(days=7)
        sweep_expiry()
        st.rerun()
with c2:
    if st.button("Advance clock +20 days", width="stretch"):
        st.session_state.last_result = None
        st.session_state.reset_banner = None
        st.session_state.as_of = st.session_state.as_of + timedelta(days=20)
        sweep_expiry()
        st.rerun()
with c3:
    if st.button("Reset sample data", width="stretch"):
        init_demo(is_reset=True)
        st.rerun()

st.header("1. Portfolio")
st.caption(f"Simulated reference date: {st.session_state.as_of.isoformat()}")
portfolio_rows = [
    {
        "Model": m.name,
        "State": m.state,
        "Days to expiry": "No date" if m.expiry_date is None else (m.expiry_date - st.session_state.as_of).days,
        "Pause authority": m.pause_authority,
        "Resume authority": m.resume_authority,
        "Delegation": (
            f"{m.delegation.delegation_id} v{m.delegation.version} ({m.delegation.status})"
            if m.delegation
            else "None"
        ),
        "Watch / note": m.open_watch_reason,
    }
    for m in models.values()
]
st.dataframe(portfolio_rows, width="stretch", hide_index=True)

st.header("2. Model detail and delegation")
live_models = st.session_state.models
model_ids = list(live_models.keys())
if st.session_state.get("selected_model_id") not in model_ids:
    st.session_state.selected_model_id = model_ids[0]

selected_id = st.selectbox(
    "Select model",
    options=model_ids,
    key="selected_model_id",
    format_func=lambda mid: f"{live_models[mid].name} ({live_models[mid].state})",
)
model = live_models[selected_id]

m1, m2, m3, m4 = st.columns(4)
m1.metric("State", model.state)
m2.metric("Pause authority", model.pause_authority)
m3.metric("Resume authority", model.resume_authority)
m4.metric("Evidence valid", "Yes" if model.evidence_valid else "Invalidated")

if model.delegation:
    d = model.delegation
    st.caption(
        f"Delegation: {d.delegation_id} v{d.version} | Grantor: {d.grantor} | "
        f"Delegate: {d.delegate} | Scope: {', '.join(d.scope)} | "
        f"Expires: {d.expiry_date.isoformat()} | Status: {d.status}"
    )

roles = list(ROLE_RANKS.keys())
actor_role = st.selectbox(
    "Acting role",
    options=roles,
    key=f"actor_role_{model.model_id}",
)
actor_name = st.text_input(
    "Acting person (optional)",
    value=model.owner_name,
    key=f"actor_name_{model.model_id}",
)

st.subheader("Resumption gates")
gate_inputs = []
for idx, cond in enumerate(model.resumption_conditions):
    gc1, gc2 = st.columns([2, 3])
    with gc1:
        met_val = st.checkbox(
            f"{cond.label} (enforced: {'MET' if cond.met else 'OPEN'})",
            value=cond.met,
            key=f"gate_met_{model.model_id}_{idx}_{model.state}_{model.evidence_valid}",
        )
    with gc2:
        ref_val = st.text_input(
            f"Evidence ref / link ({cond.label})",
            value=cond.evidence_ref,
            key=f"gate_ref_{model.model_id}_{idx}",
        )
    gate_inputs.append((met_val, ref_val))

refreshed = st.checkbox(
    "Evidence refreshed",
    value=model.evidence_refreshed,
    key=f"refreshed_{model.model_id}_{model.state}_{model.evidence_valid}",
)

if st.button("Save resumption gates", disabled=ledger.quarantined):
    st.session_state.reset_banner = None
    res = save_resumption_gates(
        model=model,
        ledger=ledger,
        as_of=st.session_state.as_of,
        actor_role=actor_role,
        actor_name=actor_name,
        gate_updates=gate_inputs,
        evidence_refreshed=refreshed,
    )
    st.session_state.last_result = asdict(res)
    st.session_state.gate_notice = res.reason if res.allowed else None
    st.rerun()

if st.session_state.get("gate_notice"):
    st.success(st.session_state.gate_notice)

st.header("3. Transition simulator")
resume_target = st.radio(
    "Resume target",
    options=["RESTRICTED", "APPROVED"],
    horizontal=True,
    key=f"resume_target_{model.model_id}",
)
reval_ref = st.text_input(
    "WATCH revalidation evidence ref",
    value=model.evidence_ref,
    key=f"reval_ref_{model.model_id}",
)

b1, b2, b3, b4 = st.columns(4)
actions = [
    (b1, "Suspend (pause authority)", "pause_authority"),
    (b1, "Inject drift signal", "drift_signal"),
    (b2, "Inject material change", "material_change"),
    (b2, "Inject vendor change notice", "vendor_change_notice"),
    (b3, "Inject incident", "incident"),
    (b3, "Out-of-scope use", "out_of_scope_use"),
    (b4, "Test urgency override", "urgency_override"),
    (b4, "Resume sign-off", "resume_sign_off"),
]
for col, label, trigger in actions:
    with col:
        if st.button(label, width="stretch", disabled=ledger.quarantined):
            st.session_state.reset_banner = None
            st.session_state.gate_notice = None
            res = apply_event(
                model=model,
                ledger=ledger,
                as_of=st.session_state.as_of,
                trigger=trigger,
                actor_role=actor_role,
                resume_target=resume_target,
                actor_name=actor_name,
                evidence_ref=reval_ref,
            )
            st.session_state.last_result = asdict(res)
            st.rerun()

d_col1, d_col2, d_col3 = st.columns(3)
with d_col1:
    if st.button("Revalidate WATCH -> APPROVED", width="stretch", disabled=ledger.quarantined):
        st.session_state.reset_banner = None
        res = apply_event(
            model=model,
            ledger=ledger,
            as_of=st.session_state.as_of,
            trigger="revalidate_watch",
            actor_role=actor_role,
            actor_name=actor_name,
            evidence_ref=reval_ref,
        )
        st.session_state.last_result = asdict(res)
        st.rerun()
with d_col2:
    if st.button("Supersede delegation", width="stretch", disabled=ledger.quarantined):
        st.session_state.reset_banner = None
        res = supersede_delegation(
            model=model,
            ledger=ledger,
            as_of=st.session_state.as_of,
            actor_role=actor_role,
            actor_name=actor_name,
        )
        st.session_state.last_result = asdict(res)
        st.rerun()
with d_col3:
    if model.delegation and st.button("Expire delegation now", width="stretch", disabled=ledger.quarantined):
        st.session_state.reset_banner = None
        res = expire_delegation(
            model=model,
            ledger=ledger,
            as_of=st.session_state.as_of,
            actor_role=actor_role,
            actor_name=actor_name,
        )
        st.session_state.last_result = asdict(res)
        st.rerun()

render_result_banner(st.session_state.last_result)

if model.state == "PROPOSED":
    keep_open = bool(st.session_state.last_result and not st.session_state.last_result["allowed"])
    with st.expander("Approve proposal (Rule 1 + Delegation guard)", expanded=keep_open):
        exp_input = st.date_input("Expiry date", value=None, key=f"exp_{model.model_id}")
        pause_auth_input = st.selectbox(
            "Pause authority (explicit)",
            options=[""] + roles,
            index=0,
            key=f"pause_auth_{model.model_id}",
        )
        scope_input = st.text_input(
            "Required delegation scope (optional)",
            value="",
            key=f"scope_{model.model_id}",
        )
        ev_ref_input = st.text_input("Evidence ref / link", value="", key=f"ev_ref_{model.model_id}")
        ev_complete = st.checkbox("Evidence package complete", value=False, key=f"ev_ok_{model.model_id}")
        if st.button("Approve model", disabled=ledger.quarantined):
            st.session_state.reset_banner = None
            res = approve_proposal(
                model=model,
                ledger=ledger,
                as_of=st.session_state.as_of,
                actor_role=actor_role,
                expiry_date=exp_input,
                pause_authority=pause_auth_input or None,
                evidence_complete=ev_complete,
                evidence_ref=ev_ref_input,
                actor_name=actor_name,
                required_scope=scope_input.strip() or None,
            )
            st.session_state.last_result = asdict(res)
            st.rerun()

st.header("4. Ledger")
l1, l2 = st.columns(2)
with l1:
    if st.button("Verify chain", width="stretch"):
        st.session_state.last_result = None
        st.rerun()
with l2:
    if st.button("Flip 1 byte (tamper demo)", width="stretch"):
        st.session_state.last_result = None
        ledger.flip_byte_in_entry(1)
        st.rerun()

verification = ledger.verify_chain()
ledger_rows = [
    {
        "Index": e.index,
        "Date": e.timestamp,
        "Status": "ALLOWED" if e.allowed else "REFUSED",
        "Model": e.model_name,
        "Actor & delegation": e.delegation_label,
        "Role": e.actor_role,
        "Trigger": e.trigger,
        "Transition": f"{e.previous_state} -> {e.new_state}",
        "Reason": e.reason,
        "Evidence hash": e.evidence_hash[:12] + "...",
        "Previous hash": e.previous_ledger_hash[:12] + "...",
        "Entry hash": e.entry_hash[:12] + "...",
    }
    for e in ledger.entries
]

if verification["intact"]:
    st.success(f"Chain intact ({verification['entry_count']} entries verified; {len(ledger_rows)} rows shown).")
else:
    broken_idx = verification["errors"][0]["index"]
    st.error(
        f"Chain broken at entry #{broken_idx} ({len(ledger_rows)} rows shown): "
        + " | ".join(err["reason"] for err in verification["errors"])
    )

st.dataframe(ledger_rows, width="stretch", hide_index=True)

with st.expander("Full hash detail and JSON export"):
    st.download_button(
        "Export ledger + forensic snapshot JSON",
        data=ledger.export_json(),
        file_name="authority_ledger_export.json",
        mime="application/json",
    )
    st.json([asdict(e) for e in ledger.entries])
    if ledger.forensic_snapshot:
        st.caption("Preserved forensic snapshot (pre-tamper):")
        st.json(ledger.forensic_snapshot)

st.divider()
st.info(DISCLAIMER)
st.caption(COPYRIGHT)