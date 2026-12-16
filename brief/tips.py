"""Money Tip of the Day: rotation without repeats.

State lives in state/tips_state.json and is committed back to the repo by the
GitHub workflow after each real send, so the history survives between runs.

Rule: walk through tips.json in order (it is arranged so topics alternate),
skipping any tip used in the last `no_repeat_window` sends. With 76 tips and a
60-send window, nothing repeats within 60 trading days.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from brief.config import STATE_PATH, TIPS_PATH

HISTORY_KEEP = 400  # entries kept in the state file (~1.5 years)


@dataclass
class Tip:
    id: int
    topic: str
    text: str


def load_tips(path: Path = TIPS_PATH) -> list[Tip]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    tips = [Tip(int(t["id"]), t.get("topic", ""), t["text"].strip()) for t in data["tips"]]
    ids = [t.id for t in tips]
    if len(ids) != len(set(ids)):
        raise ValueError("tips.json has duplicate ids")
    return tips


def load_state(path: Path = STATE_PATH) -> dict:
    if Path(path).exists():
        return json.loads(Path(path).read_text(encoding="utf-8"))
    return {"history": []}


def save_state(state: dict, path: Path = STATE_PATH) -> None:
    state["history"] = state["history"][-HISTORY_KEEP:]
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")


def choose_tip(tips: list[Tip], state: dict, day: date, window: int = 60) -> Tip:
    """Pick today's tip. Same day => same tip (safe to re-run)."""
    by_id = {t.id: t for t in tips}
    history = state.get("history", [])

    # Re-run on the same day: reuse that day's tip.
    for h in reversed(history):
        if h["date"] == day.isoformat() and h.get("tip_id") in by_id:
            return by_id[h["tip_id"]]

    tipped = [h for h in history if h.get("tip_id") is not None]   # Sunday lessons carry no tip
    recent = {h["tip_id"] for h in tipped[-window:]}
    order = [t.id for t in tips]
    last_id = tipped[-1]["tip_id"] if tipped else None
    start = (order.index(last_id) + 1) if last_id in order else 0

    # Next tip in the cycle that hasn't been used recently.
    for k in range(len(order)):
        tid = order[(start + k) % len(order)]
        if tid not in recent:
            return by_id[tid]

    # Fewer tips than the window (someone deleted tips): fall back to least-recently-used.
    last_used = {h["tip_id"]: i for i, h in enumerate(tipped)}
    return min(tips, key=lambda t: last_used.get(t.id, -1))


def record_tip(state: dict, tip: Tip | None, day: date, kind: str = "daily") -> dict:
    """Mark `day` as sent. tip is None for editions without a tip (Sunday Money Lesson)."""
    history = [h for h in state.get("history", []) if h["date"] != day.isoformat()]
    entry = {"date": day.isoformat(), "tip_id": tip.id if tip else None}
    if kind != "daily":
        entry["kind"] = kind
    history.append(entry)
    return {**state, "history": history}
