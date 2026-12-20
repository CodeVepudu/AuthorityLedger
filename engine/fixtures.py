from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from engine.ledger import HashChainLedger

STATES = (
    "PROPOSED",
    "APPROVED",
    "WATCH",
    "RESTRICTED",
    "SUSPENDED",
    "EXPIRED",
    "RETIRED",
)

STRICTNESS_RANK = {
    "APPROVED": 0,
    "PROPOSED": 1,
    "WATCH": 2,
    "RESTRICTED": 3,
    "EXPIRED": 4,
    "SUSPENDED": 5,
    "RETIRED": 6,
}


@dataclass
class Delegation:
    delegation_id: str
    version: int
    grantor: str
    delegate: str
    scope: list[str]
    expiry_date: date
    status: str = "ACTIVE"  # ACTIVE, EXPIRED, SUPERSEDED

    def validate(self, as_of: date, required_scope: str | None = None) -> tuple[bool, str]:
        if self.status == "SUPERSEDED":
            return False, f"Delegation {self.delegation_id} v{self.version} is superseded."
        if self.status == "EXPIRED" or self.expiry_date < as_of:
            return (
                False,
                f"Delegation {self.delegation_id} v{self.version} expired on {self.expiry_date.isoformat()}.",
            )
        if required_scope and required_scope not in self.scope:
            return (
                False,
                f"Delegation {self.delegation_id} v{self.version} is out of scope for '{required_scope}'.",
            )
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


BASE_DATE = date(2026, 12, 20)


def build_demo_state(as_of: date = BASE_DATE) -> tuple[dict[str, ModelRecord], HashChainLedger]:
    ledger = HashChainLedger()

    delegations = {
        "payments": Delegation(
            delegation_id="DEL-PAY",
            version=3,
            grantor="Model Risk Committee",
            delegate="Elena Vance",
            scope=["card_fraud_scoring", "ach_risk_check"],
            expiry_date=as_of + timedelta(days=90),
            status="ACTIVE",
        ),
        "credit": Delegation(
            delegation_id="DEL-CRD",
            version=2,
            grantor="Model Risk Committee",
            delegate="Marcus Chen",
            scope=["retail_credit_limit"],
            expiry_date=as_of + timedelta(days=60),
            status="ACTIVE",
        ),
        "vendor": Delegation(
            delegation_id="DEL-VND",
            version=1,
            grantor="Model Risk Committee",
            delegate="Priya Nair",
            scope=["invoice_ocr"],
            expiry_date=as_of + timedelta(days=45),
            status="ACTIVE",
        ),
        "collections": Delegation(
            delegation_id="DEL-COL",
            version=1,
            grantor="Model Risk Committee",
            delegate="David Kim",
            scope=["collections_triage"],
            expiry_date=as_of + timedelta(days=30),
            status="ACTIVE",
        ),
    }

    models = {
        "payments_fraud": ModelRecord(
            model_id="payments_fraud",
            name="Payments fraud model",
            state="APPROVED",
            expiry_date=as_of + timedelta(days=25),
            pause_authority="Payments Risk Lead",
            resume_authority="Model Risk Committee",
            owner_name="Elena Vance",
            evidence_valid=True,
            evidence_ref="ev://payments/v3-signoff",
            evidence_refreshed=True,
            delegation=delegations["payments"],
            resumption_conditions=[
                ResumptionCondition("PSI drift below threshold", met=True, evidence_ref="ev://psi-ok"),
                ResumptionCondition(
                    "Drift stability window (7 days)",
                    met=True,
                    evidence_ref="ev://drift-7d",
                    time_gate_days=7,
                    started_on=as_of - timedelta(days=10),
                ),
            ],
        ),
        "credit_scoring": ModelRecord(
            model_id="credit_scoring",
            name="Credit scoring model",
            state="WATCH",
            expiry_date=as_of + timedelta(days=40),
            pause_authority="Model Risk Owner",
            resume_authority="Model Risk Committee",
            owner_name="Marcus Chen",
            open_watch_reason="Population shift detected on recent batch",
            evidence_valid=False,
            evidence_ref="ev://credit/stale",
            evidence_refreshed=False,
            delegation=delegations["credit"],
            resumption_conditions=[
                ResumptionCondition("Revalidation memo attached", met=False, evidence_ref=""),
                ResumptionCondition(
                    "Drift stability window (7 days)",
                    met=False,
                    evidence_ref="",
                    time_gate_days=7,
                    started_on=None,
                ),
            ],
        ),
        "vendor_doc_ai": ModelRecord(
            model_id="vendor_doc_ai",
            name="Vendor document AI",
            state="RESTRICTED",
            expiry_date=as_of + timedelta(days=12),
            pause_authority="Vendor Risk Lead",
            resume_authority="Model Risk Committee",
            owner_name="Priya Nair",
            open_watch_reason="Limited to invoice OCR pending vendor addendum",
            evidence_valid=True,
            evidence_ref="ev://vendor/addendum-draft",
            evidence_refreshed=False,
            delegation=delegations["vendor"],
            resumption_conditions=[
                ResumptionCondition("Vendor addendum signed", met=False, evidence_ref=""),
                ResumptionCondition(
                    "Drift stability window (7 days)",
                    met=False,
                    evidence_ref="",
                    time_gate_days=7,
                    started_on=None,
                ),
            ],
        ),
        "collections_triage": ModelRecord(
            model_id="collections_triage",
            name="Collections triage assistant",
            state="PROPOSED",
            expiry_date=None,
            pause_authority="Model Risk Owner",
            resume_authority="Model Risk Committee",
            owner_name="David Kim",
            evidence_valid=False,
            delegation=delegations["collections"],
            resumption_conditions=[
                ResumptionCondition("Initial validation report", met=False, evidence_ref=""),
                ResumptionCondition(
                    "Drift stability window (7 days)",
                    met=False,
                    evidence_ref="",
                    time_gate_days=7,
                    started_on=None,
                ),
            ],
        ),
    }

    for m in models.values():
        d_id = m.delegation.delegation_id if m.delegation else None
        d_ver = m.delegation.version if m.delegation else None
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=m.model_id,
            model_name=m.name,
            actor_name=m.owner_name,
            actor_role=m.pause_authority,
            delegation_id=d_id,
            delegation_version=d_ver,
            trigger="fixture_seed",
            previous_state="PROPOSED",
            new_state=m.state,
            evidence_payload={"seed": m.model_id, "state": m.state, "evidence_ref": m.evidence_ref},
            reason="Initial deterministic fixture state",
            allowed=True,
        )

    return models, ledger