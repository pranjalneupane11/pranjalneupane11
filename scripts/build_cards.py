#!/usr/bin/env python3
"""Builds the SVG cards used by the profile README.

With GITHUB_TOKEN set (as in the GitHub Action) it pulls live data from the
GitHub GraphQL API: avatar, pinned repos, languages and the contribution
calendar. Without a token it falls back to the values in profile.json and
scripts/fallback_calendar.json so the cards can be built offline.

Only the Python standard library is used.
"""
import base64
import datetime as dt
import html
import json
import math
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS = os.path.join(ROOT, "assets")
CFG = json.load(open(os.path.join(ROOT, "profile.json"), encoding="utf-8"))
LOGIN = os.environ.get("PROFILE_LOGIN") or CFG["login"]

SANS = "'Segoe UI', 'Helvetica Neue', Ubuntu, Roboto, Arial, sans-serif"
MONO = "ui-monospace, SFMono-Regular, Menlo, Consolas, 'Liberation Mono', monospace"

INK = "#eafff8"
MINT = "#7ee0c3"
MUTED = "#9fcfc2"
DIM = "#5f8f86"

LANG_COLORS = {
    "Java": "#d9a441", "TypeScript": "#5b8fd9", "JavaScript": "#f0dc6a", "CSS": "#9b6fd6",
    "HTML": "#e8693f", "Python": "#5d9be0", "C++": "#f06a92", "C": "#9aa3ad", "SQL": "#e3a55c",
    "PLpgSQL": "#5f8fc4", "Batchfile": "#b6e04a", "Shell": "#89e051", "Jupyter Notebook": "#f19a4a",
    "Kotlin": "#a97bff", "Go": "#4fc4dd", "Rust": "#e0a07a", "C#": "#4bb050", "PHP": "#8a92d0",
}


def esc(s):
    return html.escape(str(s), quote=True)


def lang_color(name, fallback=None):
    return LANG_COLORS.get(name) or fallback or "#8fb3ab"


# --------------------------------------------------------------------------- data

GQL = """
query($login: String!) {
  user(login: $login) {
    name
    avatarUrl(size: 240)
    publicRepos: repositories(privacy: PUBLIC, ownerAffiliations: OWNER) { totalCount }
    repositories(first: 100, privacy: PUBLIC, ownerAffiliations: OWNER, isFork: false) {
      nodes { name stargazerCount
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          totalSize edges { size node { name color } } } }
    }
    pinnedItems(first: 6, types: REPOSITORY) {
      nodes { ... on Repository {
        name description stargazerCount pushedAt
        primaryLanguage { name color }
        languages(first: 6, orderBy: {field: SIZE, direction: DESC}) {
          totalSize edges { size node { name color } } } } }
    }
    contributionsCollection {
      contributionCalendar { totalContributions
        weeks { contributionDays { date contributionCount contributionLevel } } }
    }
  }
}
"""

LEVELS = {"NONE": 0, "FIRST_QUARTILE": 1, "SECOND_QUARTILE": 2, "THIRD_QUARTILE": 3, "FOURTH_QUARTILE": 4}


def fetch(url, data=None, headers=None):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read()


