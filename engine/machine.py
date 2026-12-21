from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from engine.fixtures import Delegation, ModelRecord, STRICTNESS_RANK
from engine.ledger import HashChainLedger

ROLE_RANKS = {
    "Model Risk Committee": 4,
    "Payments Risk Lead": 3,
    "Vendor Risk Lead": 3,
    "Model Risk Owner": 2,
    "ML Engineer": 1,
    "Product Manager": 1,
}

DEFAULT_ACTOR_NAMES = {
    "Model Risk Committee": "Committee Chair",
    "Payments Risk Lead": "Elena Vance",
    "Vendor Risk Lead": "Priya Nair",
    "Model Risk Owner": "Marcus Chen",
    "ML Engineer": "Samir Patel",
    "Product Manager": "Jordan Lee",
}


@dataclass
class TransitionResult:
    allowed: bool
    previous_state: str
    new_state: str
    reason: str
    missing_fields: list[str] | None = None


def _check_quarantine(model: ModelRecord, ledger: HashChainLedger) -> TransitionResult | None:
    verification = ledger.verify_chain()
    if ledger.quarantined or not verification["intact"]:
        reason = ledger.quarantine_reason or "Hash chain integrity failed; transitions locked."
        return TransitionResult(
            allowed=False,
            previous_state=model.state,
            new_state=model.state,
            reason=reason,
        )
    return None


def _can_resume(model: ModelRecord, actor_role: str) -> bool:
    return actor_role in {model.resume_authority, "Model Risk Committee"}


def _resume_authority_label(model: ModelRecord) -> str:
    if model.resume_authority == "Model Risk Committee":
        return "Model Risk Committee"
    return f"{model.resume_authority} or Model Risk Committee"


def enforce_expiry(model: ModelRecord, ledger: HashChainLedger, as_of: date) -> bool:
    if ledger.quarantined:
        return False
    if model.expiry_date is not None and as_of >= model.expiry_date and model.state != "EXPIRED":
        prev = model.state
        model.state = "EXPIRED"
        model.evidence_valid = False
        d = model.delegation
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_name="Clock Kernel",
            actor_role="System",
            delegation_id=d.delegation_id if d else None,
            delegation_version=d.version if d else None,
            trigger="clock_expiry",
            previous_state=prev,
            new_state="EXPIRED",
            evidence_payload={"expiry_date": model.expiry_date.isoformat(), "as_of": as_of.isoformat()},
            reason=f"Approval expired automatically on {model.expiry_date.isoformat()}.",
            allowed=True,
        )
        return True
    return False


def expire_delegation(
    model: ModelRecord,
    ledger: HashChainLedger,
    as_of: date,
    actor_role: str,
    actor_name: str | None = None,
) -> TransitionResult:
    q = _check_quarantine(model, ledger)
    if q:
        return q

    d = model.delegation
    if not d:
        return TransitionResult(False, model.state, model.state, "No delegation to expire.")

    resolved_actor = (actor_name or DEFAULT_ACTOR_NAMES.get(actor_role, actor_role)).strip()
    d.expiry_date = as_of - timedelta(days=1)
    d.status = "EXPIRED"
    reason = f"Delegation {d.delegation_id} v{d.version} marked EXPIRED as of {as_of.isoformat()}."

    ledger.append(
        timestamp=as_of.isoformat(),
        model_id=model.model_id,
        model_name=model.name,
        actor_name=resolved_actor,
        actor_role=actor_role,
        delegation_id=d.delegation_id,
        delegation_version=d.version,
        trigger="expire_delegation",
        previous_state=model.state,
        new_state=model.state,
        evidence_payload={
            "delegation_id": d.delegation_id,
            "version": d.version,
            "expiry_date": d.expiry_date.isoformat(),
        },
        reason=reason,
        allowed=True,
    )
    return TransitionResult(True, model.state, model.state, reason)


