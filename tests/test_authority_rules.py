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
        self.assertIn("Samir Patel attempted suspension", ledger.entries[-1].delegation_label)
        self.assertNotIn("attempted to", ledger.entries[-1].delegation_label)
        save_resumption_gates(payments, ledger, BASE_DATE, "ML Engineer",
                              gate_updates=[(True, "EV-PAY-PSI-001"), (True, "EV-PAY-DRIFT-001")],
                              evidence_refreshed=False, user_reason=REASON)
        self.assertIn("Samir Patel attempted gate save", ledger.entries[-1].delegation_label)
        from engine.machine import supersede_delegation, expire_delegation
        supersede_delegation(payments, ledger, BASE_DATE, "Model Risk Committee", user_reason=REASON)
        self.assertIn("Committee Chair superseded delegation", ledger.entries[-1].delegation_label)
        expire_delegation(payments, ledger, BASE_DATE, "Model Risk Committee", user_reason=REASON)
        self.assertIn("Committee Chair attempted delegation expiry", ledger.entries[-1].delegation_label)
        self.assertNotIn("for by", ledger.entries[-1].delegation_label)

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


class PR2RetestBugTests(unittest.TestCase):
    def evidence(self, ref, evidence_date):
        return {
            "evidence_ref": ref,
            "evidence_date": evidence_date,
            "evidence_owner": "Evidence Owner",
            "evidence_expiry": evidence_date + timedelta(days=90),
        }

    def test_credit_material_change_rejects_evidence_dated_before_change(self):
        models, ledger = build_demo_state(BASE_DATE)
        credit = models["credit_scoring"]
        change_date = BASE_DATE + timedelta(days=14)  # 2027-01-03
        changed = apply_event(
            credit, ledger, change_date, "material_change", "Model Risk Owner",
            user_reason=REASON,
        )
        self.assertTrue(changed.allowed, changed.reason)
        self.assertEqual(credit.evidence_invalidated_at, change_date)

        gate_updates = [(True, "EV-CRD-GATE-101"), (True, "EV-CRD-GATE-102")]
        old_gate_save = save_resumption_gates(
            credit, ledger, change_date, "Model Risk Committee",
            gate_updates=gate_updates, evidence_refreshed=True, user_reason=REASON,
            **self.evidence("EV-CRD-OLD-101", BASE_DATE),
        )
        self.assertFalse(old_gate_save.allowed)
        self.assertIn("2027-01-03", old_gate_save.reason)
        self.assertTrue(all(not c.met and c.started_on is None for c in credit.resumption_conditions))

        started = save_resumption_gates(
            credit, ledger, change_date, "Model Risk Committee",
            gate_updates=gate_updates, evidence_refreshed=True, user_reason=REASON,
            **self.evidence("EV-CRD-FRESH-101", change_date),
        )
        self.assertFalse(started.allowed)  # time gate starts
        later = change_date + timedelta(days=7)
        saved = save_resumption_gates(
            credit, ledger, later, "Model Risk Committee",
            gate_updates=gate_updates, evidence_refreshed=True, user_reason=REASON,
            **self.evidence("EV-CRD-FRESH-102", change_date),
        )
        self.assertTrue(saved.allowed, saved.reason)

        old_revalidate = apply_event(
            credit, ledger, later, "revalidate_watch", "Model Risk Committee",
            user_reason=REASON, **self.evidence("EV-CRD-OLD-102", BASE_DATE),
        )
        self.assertFalse(old_revalidate.allowed)
        self.assertEqual(credit.state, "WATCH")
        fresh_revalidate = apply_event(
            credit, ledger, later, "revalidate_watch", "Model Risk Committee",
            user_reason=REASON, **self.evidence("EV-CRD-FRESH-103", change_date),
        )
        self.assertTrue(fresh_revalidate.allowed, fresh_revalidate.reason)
        self.assertEqual(credit.state, "APPROVED")

    def test_collections_vendor_change_rejects_old_evidence_then_fresh_passes(self):
        models, ledger = build_demo_state(BASE_DATE)
        collections = models["collections_triage"]
        change_date = BASE_DATE + timedelta(days=7)  # 2026-12-27
        changed = apply_event(
            collections, ledger, change_date, "vendor_change_notice", "Vendor Risk Lead",
            user_reason=REASON,
        )
        self.assertTrue(changed.allowed, changed.reason)
        self.assertEqual(collections.state, "PROPOSED")
        self.assertEqual(collections.evidence_invalidated_at, change_date)

        gate_updates = [(True, "EV-COL-GATE-101"), (True, "EV-COL-GATE-102")]
        old_gate_save = save_resumption_gates(
            collections, ledger, change_date, "Model Risk Committee",
            gate_updates=gate_updates, evidence_refreshed=True, user_reason=REASON,
            **self.evidence("EV-COL-OLD-101", BASE_DATE),
        )
        self.assertFalse(old_gate_save.allowed)
        self.assertIn("2026-12-27", old_gate_save.reason)

        started = save_resumption_gates(
            collections, ledger, change_date, "Model Risk Committee",
            gate_updates=gate_updates, evidence_refreshed=True, user_reason=REASON,
            **self.evidence("EV-COL-FRESH-101", change_date),
        )
        self.assertFalse(started.allowed)  # time gate starts
        later = change_date + timedelta(days=7)
        saved = save_resumption_gates(
            collections, ledger, later, "Model Risk Committee",
            gate_updates=gate_updates, evidence_refreshed=True, user_reason=REASON,
            **self.evidence("EV-COL-FRESH-102", change_date),
        )
        self.assertTrue(saved.allowed, saved.reason)

        old_approve = approve_proposal(
            collections, ledger, later, "Model Risk Committee", later + timedelta(days=30),
            "Business Owner", True, user_reason=REASON,
            **self.evidence("EV-COL-OLD-102", BASE_DATE),
        )
        self.assertFalse(old_approve.allowed)
        self.assertEqual(collections.state, "PROPOSED")
        fresh_approve = approve_proposal(
            collections, ledger, later, "Model Risk Committee", later + timedelta(days=30),
            "Business Owner", True, user_reason=REASON,
            **self.evidence("EV-COL-FRESH-103", change_date),
        )
        self.assertTrue(fresh_approve.allowed, fresh_approve.reason)
        self.assertEqual(collections.state, "APPROVED")

    def test_resume_to_approved_rejects_stored_evidence_before_invalidation(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        change_date = BASE_DATE + timedelta(days=7)
        apply_event(payments, ledger, change_date, "material_change", "Payments Risk Lead", user_reason=REASON)
        apply_event(payments, ledger, change_date, "pause_authority", "Business Owner", user_reason=REASON)
        partial = apply_event(
            payments, ledger, change_date, "resume_sign_off", "Model Risk Committee",
            resume_target="RESTRICTED", user_reason=REASON,
        )
        self.assertTrue(partial.allowed, partial.reason)
        gate_updates = [(True, "EV-PAY-GATE-101"), (True, "EV-PAY-GATE-102")]
        save_resumption_gates(
            payments, ledger, change_date, "Model Risk Committee",
            gate_updates=gate_updates, evidence_refreshed=True, user_reason=REASON,
            **self.evidence("EV-PAY-FRESH-101", change_date),
        )
        later = change_date + timedelta(days=7)
        saved = save_resumption_gates(
            payments, ledger, later, "Model Risk Committee",
            gate_updates=gate_updates, evidence_refreshed=True, user_reason=REASON,
            **self.evidence("EV-PAY-FRESH-102", change_date),
        )
        self.assertTrue(saved.allowed, saved.reason)
        payments.evidence_date = BASE_DATE  # simulate stale stored package
        refused = apply_event(
            payments, ledger, later, "resume_sign_off", "Model Risk Committee",
            resume_target="APPROVED", user_reason=REASON,
        )
        self.assertFalse(refused.allowed)
        self.assertIn("2026-12-27", refused.reason)
        self.assertEqual(payments.state, "RESTRICTED")
        payments.evidence_date = change_date
        allowed = apply_event(
            payments, ledger, later, "resume_sign_off", "Model Risk Committee",
            resume_target="APPROVED", user_reason=REASON,
        )
        self.assertTrue(allowed.allowed, allowed.reason)

    def test_previously_used_evidence_ref_is_not_fresh(self):
        models, ledger = build_demo_state(BASE_DATE)
        collections = models["collections_triage"]
        started = meet_gates(collections, ledger, BASE_DATE)
        self.assertFalse(started.allowed)
        later = BASE_DATE + timedelta(days=7)
        saved = meet_gates(collections, ledger, later)
        self.assertTrue(saved.allowed, saved.reason)
        reused = approve_proposal(
            collections, ledger, later, "Model Risk Committee", later + timedelta(days=30),
            "Business Owner", True, user_reason=REASON,
            evidence_ref="EV-NEW-2026-001", evidence_date=later,
            evidence_owner="Evidence Owner", evidence_expiry=later + timedelta(days=90),
        )
        self.assertFalse(reused.allowed)
        self.assertIn("previously used", reused.reason)

    def test_actor_labels_are_natural_for_all_triggers(self):
        from engine.ledger import ACTION_VERBS, LedgerEntry

        for trigger in ACTION_VERBS:
            for allowed in (True, False):
                entry = LedgerEntry(
                    index=1, timestamp="2026-12-20T00:00:00+00:00",
                    model_id="m", model_name="Model", actor_role="Model Risk Committee",
                    actor_name="Committee Chair", trigger=trigger,
                    previous_state="WATCH", new_state="WATCH", evidence_hash="x",
                    previous_ledger_hash="x", entry_hash="x", allowed=allowed,
                    delegation_id="DEL-TST", delegation_version=1,
                )
                self.assertTrue(entry.delegation_label.startswith("Committee Chair "), entry.delegation_label)
                self.assertNotIn(" for by", entry.delegation_label)
                self.assertNotIn("attempted to saved", entry.delegation_label)
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        save_resumption_gates(
            payments, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(True, "EV-PAY-PSI-001"), (True, "EV-PAY-DRIFT-001")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertIn("Committee Chair saved resumption gates", ledger.entries[-1].delegation_label)
        refused = apply_event(
            payments, ledger, BASE_DATE, "resume_sign_off", "ML Engineer",
            resume_target="RESTRICTED", user_reason=REASON,
        )
        self.assertFalse(refused.allowed)
        self.assertIn("Samir Patel attempted resume", ledger.entries[-1].delegation_label)

    def test_streamlit_gate_save_and_reset_clear_action_inputs(self):
        source = Path("streamlit_app.py").read_text(encoding="utf-8")
        self.assertIn('st.session_state.user_reason = ""', source)
        self.assertIn('st.session_state[f"exec_impact_{model_id}"]', source)
        self.assertIn('st.session_state[f"exec_name_{model_id}"] = model.executive_name', source)
        self.assertIn('st.session_state[f"gate_ev_ref_{model_id}_{epoch}"] = ""', source)
        self.assertIn('st.session_state[f"gate_ev_owner_{model_id}_{epoch}"] = ""', source)
        self.assertIn('st.session_state[f"approve_ev_owner_{model_id}"] = ""', source)
        self.assertIn('evidence_refresh_cleared_{model.model_id}"] = True', source)
        self.assertIn('not st.session_state.get(f"evidence_refresh_cleared_{model.model_id}", False)', source)


class PR3ConditionalPassBugTests(unittest.TestCase):
    def test_reused_gate_ref_rejected_after_gate_opened_again(self):
        models, ledger = build_demo_state(BASE_DATE)
        payments = models["payments_fraud"]
        # Keeping already met gates with their current refs is allowed.
        kept = save_resumption_gates(
            payments, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(True, "EV-PAY-PSI-001"), (True, "EV-PAY-DRIFT-001")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertTrue(kept.allowed, kept.reason)
        # Open PSI, then try to close it again with the same ref.
        opened = save_resumption_gates(
            payments, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(False, "EV-PAY-PSI-001"), (True, "EV-PAY-DRIFT-001")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertTrue(opened.allowed, opened.reason)
        self.assertFalse(payments.resumption_conditions[0].met)
        reused = save_resumption_gates(
            payments, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(True, "EV-PAY-PSI-001"), (True, "EV-PAY-DRIFT-001")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertFalse(reused.allowed)
        self.assertIn("previously used", reused.reason)
        self.assertFalse(payments.resumption_conditions[0].met)
        fresh = save_resumption_gates(
            payments, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(True, "EV-PAY-PSI-002"), (True, "EV-PAY-DRIFT-001")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertTrue(fresh.allowed, fresh.reason)
        self.assertTrue(payments.resumption_conditions[0].met)

    def test_duplicate_gate_refs_and_package_ref_rejected(self):
        models, ledger = build_demo_state(BASE_DATE)
        collections = models["collections_triage"]
        duplicate = save_resumption_gates(
            collections, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(True, "EV-COL-GATE-201"), (True, "EV-COL-GATE-201")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertFalse(duplicate.allowed)
        self.assertIn("duplicates another gate", duplicate.reason)
        package_dup = save_resumption_gates(
            collections, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(True, "EV-COL-GATE-202"), (True, "EV-COL-GATE-203")],
            evidence_refreshed=True, user_reason=REASON,
            evidence_ref="EV-COL-GATE-202", evidence_date=BASE_DATE,
            evidence_owner="Evidence Owner", evidence_expiry=BASE_DATE + timedelta(days=90),
        )
        self.assertFalse(package_dup.allowed)
        self.assertIn("duplicates the fresh evidence package", package_dup.reason)
        # A gate ref used on an allowed save cannot move to another gate.
        opened = save_resumption_gates(
            collections, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(False, "EV-COL-GATE-204"), (False, "")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertTrue(opened.allowed, opened.reason)
        moved = save_resumption_gates(
            collections, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=[(False, ""), (True, "EV-COL-GATE-204")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertFalse(moved.allowed)
        self.assertIn("previously used", moved.reason)

    def test_drift_window_completes_after_clock_without_restart(self):
        models, ledger = build_demo_state(BASE_DATE)
        collections = models["collections_triage"]
        updates = [(True, "EV-COL-GATE-301"), (True, "EV-COL-GATE-302")]
        started = save_resumption_gates(
            collections, ledger, BASE_DATE, "Model Risk Committee",
            gate_updates=updates, evidence_refreshed=True, user_reason=REASON,
            **fresh_evidence("EV-COL-FRESH-301"),
        )
        self.assertFalse(started.allowed)  # window starts, gate stays open
        drift = collections.resumption_conditions[1]
        self.assertEqual(drift.started_on, BASE_DATE)
        self.assertFalse(drift.met)
        # Same inputs after 7 simulated days complete the window. No
        # second window start and no refilling with new refs.
        later = BASE_DATE + timedelta(days=7)
        ev = fresh_evidence("EV-COL-FRESH-301")
        completed = save_resumption_gates(
            collections, ledger, later, "Model Risk Committee",
            gate_updates=updates, evidence_refreshed=True, user_reason=REASON, **ev,
        )
        self.assertTrue(completed.allowed, completed.reason)
        self.assertTrue(all(c.met for c in collections.resumption_conditions))
        self.assertEqual(drift.started_on, BASE_DATE)
        # Opening the drift gate burns its ref. Same ref cannot close it.
        opened = save_resumption_gates(
            collections, ledger, later, "Model Risk Committee",
            gate_updates=[(True, "EV-COL-GATE-301"), (False, "EV-COL-GATE-302")],
            evidence_refreshed=False, user_reason=REASON,
        )
        self.assertTrue(opened.allowed, opened.reason)
        self.assertIsNone(drift.started_on)
        reused = save_resumption_gates(
            collections, ledger, later, "Model Risk Committee",
            gate_updates=updates, evidence_refreshed=False, user_reason=REASON,
        )
        self.assertFalse(reused.allowed)
        self.assertIn("previously used", reused.reason)

    def test_streamlit_reset_and_clock_widget_state_rules(self):
        source = Path("streamlit_app.py").read_text(encoding="utf-8")
        # Reset epoch is monotonic across both epochs, never repeated.
        self.assertIn('int(st.session_state.get("gate_epoch", 0))', source)
        self.assertIn("max(", source)
        # Reset seeds gate checkboxes, refs, and refreshed explicitly.
        self.assertIn('st.session_state[f"gate_met_{model_id}_{idx}_{epoch}"] = cond.met', source)
        self.assertIn('st.session_state[f"gate_ref_{model_id}_{idx}_{epoch}"] = cond.evidence_ref', source)
        self.assertIn('st.session_state[f"refreshed_{model_id}_{epoch}"] = False', source)
        # Clock advance preserves unsaved inputs: no epoch bump in the
        # advance handler except selected-model expiry invalidation.
        advance = source.split("def _advance_clock")[1].split("c1, c2, c3")[0]
        self.assertNotIn("widget_epoch +=", advance)
        self.assertIn('st.session_state.get("selected_model_id") in expired', advance)
        # Gate widgets seed only when absent, so unsaved values survive.
        self.assertIn("def _seed(key: str, value):", source)
        self.assertIn('key=_seed(f"gate_met_{model.model_id}_{idx}_{gate_epoch}", cond.met)', source)
        self.assertIn('key=_seed(f"gate_ref_{model.model_id}_{idx}_{gate_epoch}", cond.evidence_ref)', source)
        self.assertIn('key=_seed(f"reval_ref_{model.model_id}_{st.session_state.gate_epoch}", "")', source)
        # Drift window progress is visible to the user.
        self.assertIn("Ready to save.", source)
