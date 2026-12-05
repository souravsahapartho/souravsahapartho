#!/usr/bin/env python3
"""Render the animated SVG cards used by the profile README.

    python scripts/render_cards.py             animated cards   -> cards/
    STATIC=1 python scripts/render_cards.py    final frame only -> cards-static/ (+ preview.html)

Environment (all optional):
    DATA       contribution JSON           (default data/contributions.json)
    FONT_DIR   @fontsource directory       (default node_modules/@fontsource)
    OUT_DIR    output directory

The cards are shown through <img>, so everything is self-contained: an inline <style>
with CSS keyframes, SMIL <animate> for decorative loops, and fonts subset with
pyftsubset and embedded as base64 WOFF data URIs. Under prefers-reduced-motion every
animation is switched off and the final frame is what you see.
"""
from __future__ import annotations

import base64
import bisect
import calendar
import datetime as dt
import hashlib
import html
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
from collections import defaultdict
from functools import lru_cache

from fontTools.ttLib import TTFont

ROOT = pathlib.Path(__file__).resolve().parents[1]
STATIC = os.environ.get("STATIC") == "1"
OUT = pathlib.Path(os.environ.get("OUT_DIR") or ROOT / ("cards-static" if STATIC else "cards"))
DATA = pathlib.Path(os.environ.get("DATA") or ROOT / "data" / "contributions.json")
FONT_DIR = pathlib.Path(os.environ.get("FONT_DIR") or ROOT / "node_modules" / "@fontsource")
ASSET_FONTS = ROOT / "assets" / "fonts"

# --------------------------------------------------------------------------- brand
# Palette carried over from the previous README and the website's buttons (#c2003a).
P = dict(
    bg="#080808", surf="#111111", surf2="#171717", line="#2A0A0E",
    brand="#FF1744", deep="#C2003A", glow="#FF3030",
    text="#F5F5F5", soft="#D4D4D8", mute="#A1A1AA", dim="#71717A",
)
# Contribution graph ramp in the brand colour (same ramp the old snake used).
RAMP = ["#161616", "#4A0A12", "#8B0000", "#D0102F", "#FF3030"]

# --------------------------------------------------------------------------- content
PROFILE = dict(
    name="Sourav Saha",
    kicker="// HI, I'M",
    tagline="CSE student and full-stack developer building tools for the UIU community.",
    pills=["CSE Student", "Full-Stack Developer", "Problem Solver"],
    initials="SS",
)
TILES = [  # (file, icon, label, title, subtitle, link)
    ("tile-website", "globe", "WEBSITE", "sourav.com.bd", "Projects, articles and contact", "https://sourav.com.bd"),
    ("tile-linkedin", "linkedin", "LINKEDIN", "souravsahapartho", "Let's connect", "https://www.linkedin.com/in/souravsahapartho/"),
    ("tile-blog", "pen", "WRITING", "TechTalk with Sourav", "Tech, AI and digital growth", "https://blog.sourav.com.bd"),
]
FEATURED = [  # repo name on GitHub; text here is the fallback when the API has no description
    dict(repo="uiu-student-brain", title="Student Brain", kicker="TEAM ACADEMIC PLATFORM",
         blurb="Study planning, GPA forecasting and AI quizzes. I led the Flutter mobile app.",
         tags=["Flutter", "Team project"]),
    dict(repo="UIU-Learning-Management-System-LMS-", title="eLMS", kicker="LEARNING MANAGEMENT SYSTEM",
         blurb="Full-stack LMS with role-based dashboards, secure course management and real-time chat.",
         tags=["Node.js", "Express", "MySQL"]),
    dict(repo="UIU-Student-Assistant-Telegram-Bot", title="UIU Student Assistant", kicker="TELEGRAM BOT",
         blurb="CGPA and fee calculators, scholarship estimates, notices and calendar updates for UIU students.",
         tags=["Python", "Telegram"]),
    dict(repo="Human-Emotion-Detection-from-Text", title="Human Emotion Detection", kicker="MACHINE LEARNING",
         blurb="NLP web app that detects 11 human emotions from text using TF-IDF and XGBoost.",
         tags=["NLP", "TF-IDF", "XGBoost"]),
]
GITHUB_USER = "souravsahapartho"
ABOUT = ("CSE student at UIU, Dhaka. I build full-stack web apps with Node.js, Express and MySQL, and Android apps "
         "with Flutter. Most of what I ship serves the UIU community. I also write about tech at TechTalk with Sourav.")
EDUCATION = dict(degree="B.Sc. in CSE", school="United International University", place="Dhaka, Bangladesh · Ongoing")
SKILLS = ["JavaScript", "Node.js", "Express", "Flutter", "MySQL", "C", "C++", "Java", "HTML", "CSS"]
FOOTER = ("Let's build something.", "Open to collaborations and student projects.")

# --------------------------------------------------------------------------- fonts
FACES = {  # class -> (fontsource package, weight)
    "sg5": ("space-grotesk", 500),
    "sg7": ("space-grotesk", 700),
    "jb5": ("jetbrains-mono", 500),
    "jb7": ("jetbrains-mono", 700),
}
FALLBACK = {"sg": "'Segoe UI',Inter,Arial,sans-serif", "jb": "'Cascadia Code',Consolas,Menlo,monospace"}


def font_path(face: str) -> pathlib.Path:
    pkg, weight = FACES[face]
    for base in (FONT_DIR / pkg / "files", ASSET_FONTS):
        p = base / f"{pkg}-latin-{weight}-normal.woff"
        if p.exists():
            return p
    sys.exit(f"font not found: {pkg} {weight}. Run: npm install --no-save @fontsource/{pkg}")


@lru_cache(None)
def metrics(face: str):
    f = TTFont(font_path(face))
    return f.getBestCmap(), f["hmtx"], f["head"].unitsPerEm


def clean(face: str, s: str) -> str:
    cmap = metrics(face)[0]
    out = "".join(ch for ch in s if ord(ch) in cmap)
    if out != s:
        print(f"warning: dropped glyphs missing from {face}: {set(s) - set(out)}", file=sys.stderr)
    return out


def tw(face: str, s: str, size: float, ls: float = 0.0) -> float:
    cmap, hmtx, upm = metrics(face)
    return sum(hmtx[cmap[ord(c)]][0] for c in s) * size / upm + ls * len(s)


def fit(face: str, s: str, size: float, maxw: float, minsize: float = 14) -> float:
    while size > minsize and tw(face, s, size) > maxw:
        size -= 1
    return size


def wrap(face: str, s: str, size: float, maxw: float, maxlines: int = 2) -> list[str]:
    s = clean(face, s)
    lines, cur = [], ""
    for word in s.split():
        trial = (cur + " " + word).strip()
        if cur and tw(face, trial, size) > maxw:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    lines.append(cur)
    if len(lines) > maxlines:
        lines = lines[:maxlines]
        last = lines[-1]
        while " " in last and tw(face, last + "...", size) > maxw:
            last = last.rsplit(" ", 1)[0]
        lines[-1] = last + "..."
    return lines


def pyftsubset_cmd() -> list[str]:
    exe = shutil.which("pyftsubset")
    return [exe] if exe else [sys.executable, "-m", "fontTools.subset"]


try:
    import brotli  # noqa: F401  (lets fontTools write WOFF2, ~30% smaller than WOFF)
    FONT_FLAVOR, FONT_MIME = "woff2", "font/woff2"
except ImportError:
    FONT_FLAVOR, FONT_MIME = "woff", "font/woff"


@lru_cache(None)
def subset_b64(face: str, chars: str) -> str:
    with tempfile.TemporaryDirectory() as td:
        txt, out = pathlib.Path(td, "chars.txt"), pathlib.Path(td, "out.font")
        txt.write_text(chars, encoding="utf-8")
        subprocess.run(
            [*pyftsubset_cmd(), str(font_path(face)), f"--text-file={txt}", f"--flavor={FONT_FLAVOR}",
             "--layout-features=kern", "--no-hinting", f"--output-file={out}"],
            check=True, capture_output=True,
        )
        return base64.b64encode(out.read_bytes()).decode()


def font_css(chars_by_face) -> str:
    """@font-face rules (subset to exactly the characters used) plus the face classes."""
    faces = ""
    for face in FACES:
        if face in chars_by_face:
            chars = "".join(sorted(chars_by_face[face] | {" "}))
            faces += (f"@font-face{{font-family:'{face.upper()}';font-weight:{FACES[face][1]};"
                      f"src:url(data:{FONT_MIME};base64,{subset_b64(face, chars)}) format('{FONT_FLAVOR}')}}")
    classes = "".join(f".{f}{{font-family:'{f.upper()}',{FALLBACK[f[:2]]};font-weight:{FACES[f][1]}}}" for f in FACES)
    return faces + classes + BASE_CSS + (STATIC_CSS if STATIC else "")


# --------------------------------------------------------------------------- css
BASE_CSS = """
.a{animation-duration:.45s;animation-timing-function:cubic-bezier(.2,.8,.2,1);animation-fill-mode:both;animation-delay:var(--d,0s)}
.up{animation-name:up}@keyframes up{from{opacity:0;transform:translateY(12px)}}
.fade{animation-name:fade}@keyframes fade{from{opacity:0}}
.pop{animation-name:pop;transform-box:fill-box;transform-origin:50% 50%}@keyframes pop{from{opacity:0;transform:scale(.4)}}
.sweep{animation-name:sweep;animation-duration:.55s;transform-box:fill-box;transform-origin:0 50%}@keyframes sweep{from{transform:scaleX(0)}}
.grow{animation-name:grow;animation-duration:.55s;transform-box:fill-box;transform-origin:50% 100%}@keyframes grow{from{transform:scaleY(0)}}
.draw{animation-name:draw;animation-duration:.9s;stroke-dasharray:1}@keyframes draw{from{stroke-dashoffset:1}}
.trv{opacity:0;animation:trv 10s linear infinite;animation-delay:var(--d,0s)}
@keyframes trv{0%{opacity:1;stroke-dashoffset:0}22%{opacity:1;stroke-dashoffset:-1000}22.1%,100%{opacity:0;stroke-dashoffset:-1000}}
@media (prefers-reduced-motion:reduce){*,*::before,*::after{animation:none!important;transition:none!important}.smil{display:none}}
"""
STATIC_CSS = "*,*::before,*::after{animation:none!important}.smil{display:none}"

ICONS = {  # 24x24 stroke icons
    "globe": '<circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15 15 0 0 1 0 20a15 15 0 0 1 0-20z"/>',
    "linkedin": '<rect x="2" y="2" width="20" height="20" rx="5"/><path d="M8 10v7M8 6.8v.01M12 17v-4a2.5 2.5 0 0 1 5 0v4M12 10v7"/>',
    "pen": '<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/>',
    "gift": '<rect x="3" y="9" width="18" height="12" rx="2"/><path d="M12 9v12M3 13h18"/><path d="M12 9C10 5 6.5 4.5 6.5 7S9.5 9 12 9c2.5 0 5.5-.5 5.5-2S14 5 12 9z"/>',
    "arrow": '<path d="M7 17L17 7M8 7h9v9"/>',
    "book": '<path d="M4 19.5V5a2 2 0 0 1 2-2h13v15H6a2 2 0 0 0-2 2z"/><path d="M4 19.5a2 2 0 0 0 2 2h13"/>',
    "fork": '<path d="M6 3v12"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/>',
    "star": '<path d="M12 2.5l2.9 6 6.6.9-4.8 4.6 1.2 6.5L12 17.4l-5.9 3.1 1.2-6.5L2.5 9.4l6.6-.9z"/>',
}


