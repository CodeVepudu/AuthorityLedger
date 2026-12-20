from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from engine.ledger import AuthorityLedger, compute_evidence_hash

STATES = (
    "PROPOSED",
    "APPROVED",
    "WATCH",
    "RESTRICTED",
    "SUSPENDED",
    "EXPIRED",
    "RETIRED",
)

LIVE_STATES = {"APPROVED", "WATCH", "RESTRICTED", "SUSPENDED"}

STATE_SEVERITY = {
    "PROPOSED": 0,
    "APPROVED": 1,
    "WATCH": 2,
    "RESTRICTED": 3,
    "SUSPENDED": 4,
    "EXPIRED": 5,
    "RETIRED": 6,
}

ROLE_RANKS = {
    "Payments Risk Lead": 2,
    "Model Risk Owner": 2,
    "Vendor Risk Lead": 2,
    "Head of Model Risk": 3,
    "Chief Risk Officer": 4,
    "Model Risk Committee": 5,
}


@dataclass
class ResumptionCondition:
    label: str
    met: bool = False


@dataclass
class ModelRecord:
    model_id: str
    name: str
    owner_role: str
    pause_authority: str
    state: str
    expiry_date: date | None
    evidence_items: list[str]
    evidence_valid: bool = True
    evidence_refreshed: bool = False
    open_watch_reason: str = "None"
    restriction_note: str = "None"
    resumption_conditions: list[ResumptionCondition] = field(default_factory=list)

    def unmet_conditions(self) -> list[str]:
        unmet = [c.label for c in self.resumption_conditions if not c.met]
        if not self.evidence_refreshed:
            unmet.append("Evidence refreshed")
        return unmet


@dataclass
class TransitionResult:
    allowed: bool
    previous_state: str
    new_state: str
    reason: str
    unmet_requirements: list[str] = field(default_factory=list)


def role_rank(role: str) -> int:
    return ROLE_RANKS.get(role, 0)


def has_same_or_higher_authority(actor_role: str, required_role: str) -> bool:
    actor_rank = role_rank(actor_role)
    required_rank = role_rank(required_role)
    if actor_rank == 0 or required_rank == 0:
        return False
    return actor_rank >= required_rank


def enforce_expiry(
    model: ModelRecord,
    ledger: AuthorityLedger,
    as_of: date,
) -> TransitionResult | None:
    """Rule 7: Passing the expiry date moves any live state to EXPIRED automatically."""
    if model.state not in LIVE_STATES or model.expiry_date is None:
        return None
    if as_of <= model.expiry_date:
        return None

    prev = model.state
    model.state = "EXPIRED"
    model.evidence_valid = False
    model.open_watch_reason = f"Expiry date passed on {model.expiry_date.isoformat()}"
    ledger.append(
        timestamp=as_of.isoformat(),
        model_id=model.model_id,
        model_name=model.name,
        actor_role="System Clock",
        trigger="expiry_passed",
        previous_state=prev,
        new_state="EXPIRED",
        evidence_hash=compute_evidence_hash(
            model.model_id,
            model.evidence_items,
            model.evidence_valid,
            model.evidence_refreshed,
        ),
        note="Automatic expiry transition; no human action required.",
    )
    return TransitionResult(
        allowed=True,
        previous_state=prev,
        new_state="EXPIRED",
        reason="Expiry date passed; state moved to EXPIRED automatically.",
    )


def approve_proposal(
    model: ModelRecord,
    ledger: AuthorityLedger,
    as_of: date,
    actor_role: str,
    expiry_date: date | None,
    pause_authority: str | None,
    evidence_complete: bool,
) -> TransitionResult:
    """Rule 1: No approval without expiry date, named pause authority, and evidence."""
    prev = model.state
    missing: list[str] = []
    if expiry_date is None:
        missing.append("Expiry date required")
    if not pause_authority or role_rank(pause_authority) == 0:
        missing.append("Named pause authority role required")
    if not evidence_complete:
        missing.append("Evidence package incomplete")

    if missing:
        return TransitionResult(
            allowed=False,
            previous_state=prev,
            new_state=prev,
            reason="Approval refused under Rule 1.",
            unmet_requirements=missing,
        )

    model.expiry_date = expiry_date
    model.pause_authority = pause_authority
    model.evidence_valid = True
    model.evidence_refreshed = True
    model.state = "APPROVED"
    model.open_watch_reason = "None"
    ledger.append(
        timestamp=as_of.isoformat(),
        model_id=model.model_id,
        model_name=model.name,
        actor_role=actor_role,
        trigger="approve_proposal",
        previous_state=prev,
        new_state="APPROVED",
        evidence_hash=compute_evidence_hash(
            model.model_id,
            model.evidence_items,
            model.evidence_valid,
            model.evidence_refreshed,
        ),
        note=f"Approved until {expiry_date.isoformat()}; pause authority: {pause_authority}.",
    )
    return TransitionResult(
        allowed=True,
        previous_state=prev,
        new_state="APPROVED",
        reason="Proposal approved with expiry date and named pause authority.",
    )


