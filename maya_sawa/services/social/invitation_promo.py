"""The invitation to today's reading: its picture, and its post in the promotion system (docs/INVITATIONS.md).

A series of its own next to the services, the comparisons and the data cards (docs/SERVICE_PROMOTION.md): once a day, as soon
as the recording can be listened to, and never on a later day. The words come from the approved reading, without a model.
The look is the owner's reference of 2026-12-25, a partner seminar: studio portraits with large round corners on a very light
background. Portraits are business wear, cropped from the head to the chest, and only of the people who speak that day.
"""
import io
import json
import os
import re
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw

from ..invitation import CLOSING, FIELDS, NAME, NOTE, TAIPEI, clock, day_name, length
from ..market_presenters import PRESENTERS
from .card import _font, fit_lines, fit_size

SERIES = "invite"
HOURS = range(10, 18)   # the reading is approved a little after 10:00; in the evening "today" is nearly over
MAX_TEXT = 300          # with the address and the note it stays under Threads' 500
LAB = "TY 市場研究室"
COUNT = {1: "一", 2: "兩", 3: "三", 4: "四"}
PORTRAITS = Path(__file__).resolve().parent / "speakers"
SIZES = {"post": (1080, 1350), "preview": (1200, 630), "line": (1024, 676)}
BG, NAVY, INK, MUTED, RULE, ACCENT = (244, 248, 255), (9, 18, 52), (44, 56, 92), (98, 110, 142), (212, 221, 240), (36, 82, 210)


def enabled() -> bool:
    return os.getenv("INVITATION_PROMOTION_ENABLED", "false").lower() == "true"


def _line_up(people) -> str:
    """Who is on, by job: the fund manager, the researchers and their assistants."""
    seniors, assistants = _by_rank(people)
    manager = any(person["id"] == "maya" for person in seniors)
    groups = [f"{COUNT[count]}位{job}" for count, job in ((len(seniors) - manager, " AI 研究員"), (len(assistants), "研究助理"), (int(manager), " AI 基金經理人")) if count]
    return "和".join(filter(None, ["、".join(groups[:-1]), groups[-1]]))


def _by_rank(people) -> tuple[list, list]:
    assistants = [person for person in people if PRESENTERS[person["id"]].get("reportsTo")]
    return [person for person in people if person not in assistants], assistants


def text_of(item) -> str:
    people, lines = item["speakers"], []
    opening = (f"今天的市場精讀分享會，{_line_up(people)}輪流講：" if len(people) > 1
               else f"今天的市場精讀分享會，由 AI {'基金經理人' if people[0]['id'] == 'maya' else '研究員'}{people[0]['name']}主講：")
    ending = f"{length(item['seconds'])}，免費，不用報名，想從哪一段聽都可以："
    names = {person["id"]: person["name"] for person in people}
    room = MAX_TEXT - len(opening) - len(item["title"]) - len(ending) - 10
    for part in item["programme"]:
        if part["topic"] == CLOSING:
            continue
        line = f"{names[part['speaker']]}｜{part['topic']}"
        line = f"{clock(part['at'])} {line}" if part["at"] is not None else line
        if sum(map(len, lines)) + len(lines) + len(line) > room:
            break
        lines.append(line)
    return "\n\n".join(filter(None, [opening, f"「{item['title']}」", "\n".join(lines), ending]))


def pick(item, rows, now) -> dict | None:
    """Today's invitation, once, when there is something to listen to."""
    local = now.astimezone(TAIPEI)
    if not item or not item["seconds"] or item["day"] != local.date().isoformat() or local.hour not in HOURS:
        return None
    code = f"reading.{SERIES}-{item['day']}"   # the part after the dot is also the utm_campaign
    if any(row["code"] == code for row in rows):
        return None
    return {"series": SERIES, "code": code, "round": 1, "at": now.astimezone(timezone.utc).isoformat(), "title": f"{NAME}：{item['title']}",
            "text": text_of(item), "path": f"/tools/reading/{item['day']}", "note": NOTE,
            "image": f"/maya-sawa/market/publishing/invitations/{item['day']}/post.png"}


def still_today(row, now) -> bool:
    return datetime.fromisoformat(row["at"]).astimezone(TAIPEI).date() == now.astimezone(TAIPEI).date()


# ---- the picture ----

@lru_cache(maxsize=16)
def _portrait(who: str, width: int):
    """The studio portrait with large round corners."""
    height = round(width * 1.25)
    with Image.open(PORTRAITS / f"{who}.jpg") as source:
        photo = source.convert("RGB").resize((width, height), Image.LANCZOS)
    mask = Image.new("L", (width * 3, height * 3), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, width * 3 - 1, height * 3 - 1], radius=width * .39, fill=255)
    photo.putalpha(mask.resize((width, height), Image.LANCZOS))
    return photo


def title_lines(text, largest, smallest, width, height, measure):
    """(size, lines): one line per clause when the type stays large enough, else ordinary wrapping."""
    size, lines = fit_lines(text, largest, smallest, width, height, measure)
    clauses = re.findall(r"[^，。？！：；]+[，。？！：；]?", text)
    if len(lines) > 1 and 1 < len(clauses) <= 3:
        for smaller in range(size, max(smallest, int(size * .7)) - 1, -2):
            if all(measure(clause, smaller) <= width for clause in clauses) and len(clauses) * smaller * 1.26 <= height:
                return smaller, clauses
    return size, lines


