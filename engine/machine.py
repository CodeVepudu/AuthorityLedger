from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import re
from typing import Any

from engine.fixtures import STATES, Delegation, ModelRecord, STRICTNESS_RANK
from engine.ledger import HashChainLedger

__all__ = [
    "STATES", "ROLE_RANKS", "PAUSE_AUTHORITIES", "DEFAULT_ACTOR_NAMES",
    "TransitionResult", "validate_evidence_ref", "validate_evidence_package",
    "enforce_expiry", "expire_delegation", "save_resumption_gates",
    "approve_proposal", "supersede_delegation", "apply_event",
]

ROLE_RANKS = {
    "Model Risk Committee": 5,
    "Business Owner": 4,
    "Payments Risk Lead": 3,
    "Vendor Risk Lead": 3,
    "Model Risk Owner": 2,
    "ML Engineer": 1,
}
PAUSE_AUTHORITIES = (
    "Business Owner", "Payments Risk Lead", "Vendor Risk Lead", "Model Risk Owner",
)
DEFAULT_ACTOR_NAMES = {
    "Model Risk Committee": "Committee Chair",
    "Business Owner": "Business Owner",
    "Payments Risk Lead": "Elena Vance",
    "Vendor Risk Lead": "Priya Nair",
    "Model Risk Owner": "Marcus Chen",
    "ML Engineer": "Samir Patel",
}
EVIDENCE_REF_RE = re.compile(r"^EV-[A-Z0-9]+(?:-[A-Z0-9]+)*-\d{3,}$")


@dataclass
class TransitionResult:
    allowed: bool
    previous_state: str
    new_state: str
    reason: str
    missing_fields: list[str] | None = None


def validate_evidence_ref(evidence_ref: str) -> tuple[bool, str]:
    ref = (evidence_ref or "").strip()
    if len(ref) < 10 or not EVIDENCE_REF_RE.fullmatch(ref):
        return False, "Evidence ref must look like EV-2026-001."
    return True, "Evidence ref format valid."


def validate_evidence_package(
    model: ModelRecord,
    as_of: date,
    evidence_ref: str,
    evidence_date: date | None,
    evidence_owner: str,
    evidence_expiry: date | None,
) -> list[str]:
    missing: list[str] = []
    ref = (evidence_ref or "").strip()
    ok, _ = validate_evidence_ref(ref)
    if not ok:
        missing.append("evidence_ref format EV-2026-001")
    # Preserving the current valid package on an unrelated gate save is not
    # reuse. Any other previously used or invalidated ref is not fresh.
    current_valid_package = (
        ref == model.evidence_ref
        and evidence_date == model.evidence_date
        and model.evidence_valid
        and ref not in model.invalidated_evidence_refs
    )
    if ref in model.invalidated_evidence_refs:
        missing.append("fresh evidence ref not previously invalidated")
    elif ref in model.used_evidence_refs and not current_valid_package:
        missing.append("fresh evidence ref not previously used")
    if evidence_date is None or evidence_date > as_of:
        missing.append("evidence_date on or before simulated date")
    if (
        model.evidence_invalidated_at is not None
        and evidence_date is not None
        and evidence_date < model.evidence_invalidated_at
    ):
        missing.append(
            "evidence_date on or after latest invalidation "
            + model.evidence_invalidated_at.isoformat()
        )
    if not (evidence_owner or "").strip():
        missing.append("evidence_owner")
    if evidence_expiry is None or evidence_expiry <= as_of:
        missing.append("evidence_expiry in future")
    return missing


def _timestamp(as_of: date) -> str:
    return f"{as_of.isoformat()}T00:00:00+00:00"


def _actor(actor_role: str, actor_name: str | None) -> str:
    return (actor_name or DEFAULT_ACTOR_NAMES.get(actor_role, actor_role)).strip()


def _authority_basis(model: ModelRecord, actor_role: str, trigger: str) -> str:
    if trigger == "pause_authority":
        basis = f"Simulated {actor_role}; named pause authority is {model.pause_authority}; business owner is {model.business_owner_name or 'not named'}."
    elif trigger in {"resume_sign_off", "revalidate_watch", "save_gates", "approve_proposal"}:
        basis = f"Simulated {actor_role}; resume authority is {model.resume_authority}."
    elif trigger in {"expire_delegation", "supersede_delegation"}:
        basis = f"Simulated {actor_role}; delegation administration in demo."
    else:
        basis = f"Simulated {actor_role}; sample signal or demo action."
    return basis + " No login. Identity is not verified."