def live_data(token):
    body = json.dumps({"query": GQL, "variables": {"login": LOGIN}}).encode()
    raw = fetch("https://api.github.com/graphql", body,
                {"Authorization": f"bearer {token}", "Content-Type": "application/json",
                 "User-Agent": "profile-cards"})
    res = json.loads(raw)
    if "errors" in res:
        raise RuntimeError(res["errors"])
    u = res["data"]["user"]

    # Repository-weighted languages: each repo contributes its own share, so one
    # huge repo can't drown out the rest. The profile repo itself is skipped.
    weights, colors = {}, {}
    for repo in u["repositories"]["nodes"]:
        if repo["name"].lower() == LOGIN.lower():
            continue
        tot = repo["languages"]["totalSize"]
        for e in repo["languages"]["edges"] if tot else []:
            n = e["node"]["name"]
            weights[n] = weights.get(n, 0) + e["size"] / tot
            colors[n] = e["node"]["color"]
    s = sum(weights.values()) or 1
    langs = sorted(((n, 100 * w / s) for n, w in weights.items()), key=lambda x: -x[1])
    stars = sum(r["stargazerCount"] for r in u["repositories"]["nodes"])

    pinned = []
    for p in u["pinnedItems"]["nodes"]:
        tot = p["languages"]["totalSize"]
        breakdown = [(e["node"]["name"], 100 * e["size"] / tot, e["node"]["color"])
                     for e in p["languages"]["edges"]] if tot else []
        pl = p["primaryLanguage"] or {}
        pinned.append({"name": p["name"], "description": p["description"] or "",
                       "language": pl.get("name") or "", "stars": p["stargazerCount"],
                       "pushed": p["pushedAt"], "breakdown": breakdown})

    cal = u["contributionsCollection"]["contributionCalendar"]
    days = [{"date": d["date"], "level": LEVELS.get(d["contributionLevel"], 0)}
            for w in cal["weeks"] for d in w["contributionDays"]]

    avatar = None
    try:
        avatar = "data:image/png;base64," + base64.b64encode(
            fetch(u["avatarUrl"], headers={"User-Agent": "profile-cards"})).decode()
    except Exception as exc:  # avatar is cosmetic; keep going
        print("avatar fetch failed:", exc, file=sys.stderr)

    return {"name": u["name"] or CFG["name"], "avatar": avatar,
            "public_repos": u["publicRepos"]["totalCount"], "stars": stars,
            "total_contributions": cal["totalContributions"], "languages": langs,
            "language_colors": colors, "pinned": pinned, "days": days}


def fallback_data():
    fb = CFG["fallback"]
    cal = json.load(open(os.path.join(ROOT, "scripts", "fallback_calendar.json")))
    avatar = None
    local = os.path.join(ROOT, "assets", "avatar.png")
    if os.path.exists(local):
        avatar = "data:image/png;base64," + base64.b64encode(open(local, "rb").read()).decode()
    pinned = [{**p, "stars": p.get("stars", 0), "pushed": None, "breakdown": []} for p in fb["pinned"]]
    return {"name": CFG["name"], "avatar": avatar, "public_repos": fb["public_repos"], "stars": None,
            "total_contributions": cal["total"], "languages": fb["languages"],
            "language_colors": {}, "pinned": pinned, "days": cal["days"]}


# --------------------------------------------------------------------------- frame

def frame(w, h, body, extra_defs="", extra_css=""):
    """Glassy teal card: outer gradient shell + darker inner panel."""
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img">
<defs>
  <linearGradient id="shell" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#24524b"/><stop offset=".55" stop-color="#1a3a3c"/><stop offset="1" stop-color="#1d3047"/>
  </linearGradient>
  <radialGradient id="glowA" cx=".22" cy="0" r=".45"><stop offset="0" stop-color="#7fe3c8" stop-opacity=".45"/><stop offset="1" stop-color="#7fe3c8" stop-opacity="0"/></radialGradient>
  <radialGradient id="glowB" cx=".95" cy="1" r=".45"><stop offset="0" stop-color="#5b7fe0" stop-opacity=".45"/><stop offset="1" stop-color="#5b7fe0" stop-opacity="0"/></radialGradient>
  <linearGradient id="panel" x1="0" y1="0" x2="1" y2="1">
    <stop offset="0" stop-color="#132624" stop-opacity=".88"/><stop offset="1" stop-color="#151f29" stop-opacity=".88"/>
  </linearGradient>
  {extra_defs}
</defs>
<style>
  text {{ font-family: {SANS}; }}
  .mono {{ font-family: {MONO}; }}
  {extra_css}
