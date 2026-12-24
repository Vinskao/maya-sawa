import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from maya_sawa.services.line import runner
from maya_sawa.services.line.client import LineClient, LineRefused, LineUnknown

SATURDAY = datetime(2030, 6, 8, 3, 45, tzinfo=timezone.utc)   # 11:45: the digest no longer waits for the day's reading


class State(dict):
    def set(self, key, value): self[key] = value
    def delete(self, key): self.pop(key, None)


class Line:
    def __init__(self, friends=10, left=200, error=None):
        self._friends, self._left, self.error, self.sent = friends, left, error, []

    def friends(self, day): return self._friends
    def remaining(self): return self._left

    def broadcast(self, messages, key):
        self.sent.append((messages[0]["text"], key))
        if self.error:
            raise self.error


def load():
    return {"stocks": [], "macro": None, "comparisons": [{"id": "MEMORY", "name": "記憶體", "updatedAt": SATURDAY.isoformat(),
                                                           "content": json.dumps({"summary": {"zh": "兩家的差異"}})}]}


def run(state, line, now=SATURDAY, notes=None):
    return runner.run_day(state, line, load, lambda: None, now, lambda *note: (notes if notes is not None else []).append(note))


def test_once_on_saturday_and_never_again_that_week():
    state, line, notes = State(), Line(), []
    assert run(state, line, SATURDAY - timedelta(hours=2)) == run(state, line, SATURDAY - timedelta(days=1)) == "not due"
    assert run(state, line, notes=notes) == "sent" and run(state, line) == "not due"
    assert len(line.sent) == 1 and "兩家的差異" in line.sent[0][0] and notes[0][2] == "update"
    assert run(state, line, SATURDAY + timedelta(days=7)) == "nothing new"   # MEMORY was already sent


def test_an_unclear_answer_is_repeated_with_the_same_key():
    state, line = State(), Line(error=LineUnknown("ReadTimeout"))
    assert run(state, line) == "try again"
    line.error = None
    assert run(state, line, SATURDAY + timedelta(minutes=10)) == "sent"
    assert line.sent[0][1] == line.sent[1][1]


def test_nothing_is_sent_beyond_the_monthly_allowance():
    state, line, notes = State(), Line(friends=60, left=20), []
    assert run(state, line, notes=notes) == "over quota" and line.sent == [] and "60" in notes[0][1]
    assert run(State(), Line(friends=None, left=20)) == "sent"
    assert run(State(), Line(friends=9000, left=None)) == "sent"


def test_a_refusal_is_told_once():
    state, notes = State(), []
    assert run(state, Line(error=LineRefused("LINE answered 400")), notes=notes) == "refused"
    assert run(state, Line(), notes=notes) == "not due" and len(notes) == 1


def test_the_client_counts_what_is_left_and_never_shows_the_token():
    seen = []

    def line(request):
        seen.append(request)
        path = request.url.path
        if path.endswith("/quota"): return httpx.Response(200, json={"type": "limited", "value": 200})
        if path.endswith("/consumption"): return httpx.Response(200, json={"totalUsage": 150})
        if path.endswith("/followers"): return httpx.Response(200, json={"status": "ready", "followers": 30, "targetedReaches": 25, "blocks": 4})
        if path.endswith("/broadcast"): return httpx.Response(409, json={"message": "already accepted"})
        return httpx.Response(401, json={"message": "Authentication failed"})
    client = LineClient("TOKEN-1", httpx.Client(transport=httpx.MockTransport(line)))
    assert client.remaining() == 50 and client.friends("20300607") == 26
    client.broadcast([{"type": "text", "text": "x"}], "key-1")   # 409: it went out the first time
    assert seen[-1].headers["X-Line-Retry-Key"] == "key-1"
    with pytest.raises(LineRefused) as refused:
        client.info()
    assert "TOKEN-1" not in str(refused.value) and "Authentication failed" in str(refused.value)


def test_the_webhook_address_is_set_once_and_a_switched_off_one_is_told_once():
    state, notes, calls = State(), [], []

    class Client:
        active = False
        def set_webhook(self, url): calls.append(url)
        def webhook(self): return {"active": self.active}
    client = Client()
    for _ in range(2):
        runner.connect_webhook(state, client, lambda *note: notes.append(note))
    assert calls == ["https://tymultiverse.cc/maya-sawa/line/webhook"] and len(notes) == 1
    client.active = True
    runner.connect_webhook(state, client, lambda *note: notes.append(note))
    assert len(notes) == 1 and runner.WEBHOOK_ALERT not in state


def test_only_people_are_answered_and_one_failure_does_not_stop_the_rest(monkeypatch):
    monkeypatch.setattr(runner, "names", lambda: {})
    monkeypatch.setattr(runner, "read", lambda kind, code: None)
    told = []

    class Client:
        def reply(self, token, message):
            if token == "expired":
                raise LineRefused("LINE answered 400 Invalid reply token")
            told.append((token, message["text"][:4]))
    user = {"source": {"type": "user", "userId": "U1"}}
    text = lambda token, **more: {"type": "message", "replyToken": token, "message": {"type": "text", "text": "hi"}, **user, **more}
    events = [text("expired"), text("a"), {"type": "follow", "replyToken": "b", **user}, text("c", source={"type": "group"}),
              text("d", mode="standby"), {"type": "unfollow", **user}, {"type": "message", "replyToken": "e", "message": {"type": "sticker"}, **user}]
    assert runner.handle(events, Client()) == 2 and [token for token, _ in told] == ["a", "b"]
