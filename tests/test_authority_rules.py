from __future__ import annotations

from datetime import timedelta
import unittest

from engine.fixtures import BASE_DATE, build_demo_state
from engine.machine import (
    apply_event,
    approve_proposal,
    enforce_expiry,
    expire_delegation,
    save_resumption_gates,
    supersede_delegation,
)


class AuthorityRulesTests(unittest.TestCase):
    def test_rule1_no_approval_without_expiry_and_pause_authority(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        proposed = models["collections_triage"]

        refused = approve_proposal(
            model=proposed,
            ledger=ledger,
            as_of=BASE_DATE,
            actor_role="Model Risk Committee",
            expiry_date=None,
            pause_authority=None,
            evidence_complete=False,
            evidence_ref="",
        )
        self.assertFalse(refused.allowed)
        self.assertEqual(proposed.state, "PROPOSED")
        self.assertTrue(refused.missing_fields)

        past_refused = approve_proposal(
            model=proposed,
            ledger=ledger,
            as_of=BASE_DATE,
            actor_role="Model Risk Committee",
            expiry_date=BASE_DATE - timedelta(days=1),
            pause_authority="Model Risk Owner",
            evidence_complete=True,
            evidence_ref="ev://collections/v1",
        )
        self.assertFalse(past_refused.allowed)
        self.assertEqual(proposed.state, "PROPOSED")

        allowed = approve_proposal(
            model=proposed,
            ledger=ledger,
            as_of=BASE_DATE,
            actor_role="Model Risk Committee",
            expiry_date=BASE_DATE + timedelta(days=30),
            pause_authority="Model Risk Owner",
            evidence_complete=True,
            evidence_ref="ev://collections/v1",
            required_scope="collections_triage",
        )
        self.assertTrue(allowed.allowed)
        self.assertEqual(proposed.state, "APPROVED")

    def test_rule2_material_change_drops_to_watch_and_invalidates_evidence(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]

        res = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="material_change",
            actor_role="Payments Risk Lead",
        )
        self.assertTrue(res.allowed)
        self.assertEqual(payments.state, "WATCH")
        self.assertFalse(payments.evidence_valid)

    def test_rule2_material_change_preserves_stricter_state(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        vendor_ai = models["vendor_doc_ai"]

        res = apply_event(
            model=vendor_ai,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="material_change",
            actor_role="Vendor Risk Lead",
        )
        self.assertTrue(res.allowed)
        self.assertEqual(vendor_ai.state, "RESTRICTED")
        self.assertFalse(vendor_ai.evidence_valid)

    def test_rule3_incident_moves_restricted_to_suspended(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        vendor_ai = models["vendor_doc_ai"]

        res = apply_event(
            model=vendor_ai,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="incident",
            actor_role="Vendor Risk Lead",
        )
        self.assertTrue(res.allowed)
        self.assertEqual(vendor_ai.state, "SUSPENDED")

    def test_rule4_pause_authority_one_action_suspend(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]

        wrong_role = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="pause_authority",
            actor_role="ML Engineer",
        )
        self.assertFalse(wrong_role.allowed)
        self.assertEqual(payments.state, "APPROVED")

        right_role = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="pause_authority",
            actor_role="Payments Risk Lead",
        )
        self.assertTrue(right_role.allowed)
        self.assertEqual(payments.state, "SUSPENDED")

    def test_rule5_urgency_override_refused_with_unmet_conditions(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]

        apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="pause_authority",
            actor_role="Payments Risk Lead",
        )
        refused = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="urgency_override",
            actor_role="Model Risk Committee",
        )
        self.assertFalse(refused.allowed)
        self.assertEqual(payments.state, "SUSPENDED")
        self.assertEqual(ledger.entries[-1].trigger, "urgency_override_refused")

    def test_rule6_no_self_clearance_and_resume_requires_gates(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]

        apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="pause_authority",
            actor_role="Payments Risk Lead",
        )

        # Wrong role cannot resume
        wrong_resume = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="resume_sign_off",
            actor_role="ML Engineer",
            resume_target="RESTRICTED",
        )
        self.assertFalse(wrong_resume.allowed)
        self.assertEqual(payments.state, "SUSPENDED")

        # Direct SUSPENDED -> APPROVED is forbidden
        direct_approved = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="resume_sign_off",
            actor_role="Model Risk Committee",
            resume_target="APPROVED",
        )
        self.assertFalse(direct_approved.allowed)
        self.assertEqual(payments.state, "SUSPENDED")

        # SUSPENDED -> RESTRICTED allowed
        to_restricted = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="resume_sign_off",
            actor_role="Model Risk Committee",
            resume_target="RESTRICTED",
        )
        self.assertTrue(to_restricted.allowed)
        self.assertEqual(payments.state, "RESTRICTED")

        # Save gates and promote RESTRICTED -> APPROVED
        save_res = save_resumption_gates(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            actor_role="Model Risk Committee",
            gate_updates=[
                (True, "ev://psi-ok"),
                (True, "ev://drift-7d"),
            ],
            evidence_refreshed=True,
        )
        self.assertTrue(save_res.allowed)

        to_approved = apply_event(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            trigger="resume_sign_off",
            actor_role="Model Risk Committee",
            resume_target="APPROVED",
        )
        self.assertTrue(to_approved.allowed)
        self.assertEqual(payments.state, "APPROVED")

    def test_rule7_automatic_expiry_no_human_action(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        vendor_ai = models["vendor_doc_ai"]

        expired = enforce_expiry(vendor_ai, ledger, BASE_DATE + timedelta(days=20))
        self.assertTrue(expired)
        self.assertEqual(vendor_ai.state, "EXPIRED")

    def test_rule8_ledger_tamper_detection(self) -> None:
        _, ledger = build_demo_state(BASE_DATE)
        ledger.flip_byte_in_entry(1)
        verification = ledger.verify_chain()
        self.assertFalse(verification["intact"])
        self.assertTrue(ledger.quarantined)
        self.assertEqual(verification["errors"][0]["index"], 1)

    def test_delegation_expire_and_supersede(self) -> None:
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]

        # Supersede drops live APPROVED model to WATCH
        sup = supersede_delegation(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            actor_role="Model Risk Committee",
        )
        self.assertTrue(sup.allowed)
        self.assertEqual(payments.state, "WATCH")
        self.assertFalse(payments.evidence_valid)

        # Expire delegation logs an entry immediately
        before_count = len(ledger.entries)
        exp = expire_delegation(
            model=payments,
            ledger=ledger,
            as_of=BASE_DATE,
            actor_role="Model Risk Committee",
        )
        self.assertTrue(exp.allowed)
        self.assertEqual(len(ledger.entries), before_count + 1)
        self.assertEqual(ledger.entries[-1].trigger, "expire_delegation")


if __name__ == "__main__":
    unittest.main()