def _log(
    model: ModelRecord,
    ledger: HashChainLedger,
    as_of: date,
    *,
    actor_role: str,
    actor_name: str,
    trigger: str,
    previous_state: str,
    new_state: str,
    reason: str,
    allowed: bool,
    user_reason: str = "",
    payload: dict[str, Any] | None = None,
    evidence_ref: str | None = None,
    evidence_date: date | None = None,
    evidence_owner: str | None = None,
    evidence_expiry: date | None = None,
    version_change: dict[str, Any] | None = None,
    training_warning: str = "",
) -> None:
    d = model.delegation
    ledger.append(
        timestamp=_timestamp(as_of), model_id=model.model_id, model_name=model.name,
        actor_name=actor_name, actor_role=actor_role,
        delegation_id=d.delegation_id if d else None,
        delegation_version=d.version if d else None,
        trigger=trigger, previous_state=previous_state, new_state=new_state,
        evidence_payload=payload or {"trigger": trigger},
        reason=reason, allowed=allowed,
        authority_basis=_authority_basis(model, actor_role, trigger),
        user_reason=user_reason.strip(),
        evidence_ref=model.evidence_ref if evidence_ref is None else evidence_ref.strip(),
        evidence_date=(evidence_date or model.evidence_date).isoformat() if (evidence_date or model.evidence_date) else None,
        evidence_owner=model.evidence_owner if evidence_owner is None else evidence_owner.strip(),
        evidence_expiry=(evidence_expiry or model.evidence_expiry).isoformat() if (evidence_expiry or model.evidence_expiry) else None,
        versions=dict(model.versions), version_change=version_change or dict(model.last_change),
        executive_escalation={
            "impact": model.executive_impact,
            "executive": model.executive_name,
            "direction": model.executive_direction,
        },
        training_warning=training_warning,
    )


def _quarantine(model: ModelRecord, ledger: HashChainLedger) -> TransitionResult | None:
    verification = ledger.verify_chain()
    if ledger.quarantined or not verification["intact"]:
        return TransitionResult(False, model.state, model.state,
                                ledger.quarantine_reason or "Hash chain integrity failed; transitions locked.")
    return None


def _reason_missing(user_reason: str) -> bool:
    return len((user_reason or "").strip()) < 10


def _refuse(model, ledger, as_of, actor_role, actor_name, trigger, prev, reason, user_reason="", missing=None):
    _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor_name, trigger=trigger,
         previous_state=prev, new_state=model.state, reason=reason, allowed=False,
         user_reason=user_reason, payload={"trigger": trigger, "missing": missing or []})
    return TransitionResult(False, prev, model.state, reason, missing)


def _can_resume(model: ModelRecord, actor_role: str) -> bool:
    return actor_role in {model.resume_authority, "Model Risk Committee"}


def _open_gates(model: ModelRecord) -> list[str]:
    return [c.label for c in model.resumption_conditions
            if not c.met or not validate_evidence_ref(c.evidence_ref)[0]
            or c.evidence_ref.strip() in model.invalidated_evidence_refs]


def _remember_evidence_ref(model: ModelRecord, evidence_ref: str) -> None:
    ref = (evidence_ref or "").strip()
    if ref and ref not in model.used_evidence_refs:
        model.used_evidence_refs.append(ref)


def _invalidate_evidence_and_gates(model: ModelRecord, as_of: date) -> None:
    refs = [model.evidence_ref] + [c.evidence_ref for c in model.resumption_conditions]
    for ref in refs:
        if ref and ref not in model.invalidated_evidence_refs:
            model.invalidated_evidence_refs.append(ref)
        _remember_evidence_ref(model, ref)
    if model.evidence_invalidated_at is None or as_of > model.evidence_invalidated_at:
        model.evidence_invalidated_at = as_of
    model.evidence_valid = False
    model.evidence_refreshed = False
    for cond in model.resumption_conditions:
        cond.met = False
        cond.started_on = None


