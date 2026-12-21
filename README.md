# Approval Lifecycle Authority

Copyright (c) 2026 Shreedhar Kala. All rights reserved.

The missing state kernel between engineering signals and governance records. Not a replacement for your GRC tool.

Demo prototype. Sample data only, made up to show the governance concept. No real model, customer, or production data. Not a production tool.

## Governance Framework

- Seven defined states (`PROPOSED` through `RETIRED`) governed by fixed transition rules.
- Precedence for material changes, pause-authority enforcement, and non-overrideable urgency triggers.
- Tamper-evident, SHA-256 hash-chained ledger for transition auditability.
- Focused strictly on the authority kernel and accountability gaps, without GRC tool integration, drift calculation, or real-time telemetry.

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