class _Page:
    def __init__(self, kind):
        self.width, self.height = SIZES[kind]
        self.image = Image.new("RGB", SIZES[kind], BG)
        self.draw = ImageDraw.Draw(self.image)

    def measure(self, weight):
        return lambda text, size: self.draw.textlength(text, font=_font(weight, int(size)))

    def put(self, at, text, size, weight="Regular", fill=INK, width=None, anchor="la"):
        """One line, smaller when it would leave `width`."""
        size = fit_size(text, size, 16, width, self.measure(weight)) if width else size
        self.draw.text(at, text, font=_font(weight, size), fill=fill, anchor=anchor)
        return size

    def block(self, at, text, box, largest, smallest, leading=1.26):
        """The title: as large as the box allows. Returns where the next thing may start."""
        size, lines = title_lines(text, largest, smallest, *box, self.measure("Bold"))
        for index, line in enumerate(lines):
            self.draw.text((at[0], at[1] + index * size * leading), line, font=_font("Bold", size), fill=NAVY)
        return at[1] + len(lines) * size * leading

    def photo(self, who, at, width):
        found = _portrait(who, int(width))
        self.image.paste(found, (round(at[0]), round(at[1])), found)

    def person(self, person, at, width, name, role, lab=0):
        """Portrait, then the name in bold and the job below it."""
        self.photo(person["id"], at, width)
        y = at[1] + width * 1.25 + name * .3
        self.put((at[0], y), person["name"], name, "Bold", NAVY, width)
        self.put((at[0], y + name * 1.28), person["role"], role, width=width)
        if lab:
            self.put((at[0], y + name * 1.28 + role * 1.4), LAB, lab, width=width)

    def crowd(self, people, box, gap, name, role, rows=2, centred=False):
        """More than three people: the seniors above their assistants (or all in one row), as large as the box allows. Returns its bottom.
        One type size for all names, and an assistant's long job on two lines: 台股總經／研究助理."""
        left, top, width, height = box
        lines = [line for line in _by_rank(people) if line] if rows == 2 else [people]
        jobs = {person["id"]: person["role"].partition("研究助理") for person in people}
        words = [name * 1.6 + role * (2.7 if any(jobs[person["id"]][1] for person in line) else 1.45) for line in lines]
        most = max(map(len, lines))
        wide = min((width - gap * (most - 1)) / most, (height - gap * (len(lines) - 1) - sum(words)) / len(lines) / 1.25)
        name = min(fit_size(person["name"], name, 16, wide, self.measure("Bold")) for person in people)
        role = min(fit_size(jobs[person["id"]][0], role, 14, wide, self.measure("Regular")) for person in people)
        y = top
        for tall, line in zip(words, lines):
            start = left + (width - wide * len(line) - gap * (len(line) - 1)) / 2 if centred else left
            for index, person in enumerate(line):
                x, below = start + index * (wide + gap), y + wide * 1.25 + name * .25
                self.photo(person["id"], (x, y), wide)
                self.put((x, below), person["name"], name, "Bold", NAVY)
                for row, text in enumerate(filter(None, jobs[person["id"]][:2])):
                    self.put((x, below + name * 1.3 + row * role * 1.25), text, role)
            y += wide * 1.25 + tall + gap
        return y - gap

    def heading(self, at, size):
        """Name of the series, and that this is an invitation."""
        self.put(at, NAME, size, "Bold", NAVY)
        self.put((at[0] + self.measure("Bold")(NAME, size) + size * .5, at[1]), "邀請函", size)

    def png(self) -> bytes:
        buffer = io.BytesIO()
        self.image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()


def _row_height(row, size, also):
    return size * 1.95 + (size * 1.12 if also and row["also"] else 0)


def _programme(page, item, box):
    """Time, subject and speaker, one line each, as large as the box allows."""
    left, top, width, height = box
    rows, names = item["programme"], {person["id"]: person["name"] for person in item["speakers"]}
    for size in range(36, 21, -2):
        also = size >= 28
        if sum(_row_height(row, size, also) for row in rows) <= height:
            break
    timed = any(row["at"] is not None for row in rows)
    start = left + (size * 2.9 if timed else 0)
    alone = len(names) == 1
    who = 0 if alone else max(page.measure("Regular")(name, size * .84) for name in names.values()) + size
    y = top
    for row in rows:
        tall = _row_height(row, size, also)
        if y + tall > top + height + 1:
            break
        page.draw.line([left, y, left + width, y], fill=RULE, width=2)
        line = y + size * .42
        if row["at"] is not None:
            page.put((left, line), clock(row["at"]), size, "Bold", ACCENT)
        page.put((start, line), row["topic"], size, "Bold", NAVY, left + width - who - start)
        if not alone:
            page.put((left + width, line + size * .1), names[row["speaker"]], int(size * .84), anchor="ra")
        if also and row["also"]:
            text, room = "另談" + "、".join(row["also"]), left + width - start
            small = int(size * .72)
            while page.measure("Regular")(text, small) > room and "、" in text:
                text = text.rsplit("、", 1)[0].removesuffix("等") + "等"
            page.put((start, line + size * 1.32), text, small, fill=MUTED, width=room)
        y += tall
    page.draw.line([left, y, left + width, y], fill=RULE, width=2)


