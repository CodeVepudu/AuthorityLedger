from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field
import hashlib
import json
from typing import Any
from datetime import datetime, timedelta


def canonical_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


# trigger -> (allowed phrase, refused phrase). Phrases read naturally before
# "by <actor>", for example "suspended by Elena" and "attempted suspend by Elena".
ACTION_VERBS = {
    "fixture_seed": ("seeded", "attempted seed for"),
    "clock_expiry": ("expired", "attempted expiry for"),
    "expire_delegation": ("expired delegation for", "attempted delegation expiry for"),
    "supersede_delegation": ("superseded delegation for", "attempted delegation supersede for"),
    "save_gates": ("saved gates for", "attempted gate save for"),
    "approve_proposal": ("approved", "attempted approval for"),
    "drift_signal": ("reported drift for", "attempted drift report for"),
    "vendor_change_notice": ("reported vendor change for", "attempted vendor change report for"),
    "material_change": ("reported material change for", "attempted material change report for"),
    "out_of_scope_use": ("restricted", "attempted restriction for"),
    "incident": ("suspended after incident", "attempted incident suspend for"),
    "pause_authority": ("suspended", "attempted suspend for"),
    "urgency_override": ("attempted urgency override for", "attempted urgency override for"),
    "urgency_override_refused": ("attempted urgency override for", "attempted urgency override for"),
    "revalidate_watch": ("revalidated", "attempted revalidation for"),
    "resume_sign_off": ("resumed", "attempted resume for"),
}


@dataclass
class LedgerEntry:
    index: int
    timestamp: str
    model_id: str
    model_name: str
    actor_role: str
    trigger: str
    previous_state: str
    new_state: str
    evidence_hash: str
    previous_ledger_hash: str
    entry_hash: str
    actor_name: str = "Governance System"
    delegation_id: str | None = None
    delegation_version: int | None = None
    reason: str = ""
    allowed: bool = True
    authority_basis: str = ""
    user_reason: str = ""
    evidence_ref: str = ""
    evidence_date: str | None = None
    evidence_owner: str = ""
    evidence_expiry: str | None = None
    versions: dict[str, str] = field(default_factory=dict)
    version_change: dict[str, Any] = field(default_factory=dict)
    executive_escalation: dict[str, str] = field(default_factory=dict)
    training_warning: str = ""
    evidence_payload: dict[str, Any] = field(default_factory=dict)

    @property
    def action_verb(self) -> str:
        allowed_verb, refused_verb = ACTION_VERBS.get(
            self.trigger, ("acted on", "attempted action on")
        )
        return allowed_verb if self.allowed else refused_verb

    @property
    def delegation_label(self) -> str:
        if self.delegation_id and self.delegation_version is not None:
            return (
                f"{self.action_verb} by {self.actor_name} under delegation "
                f"{self.delegation_id} v{self.delegation_version}"
            )
        return f"{self.action_verb} by {self.actor_name} ({self.actor_role})"

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["action_verb"] = self.action_verb
        data["delegation_label"] = self.delegation_label
        return data


