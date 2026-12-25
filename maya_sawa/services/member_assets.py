"""Members' own assets: read what they typed or pasted, show what would change, and value it (docs/MEMBER_ASSETS.md).

Nothing here talks to a broker, and nothing is saved before the member has seen the changes and confirmed them.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import io
import json
import logging
import math
import re
from datetime import datetime
from functools import lru_cache
from zoneinfo import ZoneInfo
from .schedule_log import beat

logger = logging.getLogger(__name__)

CURRENCY = {"TW": "TWD", "US": "USD", "JP": "JPY", "KR": "KRW", "HK": "HKD"}
CURRENCIES = ("TWD", "USD", "JPY", "KRW", "HKD", "EUR", "CNY")
MAX_ROWS = 200
CODES = {"TW": r"\d{4,6}[A-Z]?", "US": r"[A-Z]{1,5}([.-][A-Z])?", "JP": r"\d{3}[0-9A-Z]", "KR": r"\d{6}", "HK": r"\d{4,5}"}
MARKETS = {"TW": "TW", "台股": "TW", "台灣": "TW", "臺股": "TW", "上市": "TW", "上櫃": "TW", "TWSE": "TW", "TPEX": "TW",
           "US": "US", "美股": "US", "美國": "US", "NYSE": "US", "NASDAQ": "US", "ARCA": "US",
           "JP": "JP", "日股": "JP", "日本": "JP", "KR": "KR", "韓股": "KR", "韓國": "KR", "HK": "HK", "港股": "HK", "香港": "HK",
           "CASH": "CASH", "現金": "CASH", "OTHER": "OTHER", "其他": "OTHER", "其它": "OTHER"}
MONEY = {"台幣": "TWD", "新台幣": "TWD", "NTD": "TWD", "NT$": "TWD", "美元": "USD", "美金": "USD", "日圓": "JPY", "日幣": "JPY", "韓元": "KRW", "港幣": "HKD", "歐元": "EUR", "人民幣": "CNY", "RMB": "CNY"}
# Column titles of our own format and of common broker exports.
HEADS = {"account": ("帳戶", "帳戶名稱", "account"), "market": ("市場", "market", "交易所", "exchange"),
         "code": ("代號", "股票代號", "證券代號", "商品代號", "代碼", "code", "symbol", "ticker"),
         "name": ("名稱", "股票名稱", "證券名稱", "商品名稱", "name", "description"),
         "quantity": ("數量", "股數", "庫存", "庫存股數", "庫存數量", "現股", "quantity", "qty", "shares", "position"),
         "lots": ("張數", "庫存張數", "lots"),
         "cost": ("平均成本", "成本均價", "均價", "買進均價", "平均買價", "成本價", "cost", "averagecost", "avgcost", "avgprice", "averageprice"),
         "currency": ("幣別", "幣種", "currency"), "price": ("單價", "price")}
FIELD_OF = {title: field for field, titles in HEADS.items() for title in titles}
ORDER = ("account", "market", "code", "name", "quantity", "cost", "currency", "price")


def _title(value: str) -> str:
    return re.sub(r"[\s_\-.:*]", "", re.sub(r"[（(].*$", "", value.strip().lower()))


def _number(value) -> float | None:
    """None when empty; ValueError when it is not a plain number."""
    if value is None or isinstance(value, bool):
        return None
    text = re.sub(r"[,\s$＄]|NT", "", str(value))
    if text in ("", "-", "--", "None", "null"):
        return None
    number = float(text)
    if not math.isfinite(number) or abs(number) > 1e13:
        raise ValueError(text)
    return number


def read_text(text: str) -> tuple[list[dict], list[dict]]:
    """Pasted CSV, a spreadsheet selection (tabs) or a Markdown table -> (raw rows with their line, errors)."""
    lines = [(at, line) for at, line in enumerate(text.replace("\ufeff", "").splitlines(), 1)
             if line.strip() and not line.strip().startswith("```") and not re.fullmatch(r"[\s|:\-]+", line)]
    if not lines:
        return [], [{"line": 0, "problem": "empty"}]
    tables = [(at, line) for at, line in lines if line.strip().startswith("|")]
    if tables:
        cells = [(at, [cell.strip() for cell in line.strip().strip("|").split("|")]) for at, line in tables]
    else:
        # Words of an AI around the table are not rows: once a header is found, everything before it is dropped.
        cut = "\t" if sum("\t" in line for _, line in lines) * 2 >= len(lines) else ","
        cells = [(at, [cell.strip() for cell in next(csv.reader(io.StringIO(line), delimiter=cut))]) for at, line in lines]
    header = next((i for i, (_, row) in enumerate(cells) if sum(_title(cell) in FIELD_OF for cell in row) >= 2), None)
    fields = [FIELD_OF.get(_title(cell)) for cell in cells[header][1]] if header is not None else list(ORDER)
    rows, errors = [], []   # what is wrong with a row is said by clean_row
    for at, row in cells[header + 1 if header is not None else 0:]:
        if len(row) < 2:
            continue
        raw = {field: value for field, value in zip(fields, row) if field}
        if raw.get("lots") and not raw.get("quantity"):
            try:
                raw["quantity"] = (_number(raw["lots"]) or 0) * 1000
            except ValueError:
                raw["quantity"] = raw["lots"]
        rows.append({**raw, "line": at})
    return rows, errors if rows else [{"line": 0, "problem": "empty"}]


def clean_row(raw: dict) -> tuple[dict | None, str | None]:
    """(normalised row, None) or (None, the field that is wrong)."""
    text = {field: re.sub(r"\s+", " ", str(raw.get(field) or "")).strip() for field in ("account", "market", "code", "name", "currency")}
    account, name = text["account"][:40] or "我的帳戶", text["name"][:80]
    code = text["code"].upper()
    given = text["market"].upper()
    market = MARKETS.get(given)
    if given and not market:
        return None, "market"
    money = MONEY.get(text["currency"], text["currency"].upper())
    if money and money not in CURRENCIES:
        return None, "currency"
    if not market:
        code = re.sub(r"\.(TWO?|T|KS|KQ|HK)$", "", code) if re.match(r"\d", code) else code
        market = "TW" if re.fullmatch(CODES["TW"], code) and money in ("", "TWD") else "US" if re.fullmatch(CODES["US"], code) and money in ("", "USD") and code not in CURRENCIES else None
        if not market:
            return None, "market"
    numbers = {}
    for field in ("quantity", "cost", "price"):
        try:
            numbers[field] = _number(raw.get(field))
        except ValueError:
            return None, field
    quantity, cost, price = numbers["quantity"], numbers["cost"], numbers["price"]
    if quantity is None or quantity == 0 or (quantity < 0 and market != "CASH"):   # a loan is cash below zero
        return None, "quantity"
    if cost is not None and cost < 0:
        return None, "cost"
    if market == "CASH":
        code = MONEY.get(text["code"], code) or money
        if code not in CURRENCIES or (money and money != code):
            return None, "currency"
        return {"account": account, "market": market, "code": code, "name": name, "quantity": quantity, "cost": None, "currency": code, "price": None}, None
    if market == "OTHER":
        code = (text["code"] or name)[:40]
        if not code:
            return None, "code"
        if price is None or price < 0:
            return None, "price"
        return {"account": account, "market": market, "code": code, "name": name or code, "quantity": quantity, "cost": cost, "currency": money or "TWD", "price": price}, None
    code = re.sub(r"\.(TWO?|T|KS|KQ|HK)$", "", code) if market != "US" else code.replace("-", ".")
    if market == "HK":
        code = code.zfill(4)
    if not re.fullmatch(CODES[market], code):
        return None, "code"
    if money and money != CURRENCY[market]:
        return None, "currency"
    return {"account": account, "market": market, "code": code, "name": name, "quantity": quantity, "cost": cost, "currency": CURRENCY[market], "price": None}, None


def _key(row: dict) -> tuple:
    return row["account"], row["market"], row["code"]


def clean_rows(raw: list[dict]) -> tuple[list[dict], list[dict]]:
    rows, errors, seen = [], [], set()
    for at, item in enumerate(raw, 1):
        line = item.get("line") or at
        row, problem = clean_row(item)
        if row and _key(row) in seen:
            problem = "duplicate"
        if problem:
            errors.append({"line": line, "problem": problem, "code": str(item.get("code") or item.get("name") or "")[:40]})
            continue
        seen.add(_key(row))
        rows.append(row)
    if len(rows) > MAX_ROWS:
        errors.append({"line": 0, "problem": "many"})
    return rows, errors


def version_of(holdings: list[dict]) -> str:
    return hashlib.sha256(json.dumps(sorted(holdings, key=lambda row: row["id"]), sort_keys=True).encode()).hexdigest()[:16]


def compare(current: list[dict], rows: list[dict], mode: str) -> dict:
    """`merge` leaves everything not listed alone; `replace` treats it as gone, but only in the accounts that are listed."""
    held = {_key(row): row for row in current}
    changes = {"added": [], "changed": [], "removed": [], "same": 0}
    for row in rows:
        before = held.get(_key(row))
        if not before:
            changes["added"].append(row)
            continue
        after = {**row, "id": before["id"], "name": row["name"] or before["name"], "cost": before["cost"] if row["cost"] is None else row["cost"]}
        if after == before:
            changes["same"] += 1
        else:
            changes["changed"].append({"before": before, "after": after})
    if mode == "replace":
        listed, accounts = {_key(row) for row in rows}, {row["account"] for row in rows}
        changes["removed"] = [row for row in current if row["account"] in accounts and _key(row) not in listed]
    return changes


def value(holdings: list[dict], prices: dict[tuple[str, str], dict]) -> dict:
    """Market value in TWD. A holding without a price is listed as missing and never estimated."""
    def quote(key):
        stored = prices.get(key) or {}
        latest, bars = stored.get("quote") or {}, stored.get("bars") or []
        if latest.get("close"):
            return latest["close"], str(latest.get("timestamp") or "")[:10], latest.get("changePercent")
        return (bars[-1]["close"], bars[-1]["date"], None) if bars else (None, None, None)

    rows, total, cost_total, gain, missing, fx = [], 0.0, 0.0, 0.0, 0, {}
    for row in holdings:
        rate, rate_day, _ = (1.0, None, None) if row["currency"] == "TWD" else quote(("FX", row["currency"]))
        if rate_day:
            fx[row["currency"]] = {"rate": rate, "date": rate_day}
        price, day, change = (1.0, None, None) if row["market"] == "CASH" else (row["price"], None, None) if row["market"] == "OTHER" else quote((row["market"], row["code"]))
        worth = None if price is None or rate is None else price * row["quantity"] * rate
        paid = None if worth is None or not row["cost"] else row["cost"] * row["quantity"] * rate
        rows.append({**row, "price": None if row["market"] == "CASH" else price, "priceDate": day, "changePercent": change, "valueTwd": worth,
                     "gainTwd": None if paid is None else worth - paid, "gainPercent": None if paid is None else round((worth / paid - 1) * 100, 2)})
        if worth is None:
            missing += 1
            continue
        total += worth
        if paid is not None:
            cost_total, gain = cost_total + paid, gain + worth - paid
    return {"holdings": rows, "totals": {"valueTwd": total, "gainTwd": gain if cost_total else None,
            "gainPercent": round(gain / cost_total * 100, 2) if cost_total else None, "missing": missing}, "fx": fx}


def price_keys(holdings: list[dict]) -> list[tuple[str, str]]:
    return sorted({(row["market"], row["code"]) for row in holdings if row["market"] in CURRENCY}
                  | {("FX", row["currency"]) for row in holdings if row["currency"] != "TWD"})


@lru_cache(maxsize=1)
def get_member_assets_db():
    from ..databases.market_dashboard_db import market_dashboard_db
    from ..databases.member_assets_db import MemberAssetsDatabase
    return MemberAssetsDatabase(market_dashboard_db.engine)


def save_days(db, read_prices, today: str) -> int:
    """Today's total of every member. A total with a missing price would look like a loss, so that day is left out."""
    saved = 0
    for subject in db.subjects():
        holdings = db.holdings(subject)
        result = value(holdings, read_prices(price_keys(holdings)))["totals"]
        if holdings and not result["missing"]:
            db.save_day(subject, today, round(result["valueTwd"], 2))
            saved += 1
    return saved


async def member_assets_loop():
    from .price_fallback import get_price_fallback
    await asyncio.sleep(300)
    while True:
        try:
            today = datetime.now(ZoneInfo("Asia/Taipei")).date().isoformat()
            await asyncio.to_thread(save_days, get_member_assets_db(), get_price_fallback().read, today)
            await beat("member-assets")
        except Exception as exc:
            await beat("member-assets", False)
            logger.warning("Member asset totals not stored: %s", type(exc).__name__)   # never the values
        await asyncio.sleep(1800)
