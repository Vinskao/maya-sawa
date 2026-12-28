"""The invitation to one daily reading (2026-12-25, docs/INVITATIONS.md): who speaks today, about what, from which minute.

Every episode is given by one to three researchers, each on the field that researcher knows, so it is presented like a
seminar. Nothing here is written by a model: the subjects are the headings of the approved reading, the speakers are its own,
and the times come from the finished recording. Only the speakers of that day are named, nobody else.
An assistant's part counts for the researcher who sums it up: the cards hold three portraits, and Yui has no business photo yet.
"""
import re
from datetime import date, datetime
from zoneinfo import ZoneInfo

from .daily_maya_cast import check_speakers, infer_speakers, owners_apply, paragraphs, parse_timeline
from .market_presenters import PRESENTERS

TAIPEI = ZoneInfo("Asia/Taipei")
ROLES = {"maya": "基金經理人", "chin": "總經研究員", "uiobbeci": "產業研究員"}
FIELDS = {"maya": "大盤、槓桿與部位", "chin": "利率、通膨與流動性", "uiobbeci": "產業、營收與存貨"}
NAME = "市場精讀分享會"
NOTE = "講者是 TY Multiverse 的 AI 研究團隊。內容由公開資料整理，非投資建議。"
OPENING, CLOSING = "開場", "結語"
WEEKDAYS = "一二三四五六日"
_HEADING = re.compile(r"^##\s+(.+?)\s*$", re.M)
# Labels for the writer and the reviewer; a guest only needs the subject.
_LABEL = re.compile(r"^(?:[^｜：]{1,8}｜)?(?:(?:總經|個股|台股|總體)\s*：\s*)?")
# Our own positions are not for an invitation, and "other events" tells a guest nothing.
_SKIP = re.compile(r"(?<!內部人)持股|持倉|(?:^|：)其他")
_BYTES_PER_SECOND = 48000 / 8                # the recordings are 48 kbit/s


def _pairs(text: str) -> set[str]:
    letters = "".join(re.findall(r"[一-鿿A-Za-z]", text))
    return {letters[index:index + 2] for index in range(len(letters) - 1)}


def _sections(reading: str | None) -> list[tuple[str, str]]:
    """[(subject, heading and text)] of the reader's version, without the labels."""
    parts = _HEADING.split(reading or "")
    return [(CLOSING if re.search(r"結語|總結", heading) else _LABEL.sub("", heading).strip() or heading, heading + text)
            for heading, text in zip(parts[1::2], parts[2::2]) if not _SKIP.search(heading)]


def _host(who: str) -> str:
    return PRESENTERS[who].get("reportsTo") or who


def _turns(row: dict) -> list[dict]:
    """The script as turns of one speaker each, with the subjects whose text that turn covers."""
    spoken = paragraphs(row["content"])
    speakers = row.get("speakers")
    if not speakers or check_speakers(row["content"], speakers):
        speakers = infer_speakers(spoken)
    speakers = [_host(who) for who in speakers]
    turns, turn_of = [], []
    for who in speakers:
        if not turns or turns[-1]["speaker"] != who:
            turns.append({"speaker": who, "topics": []})
        turn_of.append(len(turns) - 1)
    words = [_pairs(text) for text in spoken]
    for subject, text in _sections(row.get("reading")):
        mine = _pairs(text)
        # The reader's version says the same as the script with other words: the paragraph sharing most of them is its place.
        best = max(range(len(spoken)), key=lambda index: len(mine & words[index]) / (len(words[index]) or 1) ** .5)
        found = turns[len(turns) - 1 if subject == CLOSING else turn_of[best]]["topics"]
        if subject not in found:
            found.append(subject)
    return turns


def _best(topics: list[str], title: str) -> str | None:
    """Of several subjects the one the title names; the first when it names none."""
    return max(topics, key=lambda topic: len(_pairs(topic) & _pairs(title)), default=None)