def _post(page, item):
    margin, column, people = 72, page.width - 144, item["speakers"]
    page.heading((margin, 62), 38)
    page.put((page.width - margin, 66), day_name(item["day"]), 32, anchor="ra")
    top = page.block((margin, 130), item["title"], (column, 210), 74, 46) + 30
    floor, words, gap = page.height - 142, 158, 30
    count = len(people)
    need = sum(_row_height(row, 34, True) for row in item["programme"])
    wide = min((column - gap * (count - 1)) / count, 420, max(236, (floor - need - 24 - words - top) / 1.25))
    begin = None
    if count > 3:
        begin = page.crowd(people, (margin, top, column, max(300, floor - need * .8 - 24 - top)), 20 if count < 6 else 14, 36, 26, rows=1) + 20
    elif count == 1:
        person, side = people[0], margin + wide + 44
        page.photo(person["id"], (margin, top), wide)
        middle = top + wide * 1.25 - 236
        page.put((side, middle), person["name"], 68, "Bold", NAVY, column - wide - 44)
        page.put((side, middle + 92), person["role"], 38, width=column - wide - 44)
        page.put((side, middle + 148), LAB, 34, width=column - wide - 44)
        words = 36
    else:
        for index, person in enumerate(people):
            page.person(person, (margin + index * (column + gap) / count, top), wide, 46, 31, 28)
    begin = begin or top + wide * 1.25 + words + 14
    _programme(page, item, (margin, begin, column, floor - begin))
    page.put((margin, page.height - 116), NOTE, 25, fill=MUTED, width=column)
    page.put((margin, page.height - 74), "tymultiverse.cc/tools/reading", 32, "Bold", NAVY)
    page.put((page.width - margin, page.height - 74), "，".join(filter(None, ["線上免費收聽", length(item["seconds"])])), 30, anchor="ra")


def _preview(page, item):
    margin, people = 56, item["speakers"]
    count, gap = len(people), 22
    wide = {1: 330, 2: 262, 3: 178}.get(count, 0)
    left = page.width - margin - wide * count - gap * (count - 1) if wide else 556
    column = left - margin - 44
    page.heading((margin, 54), 30)
    page.put((margin, 98), day_name(item["day"]), 25)
    page.block((margin, 160), item["title"], (column, 290), 62, 36)
    page.put((margin, page.height - 124), "，".join(filter(None, ["線上免費收聽", length(item["seconds"])])), 26, width=column)
    page.put((margin, page.height - 80), "tymultiverse.cc/tools/reading", 27, "Bold", NAVY, column)
    if count > 3:
        page.crowd(people, (left, 46, page.width - margin - left, page.height - 76), gap, 28, 21)
        return
    name, role = {1: (46, 30), 2: (40, 27), 3: (34, 23)}[count]
    top = (page.height - wide * 1.25 - name * 1.6 - role * 1.4) / 2
    for index, person in enumerate(people):
        page.person(person, (left + index * (wide + gap), top), wide, name, role)


def _line(page, item):
    """For the chat: the message under it carries the subject and the programme as text, so only faces and names are here."""
    margin, people, gap = 44, item["speakers"], 27
    page.heading((margin, 40), 46)
    page.put((page.width - margin, 46), day_name(item["day"]), 36, anchor="ra")
    wide = 294
    if len(people) == 1:
        person, side, room = people[0], margin + wide + 48, page.width - 2 * margin - wide - 48
        page.photo(person["id"], (margin, 124), wide + 60)
        side += 60
        page.put((side, 330), person["name"], 74, "Bold", NAVY, room - 60)
        page.put((side, 430), person["role"], 42, width=room - 60)
        page.put((side, 492), FIELDS[person["id"]], 36, fill=MUTED, width=room - 60)
        return
    if len(people) > 3:
        one = len(people) <= 5
        page.crowd(people, (margin, 170 if one else 114, page.width - 2 * margin, page.height - 126), 22, *((38, 28) if one else (32, 23)), rows=1 if one else 2, centred=True)
        return
    left = (page.width - wide * len(people) - gap * (len(people) - 1)) / 2
    for index, person in enumerate(people):
        page.person(person, (left + index * (wide + gap), 122), wide, 54, 35)


def render(item, kind: str) -> bytes:
    """Drawn once and kept: after a LINE message every friend's phone asks for the same picture within a minute."""
    return _drawn(json.dumps({key: item[key] for key in ("day", "title", "speakers", "programme", "seconds")}, sort_keys=True), kind)


@lru_cache(maxsize=8)
def _drawn(item: str, kind: str) -> bytes:
    page = _Page(kind)
    {"post": _post, "preview": _preview, "line": _line}[kind](page, json.loads(item))
    return page.png()