def _bump_version(value: str) -> str:
    match = re.fullmatch(r"v(\d+)\.(\d+)", value or "")
    if match:
        return f"v{match.group(1)}.{int(match.group(2)) + 1}"
    match = re.fullmatch(r"v(\d{4})\.(\d{1,2})", value or "")
    if match:
        year, month = int(match.group(1)), int(match.group(2)) + 1
        if month > 12:
            year, month = year + 1, 1
        return f"v{year}.{month:02d}"
    return f"{value}-changed" if value else "v1.1"


def _record_change(model: ModelRecord, trigger: str, as_of: date, actor_name: str) -> dict[str, Any]:
    key = {
        "vendor_change_notice": "vendor",
        "material_change": "model",
        "drift_signal": "data",
        "out_of_scope_use": "prompt_tool",
        "incident": "threshold",
    }.get(trigger, "model")
    old = model.versions.get(key, "v1.0")
    new = _bump_version(old)
    model.versions[key] = new
    model.last_change = {
        "trigger": trigger, "version_field": key, "old_version": old,
        "new_version": new, "date": as_of.isoformat(), "reported_by": actor_name,
        "approved_versions": dict(model.approved_versions),
        "current_versions": dict(model.versions),
    }
    return dict(model.last_change)


def _set_executive(model, impact, executive, direction) -> list[str]:
    if impact:
        model.executive_impact = impact
    if executive is not None:
        model.executive_name = executive.strip()
    if direction is not None:
        model.executive_direction = direction.strip()
    if model.executive_impact.strip().lower() in {"substantial", "high", "critical"}:
        missing = []
        if not model.executive_name:
            missing.append("executive_name for substantial impact")
        if len(model.executive_direction) < 10:
            missing.append("executive_direction for substantial impact")
        return missing
    return []


def _record_executive_submission(model, impact, executive, direction) -> None:
    """Record submitted executive fields even when the action is refused.

    Blank name or direction does not erase a previously recorded value.
    Impact is recorded as submitted so a refused substantial action still
    shows Substantial in the ledger, not Not assessed.
    """
    if impact:
        model.executive_impact = impact.strip()
    if executive is not None and executive.strip():
        model.executive_name = executive.strip()
    if direction is not None and direction.strip():
        model.executive_direction = direction.strip()


def enforce_expiry(model: ModelRecord, ledger: HashChainLedger, as_of: date) -> bool:
    if ledger.quarantined:
        return False
    if model.expiry_date is not None and as_of >= model.expiry_date and model.state != "EXPIRED":
        prev = model.state
        model.state = "EXPIRED"
        _invalidate_evidence_and_gates(model, as_of)
        _log(model, ledger, as_of, actor_role="System", actor_name="Clock Kernel",
             trigger="clock_expiry", previous_state=prev, new_state="EXPIRED",
             reason=f"Approval expired automatically on {model.expiry_date.isoformat()}.",
             allowed=True, payload={"expiry_date": model.expiry_date.isoformat(), "as_of": as_of.isoformat()})
        return True
    return False


def _delegation_terminal_refusal(model, ledger, as_of, actor_role, actor_name, trigger, user_reason):
    d = model.delegation
    if d and d.status in {"SUPERSEDED", "EXPIRED"}:
        return _refuse(model, ledger, as_of, actor_role, actor_name, trigger, model.state,
                       f"Delegation {d.delegation_id} v{d.version} is {d.status}; terminal delegation cannot transition.",
                       user_reason)
    return None


def expire_delegation(model, ledger, as_of, actor_role, actor_name=None, user_reason=""):
    q = _quarantine(model, ledger)
    if q:
        return q
    actor = _actor(actor_role, actor_name)
    if _reason_missing(user_reason):
        return _refuse(model, ledger, as_of, actor_role, actor, "expire_delegation", model.state,
                       "Reason of at least 10 characters is required.", user_reason, ["user_reason"])
    if not model.delegation:
        return _refuse(model, ledger, as_of, actor_role, actor, "expire_delegation", model.state,
                       "No delegation to expire.", user_reason)
    terminal = _delegation_terminal_refusal(model, ledger, as_of, actor_role, actor, "expire_delegation", user_reason)
    if terminal:
        return terminal
    prev = model.state
    d = model.delegation
    d.expiry_date = as_of - timedelta(days=1)
    d.status = "EXPIRED"
    _invalidate_evidence_and_gates(model, as_of)
    if model.state == "APPROVED":
        model.state = "WATCH"
        model.open_watch_reason = f"Delegation {d.delegation_id} v{d.version} expired; evidence and gates invalidated."
    reason = f"Delegation {d.delegation_id} v{d.version} marked EXPIRED. Evidence and gates invalidated."
    _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor, trigger="expire_delegation",
         previous_state=prev, new_state=model.state, reason=reason, allowed=True, user_reason=user_reason,
         payload={"delegation_id": d.delegation_id, "version": d.version})
    return TransitionResult(True, prev, model.state, reason)


