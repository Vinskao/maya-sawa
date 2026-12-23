"""FinMind republishes the exchanges' chip tables; used only when TWSE/TPEx cannot be read (docs/DATA_SOURCES.md)."""
from __future__ import annotations

import logging
import os
from datetime import date

import httpx

logger = logging.getLogger(__name__)
URL = "https://api.finmindtrade.com/api/v4/data"
PAGE_URL = URL   # recorded as the row's source
DATASETS = {"institutional": "TaiwanStockInstitutionalInvestorsBuySell", "margin-balance": "TaiwanStockMarginPurchaseShortSale",
            "borrow-short": "TaiwanDailyShortSaleBalances"}
TWSE_MARGIN = {"margin_buy_lots": "MarginPurchaseBuy", "margin_sell_lots": "MarginPurchaseSell",
               "margin_repayment_lots": "MarginPurchaseCashRepayment", "margin_balance_lots": "MarginPurchaseTodayBalance",
               "short_cover_lots": "ShortSaleBuy", "short_sell_lots": "ShortSaleSell", "short_repayment_lots": "ShortSaleCashRepayment",
               "short_balance_lots": "ShortSaleTodayBalance", "margin_next_session_quota_lots": "MarginPurchaseLimit"}
TPEX_MARGIN = {**{k: v for k, v in TWSE_MARGIN.items() if k != "margin_next_session_quota_lots"},
               "margin_previous_balance_lots": "MarginPurchaseYesterdayBalance", "margin_quota_lots": "MarginPurchaseLimit",
               "short_previous_balance_lots": "ShortSaleYesterdayBalance", "short_quota_lots": "ShortSaleLimit"}
TWSE_BORROW = {"short_balance_shares": "MarginShortSalesCurrentDayBalance", "borrow_short_sell_shares": "SBLShortSalesShortSales",
               "borrow_short_return_shares": "SBLShortSalesReturns", "borrow_short_adjustment_shares": "SBLShortSalesAdjustments",
               "borrow_short_balance_shares": "SBLShortSalesCurrentDayBalance"}
TPEX_BORROW = {**TWSE_BORROW, "short_previous_balance_shares": "MarginShortSalesPreviousDayBalance",
               "short_sell_shares": "MarginShortSalesShortSales", "short_buy_shares": "MarginShortSalesShortCovering",
               "short_spot_repayment_shares": "MarginShortSalesStockRedemption",
               "borrow_short_previous_balance_shares": "SBLShortSalesPreviousDayBalance",
               "borrow_short_next_day_limit_shares": "SBLShortSalesQuota"}
FIELDS = {"twse:margin-balance": TWSE_MARGIN, "tpex:margin-balance": TPEX_MARGIN,
          "twse:borrow-short": TWSE_BORROW, "tpex:borrow-short": TPEX_BORROW}


def _get(url: str, params: dict) -> dict:
    token = os.getenv("FINMIND_TOKEN", "").strip()
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = httpx.get(url, params=params, headers=headers, timeout=20)
    response.raise_for_status()
    return response.json()


def _rows(get, dataset: str, day: date, code: str | None = None) -> list[dict]:
    params = {"dataset": dataset, "start_date": day.isoformat(), "end_date": day.isoformat()}
    if code:
        params["data_id"] = code
    return [row for row in get(URL, params).get("data") or [] if row.get("date") == day.isoformat()]


def _nets(rows: list[dict]) -> dict[str, int]:
    return {row["name"]: int(row["buy"]) - int(row["sell"]) for row in rows}


def chip_values(source_key: str, rows: list[dict]) -> dict:
    """One stock and day, under the same field names as the exchange parsers."""
    if not rows:
        return {}
    if source_key.endswith(":institutional"):
        net = _nets(rows)
        foreign, dealers_abroad = net.get("Foreign_Investor", 0), net.get("Foreign_Dealer_Self", 0)
        trust, dealer = net.get("Investment_Trust", 0), net.get("Dealer_self", 0) + net.get("Dealer_Hedging", 0)
        # TWSE's foreign column leaves foreign dealers out; TPEx's includes them.
        return {"foreign_net_shares": foreign + (dealers_abroad if source_key.startswith("tpex") else 0),
                "investment_trust_net_shares": trust, "dealer_net_shares": dealer,
                "all_institutions_net_shares": foreign + dealers_abroad + trust + dealer}
    return {name: rows[0][field] for name, field in FIELDS.get(source_key, {}).items() if field in rows[0]}


def chip_rows(source_key: str, day: date, codes, get=_get) -> list[dict]:
    """Rows for the codes FinMind has that day; the first refused request ends the round (quota)."""
    dataset = DATASETS.get(source_key.split(":")[1])
    found = []
    for code in codes if dataset else []:
        try:
            values = chip_values(source_key, _rows(get, dataset, day, code))
        except Exception as exc:
            logger.warning("FinMind %s unavailable: %s", dataset, type(exc).__name__)
            break
        if values:
            found.append({"code": code, "name": code, "values": values})
    return found


def institutional_total(day: date, get=_get) -> dict | None:
    """Market-wide net amounts in TWD, shaped like parse_bfi82u."""
    net = _nets(_rows(get, "TaiwanStockTotalInstitutionalInvestors", day))
    if "Foreign_Investor" not in net or "Investment_Trust" not in net:
        return None
    foreign = net["Foreign_Investor"] + net.get("Foreign_Dealer_Self", 0)
    dealer = net.get("Dealer_self", 0) + net.get("Dealer_Hedging", 0)
    return {"date": day.isoformat(), "foreign": foreign, "trust": net["Investment_Trust"], "dealer": dealer,
            "total": foreign + net["Investment_Trust"] + dealer}


def margin_balance_yi(day: date, get=_get) -> float | None:
    """The market's margin loan balance in NT$ 100 million (same figure as MI_MARGN's 融資金額 今日餘額)."""
    for row in _rows(get, "TaiwanStockTotalMarginPurchaseShortSale", day):
        if row.get("name") == "MarginPurchaseMoney" and row.get("TodayBalance"):
            return round(row["TodayBalance"] / 1e8, 4)
    return None
