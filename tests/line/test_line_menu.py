import json
import struct

import httpx
import pytest

from maya_sawa.services.line import menu, replies, runner
from maya_sawa.services.line.client import LineClient, LineRefused


class State(dict):
    set = dict.__setitem__


def test_the_buttons_cover_the_whole_picture_without_overlap():
    boxes = [area["bounds"] for area in menu.MENU["areas"]]
    assert len(boxes) == 6 and sum(b["width"] * b["height"] for b in boxes) == menu.WIDTH * menu.HEIGHT
    for row in (boxes[:3], boxes[3:]):
        assert [b["x"] for b in row] == [0, row[0]["width"], row[0]["width"] + row[1]["width"]]


def test_the_picture_fits_lines_limits_and_the_menu_size():
    picture = menu.PICTURE.read_bytes()
    assert struct.unpack(">II", picture[16:24]) == (menu.WIDTH, menu.HEIGHT) and len(picture) < 1_000_000


def test_labels_match_the_picture_and_the_message_button_has_an_answer():
    drawn = menu.PICTURE.with_name("menu.html").read_text(encoding="utf-8")
    found = [drawn.index(f"<b>{action['label']}</b>") for action in menu.ACTIONS]
    assert found == sorted(found)
    assert menu.ACTIONS[0]["text"] in replies.MACRO_WORDS


def test_a_menu_goes_up_once_and_a_changed_one_replaces_it(monkeypatch):
    state, calls = State(), []

    class Client:
        def add_menu(self, shape, picture):
            calls.append("add")
            return f"menu-{len(calls)}"
        def remove_menu(self, menu_id): calls.append(menu_id)
    for _ in range(2):
        runner.show_menu(state, Client())
    assert calls == ["add"]
    monkeypatch.setattr(menu, "version", lambda: "changed")
    runner.show_menu(state, Client())
    assert calls == ["add", "add", "menu-1"] and json.loads(state[runner.MENU_KEY])["id"] == "menu-2"


def test_a_refused_menu_is_not_remembered():
    class Client:
        def add_menu(self, *_): raise LineRefused("LINE answered 400")
    state = State()
    with pytest.raises(LineRefused):
        runner.show_menu(state, Client())
    assert runner.MENU_KEY not in state


def test_the_picture_goes_to_lines_file_address_before_the_menu_is_shown():
    seen = []

    def answer(request):
        seen.append((request.method, str(request.url), request.headers["content-type"] if request.content else ""))
        return httpx.Response(200, json={"richMenuId": "m1"})
    client = LineClient("TOKEN-1", httpx.Client(transport=httpx.MockTransport(answer)))
    assert client.add_menu(menu.MENU, b"png") == "m1"
    assert seen == [("POST", "https://api.line.me/v2/bot/richmenu", "application/json"),
                    ("POST", "https://api-data.line.me/v2/bot/richmenu/m1/content", "image/png"),
                    ("POST", "https://api.line.me/v2/bot/user/all/richmenu/m1", "")]


def test_a_menu_without_its_picture_is_removed_again():
    seen = []

    def answer(request):
        seen.append((request.method, request.url.path))
        return httpx.Response(400 if request.url.path.endswith("content") else 200, json={"richMenuId": "m1"})
    with pytest.raises(LineRefused):
        LineClient("TOKEN-1", httpx.Client(transport=httpx.MockTransport(answer))).add_menu(menu.MENU, b"png")
    assert seen[-1] == ("DELETE", "/v2/bot/richmenu/m1")


def test_tapping_find_a_stock_only_opens_the_keyboard():
    event = {"type": "postback", "replyToken": "t", "source": {"type": "user"}, "postback": {"data": "ask-stock"}}
    assert runner.handle([event], client=object()) == 0