def icon(name: str, x: float, y: float, size: float, color: str, sw: float = 2, extra: str = "") -> str:
    k = size / 24
    return (f'<g transform="translate({x} {y}) scale({k:.3f})" fill="none" stroke="{color}" stroke-width="{sw}" '
            f'stroke-linecap="round" stroke-linejoin="round"{extra}>{ICONS[name]}</g>')


# --------------------------------------------------------------------------- card
class Card:
    def __init__(self, name: str, w: int, h: int, title: str, desc: str, base: float):
        self.name, self.w, self.h, self.title, self.desc, self.base = name, w, h, title, desc, base
        self.parts: list[str] = []
        self.defs: list[str] = []
        self.chars: dict[str, set] = defaultdict(set)

    def d(self, off: float = 0.0) -> str:
        return f"{self.base + off * 0.5:.2f}"

    def add(self, s: str):
        self.parts.append(s)

    def at(self, kind: str, off: float = 0.0) -> str:
        return f'class="a {kind}" style="--d:{self.d(off)}s"'

    def smil(self, markup: str) -> str:
        """Decorative SMIL loops. Hidden under reduced motion; omitted entirely in STATIC mode."""
        return "" if STATIC else f'<g class="smil">{markup}</g>'

    def text(self, face, s, x, y, size, fill, anchor="start", ls=0.0, anim=None, off=0.0):
        s = clean(face, s)
        self.chars[face].update(s)
        cls = f"{face} a {anim}" if anim else face
        sty = f' style="--d:{self.d(off)}s"' if anim else ""
        anc = f' text-anchor="{anchor}"' if anchor != "start" else ""
        lsa = f' letter-spacing="{ls}"' if ls else ""
        self.parts.append(f'<text class="{cls}" x="{x}" y="{y}" font-size="{size}" fill="{fill}"{anc}{lsa}{sty}>{html.escape(s)}</text>')

    def frame(self, r: int = 22, glow: bool = True):
        w, h = self.w, self.h
        self.defs.append(f'<clipPath id="card"><rect width="{w}" height="{h}" rx="{r}"/></clipPath>')
        self.defs.append(f'<radialGradient id="gl" cx="1" cy="0" r="1"><stop offset="0" stop-color="{P["glow"]}" stop-opacity=".16"/>'
                         f'<stop offset="1" stop-color="{P["glow"]}" stop-opacity="0"/></radialGradient>')
        self.add(f'<rect width="{w}" height="{h}" fill="{P["bg"]}"/>')
        if glow:
            self.add(f'<rect width="{w}" height="{h}" fill="url(#gl)"/>')
        self.add(f'<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="{r-1}" fill="none" stroke="{P["line"]}" stroke-width="2"/>')
        self.add(f'<rect class="trv" style="--d:{self.d(1.0)}s" pathLength="1000" x="1" y="1" width="{w-2}" height="{h-2}" rx="{r-1}" '
                 f'fill="none" stroke="{P["brand"]}" stroke-width="3" stroke-linecap="round" stroke-dasharray="90 910"/>')

    def svg(self) -> str:
        css = font_css(self.chars)
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.w} {self.h}" width="{self.w}" height="{self.h}" '
                f'role="img" aria-labelledby="t d">\n<title id="t">{html.escape(self.title)}</title>'
                f'<desc id="d">{html.escape(self.desc)}</desc>\n<defs>{"".join(self.defs)}</defs>\n<style>{css}</style>\n'
                f'<g clip-path="url(#card)">{"".join(self.parts)}</g>\n</svg>\n')


class Strip:
    """Several stacked cards in ONE svg: one request and one copy of the fonts instead of one per card."""
    def __init__(self, name: str, cards: list, gap: int = 14, across: bool = False):
        self.name, self.cards, self.gap, self.across = name, cards, gap, across
        self.desc = " ".join(c.desc for c in cards)
        self.title = cards[0].title

    def svg(self) -> str:
        chars: dict[str, set] = defaultdict(set)
        defs, body, y = [], [], 0
        for k, c in enumerate(self.cards):
            for f, cs in c.chars.items():
                chars[f] |= cs
            def ren(t, k=k):
                t = re.sub(r'\bid="(\w+)"', lambda m: f'id="{m.group(1)}-{k}"', t)
                return re.sub(r'url\(#(\w+)\)', lambda m: f'url(#{m.group(1)}-{k})', t)
            defs += [ren(d) for d in c.defs]
            pos = f"{y} 0" if self.across else f"0 {y}"
            body.append(f'<g transform="translate({pos})"><g clip-path="url(#card-{k})">{ren("".join(c.parts))}</g></g>')
            y += (c.w if self.across else c.h) + self.gap
        if self.across:
            w, h = y - self.gap, max(c.h for c in self.cards)
        else:
            h, w = y - self.gap, self.cards[0].w
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img" aria-labelledby="t d">\n'
                f'<title id="t">{html.escape(self.title)}</title><desc id="d">{html.escape(self.desc)}</desc>\n'
                f'<defs>{"".join(defs)}</defs>\n<style>{font_css(chars)}</style>\n{"".join(body)}\n</svg>\n')


# --------------------------------------------------------------------------- data
def load_data() -> dict:
    if DATA.exists():
        return json.loads(DATA.read_text(encoding="utf-8"))
    return {"days": [], "repos": {}, "generated": None, "total": 0}


def calc(days: list[tuple[dt.date, int]]):
    if not days:
        return None
    active = sum(1 for _, c in days if c > 0)
    longest = run = 0  # the API returns every calendar day, so the list is contiguous
    for _, c in days:
        run = run + 1 if c > 0 else 0
        longest = max(longest, run)
    i = len(days) - 1
    if days[i][1] == 0:  # today may not be finished yet
        i -= 1
    current = 0
    while i >= 0 and days[i][1] > 0:
        current += 1
        i -= 1
    busiest = max(days, key=lambda x: x[1])
    return dict(active=active, longest=longest, current=current, busiest=busiest)


def monthly(days: list[tuple[dt.date, int]], end: dt.date):
    months = []
    y, m = end.year, end.month
    for _ in range(12):
        months.append((y, m))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    months.reverse()
    totals = {k: 0 for k in months}
    for d, c in days:
        if (d.year, d.month) in totals:
            totals[(d.year, d.month)] += c
    return [(k, totals[k]) for k in months]


def fmt_date(d: dt.date) -> str:
    return f"{calendar.month_abbr[d.month]} {d.day}, {d.year}"


# --------------------------------------------------------------------------- cards
def portrait_uri() -> str | None:
    for ext in ("jpg", "jpeg", "png", "webp"):
        p = ROOT / "assets" / f"portrait.{ext}"
        if p.exists():
            try:
                from PIL import Image
                import io
                im = Image.open(p).convert("RGB")
                s = min(im.size)
                l, t = (im.width - s) // 2, (im.height - s) // 4  # bias toward the top: faces sit high
                im = im.crop((l, max(0, t), l + s, max(0, t) + s)).resize((224, 224), Image.LANCZOS)
                buf = io.BytesIO()
                im.save(buf, "JPEG", quality=74, optimize=True)
                return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
            except ImportError:
                mime = "image/png" if ext == "png" else "image/webp" if ext == "webp" else "image/jpeg"
                return f"data:{mime};base64," + base64.b64encode(p.read_bytes()).decode()
    return None


def hero(base: float) -> Card:
    c = Card("hero", 900, 330, PROFILE["name"], f"{PROFILE['name']}. {PROFILE['tagline']}", base)
    c.defs.append(f'<pattern id="grid" width="30" height="30" patternUnits="userSpaceOnUse"><path d="M30 0H0V30" fill="none" stroke="#fff" stroke-opacity=".035"/></pattern>')
    c.frame()
    c.add('<rect width="900" height="330" fill="url(#grid)"/>')
    c.add(f'<rect x="1" y="30" width="4" height="270" rx="2" fill="{P["brand"]}"/>')

    c.text("jb5", PROFILE["kicker"], 56, 84, 17, P["brand"], ls=2, anim="up", off=0.15)
    c.text("sg7", PROFILE["name"], 56, 162, 70, P["text"], anim="up", off=0.30)
    c.add(f'<rect {c.at("sweep", 0.7)} x="56" y="180" width="84" height="4" rx="2" fill="{P["brand"]}"/>')
    for i, line in enumerate(wrap("sg5", PROFILE["tagline"], 23, 520)):
        c.text("sg5", line, 56, 224 + i * 30, 23, P["mute"], anim="up", off=0.55 + i * 0.1)

    x = 56
    for i, label in enumerate(PROFILE["pills"]):
        label = clean("jb5", label)
        w = tw("jb5", label, 14, 0.5) + 28
        c.add(f'<g {c.at("up", 0.9 + i * 0.12)}><rect x="{x:.1f}" y="274" width="{w:.1f}" height="30" rx="15" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/></g>')
        c.text("jb5", label, round(x + 14, 1), 294, 14, P["mute"], ls=0.5, anim="up", off=0.95 + i * 0.12)
        x += w + 12

    cx, cy, r = 752, 165, 84
    uri = portrait_uri()
    c.add(f'<circle cx="{cx}" cy="{cy}" r="{r+16}" fill="none" stroke="{P["line"]}" stroke-width="2" stroke-dasharray="3 9"/>')
    if uri:
        c.defs.append(f'<clipPath id="pf"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>')
        c.add(f'<image {c.at("fade", 0.4)} href="{uri}" x="{cx-r}" y="{cy-r}" width="{r*2}" height="{r*2}" preserveAspectRatio="xMidYMid slice" clip-path="url(#pf)"/>')
    else:
        c.add(f'<circle {c.at("fade", 0.4)} cx="{cx}" cy="{cy}" r="{r}" fill="{P["surf2"]}"/>')
        c.text("sg7", PROFILE["initials"], cx, cy + 22, 64, P["brand"], anchor="middle", anim="up", off=0.5)
    c.add(f'<circle class="a draw" style="--d:{c.d(0.5)}s" pathLength="1" cx="{cx}" cy="{cy}" r="{r+8}" fill="none" stroke="{P["brand"]}" stroke-width="3" stroke-linecap="round" transform="rotate(-90 {cx} {cy})"/>')
    b = c.base + 1.6
    c.add(c.smil(
        f'<circle cx="{cx}" cy="{cy}" r="{r+8}" fill="none" stroke="{P["brand"]}" stroke-width="2" opacity="0">'
        f'<animate attributeName="r" values="{r+8};{r+34}" dur="3.2s" begin="{b:.2f}s" repeatCount="indefinite"/>'
        f'<animate attributeName="opacity" values=".5;0" dur="3.2s" begin="{b:.2f}s" repeatCount="indefinite"/></circle>'
        f'<circle r="3.5" fill="{P["glow"]}" opacity="0"><animate attributeName="opacity" values="0;1" dur=".1s" begin="{b:.2f}s" fill="freeze"/>'
        f'<animateMotion dur="9s" begin="{b:.2f}s" repeatCount="indefinite" path="M{cx} {cy-r-16} a{r+16} {r+16} 0 1 1 -.01 0z"/></circle>'))
    return c