</style>
<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="22" fill="url(#shell)"/>
<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="22" fill="url(#glowA)"/>
<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="22" fill="url(#glowB)"/>
<rect x="1" y="1" width="{w-2}" height="{h-2}" rx="22" fill="none" stroke="#6cc9b1" stroke-opacity=".55" stroke-width="1.5"/>
<rect x="24" y="24" width="{w-48}" height="{h-48}" rx="18" fill="url(#panel)" stroke="#6cc9b1" stroke-opacity=".35"/>
{body}
</svg>
"""


def wrap(text, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + (1 if cur else 0) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}" if cur else w
    if cur:
        lines.append(cur)
    return lines


def text_w(s, size, bold=False):
    return len(s) * size * (0.62 if bold else 0.55)


# --------------------------------------------------------------------------- cards

def hero(d):
    W, H = 840, 250
    cx, cy, r = 122, 112, 60
    if d["avatar"]:
        avatar = (f'<clipPath id="av"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>'
                  f'<image href="{d["avatar"]}" x="{cx-r}" y="{cy-r}" width="{2*r}" height="{2*r}" '
                  f'clip-path="url(#av)" preserveAspectRatio="xMidYMid slice"/>')
    else:
        initials = "".join(p[0] for p in d["name"].split()[:2]).upper()
        avatar = (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#1c3936"/>'
                  f'<text x="{cx}" y="{cy+14}" text-anchor="middle" font-size="40" font-weight="800" fill="{MINT}">{esc(initials)}</text>')
    chips, x = [], 52
    for c in CFG["chips"]:
        w = max(96, text_w(c, 14, True) + 40)
        chips.append(f'<rect x="{x}" y="190" width="{w:.0f}" height="30" rx="15" fill="#0f1c1c" fill-opacity=".55" stroke="#7ee0c3" stroke-opacity=".55"/>'
                     f'<text x="{x+18}" y="210" font-size="14" font-weight="700" fill="{INK}">{esc(c)}</text>')
        x += w + 14
    body = f"""
<g class="orbit"><circle cx="752" cy="92" r="30" fill="none" stroke="#7ee0c3" stroke-opacity=".14"/>
  <circle cx="752" cy="92" r="48" fill="none" stroke="#7ee0c3" stroke-opacity=".07"/>
  <g class="spin"><circle cx="752" cy="62" r="4" fill="{MINT}" fill-opacity=".8"/></g></g>
{avatar}
<circle cx="{cx}" cy="{cy}" r="{r+2}" fill="none" stroke="{MINT}" stroke-width="3" stroke-opacity=".85"/>
<text x="214" y="70" class="mono" font-size="13" font-weight="700" letter-spacing="2.5" fill="{MINT}">@{esc(LOGIN)}</text>
<path d="M214 80 Q 330 66 420 78" fill="none" stroke="{MINT}" stroke-opacity=".35" stroke-width="1.2"/>
<text x="212" y="126" font-size="46" font-weight="800" fill="{INK}" letter-spacing="-.5">{esc(d['name'])}</text>
<text x="214" y="156" font-size="14.5" fill="#8fe8cf">{esc(CFG['tagline'])}</text>
<text x="214" y="177" font-size="13" fill="{MUTED}" fill-opacity=".85">{esc(CFG['subline'])}</text>
{''.join(chips)}
"""
    css = ".spin{transform-origin:752px 92px;animation:spin 14s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}"
    return frame(W, H, body, extra_css=css)


FONT = {
    "P": ["11110", "10001", "10001", "11110", "10000", "10000", "10000"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "N": ["10001", "11001", "10101", "10011", "10001", "10001", "10001"],
    "J": ["00111", "00010", "00010", "00010", "00010", "10010", "01100"],
    "L": ["10000", "10000", "10000", "10000", "10000", "10000", "11111"],
    "E": ["11111", "10000", "10000", "11110", "10000", "10000", "11111"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
}


def wordmark(d):
    W, H = 840, 260
    word = CFG.get("wordmark", "PRANJAL").upper()
    cols = len(word) * 6 - 1
    p = min(16, 700 // cols)
    x0 = (W - cols * p) / 2
    y0 = 72
    px, col = [], 0
    for ch in word:
        g = FONT.get(ch, FONT["L"])
        for r, row in enumerate(g):
            for c, bit in enumerate(row):
                if bit == "1":
                    x, y = x0 + (col + c) * p, y0 + r * p
                    delay = (col + c) * 0.035
                    px.append(f'<g style="animation-delay:{delay:.2f}s" class="px">'
                              f'<rect x="{x+3:.1f}" y="{y+3:.1f}" width="{p-2}" height="{p-2}" rx="2.5" fill="#1d4a42"/>'
                              f'<rect x="{x:.1f}" y="{y:.1f}" width="{p-2}" height="{p-2}" rx="2.5" fill="url(#pix)"/></g>')
        col += 6
    title = f"{LOGIN}@github: ~$ ./wordmark.sh --name"
    body = f"""
