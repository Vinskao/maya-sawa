"""What goes into the weekly LINE digest. Rules, no model: the text is the site's own published text, shortened by whole sentences.

A broadcast costs one message per friend, so only news is worth it: a stock whose conclusion changed comes first, then stocks
with new evidence, then one industry comparison not sent before. A week without any of these is skipped."""
import json
import re
from datetime import datetime, timedelta

from ..social.post_text import READER

WEEK = timedelta(days=7)
MAX_STOCKS = 3
VERDICT = re.compile(r"【結論】\s*([^\s（(，,。；;｜|]+)")
NOTHING_NEW = re.compile(r"沒有新(?:的)?(?:證據|消息|資料|進展)|無新(?:的)?(?:證據|消息|資料|進展)")


def verdict(content: str) -> str:
    found = VERDICT.search(content.strip().split("\n", 1)[0])
    return found.group(1) if found else ""


def reader(content: str) -> str:
    found = READER.search(content)
    return found.group(1).strip() if found else ""


def brief(text: str, limit: int = 120) -> str:
    """Whole sentences up to `limit`; always the first one, however long."""
    kept = ""
    for sentence in re.findall(r"[^。！？\n]+[。！？]?", text):
        if kept and len(kept) + len(sentence) > limit:
            break
        kept += sentence.strip()
    return kept


def _at(value) -> datetime:
    return value if isinstance(value, datetime) else datetime.fromisoformat(value)


def pick_stocks(stocks: list[dict], now: datetime) -> list[dict]:
    """`stocks`: {code, name, content, updatedAt, history: [{content, updatedAt}]}. At most three, changed conclusions first."""
    picked = []
    for stock in stocks:
        text = reader(stock["content"])
        if not text or now - _at(stock["updatedAt"]) > WEEK:
            continue
        older = [row for row in stock.get("history", []) if now - _at(row["updatedAt"]) > WEEK]
        before = verdict(max(older, key=lambda row: _at(row["updatedAt"]))["content"]) if older else ""
        current = verdict(stock["content"])
        changed = bool(before and current and before != current)
        # The opening lines say so when a revision only refreshed prices.
        if not changed and NOTHING_NEW.search("\n".join(stock["content"].strip().split("\n")[:2]) + text):
            continue
        picked.append({"code": stock["code"], "name": stock.get("name") or "", "before": before if changed else "", "verdict": current,
                       "text": brief(text), "updatedAt": _at(stock["updatedAt"])})
    picked.sort(key=lambda row: (bool(row["before"]), row["updatedAt"]), reverse=True)
    return picked[:MAX_STOCKS]


def pick_comparison(comparisons: list[dict], sent: set[str], now: datetime) -> dict | None:
    """The newest industry comparison of this week that no digest has carried: {id, name, text}."""
    for row in sorted(comparisons, key=lambda row: _at(row["updatedAt"]), reverse=True):
        if row["id"] in sent or now - _at(row["updatedAt"]) > WEEK:
            continue
        try:
            text = json.loads(row["content"])["summary"]["zh"].strip()
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
        if text:
            return {"id": row["id"], "name": row["name"], "text": text}
    return None


def build(stocks: list[dict], comparison: dict | None, macro: dict | None, now: datetime) -> str | None:
    """The digest, or None when the week has nothing worth a message."""
    if not stocks and not comparison:
        return None
    parts = [f"【Birch 每週精選】{(now - timedelta(days=6)):%m/%d}–{now:%m/%d}"]
    changed, fresh = [s for s in stocks if s["before"]], [s for s in stocks if not s["before"]]
    title = lambda s: f"{s['code']} {s['name']}".strip()
    if changed:
        parts.append("▍結論改變\n" + "\n\n".join(f"{title(s)}：{s['before']} → {s['verdict']}\n{s['text']}" for s in changed))
    if fresh:
        parts.append("▍這週更新\n" + "\n\n".join(f"{title(s)}（{s['verdict']}）\n{s['text']}" for s in fresh))
    if comparison:
        parts.append(f"▍同業比較：{comparison['name']}\n{comparison['text']}\n看比較表：https://tymultiverse.cc/tools/peers/{comparison['id'].lower()}?utm_source=line&utm_campaign={comparison['id'].lower()}")
    if macro and now - _at(macro["updatedAt"]) <= WEEK and reader(macro["content"]):
        parts.append("▍總經\n" + brief(reader(macro["content"])))
    parts.append("完整分析：https://tymultiverse.cc/stocks/\n傳股票代號給我（例：2330），馬上回你最新分析。\n以上是研究整理，不是投資建議。")
    return "\n\n".join(parts)