def save_resumption_gates(
    model: ModelRecord,
    ledger: HashChainLedger,
    as_of: date,
    actor_role: str,
    actor_name: str | None = None,
    gate_updates: list[tuple[bool, str]] | None = None,
    evidence_refreshed: bool = False,
) -> TransitionResult:
    q = _check_quarantine(model, ledger)
    if q:
        return q

    resolved_actor = (actor_name or DEFAULT_ACTOR_NAMES.get(actor_role, actor_role)).strip()
    d = model.delegation

    if not _can_resume(model, actor_role):
        auth_label = _resume_authority_label(model)
        reason = f"Role '{actor_role}' cannot save resumption gates; requires {auth_label}."
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_name=resolved_actor,
            actor_role=actor_role,
            delegation_id=d.delegation_id if d else None,
            delegation_version=d.version if d else None,
            trigger="save_gates",
            previous_state=model.state,
            new_state=model.state,
            evidence_payload={"refreshed": evidence_refreshed},
            reason=reason,
            allowed=False,
        )
        return TransitionResult(False, model.state, model.state, reason)

    if gate_updates:
        for cond, (wants_met, ev_ref) in zip(model.resumption_conditions, gate_updates):
            clean_ref = ev_ref.strip()
            if wants_met and not clean_ref:
                reason = f"Gate '{cond.label}' requires an evidence reference before marking met."
                ledger.append(
                    timestamp=as_of.isoformat(),
                    model_id=model.model_id,
                    model_name=model.name,
                    actor_name=resolved_actor,
                    actor_role=actor_role,
                    delegation_id=d.delegation_id if d else None,
                    delegation_version=d.version if d else None,
                    trigger="save_gates",
                    previous_state=model.state,
                    new_state=model.state,
                    evidence_payload={"gate": cond.label, "missing": "evidence_ref"},
                    reason=reason,
                    allowed=False,
                )
                return TransitionResult(False, model.state, model.state, reason, ["evidence_ref"])

            if wants_met and cond.time_gate_days > 0:
                if cond.started_on is None:
                    cond.started_on = as_of
                    cond.evidence_ref = clean_ref
                    cond.met = False
                    reason = (
                        f"Time-based gate '{cond.label}' started on {as_of.isoformat()}; "
                        f"requires {cond.time_gate_days} simulated days before it can be met."
                    )
                    ledger.append(
                        timestamp=as_of.isoformat(),
                        model_id=model.model_id,
                        model_name=model.name,
                        actor_name=resolved_actor,
                        actor_role=actor_role,
                        delegation_id=d.delegation_id if d else None,
                        delegation_version=d.version if d else None,
                        trigger="save_gates",
                        previous_state=model.state,
                        new_state=model.state,
                        evidence_payload={"gate": cond.label, "started_on": as_of.isoformat()},
                        reason=reason,
                        allowed=False,
                    )
                    return TransitionResult(False, model.state, model.state, reason)

                elapsed = (as_of - cond.started_on).days
                if elapsed < cond.time_gate_days:
                    cond.evidence_ref = clean_ref
                    cond.met = False
                    reason = (
                        f"Time-based gate '{cond.label}' only has {elapsed}/{cond.time_gate_days} "
                        "simulated days elapsed; cannot be satisfied on the same day or early."
                    )
                    ledger.append(
                        timestamp=as_of.isoformat(),
                        model_id=model.model_id,
                        model_name=model.name,
                        actor_name=resolved_actor,
                        actor_role=actor_role,
                        delegation_id=d.delegation_id if d else None,
                        delegation_version=d.version if d else None,
                        trigger="save_gates",
                        previous_state=model.state,
                        new_state=model.state,
                        evidence_payload={"gate": cond.label, "elapsed_days": elapsed},
                        reason=reason,
                        allowed=False,
                    )
                    return TransitionResult(False, model.state, model.state, reason)

            cond.met = wants_met
            cond.evidence_ref = clean_ref

    model.evidence_refreshed = evidence_refreshed
    if evidence_refreshed:
        model.evidence_valid = True

    reason = f"Resumption gates saved by {resolved_actor} ({actor_role})."
    ledger.append(
        timestamp=as_of.isoformat(),
        model_id=model.model_id,
        model_name=model.name,
        actor_name=resolved_actor,
        actor_role=actor_role,
        delegation_id=d.delegation_id if d else None,
        delegation_version=d.version if d else None,
        trigger="save_gates",
        previous_state=model.state,
        new_state=model.state,
        evidence_payload={"evidence_refreshed": evidence_refreshed},
        reason=reason,
        allowed=True,
    )
    return TransitionResult(True, model.state, model.state, reason)