<rect x="1" y="1" width="{W-2}" height="{H-2}" rx="16" fill="url(#term)" stroke="#2c3b40"/>
<path d="M1 37 H{W-1}" stroke="#2c3b40"/>
<rect x="1" y="1" width="{W-2}" height="36" rx="16" fill="#161c22" fill-opacity=".7"/>
<circle cx="24" cy="19" r="6" fill="#ff5f57"/><circle cx="44" cy="19" r="6" fill="#febc2e"/><circle cx="64" cy="19" r="6" fill="#28c840"/>
<text x="{W/2}" y="23" text-anchor="middle" class="mono" font-size="11" fill="#8b949e">{esc(title)}</text>
{''.join(px)}
<text x="{x0:.0f}" y="222" class="mono" font-size="13" fill="{DIM}">$ <tspan fill="{MINT}">whoami</tspan> <tspan fill="#c9d1d9">→ {esc(d['name'])} · {esc(CFG['subline'])}</tspan><tspan class="cur" fill="{MINT}"> ▋</tspan></text>
"""
    defs = f"""<linearGradient id="term" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#11171d"/><stop offset="1" stop-color="#0b0f14"/></linearGradient>
<linearGradient id="pix" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#b6f7e3"/><stop offset="1" stop-color="{MINT}"/></linearGradient>"""
    css = (".px{opacity:0;animation:in .5s ease-out forwards}@keyframes in{from{opacity:0;transform:translateY(-6px)}to{opacity:1;transform:none}}"
           ".cur{animation:blink 1.1s steps(1) infinite}@keyframes blink{50%{opacity:0}}")
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img">
<defs>{defs}</defs><style>text{{font-family:{SANS}}}.mono{{font-family:{MONO}}}{css}</style>{body}</svg>
"""


def highlights(d):
    W, H = 840, 200
    items = CFG["highlights"][:3]
    gap, x0, inner = 16, 46, 748
    cw = (inner - gap * (len(items) - 1)) / len(items)
    cards = []
    for i, it in enumerate(items):
        x = x0 + i * (cw + gap)
        cards.append(f"""<rect x="{x:.1f}" y="78" width="{cw:.1f}" height="88" rx="14" fill="#172a2a" fill-opacity=".9" stroke="#6cc9b1" stroke-opacity=".45"/>
<rect x="{x:.1f}" y="96" width="4" height="52" rx="2" fill="{it['color']}"/>
<text x="{x+24:.1f}" y="114" font-size="18" font-weight="800" fill="{INK}">{esc(it['title'])}</text>
<text x="{x+24:.1f}" y="140" font-size="13" fill="{MINT}" fill-opacity=".85">{esc(it['text'])}</text>""")
    body = f'<text x="48" y="60" font-size="12" font-weight="800" letter-spacing="4" fill="{MINT}">HIGHLIGHTS</text>' + "".join(cards)
    return frame(W, H, body)


def languages(d):
    langs = [(n, p) for n, p in d["languages"] if p >= 0.5][:6]
    W = 840
    row = 38
    H = 132 + row * len(langs) + 16
    rows = []
    for i, (name, pct) in enumerate(langs):
        y = 130 + i * row
        col = lang_color(name, d["language_colors"].get(name))
        bw = 400 * pct / 100
        rows.append(f"""<circle cx="58" cy="{y-5}" r="6" fill="{col}"/>
