# Approval Lifecycle Authority
Copyright (c) 2026 Shreedhar Kala. All rights reserved.
The missing state kernel between engineering signals and governance records. Not a replacement for your GRC tool.

Demo prototype. Sample data only, made up to show the governance concept. No real model, customer, or production data. Not a production tool.

## Core idea

Metrics are inputs. Authority is the product. An approval is a state that can expire, be restricted, or be suspended. Every transition is rule-driven, owned by a named role, and recorded in an append-only, SHA-256 hash-chained ledger.

## Repository layout

- `specs/`: state definitions, precedence rules, and transition table
- `engine/`: hash-chained ledger, state machine guards, and deterministic sample fixtures
- `api/`: standard library HTTP and JSON server
- `ui/`: four HTML screens (Portfolio, Model detail, Transition simulator, Ledger)
- `tests/`: unit tests for precedence, expiry, urgency refusal, no self-clearance, and tampering
- `streamlit_app.py`: thin Streamlit wrapper reusing `engine/`

## Run locally

Tests:

```powershell
py -m unittest discover -s tests -v