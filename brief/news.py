"""Top Indian market headlines from free RSS feeds.

Three jobs:
  1. Fetch (any failure -> that feed is skipped; total failure -> no headlines, never a crash).
  2. COMPLIANCE FILTER: drop anything that reads like a stock tip, target, prediction,
     IPO pitch, or advice. Only market-wide, factual news survives.
  3. Shorten to plain English, under 12 words.
"""
from __future__ import annotations

import calendar
import html
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

log = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"
)


@dataclass
class Headline:
    text: str
    source: str


# ----------------------------------------------------------------------
# Compliance filter
# ----------------------------------------------------------------------
# Any of these words/phrases => headline rejected. Deliberately strict: this goes to
# clients of a SEBI-regulated firm, so we prefer showing fewer headlines over a risky one.
_REJECT = [
    # buy/sell/hold calls, targets, picks
    r"\bbuys?\b", r"\bsells?\b", r"\bhold\b", r"\bideas?\b", r"\btargets?\b", r"\bupside\b", r"\bdownside\b",
    r"\bpicks?\b", r"\brecommend", r"\baccumulate\b", r"\bstop[- ]?loss\b", r"\bmultibagger",
    r"\bportfolio\b", r"\brating\b", r"\bupgrade", r"\bdowngrade", r"\bbrokerage",
    r"\bstocks? to\b", r"\bshares? to\b", r"\bbet\b", r"\btrades?\b", r"\bstrategy\b",
    r"\bdo you own\b", r"\bshould you\b", r"\bwhat to do\b", r"\bpenny\b", r"\bbullish\b", r"\bbearish\b",
    r"\bsupport\b", r"\bresistance\b", r"\bchart", r"\btechnical", r"\bf&o\b", r"\boptions?\b",
    # predictions / outlook
    r"\bwill\b", r"\bcould\b", r"\bmay\b", r"\bmight\b", r"\blikely\b", r"\bexpected\b", r"\bset to\b",
    r"\boutlook\b", r"\bahead\b", r"\bweek ahead\b", r"\bforecast", r"\bpredict", r"\beyes\b",
    r"\bin sight\b", r"\bwatch\b", r"\btriggers?\b", r"\bwhy\b", r"\bhow to\b", r"\?",
    r"\blooks? set\b", r"\bpoised\b", r"\bto (steer|drive|guide|decide|dictate|move|lift|weigh)\b",
    # single-company / stock-specific stories (naming companies could read as a recommendation)
    r"\bshares? (jump|surge|soar|rally|rise|fall|slump|tank|drop|gain|climb|plunge|zoom|crash)",
    r"\bstocks? (jump|surge|soar|rally|rise|fall|slump|tank|drop|gain|climb|plunge|zoom|crash)",
    r"[A-Z][A-Za-z]+, [A-Z][A-Za-z]+,", r"\bq[1-4]\b", r"\bresults?\b", r"\bprofit\b", r"\brevenue\b",
    # products / promotions we must not appear to endorse
    r"\bipo\b", r"\bgmp\b", r"\bsubscri", r"\bnfo\b", r"\bcrypto", r"\bbitcoin", r"\bmemecoin",
    r"\bdividend", r"\bbuyback", r"\bbonus\b", r"\bsplit\b", r"\bex-date\b",
    # opinion pieces / columns / promos
    r"\bopinion\b", r"\bcolumn\b", r"\bpodcast\b", r"\bwebinar\b", r"\bexplained\b", r"\blive\b",
    r"\bsays\b", r"\baccording to\b", r"\banalysts?\b", r"\bexperts?\b", r"\|",
]
_REJECT_RE = re.compile("|".join(_REJECT), re.IGNORECASE)

# Must mention something India-market-wide (keeps out foreign and single-company stories).
_REQUIRE_RE = re.compile(
    r"\b(sensex|nifty|d-?street|dalal street|indian (stock |equity )?markets?|indian shares|"
    r"indian equities|rupee|rbi|sebi|fpis?|fiis?|diis?|india'?s|nse|bse|gst|gdp|inflation|cpi|wpi|"
    r"repo rate|forex reserves|foreign investors|domestic investors)\b",
    re.IGNORECASE,
)

# Index levels/points/% in a headline can contradict our verified numbers (different time
# of day) – the cards already show the exact figures, so skip those headlines.
_INDEX_WITH_NUMBER_RE = re.compile(r"(sensex|nifty|market|d-?street).*\d|\d.*(sensex|nifty|market|d-?street)", re.I)


def is_compliant(text: str) -> bool:
    if _REJECT_RE.search(text):
        return False
    if not _REQUIRE_RE.search(text):
        return False
    if _INDEX_WITH_NUMBER_RE.search(text):
        return False
    return True


# ----------------------------------------------------------------------
# Plain-English shortening
# ----------------------------------------------------------------------
_REPLACEMENTS = [
    (r"\bFPIs\b", "foreign investors"), (r"\bFPI\b", "foreign investor"),
    (r"\bFIIs\b", "foreign investors"), (r"\bFII\b", "foreign investor"),
    (r"\bDIIs\b", "domestic institutions"), (r"\bD-?Street\b", "stock market"),
    (r"\bDalal Street\b", "stock market"), (r"\bbourses\b", "stock exchanges"),
    (r"\bSebi\b", "SEBI"), (r"\bRs\.?\s?", "₹"), (r"\bINR\s?", "₹"), (r"\bbps\b", "basis points"),
    (r"\bmn\b", "million"), (r"\bbn\b", "billion"), (r"\bcr\b", "crore"),
    (r"(\d+(?:\.\d+)?)\s?/\s?USD", r"\1 per dollar"), (r"\s*&\s*", " & "),
]
# Natural places to cut a long headline (we keep the part before them).
_CLAUSE_BREAKS = [r":\s", r";\s", r"\s[–—-]\s", r",\s", r"\samid\s", r"\sas\s", r"\safter\s", r"\swhile\s", r"\son\s"]


