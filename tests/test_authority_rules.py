from __future__ import annotations

import sys
import unittest
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.fixtures import BASE_DATE, build_demo_state
from engine.machine import apply_event, approve_proposal, enforce_expiry


class AuthorityRulesTests(unittest.TestCase):
    def test_rule1_no_approval_without_expiry_and_pause_authority(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        proposed = models["collections-triage"]

        missing_both = approve_proposal(
            model=proposed,
            ledger=ledger,
            as_of=BASE_DATE,
            actor_role="Chief Risk Officer",
            expiry_date=None,
            pause_authority=None,
            evidence_complete=True,
        )
        self.assertFalse(missing_both.allowed)
        self.assertEqual(proposed.state, "PROPOSED")

        approved = approve_proposal(
            model=proposed,
            ledger=ledger,
            as_of=BASE_DATE,
            actor_role="Chief Risk Officer",
            expiry_date=BASE_DATE + timedelta(days=30),
            pause_authority="Chief Risk Officer",
            evidence_complete=True,
        )
        self.assertTrue(approved.allowed)
        self.assertEqual(proposed.state, "APPROVED")

    def test_rule2_material_change_drops_to_watch_and_invalidates_evidence(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments-fraud"]

        result = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="material_change",
            actor_role="Payments Risk Lead",
            note="Model architecture changed",
        )
        self.assertTrue(result.allowed)
        self.assertEqual(payments.state, "WATCH")
        self.assertFalse(payments.evidence_valid)

    def test_rule2_material_change_preserves_stricter_state(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        vendor_ai = models["vendor-doc-ai"]
        self.assertEqual(vendor_ai.state, "RESTRICTED")

        result = apply_event(
            model=vendor_ai,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="material_change",
            actor_role="Vendor Risk Lead",
        )
        self.assertTrue(result.allowed)
        self.assertEqual(vendor_ai.state, "RESTRICTED")
        self.assertFalse(vendor_ai.evidence_valid)

    def test_rule3_incident_moves_restricted_to_suspended(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        vendor_ai = models["vendor-doc-ai"]

        result = apply_event(
            model=vendor_ai,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="incident",
            actor_role="Vendor Risk Lead",
            note="PII leak during review",
        )
        self.assertTrue(result.allowed)
        self.assertEqual(vendor_ai.state, "SUSPENDED")

    def test_rule4_pause_authority_one_action_suspend(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments-fraud"]

        result = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="pause_authority",
            actor_role="Payments Risk Lead",
        )
        self.assertTrue(result.allowed)
        self.assertEqual(payments.state, "SUSPENDED")

    def test_rule5_urgency_override_refused_with_unmet_conditions(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments-fraud"]
        apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="pause_authority",
            actor_role="Payments Risk Lead",
        )

        override = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="urgency_override",
            actor_role="Chief Risk Officer",
            note="Peak holiday traffic",
        )
        self.assertFalse(override.allowed)
        self.assertEqual(payments.state, "SUSPENDED")
        self.assertGreater(len(override.unmet_requirements), 0)

    def test_rule6_no_self_clearance_and_resume_requires_gates(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments-fraud"]
        apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="pause_authority",
            actor_role="Payments Risk Lead",
        )

        # Unranked / unauthorized actor cannot resume even with conditions met
        for cond in payments.resumption_conditions:
            cond.met = True
        payments.evidence_refreshed = True

        self_clear = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="resume_sign_off",
            actor_role="Unknown Analyst",
            resume_target="RESTRICTED",
        )
        self.assertFalse(self_clear.allowed)
        self.assertEqual(payments.state, "SUSPENDED")

        # Named pause authority or higher with all gates met can resume
        resumed = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="resume_sign_off",
            actor_role="Payments Risk Lead",
            resume_target="RESTRICTED",
        )
        self.assertTrue(resumed.allowed)
        self.assertEqual(payments.state, "RESTRICTED")

    def test_rule7_automatic_expiry_no_human_action(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        vendor_ai = models["vendor-doc-ai"]
        future_date = vendor_ai.expiry_date + timedelta(days=1)

        result = enforce_expiry(vendor_ai, ledger, future_date)
        self.assertIsNotNone(result)
        self.assertEqual(vendor_ai.state, "EXPIRED")

    def test_rule8_ledger_tamper_detection(self) -> None:
        _, ledger = build_demo_state(BASE_DATE)
        self.assertTrue(ledger.verify_chain()["intact"])

        flipped = ledger.flip_byte_in_entry(1)
        self.assertTrue(flipped)
        verification = ledger.verify_chain()
        self.assertFalse(verification["intact"])
        self.assertGreater(len(verification["errors"]), 0)


if __name__ == "__main__":
    unittest.main()