"""Posts and pictures of the data cards (docs/SHARE_CARDS.md): one a day in the evening, each issue once.

A series of its own next to the services and the comparisons (docs/SERVICE_PROMOTION.md). The text is made from the card's own
rows, without a model, and the link opens exactly the issue that was posted. Off until the owner has seen the texts and pictures.
"""
import io
import os
import re
from datetime import datetime, timedelta, timezone

from PIL import Image, ImageDraw

from ..share_cards import BY_ID, KINDS, TAIPEI
from .card import CLOSING, LEADING, _font, fit_lines, fit_size

SERIES = "card"
HOURS = range(18, 22)     # Taipei: the comparisons go out from 08:00 and the service of the day from 12:00
MAX_TEXT, MAX_LINES = 330, 6
NOTE = "由 AI 整理公開資料，僅供研究參考，非投資建議。"
SIZES = {"post": (1080, 1350), "preview": (1200, 630)}
BG, WHITE, DIM, EDGE, GOLD = (11, 11, 13), (245, 245, 247), (169, 169, 178), (52, 52, 59), (227, 185, 60)
TONES = {"up": (255, 99, 99), "down": (74, 201, 138)}
RESEARCHERS = {"maya": "Maya", "chin": "陳子晴", "uiobbeci": "Uiobbeci"}


def enabled() -> bool:
    return os.getenv("SHARE_CARD_PROMOTION_ENABLED", "false").lower() == "true"


def text_of(card) -> str:
    post, lines = card["post"], []
    room = MAX_TEXT - len(post["hook"]) - len(post["closing"]) - 4
    for line in post["lines"][:MAX_LINES]:
        if sum(map(len, lines)) + len(lines) + len(line) > room:
            break
        lines.append(line)
    return "\n\n".join([post["hook"], "\n".join(lines), post["closing"]])


def entry_of(card, turn, now) -> dict:
    kind, issue = card["kind"], card["issue"]
    return {"series": SERIES, "code": f"cards.{kind}", "round": turn, "issue": issue, "at": now.astimezone(timezone.utc).isoformat(),
            "title": f"資料卡：{card['title']['zh']}", "text": text_of(card), "path": f"/tools/cards/{kind}/{issue}", "note": NOTE,
            "image": f"/maya-sawa/market/publishing/share-cards/{kind}/{issue}/post.png"}


def _waiting(cards, rows, now) -> list[tuple[str, dict, int]]:
    """Issues that may still go out, the kind that waited longest first: (time of its last post, card, round)."""
    last, turns, posted = {}, {}, set()
    for row in rows:
        if row.get("series") == SERIES:
            kind = row["code"].split(".", 1)[1]
            last[kind], turns[kind] = row["at"], row["round"]
            posted.add((kind, row["issue"]))
    order = {kind.id: number for number, kind in enumerate(KINDS)}
    found = [(last.get(card["kind"], ""), card, turns.get(card["kind"], 0) + 1) for card in cards
             if card["kind"] in BY_ID and (card["kind"], card["issue"]) not in posted
             and now - datetime.fromisoformat(card["createdAt"]) <= timedelta(days=BY_ID[card["kind"]].fresh_days)]
    return sorted(found, key=lambda item: (item[0], order[item[1]["kind"]]))


def _for_day(waiting, weekday):
    """The card of that weekday; Tuesdays, Thursdays and days without their own card take the one that waited longest."""
    own = [item for item in waiting if BY_ID[item[1]["kind"]].weekday == weekday]
    return (own or [item for item in waiting if BY_ID[item[1]["kind"]].weekday is None] or [None])[0]


def pick(cards, rows, now) -> dict | None:
    local = now.astimezone(TAIPEI)
    mine = [row for row in rows if row.get("series") == SERIES]
    if local.hour not in HOURS or (mine and datetime.fromisoformat(mine[-1]["at"]).astimezone(TAIPEI).date() >= local.date()):
        return None
    found = _for_day(_waiting(cards, rows, now), local.weekday())
    return entry_of(found[1], found[2], now) if found else None


