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
    PAUSE_AUTHORITIES,
    ROLE_RANKS,
    apply_event,
    approve_proposal,
    enforce_expiry,
    expire_delegation,
    save_resumption_gates,
    supersede_delegation,
)

DISCLAIMER = (
    "Demo only. Sample data. Role is simulated. No login. Identity is not verified. "
    "Hash chain detects edits to hashed records. It does not prove identity or authority. "
    "Not a production tool and not a compliance claim."
)
COPYRIGHT = "Copyright (c) 2026 Sreedhar Kala. Sample governance prototype; not for production use."
SUBTITLE = "Approval lifecycle demo with sample data. Not a replacement for your GRC tool."

REQUIRED_MODEL_ATTRS = (
    "state",
    "pause_authority",
    "resume_authority",
    "owner_name",
    "evidence_valid",
    "versions",
    "business_owner_name",
    "delegation",
    "resumption_conditions",
    "evidence_invalidated_at",
    "used_evidence_refs",
)

st.set_page_config(page_title="Approval Lifecycle Authority", layout="wide")


def init_demo(is_reset: bool = False) -> None:
    # Epoch must never repeat. Gate widgets are keyed by epoch, and a
    # repeated epoch can resurrect stale frontend widget values, for
    # example an unchecked PSI gate after reset. Gate epoch can run
    # ahead of widget epoch, so take the max of both.
    epoch = max(
        int(st.session_state.get("widget_epoch", 0)),
        int(st.session_state.get("gate_epoch", 0)),
    ) + (1 if is_reset else 0)
    for key in list(st.session_state.keys()):
        del st.session_state[key]
    st.session_state.widget_epoch = epoch
    st.session_state.gate_epoch = epoch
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
    st.session_state.reset_banner = "Demo reset: sample state, acting role, and acting person restored." if is_reset else None
    st.session_state.actor_role = "Model Risk Committee"
    st.session_state.actor_name = "Committee Chair"
    # Explicit action-input defaults. Reset must not leave a prior reason,
    # executive entry, evidence entry, or approval entry in a widget.
    st.session_state.user_reason = ""
    for model_id, model in models.items():
        st.session_state[f"evidence_refresh_cleared_{model_id}"] = False
        st.session_state[f"exec_impact_{model_id}"] = model.executive_impact or "Not assessed"
        st.session_state[f"exec_name_{model_id}"] = model.executive_name
        st.session_state[f"exec_dir_{model_id}"] = model.executive_direction
        st.session_state[f"gate_ev_ref_{model_id}_{epoch}"] = ""
        st.session_state[f"gate_ev_date_{model_id}_{epoch}"] = as_of
        st.session_state[f"gate_ev_owner_{model_id}_{epoch}"] = ""
        st.session_state[f"gate_ev_expiry_{model_id}_{epoch}"] = as_of + timedelta(days=90)
        st.session_state[f"reval_ref_{model_id}_{epoch}"] = ""
        # Seed gate widgets explicitly with sample defaults. Relying on
        # the widget value= default alone let a prior unchecked gate
        # survive reset in the frontend, so an immediate save after
        # reset could open a gate the user never touched.
        for idx, cond in enumerate(model.resumption_conditions):
            st.session_state[f"gate_met_{model_id}_{idx}_{epoch}"] = cond.met
            st.session_state[f"gate_ref_{model_id}_{idx}_{epoch}"] = cond.evidence_ref
        st.session_state[f"refreshed_{model_id}_{epoch}"] = False
        st.session_state[f"resume_target_{model_id}"] = "RESTRICTED"
        st.session_state[f"exp_{model_id}"] = None
        st.session_state[f"pause_auth_{model_id}"] = ""
        st.session_state[f"scope_{model_id}"] = ""
        st.session_state[f"ev_ref_{model_id}"] = ""
        st.session_state[f"ev_ok_{model_id}"] = False
        st.session_state[f"approve_ev_date_{model_id}"] = as_of
        st.session_state[f"approve_ev_owner_{model_id}"] = ""
        st.session_state[f"approve_ev_expiry_{model_id}"] = as_of + timedelta(days=90)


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


def sweep_expiry() -> set[str]:
    expired: set[str] = set()
    for model in st.session_state.models.values():
        if enforce_expiry(model, st.session_state.ledger, st.session_state.as_of):
            expired.add(model.model_id)
    return expired


def _seed(key: str, value):
    """Seed a widget value only if absent, then return the key.

    Existing keys hold unsaved user input and must survive reruns and
    clock advances. New keys, after an epoch bump or reset, start from
    the enforced sample or model state passed in.
    """
    if key not in st.session_state:
        st.session_state[key] = value
    return key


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

