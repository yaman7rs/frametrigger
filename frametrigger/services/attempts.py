"""Local log of attempts (what you pressed, and whether the stun got extended).

Lives only on this PC (attempts.jsonl). Used to suggest the best timing.
"""

from __future__ import annotations

import json
import statistics
import uuid

from frametrigger.services import paths

MAX_KEEP = 2000


def load(setup_id: str | None = None) -> list[dict]:
    out = []
    try:
        for line in paths.attempts_file().read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict) and (setup_id is None or rec.get("setup_id") == setup_id):
                out.append(rec)
    except FileNotFoundError:
        pass
    return out


def _write(records: list[dict]) -> None:
    text = "".join(json.dumps(r) + "\n" for r in records[-MAX_KEEP:])
    paths.atomic_write_text(paths.attempts_file(), text)


def add(rec: dict) -> dict:
    rec = dict(rec)
    rec.setdefault("id", uuid.uuid4().hex[:12])
    records = load()
    records.append(rec)
    _write(records)
    return rec


def mark(attempt_id: str, extended: bool | None) -> None:
    records = load()
    for r in records:
        if r.get("id") == attempt_id:
            r["extended"] = extended
    _write(records)


def clear() -> None:
    _write([])


def outcome(rec: dict) -> bool | None:
    """The player's answer wins over the automatic guess."""
    return rec["extended"] if rec.get("extended") is not None else rec.get("extended_guess")


def suggest_lead(setup_id: str) -> dict:
    """From past ring attempts: when (ms before the ring empties) presses worked or failed."""
    recs = [r for r in load(setup_id) if r.get("press_before_end_ms") is not None and outcome(r) is not None]
    ok = sorted(r["press_before_end_ms"] for r in recs if outcome(r))
    bad = sorted(r["press_before_end_ms"] for r in recs if not outcome(r))
    res = {"successes": len(ok), "fails": len(bad), "suggested_lead_ms": None, "window_ms": None}
    if ok:
        res["suggested_lead_ms"] = round(statistics.median(ok))
        res["window_ms"] = (round(min(ok)), round(max(ok)))
    return res
