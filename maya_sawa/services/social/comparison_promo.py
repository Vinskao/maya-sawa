"""Promotion of the industry comparisons: one group a day, each with its own page, picture and text (docs/SERVICE_PROMOTION.md).

Owner's request of 2026-12-24: what can be shared on its own is also posted on its own. No model at publish time: the text is
the summary the comparison routine already wrote and validated, so a post never says more than the page does.
Sending is the outbox's, like every other service post; rows live in the same plan, marked `series: comparison`.
"""
import io
import json
import re
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw

from .card import LEADING, _font, fit_lines, fit_size

TAIPEI = ZoneInfo("Asia/Taipei")
SERIES = "comparison"
HOURS = range(8, 12)  # the service of the day goes out from 12:00, so the two never meet
AGAIN_AFTER = timedelta(days=28)
NOTE = "由 AI 整理公開資料，僅供研究參考，非投資建議。"
GROUP_ID = re.compile(r"[a-z0-9][a-z0-9-]{1,23}")  # also the utm_campaign of the post
SIZES = {"post": (1080, 1350), "preview": (1200, 630)}
BG, WHITE, DIM, EDGE, GOLD = (11, 11, 13), (245, 245, 247), (169, 169, 178), (85, 85, 95), (227, 185, 60)


def comparisons(rows: list[dict], groups: list[dict]) -> list[dict]:
    """Written comparisons of current groups: {id, name, revision, summary, companies}. Largest first."""
    known, found = {group["id"]: group["name"]["zh"] for group in groups}, []
    for row in rows:
        code = row["code"].lower()
        if code not in known or not GROUP_ID.fullmatch(code):
            continue
        try:
            content = json.loads(row["content"])
            summary, companies = content["summary"]["zh"].strip(), [company["name"].strip() for company in content["companies"]]
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if summary and len(companies) > 1:
            found.append({"id": code, "name": known[code], "revision": row["revision"], "summary": summary, "companies": companies})
    return sorted(found, key=lambda item: -len(item["companies"]))


def read_comparisons() -> list[dict]:
    from ...databases.market_ai_analysis_db import market_ai_analysis_db
    from ...databases.market_industry_db import market_industry_db
    return comparisons(market_ai_analysis_db.list("peer"), market_industry_db.list_groups())


HOOKS = ("{name}這 {n} 家公司，做的是同一門生意嗎？", "都算「{name}」，這 {n} 家差在哪？", "{name}這 {n} 家，別當成同一種公司看。")
ENDINGS = ("各自做什麼、護城河在哪、毛利率誰高，放在同一張表：", "技術、客戶、毛利率一家一家比，推論的部分都有標出來：")


def text_of(item) -> str:
    """The same group always gets the same words, so a changed text means a changed summary."""
    turn = sum(map(ord, item["id"]))
    hook = HOOKS[turn % len(HOOKS)].format(name=item["name"], n=len(item["companies"]))
    return f"{hook}\n\n{item['summary']}\n\n{ENDINGS[turn % len(ENDINGS)]}"


def pick(items, rows, now) -> dict | None:
    """Today's comparison: the ones never posted first, then the one waiting longest, and only when its text is new."""
    local = now.astimezone(TAIPEI)
    mine = [row for row in rows if row.get("series") == SERIES]
    if local.hour not in HOURS or (mine and datetime.fromisoformat(mine[-1]["at"]).astimezone(TAIPEI).date() >= local.date()):
        return None
    last = {row["code"]: row for row in mine}
    waiting = []
    for item in items:
        before = last.get(f"peers.{item['id']}")
        if before is None or (now - datetime.fromisoformat(before["at"]) >= AGAIN_AFTER and before["text"] != text_of(item)):
            waiting.append((before["at"] if before else "", item, before["round"] + 1 if before else 1))
    if not waiting:
        return None
    _, item, turn = min(waiting, key=lambda found: found[0])  # equal: the largest group, by the order of `items`
    return {"series": SERIES, "code": f"peers.{item['id']}", "round": turn, "at": now.astimezone(timezone.utc).isoformat(),
            "title": f"同業比較：{item['name']}", "text": text_of(item), "path": f"/tools/peers/{item['id']}", "note": NOTE,
            "image": f"/maya-sawa/market/publishing/comparisons/{item['id']}/post.png?v={item['revision']}"}


# ---- the picture ----

def chip_rows(names, size, width, measure, pad, gap) -> list[list[tuple[str, float]]]:
    rows, room = [[]], width
    for name in names:
        wide = measure(name, size) + 2 * pad
        if rows[-1] and wide > room:
            rows.append([])
            room = width
        rows[-1].append((name, wide))
        room -= wide + gap
    return rows


def _chips(draw, names, box, largest, measure, centred=False):
    """Company names as pills, at the largest size that fits the box."""
    left, top, width, height = box
    for size in range(largest, 17, -2):
        pad, gap, tall = size * .85, size * .5, size * 2.1
        rows = chip_rows(names, size, width, measure, pad, gap)
        used = len(rows) * (tall + gap) - gap
        if used <= height and all(wide <= width for row in rows for _, wide in row):
            break
    y = top + (max(0, height - used) / 2 if centred else 0)
    for row in rows:
        x = left
        for name, wide in row:
            draw.rounded_rectangle([x, y, x + wide, y + tall], radius=tall / 2, outline=EDGE, width=2)
            draw.text((x + wide / 2, y + tall / 2), name, font=_font("Bold", size), fill=WHITE, anchor="mm")
            x += wide + gap
        y += tall + gap
    return y - gap


def render(item, kind: str) -> bytes:
    """The picture of one comparison. No number of the day: a post stays for months. The post also shows the conclusion,
    so it is worth reading even without a click."""
    size = width, height = SIZES[kind]
    image = Image.new("RGB", size, BG)
    draw = ImageDraw.Draw(image)
    bold = lambda text, points: draw.textlength(text, font=_font("Bold", points))
    regular = lambda text, points: draw.textlength(text, font=_font("Regular", points))
    post = kind == "post"
    margin = 72 if post else 60
    column = width - 2 * margin if post else 500
    small = 30 if post else 24
    base = height - margin - small
    draw.text((margin, margin), "TY 市場研究室", font=_font("Regular", small), fill=DIM)
    points = fit_size(item["name"], 92 if post else 72, 48, column, bold)  # one line whenever it can be read
    points, lines = fit_lines(item["name"], points, 40, column, 250 if post else 170, bold)
    y = margin + (72 if post else 100)
    for line in [*lines, "誰比較強？"]:
        draw.text((margin, y), line, font=_font("Bold", points), fill=WHITE)
        y += points * 1.28
    if post:
        end = _chips(draw, item["companies"], (margin, y + 60, column, 330), 46, bold)
        top = end + 56
        points, lines = fit_lines(item["summary"], 44, 26, column, base - 50 - top, regular)
        for index, line in enumerate(lines):
            draw.text((margin, top + index * points * LEADING), line, font=_font("Regular", points), fill=GOLD)
    else:
        left = margin + column + 60
        _chips(draw, item["companies"], (left, margin, width - left - margin, base - margin - 40), 40, bold, centred=True)
        tagline = "做什麼、差在哪、毛利率誰高，一家一家比"
        draw.text((margin, y + 28), tagline, font=_font("Bold", fit_size(tagline, 27, 18, column, bold)), fill=GOLD)
    draw.text((margin, base), "tymultiverse.cc/tools/peers", font=_font("Bold", small), fill=WHITE)
    draw.text((width - margin, base), "免費，不用登入", font=_font("Regular", small), fill=DIM, anchor="ra")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