MIN_WORDS = 5


def _word_count(s: str) -> int:
    return len(s.split())


def shorten(text: str, max_words: int = 11) -> str | None:
    """Clean a headline and fit it within max_words. Returns None if it can't be done neatly."""
    t = html.unescape(text)
    t = re.sub(r"\s+", " ", t).strip()
    t = re.sub(r"\s*\([^)]*\)", "", t)          # drop parentheticals
    t = re.sub(r"\s[-|–—]\s(check|details|read|know|see|full)\b.*$", "", t, flags=re.I)  # "– Check details"
    t = re.sub(r"\s[-|]\s[A-Z][\w .]+$", "", t)  # drop trailing " - Source Name"
    t = t.replace("’", "'").replace("‘", "'").strip(" .")
    for pat, rep in _REPLACEMENTS:
        t = re.sub(pat, rep, t)
    t = re.sub(r"\s+", " ", t).strip(" ,.;:")

    if _word_count(t) <= max_words:
        return _tidy(t)
    # "Short label: the real news…" -> keep the part after the colon if it can stand alone.
    if ": " in t:
        head, tail = t.split(": ", 1)
        if _word_count(head) <= 6:
            short_tail = shorten(tail, max_words)
            if short_tail:
                return short_tail
    # Otherwise cut at the natural clause break that keeps the longest meaningful phrase.
    best = None
    for pat in _CLAUSE_BREAKS:
        for m in re.finditer(pat, t):
            head = t[: m.start()].strip(" ,;:")
            if ":" in head and _word_count(head.split(":")[-1]) < 3:
                continue  # would end on a dangling fragment like "…next week: NSE"
            if MIN_WORDS <= _word_count(head) <= max_words and (best is None or _word_count(head) > _word_count(best)):
                best = head
    return _tidy(best) if best else None


def _tidy(t: str) -> str:
    t = t.strip(" ,;:-")
    return t[:1].upper() + t[1:]


def _similar(a: str, b: str) -> bool:
    wa = {w for w in re.findall(r"[a-z]{4,}", a.lower())}
    wb = {w for w in re.findall(r"[a-z]{4,}", b.lower())}
    if not wa or not wb:
        return False
    return len(wa & wb) / min(len(wa), len(wb)) >= 0.5


# ----------------------------------------------------------------------
# Fetching
# ----------------------------------------------------------------------
def _fetch_feed(url: str, timeout: float = 15):
    import feedparser
    import requests

    resp = requests.get(url, headers={"User-Agent": USER_AGENT, "Accept": "application/rss+xml,application/xml,*/*"},
                        timeout=timeout)
    resp.raise_for_status()
    return feedparser.parse(resp.content).entries


def select_headlines(entries_by_source: dict[str, list], cfg: dict[str, Any], now_ts: float) -> list[Headline]:
    """Pure function (testable): filter + shorten + dedupe + round-robin across sources."""
    ncfg = cfg["news"]
    max_age = float(ncfg.get("max_age_hours", 24)) * 3600
    max_words = int(ncfg.get("max_words", 11))
    limit = int(ncfg.get("max_headlines", 3))

    per_source: dict[str, list[tuple[float, Headline]]] = {}
    rejected = 0
    for source, entries in entries_by_source.items():
        for e in entries:
            title = (e.get("title") or "").strip()
            published = e.get("published_parsed") or e.get("updated_parsed")
            if not title or not published:
                continue
            age = now_ts - calendar.timegm(published)
            if age < -3600 or age > max_age:   # stale (or bogus future dates)
                continue
            if not is_compliant(html.unescape(title)):
                rejected += 1
                continue
            short = shorten(title, max_words)
            if not short or not is_compliant(short):
                continue
            per_source.setdefault(source, []).append((age, Headline(short, source)))
    log.info("Headlines: %d rejected by compliance filter", rejected)

    # Newest first within each source, then take one per source in turn for variety.
    queues = [sorted(v, key=lambda x: x[0]) for v in per_source.values()]
    chosen: list[Headline] = []
    while len(chosen) < limit and any(queues):
        for q in queues:
            while q:
                _, h = q.pop(0)
                if not any(_similar(h.text, c.text) for c in chosen):
                    chosen.append(h)
                    break
            if len(chosen) >= limit:
                break
    return chosen


def fetch_headlines(cfg: dict[str, Any], simulate_failure: bool = False) -> list[Headline]:
    """Never raises. Returns [] if every feed fails."""
    ncfg = cfg.get("news", {})
    if not ncfg.get("enabled", True):
        return []
    if simulate_failure:
        log.warning("Headlines: simulated RSS failure – skipping headlines")
        return []
    entries_by_source: dict[str, list] = {}
    for feed in ncfg.get("feeds", []):
        try:
            entries = _fetch_feed(feed["url"])
            entries_by_source.setdefault(feed["source"], []).extend(entries)
            log.info("RSS %-18s %d entries", feed["source"], len(entries))
        except Exception as exc:  # noqa: BLE001
            log.warning("RSS %s failed: %s", feed["source"], exc)
    try:
        chosen = select_headlines(entries_by_source, cfg, time.time())
    except Exception as exc:  # noqa: BLE001
        log.warning("Headline selection failed: %s", exc)
        return []
    for h in chosen:
        log.info("Headline [%s]: %s", h.source, h.text)
    if not chosen:
        log.info("No suitable headlines today – the section will be hidden")
    return chosen
