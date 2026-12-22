from __future__ import annotations

from datetime import timedelta
import json
import unittest
from pathlib import Path

from engine.fixtures import BASE_DATE, build_demo_state
from engine.machine import (
    PAUSE_AUTHORITIES,
    apply_event,
    approve_proposal,
    enforce_expiry,
    expire_delegation,
    save_resumption_gates,
    supersede_delegation,
)

REASON = "Recorded reason for this demo action."


def fresh_evidence(ref="EV-NEW-2026-001"):
    return {
        "evidence_ref": ref,
        "evidence_date": BASE_DATE,
        "evidence_owner": "Evidence Owner",
        "evidence_expiry": BASE_DATE + timedelta(days=90),
    }


def meet_gates(model, ledger, as_of=BASE_DATE, prefix="EV-GATE-2026"):
    # Start time gate, advance simulated date in caller if needed, then save met.
    updates = [(True, f"{prefix}-{i+1:03d}") for i, _ in enumerate(model.resumption_conditions)]
    return save_resumption_gates(
        model, ledger, as_of, "Model Risk Committee", gate_updates=updates,
        evidence_refreshed=True, user_reason=REASON, **fresh_evidence(),
    )


class AuthorityRulesTests(unittest.TestCase):
    def test_a_watch_gates_open_cannot_revalidate(self):
        models, ledger = build_demo_state(BASE_DATE)
        credit = models["credit_scoring"]
        res = apply_event(credit, ledger, BASE_DATE, "revalidate_watch", "Model Risk Committee",
                          user_reason=REASON, **fresh_evidence())
        self.assertFalse(res.allowed)
        self.assertEqual(credit.state, "WATCH")
        self.assertFalse(ledger.entries[-1].allowed)

    def test_b_evidence_x_and_ml_pause_refused(self):
        models, ledger = build_demo_state(BASE_DATE)
        proposed = models["collections_triage"]
        for ref, pause in [("x", "Model Risk Owner"), ("EV-COL-2026-001", "ML Engineer"),
                           ("EV-COL-2026-001", "Product Manager")]:
            res = approve_proposal(
                proposed, ledger, BASE_DATE, "Model Risk Committee",
                BASE_DATE + timedelta(days=30), pause, True, user_reason=REASON,
                **fresh_evidence(ref),
            )
            self.assertFalse(res.allowed, (ref, pause, res.reason))
            self.assertEqual(proposed.state, "PROPOSED")
        self.assertNotIn("ML Engineer", PAUSE_AUTHORITIES)
        self.assertIn("Business Owner", PAUSE_AUTHORITIES)

    def test_c_valid_proposal_after_gates_and_training_warning_logged(self):
        models, ledger = build_demo_state(BASE_DATE)
        proposed = models["collections_triage"]
        started = meet_gates(proposed, ledger, BASE_DATE)
        self.assertFalse(started.allowed)  # time gate starts, stays open
        later = BASE_DATE + timedelta(days=7)
        saved = meet_gates(proposed, ledger, later)
        self.assertTrue(saved.allowed, saved.reason)
        ev = fresh_evidence("EV-COL-2026-002")
        ev["evidence_date"] = later
        res = approve_proposal(
            proposed, ledger, later, "Model Risk Committee", later + timedelta(days=30),
            "Business Owner", True, user_reason=REASON, required_scope="collections_triage", **ev,
        )
        self.assertTrue(res.allowed, res.reason)
        self.assertEqual(proposed.state, "APPROVED")
        self.assertEqual(proposed.approved_versions, proposed.versions)
        self.assertIn("Training refresh overdue", ledger.entries[-1].training_warning)

    def test_d_change_invalidates_gates_evidence_and_old_ref(self):
        for trigger, field in [("vendor_change_notice", "vendor"), ("material_change", "model"),
                               ("drift_signal", "data"), ("out_of_scope_use", "prompt_tool")]:
            models, ledger = build_demo_state(BASE_DATE)
            payments = models["payments_fraud"]
            old_ref = payments.evidence_ref
            old_version = payments.versions[field]
            res = apply_event(payments, ledger, BASE_DATE, trigger, "Payments Risk Lead", user_reason=REASON)
            self.assertTrue(res.allowed, res.reason)
            self.assertNotEqual(payments.state, "APPROVED")
            self.assertFalse(payments.evidence_valid)
            self.assertTrue(all(not c.met for c in payments.resumption_conditions))
            self.assertNotEqual(payments.versions[field], old_version)
            self.assertEqual(ledger.entries[-1].version_change["old_version"], old_version)
            if payments.state == "WATCH":
                again = apply_event(payments, ledger, BASE_DATE, "revalidate_watch",
                                    "Model Risk Committee", user_reason=REASON, **fresh_evidence(old_ref))
                self.assertFalse(again.allowed)
                self.assertEqual(payments.state, "WATCH")

    def test_e_terminal_delegation(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        self.assertTrue(supersede_delegation(payments, ledger, BASE_DATE, "Model Risk Committee", user_reason=REASON).allowed)
        exp = expire_delegation(payments, ledger, BASE_DATE, "Model Risk Committee", user_reason=REASON)
        self.assertFalse(exp.allowed)
        self.assertEqual(payments.delegation.status, "SUPERSEDED")
        sup2 = supersede_delegation(payments, ledger, BASE_DATE, "Model Risk Committee", user_reason=REASON)
        self.assertFalse(sup2.allowed)

    def test_f_partial_resume_label_and_direct_approved_refused(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        apply_event(payments, ledger, BASE_DATE, "material_change", "Payments Risk Lead", user_reason=REASON)
        apply_event(payments, ledger, BASE_DATE, "pause_authority", "Business Owner", user_reason=REASON)
        self.assertEqual(payments.state, "SUSPENDED")
        direct = apply_event(payments, ledger, BASE_DATE, "resume_sign_off", "Model Risk Committee",
                             resume_target="APPROVED", user_reason=REASON)
        self.assertFalse(direct.allowed)
        self.assertIn("Open gates", direct.reason)
        partial = apply_event(payments, ledger, BASE_DATE, "resume_sign_off", "Model Risk Committee",
                              resume_target="RESTRICTED", user_reason=REASON)
        self.assertTrue(partial.allowed)
        self.assertIn("Partial resume", partial.reason)
        self.assertIn("PSI drift", partial.reason)

    def test_g_authority_and_reason_required(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        no_reason = apply_event(payments, ledger, BASE_DATE, "pause_authority", "Payments Risk Lead", user_reason="short")
        self.assertFalse(no_reason.allowed)
        wrong = apply_event(payments, ledger, BASE_DATE, "pause_authority", "ML Engineer", user_reason=REASON)
        self.assertFalse(wrong.allowed)
        right = apply_event(payments, ledger, BASE_DATE, "pause_authority", "Payments Risk Lead", user_reason=REASON)
        self.assertTrue(right.allowed)
        wrong_resume = apply_event(payments, ledger, BASE_DATE, "resume_sign_off", "Payments Risk Lead",
                                   resume_target="RESTRICTED", user_reason=REASON)
        self.assertFalse(wrong_resume.allowed)

    def test_gate_save_atomic_and_refreshed_needs_metadata(self):
        models, ledger = build_demo_state(BASE_DATE)
        credit = models["credit_scoring"]
        before = [(c.met, c.evidence_ref) for c in credit.resumption_conditions]
        res = save_resumption_gates(
            credit, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(True, "EV-CRD-GATE-001"), (True, "x")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertFalse(res.allowed)
        self.assertEqual([(c.met, c.evidence_ref) for c in credit.resumption_conditions], before)
        res2 = save_resumption_gates(
            credit, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(False, ""), (False, "")], evidence_refreshed=True, user_reason=REASON,
        )
        self.assertFalse(res2.allowed)
        self.assertFalse(credit.evidence_valid)

    def test_executive_escalation_required_for_substantial_suspend(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        refused = apply_event(payments, ledger, BASE_DATE, "pause_authority", "Business Owner",
                              user_reason=REASON, executive_impact="Substantial")
        self.assertFalse(refused.allowed)
        allowed = apply_event(
            payments, ledger, BASE_DATE, "pause_authority", "Business Owner", user_reason=REASON,
            executive_impact="Substantial", executive_name="Chief Operating Officer",
            executive_direction="Suspend now and review client impact today.",
        )
        self.assertTrue(allowed.allowed)
        self.assertEqual(ledger.entries[-1].executive_escalation["executive"], "Chief Operating Officer")

    def test_expiry_tamper_urgency_and_export_fields(self):
        models, ledger = build_demo_state(BASE_DATE)
        vendor = models["vendor_doc_ai"]
        self.assertTrue(enforce_expiry(vendor, ledger, BASE_DATE + timedelta(days=20)))
        self.assertEqual(vendor.state, "EXPIRED")
        payments = models["payments_fraud"]
        urgency = apply_event(payments, ledger, BASE_DATE, "urgency_override", "Model Risk Committee", user_reason=REASON)
        self.assertFalse(urgency.allowed)
        exported = json.loads(ledger.export_json())
        entry = exported["entries"][-1]
        for key in ["timestamp", "authority_basis", "user_reason", "evidence_ref", "evidence_expiry",
                    "versions", "version_change", "executive_escalation", "training_warning", "action_verb"]:
            self.assertIn(key, entry)
        self.assertIn("T", entry["timestamp"])
        self.assertEqual(set(entry["versions"]), {"model", "data", "prompt_tool", "vendor", "threshold"})
        self.assertTrue(ledger.flip_byte_in_entry(1))
        self.assertFalse(ledger.verify_chain()["intact"])
        blocked = apply_event(payments, ledger, BASE_DATE, "pause_authority", "Payments Risk Lead", user_reason=REASON)
        self.assertFalse(blocked.allowed)


if __name__ == "__main__":
    unittest.main()


class LiveTestBugTests(unittest.TestCase):
    def test_timestamps_distinct_and_monotonic(self):
        models, ledger = build_demo_state(BASE_DATE)
        stamps = [e.timestamp for e in ledger.entries]
        self.assertEqual(len(stamps), len(set(stamps)))
        self.assertEqual(stamps, sorted(stamps))
        apply_event(models["payments_fraud"], ledger, BASE_DATE, "urgency_override",
                    "Model Risk Committee", user_reason=REASON)
        self.assertGreater(ledger.entries[-1].timestamp, stamps[-1])

    def test_actor_grammar(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        apply_event(payments, ledger, BASE_DATE, "pause_authority", "ML Engineer", user_reason=REASON)
        self.assertIn("attempted suspend for by", ledger.entries[-1].delegation_label)
        self.assertNotIn("attempted to", ledger.entries[-1].delegation_label)
        save_resumption_gates(payments, ledger, BASE_DATE, "ML Engineer",
                              gate_updates=[(True, "EV-PAY-PSI-001"), (True, "EV-PAY-DRIFT-001")],
                              evidence_refreshed=False, user_reason=REASON)
        self.assertIn("attempted gate save for by", ledger.entries[-1].delegation_label)
        from engine.machine import supersede_delegation, expire_delegation
        supersede_delegation(payments, ledger, BASE_DATE, "Model Risk Committee", user_reason=REASON)
        self.assertIn("superseded delegation for by", ledger.entries[-1].delegation_label)
        expire_delegation(payments, ledger, BASE_DATE, "Model Risk Committee", user_reason=REASON)
        self.assertIn("attempted delegation expiry for by", ledger.entries[-1].delegation_label)
        self.assertNotIn("for by by", ledger.entries[-1].delegation_label)

    def test_refused_substantial_records_submitted_executive_impact(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        res = apply_event(payments, ledger, BASE_DATE, "pause_authority", "Business Owner",
                          user_reason=REASON, executive_impact="Substantial")
        self.assertFalse(res.allowed)
        self.assertEqual(ledger.entries[-1].executive_escalation["impact"], "Substantial")

    def test_gate_save_unchecked_preserves_existing_evidence(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        res = save_resumption_gates(
            payments, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(True, "EV-PAY-PSI-001"), (True, "EV-PAY-DRIFT-001")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertTrue(res.allowed)
        self.assertTrue(payments.evidence_valid)
        self.assertEqual(payments.state, "APPROVED")

    def test_gate_save_refreshed_existing_package_blank_fields(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        res = save_resumption_gates(
            payments, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(True, "EV-PAY-PSI-001"), (True, "EV-PAY-DRIFT-001")],
            evidence_refreshed=True, user_reason=REASON,
        )
        self.assertTrue(res.allowed)

    def test_training_warning_labelled_warning_only(self):
        models, _ = build_demo_state(BASE_DATE)
        warning = models["collections_triage"].training_warning(BASE_DATE)
        self.assertIn("Warning only, does not block approval", warning)

    def test_streamlit_selector_stable_label_and_keys(self):
        source = Path("streamlit_app.py").read_text(encoding="utf-8")
        self.assertIn('format_func=lambda mid: live_models[mid].name', source)
        self.assertNotIn('live_models[mid].name} ({live_models[mid].state})', source)
        self.assertIn('key="selected_model_id"', source)
        self.assertIn('key=f"exec_impact_{model.model_id}"', source)
        self.assertNotIn('exec_impact_{model.model_id}_{st.session_state', source)
        self.assertIn('ledger_key = f"ledger_grid_', source)