<text x="76" y="{y}" font-size="15" font-weight="700" fill="{INK}">{esc(name)}</text>
<text x="330" y="{y}" text-anchor="end" font-size="14" font-weight="800" fill="{col}">{pct:.0f}%</text>
<rect x="364" y="{y-10}" width="400" height="10" rx="5" fill="#2b3b3d"/>
<rect x="364" y="{y-10}" width="{bw:.1f}" height="10" rx="5" fill="{col}"/>
<rect x="364" y="{y-10}" width="{bw:.1f}" height="4" rx="2" fill="#fff" fill-opacity=".18"/>""")
    body = f"""<text x="48" y="74" font-size="30" font-weight="800" fill="{INK}">Language Stack</text>
<text x="50" y="98" font-size="13" font-weight="700" letter-spacing="1.2" fill="{MINT}">Repository-weighted technologies</text>
<text x="790" y="72" text-anchor="end" class="mono" font-size="14" font-weight="700" fill="{MINT}">&gt; stack.scan <tspan class="cur">_</tspan></text>
{''.join(rows)}"""
    css = ".cur{animation:blink 1.1s steps(1) infinite}@keyframes blink{50%{opacity:0}}"
    return frame(W, H, body, extra_css=css)


def ago(iso):
    if not iso:
        return None
    then = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    days = (dt.datetime.now(dt.timezone.utc) - then).days
    if days < 1:
        return "updated today"
    if days < 30:
        return f"updated {days}d ago"
    if days < 365:
        return f"updated {days // 30}mo ago"
    return f"updated {days // 365}y ago"


def donut(cx, cy, r, parts):
    """parts: list of (pct, color). Draws ring segments with stroke-dasharray."""
    c = 2 * math.pi * r
    out, off = [f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#2b3b3d" stroke-width="8"/>'], 0
    for pct, col in parts:
        L = c * pct / 100
        out.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="{col}" stroke-width="8" '
                   f'stroke-dasharray="{L:.2f} {c-L:.2f}" stroke-dashoffset="{-off:.2f}" transform="rotate(-90 {cx} {cy})"/>')
        off += L
    return "".join(out)


def projects(d):
    pins = d["pinned"][:6]
    W = 840
    cw, ch, gap = 366, 160, 16
    nrows = math.ceil(len(pins) / 2)
    H = 100 + nrows * ch + (nrows - 1) * gap + 40
    cards = []
    for i, p in enumerate(pins):
        x = 46 + (i % 2) * (cw + gap)
        y = 100 + (i // 2) * (ch + gap)
        lang = p["language"]
        col = lang_color(lang)
        desc = (p["description"] or "").replace("`", "")
        ww = 33 if p["breakdown"] else 42
        lines = wrap(desc, ww)[:2] if desc else []
        if len(wrap(desc, ww)) > 2:
            lines[1] = lines[1].rstrip(".,") + "…"
        if not lines:
            lines = ["Public repository"]
            dcol, dop = DIM, "1"
        else:
            dcol, dop = MUTED, ".9"
        name = p["name"] if len(p["name"]) <= 28 else p["name"][:27] + "…"
        meta = [f"★ {p['stars']}"] + ([ago(p["pushed"])] if p.get("pushed") else [])
        ring = ""
        if p["breakdown"]:
            parts = [(pct, lang_color(n, c)) for n, pct, c in p["breakdown"]]
            top = p["breakdown"][0][1]
            ring = donut(x + cw - 54, y + 98, 26, parts) + \
                f'<text x="{x+cw-54}" y="{y+102}" text-anchor="middle" class="mono" font-size="11" font-weight="700" fill="{INK}">{top:.0f}%</text>'
        chip_w = max(48, len(lang) * 7 + 22)
        cards.append(f"""<g>
