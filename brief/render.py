"""Renders the 1080 x 1350 Daily Market Brief image.

How it works
------------
* Everything is laid out in "design pixels" on a 1080 x 1350 grid, but drawn at
  2x resolution (SS = 2) and then downsampled. That gives smooth, anti-aliased
  shapes – Pillow's own shape drawing is not anti-aliased.
* The page is a vertical stack of sections. Each section function can either
  MEASURE itself (draw=False) or DRAW itself (draw=True). We measure first, then
  share out the spare space, so nothing ever overflows or overlaps – whether
  there are 0 or 3 headlines and whether the tip is short or long.
* The trend line + gradient fill is drawn with matplotlib; labels are drawn with
  Pillow so all text uses the same bundled Inter font.
"""
from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from datetime import date
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from matplotlib.patches import Polygon as MplPolygon  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from brief.config import FONTS_DIR  # noqa: E402
from brief.market import MarketSnapshot, Quote  # noqa: E402
from brief.news import Headline  # noqa: E402
from brief.summary import fmt_change, fmt_inr_number  # noqa: E402
from brief.tips import Tip  # noqa: E402

log = logging.getLogger(__name__)

W, H = 1080, 1350          # final image size
SS = 2                     # supersampling factor
M = 60                     # left/right page margin
CW = W - 2 * M             # content width
TOP = 44                   # top margin
BOTTOM = 34                # bottom margin

FONT_FILES = {
    "regular": "Inter-Regular.ttf",
    "medium": "Inter-Medium.ttf",
    "semibold": "Inter-SemiBold.ttf",
    "bold": "Inter-Bold.ttf",
    "d_semibold": "InterDisplay-SemiBold.ttf",
    "d_bold": "InterDisplay-Bold.ttf",
    "d_xbold": "InterDisplay-ExtraBold.ttf",
}

DISCLAIMER = (
    "For educational purposes only. Not investment advice. Mutual fund investments are "
    "subject to market risks; read all scheme-related documents carefully."
)


class LayoutError(Exception):
    pass


# ----------------------------------------------------------------------
# Colour helpers
# ----------------------------------------------------------------------
def hex_rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def rgba(h: str | tuple, a: int = 255) -> tuple[int, int, int, int]:
    rgb = hex_rgb(h) if isinstance(h, str) else h[:3]
    return (*rgb, a)


def mix(c1: tuple, c2: tuple, t: float) -> tuple[int, ...]:
    t = max(0.0, min(1.0, t))
    return tuple(int(round(a + (b - a) * t)) for a, b in zip(c1, c2))


# ----------------------------------------------------------------------
# Content passed to the renderer
# ----------------------------------------------------------------------
@dataclass
class BriefContent:
    brief_date: date
    snapshot: MarketSnapshot
    summary: str
    tip: Tip
    headlines: list[Headline] = field(default_factory=list)
    closed_note: str | None = None      # e.g. "Markets were closed on Tue, 24 Nov (Guru Nanak Jayanti)"
    edition: str = "daily"              # "daily" or "weekly" (Saturday Weekly Wrap)

    @property
    def weekly(self) -> bool:
        return self.edition == "weekly"