def save_resumption_gates(
    model, ledger, as_of, actor_role, actor_name=None, gate_updates=None,
    evidence_refreshed=False, user_reason="", evidence_ref="", evidence_date=None,
    evidence_owner="", evidence_expiry=None,
):
    q = _quarantine(model, ledger)
    if q:
        return q
    actor = _actor(actor_role, actor_name)
    prev = model.state
    if _reason_missing(user_reason):
        return _refuse(model, ledger, as_of, actor_role, actor, "save_gates", prev,
                       "Reason of at least 10 characters is required.", user_reason, ["user_reason"])
    if not _can_resume(model, actor_role):
        return _refuse(model, ledger, as_of, actor_role, actor, "save_gates", prev,
                       f"Role '{actor_role}' cannot save resumption gates; requires {model.resume_authority}.",
                       user_reason)

    updates = list(gate_updates or [])
    merged_ref = evidence_ref.strip() or model.evidence_ref
    merged_date = evidence_date or model.evidence_date
    merged_owner = evidence_owner.strip() or model.evidence_owner
    merged_expiry = evidence_expiry or model.evidence_expiry

    # Validate the evidence package before any gate mutation, including a
    # time gate start. Old evidence dated before the latest invalidation
    # must not start or satisfy a gate after a change.
    if evidence_refreshed:
        missing = validate_evidence_package(model, as_of, merged_ref, merged_date, merged_owner, merged_expiry)
        if missing:
            return _refuse(model, ledger, as_of, actor_role, actor, "save_gates", prev,
                           "Evidence cannot be marked refreshed; missing or invalid: " + ", ".join(missing) + ".",
                           user_reason, missing)
    else:
        explicit_missing: list[str] = []
        if evidence_ref.strip():
            explicit_missing.extend(validate_evidence_package(
                model, as_of, evidence_ref, evidence_date, evidence_owner, evidence_expiry))
        elif (
            model.evidence_invalidated_at is not None
            and evidence_date is not None
            and evidence_date < model.evidence_invalidated_at
        ):
            explicit_missing.append(
                "evidence_date on or after latest invalidation "
                + model.evidence_invalidated_at.isoformat()
            )
        if explicit_missing:
            return _refuse(model, ledger, as_of, actor_role, actor, "save_gates", prev,
                           "Gate save refused; missing or invalid: " + ", ".join(explicit_missing) + ".",
                           user_reason, explicit_missing)

    # Validate every gate before mutating gate state. Time gate start is
    # the only intentional mutation on a refused save, and it leaves the
    # gate OPEN. A gate may keep its own current ref only while it is
    # already met, or while its own time window is running. Once a gate
    # has been opened again, its old ref is used evidence and cannot be
    # resubmitted to close it. No other used or invalidated ref is fresh.
    seen_gate_refs: set[str] = set()
    for cond, (wants_met, ev_ref) in zip(model.resumption_conditions, updates):
        ref = ev_ref.strip()
        if wants_met:
            ok, msg = validate_evidence_ref(ref)
            keeping_current = ref == cond.evidence_ref and (cond.met or cond.started_on is not None)
            reused = ref in model.used_evidence_refs and not keeping_current
            duplicate_package = evidence_refreshed and ref == merged_ref
            if (
                not ok
                or ref in model.invalidated_evidence_refs
                or reused
                or ref in seen_gate_refs
                or duplicate_package
            ):
                if not ok:
                    detail = msg
                elif duplicate_package:
                    detail = "Gate evidence ref duplicates the fresh evidence package ref."
                elif ref in seen_gate_refs:
                    detail = "Gate evidence ref duplicates another gate in this save."
                else:
                    detail = "Evidence ref was previously used or invalidated."
                return _refuse(model, ledger, as_of, actor_role, actor, "save_gates", prev,
                               f"Gate '{cond.label}' needs fresh valid evidence. {detail}", user_reason,
                               ["gate_evidence_ref"])
            seen_gate_refs.add(ref)
    for cond, (wants_met, ev_ref) in zip(model.resumption_conditions, updates):
        ref = ev_ref.strip()
        if wants_met and cond.time_gate_days > 0:
            if cond.started_on is None:
                cond.started_on = as_of
                cond.evidence_ref = ref
                cond.met = False
                _remember_evidence_ref(model, ref)
                return _refuse(model, ledger, as_of, actor_role, actor, "save_gates", prev,
                               f"Time gate '{cond.label}' started on {as_of.isoformat()}; requires {cond.time_gate_days} simulated days.",
                               user_reason)
            elapsed = (as_of - cond.started_on).days
            if elapsed < cond.time_gate_days:
                return _refuse(model, ledger, as_of, actor_role, actor, "save_gates", prev,
                               f"Time gate '{cond.label}' has {elapsed}/{cond.time_gate_days} simulated days elapsed.",
                               user_reason)

    for cond, (wants_met, ev_ref) in zip(model.resumption_conditions, updates):
        cond.met = bool(wants_met)
        cond.evidence_ref = ev_ref.strip()
        # Any valid gate ref submitted on an allowed save is used evidence,
        # even if the gate was left open. It cannot be resubmitted later
        # to close a gate.
        if validate_evidence_ref(cond.evidence_ref)[0]:
            _remember_evidence_ref(model, cond.evidence_ref)
        if not wants_met and cond.time_gate_days > 0:
            cond.started_on = None
    if evidence_refreshed:
        model.evidence_ref = merged_ref
        model.evidence_date = merged_date
        model.evidence_owner = merged_owner
        model.evidence_expiry = merged_expiry
        model.evidence_valid = True
        model.evidence_refreshed = True
        _remember_evidence_ref(model, merged_ref)
    # Unchecked means no new refresh claim in this save. Preserve existing
    # evidence validity so an unrelated gate change is not blocked or
    # silently downgraded. Change events still invalidate evidence.
    if model.state == "APPROVED" and (_open_gates(model) or not model.evidence_valid):
        model.state = "WATCH"
        model.open_watch_reason = "Gate opened or evidence withdrawn; full approval no longer stands."
    reason = f"Resumption gates saved by {actor} ({actor_role}). Open gates: {', '.join(_open_gates(model)) or 'none'}."
    _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor, trigger="save_gates",
         previous_state=prev, new_state=model.state, reason=reason, allowed=True, user_reason=user_reason,
         payload={"open_gates": _open_gates(model), "evidence_refreshed": evidence_refreshed})
    return TransitionResult(True, prev, model.state, reason)


