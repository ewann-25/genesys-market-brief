"""Sunday Money Lesson: one educational lesson card per Sunday (chosen by Dad, Dec 2026).

Lessons live in lessons.json and are shown in order, one per Sunday, starting from
`start_sunday`, then repeating. No state is needed: the date decides the lesson.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from PIL import Image

from brief.config import ROOT
from brief.render import BOTTOM, CW, H, M, TOP, W, Painter, check_layout, mix, sec_footer

LESSONS_PATH = ROOT / "lessons.json"


@dataclass
class Lesson:
    id: int
    title: str
    intro: str
    points: list[str]
    example: str


def load_lessons(path: Path = LESSONS_PATH) -> tuple[list[Lesson], date]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    lessons = [Lesson(int(x["id"]), x["title"], x["intro"], list(x["points"]), x["example"]) for x in data["lessons"]]
    return lessons, date.fromisoformat(data["start_sunday"])


def lesson_for(day: date, lessons: list[Lesson], start: date) -> tuple[Lesson, Lesson, int]:
    """(this Sunday's lesson, next Sunday's lesson, lesson number counting from 1)."""
    k = max(0, (day - start).days // 7)
    return lessons[k % len(lessons)], lessons[(k + 1) % len(lessons)], k + 1


def _body(p: Painter, lesson: Lesson, number: int, y0: float, k: float = 1.0) -> float:
    """Draws the lesson starting at y0 at text scale k and returns its height (drawn twice: once to measure)."""
    white = (*p.c["text"], 255)
    y = y0 + 34 * k
    tag = f"LESSON {number}"
    f = p.font("bold", 20 * k)
    tw = p.width(tag, f, 2)
    p.rrect((M, y - 32 * k, M + tw + 44 * k, y + 14 * k), 23 * k, fill=(*p.c["accent"], 255))
    p.text(M + 22 * k, y - 1 * k, tag, f, (*p.c["bg_top"], 255), tracking=2)
    y += 22 * k
    ft = p.font("d_bold", 56 * k)
    for ln in p.wrap(lesson.title, ft, CW):
        y += 66 * k
        p.text(M, y, ln, ft, white)
    y += 18 * k
    fi = p.font("medium", 28 * k)
    for ln in p.wrap(lesson.intro, fi, CW):
        y += 40 * k
        p.text(M, y, ln, fi, (226, 234, 242, 255))
    y += 34 * k
    fp = p.font("semibold", 26 * k)
    r = 21 * k
    for i, pt in enumerate(lesson.points, 1):
        lines = p.wrap(pt, fp, CW - 66 * k)
        p.circle(M + r, y + r, r, fill=(*p.c["accent"], 255))
        p.text(M + r, y + 30 * k, str(i), p.font("bold", 22 * k), (*p.c["bg_top"], 255), anchor="m")
        for j, ln in enumerate(lines):
            p.text(M + 62 * k, y + 31 * k + j * 36 * k, ln, fp, white)
        y += max(46 * k, 36 * k * len(lines) + 10 * k) + 12 * k
    y += 14 * k
    fe = p.font("semibold", 26 * k)
    lines = p.wrap(lesson.example, fe, CW - 80)
    bh = (78 + len(lines) * 38) * k
    p.gradient_rrect((M, y, W - M, y + bh), 26, (236, 252, 245), (224, 246, 247), edge=p.c["accent"], edge_w=8)
    col = (*mix(p.c["accent2"], (0, 0, 0), 0.42), 255)
    p.text(M + 40, y + 42 * k, "IN PRACTICE", p.font("bold", 18 * k), col, tracking=1.8)
    for i, ln in enumerate(lines):
        p.text(M + 40, y + 82 * k + i * 38 * k, ln, fe, (*p.c["bg_top"], 255))
    return y + bh - y0


def render_lesson(cfg: dict[str, Any], lesson: Lesson, next_lesson: Lesson, number: int, day: date) -> Image.Image:
    p = Painter(cfg)
    p.background()
    # header (same structure as the brief)
    p.logo(M, TOP, 76)
    tx = M + 98
    p.text(tx, TOP + 27, cfg["firm"]["name"].upper(), p.font("semibold", 18), (*p.c["accent"], 255), tracking=2.2)
    p.text(tx, TOP + 71, "Sunday Money Lesson", p.fit_font("Sunday Money Lesson", "d_bold", 46, 560),
           (*p.c["text"], 255))
    p.text(W - M, TOP + 27, day.strftime("%A"), p.font("medium", 21), (*p.c["muted"], 255), anchor="r")
    p.text(W - M, TOP + 69, f"{day.day} {day.strftime('%b %Y')}", p.font("d_semibold", 32), (*p.c["text"], 255),
           anchor="r")
    p.line([(M, TOP + 96), (W - M, TOP + 96)], fill=(255, 255, 255, 28), width=1)

    footer_ctx = SimpleNamespace(headlines=[], data_line="")
    footer_h = sec_footer(p, 0, footer_ctx, False)
    footer_top = H - BOTTOM - footer_h
    next_y = footer_top - 26                       # "Next Sunday: …" line sits just above the footer
    top, bottom = TOP + 126, next_y - 40
    # Largest text size that fits (short lessons get bigger text instead of empty space).
    room = bottom - top
    for k in (1.3, 1.22, 1.15, 1.08, 1.0, 0.94):
        h = _body(Painter(cfg), lesson, number, 0, k)   # measure on a scratch canvas
        if h <= room * (0.9 if k > 1 else 1.0):
            break
    else:
        raise ValueError(f"Lesson {lesson.id} is too long for the card ({h:.0f}px > {room:.0f}px)")
    y0 = top + (room - h) / 2
    _body(p, lesson, number, y0, k)
    p.sections.append(("lesson", (M, y0, W - M, y0 + h)))
    p.text(M, next_y, f"Next Sunday: {next_lesson.title}", p.fit_font(f"Next Sunday: {next_lesson.title}",
           "semibold", 22, CW), (*p.c["accent"], 255))
    sec_footer(p, footer_top, footer_ctx, True)
    p.sections.append(("footer", (M, footer_top, W - M, footer_top + footer_h)))
    check_layout(p)
    return p.final()