# ----------------------------------------------------------------------
# Low-level painter (all coordinates in design pixels)
# ----------------------------------------------------------------------
class Painter:
    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        b = cfg["brand"]
        self.c = {
            "bg_top": hex_rgb(b["bg_top"]), "bg_bottom": hex_rgb(b["bg_bottom"]),
            "accent": hex_rgb(b["accent"]), "accent2": hex_rgb(b["accent_2"]),
            "up": hex_rgb(b["up"]), "down": hex_rgb(b["down"]),
            "text": hex_rgb(b["text"]), "muted": hex_rgb(b["muted"]),
        }
        self.img = Image.new("RGB", (W * SS, H * SS), (0, 0, 0))  # RGB canvas => RGBA fills BLEND
        self.d = ImageDraw.Draw(self.img, "RGBA")
        self._fonts: dict[tuple[str, float], ImageFont.FreeTypeFont] = {}
        self.text_boxes: list[tuple[str, tuple[float, float, float, float]]] = []
        self.sections: list[tuple[str, tuple[float, float, float, float]]] = []

    # --- fonts & text -------------------------------------------------
    def font(self, weight: str, size: float) -> ImageFont.FreeTypeFont:
        key = (weight, size)
        if key not in self._fonts:
            self._fonts[key] = ImageFont.truetype(str(FONTS_DIR / FONT_FILES[weight]), int(round(size * SS)))
        return self._fonts[key]

    def width(self, text: str, font, tracking: float = 0) -> float:
        if not tracking:
            return self.d.textlength(text, font=font) / SS
        return sum(self.d.textlength(ch, font=font) / SS + tracking for ch in text) - tracking

    def text(self, x: float, baseline: float, text: str, font, fill, anchor: str = "l",
             tracking: float = 0, draw: bool = True) -> float:
        """Draw text on a baseline. anchor: l / m / r (horizontal). Returns width."""
        w = self.width(text, font, tracking)
        if anchor == "m":
            x -= w / 2
        elif anchor == "r":
            x -= w
        if draw:
            fill = fill if len(fill) == 4 else (*fill, 255)
            if tracking:
                cx = x
                for ch in text:
                    self.d.text((cx * SS, baseline * SS), ch, font=font, fill=fill, anchor="ls")
                    cx += self.d.textlength(ch, font=font) / SS + tracking
            else:
                self.d.text((x * SS, baseline * SS), text, font=font, fill=fill, anchor="ls")
            asc, desc = font.getmetrics()
            self.text_boxes.append((text, (x, baseline - asc / SS, x + w, baseline + desc / SS)))
        return w

    def wrap(self, text: str, font, max_width: float) -> list[str]:
        words, lines, cur = text.split(), [], ""
        for w in words:
            trial = f"{cur} {w}".strip()
            if self.width(trial, font) <= max_width or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        return lines

    def fit_font(self, text: str, weight: str, size: float, max_width: float, min_size: float = 10) -> Any:
        while size > min_size and self.width(text, self.font(weight, size)) > max_width:
            size -= 1
        return self.font(weight, size)

    # --- shapes -------------------------------------------------------
    @staticmethod
    def _s(box):
        return [v * SS for v in box]

    def rrect(self, box, r: float, fill=None, outline=None, width: float = 1):
        self.d.rounded_rectangle(self._s(box), radius=r * SS, fill=fill, outline=outline,
                                 width=max(1, int(round(width * SS))))

    def circle(self, cx: float, cy: float, r: float, fill=None, outline=None, width: float = 1):
        self.d.ellipse(self._s((cx - r, cy - r, cx + r, cy + r)), fill=fill, outline=outline,
                       width=max(1, int(round(width * SS))))

    def line(self, pts, fill, width: float = 1):
        self.d.line([(x * SS, y * SS) for x, y in pts], fill=fill, width=max(1, int(round(width * SS))),
                    joint="curve")

    def triangle(self, cx: float, cy: float, size: float, up: bool, fill):
        h = size * 0.86
        if up:
            pts = [(cx, cy - h / 2), (cx + size / 2, cy + h / 2), (cx - size / 2, cy + h / 2)]
        else:
            pts = [(cx, cy + h / 2), (cx + size / 2, cy - h / 2), (cx - size / 2, cy - h / 2)]
        self.d.polygon([(x * SS, y * SS) for x, y in pts], fill=fill)

    def gradient_rrect(self, box, r: float, c1, c2, horizontal: bool = True, edge=None, edge_w: float = 0):
        x0, y0, x1, y1 = [int(round(v * SS)) for v in box]
        w, h = x1 - x0, y1 - y0
        t = np.linspace(0, 1, w if horizontal else h)
        a, b = np.array(c1, float), np.array(c2, float)
        ramp = (a[None, :] + (b - a)[None, :] * t[:, None]).astype(np.uint8)
        arr = np.broadcast_to(ramp[None, :, :], (h, w, 3)) if horizontal else np.broadcast_to(ramp[:, None, :], (h, w, 3))
        arr = np.ascontiguousarray(arr)
        if edge is not None and edge_w:
            arr = arr.copy()
            arr[:, : int(edge_w * SS)] = edge[:3]   # brand edge, clipped to the rounded shape below
        grad = Image.fromarray(arr, "RGB")
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, w - 1, h - 1], radius=int(r * SS), fill=255)
        self.img.paste(grad, (x0, y0), mask)

    # --- page background ----------------------------------------------
    def background(self):
        w, h = W * SS, H * SS
        yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
        # Diagonal navy -> teal gradient.
        t = np.clip((yy / h) * 0.85 + (xx / w) * 0.15, 0, 1)[..., None]
        top, bot = np.array(self.c["bg_top"], np.float32), np.array(self.c["bg_bottom"], np.float32)
        rgb = top + (bot - top) * t
        # Soft teal glow behind the header (top-right) and green glow at bottom-left.
        for (gx, gy, rad, col, strength) in (
            (0.92, 0.02, 0.55, self.c["accent2"], 0.22),
            (0.05, 1.00, 0.60, self.c["accent"], 0.10),
        ):
            dist = np.sqrt(((xx / w - gx) * (w / h)) ** 2 + (yy / h - gy) ** 2)
            g = (np.clip(1 - dist / rad, 0, 1) ** 2 * strength)[..., None]
            rgb = rgb + (np.array(col, np.float32) - rgb) * g
        self.img = Image.fromarray(rgb.astype(np.uint8), "RGB")
        self.d = ImageDraw.Draw(self.img, "RGBA")
        self._motif()

    def _motif(self):
        """Faint rising-arrow motif in the top-right corner (brand watermark)."""
        pts = [(590, 128), (668, 86), (730, 106), (812, 50), (872, 66), (958, 14)]
        col = (*self.c["accent"], 42)
        self.line(pts, fill=col, width=2.5)
        for x, y in pts[1:-1]:
            self.circle(x, y, 4.5, fill=col)
        # arrow head on the last segment
        (x1, y1), (x2, y2) = pts[-2], pts[-1]
        ang = np.arctan2(y2 - y1, x2 - x1)
        L, Wd = 18, 9
        bx, by = x2 - L * np.cos(ang), y2 - L * np.sin(ang)
        nx, ny = -np.sin(ang) * Wd, np.cos(ang) * Wd
        self.d.polygon([(x2 * SS, y2 * SS), ((bx + nx) * SS, (by + ny) * SS), ((bx - nx) * SS, (by - ny) * SS)],
                       fill=col)

    # --- brand mark ---------------------------------------------------
    def logo(self, x: float, y: float, size: float):
        self.gradient_rrect((x, y, x + size, y + size), size * 0.27, self.c["accent2"], self.c["accent"])
        s = size / 76
        pts = [(x + 17 * s, y + 54 * s), (x + 31 * s, y + 39 * s), (x + 41 * s, y + 47 * s), (x + 57 * s, y + 27 * s)]
        self.line(pts, fill=(255, 255, 255, 255), width=6.5 * s)
        # arrow head at the last point, pointing up-right
        hx, hy = x + 60 * s, y + 23 * s
        head = [(hx + 2 * s, hy - 2 * s), (hx - 13 * s, hy + 0 * s), (hx + 0 * s, hy + 13 * s)]
        self.d.polygon([(px * SS, py * SS) for px, py in head], fill=(255, 255, 255, 255))

    def bulb_icon(self, cx: float, cy: float, r: float, bg=(255, 255, 255, 40), ink=(255, 255, 255, 255),
                  glass=(253, 224, 71, 255)):
        """Light-bulb icon (stands in for the 💡 emoji, which fonts can't render reliably)."""
        self.circle(cx, cy, r, fill=bg)
        s = r / 30
        self.circle(cx, cy - 5 * s, 11.5 * s, fill=glass)
        self.d.polygon([((cx - 7 * s) * SS, (cy + 2 * s) * SS), ((cx + 7 * s) * SS, (cy + 2 * s) * SS),
                        ((cx + 5 * s) * SS, (cy + 9 * s) * SS), ((cx - 5 * s) * SS, (cy + 9 * s) * SS)], fill=glass)
        self.rrect((cx - 5.5 * s, cy + 10 * s, cx + 5.5 * s, cy + 13.5 * s), 1.5 * s, fill=ink)
        self.rrect((cx - 4.5 * s, cy + 15 * s, cx + 4.5 * s, cy + 18.5 * s), 1.5 * s, fill=ink)
        for ang in (-150, -110, -70, -30):
            a = np.deg2rad(ang)
            r1, r2 = 15.5 * s, 20 * s
            ox, oy = cx, cy - 5 * s
            self.line([(ox + r1 * np.cos(a), oy + r1 * np.sin(a)), (ox + r2 * np.cos(a), oy + r2 * np.sin(a))],
                      fill=glass, width=2.4 * s)

    def final(self) -> Image.Image:
        return self.img.resize((W, H), Image.LANCZOS)