class HashChainLedger:
    GENESIS_HASH = "0" * 64

    def __init__(self) -> None:
        self.entries: list[LedgerEntry] = []
        self.quarantined: bool = False
        self.quarantine_reason: str = ""
        self.forensic_snapshot: list[dict[str, Any]] | None = None

    def append(
        self,
        timestamp: str,
        model_id: str,
        model_name: str,
        actor_role: str,
        trigger: str,
        previous_state: str,
        new_state: str,
        evidence_payload: dict[str, Any],
        actor_name: str = "Governance System",
        delegation_id: str | None = None,
        delegation_version: int | None = None,
        reason: str = "",
        allowed: bool = True,
        authority_basis: str = "",
        user_reason: str = "",
        evidence_ref: str = "",
        evidence_date: str | None = None,
        evidence_owner: str = "",
        evidence_expiry: str | None = None,
        versions: dict[str, str] | None = None,
        version_change: dict[str, Any] | None = None,
        executive_escalation: dict[str, str] | None = None,
        training_warning: str = "",
    ) -> LedgerEntry:
        # Simulated timestamps are monotonic. Each entry gets a distinct
        # simulated minute so same-day entries do not all read as midnight.
        if len(timestamp) == 10:
            timestamp = f"{timestamp}T00:00:00+00:00"
        try:
            candidate = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
        except ValueError:
            candidate = datetime.fromisoformat("2026-12-20T00:00:00+00:00")
        if self.entries:
            try:
                last = datetime.fromisoformat(self.entries[-1].timestamp.replace("Z", "+00:00"))
            except ValueError:
                last = candidate
            if candidate <= last:
                candidate = last + timedelta(minutes=1)
        timestamp = candidate.isoformat()
        prev_hash = self.entries[-1].entry_hash if self.entries else self.GENESIS_HASH
        evidence_hash = canonical_hash(evidence_payload)
        index = len(self.entries) + 1
        values: dict[str, Any] = {
            "index": index,
            "timestamp": timestamp,
            "model_id": model_id,
            "model_name": model_name,
            "actor_name": actor_name,
            "actor_role": actor_role,
            "delegation_id": delegation_id,
            "delegation_version": delegation_version,
            "trigger": trigger,
            "previous_state": previous_state,
            "new_state": new_state,
            "allowed": allowed,
            "reason": reason,
            "authority_basis": authority_basis,
            "user_reason": user_reason,
            "evidence_ref": evidence_ref,
            "evidence_date": evidence_date,
            "evidence_owner": evidence_owner,
            "evidence_expiry": evidence_expiry,
            "versions": dict(versions or {}),
            "version_change": dict(version_change or {}),
            "executive_escalation": dict(executive_escalation or {}),
            "training_warning": training_warning,
            "evidence_payload": deepcopy(evidence_payload),
            "evidence_hash": evidence_hash,
            "previous_ledger_hash": prev_hash,
        }
        entry_hash = canonical_hash(values)
        entry = LedgerEntry(entry_hash=entry_hash, **values)
        self.entries.append(entry)
        return entry

    def _body(self, entry: LedgerEntry) -> dict[str, Any]:
        data = asdict(entry)
        data.pop("entry_hash", None)
        return data

    def verify_chain(self) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        expected_prev = self.GENESIS_HASH
        for entry in self.entries:
            if entry.previous_ledger_hash != expected_prev:
                errors.append({
                    "index": entry.index,
                    "reason": (
                        f"Entry {entry.index} previous_ledger_hash mismatch "
                        f"(expected {expected_prev[:12]}..., got {entry.previous_ledger_hash[:12]}...)"
                    ),
                })
            if canonical_hash(self._body(entry)) != entry.entry_hash:
                errors.append({
                    "index": entry.index,
                    "reason": f"Entry {entry.index} entry_hash mismatch (payload tampered)",
                })
            expected_prev = entry.entry_hash
        if errors and not self.quarantined:
            self.quarantined = True
            self.quarantine_reason = errors[0]["reason"]
        return {
            "intact": not errors,
            "entry_count": len(self.entries),
            "errors": errors,
            "quarantined": self.quarantined,
            "quarantine_reason": self.quarantine_reason,
        }

    def flip_byte_in_entry(self, entry_index: int = 1) -> bool:
        if not self.entries:
            return False
        if self.forensic_snapshot is None:
            self.forensic_snapshot = [e.to_dict() for e in self.entries]
        target = next((e for e in self.entries if e.index == entry_index), self.entries[0])
        target.entry_hash = target.entry_hash[:-1] + ("0" if target.entry_hash[-1] != "0" else "1")
        self.quarantined = True
        self.quarantine_reason = (
            f"Tamper detected at ledger entry #{target.index} ({target.model_name}). "
            "All transitions are locked."
        )
        return True

    def export_json(self) -> str:
        return json.dumps({
            "demo_only": True,
            "identity_note": "Role is simulated. No login. Identity is not verified.",
            "hash_chain_note": "Hash chain detects edits to hashed records. It does not prove identity or authority.",
            "quarantined": self.quarantined,
            "quarantine_reason": self.quarantine_reason,
            "verification": self.verify_chain(),
            "entries": [e.to_dict() for e in self.entries],
            "forensic_snapshot": self.forensic_snapshot,
        }, indent=2)
