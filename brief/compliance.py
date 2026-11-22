"""Automated compliance screen for text that appears in the brief.

This is a safety net, not a substitute for human review. It flags language that
a SEBI-regulated adviser must avoid in educational material:
  * buy / sell / hold calls, target prices, stock picks
  * promises or predictions of returns
  * named mutual fund houses / schemes (which could read as recommendations)
Run automatically by the test suite against every tip and template.
"""
from __future__ import annotations

import re

_PATTERNS = {
    "buy/sell/hold call": r"\b(buy|sell|hold|accumulate|exit now|book profits?)\b",
    "target / pick": r"\b(target price|price target|targets?|top picks?|stock picks?|multibagger|sure[- ]shot)\b",
    "return promise": r"\b(guarantee[sd]?|assured|risk[- ]free|will (double|triple|grow|earn|give|return|make))\b",
    "specific return figure": r"\b\d+(\.\d+)?\s?% (returns?|cagr|p\.?a\.?|per annum|yield)\b|\breturns? of \d",
    "prediction": r"\b(will rise|will fall|is set to|expected to (rise|fall)|forecast)\b",
    "named fund house": (
        r"\b(sbi|hdfc|icici|axis|kotak|nippon|mirae|parag parikh|ppfas|quant|uti|aditya birla|dsp|tata|"
        r"franklin|motilal|edelweiss|canara robeco|bandhan|pgim|invesco|hsbc|sundaram|lic mf|bajaj finserv|"
        r"whiteoak|baroda bnp|navi|groww|zerodha|samco|union mf|mahindra manulife)\b"
    ),
}

# Phrases that contain a flagged word but are clearly educational warnings.
_ALLOWED_CONTEXTS = [
    r"past performance does not guarantee future results",
]


def screen(text: str) -> list[str]:
    """Return a list of issues found (empty list = passes)."""
    t = text.lower()
    for ok in _ALLOWED_CONTEXTS:
        t = re.sub(ok, "", t)
    return [label for label, pat in _PATTERNS.items() if re.search(pat, t)]
