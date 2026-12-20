from __future__ import annotations

import json
from dataclasses import asdict
from datetime import date
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from engine.fixtures import BASE_DATE, build_demo_state
from engine.machine import (
    ROLE_RANKS,
    STATES,
    apply_event,
    approve_proposal,
    enforce_expiry,
)

DISCLAIMER = (
    "Demo prototype. Sample data only, made up to show the governance concept. "
    "No real model, customer, or production data. Not a production tool."
)

UI_DIR = Path(__file__).resolve().parent.parent / "ui"


class AuthorityStore:
    """In-memory demo state for the authority ledger server."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.as_of: date = BASE_DATE
        self.models, self.ledger = build_demo_state(self.as_of)
        self.last_result: dict[str, Any] | None = None
        self._run_expiry_sweep()

    def _run_expiry_sweep(self) -> None:
        for model in self.models.values():
            enforce_expiry(model, self.ledger, self.as_of)

    def portfolio_payload(self) -> dict[str, Any]:
        self._run_expiry_sweep()
        counts = {state: 0 for state in STATES}
        rows = []
        next_deadline = None

        for model in self.models.values():
            counts[model.state] = counts.get(model.state, 0) + 1
            days_left = (
                (model.expiry_date - self.as_of).days
                if model.expiry_date is not None
                else None
            )
            if days_left is not None and model.state in {
                "APPROVED",
                "WATCH",
                "RESTRICTED",
                "SUSPENDED",
            }:
                if next_deadline is None or days_left < next_deadline["days_to_expiry"]:
                    next_deadline = {
                        "model_id": model.model_id,
                        "name": model.name,
                        "days_to_expiry": days_left,
                        "expiry_date": model.expiry_date.isoformat(),
                    }

            rows.append(
                {
                    "model_id": model.model_id,
                    "name": model.name,
                    "owner_role": model.owner_role,
                    "pause_authority": model.pause_authority,
                    "state": model.state,
                    "expiry_date": model.expiry_date.isoformat()
                    if model.expiry_date
                    else None,
                    "days_to_expiry": days_left,
                    "evidence_valid": model.evidence_valid,
                    "evidence_refreshed": model.evidence_refreshed,
                    "open_watch_reason": model.open_watch_reason,
                    "restriction_note": model.restriction_note,
                    "resumption_conditions": [
                        asdict(c) for c in model.resumption_conditions
                    ],
                }
            )

        return {
            "disclaimer": DISCLAIMER,
            "as_of": self.as_of.isoformat(),
            "state_counts": counts,
            "next_deadline": next_deadline,
            "roles": list(ROLE_RANKS.keys()),
            "models": rows,
            "last_result": self.last_result,
        }


STORE = AuthorityStore()


class AuthorityHandler(BaseHTTPRequestHandler):
    def _send_json(self, status_code: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, indent=2).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_html(self, filename: str) -> None:
        file_path = UI_DIR / filename
        if not file_path.exists():
            self._send_json(404, {"error": f"UI file not found: {filename}"})
            return
        body = file_path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length == 0:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw)

    def do_GET(self) -> None:
        path = urlparse(self.path).path

        ui_routes = {
            "/": "portfolio.html",
            "/portfolio": "portfolio.html",
            "/detail": "model_detail.html",
            "/simulator": "simulator.html",
            "/ledger": "ledger.html",
        }
        if path in ui_routes:
            self._send_html(ui_routes[path])
            return

        if path == "/api/portfolio":
            self._send_json(200, STORE.portfolio_payload())
            return

        if path == "/api/ledger":
            STORE._run_expiry_sweep()
            verification = STORE.ledger.verify_chain()
            self._send_json(
                200,
                {
                    "disclaimer": DISCLAIMER,
                    "entries": [e.to_dict() for e in STORE.ledger.entries],
                    "verification": verification,
                },
            )
            return

        self._send_json(404, {"error": f"Unknown route: {path}"})

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        data = self._read_json_body()

        if path == "/api/reset":
            STORE.reset()
            self._send_json(200, STORE.portfolio_payload())
            return

        if path == "/api/clock":
            days = int(data.get("advance_days", 0))
            from datetime import timedelta

            STORE.as_of = STORE.as_of + timedelta(days=days)
            STORE._run_expiry_sweep()
            self._send_json(200, STORE.portfolio_payload())
            return

        if path == "/api/simulate":
            model_id = data.get("model_id", "")
            model = STORE.models.get(model_id)
            if not model:
                self._send_json(404, {"error": f"Model not found: {model_id}"})
                return

            trigger = data.get("trigger", "")
            actor_role = data.get("actor_role", model.pause_authority)
            note = data.get("note", "")
            resume_target = data.get("resume_target", "RESTRICTED")

            result = apply_event(
                model=model,
                ledger=STORE.ledger,
                as_of=STORE.as_of,
                trigger=trigger,
                actor_role=actor_role,
                note=note,
                resume_target=resume_target,
            )
            STORE.last_result = asdict(result)
            self._send_json(200, {"result": STORE.last_result, "portfolio": STORE.portfolio_payload()})
            return

        if path == "/api/conditions":
            model_id = data.get("model_id", "")
            model = STORE.models.get(model_id)
            if not model:
                self._send_json(404, {"error": f"Model not found: {model_id}"})
                return

            met_flags = data.get("conditions_met", [])
            for idx, cond in enumerate(model.resumption_conditions):
                if idx < len(met_flags):
                    cond.met = bool(met_flags[idx])
            if "evidence_refreshed" in data:
                model.evidence_refreshed = bool(data["evidence_refreshed"])
            self._send_json(200, STORE.portfolio_payload())
            return

        if path == "/api/approve":
            model_id = data.get("model_id", "")
            model = STORE.models.get(model_id)
            if not model:
                self._send_json(404, {"error": f"Model not found: {model_id}"})
                return

            expiry_raw = data.get("expiry_date")
            expiry_date = date.fromisoformat(expiry_raw) if expiry_raw else None
            pause_authority = data.get("pause_authority")
            evidence_complete = bool(data.get("evidence_complete", False))
            actor_role = data.get("actor_role", "Chief Risk Officer")

            result = approve_proposal(
                model=model,
                ledger=STORE.ledger,
                as_of=STORE.as_of,
                actor_role=actor_role,
                expiry_date=expiry_date,
                pause_authority=pause_authority,
                evidence_complete=evidence_complete,
            )
            STORE.last_result = asdict(result)
            self._send_json(200, {"result": STORE.last_result, "portfolio": STORE.portfolio_payload()})
            return

        if path == "/api/ledger/verify":
            verification = STORE.ledger.verify_chain()
            self._send_json(200, verification)
            return

        if path == "/api/ledger/tamper":
            entry_index = int(data.get("entry_index", 1))
            changed = STORE.ledger.flip_byte_in_entry(entry_index)
            verification = STORE.ledger.verify_chain()
            self._send_json(
                200,
                {
                    "tampered": changed,
                    "entry_index": entry_index,
                    "verification": verification,
                },
            )
            return

        self._send_json(404, {"error": f"Unknown route: {path}"})

    def log_message(self, format: str, *args: Any) -> None:
        return


def run_server(host: str = "127.0.0.1", port: int = 8000) -> None:
    server = ThreadingHTTPServer((host, port), AuthorityHandler)
    print(f"Approval Lifecycle Authority running at http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()