def build(row: dict, recording: dict | None) -> dict | None:
    """`row`: an approved reading; `recording`: {voice, size} once the audio exists. None before the content decided who speaks."""
    if not owners_apply(date.fromisoformat(row["day"])):
        return None
    turns, title = _turns(row), (row.get("title") or "").strip()
    marks = []
    for who, at in parse_timeline(recording["voice"]) if recording else []:
        if not marks or marks[-1][0] != _host(who):
            marks.append((_host(who), at))
    if recording and len(turns) == 1:
        marks = [(turns[0]["speaker"], 0.0)]
    timed = [who for who, _ in marks] == [turn["speaker"] for turn in turns]
    speakers, programme = [], []
    listed = {turn["speaker"] for turn in turns if set(turn["topics"]) - {CLOSING}}
    for index, turn in enumerate(turns):
        who = turn["speaker"]
        subjects = [topic for topic in turn["topics"] if topic != CLOSING]
        main = _best(subjects, title)
        if not main and (index == 0 or who not in listed):   # no heading of its own: the opening, or this speaker's only part
            main = FIELDS[who] if index else OPENING
        listed.add(who)
        if main or turn["topics"]:
            others = [re.split(r"[：，]", topic)[0] for topic in subjects if topic != main]
            programme.append({"at": int(marks[index][1]) if timed else None, "speaker": who, "topic": main or CLOSING, "also": others})
        if who not in [speaker["id"] for speaker in speakers]:
            own = [topic for other in turns if other["speaker"] == who for topic in other["topics"] if topic != CLOSING]
            speakers.append({"id": who, "name": PRESENTERS[who]["name"], "role": ROLES[who], "topic": _best(own, title) or FIELDS[who]})
    if len(turns) == 1:   # one voice from beginning to end: the subjects are the programme, only the start has a time
        subjects = [topic for topic in turns[0]["topics"] if topic != CLOSING] or [CLOSING]
        programme = [{"at": 0 if timed and not index else None, "speaker": turns[0]["speaker"], "topic": topic, "also": []}
                     for index, topic in enumerate(subjects)]
    return {"day": row["day"], "title": title, "speakers": speakers, "programme": programme,
            "seconds": round(recording["size"] / _BYTES_PER_SECOND) if recording else None}


# ---- from the database ----

def stores():
    from ..databases.daily_maya_db import get_daily_maya_db
    from ..databases.market_audio_db import MarketAudioDatabase
    from ..databases.market_dashboard_db import market_dashboard_db
    return get_daily_maya_db(), MarketAudioDatabase(market_dashboard_db.engine)


def _found(row: dict, audio) -> dict | None:
    """The invitation with the text to read along and the address of the recording. The reviewer's notes stay inside."""
    recording = audio.recording("daily", row["id"])
    invited = build(row, recording)
    return invited and {**invited, "reading": row.get("reading") or row["content"],
                        "audio": f"/maya-sawa/market/audio/daily/{row['id']}/{recording['revision']}" if recording else None}


def read(day: str | None = None) -> dict | None:
    """The invitation of one Taipei day, today by default; None when that day has none."""
    readings, audio = stores()
    rows = readings.published(day=day or datetime.now(TAIPEI).date().isoformat(), limit=1)
    return _found(rows[0], audio) if rows else None


def latest() -> dict | None:
    readings, audio = stores()
    rows = readings.published(limit=1)
    return _found(rows[0], audio) if rows else None


def recent(limit: int = 30) -> list[dict]:
    """{day, title, speakers} of the latest readings that have an invitation, newest first, one per day."""
    found = {}
    for row in stores()[0].published(limit=limit):
        if row["day"] not in found and owners_apply(date.fromisoformat(row["day"])):
            found[row["day"]] = {"day": row["day"], "title": row["title"], "speakers": [person["id"] for person in build(row, None)["speakers"]]}
    return list(found.values())


# ---- how it is said ----

def clock(seconds: int) -> str:
    return f"{seconds // 60}:{seconds % 60:02d}"


def length(seconds: int | None) -> str:
    return f"約 {max(1, round(seconds / 60))} 分鐘" if seconds else ""


def day_name(day: str) -> str:
    found = date.fromisoformat(day)
    return f"{found.month}月{found.day}日（{WEEKDAYS[found.weekday()]}）"
