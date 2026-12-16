"""Rule-based market summary sentence + WhatsApp caption (no AI, no paid APIs).

Wording is picked from several templates per case. The choice is seeded by the
date, so re-running on the same day gives the same sentence, but consecutive
days read differently. All templates describe what happened – never what will.
"""
from __future__ import annotations

import random
from datetime import date

from brief.market import MarketSnapshot, Quote

# ---- Opening clause, by how much Nifty 50 moved -------------------------------
OPENERS: dict[str, list[str]] = {
    "very_strong_up": [
        "A big day for the markets as Nifty 50 surged {pct}",
        "Markets rallied sharply, with Nifty 50 jumping {pct}",
        "Nifty 50 posted one of its stronger sessions, rising {pct}",
        "Broad-based buying lifted Nifty 50 by a sharp {pct}",
    ],
    "strong_up": [
        "Strong day for the markets, with Nifty 50 up {pct}",
        "Markets closed firmly higher as Nifty 50 gained {pct}",
        "A solid session for equities: Nifty 50 rose {pct}",
        "Buyers stayed in control as Nifty 50 advanced {pct}",
    ],
    "mild_up": [
        "Markets ended slightly higher, with Nifty 50 up {pct}",
        "A modest gain for the markets as Nifty 50 added {pct}",
        "Nifty 50 inched up {pct} in a steady session",
        "Markets closed in the green, Nifty 50 rising {pct}",
    ],
    "flat": [
        "Markets ended almost unchanged, with Nifty 50 at {pct}",
        "A quiet, range-bound day: Nifty 50 closed {pct}",
        "Nifty 50 finished nearly flat at {pct}",
        "Markets took a breather, Nifty 50 closing {pct}",
    ],
    "mild_down": [
        "Markets ended slightly lower, with Nifty 50 down {pct}",
        "A mildly weak session as Nifty 50 slipped {pct}",
        "Nifty 50 eased {pct} in a cautious session",
        "Markets closed in the red, Nifty 50 dipping {pct}",
    ],
    "strong_down": [
        "A weak day for the markets, with Nifty 50 down {pct}",
        "Markets closed notably lower as Nifty 50 fell {pct}",
        "Selling pressure pulled Nifty 50 down {pct}",
        "A tough session for equities: Nifty 50 declined {pct}",
    ],
    "very_strong_down": [
        "A sharp fall for the markets as Nifty 50 dropped {pct}",
        "Markets saw heavy selling, with Nifty 50 down {pct}",
        "Nifty 50 had one of its weaker sessions, falling {pct}",
        "A broad decline pulled Nifty 50 down a steep {pct}",
    ],
}

# ---- Sector clause --------------------------------------------------------------
SECTOR_MIXED = [
    "{best} led, while {worst} lagged.",
    "{best} outperformed, while {worst} trailed.",
    "gains were led by {best}, while {worst} lagged most.",
    "{best} were the top performers and {worst} the weakest.",
]
SECTOR_ALL_UP = [
    "every sector closed higher, led by {best}.",
    "all sectors gained, with {best} in front.",
    "the rise was broad-based, led by {best}.",
]
SECTOR_ALL_DOWN = [
    "every sector closed lower, with {worst} falling most.",
    "all sectors slipped, {worst} the hardest hit.",
    "the decline was broad-based, with {worst} the weakest.",
]


# ---- Weekly Wrap (Saturday) openers ------------------------------------------------
WEEKLY_OPENERS: dict[str, list[str]] = {
    "very_strong_up": [
        "A standout week for the markets, with Nifty 50 up {pct}",
        "Markets had one of their stronger weeks: Nifty 50 rose {pct}",
        "A broad weekly rally lifted Nifty 50 by {pct}",
        "Nifty 50 ended a powerful week up {pct}",
    ],
    "strong_up": [
        "A strong week for the markets, with Nifty 50 up {pct}",
        "Markets closed the week firmly higher as Nifty 50 gained {pct}",
        "A solid week for equities: Nifty 50 rose {pct}",
        "Nifty 50 finished the week up a healthy {pct}",
    ],
    "mild_up": [
        "Markets ended the week slightly higher, with Nifty 50 up {pct}",
        "A modestly positive week as Nifty 50 added {pct}",
        "Nifty 50 edged up {pct} over the week",
        "A steady week for markets, Nifty 50 rising {pct}",
    ],
    "flat": [
        "Markets ended the week almost unchanged, with Nifty 50 at {pct}",
        "A range-bound week: Nifty 50 finished {pct}",
        "Nifty 50 ended a quiet week nearly flat at {pct}",
        "Markets moved sideways this week, Nifty 50 closing {pct}",
    ],
    "mild_down": [
        "Markets ended the week slightly lower, with Nifty 50 down {pct}",
        "A mildly weak week as Nifty 50 slipped {pct}",
        "Nifty 50 eased {pct} over the week",
        "A cautious week for markets, Nifty 50 dipping {pct}",
    ],
    "strong_down": [
        "A weak week for the markets, with Nifty 50 down {pct}",
        "Markets closed the week notably lower as Nifty 50 fell {pct}",
        "A tough week for equities: Nifty 50 declined {pct}",
        "Nifty 50 ended the week down {pct}",
    ],
    "very_strong_down": [
        "A difficult week for the markets as Nifty 50 dropped {pct}",
        "Markets saw a sharp weekly decline, with Nifty 50 down {pct}",
        "Nifty 50 had one of its weaker weeks, falling {pct}",
        "A broad weekly decline pulled Nifty 50 down {pct}",
    ],
}