<rect x="{x}" y="{y}" width="{cw}" height="{ch}" rx="14" fill="#152525" fill-opacity=".92" stroke="#6cc9b1" stroke-opacity=".45"/>
<path d="M{x} {y+30} H{x+cw}" stroke="#6cc9b1" stroke-opacity=".3"/>
<text x="{x+16}" y="{y+20}" class="mono" font-size="11" fill="{MINT}" fill-opacity=".85">• {esc(LOGIN)}/{esc(p['name'][:30])}</text>
<circle cx="{x+cw-18}" cy="{y+15}" r="4.5" fill="{MINT}" fill-opacity=".6"/>
<text x="{x+18}" y="{y+58}" class="mono" font-size="17" font-weight="700" fill="{INK}">{esc(name)}<tspan class="cur" fill="{MINT}"> _</tspan></text>
{''.join(f'<text x="{x+18}" y="{y+80+k*17}" class="mono" font-size="12" fill="{dcol}" fill-opacity="{dop}">{esc(t)}</text>' for k, t in enumerate(lines))}
<rect x="{x+18}" y="{y+114}" width="{chip_w}" height="20" rx="10" fill="{col}" fill-opacity=".14" stroke="{col}" stroke-opacity=".6"/>
<text x="{x+18+chip_w/2}" y="{y+128}" text-anchor="middle" class="mono" font-size="11" fill="{col}">{esc(lang or '—')}</text>
<text x="{x+18+chip_w+12}" y="{y+128}" class="mono" font-size="11" fill="{MUTED}"><tspan fill="#f0b74a">★</tspan>{esc(' ' + ' · '.join(meta)[2:])}</text>
{ring}
</g>""")
    body = f"""<text x="48" y="64" class="mono" font-size="13" letter-spacing="3" fill="{MINT}">PROJECTS.LIST</text>
<text x="200" y="64" class="mono" font-size="12" fill="{MUTED}">./projects.sh --pinned</text>
<text x="792" y="64" text-anchor="end" class="mono" font-size="12" fill="{MUTED}">{len(pins)} projects</text>
<path d="M46 78 H794" stroke="{MINT}" stroke-opacity=".4"/>
{''.join(cards)}"""
    css = ".cur{animation:blink 1.1s steps(1) infinite}@keyframes blink{50%{opacity:0}}"
    return frame(W, H, body, extra_css=css)


def contributions(d):
    W, H = 840, 268
    days = d["days"]
    first = dt.date.fromisoformat(days[0]["date"])
    start = first - dt.timedelta(days=(first.weekday() + 1) % 7)  # back to Sunday
    cell, step = 11, 14
    ncols = ((dt.date.fromisoformat(days[-1]["date"]) - start).days // 7) + 1
    x0 = (W - ncols * step + (step - cell)) / 2
    y0 = 126
    shades = ["#1e3432", "#2c6658", "#3b947d", "#58c3a3", "#93f2d3"]
    pos = {}
    for dd in days:
        k = (dt.date.fromisoformat(dd["date"]) - start).days
        pos[(k // 7, k % 7)] = dd["level"]

    # serpentine path for the snake: down even columns, up odd ones
    path = []
    for c in range(ncols):
        rows = range(7) if c % 2 == 0 else range(6, -1, -1)
        path += [(c, r) for r in rows if (c, r) in pos]
    N = len(path)
    T = max(18, N * 0.07)
    order = {p: i for i, p in enumerate(path)}

    cells, kf = [], []
    for (c, r), lvl in pos.items():
        x, y = x0 + c * step, y0 + r * step
        if lvl == 0:
            cells.append(f'<rect x="{x:.1f}" y="{y}" width="{cell}" height="{cell}" rx="2.5" fill="{shades[0]}"/>')
            continue
        t = 100 * order[(c, r)] / N
        name = f"e{c}_{r}"
        kf.append(f"@keyframes {name}{{0%,{t:.2f}%{{fill:{shades[lvl]}}}{min(t+0.4, 99):.2f}%,97%{{fill:{shades[0]}}}100%{{fill:{shades[lvl]}}}}}"
                  f".{name}{{animation:{name} {T:.1f}s linear infinite}}")
        cells.append(f'<rect class="{name}" x="{x:.1f}" y="{y}" width="{cell}" height="{cell}" rx="2.5" fill="{shades[lvl]}"/>')

    # snake movement keyframes (translate to each cell in turn)
    steps = []
    for i, (c, r) in enumerate(path):
        steps.append(f"{100*i/N:.3f}%{{transform:translate({x0 + c*step:.1f}px,{y0 + r*step}px)}}")
    steps.append(f"100%{{transform:translate({x0 + path[-1][0]*step:.1f}px,{y0 + path[-1][1]*step}px)}}")
    move = "@keyframes mv{" + "".join(steps) + "}"
    seg = []
    for k, (sz, op) in enumerate([(5, .35), (6, .5), (7, .7), (8, .85)]):
        lag = (4 - k) * T / N * 1.0
        off = (cell - sz) / 2
        seg.append(f'<g class="sn" style="animation-delay:{lag:.2f}s"><rect x="{off}" y="{off}" width="{sz}" height="{sz}" rx="2" fill="{MINT}" fill-opacity="{op}"/></g>')
    head = (f'<g class="sn"><rect x="-1.5" y="-1.5" width="{cell+3}" height="{cell+3}" rx="4" fill="#e9fff8"/>'
            f'<circle cx="3.6" cy="5" r="1.4" fill="#0f2422"/><circle cx="7.9" cy="5" r="1.4" fill="#0f2422"/></g>')

    months, seen = [], set()
    for c in range(ncols):
        dte = start + dt.timedelta(days=c * 7)
        for k in range(7):
            dd = dte + dt.timedelta(days=k)
            if dd.day == 1 and (dd.year, dd.month) not in seen and c < ncols - 1:
                seen.add((dd.year, dd.month))
                months.append(f'<text x="{x0 + c*step:.1f}" y="{y0-8}" font-size="10" fill="{DIM}">{dd.strftime("%b")}</text>')

    total = d["total_contributions"]
    body = f"""<text x="48" y="60" font-size="12" font-weight="800" letter-spacing="4" fill="{MINT}">SNAKE TRAIL</text>