def apply_event(
    model: ModelRecord,
    ledger: AuthorityLedger,
    as_of: date,
    trigger: str,
    actor_role: str,
    note: str = "",
    resume_target: str = "RESTRICTED",
) -> TransitionResult:
    """Evaluate a governance event against hard rules and append to the ledger."""
    # Always evaluate automatic expiry first
    expiry_result = enforce_expiry(model, ledger, as_of)
    if expiry_result is not None and trigger != "expiry_passed":
        return expiry_result

    prev = model.state

    if trigger == "expiry_passed":
        if expiry_result is not None:
            return expiry_result
        return TransitionResult(
            allowed=False,
            previous_state=prev,
            new_state=prev,
            reason="Model has not passed its expiry date yet.",
        )

    if trigger == "drift_signal":
        if prev not in LIVE_STATES:
            return TransitionResult(
                allowed=False,
                previous_state=prev,
                new_state=prev,
                reason=f"Drift signal ignored for non-live state {prev}.",
            )
        new_state = "WATCH" if STATE_SEVERITY[prev] < STATE_SEVERITY["WATCH"] else prev
        model.state = new_state
        if new_state == "WATCH":
            model.open_watch_reason = note or "Drift signal crossed soft threshold"
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_role=actor_role,
            trigger=trigger,
            previous_state=prev,
            new_state=new_state,
            evidence_hash=compute_evidence_hash(
                model.model_id,
                model.evidence_items,
                model.evidence_valid,
                model.evidence_refreshed,
            ),
            note=note or "Out-of-band drift signal recorded.",
        )
        return TransitionResult(
            allowed=True,
            previous_state=prev,
            new_state=new_state,
            reason=f"Drift signal evaluated; state is {new_state}.",
        )

    if trigger == "vendor_change_notice":
        if prev not in LIVE_STATES:
            return TransitionResult(
                allowed=False,
                previous_state=prev,
                new_state=prev,
                reason=f"Vendor change notice ignored for non-live state {prev}.",
            )
        new_state = "WATCH" if STATE_SEVERITY[prev] < STATE_SEVERITY["WATCH"] else prev
        model.state = new_state
        if new_state == "WATCH":
            model.open_watch_reason = note or "Vendor change notice pending review"
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_role=actor_role,
            trigger=trigger,
            previous_state=prev,
            new_state=new_state,
            evidence_hash=compute_evidence_hash(
                model.model_id,
                model.evidence_items,
                model.evidence_valid,
                model.evidence_refreshed,
            ),
            note=note or "Vendor change notice recorded.",
        )
        return TransitionResult(
            allowed=True,
            previous_state=prev,
            new_state=new_state,
            reason=f"Vendor change notice evaluated; state is {new_state}.",
        )

    if trigger == "material_change":
        # Rule 2: Any live state drops to at least WATCH and invalidates previous evidence
        if prev not in LIVE_STATES:
            return TransitionResult(
                allowed=False,
                previous_state=prev,
                new_state=prev,
                reason=f"Material change does not apply to {prev}.",
            )
        new_state = "WATCH" if STATE_SEVERITY[prev] < STATE_SEVERITY["WATCH"] else prev
        model.state = new_state
        model.evidence_valid = False
        model.evidence_refreshed = False
        model.open_watch_reason = note or "Material change invalidated prior evidence"
        for cond in model.resumption_conditions:
            cond.met = False
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_role=actor_role,
            trigger=trigger,
            previous_state=prev,
            new_state=new_state,
            evidence_hash=compute_evidence_hash(
                model.model_id,
                model.evidence_items,
                model.evidence_valid,
                model.evidence_refreshed,
            ),
            note=note or "Evidence invalidated by material change.",
        )
        return TransitionResult(
            allowed=True,
            previous_state=prev,
            new_state=new_state,
            reason="Material change recorded; prior evidence invalidated.",
        )

    if trigger == "incident":
        # Rule 3: Hard threshold or incident moves RESTRICTED to SUSPENDED
        if prev != "RESTRICTED":
            return TransitionResult(
                allowed=False,
                previous_state=prev,
                new_state=prev,
                reason=f"Incident escalation rule applies to RESTRICTED; current state is {prev}.",
            )
        model.state = "SUSPENDED"
        model.evidence_valid = False
        model.evidence_refreshed = False
        model.open_watch_reason = note or "Incident moved RESTRICTED model to SUSPENDED"
        for cond in model.resumption_conditions:
            cond.met = False
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_role=actor_role,
            trigger=trigger,
            previous_state=prev,
            new_state="SUSPENDED",
            evidence_hash=compute_evidence_hash(
                model.model_id,
                model.evidence_items,
                model.evidence_valid,
                model.evidence_refreshed,
            ),
            note=note or "Hard threshold or incident suspended model.",
        )
        return TransitionResult(
            allowed=True,
            previous_state=prev,
            new_state="SUSPENDED",
            reason="Incident escalated RESTRICTED model to SUSPENDED.",
        )

    if trigger == "pause_authority":
        # Rule 4: Predefined pause authority can suspend from APPROVED or RESTRICTED in one action
        if prev not in {"APPROVED", "RESTRICTED"}:
            return TransitionResult(
                allowed=False,
                previous_state=prev,
                new_state=prev,
                reason=f"Pause authority applies from APPROVED or RESTRICTED; current state is {prev}.",
            )
        if not has_same_or_higher_authority(actor_role, model.pause_authority):
            return TransitionResult(
                allowed=False,
                previous_state=prev,
                new_state=prev,
                reason=(
                    f"Actor '{actor_role}' lacks pause authority "
                    f"(required: {model.pause_authority} or higher)."
                ),
            )
        model.state = "SUSPENDED"
        model.evidence_refreshed = False
        model.open_watch_reason = note or f"Paused by {actor_role}"
        for cond in model.resumption_conditions:
            cond.met = False
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_role=actor_role,
            trigger=trigger,
            previous_state=prev,
            new_state="SUSPENDED",
            evidence_hash=compute_evidence_hash(
                model.model_id,
                model.evidence_items,
                model.evidence_valid,
                model.evidence_refreshed,
            ),
            note=note or "One-action suspension by named pause authority.",
        )
        return TransitionResult(
            allowed=True,
            previous_state=prev,
            new_state="SUSPENDED",
            reason="Model suspended in one action with no committee step.",
        )

    if trigger == "urgency_override":
        # Rule 5: Business urgency cannot override SUSPENDED
        unmet = model.unmet_conditions()
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_role=actor_role,
            trigger="urgency_override_refused",
            previous_state=prev,
            new_state=prev,
            evidence_hash=compute_evidence_hash(
                model.model_id,
                model.evidence_items,
                model.evidence_valid,
                model.evidence_refreshed,
            ),
            note=f"Refused urgency override. Unmet: {', '.join(unmet) or 'sign-off'}.",
        )
        return TransitionResult(
            allowed=False,
            previous_state=prev,
            new_state=prev,
            reason="Refused: business urgency cannot override SUSPENDED.",
            unmet_requirements=unmet,
        )

    if trigger == "resume_sign_off":
        # Rule 6: All conditions met, evidence refreshed, same or higher authority, no self-clearance
        if prev != "SUSPENDED":
            return TransitionResult(
                allowed=False,
                previous_state=prev,
                new_state=prev,
                reason=f"Resumption guard applies to SUSPENDED; current state is {prev}.",
            )
        unmet = model.unmet_conditions()
        if unmet:
            return TransitionResult(
                allowed=False,
                previous_state=prev,
                new_state=prev,
                reason="Resumption refused: unmet conditions remain.",
                unmet_requirements=unmet,
            )
        if not has_same_or_higher_authority(actor_role, model.pause_authority):
            return TransitionResult(
                allowed=False,
                previous_state=prev,
                new_state=prev,
                reason=(
                    f"No self-clearance: '{actor_role}' cannot resume. "
                    f"Requires {model.pause_authority} or higher."
                ),
            )
        target = resume_target if resume_target in {"RESTRICTED", "APPROVED"} else "RESTRICTED"
        model.state = target
        model.evidence_valid = True
        model.open_watch_reason = "None" if target == "APPROVED" else "Resumed with restrictions"
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_role=actor_role,
            trigger=trigger,
            previous_state=prev,
            new_state=target,
            evidence_hash=compute_evidence_hash(
                model.model_id,
                model.evidence_items,
                model.evidence_valid,
                model.evidence_refreshed,
            ),
            note=note or f"Resumed to {target} with sign-off by {actor_role}.",
        )
        return TransitionResult(
            allowed=True,
            previous_state=prev,
            new_state=target,
            reason=f"Resumed from SUSPENDED to {target}.",
        )

    return TransitionResult(
        allowed=False,
        previous_state=prev,
        new_state=prev,
        reason=f"Unknown trigger '{trigger}'.",
    )