def approve_proposal(
    model, ledger, as_of, actor_role, expiry_date, pause_authority, evidence_complete,
    evidence_ref="", actor_name=None, delegation=None, required_scope=None, user_reason="",
    evidence_date=None, evidence_owner="", evidence_expiry=None,
    executive_impact="", executive_name=None, executive_direction=None,
):
    q = _quarantine(model, ledger)
    if q:
        return q
    actor = _actor(actor_role, actor_name)
    prev = model.state
    _record_executive_submission(model, executive_impact, executive_name, executive_direction)
    active = delegation or model.delegation
    missing: list[str] = []
    if prev != "PROPOSED":
        missing.append("model state PROPOSED")
    if actor_role != "Model Risk Committee":
        missing.append("actor role Model Risk Committee")
    if _reason_missing(user_reason):
        missing.append("user_reason at least 10 characters")
    if expiry_date is None or expiry_date <= as_of:
        missing.append("expiry_date in future")
    if pause_authority not in PAUSE_AUTHORITIES:
        missing.append("pause_authority from allowed list " + ", ".join(PAUSE_AUTHORITIES))
    if not evidence_complete:
        missing.append("evidence_package_complete")
    missing.extend(validate_evidence_package(model, as_of, evidence_ref, evidence_date, evidence_owner, evidence_expiry))
    open_gates = _open_gates(model)
    if open_gates:
        missing.append("all resumption gates met; open: " + ", ".join(open_gates))
    d_ok, d_msg = active.validate(as_of, required_scope) if active else (False, "No delegation attached.")
    if not d_ok:
        missing.append(f"delegation ({d_msg})")
    # Check executive fields without mutating on refusal.
    impact = executive_impact or model.executive_impact
    exec_name = model.executive_name if executive_name is None else executive_name.strip()
    exec_dir = model.executive_direction if executive_direction is None else executive_direction.strip()
    if impact.strip().lower() in {"substantial", "high", "critical"}:
        if not exec_name:
            missing.append("executive_name for substantial impact")
        if len(exec_dir) < 10:
            missing.append("executive_direction for substantial impact")
    if missing:
        return _refuse(model, ledger, as_of, actor_role, actor, "approve_proposal", prev,
                       "Approval refused; missing or invalid: " + ", ".join(missing) + ".",
                       user_reason, missing)
    model.state = "APPROVED"
    model.expiry_date = expiry_date
    model.pause_authority = pause_authority
    model.delegation = active
    model.evidence_valid = True
    model.evidence_refreshed = True
    model.evidence_ref = evidence_ref.strip()
    model.evidence_date = evidence_date
    model.evidence_owner = evidence_owner.strip()
    model.evidence_expiry = evidence_expiry
    _remember_evidence_ref(model, model.evidence_ref)
    model.approved_versions = dict(model.versions)
    model.open_watch_reason = ""
    model.executive_impact, model.executive_name, model.executive_direction = impact, exec_name, exec_dir
    warning = model.training_warning(as_of)
    reason = f"Approved by {actor} under delegation {active.delegation_id} v{active.version}."
    if warning:
        reason += " Warning: " + warning
    _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor, trigger="approve_proposal",
         previous_state=prev, new_state="APPROVED", reason=reason, allowed=True, user_reason=user_reason,
         payload={"expiry_date": expiry_date.isoformat(), "approved_versions": model.approved_versions},
         training_warning=warning)
    return TransitionResult(True, prev, "APPROVED", reason)