def approve_proposal(
    model: ModelRecord,
    ledger: HashChainLedger,
    as_of: date,
    actor_role: str,
    expiry_date: date | None,
    pause_authority: str | None,
    evidence_complete: bool,
    evidence_ref: str = "",
    actor_name: str | None = None,
    delegation: Delegation | None = None,
    required_scope: str | None = None,
) -> TransitionResult:
    q = _check_quarantine(model, ledger)
    if q:
        return q

    resolved_actor = (actor_name or DEFAULT_ACTOR_NAMES.get(actor_role, actor_role)).strip()
    active_delegation = delegation or model.delegation
    missing: list[str] = []

    if expiry_date is None or expiry_date <= as_of:
        missing.append("expiry_date (must be strictly in the future)")
    if not pause_authority:
        missing.append("pause_authority")
    if not evidence_complete or not evidence_ref.strip():
        missing.append("evidence_package_and_ref")

    d_valid, d_reason = (
        active_delegation.validate(as_of, required_scope=required_scope)
        if active_delegation
        else (False, "No delegation attached.")
    )
    if not d_valid:
        missing.append(f"delegation ({d_reason})")

    if missing:
        reason = "Approval refused; missing or invalid fields: " + ", ".join(missing) + "."
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_name=resolved_actor,
            actor_role=actor_role,
            delegation_id=active_delegation.delegation_id if active_delegation else None,
            delegation_version=active_delegation.version if active_delegation else None,
            trigger="approve_proposal",
            previous_state=model.state,
            new_state=model.state,
            evidence_payload={"missing": missing, "expiry_date": str(expiry_date)},
            reason=reason,
            allowed=False,
        )
        return TransitionResult(False, model.state, model.state, reason, missing)

    prev = model.state
    model.state = "APPROVED"
    model.expiry_date = expiry_date
    model.pause_authority = pause_authority
    model.delegation = active_delegation
    model.evidence_valid = True
    model.evidence_refreshed = True
    model.evidence_ref = evidence_ref.strip()
    model.open_watch_reason = ""

    reason = (
        f"Approved by {resolved_actor} under delegation "
        f"{active_delegation.delegation_id} v{active_delegation.version}."
    )
    ledger.append(
        timestamp=as_of.isoformat(),
        model_id=model.model_id,
        model_name=model.name,
        actor_name=resolved_actor,
        actor_role=actor_role,
        delegation_id=active_delegation.delegation_id,
        delegation_version=active_delegation.version,
        trigger="approve_proposal",
        previous_state=prev,
        new_state="APPROVED",
        evidence_payload={"expiry_date": expiry_date.isoformat(), "evidence_ref": model.evidence_ref},
        reason=reason,
        allowed=True,
    )
    return TransitionResult(True, prev, "APPROVED", reason)


def supersede_delegation(
    model: ModelRecord,
    ledger: HashChainLedger,
    as_of: date,
    actor_role: str,
    actor_name: str | None = None,
    new_version: int | None = None,
) -> TransitionResult:
    q = _check_quarantine(model, ledger)
    if q:
        return q

    resolved_actor = (actor_name or DEFAULT_ACTOR_NAMES.get(actor_role, actor_role)).strip()
    d = model.delegation
    if not d:
        return TransitionResult(False, model.state, model.state, "No delegation to supersede.")

    old_id, old_ver = d.delegation_id, d.version
    d.status = "SUPERSEDED"
    prev = model.state
    model.evidence_valid = False
    model.evidence_refreshed = False

    if prev == "APPROVED":
        model.state = "WATCH"
        model.open_watch_reason = f"Delegation {old_id} v{old_ver} superseded; evidence invalidated."
        reason = (
            f"Delegation {old_id} v{old_ver} superseded; live APPROVED model dropped to WATCH "
            "and evidence invalidated."
        )
    else:
        reason = f"Delegation {old_id} v{old_ver} marked SUPERSEDED; evidence invalidated."

    if new_version is not None:
        d.version = new_version

    ledger.append(
        timestamp=as_of.isoformat(),
        model_id=model.model_id,
        model_name=model.name,
        actor_name=resolved_actor,
        actor_role=actor_role,
        delegation_id=old_id,
        delegation_version=old_ver,
        trigger="supersede_delegation",
        previous_state=prev,
        new_state=model.state,
        evidence_payload={"superseded_delegation": f"{old_id} v{old_ver}"},
        reason=reason,
        allowed=True,
    )
    return TransitionResult(True, prev, model.state, reason)


