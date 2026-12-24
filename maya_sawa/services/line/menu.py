"""The menu under the LINE chat box: one picture (menu.png, drawn from menu.html) with six buttons. Free of charge."""
import hashlib
import json
from pathlib import Path

from .replies import SHARE_URL

SITE = "https://tymultiverse.cc"
PICTURE = Path(__file__).with_name("menu.png")
WIDTH, HEIGHT = 2500, 1686
COLUMNS, ROW = ((0, 833), (833, 834), (1667, 833)), HEIGHT // 2


def _open(label: str, address: str) -> dict:
    return {"type": "uri", "label": label, "uri": address}


# Reading order, the same as in menu.html.
ACTIONS = (
    {"type": "message", "label": "總經重點", "text": "總經"},
    # Opens the keyboard. The tap itself also reaches the webhook as a postback, which is not answered.
    {"type": "postback", "label": "查個股", "data": "ask-stock", "inputOption": "openKeyboard"},
    _open("今日精讀", f"{SITE}/tools/reading/"),
    _open("台股多空", f"{SITE}/tools/trend/"),
    _open("同業比較", f"{SITE}/tools/peers/"),
    _open("分享給好友", SHARE_URL),
)
MENU = {
    "size": {"width": WIDTH, "height": HEIGHT}, "selected": True, "name": "birch", "chatBarText": "選單",
    "areas": [{"bounds": {"x": COLUMNS[i % 3][0], "y": ROW * (i // 3), "width": COLUMNS[i % 3][1], "height": ROW}, "action": action}
              for i, action in enumerate(ACTIONS)],
}


def version() -> str:
    return hashlib.sha256(json.dumps(MENU, sort_keys=True).encode() + PICTURE.read_bytes()).hexdigest()[:16]
