from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from engine.ledger import HashChainLedger

STATES = ("PROPOSED", "APPROVED", "WATCH", "RESTRICTED", "SUSPENDED", "EXPIRED", "RETIRED")
STRICTNESS_RANK = {
    "APPROVED": 0, "PROPOSED": 1, "WATCH": 2, "RESTRICTED": 3,
    "EXPIRED": 4, "SUSPENDED": 5, "RETIRED": 6,
}
VERSION_KEYS = ("model", "data", "prompt_tool", "vendor", "threshold")


@dataclass
class Delegation:
    delegation_id: str
    version: int
    grantor: str
    delegate: str
    scope: list[str]
    expiry_date: date
    status: str = "ACTIVE"

    def validate(self, as_of: date, required_scope: str | None = None) -> tuple[bool, str]:
        if self.status == "SUPERSEDED":
            return False, f"Delegation {self.delegation_id} v{self.version} is superseded."
        if self.status == "EXPIRED" or self.expiry_date < as_of:
            return False, f"Delegation {self.delegation_id} v{self.version} expired on {self.expiry_date.isoformat()}."
        if required_scope and required_scope not in self.scope:
            return False, f"Delegation {self.delegation_id} v{self.version} is out of scope for '{required_scope}'."
        return True, "Delegation valid."


@dataclass
class ResumptionCondition:
    label: str
    met: bool = False
    evidence_ref: str = ""
    time_gate_days: int = 0
    started_on: date | None = None


@dataclass
class ModelRecord:
    model_id: str
    name: str
    state: str
    expiry_date: date | None
    pause_authority: str
    resume_authority: str
    owner_name: str
    open_watch_reason: str = ""
    evidence_valid: bool = True
    evidence_ref: str = ""
    evidence_refreshed: bool = False
    delegation: Delegation | None = None
    resumption_conditions: list[ResumptionCondition] = field(default_factory=list)
    business_owner_name: str = ""
    business_owner_role: str = "Business Owner"
    versions: dict[str, str] = field(default_factory=lambda: {k: "v1.0" for k in VERSION_KEYS})
    approved_versions: dict[str, str] = field(default_factory=dict)
    evidence_date: date | None = None
    evidence_owner: str = ""
    evidence_expiry: date | None = None
    invalidated_evidence_refs: list[str] = field(default_factory=list)
    evidence_invalidated_at: date | None = None
    used_evidence_refs: list[str] = field(default_factory=list)
    last_change: dict[str, Any] = field(default_factory=dict)
    executive_impact: str = "Not assessed"
    executive_name: str = ""
    executive_direction: str = ""
    training_role: str = ""
    last_training_date: date | None = None
    training_refresh_trigger: str = "12 months"
    next_training_due: date | None = None

    @property
    def owner_role(self) -> str:
        return self.pause_authority

    @property
    def restriction_note(self) -> str:
        return self.open_watch_reason

    def training_warning(self, as_of: date) -> str:
        if self.next_training_due and self.next_training_due < as_of:
            return (
                f"Warning only, does not block approval. Training refresh overdue for {self.training_role or 'assigned role'}: "
                f"last {self.last_training_date}, trigger {self.training_refresh_trigger}, "
                f"due {self.next_training_due.isoformat()}."
            )
        return ""


BASE_DATE = date(2026, 12, 20)


def _versions(model: str, data: str, prompt: str, vendor: str, threshold: str) -> dict[str, str]:
    return {"model": model, "data": data, "prompt_tool": prompt, "vendor": vendor, "threshold": threshold}