<text x="48" y="88" font-size="22" font-weight="800" fill="{INK}">{total:,} contributions in the last year</text>
<circle cx="742" cy="66" r="4" fill="{MINT}" class="pulse"/>
<text x="792" y="70" text-anchor="end" font-size="11" font-weight="800" letter-spacing="2.5" fill="{INK}">LIVE</text>
{''.join(months)}
{''.join(cells)}
{''.join(seg)}{head}"""
    css = (f".sn{{animation:mv {T:.1f}s linear infinite;animation-fill-mode:backwards}}{move}"
           + "".join(kf) +
           ".pulse{animation:pulse 1.6s ease-in-out infinite}@keyframes pulse{50%{opacity:.25}}")
    return frame(W, H, body, extra_css=css)


# --------------------------------------------------------------------------- README stats

def update_readme(d):
    path = os.path.join(ROOT, "README.md")
    if not os.path.exists(path):
        return
    txt = open(path, encoding="utf-8").read()
    nlang = len([1 for _, p in d["languages"] if p >= 0.5])
    top = d["languages"][0][0] if d["languages"] else "—"
    vals = {
        "repos": f"{d['public_repos']}",
        "contribs": f"{d['total_contributions']:,}",
        "langs": f"{nlang}",
        "top": top,
        "stars": "" if d["stars"] is None else f"{d['stars']}",
        "stack": " · ".join(n for n, _ in d["languages"][:8]),
    }
    for k, v in vals.items():
        txt = re.sub(rf"(<!--{k}-->).*?(<!--/{k}-->)", lambda m: m.group(1) + v + m.group(2), txt, flags=re.S)
    open(path, "w", encoding="utf-8").write(txt)


def main():
    token = os.environ.get("GITHUB_TOKEN")
    data = None
    if token:
        try:
            data = live_data(token)
            print("using live GitHub data")
        except Exception as exc:
            print("live fetch failed, using fallback:", exc, file=sys.stderr)
    if data is None:
        data = fallback_data()
        print("using fallback data from profile.json")
    os.makedirs(ASSETS, exist_ok=True)
    for name, fn in [("hero", hero), ("wordmark", wordmark), ("highlights", highlights),
                     ("languages", languages), ("projects", projects), ("contributions", contributions)]:
        with open(os.path.join(ASSETS, f"{name}.svg"), "w", encoding="utf-8") as f:
            f.write(fn(data))
    update_readme(data)
    print("wrote", ", ".join(sorted(os.listdir(ASSETS))))


if __name__ == "__main__":
    main()