def _advance_clock(days: int) -> None:
    st.session_state.last_result = None
    st.session_state.reset_banner = None
    st.session_state.as_of = st.session_state.as_of + timedelta(days=days)
    expired = sweep_expiry()
    # Do not bump epochs on clock advance. Epoch-keyed gate widgets would
    # be recreated and unsaved checkboxes, refs, owner, and WATCH ref
    # would be lost. That also broke the drift window flow: save starts
    # the window, advance 7 days, save again to complete with the same
    # inputs. Only refresh gate widgets if the selected model expired,
    # because its gates were invalidated by the clock.
    if st.session_state.get("selected_model_id") in expired:
        st.session_state.gate_epoch += 1
    st.rerun()


c1, c2, c3 = st.columns(3)
with c1:
    if st.button("Advance clock +7 days", width="stretch"):
        _advance_clock(7)
with c2:
    if st.button("Advance clock +20 days", width="stretch"):
        _advance_clock(20)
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
        "Business owner": m.business_owner_name,
        "Versions": ", ".join(f"{k} {v}" for k, v in m.versions.items()),
        "Evidence": m.evidence_ref or "None",
        "Watch / note": m.open_watch_reason,
    }
    for m in models.values()
]
portfolio_key = "portfolio_" + "_".join(
    f"{m.model_id}:{m.state}:{m.evidence_valid}" for m in models.values()
) + f"_{st.session_state.as_of.isoformat()}_{len(ledger.entries)}"
st.dataframe(portfolio_rows, width="stretch", hide_index=True, key=portfolio_key)

st.header("2. Model detail and delegation")
live_models = st.session_state.models
model_ids = list(live_models.keys())
if st.session_state.get("selected_model_id") not in model_ids:
    st.session_state.selected_model_id = model_ids[0]

# Stable model_id selection. Label deliberately excludes state, because a
# changing label can make Streamlit treat the widget as new and reset the
# selection to the first model after an action. State is shown below.
selected_id = st.selectbox(
    "Select model",
    options=model_ids,
    key="selected_model_id",
    format_func=lambda mid: live_models[mid].name,
)
model = live_models[selected_id]
st.caption(f"Selected model: {model.name} | State: {model.state}")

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

def _role_changed() -> None:
    defaults = {
        "Model Risk Committee": "Committee Chair", "Business Owner": model.business_owner_name,
        "Payments Risk Lead": "Elena Vance", "Vendor Risk Lead": "Priya Nair",
        "Model Risk Owner": "Marcus Chen", "ML Engineer": "Samir Patel",
    }
    st.session_state.actor_name = defaults.get(st.session_state.actor_role, st.session_state.actor_role)

actor_role = st.selectbox("Acting role (simulated)", options=roles, key="actor_role", on_change=_role_changed)
actor_name = st.text_input("Acting person (simulated, not verified)", key="actor_name")
user_reason = st.text_input(
    "Reason for next action (required, at least 10 characters)",
    key="user_reason",
    placeholder="Why is this action being taken?",
)
st.caption(
    f"Business owner: {model.business_owner_name} ({model.business_owner_role}) | "
    f"Versions: " + ", ".join(f"{k} {v}" for k, v in model.versions.items())
)
if model.approved_versions:
    st.caption("Approved versions: " + ", ".join(f"{k} {v}" for k, v in model.approved_versions.items()))
if model.last_change:
    c = model.last_change
    st.caption(f"Last change: {c.get('trigger')} on {c.get('date')}, {c.get('version_field')} {c.get('old_version')} to {c.get('new_version')}, reported by {c.get('reported_by')}.")
st.caption(
    f"Evidence: {model.evidence_ref or 'none'} | Date: {model.evidence_date or 'none'} | "
    f"Owner: {model.evidence_owner or 'none'} | Expiry: {model.evidence_expiry or 'none'}"
    + (
        f" | Latest invalidation: {model.evidence_invalidated_at.isoformat()}. "
        "Fresh evidence must be dated on or after that date."
        if getattr(model, "evidence_invalidated_at", None)
        else ""
    )
)
training_warning = model.training_warning(st.session_state.as_of)
st.caption(
    f"Training: {model.training_role}, last {model.last_training_date}, "
    f"refresh trigger {model.training_refresh_trigger}, next due {model.next_training_due}."
)
if training_warning:
    st.warning(training_warning + " Warning only. It does not block approval.")