def read_cards() -> list[dict]:
    from ...databases.share_card_db import share_card_db
    return share_card_db().latest()


def summary(cards, rows, now) -> dict:
    """The owner's list: every kind, its newest issue and when it was last posted, and what goes out next."""
    last = {row["code"].split(".", 1)[1]: row for row in rows if row.get("series") == SERIES}
    newest = {card["kind"]: card for card in cards}
    found = _for_day(_waiting(cards, rows, now), now.astimezone(TAIPEI).weekday())
    upcoming = entry_of(found[1], found[2], now) if found else None
    return {"enabled": enabled(), "next": upcoming and {"title": upcoming["title"], "text": upcoming["text"], "path": upcoming["path"]},
            "kinds": [{"kind": kind.id, "title": newest[kind.id]["title"] if kind.id in newest else None, "issue": newest.get(kind.id, {}).get("issue"),
                       "weekday": kind.weekday, "posted": last.get(kind.id, {}).get("at"), "researcher": kind.researcher} for kind in KINDS]}


# ---- the picture ----

def wrap(text, width, measure) -> list[str]:
    """Like card.wrap, but a number with its sign, separators and unit stays in one piece."""
    lines, line = [], ""
    for token in re.findall(r"[0-9A-Za-z.,%+\-–/:&']+ ?|.", text):
        if line and token[0] not in CLOSING and measure(line + token.rstrip()) > width:
            kept = line.rstrip("（「《( ")   # an opening bracket goes down with its text
            lines.append(kept)
            line = line[len(kept):].lstrip()
        line += token
    return [*lines, line.rstrip()]


DATED = re.compile(r"(.+?)（([^（）]+)）")
BELOW = .72               # headings, and a month below its figure


