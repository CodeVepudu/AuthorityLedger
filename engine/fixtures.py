from __future__ import annotations

from datetime import date, timedelta

from engine.ledger import AuthorityLedger, compute_evidence_hash
from engine.machine import ModelRecord, ResumptionCondition

BASE_DATE = date(2026, 12, 20)


def build_demo_state(
    as_of: date = BASE_DATE,
) -> tuple[dict[str, ModelRecord], AuthorityLedger]:
    """Return 4 deterministic sample models and a seeded hash-chained ledger."""
    models: dict[str, ModelRecord] = {
        "payments-fraud": ModelRecord(
            model_id="payments-fraud",
            name="Payments fraud model",
            owner_role="Payments Risk Lead",
            pause_authority="Payments Risk Lead",
            state="APPROVED",
            expiry_date=as_of + timedelta(days=12),
            evidence_items=[
                "Validation report (sample)",
                "Stability check (sample)",
            ],
            evidence_valid=True,
            evidence_refreshed=False,
            open_watch_reason="None",
            restriction_note="None",
            resumption_conditions=[
                ResumptionCondition("Fresh validation report", met=False),
                ResumptionCondition("Drift back under threshold for 7 days", met=False),
                ResumptionCondition("Risk sign-off", met=False),
            ],
        ),
        "credit-scoring": ModelRecord(
            model_id="credit-scoring",
            name="Credit scoring model",
            owner_role="Model Risk Owner",
            pause_authority="Model Risk Owner",
            state="WATCH",
            expiry_date=as_of + timedelta(days=40),
            evidence_items=[
                "Annual model review (sample)",
                "Subgroup monitoring pack (sample)",
            ],
            evidence_valid=True,
            evidence_refreshed=False,
            open_watch_reason="Subgroup drift signal",
            restriction_note="None",
            resumption_conditions=[
                ResumptionCondition("Subgroup remediation memo", met=False),
                ResumptionCondition("Updated backtest report", met=False),
                ResumptionCondition("Risk sign-off", met=False),
            ],
        ),
        "vendor-doc-ai": ModelRecord(
            model_id="vendor-doc-ai",
            name="Vendor document AI",
            owner_role="Vendor Risk Lead",
            pause_authority="Vendor Risk Lead",
            state="RESTRICTED",
            expiry_date=as_of + timedelta(days=5),
            evidence_items=[
                "Vendor release notice (sample)",
                "Human review sampling plan (sample)",
            ],
            evidence_valid=False,
            evidence_refreshed=False,
            open_watch_reason="Vendor change notice",
            restriction_note="Human review required on every output",
            resumption_conditions=[
                ResumptionCondition("Vendor change impact assessment", met=False),
                ResumptionCondition("Fresh acceptance test results", met=False),
                ResumptionCondition("Risk sign-off", met=False),
            ],
        ),
        "collections-triage": ModelRecord(
            model_id="collections-triage",
            name="Collections triage assistant",
            owner_role="Model Risk Owner",
            pause_authority="Chief Risk Officer",
            state="PROPOSED",
            expiry_date=None,
            evidence_items=[
                "Draft scoping memo (sample)",
            ],
            evidence_valid=False,
            evidence_refreshed=False,
            open_watch_reason="None",
            restriction_note="Awaiting initial approval",
            resumption_conditions=[
                ResumptionCondition("Complete validation dossier", met=False),
                ResumptionCondition("Risk sign-off", met=False),
            ],
        ),
    }

    ledger = AuthorityLedger()
    for model in models.values():
        ledger.append(
            timestamp=as_of.isoformat(),
            model_id=model.model_id,
            model_name=model.name,
            actor_role=model.owner_role,
            trigger="fixture_seed",
            previous_state="PROPOSED",
            new_state=model.state,
            evidence_hash=compute_evidence_hash(
                model.model_id,
                model.evidence_items,
                model.evidence_valid,
                model.evidence_refreshed,
            ),
            note=f"Deterministic sample seeded in state {model.state}.",
        )

    return models, ledger