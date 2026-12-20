from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from typing import Any

GENESIS_HASH = hashlib.sha256(b"AUTHORITY_LEDGER_GENESIS_V1").hexdigest()


def canonical_json(payload: dict[str, Any]) -> str:
    """Serialize a dictionary deterministically for hashing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def compute_evidence_hash(
    model_id: str,
    evidence_items: list[str],
    evidence_valid: bool,
    evidence_refreshed: bool,
) -> str:
    """Hash the current evidence snapshot for a model."""
    payload = {
        "modelId": model_id,
        "evidenceItems": sorted(evidence_items),
        "evidenceValid": evidence_valid,
        "evidenceRefreshed": evidence_refreshed,
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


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
    note: str
    entry_hash: str = ""

    def unsigned_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "timestamp": self.timestamp,
            "model_id": self.model_id,
            "model_name": self.model_name,
            "actor_role": self.actor_role,
            "trigger": self.trigger,
            "previous_state": self.previous_state,
            "new_state": self.new_state,
            "evidence_hash": self.evidence_hash,
            "previous_ledger_hash": self.previous_ledger_hash,
            "note": self.note,
        }

    def compute_hash(self) -> str:
        raw = canonical_json(self.unsigned_dict()).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class AuthorityLedger:
    """Append-only, hash-chained event ledger with tamper verification."""

    def __init__(self, entries: list[LedgerEntry] | None = None) -> None:
        self._entries: list[LedgerEntry] = list(entries) if entries else []

    @property
    def entries(self) -> list[LedgerEntry]:
        return list(self._entries)

    def head_hash(self) -> str:
        if not self._entries:
            return GENESIS_HASH
        return self._entries[-1].entry_hash

    def append(
        self,
        *,
        timestamp: str,
        model_id: str,
        model_name: str,
        actor_role: str,
        trigger: str,
        previous_state: str,
        new_state: str,
        evidence_hash: str,
        note: str,
    ) -> LedgerEntry:
        entry = LedgerEntry(
            index=len(self._entries) + 1,
            timestamp=timestamp,
            model_id=model_id,
            model_name=model_name,
            actor_role=actor_role,
            trigger=trigger,
            previous_state=previous_state,
            new_state=new_state,
            evidence_hash=evidence_hash,
            previous_ledger_hash=self.head_hash(),
            note=note,
        )
        entry.entry_hash = entry.compute_hash()
        self._entries.append(entry)
        return entry

    def flip_byte_in_entry(self, entry_index: int) -> bool:
        """Demo helper: mutate one character in an entry's note without rehashing."""
        for entry in self._entries:
            if entry.index == entry_index:
                original = entry.note or "event"
                flipped_char = "X" if original[-1] != "X" else "Y"
                entry.note = original[:-1] + flipped_char
                return True
        return False

    def verify_chain(self) -> dict[str, Any]:
        """Recompute hashes and verify previous-hash linkage across all entries."""
        errors: list[dict[str, Any]] = []
        expected_prev = GENESIS_HASH

        for position, entry in enumerate(self._entries):
            expected_index = position + 1
            if entry.index != expected_index:
                errors.append(
                    {
                        "index": entry.index,
                        "reason": f"Expected sequential index {expected_index}, got {entry.index}.",
                    }
                )

            if entry.previous_ledger_hash != expected_prev:
                errors.append(
                    {
                        "index": entry.index,
                        "reason": "Previous ledger hash does not match prior entry hash.",
                    }
                )

            recomputed = entry.compute_hash()
            if entry.entry_hash != recomputed:
                errors.append(
                    {
                        "index": entry.index,
                        "reason": "Entry hash does not match recomputed payload hash.",
                    }
                )

            expected_prev = entry.entry_hash

        return {
            "intact": len(errors) == 0,
            "entry_count": len(self._entries),
            "head_hash": self.head_hash(),
            "errors": errors,
        }