def _table(card, width, height, sizes, measure, below=False):
    """Largest type at which the table fits: (points, column widths, rows as lists of lines). Rows that do not fit are left out.
    `below`: "1,085 億（2026-07）" becomes two lines, the figure and its month."""
    columns = card["columns"]
    rows = [[cell["zh"] for cell in row] for row in card["rows"]]
    wide = next((index for index, item in enumerate(columns) if item.get("wide")), None)
    weight = lambda index: "Bold" if index == 0 and len(columns) > 1 else "Regular"   # a list of sentences is not a list of names
    split = lambda index, text: list(found.groups()) if below and columns[index].get("number") and (found := DATED.fullmatch(text)) else [text]
    best = None
    for points in sizes:
        gap = points * .9
        need = [max([measure(columns[index]["zh"], points * BELOW, "Regular")] + [measure(split(index, row[index])[0], points, weight(index)) for row in rows])
                for index in range(len(columns))]
        room = width - gap * (len(columns) - 1)
        if sum(need) > room:
            if wide is None:
                continue
            need[wide] = room - sum(value for index, value in enumerate(need) if index != wide)
            if need[wide] < points * 7:
                continue
        lines = [[wrap(text, need[index], lambda part: measure(part, points, weight(index)))[:3] if index == wide else split(index, text)
                  for index, text in enumerate(row)] for row in rows]
        used, shown = points * 1.7, 0
        for row in lines:
            used += max(map(len, row)) * points * 1.36 + points * .95
            if used > height:
                break
            shown += 1
        found = (points, need, lines[:shown], gap)
        if shown == len(rows):
            return found
        if best is None or shown > len(best[2]):
            best = found
        if shown >= 5 and points <= sizes[len(sizes) // 2]:
            return found   # enough to read: a smaller type would only squeeze in more
    return best


def table_for_post(card, width, height, sizes, measure):
    """Figures that carry their month make a wide table with small type; with the month below, the tall picture is used."""
    plain = _table(card, width, height, sizes, measure)
    if plain[0] >= 34 or not any(DATED.fullmatch(cell["zh"]) for row in card["rows"] for cell in row[1:]):
        return plain
    tall = _table(card, width, height, sizes, measure, below=True)
    return tall if tall and tall[0] > plain[0] and len(tall[2]) >= len(plain[2]) else plain


def render(card, shape: str) -> bytes:
    """The card as a picture: title, the day of the data, the table and who made it."""
    size = width, height = SIZES[shape]
    image = Image.new("RGB", size, BG)
    draw = ImageDraw.Draw(image)
    measure = lambda text, points, weight="Bold": draw.textlength(text, font=_font(weight, int(points)))
    post = shape == "post"
    margin, small = (64, 28) if post else (52, 22)
    column_width, base = width - 2 * margin, height - margin - small
    draw.text((margin, margin), "TY 市場研究室", font=_font("Regular", small), fill=DIM)
    draw.text((width - margin, margin), card["dated"]["zh"], font=_font("Regular", small), fill=DIM, anchor="ra")
    points, lines = fit_lines(card["title"]["zh"], 76 if post else 54, 40 if post else 34, column_width, 200 if post else 70, measure)
    y = margin + small + (40 if post else 22)
    for line in lines:
        draw.text((margin, y), line, font=_font("Bold", points), fill=WHITE)
        y += points * 1.3
    lead_points, lead = fit_lines(card["lead"]["zh"], 34 if post else 26, 24 if post else 20, column_width, 110 if post else 40, lambda text, size: measure(text, size, "Regular"))
    y += 10 if post else 4
    for line in lead:
        draw.text((margin, y), line, font=_font("Regular", lead_points), fill=GOLD)
        y += lead_points * LEADING
    top, end = y + (34 if post else 14), base - (92 if post else 26)
    points, widths, rows, gap = table_for_post(card, column_width, end - top, range(46, 21, -2), measure) if post else _table(card, column_width, end - top, range(32, 17, -2), measure)
    spare = max(0, column_width - sum(widths) - gap * (len(widths) - 1))
    if len(widths) > 1:
        gap += spare / (len(widths) - 1)
    lefts = [margin + sum(widths[:index]) + gap * index for index in range(len(widths))]

    def put(index, text, at, weight, size, fill):
        right = card["columns"][index].get("number")
        draw.text((lefts[index] + (widths[index] if right else 0), at), text, font=_font(weight, int(size)), fill=fill, anchor="ra" if right else "la")
    for index, item in enumerate(card["columns"]):
        put(index, item["zh"], top, "Regular", points * BELOW, DIM)
    y = top + points * 1.45
    used = points * 1.45 + sum(max(map(len, row)) * points * 1.36 + points * .84 for row in rows)
    air = points * .42 + min(points * .5, max(0, end - top - used) / (2 * len(rows)))   # a short table uses the room it has
    for number, row in enumerate(rows):
        draw.line([margin, y, width - margin, y], fill=EDGE, width=2)
        y += air
        for index, cell in enumerate(row):
            fill = TONES.get(card["rows"][number][index].get("tone"), WHITE)
            for offset, line in enumerate(cell):
                month = offset and card["columns"][index].get("number")
                put(index, line, y + offset * points * 1.36, "Bold" if index == 0 and len(row) > 1 else "Regular", points * BELOW if month else points, DIM if month else fill)
        y += max(map(len, row)) * points * 1.36 + air
    left_out = len(card["rows"]) - len(rows)
    if post:
        source = f"資料：{card['source']['zh']}" + (f"　另有 {left_out} 項在網頁上" if left_out else "")
        draw.text((margin, base - 52), source, font=_font("Regular", fit_size(source, 24, 16, column_width, lambda text, size: measure(text, size, "Regular"))), fill=DIM)
    draw.text((margin, base), "tymultiverse.cc/tools/cards", font=_font("Bold", small), fill=WHITE)
    draw.text((width - margin, base), f"整理：{RESEARCHERS[card['researcher']]}（AI {'基金經理人' if card['researcher'] == 'maya' else '研究員'}）", font=_font("Regular", small), fill=DIM, anchor="ra")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()