# ----------------------------------------------------------------------
# Matplotlib trend line
# ----------------------------------------------------------------------
def _trend_png(values: list[float], w: float, h: float, xlim, ylim, color: tuple) -> Image.Image:
    fig = plt.figure(figsize=(w * SS / 100, h * SS / 100), dpi=100)
    fig.patch.set_alpha(0)
    ax = fig.add_axes((0, 0, 1, 1))
    ax.set_axis_off()
    ax.set_xlim(*xlim)
    ax.set_ylim(*ylim)
    xs = np.arange(len(values))
    rgb = np.array(color) / 255
    grad = np.zeros((256, 1, 4))
    grad[:, 0, :3] = rgb
    grad[:, 0, 3] = np.linspace(0.55, 0.0, 256) ** 1.15
    im = ax.imshow(grad, aspect="auto", origin="upper", zorder=1,
                   extent=(xlim[0], xlim[1], ylim[0], max(values)))
    poly = MplPolygon([(xs[0], ylim[0]), *zip(xs, values), (xs[-1], ylim[0])], closed=True,
                      facecolor="none", edgecolor="none")
    ax.add_patch(poly)
    im.set_clip_path(poly)
    lw_pts = 3.2 * SS * 72 / 100
    ax.plot(xs, values, color=rgb, lw=lw_pts, solid_capstyle="round", solid_joinstyle="round", zorder=2)
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=100, transparent=True)
    plt.close(fig)
    buf.seek(0)
    return Image.open(buf).convert("RGBA")


# ----------------------------------------------------------------------
# Sections. Each returns its height; draw=False only measures.
# ----------------------------------------------------------------------
LABEL_SIZE = 17.5
LABEL_TRACK = 1.6