def classify(pct: float, scale: float = 1.0) -> str:
    """scale=2 for weekly moves (a 'strong' week needs twice the move of a strong day)."""
    p = pct / scale
    if p >= 2:
        return "very_strong_up"
    if p >= 1:
        return "strong_up"
    if p >= 0.15:
        return "mild_up"
    if p > -0.15:
        return "flat"
    if p > -1:
        return "mild_down"
    if p > -2:
        return "strong_down"
    return "very_strong_down"


def fmt_pct(pct: float, signed: bool = True) -> str:
    return f"{pct:+.2f}%" if signed else f"{abs(pct):.2f}%"


def _sector_label(q: Quote) -> str:
    """'IT' -> 'IT stocks', 'Metal' -> 'metal stocks' (reads naturally mid-sentence)."""
    name = q.name if q.name.isupper() else q.name.lower()
    return f"{name} stocks"


def build_summary(snap: MarketSnapshot, seed_day: date) -> str:
    rng = random.Random(seed_day.toordinal())
    nifty = snap.nifty
    weekly = snap.period == "week"
    case = classify(nifty.pct, 2.0 if weekly else 1.0)
    signed = case == "flat"  # "closed +0.05%" reads clearer when nearly flat
    opener = rng.choice((WEEKLY_OPENERS if weekly else OPENERS)[case]).format(pct=fmt_pct(nifty.pct, signed=signed))

    if not snap.sectors:
        return opener + "."
    ranked = sorted(snap.sectors, key=lambda q: q.pct, reverse=True)
    best, worst = ranked[0], ranked[-1]
    names = {"best": _sector_label(best), "worst": _sector_label(worst)}
    if worst.pct >= 0:
        clause = rng.choice(SECTOR_ALL_UP)
    elif best.pct <= 0:
        clause = rng.choice(SECTOR_ALL_DOWN)
    else:
        clause = rng.choice(SECTOR_MIXED)
    clause = clause.format(**names)
    return f"{opener}; {clause}"


# ---- Number formatting (Indian digit grouping: 1,00,250.50) ----------------------
def fmt_inr_number(x: float, decimals: int = 2) -> str:
    neg = x < 0
    s = f"{abs(x):.{decimals}f}"
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        whole = ",".join(groups + [tail])
    out = whole + ("." + frac if frac else "")
    return ("-" if neg else "") + out


def fmt_change(x: float) -> str:
    return ("+" if x >= 0 else "−") + fmt_inr_number(abs(x))


# ---- WhatsApp caption (< 40 words) ------------------------------------------------
def build_caption(snap: MarketSnapshot, brief_day: date, firm_name: str) -> str:
    nifty, sensex = snap.indices[0], snap.indices[1]
    caption = (
        f"📊 Daily Market Brief – {brief_day.strftime('%a, %d %b')}. "
        f"Nifty 50 closed at {fmt_inr_number(nifty.close)} ({fmt_pct(nifty.pct)}), "
        f"Sensex at {fmt_inr_number(sensex.close)} ({fmt_pct(sensex.pct)}). "
        f"💡 Today's money tip is in the image. "
        f"For education only, not investment advice. – {firm_name}"
    )
    assert len(caption.split()) < 40, "caption too long"
    return caption


def build_weekly_caption(snap: MarketSnapshot, brief_day: date, firm_name: str) -> str:
    nifty, sensex = snap.indices[0], snap.indices[1]
    caption = (
        f"📊 Weekly Wrap – week ending {snap.as_of.strftime('%a, %d %b')}. "
        f"Nifty 50 at {fmt_inr_number(nifty.close)} ({fmt_pct(nifty.pct)} this week), "
        f"Sensex at {fmt_inr_number(sensex.close)} ({fmt_pct(sensex.pct)}). "
        f"For education only, not investment advice. – {firm_name}"
    )
    assert len(caption.split()) < 40, "caption too long"
    return caption


def build_lesson_caption(title: str, firm_name: str) -> str:
    caption = (f"📘 Sunday Money Lesson: {title}. A one-minute read for the week ahead. "
               f"For education only, not investment advice. – {firm_name}")
    assert len(caption.split()) < 40, "caption too long"
    return caption