def supersede_delegation(model, ledger, as_of, actor_role, actor_name=None, new_version=None, user_reason=""):
    q = _quarantine(model, ledger)
    if q:
        return q
    actor = _actor(actor_role, actor_name)
    if _reason_missing(user_reason):
        return _refuse(model, ledger, as_of, actor_role, actor, "supersede_delegation", model.state,
                       "Reason of at least 10 characters is required.", user_reason, ["user_reason"])
    if not model.delegation:
        return _refuse(model, ledger, as_of, actor_role, actor, "supersede_delegation", model.state,
                       "No delegation to supersede.", user_reason)
    terminal = _delegation_terminal_refusal(model, ledger, as_of, actor_role, actor, "supersede_delegation", user_reason)
    if terminal:
        return terminal
    prev = model.state
    d = model.delegation
    old_id, old_ver = d.delegation_id, d.version
    d.status = "SUPERSEDED"
    if new_version is not None:
        d.version = new_version
    _invalidate_evidence_and_gates(model, as_of)
    if prev == "APPROVED":
        model.state = "WATCH"
        model.open_watch_reason = f"Delegation {old_id} v{old_ver} superseded; evidence and gates invalidated."
    reason = f"Delegation {old_id} v{old_ver} superseded. Evidence and gates invalidated."
    _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor, trigger="supersede_delegation",
         previous_state=prev, new_state=model.state, reason=reason, allowed=True, user_reason=user_reason,
         payload={"superseded_delegation": f"{old_id} v{old_ver}"})
    return TransitionResult(True, prev, model.state, reason)


