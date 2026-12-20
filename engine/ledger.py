from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import hashlib
import json
from typing import Any


def canonical_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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

    @property
    def delegation_label(self) -> str:
        if self.delegation_id and self.delegation_version is not None:
            verb = "approved" if self.allowed else "attempted"
            return (
                f"{verb} by {self.actor_name} under delegation "
                f"{self.delegation_id} v{self.delegation_version}"
            )
        return f"{self.actor_name} ({self.actor_role})"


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
    ) -> LedgerEntry:
        prev_hash = self.entries[-1].entry_hash if self.entries else self.GENESIS_HASH
        evidence_hash = canonical_hash(evidence_payload)
        index = len(self.entries) + 1

        body = {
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
            "evidence_hash": evidence_hash,
            "previous_ledger_hash": prev_hash,
        }
        entry_hash = canonical_hash(body)
        entry = LedgerEntry(
            index=index,
            timestamp=timestamp,
            model_id=model_id,
            model_name=model_name,
            actor_role=actor_role,
            trigger=trigger,
            previous_state=previous_state,
            new_state=new_state,
            evidence_hash=evidence_hash,
            previous_ledger_hash=prev_hash,
            entry_hash=entry_hash,
            actor_name=actor_name,
            delegation_id=delegation_id,
            delegation_version=delegation_version,
            reason=reason,
            allowed=allowed,
        )
        self.entries.append(entry)
        return entry

    def verify_chain(self) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        expected_prev = self.GENESIS_HASH

        for idx, entry in enumerate(self.entries):
            if entry.previous_ledger_hash != expected_prev:
                errors.append(
                    {
                        "index": entry.index,
                        "reason": (
                            f"Entry {entry.index} previous_ledger_hash mismatch "
                            f"(expected {expected_prev[:12]}..., got {entry.previous_ledger_hash[:12]}...)"
                        ),
                    }
                )

            body = {
                "index": entry.index,
                "timestamp": entry.timestamp,
                "model_id": entry.model_id,
                "model_name": entry.model_name,
                "actor_name": entry.actor_name,
                "actor_role": entry.actor_role,
                "delegation_id": entry.delegation_id,
                "delegation_version": entry.delegation_version,
                "trigger": entry.trigger,
                "previous_state": entry.previous_state,
                "new_state": entry.new_state,
                "allowed": entry.allowed,
                "reason": entry.reason,
                "evidence_hash": entry.evidence_hash,
                "previous_ledger_hash": entry.previous_ledger_hash,
            }
            recomputed = canonical_hash(body)
            if recomputed != entry.entry_hash:
                errors.append(
                    {
                        "index": entry.index,
                        "reason": f"Entry {entry.index} entry_hash mismatch (payload tampered)",
                    }
                )

            expected_prev = entry.entry_hash
            if idx == 0 and errors:
                break

        if errors and not self.quarantined:
            self.quarantined = True
            self.quarantine_reason = errors[0]["reason"]

        return {
            "intact": len(errors) == 0,
            "entry_count": len(self.entries),
            "errors": errors,
            "quarantined": self.quarantined,
            "quarantine_reason": self.quarantine_reason,
        }

    def flip_byte_in_entry(self, entry_index: int = 1) -> None:
        if not self.entries:
            return
        if self.forensic_snapshot is None:
            self.forensic_snapshot = [deepcopy(asdict(e)) for e in self.entries]

        target = next((e for e in self.entries if e.index == entry_index), self.entries[0])
        flipped_char = "0" if target.entry_hash[-1] != "0" else "1"
        target.entry_hash = target.entry_hash[:-1] + flipped_char
        self.quarantined = True
        self.quarantine_reason = (
            f"Tamper detected at ledger entry #{target.index} ({target.model_name}). "
            "All transitions are locked."
        )

    def export_json(self) -> str:
        payload = {
            "quarantined": self.quarantined,
            "quarantine_reason": self.quarantine_reason,
            "verification": self.verify_chain(),
            "entries": [asdict(e) for e in self.entries],
            "forensic_snapshot": self.forensic_snapshot,
        }
        return json.dumps(payload, indent=2)