def build_demo_state(as_of: date = BASE_DATE) -> tuple[dict[str, ModelRecord], HashChainLedger]:
    ledger = HashChainLedger()
    delegations = {
        "payments": Delegation("DEL-PAY", 3, "Model Risk Committee", "Elena Vance", ["card_fraud_scoring", "ach_risk_check"], as_of + timedelta(days=90)),
        "credit": Delegation("DEL-CRD", 2, "Model Risk Committee", "Marcus Chen", ["retail_credit_limit"], as_of + timedelta(days=60)),
        "vendor": Delegation("DEL-VND", 1, "Model Risk Committee", "Priya Nair", ["invoice_ocr"], as_of + timedelta(days=45)),
        "collections": Delegation("DEL-COL", 1, "Model Risk Committee", "David Kim", ["collections_triage"], as_of + timedelta(days=30)),
    }
    models = {
        "payments_fraud": ModelRecord(
            model_id="payments_fraud", name="Payments fraud model", state="APPROVED",
            expiry_date=as_of + timedelta(days=25), pause_authority="Payments Risk Lead",
            resume_authority="Model Risk Committee", owner_name="Elena Vance",
            business_owner_name="Payments Business Owner", evidence_valid=True,
            evidence_ref="EV-PAY-2026-001", evidence_refreshed=True,
            evidence_date=as_of - timedelta(days=5), evidence_owner="Elena Vance",
            evidence_expiry=as_of + timedelta(days=60), delegation=delegations["payments"],
            versions=_versions("v3.2", "v2026.12", "v1.4", "v2.1", "v1.3"),
            training_role="Payments Risk Lead", last_training_date=as_of - timedelta(days=90),
            training_refresh_trigger="12 months", next_training_due=as_of + timedelta(days=275),
            resumption_conditions=[
                ResumptionCondition("PSI drift below threshold", True, "EV-PAY-PSI-001"),
                ResumptionCondition("Drift stability window (7 days)", True, "EV-PAY-DRIFT-001", 7, as_of - timedelta(days=10)),
            ],
        ),
        "credit_scoring": ModelRecord(
            model_id="credit_scoring", name="Credit scoring model", state="WATCH",
            expiry_date=as_of + timedelta(days=40), pause_authority="Model Risk Owner",
            resume_authority="Model Risk Committee", owner_name="Marcus Chen",
            business_owner_name="Retail Credit Business Owner",
            open_watch_reason="Population shift detected on recent batch", evidence_valid=False,
            evidence_ref="EV-CRD-2026-001", evidence_date=as_of - timedelta(days=45),
            evidence_owner="Marcus Chen", evidence_expiry=as_of - timedelta(days=1),
            invalidated_evidence_refs=["EV-CRD-2026-001"], evidence_invalidated_at=as_of,
            delegation=delegations["credit"],
            versions=_versions("v2.0", "v2026.11", "v1.0", "v1.0", "v1.1"),
            training_role="Model Risk Owner", last_training_date=as_of - timedelta(days=400),
            training_refresh_trigger="role change", next_training_due=as_of - timedelta(days=35),
            resumption_conditions=[
                ResumptionCondition("Revalidation memo attached"),
                ResumptionCondition("Drift stability window (7 days)", time_gate_days=7),
            ],
        ),
        "vendor_doc_ai": ModelRecord(
            model_id="vendor_doc_ai", name="Vendor document AI", state="RESTRICTED",
            expiry_date=as_of + timedelta(days=12), pause_authority="Vendor Risk Lead",
            resume_authority="Model Risk Committee", owner_name="Priya Nair",
            business_owner_name="Operations Business Owner",
            open_watch_reason="Limited to invoice OCR pending vendor addendum", evidence_valid=False,
            evidence_ref="EV-VND-2026-001", evidence_date=as_of - timedelta(days=20),
            evidence_owner="Priya Nair", evidence_expiry=as_of + timedelta(days=20),
            invalidated_evidence_refs=["EV-VND-2026-001"], evidence_invalidated_at=as_of,
            delegation=delegations["vendor"],
            versions=_versions("v1.6", "v2026.12", "v2.0", "v4.2", "v1.0"),
            training_role="Vendor Risk Lead", last_training_date=as_of - timedelta(days=180),
            training_refresh_trigger="tool change", next_training_due=as_of + timedelta(days=185),
            resumption_conditions=[
                ResumptionCondition("Vendor addendum signed"),
                ResumptionCondition("Drift stability window (7 days)", time_gate_days=7),
            ],
        ),
        "collections_triage": ModelRecord(
            model_id="collections_triage", name="Collections triage assistant", state="PROPOSED",
            expiry_date=None, pause_authority="Model Risk Owner",
            resume_authority="Model Risk Committee", owner_name="David Kim",
            business_owner_name="Collections Business Owner", evidence_valid=False,
            delegation=delegations["collections"],
            versions=_versions("v0.9", "v2026.12", "v0.8", "v1.0", "v0.5"),
            training_role="Model Risk Owner", last_training_date=as_of - timedelta(days=380),
            training_refresh_trigger="12 months", next_training_due=as_of - timedelta(days=15),
            resumption_conditions=[
                ResumptionCondition("Initial validation report"),
                ResumptionCondition("Drift stability window (7 days)", time_gate_days=7),
            ],
        ),
    }
    for model in models.values():
        for ref in [model.evidence_ref] + [c.evidence_ref for c in model.resumption_conditions]:
            if ref and ref not in model.used_evidence_refs:
                model.used_evidence_refs.append(ref)
        if model.state == "APPROVED":
            model.approved_versions = dict(model.versions)
        d = model.delegation
        ledger.append(
            timestamp=f"{as_of.isoformat()}T00:00:00+00:00",
            model_id=model.model_id, model_name=model.name,
            actor_name=model.owner_name, actor_role=model.pause_authority,
            delegation_id=d.delegation_id if d else None,
            delegation_version=d.version if d else None,
            trigger="fixture_seed", previous_state="PROPOSED", new_state=model.state,
            evidence_payload={"seed": model.model_id, "state": model.state, "sample_data": True},
            reason="Initial deterministic sample fixture state.",
            authority_basis="Sample fixture only. Role is simulated and identity is not verified.",
            evidence_ref=model.evidence_ref,
            evidence_date=model.evidence_date.isoformat() if model.evidence_date else None,
            evidence_owner=model.evidence_owner,
            evidence_expiry=model.evidence_expiry.isoformat() if model.evidence_expiry else None,
            versions=model.versions, allowed=True,
        )
    return models, ledger
