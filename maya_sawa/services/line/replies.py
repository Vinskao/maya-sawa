"""Automatic replies: a stock code or name gets the site's current analysis. Rules only, so a reply costs nothing."""
import re
import unicodedata
from datetime import datetime
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

from ..social.post_text import READER, build_post

TAIPEI = ZoneInfo("Asia/Taipei")
# LINE's own "Share with" screen: the reader picks friends or groups and LINE sends them this account's card. Phones only.
SHARE_URL = "https://line.me/R/nv/recommendOA/%40432zqufw"
CHOICES = ("今日精讀", "總經", "2330", "怎麼用", ("分享給好友", SHARE_URL))
HELP = ("你好，我是 Birch 的自動回覆。\n\n"
        "・傳股票代號或名稱（例：2330、台積電、AVGO）：回你最新的分析結論\n"
        "・傳「總經」：回你目前的總體經濟重點\n"
        "・傳「今日精讀」：回你最新一場分享會的邀請函\n"
        "・每週最多三則：週一、週三的分享會邀請函，週六再加一週精選\n\n"
        "全部內容在 https://tymultiverse.cc/")
WELCOME = "謝謝你加入！\n\n" + HELP
MACRO_WORDS = {"總經", "總體", "總體經濟", "大盤", "macro"}
INVITE_WORDS = {"今日精讀", "每日精讀", "市場精讀", "精讀", "分享會", "邀請函", "邀請", "今天"}
NO_INVITATION = "最新一場還沒準備好。每天的精讀都在這裡：https://tymultiverse.cc/tools/reading/"
HELP_WORDS = {"怎麼用", "help", "說明", "選單", "你好", "嗨", "hi", "hello"}


def normal(text: str) -> str:
    return unicodedata.normalize("NFKC", text).strip()


def find_code(text: str, names: dict[str, str]) -> str | None:
    """`names`: every code with a public analysis -> company name. An exact code or name wins; else one clear match inside the text."""
    asked = normal(text)
    upper = asked.upper()
    short = {code.split("-")[0].upper(): code for code in sorted(names, reverse=True)}
    by_name = {normal(name): code for code, name in names.items() if name}
    if upper in names:
        return upper
    if upper in short or asked in by_name:
        return short.get(upper) or by_name[asked]
    words = set(re.findall(r"[A-Z0-9]+(?:-[A-Z]{2})?", upper))
    found = {code for code in names if code.upper() in words or (len(code.split("-")[0]) >= 3 and code.split("-")[0].upper() in words)}
    found |= {code for name, code in by_name.items() if len(name) >= 2 and name in asked}
    return found.pop() if len(found) == 1 else None


def unknown_code(text: str) -> bool:
    """Looks like a stock code, so "not covered yet" is a better answer than the help text."""
    return bool(re.fullmatch(r"\d{4,6}[A-Z]?|[A-Z]{1,5}(-[A-Z]{2})?", normal(text).upper())) and normal(text).lower() not in HELP_WORDS


def analysis_reply(source: dict) -> str:
    day = datetime.fromisoformat(source["updatedAt"]).astimezone(TAIPEI)
    if source["productType"] == "stock" and not READER.search(source["content"]):
        # Without the plain-words section the next line is working notes: keep the conclusion only.
        source = {**source, "content": source["content"].strip().split("\n", 1)[0] + "\n\n【給讀者】這檔的白話說明還沒寫好，依據請看完整內容。"}
    text = build_post(source, "line").replace("更多請至我的網站：https://tymultiverse.cc/", "").rstrip()
    query = {"stock": source["code"]}   # no name: encoded Chinese filled three lines of the chat; the page looks it up
    link = "https://tymultiverse.cc/macro/" if source["productType"] == "macro" else f"https://tymultiverse.cc/stocks/?{urlencode(query)}"
    return f"{text}\n\n更新日期：{day:%Y-%m-%d}\n完整內容：{link}\n以上是研究整理，不是投資建議。"


def answer(text: str, names, read) -> tuple[str, tuple[str, str] | None]:
    """The reply, and what it was about as (kind, target) for the feedback buttons; None when there is nothing to judge.
    `names()` gives code -> company name, `read(kind, code)` the current public analysis or None."""
    asked = normal(text)
    if asked.lower() in HELP_WORDS:
        return HELP, None
    kind, code = ("macro", "US") if asked.lower() in MACRO_WORDS else ("stock", find_code(asked, names()))
    source = read(kind, code) if code else None
    if source:
        return analysis_reply(source), (kind, f"{code}.{source['revision']}")
    if unknown_code(asked) and kind == "stock":
        return f"目前還沒有「{asked[:12]}」的分析。\n已經有的個股在這裡：https://tymultiverse.cc/stocks/", None
    return HELP, None