def tile(i: int, base: float, W: int = 290) -> Card:
    name, ic, label, title, sub, _ = TILES[i]
    nice = {"LINKEDIN": "LinkedIn"}.get(label, label.title())
    c = Card(name + ("-m" if W > 400 else ""), W, 150, f"{nice}: {title}", f"{nice}: {title}. {sub}.", base)
    c.frame(18, glow=False)
    c.add(f'<rect {c.at("sweep", 0.1)} x="1" y="1" width="{W - 2}" height="4" fill="{P["brand"]}"/>')
    c.add(f'<g transform="translate(24 24)"><g {c.at("pop", 0.15)}>{icon(ic, 0, 0, 26, P["brand"], 2)}</g></g>')
    c.text("jb5", label, 62, 43, 13, P["mute"], ls=2, anim="fade", off=0.2)
    mob = W > 400
    size = fit("sg7", title, 30 if mob else 26, W - 48)
    c.text("sg7", title, 24, 98, size, P["text"], anim="up", off=0.25)
    c.text("sg5", sub, 24, 128, fit("sg5", sub, 20 if mob else 16, W - 48, 12), P["mute"], anim="up", off=0.35)
    return c


def chart(base: float, data: dict) -> Card:
    days = [(dt.date.fromisoformat(d), n) for d, n in data.get("days", [])]
    have = bool(days)
    end = days[-1][0] if have else dt.date.today()
    mon = monthly(days, end)
    st = calc(days)
    total = sum(v for _, v in mon)
    if have:
        desc = (f"Contributions per month, {calendar.month_abbr[mon[0][0][1]]} {mon[0][0][0]} to {calendar.month_abbr[mon[-1][0][1]]} {mon[-1][0][0]}: "
                f"{total} in total. Current streak {st['current']} days, longest {st['longest']}, {st['active']} active days, "
                f"busiest day {fmt_date(st['busiest'][0])} with {st['busiest'][1]} contributions.")
    else:
        desc = "Contributions per month. Data appears after the first daily refresh."
    c = Card("chart", 900, 370, "Contributions per month", desc, base)
    c.frame()
    c.text("jb5", "// CONTRIBUTIONS PER MONTH", 40, 52, 15, P["brand"], ls=2, anim="up", off=0.1)
    big = f"{total:,}" if have else "—"
    big = clean("sg7", big)
    c.text("sg7", big, 40, 108, 46, P["text"], anim="up", off=0.2)
    if have:
        a, z = mon[0][0], mon[-1][0]
        sub = f"{calendar.month_abbr[a[1]]} {a[0]} – {calendar.month_abbr[z[1]]} {z[0]}"
    else:
        sub = "waiting for the first data refresh"
    c.text("sg5", sub, 40 + tw("sg7", big, 46) + 16, 108, 19, P["mute"], anim="up", off=0.3)
    if data.get("generated"):
        c.text("jb5", f"UPDATED {data['generated']}", 860, 52, 13, P["dim"], anchor="end", ls=1, anim="fade", off=0.2)

    # bars
    x0, base_y, top_y, bw, gap = 40, 300, 158, 28, 14
    peak = max((v for _, v in mon), default=0) or 1
    for g in range(4):
        y = base_y - (base_y - top_y) * g / 3
        c.add(f'<rect {c.at("fade", 0.3)} x="{x0-8}" y="{y:.1f}" width="{12*bw+11*gap+16}" height="1" fill="{P["line"]}"/>')
    for i, ((yy, mm), v) in enumerate(mon):
        h = max(3.0, (base_y - top_y) * v / peak) if have else 3.0
        x = x0 + i * (bw + gap)
        last = i == len(mon) - 1
        fill = P["brand"] if v == peak and have else P["deep"] if not last else P["glow"]
        c.add(f'<rect {c.at("grow", 0.35 + i * 0.07)} x="{x}" y="{base_y - h:.1f}" width="{bw}" height="{h:.1f}" rx="5" fill="{fill}"/>')
        if have and v:
            c.text("jb5", str(v), x + bw / 2, base_y - h - 9, 12, P["mute"], anchor="middle", anim="fade", off=0.9 + i * 0.07)
        c.text("jb5", calendar.month_abbr[mm].upper(), x + bw / 2, base_y + 22, 12, P["dim"], anchor="middle", ls=0.5, anim="fade", off=0.5 + i * 0.05)

    # stat boxes
    boxes = [
        ("CURRENT STREAK", str(st["current"]) if st else "—", "days"),
        ("LONGEST STREAK", str(st["longest"]) if st else "—", "days"),
        ("ACTIVE DAYS", str(st["active"]) if st else "—", "in the last year"),
        ("BUSIEST DAY", str(st["busiest"][1]) if st else "—", fmt_date(st["busiest"][0]) if st else "contributions"),
    ]
    for k, (label, val, sub) in enumerate(boxes):
        bx, by = 584 + (k % 2) * 148, 130 + (k // 2) * 112
        o = 0.5 + k * 0.15
        c.add(f'<g {c.at("up", o)}><rect x="{bx}" y="{by}" width="136" height="100" rx="14" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/>'
              f'<rect x="{bx+14}" y="{by+1}" width="40" height="3" rx="1.5" fill="{P["brand"]}"/></g>')
        c.text("jb5", label, bx + 14, by + 28, 11.5, P["mute"], ls=0.8, anim="up", off=o + 0.05)
        c.text("sg7", val, bx + 14, by + 68, 38, P["text"], anim="up", off=o + 0.1)
        c.text("jb5", sub, bx + 14, by + 88, 12, P["dim"], anim="up", off=o + 0.15)
    if data.get("generated"):
        b = c.base + 1.5
        c.add(c.smil(f'<circle cx="{860 - tw("jb5", "UPDATED " + data["generated"], 13, 1) - 14:.1f}" cy="47" r="3.5" fill="{P["brand"]}">'
                     f'<animate attributeName="opacity" values="1;.25;1" dur="2.2s" begin="{b:.2f}s" repeatCount="indefinite"/></circle>'))
    return c


LANG_COLORS = ["#FF1744", "#FF7A45", "#FFB020", "#F5F5F5", "#9CA3AF", "#C2003A", "#6B7280", "#4A0A12"]
LANG_SKIP = {"Jupyter Notebook"}  # notebooks store outputs and images, which would drown out the real code


def lang_shares(data: dict):
    """(rows, basis): rows = [(language, share 0-1)], largest first, top 7 plus 'Other'."""
    raw = {k: v for k, v in (data.get("languages") or {}).items() if k not in LANG_SKIP}
    basis = "bytes of code"
    if not raw:  # no byte stats yet: fall back to each repo's main language
        raw = defaultdict(int)
        for r in (data.get("repos") or {}).values():
            if r.get("language") and r["language"] not in LANG_SKIP:
                raw[r["language"]] += 1
        basis = "main language per repo"
    tot = sum(raw.values()) or 1
    ranked = sorted(raw.items(), key=lambda kv: -kv[1])
    top, rest = (ranked, []) if len(ranked) <= 8 else (ranked[:7], ranked[7:])
    rows = [(k, v / tot) for k, v in top]
    if rest:
        rows.append(("Other", sum(v for _, v in rest) / tot))
    return rows, basis


def languages_card(base: float, data: dict) -> Card:
    rows, basis = lang_shares(data)
    n_repos = len(data.get("repos") or {})
    desc = ("Languages across my repositories: " + ", ".join(f"{k} {v * 100:.1f}%" for k, v in rows) + f" ({basis}).") if rows \
        else "Language breakdown appears after the first daily refresh."
    c = Card("languages", 900, 336, "Languages used", desc, base)
    c.frame()
    c.text("jb5", "// LANGUAGES USED", 40, 52, 15, P["brand"], ls=2, anim="up", off=0.1)
    if rows:
        c.text("sg7", clean("sg7", rows[0][0]), 40, 108, 40, P["text"], anim="up", off=0.2)
        c.text("sg5", f"leads at {rows[0][1] * 100:.1f}%", 40 + tw("sg7", clean("sg7", rows[0][0]), 40) + 14, 108, 19, P["mute"], anim="up", off=0.3)
    c.text("jb5", f"{n_repos} REPOS · {basis.upper()}", 860, 52, 12, P["dim"], anchor="end", ls=1, anim="fade", off=0.2)

    # stacked bar: segments sweep in left to right
    x, bar_y, bar_w, gap = 40, 134, 820, 4
    usable = bar_w - gap * (len(rows) - 1)
    c.add(f'<rect {c.at("fade", 0.3)} x="40" y="{bar_y}" width="{bar_w}" height="26" rx="13" fill="{P["surf2"]}"/>')
    c.add('<defs><clipPath id="lb"><rect x="40" y="%d" width="%d" height="26" rx="13"/></clipPath></defs>' % (bar_y, bar_w))
    segs = []
    for i, (k, v) in enumerate(rows):
        w = max(6.0, usable * v)
        segs.append(f'<rect {c.at("sweep", 0.4 + i * 0.12)} x="{x:.1f}" y="{bar_y}" width="{w:.1f}" height="26" fill="{LANG_COLORS[i]}"/>')
        x += w + gap
    c.add('<g clip-path="url(#lb)">' + "".join(segs) + "</g>")

    # legend: 4 columns x 2 rows, each with its own mini bar
    cols, col_w, y0, row_h = 4, 205, 206, 62
    for i, (k, v) in enumerate(rows):
        cx, cy = 40 + (i % cols) * col_w, y0 + (i // cols) * row_h
        o = 0.6 + i * 0.1
        c.add(f'<circle {c.at("pop", o)} cx="{cx + 7}" cy="{cy - 5}" r="6" fill="{LANG_COLORS[i]}"/>')
        c.text("jb5", clean("jb5", k), cx + 22, cy, 15, P["soft"], anim="fade", off=o)
        c.text("sg7", f"{v * 100:.1f}%", cx + 22, cy + 26, 22, P["text"], anim="up", off=o + 0.05)
        c.add(f'<rect {c.at("fade", o)} x="{cx}" y="{cy + 38}" width="{col_w - 28}" height="4" rx="2" fill="{P["surf2"]}"/>')
        c.add(f'<rect {c.at("sweep", o + 0.1)} x="{cx}" y="{cy + 38}" width="{max(3.0, (col_w - 28) * v):.1f}" height="4" rx="2" fill="{LANG_COLORS[i]}"/>')
    return c


def section(i: int, kicker: str, title: str, base: float, W: int = 900) -> Card:
    """A slim heading bar. It carries its own dark background so it reads on GitHub's light theme too."""
    c = Card(f"section-{i}" + ("-m" if W < 600 else ""), W, 64, title, f"Section: {title}", base)
    c.frame(16, glow=False)
    c.text("jb7", kicker, 30, 41, 16, P["brand"], ls=1.5, anim="up")
    x = 30 + tw("jb7", clean("jb7", kicker), 16, 1.5) + 16
    c.text("sg7", title, round(x, 1), 44, 30, P["text"], anim="up", off=0.1)
    lx = x + tw("sg7", clean("sg7", title), 30) + 22
    c.add(f'<rect {c.at("sweep", 0.3)} x="{lx:.1f}" y="31" width="{max(0, W - 32 - lx):.1f}" height="2" rx="1" fill="{P["line"]}"/>')
    c.add(f'<rect {c.at("sweep", 0.3)} x="{lx:.1f}" y="31" width="64" height="2" rx="1" fill="{P["brand"]}"/>')
    return c


def about(base: float) -> Card:
    c = Card("about", 900, 250, "About me", f"About me. {ABOUT} {EDUCATION['degree']}, {EDUCATION['school']}, {EDUCATION['place']}.", base)
    c.frame()
    c.text("jb5", "// ABOUT ME", 40, 52, 15, P["brand"], ls=2, anim="up", off=0.1)
    for k, line in enumerate(wrap("sg5", ABOUT, 20, 520, 6)):
        c.text("sg5", line, 40, 94 + k * 30, 20, P["soft"], anim="up", off=0.2 + k * 0.08)
    e = EDUCATION
    c.add(f'<g {c.at("up", 0.4)}><rect x="620" y="38" width="240" height="176" rx="16" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/>'
          f'<rect x="636" y="39" width="44" height="3" rx="1.5" fill="{P["brand"]}"/></g>')
    c.text("jb5", "EDUCATION", 640, 72, 12, P["mute"], ls=1.5, anim="up", off=0.45)
    c.text("sg7", e["degree"], 640, 110, fit("sg7", e["degree"], 26, 200, 18), P["text"], anim="up", off=0.5)
    for k, line in enumerate(wrap("sg5", e["school"], 16, 200, 2)):
        c.text("sg5", line, 640, 136 + k * 21, 16, P["mute"], anim="up", off=0.55 + k * 0.05)
    c.text("jb5", e["place"], 640, 192, 12, P["dim"], anim="up", off=0.65)
    return c


def skills(base: float, W: int = 900) -> Card:
    mob = W < 600
    fs, ch, X = (18, 46, 32) if mob else (15, 40, 40)
    chips, x, y, row_h = [], X, 84, ch + 12
    for s in SKILLS:
        s = clean("jb5", s)
        w = tw("jb5", s, fs, 0.3) + 52
        if x + w > W - X:
            x, y = X, y + row_h
        chips.append((s, x, y, w))
        x += w + 12
    h = y + row_h + 14
    c = Card("skills" + ("-m" if mob else ""), W, h, "Tech stack", "Tech stack: " + ", ".join(SKILLS) + ".", base)
    c.frame()
    c.text("jb5", "// TECH STACK", X, 52, 15, P["brand"], ls=2, anim="up", off=0.1)
    for k, (s, cx, cy, w) in enumerate(chips):
        c.add(f'<g {c.at("pop", 0.2 + k * 0.06)}><rect x="{cx}" y="{cy}" width="{w:.1f}" height="{ch}" rx="{ch / 2}" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/>'
              f'<circle cx="{cx + 20}" cy="{cy + ch / 2}" r="4.5" fill="{P["brand"]}"/></g>')
        c.text("jb5", s, round(cx + 34, 1), round(cy + ch / 2 + fs * .35, 1), fs, P["soft"], ls=0.3, anim="fade", off=0.25 + k * 0.06)
    return c


def pinned_items(data: dict) -> list[dict]:
    """Pinned repos from the data file; falls back to the FEATURED list before the first refresh."""
    if data.get("pinned"):
        return data["pinned"]
    out = []
    for f in FEATURED:
        info = (data.get("repos") or {}).get(f["repo"], {})
        out.append(dict(name=f["title"], description=info.get("description") or f["blurb"], language=info.get("language"),
                        color=None, stars=info.get("stars"), forks=info.get("forks"),
                        url=info.get("url") or f"https://github.com/{GITHUB_USER}/{f['repo']}"))
    return out


def pin_tag(it: dict) -> str:
    return hashlib.sha1(json.dumps(it, sort_keys=True).encode()).hexdigest()[:8]


def pinned_card(i: int, base: float, it: dict) -> Card:
    name, desc = it["name"], (it.get("description") or "No description yet.")
    # the content hash gives a changed card a new URL, so GitHub's image cache can't show the old one
    tag = pin_tag(it)
    c = Card(f"pin-{i + 1}-{tag}", 440, 160, f"{name}: pinned repository", f"{name}. {desc}", base)
    c.frame(18, glow=False)
    c.add(f'<rect {c.at("sweep", 0.1)} x="1" y="1" width="438" height="3" fill="{P["brand"]}"/>')
    c.add(f'<g transform="translate(22 22)"><g {c.at("pop", 0.15)}>{icon("book", 0, 0, 22, P["brand"], 2)}</g></g>')
    c.text("sg7", name, 54, 40, fit("sg7", clean("sg7", name), 21, 330, 14), P["text"], anim="up", off=0.2)
    c.add(f'<g transform="translate(402 22)"><g {c.at("fade", 0.3)}>{icon("arrow", 0, 0, 18, P["mute"], 2.2)}</g></g>')
    for k, line in enumerate(wrap("sg5", desc, 15, 396, 2)):
        c.text("sg5", line, 22, 78 + k * 22, 15, P["mute"], anim="up", off=0.3 + k * 0.08)

    y, x = 138, 22
    lang = it.get("language")
    if lang:
        col = it.get("color") or P["brand"]
        col = col if len(col) == 7 and col.startswith("#") else P["brand"]
        c.add(f'<circle {c.at("pop", 0.5)} cx="{x + 5}" cy="{y - 4}" r="5.5" fill="{col}"/>')
        c.text("jb5", lang, x + 18, y, 12.5, P["mute"], anim="fade", off=0.5)
        x += 18 + tw("jb5", clean("jb5", lang), 12.5) + 22
    for name_, key in (("star", "stars"), ("fork", "forks")):
        if it.get(key) is None:
            continue
        c.add(f'<g {c.at("fade", 0.55)}>{icon(name_, x, y - 14, 17, P["brand"], 2)}</g>')
        s = str(it[key])
        c.text("jb7", s, x + 24, y, 12.5, P["text"], anim="fade", off=0.55)
        x += 24 + tw("jb7", s, 12.5) + 20
    return c


def article(i: int, base: float, a: dict) -> Card:
    """Half-width article card: date pill, big ghost number, two-line title, read prompt."""
    title = a["title"]
    date = dt.date.fromisoformat(a["date"]) if a.get("date") else None
    c = Card(f"art-{i + 1}", 440, 152, title, f"Article: {title}" + (f", {fmt_date(date)}" if date else ""), base)
    c.frame(20, glow=False)
    c.add(f'<rect {c.at("sweep", 0.05)} x="1" y="1" width="438" height="3" fill="{P["brand"]}"/>')
    num = f"{i + 1:02d}"
    c.add(f'<text class="sg7 a fade" style="--d:{c.d(0.1)}s" x="418" y="62" text-anchor="end" font-size="54" fill="none" stroke="{P["brand"]}" '
          f'stroke-opacity=".4" stroke-width="1.5">{num}</text>')
    c.chars["sg7"].update(num)
    label = fmt_date(date).upper() if date else "ARTICLE"
    pw = tw("jb5", clean("jb5", label), 12, 1) + 34
    c.add(f'<g {c.at("up", 0.05)}><rect x="22" y="20" width="{pw:.1f}" height="28" rx="14" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/>'
          f'<circle cx="38" cy="34" r="3.5" fill="{P["brand"]}"/></g>')
    c.text("jb5", label, 50, 38.5, 12, P["soft"], ls=1, anim="up", off=0.1)
    for k, line in enumerate(wrap("sg7", title, 18, 396, 2)):
        c.text("sg7", line, 22, 82 + k * 23, 18, P["text"], anim="up", off=0.15 + k * 0.05)
    c.add(f'<g transform="translate(22 124)"><g {c.at("fade", 0.3)}>{icon("arrow", 0, 0, 16, P["brand"], 2.4)}</g></g>')
    c.text("jb7", "READ", 44, 137, 12, P["brand"], ls=2, anim="fade", off=0.3)
    return c


def articles_more(i: int, base: float) -> Card:
    c = Card(f"art-{i + 1}", 440, 152, "All articles", "All articles on the TechTalk with Sourav blog.", base)
    c.frame(20, glow=False)
    c.add(f'<rect {c.at("sweep", 0.05)} x="1" y="1" width="438" height="3" fill="{P["deep"]}"/>')
    c.add(f'<g {c.at("pop", 0.1)}><circle cx="220" cy="60" r="26" fill="none" stroke="{P["brand"]}" stroke-width="2.5"/></g>')
    c.add(f'<g transform="translate(207 47)">{icon("arrow", 0, 0, 26, P["brand"], 2.2)}</g>')
    c.text("sg7", "All articles", 220, 118, 20, P["text"], anchor="middle", anim="up", off=0.15)
    c.text("jb5", "blog.sourav.com.bd", 220, 137, 12.5, P["mute"], anchor="middle", anim="up", off=0.2)
    return c


def footer(base: float) -> Card:
    c = Card("footer", 900, 130, "Let's build something", f"{FOOTER[0]} {FOOTER[1]}", base)
    c.frame()
    c.add(f'<rect {c.at("grow", 0.1)} x="1" y="26" width="4" height="78" rx="2" fill="{P["brand"]}"/>')
    c.text("sg7", FOOTER[0], 40, 66, 38, P["text"], anim="up", off=0.15)
    c.text("sg5", FOOTER[1], 40, 100, 19, P["mute"], anim="up", off=0.3)
    c.add(f'<g {c.at("pop", 0.4)}><circle cx="820" cy="65" r="30" fill="none" stroke="{P["brand"]}" stroke-width="3"/></g>')
    c.add(f'<g transform="translate(804 49)">{icon("arrow", 0, 0, 32, P["brand"], 2.2)}</g>')
    b = c.base + 1.2
    c.add(c.smil(f'<circle cx="820" cy="65" r="30" fill="none" stroke="{P["brand"]}" stroke-width="2" opacity="0">'
                 f'<animate attributeName="r" values="30;56" dur="3s" begin="{b:.2f}s" repeatCount="indefinite"/>'
                 f'<animate attributeName="opacity" values=".45;0" dur="3s" begin="{b:.2f}s" repeatCount="indefinite"/></circle>'))
    return c


def graph(base: float, data: dict) -> Card:
    days = [(dt.date.fromisoformat(d), n) for d, n in data.get("days", [])]
    counts = {d: n for d, n in days}
    end = days[-1][0] if days else dt.date.today()
    last_year = data.get("total") or sum(counts.values())
    years = {str(k): v for k, v in (data.get("years") or {}).items()}
    all_time = data.get("all_time") or sum(years.values())
    desc = (f"Contribution graph for the last year in red: {last_year} contributions in the last year"
            + (f", {all_time} all time." if all_time else ".") if days else "Contribution graph. Data appears after the first daily refresh.")
    c = Card("graph", 900, 368, "Contribution graph", desc, base)
    c.frame()
    c.text("jb5", "// CONTRIBUTION GRAPH", 40, 48, 15, P["brand"], ls=2, anim="up", off=0.1)
    head = f"{last_year:,} in the last year" if days else "waiting for the first data refresh"
    c.text("jb5", head, 860, 48, 13, P["mute"], anchor="end", ls=0.6, anim="up", off=0.15)

    nz = sorted(v for v in counts.values() if v > 0)
    mx = nz[-1] if nz else 1
    cuts = [mx * .25, mx * .5, mx * .75]

    def level(n: int) -> int:
        return 0 if n == 0 else 1 + bisect.bisect_left(cuts, n)

    gx, gy, pitch, cell = 92, 98, 14, 11
    first = end - dt.timedelta(days=(end.weekday() + 1) % 7) - dt.timedelta(weeks=52)
    last_label = -9
    for w in range(53):
        start = first + dt.timedelta(weeks=w)
        rects = ""
        for r in range(7):
            d = start + dt.timedelta(days=r)
            if d > end:
                break
            rects += f'<rect x="{gx + w * pitch}" y="{gy + r * pitch}" width="{cell}" height="{cell}" rx="2.5" fill="{RAMP[level(counts.get(d, 0))]}"/>'
        c.add(f'<g {c.at("up", 0.25 + w * 0.02)}>{rects}</g>')
        prev = start - dt.timedelta(weeks=1)
        if (w == 0 or start.month != prev.month) and w - last_label >= 3 and w <= 50:
            c.text("jb5", calendar.month_abbr[start.month].upper(), gx + w * pitch, gy - 12, 11, P["dim"], ls=0.5, anim="fade", off=0.4 + w * 0.02)
            last_label = w
    for r, lab in ((1, "MON"), (3, "WED"), (5, "FRI")):
        c.text("jb5", lab, 40, gy + r * pitch + 9, 10, P["dim"], ls=0.5, anim="fade", off=0.3)

    lx = 860 - 5 * pitch - tw("jb5", "MORE", 11, .5) - 8
    c.text("jb5", "MORE", 860, 226, 11, P["dim"], anchor="end", ls=0.5, anim="fade", off=1.0)
    for k in range(5):
        c.add(f'<rect {c.at("pop", 1.0 + k * 0.06)} x="{lx + k * pitch:.1f}" y="216" width="{cell}" height="{cell}" rx="2.5" fill="{RAMP[k]}"/>')
    c.text("jb5", "LESS", lx - 8, 226, 11, P["dim"], anchor="end", ls=0.5, anim="fade", off=1.0)

    # ---- all-time strip under the graph
    c.add(f'<rect {c.at("fade", 1.1)} x="40" y="248" width="820" height="1" fill="{P["line"]}"/>')
    c.text("jb5", "ALL-TIME CONTRIBUTIONS", 40, 282, 12, P["mute"], ls=1.4, anim="up", off=1.2)
    big = clean("sg7", f"{all_time:,}" if all_time else "—")
    c.text("sg7", big, 40, 334, 46, P["text"], anim="up", off=1.3)
    if all_time and data.get("joined"):
        j = dt.date.fromisoformat(data["joined"])
        sub = f"since {calendar.month_abbr[j.month]} {j.year}"
    else:
        sub = "waiting for the first data refresh" if not all_time else "since you joined"
    c.text("sg5", sub, round(40 + tw("sg7", big, 46) + 14, 1), 334, 18, P["mute"], anim="up", off=1.4)
    yrs = sorted(years.items())
    if yrs:
        colw = min(84.0, 440.0 / len(yrs))
        x0 = 860 - colw * len(yrs)
        peak = max(v for _, v in yrs) or 1
        for k, (y, v) in enumerate(yrs):
            bx = x0 + k * colw + colw / 2
            h = max(3.0, 36 * v / peak)
            base_y = 322
            c.add(f'<rect {c.at("grow", 1.3 + k * 0.1)} x="{bx - 9:.1f}" y="{322 - h:.1f}" width="18" height="{h:.1f}" rx="4" '
                  f'fill="{P["brand"] if v == peak else P["deep"]}"/>')
            c.text("jb5", f"{v:,}", round(bx, 1), round(322 - h - 7, 1), 11, P["mute"], anchor="middle", anim="fade", off=1.6 + k * 0.1)
            c.text("jb5", y, round(bx, 1), 346, 11, P["dim"], anchor="middle", anim="fade", off=1.5 + k * 0.1)

    b = c.base + 1.8
    gw = 53 * pitch
    c.defs.append(f'<linearGradient id="shim"><stop offset="0" stop-color="{P["glow"]}" stop-opacity="0"/><stop offset=".5" stop-color="{P["glow"]}" stop-opacity=".16"/><stop offset="1" stop-color="{P["glow"]}" stop-opacity="0"/></linearGradient>')
    c.defs.append(f'<clipPath id="gridclip"><rect x="{gx}" y="{gy}" width="{gw}" height="{7 * pitch}"/></clipPath>')
    c.add(c.smil(f'<g clip-path="url(#gridclip)"><rect y="{gy}" width="90" height="{7 * pitch}" fill="url(#shim)" x="{gx - 90}">'
                 f'<animate attributeName="x" values="{gx - 90};{gx + gw}" dur="6s" begin="{b:.2f}s" repeatCount="indefinite"/></rect></g>'))
    return c


# --------------------------------------------------------------------------- layout + README
# --------------------------------------------------------------------------- wrapped (year in review)
WEEKDAYS = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays", "Saturdays", "Sundays"]


def year_stats(data: dict) -> dict | None:
    """Everything the Wrapped cards show, from data["wrapped"] (exact calendar year) or, before the
    first refresh with it, the last-year calendar filtered to this year."""
    w = data.get("wrapped") or {}
    year = int(w.get("year") or (data.get("generated") or dt.date.today().isoformat())[:4])
    src = w.get("days") or data.get("days") or []
    days = [(dt.date.fromisoformat(d), n) for d, n in src if d.startswith(f"{year}-")]
    if not days:
        return None
    total = sum(n for _, n in days)
    best, run, start = (0, None, None), 0, None
    for d, n in days:
        if n > 0:
            start = d if run == 0 else start
            run += 1
            if run > best[0]:
                best = (run, start, d)
        else:
            run = 0
    months, wd = [0] * 12, [0] * 7
    for d, n in days:
        months[d.month - 1] += n
        wd[d.weekday()] += n
    active = sum(1 for _, n in days if n > 0)
    peak = max(range(12), key=lambda i: months[i])
    fav = max(range(7), key=lambda i: wd[i])
    weekend = (wd[5] + wd[6]) / total if total else 0
    prev = (data.get("years") or {}).get(str(year - 1))

    langs: dict[str, list] = {}
    for r in w.get("repos") or []:
        if r.get("language"):
            e = langs.setdefault(r["language"], [0, r.get("color")])
            e[0] += r["commits"]
    top_lang = max(langs.items(), key=lambda kv: kv[1][0]) if langs else None

    s = dict(year=year, days=days, through=days[-1][0], total=w.get("total") or total, active=active, ndays=len(days),
             streak=best, months=months, peak=peak, wd=wd, fav=fav, weekend=weekend, prev=prev,
             busiest=max(days, key=lambda x: x[1]), counts=None, repos=[], lang=top_lang)
    if "commits" in w:
        s["counts"] = [("COMMITS", w["commits"]), ("PULL REQUESTS", w["prs"]), ("ISSUES", w["issues"]),
                       ("NEW REPOS", w["new_repos"])]
        pub = [r for r in w.get("repos") or [] if r.get("name")]
        priv = [r for r in w.get("repos") or [] if not r.get("name")]
        if priv:  # private repos stay anonymous: one combined row
            pub.append({"name": None, "commits": sum(r["commits"] for r in priv), "count": len(priv)})
        s["repos"] = sorted(pub, key=lambda r: -r["commits"])[:4]

    # a light-hearted "developer type", first rule that fits wins
    if best[0] >= 30:
        s["type"] = ("THE STREAK MACHINE", f"{best[0]} days in a row without missing one")
    elif weekend >= 0.35:
        s["type"] = ("THE WEEKEND WARRIOR", f"{round(weekend * 100)}% of the work landed on weekends")
    elif total and months[peak] / total >= 0.25:
        s["type"] = ("THE SPRINTER", f"{round(months[peak] / total * 100)}% of the year happened in {calendar.month_name[peak + 1]}")
    elif active / len(days) >= 0.6:
        s["type"] = ("THE DAILY SHIPPER", f"active on {round(active / len(days) * 100)}% of days")
    else:
        s["type"] = ("THE STEADY BUILDER", f"{active} active days, one commit at a time")
    return s


def wrapped_card(base: float, s: dict | None, data: dict, W: int = 900) -> Card:
    """Short year-in-review: headline number, developer type, four key numbers, month bars."""
    mob = W < 600
    if not s:
        c = Card("wrapped-empty" + ("-m" if mob else ""), W, 140, "Wrapped", "Wrapped appears after the first data refresh.", base)
        c.frame()
        c.text("sg5", "Wrapped appears after the next refresh.", 32, 78, 20, P["mute"])
        return c
    yr, thru = s["year"], s["through"]
    span = (f"JAN 1 - DEC 31, {yr}" if thru >= dt.date(yr, 12, 31)
            else f"JAN 1 - {calendar.month_abbr[thru.month].upper()} {thru.day}, {yr}")
    st_len, st_a, st_b = s["streak"]
    bd, bn = s["busiest"]
    peak = s["peak"]
    desc = (f"{yr} Wrapped ({span.title()}): {s['total']:,} contributions, {s['active']} active days, "
            f"longest streak {st_len} days, peak month {calendar.month_name[peak + 1]} with {s['months'][peak]:,}, "
            f"busiest day {fmt_date(bd)} with {bn}. Developer type: {s['type'][0].title()}.")
    pct = round(s["active"] / s["ndays"] * 100)
    st_sub = f"{calendar.month_abbr[st_a.month]} {st_a.day} - {calendar.month_abbr[st_b.month]} {st_b.day}" if st_a else "days"
    if s["counts"]:
        nums = [("COMMITS", f"{s['counts'][0][1]:,}", None), ("PULL REQUESTS", f"{s['counts'][1][1]:,}", None)]
    else:
        nums = [("BUSIEST DAY", str(bn), fmt_date(bd)), ("PEAK MONTH", calendar.month_abbr[peak + 1], f"{s['months'][peak]:,}")]
    nums += [("LONGEST STREAK", f"{st_len} days", st_sub), ("ACTIVE DAYS", str(s["active"]), f"{pct}% of days")]
    per_day = s["total"] / max(1, s["ndays"])
    line = f"About {per_day:.1f} a day"
    if s["prev"] and s["total"] / s["prev"] >= 1.15:
        line += f", {s['total'] / s['prev']:.1f}x my {yr - 1} ({s['prev']:,})."
    elif s["prev"]:
        line += f". {yr - 1}: {s['prev']:,}."
    else:
        line += "."
    t_name, t_why = s["type"]

    # layout numbers for the two widths
    if mob:
        nl, wl = wrap("sg7", t_name, 24, W - 104, 2), wrap("sg5", t_why, 16, W - 104, 2)
        ll = wrap("sg5", line, 18, W - 64, 2)
        badge_y = 236 + len(ll) * 26
        bh = 64 + len(nl) * 28 + len(wl) * 21
        tiles_y = badge_y + bh + 20
        tw_, th, cols = (W - 76) / 2, 104, 2
        months_y = tiles_y + 2 * th + 12 + 44
    else:
        nl, wl = wrap("sg7", t_name, 22, 216, 2), wrap("sg5", t_why, 13.5, 216, 2)
        ll = [line]
        bh = 66 + len(nl) * 26 + len(wl) * 18
        tiles_y, tw_, th, cols = 300, 195, 100, 4
        months_y = tiles_y + th + 52
    bar_top, bar_base = months_y + 28, months_y + (130 if mob else 104)
    H = bar_base + (64 if mob else 56)

    tag = hashlib.sha1(json.dumps([desc, s["counts"], W], default=str).encode()).hexdigest()[:8]
    c = Card(f"wrapped-{yr}-{tag}" + ("-m" if mob else ""), W, H, f"{yr} Wrapped", desc, base)
    c.defs.append(f'<linearGradient id="wh" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{P["deep"]}" stop-opacity=".35"/>'
                  f'<stop offset="1" stop-color="{P["deep"]}" stop-opacity="0"/></linearGradient>')
    c.frame()
    c.add(f'<rect width="{W}" height="300" fill="url(#wh)"/>')
    X, R = 32 if mob else 40, W - (32 if mob else 40)

    c.text("jb7", f"// {yr} WRAPPED", X, 52, 15, P["brand"], ls=2, anim="up", off=0.1)
    c.text("jb5", span if not mob else span.replace(f", {yr}", ""), R, 52, 12 if mob else 13, P["dim"], anchor="end", ls=1, anim="fade", off=0.15)
    c.text("sg5", "This year I made", X, 100 if mob else 104, 21, P["mute"], anim="up", off=0.2)
    c.text("sg7", f"{s['total']:,}", X - 4, 180 if mob else 188, 84 if mob else 92, P["text"], anim="up", off=0.3)
    c.text("sg7", "contributions", X, 214 if mob else 224, 26, P["brand"], anim="up", off=0.4)
    for k, ln in enumerate(ll):
        c.text("sg5", ln, X, (250 if mob else 260) + k * 26, 18, P["soft"], anim="up", off=0.5)

    # developer type badge: right of the number on desktop, full width under it on mobile
    bx, by, bw = (X, badge_y, W - 2 * X) if mob else (604, 84, 256)
    c.add(f'<g {c.at("pop", 0.6)}><rect x="{bx}" y="{by}" width="{bw}" height="{bh}" rx="18" fill="{P["surf2"]}" stroke="{P["brand"]}" stroke-width="2"/>'
          f'<rect x="{bx + 20}" y="{by + 1}" width="44" height="3" rx="1.5" fill="{P["brand"]}"/></g>')
    c.text("jb5", "DEVELOPER TYPE", bx + 20, by + 30, 12, P["mute"], ls=1.5, anim="fade", off=0.7)
    nsz, wsz = (24, 16) if mob else (22, 13.5)
    for k, ln in enumerate(nl):
        c.text("sg7", ln, bx + 20, by + 62 + k * (nsz + 4), nsz, P["text"], anim="up", off=0.75)
    for k, ln in enumerate(wl):
        c.text("sg5", ln, bx + 20, by + 62 + len(nl) * (nsz + 4) + 2 + k * (wsz + 5), wsz, P["mute"], anim="fade", off=0.8)

    for k, (label, val, sub) in enumerate(nums):
        x = X + (k % cols) * (tw_ + 12)
        y = tiles_y + (k // cols) * (th + 12)
        o = 0.9 + k * 0.08
        c.add(f'<g {c.at("up", o)}><rect x="{x:.1f}" y="{y}" width="{tw_:.1f}" height="{th}" rx="16" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/>'
              f'<rect x="{x + 16:.1f}" y="{y + 1}" width="40" height="3" rx="1.5" fill="{P["brand"]}"/></g>')
        c.text("jb5", label, round(x + 16, 1), y + 30, 12, P["mute"], ls=0.8, anim="up", off=o)
        c.text("sg7", val, round(x + 16, 1), y + 70, fit("sg7", clean("sg7", val), 34, tw_ - 32, 20), P["text"], anim="up", off=o + 0.05)
        if sub:
            c.text("jb5", sub, round(x + 16, 1), y + 92, 12, P["dim"], anim="up", off=o + 0.1)

    c.text("jb5", "// MONTH BY MONTH", X, months_y, 14, P["brand"], ls=2, anim="up", off=1.2)
    if not mob:
        c.text("sg5", f"Peak: {calendar.month_name[peak + 1]} ({s['months'][peak]:,})  ·  busiest day: {fmt_date(bd)} ({bn})",
               R, months_y, 15, P["mute"], anchor="end", anim="fade", off=1.25)
    mx = max(s["months"]) or 1
    gap = 9 if mob else 14
    bw_ = (R - X - 11 * gap) / 12
    for i, v in enumerate(s["months"]):
        x = X + i * (bw_ + gap)
        future = dt.date(yr, i + 1, 1) > thru
        h = 3 if future or not v else max(4, (bar_base - bar_top) * v / mx)
        fill = P["surf2"] if future else P["brand"] if i == peak else P["deep"]
        c.add(f'<rect {c.at("grow", 1.3 + i * 0.04)} x="{x:.1f}" y="{bar_base - h:.1f}" width="{bw_:.1f}" height="{h:.1f}" rx="5" fill="{fill}"/>')
        if i == peak:
            c.text("jb7", f"{v:,}", round(x + bw_ / 2, 1), round(bar_base - h - 8, 1), 13, P["text"], anchor="middle", anim="fade", off=1.6)
        lab = calendar.month_abbr[i + 1][0] if mob else calendar.month_abbr[i + 1].upper()
        c.text("jb5", lab, round(x + bw_ / 2, 1), bar_base + 22, 13 if mob else 12, P["text"] if i == peak else P["dim"], anchor="middle", anim="fade", off=1.4)
    if mob:
        c.text("sg5", f"Peak: {calendar.month_name[peak + 1]}  ·  busiest day: {calendar.month_abbr[bd.month]} {bd.day} ({bn})",
               X, bar_base + 50, 15, P["mute"], anim="fade", off=1.5)
    return c


def wrapped_button(base: float, s: dict | None, W: int = 900) -> Card:
    """The banner inside <summary>. GitHub's own arrow next to it shows open / closed (it flips when clicked)."""
    mob = W < 600
    year = s["year"] if s else dt.date.today().year
    desc = (f"{year} Wrapped: my year in code. {s['total']:,} contributions. Click to open or close."
            if s else f"{year} Wrapped: my year in code. Click to open or close.")
    tag = hashlib.sha1((desc + str(W)).encode()).hexdigest()[:8]
    H = 104 if mob else 112
    c = Card(f"wrapped-{year}-button-{tag}" + ("-m" if mob else ""), W, H, f"{year} Wrapped", desc, base)
    c.defs.append(f'<linearGradient id="wg" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{P["deep"]}" stop-opacity=".55"/>'
                  f'<stop offset=".6" stop-color="{P["deep"]}" stop-opacity=".12"/><stop offset="1" stop-color="{P["deep"]}" stop-opacity="0"/></linearGradient>')
    c.frame(20)
    c.add(f'<rect width="{W}" height="{H}" fill="url(#wg)"/>')
    g, cy = (56 if mob else 64), H / 2
    c.add(f'<g {c.at("pop", 0.1)}><rect x="24" y="{cy - g / 2}" width="{g}" height="{g}" rx="16" fill="{P["brand"]}"/>'
          f'{icon("gift", 24 + g * .18, cy - g * .32, g * .64, "#FFFFFF", 2.2)}</g>')
    c.add(c.smil(f'<circle cx="{24 + g / 2}" cy="{cy}" r="{g / 2}" fill="none" stroke="{P["brand"]}" stroke-width="2" opacity="0">'
                 f'<animate attributeName="r" values="{g / 2};{g / 2 + 16}" dur="2.4s" begin="{c.base + 1:.2f}s" repeatCount="indefinite"/>'
                 f'<animate attributeName="opacity" values=".7;0" dur="2.4s" begin="{c.base + 1:.2f}s" repeatCount="indefinite"/></circle>'))
    tx = 24 + g + 18
    kick = f"// {year} WRAPPED" + (f" · {s['total']:,}" if s and mob else "")
    c.text("jb7", kick, tx, cy - 10, 13 if mob else 14, P["brand"], ls=1.5, anim="up", off=0.15)
    c.text("sg7", "My year in code", tx, cy + 22, 25 if mob else 30, P["text"], anim="up", off=0.25)
    if s and not mob:
        c.text("sg7", f"{s['total']:,}", W - 40, cy + 2, 34, P["text"], anchor="end", anim="up", off=0.35)
        c.text("jb5", "CONTRIBUTIONS", W - 40, cy + 24, 11.5, P["mute"], anchor="end", ls=1, anim="up", off=0.4)
    return c


# --------------------------------------------------------------------------- mobile (phone) variants
MW, PW = 480, 300  # full-width and half-width (two per row) phone layouts


def hero_m(base: float) -> Card:
    tl = wrap("sg5", PROFILE["tagline"], 20, 400, 3)
    pills, rowsx, x = [], [[]], 0
    for p_ in PROFILE["pills"]:
        p_ = clean("jb5", p_)
        w = tw("jb5", p_, 15, 0.5) + 30
        if x + w > 420 and rowsx[-1]:
            rowsx.append([]); x = 0
        rowsx[-1].append((p_, w)); x += w + 10
    py = 392 + len(tl) * 28
    H = py + len(rowsx) * 46 + 24
    c = Card("hero-m", MW, H, PROFILE["name"], f"{PROFILE['name']}. {PROFILE['tagline']}", base)
    c.defs.append(f'<pattern id="grid" width="30" height="30" patternUnits="userSpaceOnUse"><path d="M30 0H0V30" fill="none" stroke="#fff" stroke-opacity=".035"/></pattern>')
    c.frame()
    c.add(f'<rect width="{MW}" height="{H}" fill="url(#grid)"/>')
    cx, cy, r = 240, 128, 78
    uri = portrait_uri()
    c.add(f'<circle cx="{cx}" cy="{cy}" r="{r + 14}" fill="none" stroke="{P["line"]}" stroke-width="2" stroke-dasharray="3 9"/>')
    if uri:
        c.defs.append(f'<clipPath id="pf"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>')
        c.add(f'<image {c.at("fade", 0.2)} href="{uri}" x="{cx - r}" y="{cy - r}" width="{r * 2}" height="{r * 2}" preserveAspectRatio="xMidYMid slice" clip-path="url(#pf)"/>')
    else:
        c.add(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{P["surf2"]}"/>')
        c.text("sg7", PROFILE["initials"], cx, cy + 20, 58, P["brand"], anchor="middle")
    c.add(f'<circle class="a draw" style="--d:{c.d(0.3)}s" pathLength="1" cx="{cx}" cy="{cy}" r="{r + 7}" fill="none" stroke="{P["brand"]}" stroke-width="3" stroke-linecap="round" transform="rotate(-90 {cx} {cy})"/>')
    c.text("jb5", PROFILE["kicker"], 240, 258, 16, P["brand"], anchor="middle", ls=2, anim="up", off=0.3)
    c.text("sg7", PROFILE["name"], 240, 316, fit("sg7", PROFILE["name"], 52, 420, 30), P["text"], anchor="middle", anim="up", off=0.4)
    c.add(f'<rect {c.at("sweep", 0.6)} x="204" y="334" width="72" height="4" rx="2" fill="{P["brand"]}"/>')
    for k, ln in enumerate(tl):
        c.text("sg5", ln, 240, 376 + k * 28, 20, P["mute"], anchor="middle", anim="up", off=0.5 + k * 0.08)
    for ri, row in enumerate(rowsx):
        tot = sum(w for _, w in row) + 10 * (len(row) - 1)
        x = 240 - tot / 2
        for k, (lab, w) in enumerate(row):
            y = py + ri * 46
            c.add(f'<g {c.at("up", 0.8 + k * 0.1)}><rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="34" rx="17" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/></g>')
            c.text("jb5", lab, round(x + 15, 1), y + 22, 15, P["mute"], ls=0.5, anim="up", off=0.85 + k * 0.1)
            x += w + 10
    return c


def about_m(base: float) -> Card:
    lines = wrap("sg5", ABOUT, 20, 416, 12)
    e = EDUCATION
    ey = 96 + len(lines) * 30
    H = ey + 172
    c = Card("about-m", MW, H, "About me", f"About me. {ABOUT} {e['degree']}, {e['school']}, {e['place']}.", base)
    c.frame()
    c.text("jb5", "// ABOUT ME", 32, 52, 15, P["brand"], ls=2, anim="up", off=0.1)
    for k, ln in enumerate(lines):
        c.text("sg5", ln, 32, 94 + k * 30, 20, P["soft"], anim="up", off=0.2 + k * 0.05)
    c.add(f'<g {c.at("up", 0.4)}><rect x="32" y="{ey}" width="416" height="140" rx="16" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/>'
          f'<rect x="48" y="{ey + 1}" width="44" height="3" rx="1.5" fill="{P["brand"]}"/></g>')
    c.text("jb5", "EDUCATION", 52, ey + 32, 12, P["mute"], ls=1.5, anim="up", off=0.45)
    c.text("sg7", e["degree"], 52, ey + 68, 26, P["text"], anim="up", off=0.5)
    c.text("sg5", e["school"], 52, ey + 96, fit("sg5", e["school"], 18, 376, 13), P["mute"], anim="up", off=0.55)
    c.text("jb5", e["place"], 52, ey + 122, 12.5, P["dim"], anim="up", off=0.6)
    return c


def chart_m(base: float, data: dict) -> Card:
    days = [(dt.date.fromisoformat(d), n) for d, n in data.get("days", [])]
    end = days[-1][0] if days else dt.date.today()
    mon = monthly(days, end)
    st = calc(days)
    total = sum(v for _, v in mon)
    c = Card("chart-m", MW, 560, "Contributions per month", f"Contributions per month: {total} in the last 12 months.", base)
    c.frame()
    c.text("jb5", "// CONTRIBUTIONS", 32, 52, 15, P["brand"], ls=2, anim="up", off=0.1)
    c.text("sg7", f"{total:,}" if days else "-", 32, 108, 46, P["text"], anim="up", off=0.2)
    if days:
        a, z = mon[0][0], mon[-1][0]
        c.text("sg5", f"{calendar.month_abbr[a[1]]} {a[0]} - {calendar.month_abbr[z[1]]} {z[0]}", 32, 138, 18, P["mute"], anim="up", off=0.3)
    top, bot, gap = 178, 300, 9
    bw = (416 - 11 * gap) / 12
    peak = max((v for _, v in mon), default=0) or 1
    for i, ((yy, mm), v) in enumerate(mon):
        h = max(3.0, (bot - top) * v / peak) if days else 3.0
        x = 32 + i * (bw + gap)
        c.add(f'<rect {c.at("grow", 0.35 + i * 0.05)} x="{x:.1f}" y="{bot - h:.1f}" width="{bw:.1f}" height="{h:.1f}" rx="4" fill="{P["brand"] if v == peak else P["deep"]}"/>')
        if v == peak and days:
            c.text("jb7", str(v), round(x + bw / 2, 1), round(bot - h - 8, 1), 13, P["text"], anchor="middle", anim="fade", off=0.8)
        c.text("jb5", calendar.month_abbr[mm][0], round(x + bw / 2, 1), bot + 22, 13, P["dim"], anchor="middle", anim="fade", off=0.5)
    boxes = [("CURRENT STREAK", str(st["current"]) if st else "-", "days"), ("LONGEST STREAK", str(st["longest"]) if st else "-", "days"),
             ("ACTIVE DAYS", str(st["active"]) if st else "-", "last 12 months"),
             ("BUSIEST DAY", str(st["busiest"][1]) if st else "-", fmt_date(st["busiest"][0]) if st else "")]
    for k, (lab, val, sub) in enumerate(boxes):
        bx, by = 32 + (k % 2) * 212, 352 + (k // 2) * 102
        o = 0.6 + k * 0.1
        c.add(f'<g {c.at("up", o)}><rect x="{bx}" y="{by}" width="204" height="92" rx="14" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/>'
              f'<rect x="{bx + 14}" y="{by + 1}" width="40" height="3" rx="1.5" fill="{P["brand"]}"/></g>')
        c.text("jb5", lab, bx + 14, by + 27, 12, P["mute"], ls=0.8, anim="up", off=o)
        c.text("sg7", val, bx + 14, by + 64, 32, P["text"], anim="up", off=o + 0.05)
        c.text("jb5", sub, bx + 14, by + 83, 12, P["dim"], anim="up", off=o + 0.1)
    return c


def languages_m(base: float, data: dict) -> Card:
    rows, basis = lang_shares(data)
    H = 190 + ((len(rows) + 1) // 2) * 64 + 10
    c = Card("languages-m", MW, H, "Languages used", "Languages: " + ", ".join(f"{k} {v * 100:.1f}%" for k, v in rows) + ".", base)
    c.frame()
    c.text("jb5", "// LANGUAGES", 32, 52, 15, P["brand"], ls=2, anim="up", off=0.1)
    if rows:
        c.text("sg7", rows[0][0], 32, 104, 38, P["text"], anim="up", off=0.2)
        c.text("sg5", f"leads at {rows[0][1] * 100:.1f}%", 32, 132, 18, P["mute"], anim="up", off=0.3)
    x, y, wbar, gap = 32, 152, 416, 4
    usable = wbar - gap * (len(rows) - 1)
    c.add(f'<rect x="32" y="{y}" width="{wbar}" height="22" rx="11" fill="{P["surf2"]}"/>')
    c.add(f'<defs><clipPath id="lb"><rect x="32" y="{y}" width="{wbar}" height="22" rx="11"/></clipPath></defs>')
    segs = ""
    for i, (k, v) in enumerate(rows):
        w = max(6.0, usable * v)
        segs += f'<rect {c.at("sweep", 0.4 + i * 0.1)} x="{x:.1f}" y="{y}" width="{w:.1f}" height="22" fill="{LANG_COLORS[i]}"/>'
        x += w + gap
    c.add(f'<g clip-path="url(#lb)">{segs}</g>')
    for i, (k, v) in enumerate(rows):
        cx, cy = 32 + (i % 2) * 212, 222 + (i // 2) * 64
        o = 0.6 + i * 0.08
        c.add(f'<circle {c.at("pop", o)} cx="{cx + 7}" cy="{cy - 5}" r="6" fill="{LANG_COLORS[i]}"/>')
        c.text("jb5", k, cx + 22, cy, 16, P["soft"], anim="fade", off=o)
        c.text("sg7", f"{v * 100:.1f}%", cx + 22, cy + 28, 22, P["text"], anim="up", off=o)
    return c


def graph_m(base: float, data: dict) -> Card:
    """Last 26 weeks of the contribution graph plus the all-time total."""
    days = [(dt.date.fromisoformat(d), n) for d, n in data.get("days", [])]
    counts = dict(days)
    end = days[-1][0] if days else dt.date.today()
    years = {str(k): v for k, v in (data.get("years") or {}).items()}
    all_time = data.get("all_time") or sum(years.values())
    c = Card("graph-m", MW, 400, "Contribution graph", f"Contribution graph, last 26 weeks. {all_time:,} contributions all time.", base)
    c.frame()
    c.text("jb5", "// LAST 6 MONTHS", 32, 50, 15, P["brand"], ls=2, anim="up", off=0.1)
    nz = sorted(v for v in counts.values() if v > 0)
    mx = nz[-1] if nz else 1
    cuts = [mx * .25, mx * .5, mx * .75]
    gx, gy, pitch, cell = 64, 92, 14.6, 11.6
    first = end - dt.timedelta(days=(end.weekday() + 1) % 7) - dt.timedelta(weeks=25)
    last = -9
    for w in range(26):
        start = first + dt.timedelta(weeks=w)
        rects = ""
        for r_ in range(7):
            d = start + dt.timedelta(days=r_)
            if d > end:
                break
            n = counts.get(d, 0)
            lv = 0 if n == 0 else 1 + bisect.bisect_left(cuts, n)
            rects += f'<rect x="{gx + w * pitch:.1f}" y="{gy + r_ * pitch:.1f}" width="{cell}" height="{cell}" rx="2.5" fill="{RAMP[lv]}"/>'
        c.add(f'<g {c.at("up", 0.2 + w * 0.02)}>{rects}</g>')
        if (w == 0 or start.month != (start - dt.timedelta(weeks=1)).month) and w - last >= 3 and w <= 23:
            c.text("jb5", calendar.month_abbr[start.month].upper(), round(gx + w * pitch, 1), gy - 12, 12, P["dim"], anim="fade", off=0.3)
            last = w
    for r_, lab in ((1, "M"), (3, "W"), (5, "F")):
        c.text("jb5", lab, 36, round(gy + r_ * pitch + 10, 1), 12, P["dim"], anim="fade", off=0.3)
    c.add(f'<rect x="32" y="218" width="416" height="1" fill="{P["line"]}"/>')
    c.text("jb5", "ALL-TIME CONTRIBUTIONS", 32, 252, 12.5, P["mute"], ls=1.4, anim="up", off=0.9)
    big = f"{all_time:,}" if all_time else "-"
    c.text("sg7", big, 32, 300, 44, P["text"], anim="up", off=1.0)
    if data.get("joined"):
        j = dt.date.fromisoformat(data["joined"])
        c.text("sg5", f"since {calendar.month_abbr[j.month]} {j.year}", 32, 330, 17, P["mute"], anim="up", off=1.1)
    yrs = sorted(years.items())
    if yrs:
        colw = min(52.0, 220.0 / len(yrs))
        x0 = 448 - colw * len(yrs)
        pk = max(v for _, v in yrs) or 1
        for k, (y, v) in enumerate(yrs):
            bx = x0 + k * colw + colw / 2
            h = max(3.0, 70 * v / pk)
            c.add(f'<rect {c.at("grow", 1.1 + k * 0.08)} x="{bx - 9:.1f}" y="{340 - h:.1f}" width="18" height="{h:.1f}" rx="4" fill="{P["brand"] if v == pk else P["deep"]}"/>')
            c.text("jb5", f"{v:,}", round(bx, 1), round(340 - h - 7, 1), 11.5, P["mute"], anchor="middle", anim="fade", off=1.3)
            c.text("jb5", "'" + y[2:], round(bx, 1), 362, 12, P["dim"], anchor="middle", anim="fade", off=1.2)
    return c


def footer_m(base: float) -> Card:
    t = wrap("sg7", FOOTER[0], 34, 400, 2)
    s_ = wrap("sg5", FOOTER[1], 19, 400, 2)
    H = 60 + len(t) * 40 + len(s_) * 26 + 16
    c = Card("footer-m", MW, H, "Let's build something", f"{FOOTER[0]} {FOOTER[1]}", base)
    c.frame()
    c.add(f'<rect {c.at("grow", 0.1)} x="1" y="26" width="4" height="{H - 52}" rx="2" fill="{P["brand"]}"/>')
    for k, ln in enumerate(t):
        c.text("sg7", ln, 32, 66 + k * 40, 34, P["text"], anim="up", off=0.15)
    for k, ln in enumerate(s_):
        c.text("sg5", ln, 32, 66 + len(t) * 40 + 4 + k * 26, 19, P["mute"], anim="up", off=0.3)
    return c


def name_lines(s: str, size: float, maxw: float, maxlines: int = 3) -> list[str]:
    """Wrap a repo name at spaces, hyphens and underscores (repo names rarely have spaces)."""
    s = clean("sg7", s)
    parts = re.findall(r"[^\s_-]+[\s_-]*", s) or [s]
    lines, cur = [], ""
    for p_ in parts:
        if cur and tw("sg7", (cur + p_).rstrip(), size) > maxw:
            lines.append(cur.rstrip()); cur = p_
        else:
            cur += p_
    lines.append(cur.rstrip())
    return lines[:maxlines]


def pinned_card_m(i: int, base: float, it: dict, tag: str) -> Card:
    name, desc = it["name"], (it.get("description") or "No description yet.")
    nl = name_lines(name, 24, 256)
    dl = wrap("sg5", desc, 19, 256, 4 if len(nl) == 1 else 3)
    c = Card(f"pin-{i + 1}-{tag}-m", PW, 330, f"{name}: pinned repository", f"{name}. {desc}", base)
    c.frame(20, glow=False)
    c.add(f'<rect {c.at("sweep", 0.1)} x="1" y="1" width="{PW - 2}" height="4" fill="{P["brand"]}"/>')
    c.add(f'<g transform="translate(22 24)"><g {c.at("pop", 0.15)}>{icon("book", 0, 0, 28, P["brand"], 2)}</g></g>')
    c.add(f'<g transform="translate(252 26)"><g {c.at("fade", 0.3)}>{icon("arrow", 0, 0, 24, P["mute"], 2.2)}</g></g>')
    for k, ln in enumerate(nl):
        c.text("sg7", ln, 22, 92 + k * 29, 24, P["text"], anim="up", off=0.2)
    y0 = 92 + len(nl) * 29 + 10
    for k, ln in enumerate(dl):
        c.text("sg5", ln, 22, y0 + k * 25, 19, P["mute"], anim="up", off=0.3)
    y, x = 304, 22
    lang = it.get("language")
    if lang:
        col = it.get("color") or P["brand"]
        col = col if len(col) == 7 and col.startswith("#") else P["brand"]
        c.add(f'<circle {c.at("pop", 0.5)} cx="{x + 7}" cy="{y - 6}" r="7" fill="{col}"/>')
        lab = clean("jb5", lang)
        c.text("jb5", lab, x + 22, y, 17, P["mute"], anim="fade", off=0.5)
        x += 22 + tw("jb5", lab, 17) + 18
    if it.get("stars") is not None and x < 220:
        c.add(f'<g {c.at("fade", 0.55)}>{icon("star", x, y - 19, 21, P["brand"], 2)}</g>')
        c.text("jb7", str(it["stars"]), x + 27, y, 17, P["text"], anim="fade", off=0.55)
    return c


def article_m(i: int, base: float, a: dict) -> Card:
    title = a["title"]
    date = dt.date.fromisoformat(a["date"]) if a.get("date") else None
    c = Card(f"art-{i + 1}-m", PW, 300, title, f"Article: {title}" + (f", {fmt_date(date)}" if date else ""), base)
    c.frame(20, glow=False)
    c.add(f'<rect {c.at("sweep", 0.05)} x="1" y="1" width="{PW - 2}" height="4" fill="{P["brand"]}"/>')
    num = f"{i + 1:02d}"
    c.add(f'<text class="sg7 a fade" style="--d:{c.d(0.1)}s" x="280" y="70" text-anchor="end" font-size="58" fill="none" stroke="{P["brand"]}" '
          f'stroke-opacity=".4" stroke-width="1.5">{num}</text>')
    c.chars["sg7"].update(num)
    label = (f"{calendar.month_abbr[date.month]} {date.day}".upper() if date else "ARTICLE")
    pw = tw("jb5", clean("jb5", label), 16, 1) + 40
    c.add(f'<g {c.at("up", 0.05)}><rect x="22" y="24" width="{pw:.1f}" height="36" rx="18" fill="{P["surf2"]}" stroke="{P["line"]}" stroke-width="2"/>'
          f'<circle cx="40" cy="42" r="4" fill="{P["brand"]}"/></g>')
    c.text("jb5", label, 54, 47.5, 16, P["soft"], ls=1, anim="up", off=0.1)
    for k, ln in enumerate(wrap("sg7", title, 22, 256, 6)):
        c.text("sg7", ln, 22, 104 + k * 28, 22, P["text"], anim="up", off=0.15)
    c.add(f'<g transform="translate(22 258)"><g {c.at("fade", 0.3)}>{icon("arrow", 0, 0, 20, P["brand"], 2.4)}</g></g>')
    c.text("jb7", "READ", 50, 275, 17, P["brand"], ls=2, anim="fade", off=0.3)
    return c


def articles_more_m(i: int, base: float) -> Card:
    c = Card(f"art-{i + 1}-m", PW, 300, "All articles", "All articles on the TechTalk with Sourav blog.", base)
    c.frame(20, glow=False)
    c.add(f'<rect {c.at("sweep", 0.05)} x="1" y="1" width="{PW - 2}" height="4" fill="{P["deep"]}"/>')
    c.add(f'<g {c.at("pop", 0.1)}><circle cx="150" cy="118" r="38" fill="none" stroke="{P["brand"]}" stroke-width="3"/></g>')
    c.add(f'<g transform="translate(131 99)">{icon("arrow", 0, 0, 38, P["brand"], 2.2)}</g>')
    c.text("sg7", "All articles", 150, 204, 28, P["text"], anchor="middle", anim="up", off=0.15)
    c.text("jb5", "on the blog", 150, 236, 17, P["mute"], anchor="middle", anim="up", off=0.2)
    return c


PHONE = "(max-width: 600px)"


def pic(card, mcard, width: str, extra: str = "") -> str:
    src = f'<source media="{PHONE}" srcset="cards/{mcard.name}.svg">\n' if mcard else ""
    return (f'<picture>\n{src}<img src="cards/{card.name}.svg" width="{width}"{extra} '
            f'alt="{html.escape(card.desc, quote=True)}">\n</picture>')


def readme(rows: list) -> str:
    """Only links open anything: projects and articles. Everything else is a plain picture."""
    out = ["<!-- Generated by scripts/render_cards.py (daily workflow). Edit the layout in main() there, not this file. -->"]
    for row in rows:
        if isinstance(row, dict):  # collapsible block; GitHub's arrow beside the banner flips between open and closed
            b, mb = row["summary"]
            inner = readme(row["rows"]).split("\n", 1)[1].strip()
            top = pic(b, mb, "94%", ' align="middle"')  # centres the open/closed arrow on the banner
            out.append(f'<details>\n<summary>{top}</summary>\n<br>\n\n{inner}\n\n</details>')
            continue
        items = []
        for card, mcard, href, width in row:
            p_ = pic(card, mcard, width)
            items.append(f'<a href="{href}">{p_}</a>' if href else p_)
        out.append('<p align="center">\n' + "\n".join(items) + "\n</p>")
    return "\n\n".join(out) + "\n"


def main() -> None:
    data = load_data()
    rows: list[list[tuple]] = []
    n = [0]  # cards placed so far: the intro animation plays top to bottom even when cards share a file

    def base(k: int = 0) -> float:  # rows start 0.1s apart (capped at 0.9s so late cards never wait), items in a row 0.05s apart
        return round(min(n[0] * 0.1, 0.9) + k * 0.05, 2)

    def one(card, mcard, href=None, width="100%"):
        rows.append([(card, mcard, href, width)]); n[0] += 1

    def strip(name, makers, mmakers):
        cs, ms = [], []
        for mk, mm in zip(makers, mmakers):
            b_ = base()
            cs.append(mk(b_)); ms.append(mm(b_)); n[0] += 1
        rows.append([(Strip(name, cs), Strip(name + "-m", ms), None, "100%")])

    one(hero(base()), hero_m(base()))
    tb = base()
    rows.append([(Strip("tiles", [tile(i, tb + i * 0.05) for i in range(len(TILES))], 15, across=True),
                  Strip("tiles-m", [tile(i, tb + i * 0.05, MW) for i in range(len(TILES))], 12), None, "100%")]); n[0] += 1

    ys = year_stats(data)  # "<year> Wrapped": collapsed by default, the banner opens and closes it
    btn = (wrapped_button(base(), ys), wrapped_button(base(), ys, MW)); n[0] += 1
    rows.append({"summary": btn, "rows": [[(wrapped_card(0.1, ys, data), wrapped_card(0.1, ys, data, MW), None, "100%")]]})

    strip("intro", [lambda b_: section(1, "// 01", "About", b_), lambda b_: about(b_), lambda b_: skills(b_),
                    lambda b_: section(2, "// 02", "Pinned projects", b_)],
          [lambda b_: section(1, "// 01", "About", b_, MW), lambda b_: about_m(b_), lambda b_: skills(b_, MW),
           lambda b_: section(2, "// 02", "Pinned projects", b_, MW)])

    pins = pinned_items(data)
    for r in range(0, len(pins), 2):
        rows.append([(pinned_card(r + k, base(k), pins[r + k]), pinned_card_m(r + k, base(k), pins[r + k], pin_tag(pins[r + k])),
                      pins[r + k]["url"], "49.5%") for k in range(min(2, len(pins) - r))]); n[0] += 1

    strip("activity", [lambda b_: section(3, "// 03", "Activity", b_), lambda b_: chart(b_, data),
                       lambda b_: languages_card(b_, data), lambda b_: graph(b_, data)],
          [lambda b_: section(3, "// 03", "Activity", b_, MW), lambda b_: chart_m(b_, data),
           lambda b_: languages_m(b_, data), lambda b_: graph_m(b_, data)])
    arts = (data.get("articles") or [])[:5]
    if arts:  # two-column grid on every screen size
        one(section(4, "// 04", "Latest articles", base()), section(4, "// 04", "Latest articles", base(), MW))
        cells = [(article(i, base(i % 2), a), article_m(i, base(i % 2), a), a["url"]) for i, a in enumerate(arts)]
        k = len(arts)
        cells.append((articles_more(k, base(k % 2)), articles_more_m(k, base(k % 2)), "https://blog.sourav.com.bd"))
        for r in range(0, len(cells), 2):
            rows.append([(c, m, href, "49.5%") for c, m, href in cells[r:r + 2]]); n[0] += 1
    one(footer(base()), footer_m(base()))

    def flat(rs):
        for row in rs:
            if isinstance(row, dict):
                yield from row["summary"]
                yield from flat(row["rows"])
            else:
                for c, m, _, _ in row:
                    yield c
                    if m:
                        yield m

    cards = list(flat(rows))  # files to write (a Strip is one file)
    OUT.mkdir(parents=True, exist_ok=True)
    keep = {f"{c.name}.svg" for c in cards}
    for old in OUT.glob("*.svg"):  # drop cards that no longer exist (e.g. fewer pinned repos)
        if old.name not in keep:
            old.unlink()
    for c in cards:
        svg = c.svg()
        (OUT / f"{c.name}.svg").write_text(svg, encoding="utf-8")
        print(f"{c.name}.svg  {len(svg) / 1024:.1f} KB")

    if STATIC:  # a README-shaped page to screenshot before pushing
        body = "".join(
            "<div style='display:flex;justify-content:center;gap:1%;margin-bottom:14px'>"
            + "".join(f"<img src='{c.name}.svg' style='width:{w}'>" for c, _, _, w in row) + "</div>"
            for row in [r for x in rows for r in ([[(x["summary"][0], None, None, "94%")]] + x["rows"] if isinstance(x, dict) else [x])])
        (OUT / "preview.html").write_text(
            "<!doctype html><meta charset=utf-8><title>README preview</title>"
            f"<body style='background:#0d1117;margin:0;padding:24px'><main style='width:830px;margin:auto;font-size:0'>{body}</main>",
            encoding="utf-8")
        print(f"static final frames written to {OUT} (open preview.html and screenshot)")
    else:
        (ROOT / "README.md").write_text(readme(rows), encoding="utf-8")
        print("README.md written")


if __name__ == "__main__":
    main()