# Executive fields use stable per-model keys with no epoch, so they survive
# actions and reruns until the user changes them or resets the demo.
for _k, _v in [
    (f"exec_impact_{model.model_id}", model.executive_impact or "Not assessed"),
    (f"exec_name_{model.model_id}", model.executive_name),
    (f"exec_dir_{model.model_id}", model.executive_direction),
]:
    if _k not in st.session_state:
        st.session_state[_k] = _v
exec_c1, exec_c2, exec_c3 = st.columns(3)
with exec_c1:
    executive_impact = st.selectbox("Executive impact", ["Not assessed", "Low", "Substantial"], key=f"exec_impact_{model.model_id}")
with exec_c2:
    executive_name = st.text_input("Executive name", key=f"exec_name_{model.model_id}")
with exec_c3:
    executive_direction = st.text_input("Executive direction", key=f"exec_dir_{model.model_id}")

st.subheader("Resumption gates")
gate_epoch = st.session_state.gate_epoch
gate_inputs = []
for idx, cond in enumerate(model.resumption_conditions):
    gc1, gc2 = st.columns([2, 3])
    with gc1:
        met_val = st.checkbox(
            f"{cond.label} (enforced: {'MET' if cond.met else 'OPEN'})",
            key=_seed(f"gate_met_{model.model_id}_{idx}_{gate_epoch}", cond.met),
        )
    with gc2:
        ref_val = st.text_input(
            f"Evidence ref / link ({cond.label})",
            key=_seed(f"gate_ref_{model.model_id}_{idx}_{gate_epoch}", cond.evidence_ref),
        )
    if cond.time_gate_days > 0 and cond.started_on is not None and not cond.met:
        elapsed = (st.session_state.as_of - cond.started_on).days
        if elapsed >= cond.time_gate_days:
            st.caption(
                f"{cond.label}: window started {cond.started_on.isoformat()}, "
                f"{elapsed}/{cond.time_gate_days} simulated days elapsed. Ready to save."
            )
        else:
            st.caption(
                f"{cond.label}: window started {cond.started_on.isoformat()}, "
                f"{elapsed}/{cond.time_gate_days} simulated days elapsed."
            )
    gate_inputs.append((met_val, ref_val))

refreshed = st.checkbox(
    "Evidence refreshed",
    key=_seed(
        f"refreshed_{model.model_id}_{gate_epoch}",
        bool(
            model.evidence_refreshed
            and model.evidence_valid
            and model.evidence_ref
            and not st.session_state.get(f"evidence_refresh_cleared_{model.model_id}", False)
        ),
    ),
    help="Leave unchecked for an unrelated gate change. Existing valid evidence is preserved.",
)

ev_c1, ev_c2, ev_c3, ev_c4 = st.columns(4)
with ev_c1:
    gate_evidence_ref = st.text_input("Fresh evidence ref", key=_seed(f"gate_ev_ref_{model.model_id}_{gate_epoch}", ""), placeholder="EV-2026-001")
with ev_c2:
    gate_evidence_date = st.date_input("Evidence date", key=_seed(f"gate_ev_date_{model.model_id}_{gate_epoch}", st.session_state.as_of))
with ev_c3:
    gate_evidence_owner = st.text_input("Evidence owner", key=_seed(f"gate_ev_owner_{model.model_id}_{gate_epoch}", ""))
with ev_c4:
    gate_evidence_expiry = st.date_input("Evidence expiry", key=_seed(f"gate_ev_expiry_{model.model_id}_{gate_epoch}", st.session_state.as_of + timedelta(days=90)))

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
        user_reason=user_reason,
        evidence_ref=gate_evidence_ref,
        evidence_date=gate_evidence_date,
        evidence_owner=gate_evidence_owner,
        evidence_expiry=gate_evidence_expiry,
    )
    if res.allowed:
        # New gate epoch gives blank fresh-evidence fields. Mark refresh
        # cleared so the checkbox also resets unchecked instead of showing
        # checked beside blank ref and owner fields.
        st.session_state[f"evidence_refresh_cleared_{model.model_id}"] = True
        st.session_state.gate_epoch += 1
    # On refusal keep gate_epoch unchanged so entered gate and evidence
    # inputs are preserved for correction.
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
    "WATCH revalidation fresh evidence ref",
    key=_seed(f"reval_ref_{model.model_id}_{st.session_state.gate_epoch}", ""),
    placeholder="EV-2026-002",
)
st.caption("Revalidation uses the evidence date, owner, and expiry fields above.")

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
                user_reason=user_reason,
                evidence_date=gate_evidence_date,
                evidence_owner=gate_evidence_owner,
                evidence_expiry=gate_evidence_expiry,
                executive_impact=executive_impact,
                executive_name=executive_name,
                executive_direction=executive_direction,
            )
            if res.allowed and trigger in {"drift_signal", "material_change", "vendor_change_notice", "incident", "out_of_scope_use"}:
                # Gates were invalidated, so gate widgets must show the
                # enforced open state. A refused change keeps inputs.
                st.session_state.gate_epoch += 1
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
            user_reason=user_reason,
            evidence_date=gate_evidence_date,
            evidence_owner=gate_evidence_owner,
            evidence_expiry=gate_evidence_expiry,
            executive_impact=executive_impact,
            executive_name=executive_name,
            executive_direction=executive_direction,
        )
        if res.allowed:
            st.session_state[f"evidence_refresh_cleared_{model.model_id}"] = True
            st.session_state.gate_epoch += 1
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
            user_reason=user_reason,
        )
        if res.allowed:
            st.session_state.gate_epoch += 1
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
            user_reason=user_reason,
        )
        if res.allowed:
            st.session_state.gate_epoch += 1
        st.session_state.last_result = asdict(res)
        st.rerun()

