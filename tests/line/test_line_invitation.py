"""The invitation to today's reading on LINE: on which days it goes out, what it looks like, and its feedback buttons."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from maya_sawa.services import invitation
from maya_sawa.services.line import invite, replies, runner
from maya_sawa.services.line.client import LineClient, LineRefused, LineUnknown

ROW = json.loads((Path(__file__).parents[1] / "fixtures" / "daily_readings.json").read_text(encoding="utf-8"))[0]
MONDAY = datetime(2027, 1, 4, 3, 0, tzinfo=timezone.utc)      # 11:00 in Taipei, the first Monday of a month of 31 days
SATURDAY = MONDAY + timedelta(days=5)


def item(now=MONDAY, seconds=401, **more):
    return {**invitation.build(ROW, ROW["recording"]), "day": now.date().isoformat(), "seconds": seconds, **more}


class State(dict):
    def set(self, key, value): self[key] = value
    def delete(self, key): self.pop(key, None)


class Line:
    def __init__(self, friends=10, left=200, error=None, valid=True):
        self._friends, self._left, self.error, self.sent, self.asked, self.valid = friends, left, error, [], [], valid

    def friends(self, day):
        self.asked.append(day)
        return self._friends.get(day) if isinstance(self._friends, dict) else self._friends

    def remaining(self): return self._left
    def problem(self, messages): return None if self.valid else "LINE answered 400 invalid property"

    def broadcast(self, messages, key):
        self.sent.append((messages, key))
        if self.error:
            raise self.error


DIGEST = {"stocks": [], "macro": None, "comparisons": [{"id": "MEMORY", "name": "記憶體", "updatedAt": SATURDAY.isoformat(),
                                                          "content": json.dumps({"summary": {"zh": "兩家的差異"}})}]}
NOTHING = {"stocks": [], "macro": None, "comparisons": []}


def run(now, line, state=None, today="yes", material=DIGEST, notes=None):
    found = item(now) if today == "yes" else today
    return runner.run_day(State() if state is None else state, line, lambda: material, lambda: found, now, lambda *note: (notes if notes is not None else []).append(note))


# ---- which days ----

@pytest.mark.parametrize("friends,left,plan", [
    (14, 200, (0, 2, 5)),     # 12 days left on Monday, Wednesday and Saturday; counted for 16 people, two may still join
    (15, 200, (2, 5)),        # counted for 18: 216 is too much, Wednesday and Saturday need 144
    (22, 200, (5,)),          # only the Saturdays fit
    (60, 200, (5,)),          # the weekly digest is checked again on its own day
    (900, None, (0, 2, 5)),   # no limit
])
def test_the_plan_with_the_most_days_that_the_free_messages_cover(friends, left, plan):
    assert invite.plan(MONDAY.date(), friends, left) == plan


def test_at_the_end_of_a_month_only_the_remaining_days_count():
    assert invite.plan(datetime(2027, 1, 25).date(), 34, 120) == (0, 2, 5)              # Mon 25, Wed 27, Sat 30, for 40 people
    assert invite.plan(datetime(2027, 1, 25).date(), 35, 120) == (2, 5)


def test_monday_goes_out_only_when_the_whole_month_stays_free():
    line, state, notes = Line(friends=10), State(), []
    assert run(MONDAY, line, state, notes=notes) == "sent" and len(line.sent) == 1 and notes[0][2] == "update"
    assert run(MONDAY + timedelta(hours=1), line, state) == "not due" and len(line.sent) == 1
    few = Line(friends=25)
    assert run(MONDAY, few, state := State()) == "kept for Saturday" and few.sent == []
    assert run(MONDAY + timedelta(minutes=10), few, state) == "not due"                 # decided once a day


def test_a_month_never_costs_more_than_the_free_messages():
    for friends in (1, 7, 12, 15, 21, 25, 39, 60, 130, 201):
        left, state = 200, State()
        for day in range(31):
            now = datetime(2027, 1, 1, 3, 0, tzinfo=timezone.utc) + timedelta(days=day)
            line = Line(friends, left)
            material = {**DIGEST, "comparisons": [{**DIGEST["comparisons"][0], "id": f"G{day}", "updatedAt": now.isoformat()}]}
            run(now, line, state, material=material)
            left -= friends * len(line.sent)
        assert left >= 0, friends
        if friends <= 40:
            assert left <= 200 - friends * 5, friends      # every Saturday went out


def test_friends_who_join_during_the_month_do_not_cost_the_last_saturday():
    for start in range(1, 20):
        left, state, saturdays = 200, State(), 0
        for day in range(31):
            now, friends = datetime(2027, 1, 1, 3, 0, tzinfo=timezone.utc) + timedelta(days=day), start + day // 10
            line = Line(friends, left)
            run(now, line, state, material=NOTHING)
            left -= friends * len(line.sent)
            saturdays += len(line.sent) if now.weekday() == 5 else 0
        assert left >= 0 and saturdays == 5, start


def test_other_days_and_hours_are_silent():
    for now in (MONDAY - timedelta(hours=2), MONDAY + timedelta(hours=8), MONDAY + timedelta(days=1), MONDAY + timedelta(days=3), MONDAY + timedelta(days=6)):
        line = Line()
        assert run(now, line) == "not due" and line.sent == []


def test_without_a_recording_a_weekday_waits_and_asks_line_nothing():
    for today in (None, item(seconds=None)):
        line = Line()
        assert run(MONDAY, line, today=today) == "waiting for the reading" and line.sent == line.asked == []


def test_the_friend_count_of_an_earlier_day_is_used_while_yesterdays_is_not_ready():
    line = Line(friends={"20270102": 10})
    assert run(MONDAY, line) == "sent" and line.asked == ["20270103", "20270102"]
    unknown = Line(friends=None)
    state = State()
    assert run(MONDAY, unknown, state) == "friends unknown" and unknown.sent == []      # never a guess with the allowance
    assert run(MONDAY + timedelta(minutes=10), Line(), state) == "sent"


# ---- Saturday ----

def test_saturday_carries_the_invitation_and_the_digest_in_one_broadcast():
    line, state = Line(), State()
    assert run(SATURDAY, line, state) == "sent"
    (messages, _), = line.sent
    assert [message["type"] for message in messages] == ["flex", "text"] and "兩家的差異" in messages[1]["text"]
    assert run(SATURDAY + timedelta(hours=1), line, state) == "not due"


def test_saturday_waits_for_the_reading_but_the_digest_does_not_depend_on_it():
    line, state = Line(), State()
    early = SATURDAY - timedelta(minutes=50)                                             # 10:10
    assert run(early, line, state, today=None) == "waiting for the reading" and line.sent == []
    assert run(SATURDAY + timedelta(minutes=40), line, state, today=None) == "sent"      # 11:40
    assert [message["type"] for message in line.sent[0][0]] == ["text"]
    alone = Line()
    assert run(SATURDAY, alone, material=NOTHING) == "sent" and [m["type"] for m in alone.sent[0][0]] == ["flex"]
    assert run(SATURDAY + timedelta(hours=1), Line(), today=None, material=NOTHING) == "nothing new"


def test_an_unclear_answer_is_repeated_with_the_same_key_and_a_refusal_ends_the_day():
    line, state = Line(error=LineUnknown("ReadTimeout")), State()
    assert run(MONDAY, line, state) == "try again"
    line.error = None
    assert run(MONDAY + timedelta(minutes=10), line, state) == "sent" and line.sent[0][1] == line.sent[1][1]
    wednesday = Line()
    run(MONDAY + timedelta(days=2), wednesday, state)
    assert wednesday.sent[0][1] != line.sent[0][1]
    refused, state, notes = Line(error=LineRefused("LINE answered 429")), State(), []
    assert run(MONDAY, refused, state, notes=notes) == "refused" and run(MONDAY, refused, state) == "not due" and len(notes) == 1


def test_switched_off_the_weekly_digest_goes_on_as_before(monkeypatch):
    monkeypatch.setenv("LINE_INVITATION_ENABLED", "false")
    line = Line()
    assert run(MONDAY, line) == "not due" and line.sent == []
    assert run(SATURDAY - timedelta(minutes=50), line) == "sent" and [m["type"] for m in line.sent[0][0]] == ["text"]


def test_an_invitation_line_would_refuse_does_not_take_the_digest_with_it():
    line, notes = Line(valid=False), []
    assert run(SATURDAY, line, notes=notes) == "sent" and [m["type"] for m in line.sent[0][0]] == ["text"]
    assert "invalid property" in notes[0][1]
    weekday, state = Line(valid=False), State()
    assert run(MONDAY, weekday, state) == "refused" and weekday.sent == [] and run(MONDAY, weekday, state) == "not due"


def test_the_format_check_asks_line_without_sending():
    seen = []

    def answer(request):
        seen.append(request.url.path)
        return httpx.Response(400, json={"message": "invalid property"}) if b"bad" in request.content else httpx.Response(200, json={})
    client = LineClient("TOKEN-1", httpx.Client(transport=httpx.MockTransport(answer)))
    assert client.problem([{"type": "flex"}]) is None and "invalid property" in client.problem([{"type": "bad"}])
    assert set(seen) == {"/v2/bot/message/validate/broadcast"}


# ---- the message ----

def parts(node):
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from parts(value)
    elif isinstance(node, list):
        for value in node:
            yield from parts(value)


def test_the_message_shows_the_speakers_and_the_programme():
    message = invite.message(item())
    words = "\n".join(part["text"] for part in parts(message) if part.get("type") in ("text", "span") and part.get("text"))
    for expected in ("融資追繳升溫", "1:13", "Maya", "陳子晴", "Uiobbeci", "約 7 分鐘", "AI 研究團隊", "非投資建議"):
        assert expected in words, expected
    assert "合成" not in words and "真人" not in words  # researchers are introduced like people (skill ai-colleagues)
    assert message["contents"]["hero"]["url"] == "https://tymultiverse.cc/maya-sawa/market/publishing/invitations/2027-01-04/line.png"
    assert "Wavo" not in words and "創辦人" not in words
    opened = [part["uri"] for part in parts(message) if part.get("type") == "uri"]
    assert set(opened) == {"https://tymultiverse.cc/tools/reading/2027-01-04?utm_source=line&utm_campaign=invite-2027-01-04"}


def test_the_message_stays_inside_lines_limits():
    long = item(title="長" * 90, programme=[{"at": n * 60, "speaker": "maya", "topic": "題" * 60, "also": ["另"] * 9} for n in range(9)])
    for found in (item(), long, item(speakers=item()["speakers"][:1])):
        message = invite.message(found)
        assert len(message["altText"]) <= 400 and len(json.dumps(message["contents"], ensure_ascii=False).encode()) < 30_000
        for part in parts(message["contents"]):
            assert part.get("text") != "" and len(part.get("label", "")) <= 20 and len(part.get("data", "")) <= 300 and len(part.get("displayText", "")) <= 300


def test_three_buttons_ask_whether_it_was_useful():
    taps = [part for part in parts(invite.message(item())) if part.get("type") == "postback"]
    assert [invite.read_tap(tap["data"]) for tap in taps] == [("reading", "2027-01-04", answer, None) for answer in ("useful", "okay", "unclear")]
    assert [tap["displayText"] for tap in taps] == ["有幫助", "普通", "不太懂"]


@pytest.mark.parametrize("data", ["ask-stock", "", "fb|reading", "fb|portfolio|x|useful|", "fb|reading|2027-01-04|great|", "fb|reading|a b|useful|", "fb|reading|x|useful|hard", "fb|test|x|useful|"])
def test_other_taps_are_not_feedback(data):
    assert invite.read_tap(data) is None


# ---- answering ----

class Chat:
    def __init__(self): self.told = []
    def reply(self, token, message): self.told.append((token, message))


USER = {"source": {"type": "user", "userId": "U-very-secret"}}


@pytest.fixture
def chat(monkeypatch):
    kept = []
    monkeypatch.setenv("LINE_CHANNEL_SECRET", "secret")
    monkeypatch.setattr(runner, "keep_feedback", lambda *row: kept.append(row))
    monkeypatch.setattr(runner, "names", lambda: {"2330": "台積電"})
    monkeypatch.setattr(runner, "read", lambda kind, code: {"productType": kind, "code": code, "name": "台積電", "revision": 7, "updatedAt": "2027-01-03T20:00:00+00:00",
                                                            "content": "【結論】買（維持）\n重點\n\n【給讀者】營收成長。"})
    monkeypatch.setattr(runner, "invited", lambda: item())
    return Chat(), kept


def tap(data): return {"type": "postback", "replyToken": "t", "postback": {"data": data}, **USER}
def say(text): return {"type": "message", "replyToken": "t", "message": {"type": "text", "text": text}, **USER}
def actions(message): return [row["action"] for row in message["quickReply"]["items"]]


def test_a_tap_is_kept_without_the_person_and_thanked_for_free(chat, caplog):
    line, kept = chat
    assert runner.handle([tap("fb|reading|2027-01-04|useful|")], line) == 1
    (visitor, channel, *rest), = kept
    assert channel == "line" and rest == ["reading", "2027-01-04", "useful", None]
    assert "secret" not in visitor and len(visitor) == 32 and "U-very-secret" not in caplog.text
    assert "謝謝" in line.told[0][1]["text"] and "reasons" not in line.told[0][1]


def test_not_useful_asks_once_for_the_reason_with_buttons(chat):
    line, kept = chat
    runner.handle([tap("fb|reading|2027-01-04|unclear|")], line)
    asked = [invite.read_tap(action["data"]) for action in actions(line.told[0][1]) if action["type"] == "postback"]
    assert ("reading", "2027-01-04", "unclear", "hard") in asked and len(asked) == 5
    runner.handle([tap("fb|reading|2027-01-04|unclear|hard")], line)
    assert kept[0][0] == kept[1][0] and kept[1][-1] == "hard"                            # the same row, now with its reason
    assert not [action for action in actions(line.told[1][1]) if action["type"] == "postback"]


def test_after_every_analysis_the_buttons_are_there_and_help_has_none(chat):
    line, _ = chat
    runner.handle([say("2330"), say("總經"), say("怎麼用")], line)
    taps = [[invite.read_tap(action["data"]) for action in actions(message) if action["type"] == "postback"] for _, message in line.told]
    assert taps[0] == [("stock", "2330.7", answer, None) for answer in ("useful", "okay", "unclear")]
    assert taps[1][0] == ("macro", "US.7", "useful", None) and taps[2] == []


def test_asking_for_todays_reading_gets_the_invitation_for_free(chat, monkeypatch):
    line, _ = chat
    runner.handle([say(word) for word in ("今日精讀", "精讀", "邀請函", "分享會")], line)
    assert [message["type"] for _, message in line.told] == ["flex"] * 4
    monkeypatch.setattr(runner, "invited", lambda: None)
    runner.handle([say("精讀")], line)
    assert "https://tymultiverse.cc/tools/reading/" in line.told[-1][1]["text"]


def test_feedback_that_cannot_be_stored_is_not_thanked_for(chat, monkeypatch):
    line, _ = chat
    monkeypatch.setattr(runner, "keep_feedback", lambda *row: (_ for _ in ()).throw(RuntimeError("database")))
    runner.handle([tap("fb|reading|2027-01-04|useful|")], line)
    assert "沒有存到" in line.told[0][1]["text"]


def test_the_help_text_promises_what_the_plan_keeps():
    assert "每週最多三則" in replies.HELP and "今日精讀" in replies.HELP
    assert max(len(days) for days in invite.PLANS) == 3
