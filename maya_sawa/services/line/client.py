"""The few LINE Messaging API calls this service needs. The token never appears in an error or a log."""
import base64
import hashlib
import hmac

import httpx

API = "https://api.line.me/v2/bot"
FILES = "https://api-data.line.me/v2/bot"
MAX_TEXT = 5000


class LineRefused(Exception):
    """LINE answered that it did not take the request: nothing was sent."""


class LineUnknown(Exception):
    """No clear answer: the request may have been taken. Repeat only with the same retry key."""


def signed(secret: str, body: bytes, signature: str | None) -> bool:
    """LINE signs the raw body with the channel secret; anything else did not come from LINE."""
    if not secret or not signature:
        return False
    expected = base64.b64encode(hmac.new(secret.encode(), body, hashlib.sha256).digest()).decode()
    return hmac.compare_digest(expected.encode(), signature.encode())


def _button(choice) -> dict:
    """A plain word is sent back as a message; a (label, address) pair opens that address; a LINE action is used as it is."""
    if isinstance(choice, dict):
        return {"type": "action", "action": choice}
    if isinstance(choice, tuple):
        return {"type": "action", "action": {"type": "uri", "label": choice[0][:20], "uri": choice[1]}}
    return {"type": "action", "action": {"type": "message", "label": choice[:20], "text": choice}}


def with_choices(message: dict, choices) -> dict:
    return {**message, "quickReply": {"items": [_button(c) for c in choices]}} if choices else message


def text_message(text: str, choices=()) -> dict:
    return with_choices({"type": "text", "text": text[:MAX_TEXT]}, choices)


class LineClient:
    def __init__(self, token: str, http: httpx.Client | None = None):
        self.http = http or httpx.Client(timeout=15)
        self.headers = {"Authorization": f"Bearer {token}"}

    def _call(self, method: str, path: str, base: str = API, **options) -> httpx.Response:
        headers = {**self.headers, **options.pop("headers", {})}
        try:
            answer = self.http.request(method, base + path, headers=headers, **options)
        except httpx.HTTPError as exc:
            raise LineUnknown(type(exc).__name__) from None
        if answer.status_code >= 500:
            raise LineUnknown(f"LINE answered {answer.status_code}")
        if answer.status_code >= 400 and answer.status_code != 409:
            try:
                reason = str(answer.json().get("message", ""))[:200]
            except ValueError:
                reason = ""
            raise LineRefused(f"LINE answered {answer.status_code} {reason}".strip())
        return answer

    def reply(self, reply_token: str, message: dict) -> None:
        """Free of charge: replies do not count towards the monthly messages."""
        self._call("POST", "/message/reply", json={"replyToken": reply_token, "messages": [message]})

    def broadcast(self, messages: list[dict], retry_key: str) -> None:
        """To every friend; costs one message per friend, however many of the up to five objects it has (LINE counts requests).
        The same retry key is accepted once (409 = it already went out)."""
        self._call("POST", "/message/broadcast", json={"messages": messages}, headers={"X-Line-Retry-Key": retry_key})

    def problem(self, messages: list[dict]) -> str | None:
        """What LINE would refuse about these messages; None when they are fine. Nothing is sent and nothing is counted."""
        try:
            self._call("POST", "/message/validate/broadcast", json={"messages": messages})
        except LineRefused as exc:
            return str(exc)
        return None

    def remaining(self) -> int | None:
        """Messages left this month; None without a limit."""
        quota = self._call("GET", "/message/quota").json()
        if quota.get("type") != "limited":
            return None
        return max(0, int(quota["value"]) - int(self._call("GET", "/message/quota/consumption").json()["totalUsage"]))

    def friends(self, day: str) -> int | None:
        """Friends a broadcast reaches, as of `day` (YYYYMMDD); None while LINE has no figure yet."""
        found = self._call("GET", "/insight/followers", params={"date": day}).json()
        if found.get("status") != "ready":
            return None
        return max(0, int(found.get("followers") or 0) - int(found.get("blocks") or 0))

    def info(self) -> dict:
        return self._call("GET", "/info").json()

    def webhook(self) -> dict:
        return self._call("GET", "/channel/webhook/endpoint").json()

    def set_webhook(self, url: str) -> None:
        self._call("PUT", "/channel/webhook/endpoint", json={"endpoint": url})

    def add_menu(self, menu: dict, picture: bytes) -> str:
        """Create a menu with its picture and show it to every friend; returns its id."""
        menu_id = self._call("POST", "/richmenu", json=menu).json()["richMenuId"]
        try:
            self._call("POST", f"/richmenu/{menu_id}/content", base=FILES, content=picture, headers={"Content-Type": "image/png"})
            self._call("POST", f"/user/all/richmenu/{menu_id}")
        except (LineRefused, LineUnknown):
            self.remove_menu(menu_id)   # it is tried again every ten minutes; half-made menus must not pile up
            raise
        return menu_id

    def remove_menu(self, menu_id: str) -> None:
        self._call("DELETE", f"/richmenu/{menu_id}")