def apply_event(
    model: ModelRecord,
    ledger: HashChainLedger,
    as_of: date,
    trigger: str,
    actor_role: str,
    resume_target: str = "RESTRICTED",
    actor_name: str | None = None,
    evidence_ref: str = "",
) -> TransitionResult:
    q = _check_quarantine(model, ledger)
    if q:
        return q

    enforce_expiry(model, ledger, as_of)
    resolved_actor = (actor_name or DEFAULT_ACTOR_NAMES.get(actor_role, actor_role)).strip()
    prev = model.state
    d = model.delegation

    def refuse(reason: str, trigger_name: str = trigger) -> TransitionResult:
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_name=resolved_actor,
            actor_role=actor_role,
            delegation_id=d.delegation_id if d else None,
            delegation_version=d.version if d else None,
            trigger=trigger_name,
            previous_state=prev,
            new_state=model.state,
            evidence_payload={"trigger": trigger, "resume_target": resume_target},
            reason=reason,
            allowed=False,
        )
        return TransitionResult(False, prev, model.state, reason)

    if trigger in {"drift_signal", "vendor_change_notice", "material_change"}:
        model.evidence_valid = False
        model.evidence_refreshed = False
        model.open_watch_reason = f"Triggered by {trigger}."
        if prev == "APPROVED":
            target = "WATCH"
        else:
            target = prev if STRICTNESS_RANK[prev] >= STRICTNESS_RANK["WATCH"] else "WATCH"
        model.state = target
        reason = f"{trigger} applied; evidence invalidated and state set to {target}."
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_name=resolved_actor,
            actor_role=actor_role,
            delegation_id=d.delegation_id if d else None,
            delegation_version=d.version if d else None,
            trigger=trigger,
            previous_state=prev,
            new_state=target,
            evidence_payload={"trigger": trigger, "evidence_valid": False},
            reason=reason,
            allowed=True,
        )
        return TransitionResult(True, prev, target, reason)

    if trigger == "out_of_scope_use":
        model.evidence_valid = False
        model.open_watch_reason = "Out-of-scope production use detected despite green metrics."
        target = "RESTRICTED" if STRICTNESS_RANK[prev] < STRICTNESS_RANK["RESTRICTED"] else prev
        model.state = target
        reason = "Out-of-scope use detected; moved to RESTRICTED regardless of metrics."
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_name=resolved_actor,
            actor_role=actor_role,
            delegation_id=d.delegation_id if d else None,
            delegation_version=d.version if d else None,
            trigger="out_of_scope_use",
            previous_state=prev,
            new_state=target,
            evidence_payload={"scope_violation": True, "metrics": "green"},
            reason=reason,
            allowed=True,
        )
        return TransitionResult(True, prev, target, reason)

    if trigger == "incident":
        model.evidence_valid = False
        model.open_watch_reason = "Incident triggered suspension."
        model.state = "SUSPENDED"
        reason = "Incident moved model to SUSPENDED."
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_name=resolved_actor,
            actor_role=actor_role,
            delegation_id=d.delegation_id if d else None,
            delegation_version=d.version if d else None,
            trigger="incident",
            previous_state=prev,
            new_state="SUSPENDED",
            evidence_payload={"trigger": "incident"},
            reason=reason,
            allowed=True,
        )
        return TransitionResult(True, prev, "SUSPENDED", reason)

    if trigger == "pause_authority":
        if actor_role != model.pause_authority:
            return refuse(
                f"Only named pause authority '{model.pause_authority}' can suspend; "
                f"'{actor_role}' refused."
            )
        if prev not in {"APPROVED", "RESTRICTED", "WATCH"}:
            return refuse(f"Cannot suspend model from state {prev}.")
        model.state = "SUSPENDED"
        model.open_watch_reason = f"Suspended by pause authority {resolved_actor}."
        reason = f"Suspended in one action by pause authority '{model.pause_authority}'."
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_name=resolved_actor,
            actor_role=actor_role,
            delegation_id=d.delegation_id if d else None,
            delegation_version=d.version if d else None,
            trigger="pause_authority",
            previous_state=prev,
            new_state="SUSPENDED",
            evidence_payload={"pause_authority": model.pause_authority},
            reason=reason,
            allowed=True,
        )
        return TransitionResult(True, prev, "SUSPENDED", reason)

    if trigger == "urgency_override":
        return refuse(
            "Urgency trigger cannot override SUSPENDED or governance holds.",
            trigger_name="urgency_override_refused",
        )

    if trigger == "revalidate_watch":
        if not _can_resume(model, actor_role):
            auth_label = _resume_authority_label(model)
            return refuse(f"WATCH revalidation requires {auth_label}; '{actor_role}' refused.")
        if prev != "WATCH":
            return refuse(f"Revalidation only applies to WATCH models (current: {prev}).")
        if not evidence_ref.strip():
            return refuse("WATCH revalidation requires an evidence reference.")
        d_ok, d_msg = d.validate(as_of) if d else (False, "No delegation.")
        if not d_ok:
            return refuse(f"WATCH revalidation refused: {d_msg}")
        model.state = "APPROVED"
        model.evidence_valid = True
        model.evidence_refreshed = True
        model.evidence_ref = evidence_ref.strip()
        model.open_watch_reason = ""
        reason = f"WATCH revalidated to APPROVED with evidence '{evidence_ref.strip()}'."
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_name=resolved_actor,
            actor_role=actor_role,
            delegation_id=d.delegation_id if d else None,
            delegation_version=d.version if d else None,
            trigger="revalidate_watch",
            previous_state=prev,
            new_state="APPROVED",
            evidence_payload={"evidence_ref": model.evidence_ref},
            reason=reason,
            allowed=True,
        )
        return TransitionResult(True, prev, "APPROVED", reason)

    if trigger == "resume_sign_off":
        if not _can_resume(model, actor_role):
            auth_label = _resume_authority_label(model)
            return refuse(f"Resume requires {auth_label}; '{actor_role}' refused.")
        d_ok, d_msg = d.validate(as_of) if d else (False, "No delegation.")
        if not d_ok:
            return refuse(f"Resume refused: {d_msg}")

        if prev == "SUSPENDED":
            if resume_target == "APPROVED":
                return refuse(
                    "Direct SUSPENDED -> APPROVED is forbidden; must resume to RESTRICTED first."
                )
            model.state = "RESTRICTED"
            model.open_watch_reason = "Resumed to RESTRICTED; awaiting re-verified gates."
            reason = "Resumed from SUSPENDED to RESTRICTED."
            ledger.append(
                timestamp=as_of.isoformat(),
                model_id=model.model_id,
                model_name=model.name,
                actor_name=resolved_actor,
                actor_role=actor_role,
                delegation_id=d.delegation_id if d else None,
                delegation_version=d.version if d else None,
                trigger="resume_sign_off",
                previous_state=prev,
                new_state="RESTRICTED",
                evidence_payload={"resume_target": "RESTRICTED"},
                reason=reason,
                allowed=True,
            )
            return TransitionResult(True, prev, "RESTRICTED", reason)

        if prev == "RESTRICTED":
            gates_ok = all(c.met and bool(c.evidence_ref.strip()) for c in model.resumption_conditions)
            if not gates_ok or not model.evidence_refreshed:
                return refuse(
                    "RESTRICTED -> APPROVED refused; all resumption gates with evidence refs and "
                    "refreshed evidence are required."
                )
            model.state = "APPROVED"
            model.evidence_valid = True
            model.open_watch_reason = ""
            reason = "Promoted from RESTRICTED to APPROVED after gates verified."
            ledger.append(
                timestamp=as_of.isoformat(),
                model_id=model.model_id,
                model_name=model.name,
                actor_name=resolved_actor,
                actor_role=actor_role,
                delegation_id=d.delegation_id if d else None,
                delegation_version=d.version if d else None,
                trigger="resume_sign_off",
                previous_state=prev,
                new_state="APPROVED",
                evidence_payload={"evidence_ref": model.evidence_ref},
                reason=reason,
                allowed=True,
            )
            return TransitionResult(True, prev, "APPROVED", reason)

        return refuse(f"Cannot resume from state {prev}.")

    return refuse(f"Unknown trigger '{trigger}'.")