def _label(p: Painter, x: float, baseline: float, text: str, draw: bool, color=None, anchor="l"):
    return p.text(x, baseline, text.upper(), p.font("semibold", LABEL_SIZE), color or (*p.c["muted"], 255),
                  anchor=anchor, tracking=LABEL_TRACK, draw=draw)


def sec_header(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    logo = 76
    if draw:
        p.logo(M, y, logo)
        tx = M + logo + 22
        right = W - M
        weekday = c.brief_date.strftime("%A")
        datestr = c.brief_date.strftime("%d %b %Y").lstrip("0")
        f_day = p.font("medium", 21)
        f_date = p.font("d_semibold", 32)
        date_w = max(p.width(weekday, f_day), p.width(datestr, f_date))
        p.text(right, y + 27, weekday, f_day, (*p.c["muted"], 255), anchor="r")
        p.text(right, y + 69, datestr, f_date, (*p.c["text"], 255), anchor="r")
        avail = right - date_w - 28 - tx
        firm = p.cfg["firm"]["name"].upper()
        f_firm = p.fit_font(firm, "semibold", 18, avail - len(firm) * 2.2)
        p.text(tx, y + 27, firm, f_firm, (*p.c["accent"], 255), tracking=2.2)
        title = "Weekly Wrap" if c.weekly else "Daily Market Brief"
        p.text(tx, y + 71, title, p.fit_font(title, "d_bold", 46, avail), (*p.c["text"], 255))
    return logo


def sec_asof(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    as_of = c.snapshot.as_of.strftime("%a, %d %b %Y").upper().replace(" 0", " ")
    label = f"{'Week ending' if c.weekly else 'Market close'} · {as_of}"
    h = 34
    note_font = p.font("medium", 17)
    note_inline = False
    if c.closed_note:
        lw = p.width(label.upper(), p.font("semibold", LABEL_SIZE), LABEL_TRACK)
        note_inline = lw + 30 + p.width(c.closed_note, note_font) <= CW
        if not note_inline:
            h += 26
    if draw:
        p.line([(M, y), (W - M, y)], fill=(255, 255, 255, 28), width=1)
        p.circle(M + 4, y + 27, 4, fill=(*p.c["accent"], 255))
        _label(p, M + 17, y + 33.5, label, draw)
        if c.closed_note:
            if note_inline:
                p.text(W - M, y + 33, c.closed_note, note_font, (253, 224, 71, 235), anchor="r")
            else:
                p.text(M + 16, y + 59, c.closed_note, note_font, (253, 224, 71, 235))
    return h


def _change_pill(p: Painter, x: float, y: float, q: Quote, draw: bool, size: float = 19) -> float:
    """[▲ +1.12%] pill. Returns width."""
    up = q.pct >= 0
    col = p.c["up"] if up else p.c["down"]
    f = p.font("bold", size)
    label = f"{q.pct:+.2f}%".replace("-", "−")
    tw = p.width(label, f)
    k = size / 19                                   # everything scales with the font size
    w = (14 + 13 + 7 + 14) * k + tw
    if draw:
        ph = 34 * k
        p.rrect((x, y, x + w, y + ph), ph / 2, fill=(*col, 40))
        p.triangle(x + 20.5 * k, y + ph / 2, 12.5 * k, up, (*col, 255))
        p.text(x + 34 * k, y + 24.5 * k, label, f, (*col, 255))
    return w


def sec_cards(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    if len(c.snapshot.indices) > 3:
        return _sec_cards_compact(p, y, c, draw)
    h, gap = 158, 18
    cw = (CW - 2 * gap) / 3
    if draw:
        for i, q in enumerate(c.snapshot.indices):
            x = M + i * (cw + gap)
            p.rrect((x, y, x + cw, y + h), 22, fill=(255, 255, 255, 16), outline=(255, 255, 255, 30), width=1)
            pad = 24
            p.text(x + pad, y + 40, q.name, p.font("semibold", 21.5), (*p.c["muted"], 255))
            val = fmt_inr_number(q.close)
            p.text(x + pad, y + 91, val, p.fit_font(val, "d_bold", 42, cw - 2 * pad), (*p.c["text"], 255))
            pw = _change_pill(p, x + pad - 2, y + 106, q, draw)
            chg = fmt_change(q.change)
            f = p.fit_font(chg, "medium", 19.5, cw - 2 * pad - pw - 10, 13)
            p.text(x + pad + pw + 10, y + 130.5, chg, f, (*p.c["muted"], 255))
    return h


def _sec_cards_compact(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    """One row of up to 5 smaller cards: Nifty 50, Sensex, Bank Nifty, Midcap 150, Smallcap 250."""
    qs = c.snapshot.indices
    h, gap = 122, 12
    n = len(qs)
    cw = (CW - (n - 1) * gap) / n
    if draw:
        for i, q in enumerate(qs):
            x = M + i * (cw + gap)
            p.rrect((x, y, x + cw, y + h), 18, fill=(255, 255, 255, 16), outline=(255, 255, 255, 30), width=1)
            pad = 16
            p.text(x + pad, y + 30, q.name, p.fit_font(q.name, "semibold", 18, cw - 2 * pad), (*p.c["muted"], 255))
            val = fmt_inr_number(q.close)
            p.text(x + pad, y + 68, val, p.fit_font(val, "d_bold", 31, cw - 2 * pad), (*p.c["text"], 255))
            _change_pill(p, x + pad - 2, y + 81, q, draw, size=15.5)
    return h


def sec_strip(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    """'Beyond the Nifty': India VIX, USD/INR, gold, crude, US market."""
    extras = c.snapshot.extras
    if not extras:
        return 0
    tile_h, gap = 72, 10
    h = 28 + tile_h
    if not draw:
        return h
    _label(p, M, y + 14, "Beyond the Nifty" + (" · this week" if c.weekly else ""), draw)
    n = len(extras)
    tw = (CW - (n - 1) * gap) / n
    for i, e in enumerate(extras):
        x, ty = M + i * (tw + gap), y + 28
        p.rrect((x, ty, x + tw, ty + tile_h), 14, fill=(255, 255, 255, 12), outline=(255, 255, 255, 28), width=1)
        p.text(x + tw / 2, ty + 21, e.name, p.fit_font(e.name, "medium", 16, tw - 12), (*p.c["muted"], 255), anchor="m")
        val = fmt_inr_number(e.value, e.decimals)
        p.text(x + tw / 2, ty + 45, val, p.fit_font(val, "d_bold", 23, tw - 14), (*p.c["text"], 255), anchor="m")
        up = e.pct >= 0
        col = p.c["muted"] if e.neutral else (p.c["up"] if up else p.c["down"])
        t = f"{e.pct:+.2f}%".replace("-", "−")
        f = p.font("semibold", 16)
        w2 = p.width(t, f) + 15
        sx = x + (tw - w2) / 2
        p.triangle(sx + 5, ty + 59, 9.5, up, (*col, 255))
        p.text(sx + 15, ty + 64.5, t, f, (*col, 255))
    return h


def sec_chart(p: Painter, y: float, c: BriefContent, draw: bool, chart_h: float) -> float:
    pad = 26
    head = 58
    labels = 32
    total = head + chart_h + labels + 14
    if not draw:
        return total
    trend = c.snapshot.trend
    values = [v for _, v in trend]
    p.rrect((M, y, W - M, y + total), 22, fill=(255, 255, 255, 16), outline=(255, 255, 255, 30), width=1)
    p.text(M + pad, y + 40, "Nifty 50", p.font("semibold", 21), (*p.c["text"], 255))
    nw = p.width("Nifty 50", p.font("semibold", 21))
    trend_label = "· this week" if c.weekly else f"· {len(values)}-day trend"
    p.text(M + pad + nw + 10, y + 40, trend_label, p.font("medium", 20.5), (*p.c["muted"], 255))
    chg = (values[-1] / values[0] - 1) * 100
    up = chg >= 0
    col = p.c["up"] if up else p.c["down"]
    txt = f"{chg:+.2f}%".replace("-", "−")
    f = p.font("bold", 20)
    tw = p.width(txt, f)
    sub = "Weekly change" if c.weekly else f"{len(values)}-day change"
    sw = p.width(sub, p.font("medium", 18))
    rx = W - M - pad
    p.text(rx, y + 40, txt, f, (*col, 255), anchor="r")
    p.triangle(rx - tw - 13, y + 33.5, 12, up, (*col, 255))
    p.text(rx - tw - 28, y + 40, sub, p.font("medium", 18), (*p.c["muted"], 255), anchor="r")
    _ = sw

    # Plot area
    ax0, ax1 = M + pad, W - M - pad
    ay0, ay1 = y + head, y + head + chart_h
    aw = ax1 - ax0
    n = len(values)
    inset_x = 46
    step = (aw - 2 * inset_x) / (n - 1)
    xlim = (-inset_x / step, (n - 1) + inset_x / step)
    lo, hi = min(values), max(values)
    rng = max(hi - lo, hi * 0.004)
    top_inset, bot_inset = 40, 12
    # value -> pixel mapping: hi at ay0+top_inset, lo at ay1-bot_inset
    ppv = (chart_h - top_inset - bot_inset) / rng
    mid = (hi + lo) / 2
    y_hi_px = (ay0 + ay1) / 2 - (hi - mid) * ppv + (top_inset - bot_inset) / 2
    ylim_top = hi + (y_hi_px - ay0) / ppv
    ylim_bot = ylim_top - chart_h / ppv

    def px(i, v):
        return ax0 + inset_x + i * step, ay0 + (ylim_top - v) * ppv

    # recessive gridlines
    for k in range(4):
        gy = ay0 + 10 + k * (chart_h - 10) / 3
        p.line([(ax0, gy), (ax1, gy)], fill=(255, 255, 255, 14), width=1)

    chart = _trend_png(values, aw, chart_h, xlim, (ylim_bot, ylim_top), p.c["accent"])
    p.img.paste(chart, (int(round(ax0 * SS)), int(round(ay0 * SS))), chart)
    p.d = ImageDraw.Draw(p.img, "RGBA")

    bg_mid = mix(p.c["bg_top"], p.c["bg_bottom"], 0.45)
    for i, (d, v) in enumerate(trend):
        cx, cy = px(i, v)
        last = i == n - 1
        if last:
            p.circle(cx, cy, 13, fill=(*p.c["accent"], 55))
            p.circle(cx, cy, 7, fill=(*p.c["accent"], 255), outline=(255, 255, 255, 255), width=2.5)
        else:
            p.circle(cx, cy, 5.5, fill=(*bg_mid, 255), outline=(*p.c["accent"], 255), width=2.5)
        lab = f"{d.strftime('%a')} {d.day}"
        p.text(cx, ay1 + 26, lab, p.font("semibold" if last else "medium", 18.5),
               (*p.c["text"], 255) if last else (*p.c["muted"], 255), anchor="m")
        if i in (0, n - 1):
            val = fmt_inr_number(v)
            fv = p.font("bold" if last else "medium", 17.5)
            vw = p.width(val, fv)
            bx = min(max(cx - vw / 2 - 10, ax0), ax1 - vw - 20)
            # Keep the label clear of the line: sit above the highest point of the line under it.
            pts = [px(k, vv) for k, (_, vv) in enumerate(trend)]
            line_top = cy
            for xs in np.linspace(bx, bx + vw + 20, 12):
                for (xa, ya), (xb, yb) in zip(pts, pts[1:]):
                    if xa <= xs <= xb:
                        line_top = min(line_top, ya + (yb - ya) * (xs - xa) / (xb - xa))
            by = max(ay0 - 14, min(cy - 42, line_top - 38))
            if last:
                p.rrect((bx, by, bx + vw + 20, by + 28), 14, fill=(255, 255, 255, 235))
                p.text(bx + 10, by + 19.5, val, fv, (*p.c["bg_top"], 255))
            else:
                p.text(bx + 10, by + 19.5, val, fv, (*p.c["muted"], 255))
    return total


def _tile_color(p: Painter, pct: float) -> tuple:
    # Diverging scale: neutral slate at 0%, full green/red at +/-2.5% (sqrt so small moves still show hue).
    neutral = (44, 60, 80)
    pos, neg = (4, 150, 105), (214, 48, 72)
    t = min(abs(pct) / 2.5, 1.0) ** 0.5
    if abs(pct) >= 0.02:
        t = max(t, 0.22)
    return mix(neutral, pos if pct >= 0 else neg, t)


def sec_sectors(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    tile_h, gap = 80, 12
    h = 28 + tile_h
    if not draw:
        return h
    _label(p, M, y + 14, "Sector performance" + (" · this week" if c.weekly else ""), draw)
    secs = c.snapshot.sectors
    n = len(secs)
    tw = (CW - (n - 1) * gap) / n
    for i, q in enumerate(secs):
        x = M + i * (tw + gap)
        ty = y + 28
        p.rrect((x, ty, x + tw, ty + tile_h), 16, fill=(*_tile_color(p, q.pct), 255))
        p.text(x + tw / 2, ty + 31, q.name, p.fit_font(q.name, "medium", 19, tw - 16), (255, 255, 255, 225), anchor="m")
        pct = f"{q.pct:+.2f}%".replace("-", "−")
        p.text(x + tw / 2, ty + 64, pct, p.fit_font(pct, "d_bold", 26, tw - 16), (255, 255, 255, 255), anchor="m")
    return h


SUM_SIZE, SUM_LH = 29, 39


def sec_summary(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    f = p.font("d_semibold", SUM_SIZE)
    lines = p.wrap(c.summary, f, CW - 26)
    if len(lines) > 3:
        raise LayoutError("summary too long")
    h = SUM_SIZE * 0.95 + (len(lines) - 1) * SUM_LH + SUM_SIZE * 0.3
    if draw:
        p.gradient_rrect((M, y + 2, M + 5, y + h - 2), 2.5, p.c["accent"], p.c["accent2"], horizontal=False)
        for i, ln in enumerate(lines):
            p.text(M + 26, y + SUM_SIZE * 0.95 + i * SUM_LH, ln, f, (*p.c["text"], 255))
    return h


HL_SIZE, HL_LH, HL_GAP = 23, 31, 11


def sec_headlines(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    if not c.headlines:
        return 0
    f = p.font("medium", HL_SIZE)
    fs = p.font("medium", 17.5)
    yy = y + 28
    if draw:
        _label(p, M, y + 14, "Top headlines", draw)
    for hl in c.headlines:
        lines = p.wrap(hl.text, f, CW - 24)[:2]
        src = f"  ·  {hl.source}"
        src_inline = p.width(lines[-1], f) + p.width(src, fs) <= CW - 24
        n_lines = len(lines) + (0 if src_inline else 1)
        if draw:
            base = yy + HL_SIZE * 0.95
            p.circle(M + 4, base - 7.5, 4, fill=(*p.c["accent"], 255))
            for i, ln in enumerate(lines):
                p.text(M + 24, base + i * HL_LH, ln, f, (226, 234, 242, 255))
            if src_inline:
                lx = M + 24 + p.width(lines[-1], f)
                p.text(lx, base + (len(lines) - 1) * HL_LH, src, fs, (*p.c["muted"], 230))
            else:
                p.text(M + 24, base + len(lines) * HL_LH, hl.source, fs, (*p.c["muted"], 230))
        yy += HL_SIZE * 0.95 + (n_lines - 1) * HL_LH + HL_SIZE * 0.3 + HL_GAP
    return yy - HL_GAP - y


TIP_SIZE, TIP_LH = 24, 33


def sec_tip(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    pad = 24
    icon = 56
    tx = M + pad + icon + 24
    f = p.font("semibold", TIP_SIZE)
    lines = p.wrap(c.tip.text, f, W - M - pad - tx)
    text_h = 22 + 16 + TIP_SIZE * 0.95 + (len(lines) - 1) * TIP_LH + TIP_SIZE * 0.3
    h = pad * 2 + max(icon, text_h)
    if draw:
        ink = p.c["bg_top"]
        deep = mix(p.c["accent2"], (0, 0, 0), 0.42)        # deep teal, AA contrast on mint
        p.gradient_rrect((M, y, W - M, y + h), 24, (236, 252, 245), (224, 246, 247),
                         edge=p.c["accent"], edge_w=8)
        p.bulb_icon(M + pad + icon / 2, y + pad + icon / 2, icon / 2, bg=(*p.c["accent"], 46),
                    ink=(*ink, 255), glass=(245, 158, 11, 255))
        p.text(tx, y + pad + 16, "MONEY TIP OF THE WEEK" if c.weekly else "MONEY TIP OF THE DAY",
               p.font("bold", LABEL_SIZE), (*deep, 255),
               tracking=LABEL_TRACK)
        base = y + pad + 22 + 16 + TIP_SIZE * 0.95
        for i, ln in enumerate(lines):
            p.text(tx, base + i * TIP_LH, ln, f, (*ink, 255))
    return h


FOOT_DISC_SIZE, FOOT_DISC_LH = 15.5, 21


def sec_footer(p: Painter, y: float, c: BriefContent, draw: bool) -> float:
    firm = p.cfg["firm"]
    f_name = p.font("bold", 19)
    f_contact = p.font("medium", 17)
    f_disc = p.font("regular", FOOT_DISC_SIZE)
    contact = "  ·  ".join(v for v in (firm.get("phone", ""), firm.get("website", "")) if v)
    name = firm["name"] + (f", {firm['city']}" if firm.get("city") else "")
    inline = p.width(name, f_name) + 30 + p.width(contact, f_contact) <= CW
    reg = firm.get("registration_line", "").strip()
    disc_lines = p.wrap(DISCLAIMER, f_disc, CW)
    srcs = sorted({h.source for h in c.headlines})
    data_line = getattr(c, "data_line", None)
    if data_line is None:
        has_global = bool(getattr(c, "snapshot", None) and c.snapshot.extras)
        data_line = (("Market data: NSE, BSE & global markets via Yahoo Finance" if has_global
                      else "Index data: NSE & BSE via Yahoo Finance")
                     + (f"  ·  Headlines: {', '.join(srcs)}" if srcs else ""))

    yy = y + 20                       # divider + space
    yy += 19                          # name baseline
    name_base = yy
    if contact and not inline:
        yy += 26
    contact_base = yy
    if reg:
        yy += 24
    reg_base = yy
    yy += 12
    disc_base = yy + FOOT_DISC_SIZE
    yy = disc_base + (len(disc_lines) - 1) * FOOT_DISC_LH
    data_base = yy + 22
    h = data_base + 5 - y
    if draw:
        p.line([(M, y), (W - M, y)], fill=(255, 255, 255, 28), width=1)
        p.text(M, name_base, name, f_name, (*p.c["text"], 255))
        if contact:
            if inline:
                p.text(W - M, contact_base, contact, f_contact, (*p.c["muted"], 255), anchor="r")
            else:
                p.text(M, contact_base, contact, f_contact, (*p.c["muted"], 255))
        if reg:
            p.text(M, reg_base, reg, p.font("medium", 15), (*p.c["muted"], 255))
        for i, ln in enumerate(disc_lines):
            p.text(M, disc_base + i * FOOT_DISC_LH, ln, f_disc, (*p.c["muted"], 235))
        if data_line:
            p.text(M, data_base, data_line, p.fit_font(data_line, "regular", 13.5, CW), (*p.c["muted"], 175))
    return h


# ----------------------------------------------------------------------
# Page assembly
# ----------------------------------------------------------------------
CHART_MIN, CHART_PREF, CHART_MAX = 100, 140, 220
GAP_MIN, GAP_PREF, GAP_MAX = 14, 20, 36


def _measure(p: Painter, c: BriefContent, chart_h: float) -> list[tuple[str, float]]:
    parts = [
        ("header", sec_header(p, 0, c, False)),
        ("asof", sec_asof(p, 0, c, False)),
        ("cards", sec_cards(p, 0, c, False)),
    ]
    if sec_strip(p, 0, c, False):
        parts.append(("strip", sec_strip(p, 0, c, False)))
    parts += [
        ("chart", sec_chart(p, 0, c, False, chart_h)),
        ("sectors", sec_sectors(p, 0, c, False)),
        ("summary", sec_summary(p, 0, c, False)),
    ]
    hl = sec_headlines(p, 0, c, False)
    if hl:
        parts.append(("headlines", hl))
    parts.append(("tip", sec_tip(p, 0, c, False)))
    return parts


def render_brief(c: BriefContent, cfg: dict[str, Any]) -> tuple[Image.Image, Painter]:
    """Returns (final 1080x1350 RGB image, painter with layout info for tests)."""
    p = Painter(cfg)
    footer_h = sec_footer(p, 0, c, False)
    footer_top = H - BOTTOM - footer_h
    avail = footer_top - TOP - GAP_PREF      # space for stacked sections + gaps (+gap above footer)

    # Fit: shrink chart, then drop headlines one at a time, then tighten gaps.
    headlines = list(c.headlines)
    while True:
        c.headlines = headlines
        parts = _measure(p, c, CHART_PREF)
        fixed = sum(h for _, h in parts)
        n_gaps = len(parts) - 1
        spare = avail - fixed - n_gaps * GAP_PREF
        if spare >= CHART_MIN - CHART_PREF:
            break
        if avail - fixed - n_gaps * GAP_MIN >= CHART_MIN - CHART_PREF:
            break                                   # fits with tighter gaps – keep every headline
        if headlines:
            log.warning("Layout: dropping a headline to fit")
            headlines = headlines[:-1]
            continue
        if avail - fixed - n_gaps * GAP_MIN >= CHART_MIN - CHART_PREF:
            break
        raise LayoutError("content does not fit even without headlines")

    # Share out the spare space: chart grows first, then gaps.
    chart_h = CHART_PREF + max(CHART_MIN - CHART_PREF, min(spare, CHART_MAX - CHART_PREF))
    spare -= chart_h - CHART_PREF
    gap = GAP_PREF + spare / n_gaps
    gap = max(GAP_MIN, min(GAP_MAX, gap))

    # Draw.
    p.background()
    y = TOP
    for name, _ in parts:
        fn = {
            "header": lambda yy: sec_header(p, yy, c, True),
            "asof": lambda yy: sec_asof(p, yy, c, True),
            "cards": lambda yy: sec_cards(p, yy, c, True),
            "strip": lambda yy: sec_strip(p, yy, c, True),
            "chart": lambda yy: sec_chart(p, yy, c, True, chart_h),
            "sectors": lambda yy: sec_sectors(p, yy, c, True),
            "summary": lambda yy: sec_summary(p, yy, c, True),
            "headlines": lambda yy: sec_headlines(p, yy, c, True),
            "tip": lambda yy: sec_tip(p, yy, c, True),
        }[name]
        h = fn(y)
        p.sections.append((name, (M, y, W - M, y + h)))
        y += h + gap
    content_bottom = y - gap
    # Footer sits at the bottom; anything left over goes above it.
    fy = max(footer_top, content_bottom + GAP_MIN)
    fh = sec_footer(p, fy, c, True)
    p.sections.append(("footer", (M, fy, W - M, fy + fh)))
    check_layout(p)
    return p.final(), p


def check_layout(p: Painter) -> None:
    """Hard guarantees: nothing outside the canvas, no section overlaps, all text inside margins."""
    secs = p.sections
    for (n1, b1), (n2, b2) in zip(secs, secs[1:]):
        if b2[1] < b1[3] - 0.5:
            raise LayoutError(f"sections overlap: {n1} / {n2}")
    if secs[-1][1][3] > H - 20:
        raise LayoutError("footer runs off the bottom of the image")
    for text, (x0, y0, x1, y1) in p.text_boxes:
        if x0 < M - 6 or x1 > W - M + 6 or y0 < 0 or y1 > H:
            raise LayoutError(f"text outside safe area: {text!r}")


def save_png(img: Image.Image, path) -> None:
    img.save(path, "PNG", optimize=True)