def apply_event(
    model, ledger, as_of, trigger, actor_role, resume_target="RESTRICTED", actor_name=None,
    evidence_ref="", user_reason="", evidence_date=None, evidence_owner="", evidence_expiry=None,
    executive_impact="", executive_name=None, executive_direction=None, note="",
):
    # note kept for old API compatibility; it can serve as the user reason.
    user_reason = user_reason or note
    q = _quarantine(model, ledger)
    if q:
        return q
    enforce_expiry(model, ledger, as_of)
    actor = _actor(actor_role, actor_name)
    prev = model.state

    _record_executive_submission(model, executive_impact, executive_name, executive_direction)

    def refuse(reason, trigger_name=None, missing=None):
        return _refuse(model, ledger, as_of, actor_role, actor, trigger_name or trigger,
                       prev, reason, user_reason, missing)

    if _reason_missing(user_reason):
        return refuse("Reason of at least 10 characters is required.", missing=["user_reason"])

    if trigger in {"drift_signal", "vendor_change_notice", "material_change", "out_of_scope_use", "incident"}:
        if prev in {"EXPIRED", "RETIRED"}:
            return refuse(f"Cannot apply {trigger} to {prev} model.")
        change = _record_change(model, trigger, as_of, actor)
        _invalidate_evidence_and_gates(model, as_of)
        if trigger == "incident":
            target = "SUSPENDED"
            model.open_watch_reason = "Incident triggered suspension. Evidence and gates invalidated."
            reason = "Incident moved model to SUSPENDED. Evidence and gates invalidated."
        elif trigger == "out_of_scope_use":
            target = "RESTRICTED" if STRICTNESS_RANK[prev] < STRICTNESS_RANK["RESTRICTED"] else prev
            model.open_watch_reason = "Out of scope use detected. Evidence and gates invalidated."
            reason = f"Out of scope use detected. State is {target}. Evidence and gates invalidated."
        else:
            target = "WATCH" if STRICTNESS_RANK[prev] < STRICTNESS_RANK["WATCH"] else prev
            if prev == "PROPOSED":
                target = "PROPOSED"
            model.open_watch_reason = f"{trigger} reported. Evidence and gates invalidated."
            reason = f"{trigger} applied. State is {target}. Evidence and gates invalidated."
        model.state = target
        reason += f" {change['version_field']} version {change['old_version']} to {change['new_version']}."
        _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor, trigger=trigger,
             previous_state=prev, new_state=target, reason=reason, allowed=True,
             user_reason=user_reason, payload={"trigger": trigger, "version_change": change},
             version_change=change)
        return TransitionResult(True, prev, target, reason)

    if trigger == "pause_authority":
        if actor_role not in {model.pause_authority, "Business Owner"}:
            return refuse(f"Only named pause authority '{model.pause_authority}' or Business Owner can suspend; '{actor_role}' refused.")
        if prev not in {"APPROVED", "RESTRICTED", "WATCH"}:
            return refuse(f"Cannot suspend model from state {prev}.")
        impact = executive_impact or model.executive_impact
        exec_name = model.executive_name if executive_name is None else executive_name.strip()
        exec_dir = model.executive_direction if executive_direction is None else executive_direction.strip()
        if impact.strip().lower() in {"substantial", "high", "critical"} and (not exec_name or len(exec_dir) < 10):
            return refuse("Substantial impact suspend requires executive name and direction recorded.",
                          missing=["executive_escalation"])
        model.executive_impact, model.executive_name, model.executive_direction = impact, exec_name, exec_dir
        model.state = "SUSPENDED"
        model.open_watch_reason = f"Suspended by {actor} ({actor_role})."
        reason = f"Suspended by {actor_role}. Business owner: {model.business_owner_name or 'not named'}."
        if impact.strip().lower() in {"substantial", "high", "critical"}:
            reason += f" Executive escalation recorded for {exec_name}."
        _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor, trigger=trigger,
             previous_state=prev, new_state="SUSPENDED", reason=reason, allowed=True,
             user_reason=user_reason, payload={"pause_authority": model.pause_authority})
        return TransitionResult(True, prev, "SUSPENDED", reason)

    if trigger == "urgency_override":
        return refuse("Urgency does not bypass authority, evidence, or gates.",
                      trigger_name="urgency_override_refused")

    if trigger == "revalidate_watch":
        if not _can_resume(model, actor_role):
            return refuse(f"WATCH revalidation requires {model.resume_authority}; '{actor_role}' refused.")
        if prev != "WATCH":
            return refuse(f"Revalidation only applies to WATCH models (current: {prev}).")
        missing = validate_evidence_package(model, as_of, evidence_ref, evidence_date, evidence_owner, evidence_expiry)
        open_gates = _open_gates(model)
        if open_gates:
            missing.append("all gates met; open: " + ", ".join(open_gates))
        d = model.delegation
        d_ok, d_msg = d.validate(as_of) if d else (False, "No delegation.")
        if not d_ok:
            missing.append(f"delegation ({d_msg})")
        if missing:
            return refuse("WATCH revalidation refused; missing or invalid: " + ", ".join(missing) + ".",
                          missing=missing)
        model.state = "APPROVED"
        model.evidence_valid = True
        model.evidence_refreshed = True
        model.evidence_ref = evidence_ref.strip()
        model.evidence_date = evidence_date
        model.evidence_owner = evidence_owner.strip()
        model.evidence_expiry = evidence_expiry
        _remember_evidence_ref(model, model.evidence_ref)
        model.approved_versions = dict(model.versions)
        model.open_watch_reason = ""
        warning = model.training_warning(as_of)
        reason = f"WATCH revalidated to APPROVED with fresh evidence '{model.evidence_ref}'."
        if warning:
            reason += " Warning: " + warning
        _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor, trigger=trigger,
             previous_state=prev, new_state="APPROVED", reason=reason, allowed=True,
             user_reason=user_reason, payload={"approved_versions": model.approved_versions},
             training_warning=warning)
        return TransitionResult(True, prev, "APPROVED", reason)

    if trigger == "resume_sign_off":
        if not _can_resume(model, actor_role):
            return refuse(f"Resume requires {model.resume_authority}; '{actor_role}' refused.")
        d = model.delegation
        d_ok, d_msg = d.validate(as_of) if d else (False, "No delegation.")
        if not d_ok:
            return refuse(f"Resume refused: {d_msg}")
        if prev == "SUSPENDED":
            if resume_target == "APPROVED":
                open_gates = _open_gates(model)
                detail = f" Open gates: {', '.join(open_gates)}." if open_gates else ""
                return refuse("Direct SUSPENDED to APPROVED is forbidden; resume to RESTRICTED first, then revalidate." + detail)
            if resume_target != "RESTRICTED":
                return refuse(f"Unknown resume target '{resume_target}'.")
            model.state = "RESTRICTED"
            open_gates = _open_gates(model)
            partial = bool(open_gates or not model.evidence_valid)
            model.open_watch_reason = (
                "Partial resume to RESTRICTED. Open gates: " + (", ".join(open_gates) or "none")
                + ("; evidence invalid." if not model.evidence_valid else ".")
            ) if partial else "Resumed to RESTRICTED."
            reason = model.open_watch_reason
            _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor, trigger=trigger,
                 previous_state=prev, new_state="RESTRICTED", reason=reason, allowed=True,
                 user_reason=user_reason,
                 payload={"resume_target": "RESTRICTED", "partial_resume": partial, "open_gates": open_gates})
            return TransitionResult(True, prev, "RESTRICTED", reason)
        if prev == "RESTRICTED":
            if resume_target != "APPROVED":
                return refuse("RESTRICTED model can only resume to APPROVED after gates and evidence pass.")
            missing = []
            open_gates = _open_gates(model)
            if open_gates:
                missing.append("all gates met; open: " + ", ".join(open_gates))
            if not model.evidence_valid or not model.evidence_refreshed:
                missing.append("fresh valid evidence")
            missing.extend(validate_evidence_package(
                model, as_of, model.evidence_ref, model.evidence_date,
                model.evidence_owner, model.evidence_expiry))
            if missing:
                return refuse("RESTRICTED to APPROVED refused; missing or invalid: " + ", ".join(missing) + ".",
                              missing=missing)
            model.state = "APPROVED"
            model.approved_versions = dict(model.versions)
            model.open_watch_reason = ""
            warning = model.training_warning(as_of)
            reason = "Promoted from RESTRICTED to APPROVED after gates and fresh evidence verified."
            if warning:
                reason += " Warning: " + warning
            _log(model, ledger, as_of, actor_role=actor_role, actor_name=actor, trigger=trigger,
                 previous_state=prev, new_state="APPROVED", reason=reason, allowed=True,
                 user_reason=user_reason, payload={"approved_versions": model.approved_versions},
                 training_warning=warning)
            return TransitionResult(True, prev, "APPROVED", reason)
        return refuse(f"Cannot resume from state {prev}.")

    return refuse(f"Unknown trigger '{trigger}'.")