render_result_banner(st.session_state.last_result)

if model.state == "PROPOSED":
    keep_open = bool(st.session_state.last_result and not st.session_state.last_result["allowed"])
    with st.expander("Approve proposal (Rule 1 + Delegation guard)", expanded=keep_open):
        exp_input = st.date_input("Expiry date", value=None, key=f"exp_{model.model_id}")
        pause_auth_input = st.selectbox(
            "Pause authority (explicit)",
            options=[""] + list(PAUSE_AUTHORITIES),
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
        approve_evidence_date = st.date_input("Evidence date", value=st.session_state.as_of, key=f"approve_ev_date_{model.model_id}")
        approve_evidence_owner = st.text_input("Evidence owner", value="", key=f"approve_ev_owner_{model.model_id}")
        approve_evidence_expiry = st.date_input("Evidence expiry", value=st.session_state.as_of + timedelta(days=90), key=f"approve_ev_expiry_{model.model_id}")
        st.caption("Approval also requires every gate met with fresh valid evidence.")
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
                user_reason=user_reason,
                evidence_date=approve_evidence_date,
                evidence_owner=approve_evidence_owner,
                evidence_expiry=approve_evidence_expiry,
                executive_impact=executive_impact,
                executive_name=executive_name,
                executive_direction=executive_direction,
            )
            if res.allowed:
                st.session_state[f"evidence_refresh_cleared_{model.model_id}"] = True
                st.session_state.gate_epoch += 1
            st.session_state.last_result = asdict(res)
            st.rerun()

st.header("4. Ledger")
l1, l2 = st.columns(2)
with l1:
    if st.button("Verify chain", width="stretch"):
        st.session_state.last_result = None
        st.session_state.widget_epoch += 1
        st.rerun()
with l2:
    if st.button("Flip 1 byte (tamper demo)", width="stretch"):
        st.session_state.last_result = None
        ledger.flip_byte_in_entry(1)
        st.session_state.widget_epoch += 1
        st.rerun()

verification = ledger.verify_chain()
ledger_rows = [
    {
        "Index": e.index,
        "Simulated timestamp": e.timestamp,
        "Status": "ALLOWED" if e.allowed else "REFUSED",
        "Model": e.model_name,
        "Actor & delegation": e.delegation_label,
        "Role": e.actor_role,
        "Trigger": e.trigger,
        "Transition": f"{e.previous_state} -> {e.new_state}",
        "Reason": e.reason,
        "User reason": e.user_reason,
        "Authority basis": e.authority_basis,
        "Evidence ref": e.evidence_ref,
        "Evidence expiry": e.evidence_expiry,
        "Versions": ", ".join(f"{k} {v}" for k, v in e.versions.items()),
        "Version change": str(e.version_change),
        "Executive escalation": str(e.executive_escalation),
        "Training warning": e.training_warning,
        "Evidence hash": e.evidence_hash,
        "Previous hash": e.previous_ledger_hash,
        "Entry hash": e.entry_hash,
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

st.caption("Simulated timestamps increase by one simulated minute per ledger entry on the same simulated date.")
ledger_key = f"ledger_grid_{len(ledger_rows)}_{ledger.entries[-1].entry_hash if ledger.entries else 'empty'}_{st.session_state.widget_epoch}"
st.dataframe(ledger_rows, width="stretch", hide_index=True, key=ledger_key)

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