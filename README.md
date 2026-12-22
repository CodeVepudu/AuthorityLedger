# Approval Lifecycle Authority

Copyright (c) 2026 Sreedhar Kala. All rights reserved.

Approval lifecycle demo with sample data. Not a replacement for your GRC tool.

Demo only. Sample data. Role is simulated. No login. Identity is not verified.
Hash chain detects edits to hashed records. It does not prove identity or authority.
Not a production tool and not a compliance claim.

## Governance Framework

- Seven defined states (`PROPOSED` through `RETIRED`) governed by fixed transition rules.
- Precedence for material changes, pause-authority enforcement, and non-overrideable urgency triggers.
- Tamper-evident, SHA-256 hash-chained ledger for transition auditability.
- Full APPROVED requires all gates met, fresh evidence with ref format, date, owner, and future expiry, valid delegation, and a recorded reason.
- Vendor, material, drift, incident, and out of scope changes invalidate evidence and gates and record old to new version.
- Focused strictly on the authority kernel and accountability gaps, without GRC tool integration, drift calculation, or real time telemetry.

## Repository Structure

```text
AuthorityLedger/
├── specs/
│   ├── states.md
│   └── transition_table.json
├── engine/
│   ├── fixtures.py
│   ├── ledger.py
│   └── machine.py
├── api/
│   └── server.py
├── ui/
│   ├── portfolio.html
│   ├── model_detail.html
│   ├── simulator.html
│   └── ledger.html
├── tests/
│   └── test_authority_rules.py
├── streamlit_app.py
├── requirements.txt
└── README.md

## Live Demo

https://approvallifecycleledger.streamlit.app/