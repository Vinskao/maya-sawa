"""Low-frequency, persisted US macro data from registered BLS/FRED APIs and the Fed calendar."""
from __future__ import annotations

import asyncio
import csv
from collections import OrderedDict
from copy import deepcopy
import hashlib
import json
import logging
import math
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import io
import zipfile
import xml.etree.ElementTree as ET
from datetime import date, datetime, timedelta, timezone
from html import unescape
from html.parser import HTMLParser
from zoneinfo import ZoneInfo

from ..databases.market_macro_db import MacroFetchRun, MacroSeries, market_macro_db
from .chinese_amounts import with_chinese_amounts
from .schedule_log import beat
from . import inflation_breadth

logger = logging.getLogger(__name__)
UTC = timezone.utc
EASTERN = ZoneInfo("America/New_York")
CENTRAL = ZoneInfo("America/Chicago")
MACRO_ENABLED = os.getenv("MACRO_ENABLED", "false").lower() == "true"
BLS_KEY = os.getenv("BLS_API_KEY", "").strip()
FRED_KEY = os.getenv("FRED_API_KEY", "").strip()
BLS_SERIES = {
    "CES0000000001": ("Nonfarm payrolls", "thousand persons", "monthly"),
    "LNS14000000": ("Unemployment rate", "percent", "monthly"),
    "CUSR0000SA0": ("CPI, all items, seasonally adjusted", "index 1982-84=100", "monthly"),
    "CUSR0000SA0L1E": ("Core CPI, seasonally adjusted", "index 1982-84=100", "monthly"),
    "CUUR0000SA0": ("CPI, all items, not seasonally adjusted", "index 1982-84=100", "monthly"),
    "CUUR0000SA0L1E": ("Core CPI, not seasonally adjusted", "index 1982-84=100", "monthly"),
    "WPUFD4": ("Producer Price Index, final demand", "index Nov 2009=100", "monthly"),
}
FRED_RELEASES = {
    "50": ("employment", "Nonfarm payrolls / Employment Situation"),
    "180": ("claims", "Unemployment Insurance Weekly Claims Report"),
    "10": ("cpi", "CPI / Consumer Price Index"),
    "46": ("ppi", "Producer Price Index"),
    "9": ("retail_sales", "Advance Monthly Sales for Retail and Food Services"),
}
FRED_SERIES = {
    "GDP": ("U.S. gross domestic product, annual rate", "billions of dollars", "quarterly"),
    "DFEDTARL": ("Federal funds target range, lower limit", "percent", "daily"),
    "DFEDTARU": ("Federal funds target range, upper limit", "percent", "daily"),
    "RSAFS": ("Advance retail sales and food services", "millions of dollars", "monthly"),
    "DGS10": ("10-year Treasury constant maturity yield", "percent", "daily"),
    "DCOILWTICO": ("WTI crude oil spot price", "USD/barrel", "daily"),
    "ICSA": ("Initial unemployment insurance claims, seasonally adjusted", "persons", "weekly"),
    "GBRSLRTTO01GPSAM": ("United Kingdom retail sales volume, month over month", "percent", "monthly"),
    "GBRSLRTTO01GYSAM": ("United Kingdom retail sales volume, year over year", "percent", "monthly"),
    # Money supply and central-bank balance sheets (plan section 22). Units are after FRED_SCALE.
    "M2SL": ("U.S. M2 money stock, seasonally adjusted", "USD billion", "monthly"),
    "WALCL": ("Federal Reserve total assets (H.4.1, Wednesday level)", "USD billion", "weekly"),
    # Long-bond holdings: the part of the balance sheet that shows actual bond buying (not bill reserve management).
    "WSHONBNL": ("Federal Reserve holdings of Treasury notes and bonds, nominal (Wednesday level)", "USD billion", "weekly"),
    "WSHOMCB": ("Federal Reserve holdings of mortgage-backed securities (Wednesday level)", "USD billion", "weekly"),
    "WTREGEN": ("U.S. Treasury General Account at the Fed (Wednesday level)", "USD billion", "weekly"),
    "RRPONTSYD": ("Fed overnight reverse repurchase agreements", "USD billion", "daily"),
    "ECBASSETSW": ("Eurosystem total assets", "EUR billion", "weekly"),
    "JPNASSETS": ("Bank of Japan total assets", "JPY trillion", "monthly"),
    # Market and policy rates beyond the Fed target and 10-year yield.
    "SOFR": ("Secured Overnight Financing Rate", "percent", "daily"),
    "DGS3MO": ("3-month Treasury constant maturity yield", "percent", "daily"),
    "DGS2": ("2-year Treasury constant maturity yield", "percent", "daily"),
    "T10Y2Y": ("10-year minus 2-year Treasury spread", "percent", "daily"),
    "T10Y3M": ("10-year minus 3-month Treasury spread", "percent", "daily"),
    "DFII10": ("10-year TIPS real yield", "percent", "daily"),
    "T10YIE": ("10-year breakeven inflation rate", "percent", "daily"),
    "ECBDFR": ("ECB deposit facility rate", "percent", "daily"),
    "IUDSOIA": ("Sterling Overnight Index Average (SONIA)", "percent", "daily"),
    "IRSTCI01JPM156N": ("Japan overnight call rate (OECD)", "percent", "monthly"),
    # Credit spreads, bank delinquency/charge-off rates and financial stress.
    "BAMLH0A0HYM2": ("ICE BofA U.S. high yield option-adjusted spread", "percent", "daily"),
    "BAMLC0A0CM": ("ICE BofA U.S. investment grade corporate option-adjusted spread", "percent", "daily"),
    "BAMLH0A3HYC": ("ICE BofA CCC and lower U.S. high yield option-adjusted spread", "percent", "daily"),
    "BAMLC0A4CBBB": ("ICE BofA BBB U.S. corporate option-adjusted spread", "percent", "daily"),
    "BAA10Y": ("Moody's Baa corporate yield minus 10-year Treasury", "percent", "daily"),
    "DRALACBS": ("U.S. bank delinquency rate, all loans", "percent", "quarterly"),
    "DRBLACBS": ("U.S. bank delinquency rate, business loans", "percent", "quarterly"),
    "DRSFRMACBS": ("U.S. bank delinquency rate, single-family residential mortgages", "percent", "quarterly"),
    "DRCCLACBS": ("U.S. bank delinquency rate, credit cards", "percent", "quarterly"),
    "CORCCACBS": ("U.S. bank net charge-off rate, credit cards", "percent", "quarterly"),
    "STLFSI4": ("St. Louis Fed Financial Stress Index (0 = normal)", "index points", "weekly"),
    "NFCI": ("Chicago Fed National Financial Conditions Index (0 = average)", "index points", "weekly"),
}
ASIA_FRED_SERIES = {
    'LRUNTTTTJPM156S': ('Japan unemployment rate, age 15+, seasonally adjusted', 'percent', 'monthly'),
    'LRUNTTTTKRM156S': ('Korea unemployment rate, age 15+, seasonally adjusted', 'percent', 'monthly'),
    'IRSTCI01KRM156N': ('Korea overnight call rate (OECD)', 'percent', 'monthly'),
    'DEXKOUS': ('South Korean won per U.S. dollar', 'KRW/USD', 'daily'),
    'JPNSLRTTO01GPSAM': ('Japan retail sales volume, month over month', 'percent', 'monthly'),
    'JPNSLRTTO01GYSAM': ('Japan retail sales volume, year over year', 'percent', 'monthly'),
    'KORSLRTTO01GPSAM': ('Korea retail sales volume, month over month', 'percent', 'monthly'),
    'KORSLRTTO01GYSAM': ('Korea retail sales volume, year over year', 'percent', 'monthly'),
    'XTEXVA01JPM667S': ('Japan merchandise exports, USD, seasonally adjusted', 'USD', 'monthly'),
    'XTIMVA01JPM667S': ('Japan merchandise imports, USD, seasonally adjusted', 'USD', 'monthly'),
    'XTEXVA01KRM667S': ('Korea merchandise exports, USD, seasonally adjusted', 'USD', 'monthly'),
    'XTIMVA01KRM667S': ('Korea merchandise imports, USD, seasonally adjusted', 'USD', 'monthly'),
}
FRED_SERIES.update(ASIA_FRED_SERIES)
ASIA_CPI_SERIES = {
    'JP_CPI': ('Japan consumer price index (BIS long series)', 'index 2010=100', 'monthly'),
    'KR_CPI': ('Korea consumer price index (BIS long series)', 'index 2010=100', 'monthly'),
}
# Source units converted to the units declared above: millions -> billions, 100 million yen -> trillion yen.
FRED_SCALE = {"WALCL": 1 / 1000, "WSHONBNL": 1 / 1000, "WSHOMCB": 1 / 1000, "WTREGEN": 1 / 1000, "ECBASSETSW": 1 / 1000, "JPNASSETS": 1 / 10000}
FRED_SOURCE_LABELS = {"GBRSLRTTO01GPSAM": "OECD (via FRED)", "GBRSLRTTO01GYSAM": "OECD (via FRED)",
    "IRSTCI01JPM156N": "OECD (via FRED)", "BAMLH0A0HYM2": "ICE BofA (via FRED)", "BAMLC0A0CM": "ICE BofA (via FRED)",
    "BAMLH0A3HYC": "ICE BofA (via FRED)", "BAMLC0A4CBBB": "ICE BofA (via FRED)"}
FRED_SOURCE_LABELS.update({code: 'Federal Reserve (via FRED)' if code == 'DEXKOUS' else 'OECD (via FRED)' for code in ASIA_FRED_SERIES})
# Series written to PostgreSQL before section 22; everything newer stays in process memory (postgres has 100m CPU).
FRED_PERSISTED = {"DFEDTARL", "DFEDTARU", "RSAFS", "DGS10", "DCOILWTICO", "ICSA"}
WORLD_MONEY_SERIES = {
    "EZ_M2_INDEX": ("Euro area M2, index of notional stocks, seasonally adjusted (ECB)", "index points", "monthly"),
    "JP_M2": ("Japan M2 money stock, average amounts outstanding (BoJ)", "JPY trillion", "monthly"),
    "TW_M1B": ("Taiwan M1B, daily average (CBC)", "NTD million", "monthly"),
    "TW_M2": ("Taiwan M2, daily average (CBC)", "NTD million", "monthly"),
}
DERIVED_SERIES = {
    "US_NET_LIQUIDITY": ("Fed net liquidity: total assets - TGA - overnight reverse repo", "USD billion", "weekly"),
    # Same formula on every business day: daily TGA (Daily Treasury Statement) and daily ON RRP, with the latest weekly
    # Fed total assets carried forward. The weekly series stays for the macro chain; charts read this one first.
    "US_NET_LIQUIDITY_DAILY": ("Fed net liquidity, daily: latest total assets - daily TGA - daily ON RRP", "USD billion", "daily"),
}
# FRED's WTREGEN is a Wednesday level; the Daily Treasury Statement publishes the TGA closing balance every business day.
TREASURY_DTS_SERIES = {
    "TGA_DAILY": ("U.S. Treasury General Account closing balance (Daily Treasury Statement)", "USD billion", "daily"),
}
CBC_SERIES = {
    "CBC_REDISCOUNT": ("Taiwan CBC rediscount rate", "percent", "daily"),
    "CBC_SECURED_LOAN": ("Taiwan CBC secured loan rate", "percent", "daily"),
    "CBC_SHORT_TERM_LOAN": ("Taiwan CBC short-term loan rate", "percent", "daily"),
}
# What borrowing to invest costs in Taiwan (macro page, top). 場外: the five major banks' new-loan rates by purpose
# (CBC EH45m01, monthly; consumer loans are the closest public proxy for unsecured / stock-pledge borrowing).
# 場內: brokers' margin rates have no official series, so the chart benchmarks them with the interbank overnight
# rate (CBC EG37D01, daily, published about a month late) and the CBC rediscount rate.
CBC_BORROWING_SERIES = {
    "TW_BANK_LOAN_RATE": ("Taiwan five major banks, new loans, weighted average rate", "percent", "monthly"),
    "TW_CONSUMER_LOAN_RATE": ("Taiwan five major banks, new consumer loans, weighted average rate", "percent", "monthly"),
    "TW_WORKING_CAPITAL_LOAN_RATE": ("Taiwan five major banks, new working-capital loans, weighted average rate", "percent", "monthly"),
    "TW_INTERBANK_OVERNIGHT": ("Taiwan interbank call loan rate, overnight, weighted average", "percent", "daily"),
}
TAIWAN_SERIES = {
    "CBC_USD_TWD": ("Taiwan interbank USD/TWD closing rate", "TWD/USD", "daily"),
    "TW_EXPORTS": ("Taiwan exports, customs value", "NTD thousand", "monthly"),
    "TW_IMPORTS": ("Taiwan imports, customs value", "NTD thousand", "monthly"),
}
TPEX_SERIES = {
    "TPEx_GOLD_TWD": ("Taiwan gold spot average transaction price", "TWD/tael", "daily"),
}
# Free daily market closes from the Yahoo chart API (no key; it rejects urllib's default agent).
# TPEx only publishes the latest gold quote, so the gold trend uses COMEX front-month futures; JPY and the ICE
# dollar index come from here instead of FRED so they do not consume the FRED daily budget.
YAHOO_SERIES = {
    "COMEX_GOLD_USD": ("COMEX gold futures (front month) daily close", "USD/troy oz", "daily"),
    "USD_JPY": ("Japanese yen per U.S. dollar, daily close", "JPY/USD", "daily"),
    "US_DOLLAR_INDEX": ("ICE U.S. Dollar Index (DXY), daily close", "index points", "daily"),
    "US_VIX": ("CBOE Volatility Index (VIX), daily close", "index points", "daily"),
    "EUR_USD": ("EUR/USD (U.S. dollars per euro), daily close", "USD/EUR", "daily"),
    # FRED's WTI (DCOILWTICO, EIA) trails by about a week (2026-11-03: last day 10-27); the oil node reads this one first.
    "WTI_CRUDE_USD": ("WTI crude oil futures (front month) daily close", "USD/barrel", "daily"),
    # FRED's DEXKOUS (H.10) is published weekly, so it trails by up to a week; the FX chart reads this one first.
    "USD_KRW": ("South Korean won per U.S. dollar, daily close", "KRW/USD", "daily"),
    # 2026-11-20: S&P 500 closes feed the U.S. line of the bias chart (US_SP500_BIAS_*).
    "US_SP500": ("S&P 500 index, daily close", "index points", "daily"),
    "US_SOX": ("Philadelphia Semiconductor Index, daily close", "index points", "daily"),
    # 2026-12-12: the trend-turn card judges the moving-average alignment of Nasdaq and the Nikkei too (docs/TREND_TURN.md).
    "US_NASDAQ": ("Nasdaq Composite index, daily close", "index points", "daily"),
    "JP_NIKKEI": ("Nikkei 225 index, daily close", "index points", "daily"),
}
YAHOO_SYMBOLS = {"COMEX_GOLD_USD": "GC=F", "USD_JPY": "JPY=X", "US_DOLLAR_INDEX": "DX-Y.NYB", "US_VIX": "^VIX", "EUR_USD": "EURUSD=X",
                 "WTI_CRUDE_USD": "CL=F", "USD_KRW": "KRW=X", "US_SP500": "^GSPC", "US_SOX": "^SOX",
                 "US_NASDAQ": "^IXIC", "JP_NIKKEI": "^N225"}
# TWSE publishes no market-wide margin maintenance ratio; it is estimated from two public tables (margin_maintenance).
# 2026-11-17: TWSE 臺股儀表板 (launched 2026-09-23) publishes the accounts whose whole-account maintenance ratio is below 130%
# (shown there as 追繳戶數). The trend endpoint returns the latest 60 trading days, so stored days are merged and history grows.
TWSE_MARGIN_CALL_SERIES = {
    "TW_MARGIN_CALL_ACCOUNTS": ("Taiwan listed-market accounts below 130% maintenance (TWSE dashboard 追繳戶數)", "accounts", "daily"),
}
TWSE_MARGIN_CALL_URL = "https://www.twse.com.tw/rwd/zh/marginTrading/BFIJ3U_TREND?days=60&response=json"
TWSE_MARGIN_CALL_PAGE = "https://www.twse.com.tw/dashboard/zh/credit/margin.html"
# 2026-11-17: TWSE publishes P/E only per stock (BWIBBU_d), so the market P/E is the whole listed market's value over its
# earnings: sum(cap) / sum(cap / P/E) over stocks with a positive P/E, cap = close x issued shares (company basic data).
TWSE_MARKET_PE_SERIES = {
    "TW_MARKET_PE": ("Taiwan listed-market P/E (cap-weighted, computed from TWSE per-stock P/E)", "times", "daily"),
}
TWSE_PE_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?date={day}&selectType=ALL&response=json"
TWSE_SHARES_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TWSE_PE_PAGE = "https://www.twse.com.tw/zh/trading/historical/bwibbu-day.html"
PE_BACKFILL_DAYS = 90      # how far back a fresh install fills
PE_DAYS_PER_RUN = 6        # one request per missing day, so a few per run keeps TWSE traffic light
_pe_days_without_data: set[str] = set()   # holidays answer "no data"; not asked again until the process restarts
# 2026-11-18: five cloud service providers' quarterly capital spending and operating cash flow (SEC EDGAR companyfacts), USD billions.
CSP_SERIES = {
    "CSP_CAPEX": ("Microsoft, Alphabet, Amazon, Meta and Oracle capital spending (SEC filings, quarterly total)", "USD billion", "quarterly"),
    "CSP_OPERATING_CASH_FLOW": ("Microsoft, Alphabet, Amazon, Meta and Oracle operating cash flow (SEC filings, quarterly total)", "USD billion", "quarterly"),
    "CSP_CAPEX_OCF_RATIO": ("Capital spending as a percentage of operating cash flow, five cloud providers (derived; above 100 means spending exceeds the quarter's operating cash)", "percent", "quarterly"),
}
from .ai_financing import COMPANIES as FINANCING_COMPANIES, FINANCING_SERIES, SPECS as FINANCING_SPECS, financing_rows
CSP_SOURCE_PAGE = "https://www.sec.gov/edgar/sec-api-documentation"
SEC_AGENT = {"User-Agent": os.getenv("SEC_USER_AGENT", "TYMultiverseResearch/1.0 (https://tymultiverse.cc)")}
TWSE_MARGIN_SERIES = {
    "TW_MARGIN_MAINTENANCE": ("Taiwan listed-market margin maintenance ratio (TWSE: collateral value / margin loans)", "percent", "daily"),
    "TW_MARGIN_BALANCE": ("Taiwan listed-market margin loan balance (TWSE MI_MARGN)", "TWD 100 million", "daily"),
}
# Listed-market daily trading value; FMTQIK returns every trading day of one month per request.
TWSE_TURNOVER_SERIES = {
    "TW_MARKET_TURNOVER": ("Taiwan listed-market trading value (TWSE FMTQIK)", "TWD 100 million", "daily"),
    # Same FMTQIK response; the benchmark for stock relative strength (services/relative_strength.py).
    "TW_TAIEX": ("TAIEX close (TWSE FMTQIK)", "index points", "daily"),
}
# 乖離率 of the TAIEX close from its 20/60/240-session averages, derived from the stored TW_TAIEX (services/taiex_bias.py).
TAIEX_BIAS_SERIES = {
    "TW_TAIEX_BIAS_20": ("TAIEX bias from the 20-session average (derived from TWSE FMTQIK)", "percent", "daily"),
    "TW_TAIEX_BIAS_60": ("TAIEX bias from the 60-session average (derived from TWSE FMTQIK)", "percent", "daily"),
    "TW_TAIEX_BIAS_120": ("TAIEX bias from the 120-session average (derived from TWSE FMTQIK)", "percent", "daily"),
    "TW_TAIEX_BIAS_240": ("TAIEX bias from the 240-session average (derived from TWSE FMTQIK)", "percent", "daily"),
}
# The same series on FRED, used only when Yahoo fails. Gold and the ICE dollar index have no free twin there.
YAHOO_FRED_BACKUP = {"US_SP500": "SP500", "US_NASDAQ": "NASDAQCOM", "US_SOX": "NASDAQSOX", "JP_NIKKEI": "NIKKEI225",
                     "US_VIX": "VIXCLS", "WTI_CRUDE_USD": "DCOILWTICO", "USD_JPY": "DEXJPUS", "EUR_USD": "DEXUSEU", "USD_KRW": "DEXKOUS"}
YAHOO_BIAS_WINDOWS = (20, 60, 120, 240)
YAHOO_BIAS_INDICES = {"US_SP500": "S&P 500", "US_SOX": "Philadelphia Semiconductor Index"}
YAHOO_BIAS_SERIES = {
    f"{code}_BIAS_{days}": (f"{label} bias from the {days}-session average (derived from Yahoo {YAHOO_SYMBOLS[code]})",
                             "percent", "daily")
    for code, label in YAHOO_BIAS_INDICES.items()
    for days in YAHOO_BIAS_WINDOWS
}
TWSE_TURNOVER_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={day}&response=json"
# TAIEX futures roll cost (services/futures_roll.py): next-month minus near-month settlement, and that spread above fair
# carry (CBC rediscount rate, cash dividends going ex between the two expiries).
TX_ROLL_SERIES = {
    "TX_CALENDAR_SPREAD": ("TAIEX futures next-month minus near-month settlement (TAIFEX)", "TAIEX points", "daily"),
    "TX_ROLL_EXCESS_SPREAD": ("TAIEX futures roll spread above fair carry (rate and dividend points removed)", "TAIEX points", "daily"),
}
# Policy rates of the five economies the dashboard compares (BIS WS_CBPOL, daily; Taiwan from the CBC rediscount rate).
POLICY_RATE_SERIES = {
    "POLICY_RATE_US": ("U.S. federal funds target, range midpoint (BIS)", "percent", "daily"),
    "POLICY_RATE_EZ": ("Euro area ECB deposit facility rate (BIS)", "percent", "daily"),
    "POLICY_RATE_JP": ("Japan BoJ policy rate (BIS)", "percent", "daily"),
    "POLICY_RATE_KR": ("Korea BoK base rate (BIS)", "percent", "daily"),
    "POLICY_RATE_TW": ("Taiwan CBC rediscount rate, carried to every weekday", "percent", "daily"),
}
BIS_POLICY_AREAS = {"US": "POLICY_RATE_US", "XM": "POLICY_RATE_EZ", "JP": "POLICY_RATE_JP", "KR": "POLICY_RATE_KR"}
BIS_POLICY_URL = "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/D.US+XM+JP+KR?format=csv&startPeriod={start}"
TWSE_SHARES_URL = "https://openapi.twse.com.tw/v1/opendata/t187ap03_L"
TWSE_PAST_DIVIDENDS_URL = "https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate={start}&endDate={end}&response=json"
TWSE_UPCOMING_DIVIDENDS_URL = "https://www.twse.com.tw/rwd/zh/exRight/TWT48U?response=json"
TWSE_MARGIN_URL = "https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={day}&selectType=ALL&response=json"
TWSE_PRICE_URL = "https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX?date={day}&type=ALLBUT0999&response=json"
# Yahoo chart and worldbank.org (both hosts) answer urllib's default agent with 403.
BROWSER_AGENT = {"User-Agent": "Mozilla/5.0 (compatible; maya-sawa macro dashboard)"}
DGBAS_COMMODITY_SERIES = {
    "WORLD_GOLD_USD": ("World Bank monthly gold price", "USD/troy oz", "monthly"),
}
DGBAS_SERIES = {
    "TW_EMPLOYED": ("Taiwan employed persons", "thousand persons", "monthly"),
    "TW_UNEMPLOYED": ("Taiwan unemployed persons", "thousand persons", "monthly"),
    "TW_PPI": ("Taiwan producer price index", "index points", "monthly"),
    "TW_CPI": ("Taiwan consumer price index, general", "index points", "monthly"),
    "TW_UNEMPLOYMENT_RATE": ("Taiwan unemployment rate (unemployed / labour force)", "percent", "monthly"),
}
UMICH_SERIES = {
    "UMICH_CPI_EXPECTED_1Y": ("Michigan median expected inflation over next 12 months", "percent", "monthly"),
}
TW_VIX_SERIES = {"TW_VIX": ("Taiwan VIX (TAIEX options volatility index), daily; estimated from TAIFEX settlement prices since 2026-12-25", "index points", "daily")}
VIX_FUTURES_SERIES = {"VIX_FUT_FRONT": ("Cboe VIX futures, front-month settlement", "index points", "daily")}
TIER_SERIES = {
    "TIER_TW_GDP_FORECAST": ("TIER Taiwan real GDP growth forecast", "percent", "annual"),
    "TIER_TW_CPI_FORECAST": ("TIER Taiwan CPI inflation forecast", "percent", "annual"),
}
# 2026-11-17 slow variables: yearly population of the four economies the page follows, in millions. Our World in Data
# republishes the UN estimates (the only free single source with Taiwan; the World Bank and IMF do not list it).
POPULATION_SERIES = {
    "US_POPULATION": ("United States population", "million persons", "annual"),
    "JP_POPULATION": ("Japan population", "million persons", "annual"),
    "TW_POPULATION": ("Taiwan population", "million persons", "annual"),
    "KR_POPULATION": ("South Korea population", "million persons", "annual"),
}
POPULATION_COUNTRY = {"USA": "US_POPULATION", "JPN": "JP_POPULATION", "TWN": "TW_POPULATION", "KOR": "KR_POPULATION"}
POPULATION_URL = ("https://ourworldindata.org/grapher/population.csv?v=1&csvType=filtered&useColumnShortNames=true"
    "&country=USA~JPN~TWN~KOR&time=1990..latest")
TIER_FORECAST_URL = "https://www.tier.org.tw/forecast/macro_trends_annual.aspx"
# 2026-12-09 U.S. margin leverage (FINRA monthly margin statistics, one public xlsx back to 1997): the debit balance and the
# "融資負債比" = debit balances / (free credit in cash accounts + free credit in margin accounts). Margin-account credit
# starts 2010-02, so the ratio does too. Monthly, sent with its full history (FULL_HISTORY_CODES).
FINRA_MARGIN_SERIES = {
    "US_MARGIN_DEBT": ("FINRA debit balances in customers' securities margin accounts", "USD billion", "monthly"),
    "US_MARGIN_DEBT_CREDIT_RATIO": ("FINRA margin debt / free credit balances (cash + margin accounts)", "times", "monthly"),
}
FINRA_MARGIN_URL = "https://www.finra.org/sites/default/files/2021-03/margin-statistics.xlsx"
FINRA_MARGIN_PAGE = "https://www.finra.org/rules-guidance/key-topics/margin-accounts/margin-statistics"
# 2027-01-01: how widely U.S. consumer prices are rising (docs/INFLATION_BREADTH.md). One public workbook, new once a month.
BREADTH_SERIES = inflation_breadth.SERIES
BREADTH_CODE = "US_PCE_BREADTH_DETAIL"     # the whole reading, one row of maya_sawa_macro_cached_series
BREADTH_RECHECK_SECONDS = 11 * 3600
PMI_SERIES = {
    "TW_PMI": ("Taiwan manufacturing PMI", "index points", "monthly"),
    "TW_PMI_ELECTRONICS": ("Taiwan manufacturing PMI, electronics and optical industry", "index points", "monthly"),
    "TW_PMI_NEW_ORDERS": ("Taiwan manufacturing PMI, new orders index", "index points", "monthly"),
    "TW_NMI": ("Taiwan non-manufacturing NMI", "index points", "monthly"),
    "US_ISM_MFG_PMI": ("U.S. ISM manufacturing PMI", "index points", "monthly"),
    "US_ISM_SERVICES_PMI": ("U.S. ISM services PMI", "index points", "monthly"),
}
def _bounded_budget(name: str, default: int, ceiling: int) -> int:
    try: requested = int(os.getenv(name, str(default)))
    except ValueError: requested = default
    return max(1, min(requested, ceiling))


BLS_DAILY_BUDGET = _bounded_budget("MACRO_BLS_DAILY_BUDGET", 40, 40)
# A successful call is recorded with its series/release id; anything fetched within this window (just under the 6-hour
# refresh) is read from PostgreSQL instead of FRED, so restarts and deploys cost no FRED calls.
FRED_REFETCH_SECONDS = 5.5 * 3600
# FRED limits requests per minute (120), not per day, so there is no daily cap: a self-imposed one blocked our own
# refreshes on 2026-11-27. The per-minute guard (60) at each call keeps us well under FRED's limit.
FRED_DAILY_BUDGET = None


class LocalTTLCache:
    """Small process-local TTL cache for free, low-frequency macro source data."""
    def __init__(self, max_entries: int = 64):
        self._entries: OrderedDict[str, tuple[float, object]] = OrderedDict()
        self._lock = threading.RLock()
        self._max_entries = max_entries

    def get(self, key: str):
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(key)
            if not entry:
                return None
            expires_at, value = entry
            if expires_at <= now:
                self._entries.pop(key, None)
                return None
            self._entries.move_to_end(key)
            return deepcopy(value)

    def set(self, key: str, value, ttl_seconds: int = 12 * 3600):
        with self._lock:
            self._entries[key] = (time.monotonic() + ttl_seconds, deepcopy(value))
            self._entries.move_to_end(key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)


# One entry per cached series plus the raw responses of free sources (ECB, BoJ, CBC, DGBAS, ...).
_macro_local_cache = LocalTTLCache(max_entries=240)
LOCAL_MACRO_TTL_SECONDS = 12 * 3600
# Past freshForSeconds a series is shown as stale; past this window it is dropped.
FREE_SERIES_FALLBACK_SECONDS = 30 * 24 * 3600
FREE_HTTP_TTL_SECONDS = 4 * 3600
DTS_TGA_ACCOUNT = "Treasury General Account (TGA) Closing Balance"
FREE_CACHE_CODES = (set(CBC_SERIES) | set(TAIWAN_SERIES) | set(TPEX_SERIES) | set(YAHOO_SERIES) | set(DGBAS_SERIES)
    | set(DGBAS_COMMODITY_SERIES) | set(UMICH_SERIES) | set(PMI_SERIES) | (set(FRED_SERIES) - FRED_PERSISTED)
    | set(WORLD_MONEY_SERIES) | set(DERIVED_SERIES) | set(ASIA_CPI_SERIES) | set(TWSE_MARGIN_SERIES) | set(TWSE_TURNOVER_SERIES)
    | set(TX_ROLL_SERIES) | set(POLICY_RATE_SERIES) | set(TREASURY_DTS_SERIES) | set(CBC_BORROWING_SERIES) | set(TIER_SERIES) | set(TW_VIX_SERIES) | set(VIX_FUTURES_SERIES) | set(POPULATION_SERIES) | set(TWSE_MARGIN_CALL_SERIES) | set(TWSE_MARKET_PE_SERIES) | set(CSP_SERIES) | set(FINANCING_SERIES) | set(TAIEX_BIAS_SERIES) | set(YAHOO_BIAS_SERIES) | set(FINRA_MARGIN_SERIES) | set(BREADTH_SERIES))


def parse_tier_forecast(html: str) -> tuple[list[dict], str | None]:
    """GDP and CPI forecasts from TIER's press release (the forecast table itself is an image).

    Period is the target year; a release gives next year's forecast and this year's revised estimate.
    Raises ValueError when neither number is found, so a redesigned page fails loudly instead of guessing."""
    text = re.sub(r"\s+", "", unescape(re.sub(r"<[^>]+>", " ", html)))
    patterns = {"TIER_TW_GDP_FORECAST": r"(\d{4})年經濟成長率為(-?\d+(?:\.\d+)?)%(?:，較(\d{4})年修正後的(-?\d+(?:\.\d+)?)%)?",
                "TIER_TW_CPI_FORECAST": r"(\d{4})年CPI年增率為(-?\d+(?:\.\d+)?)%(?:，較(\d{4})年修正後的(-?\d+(?:\.\d+)?)%)?"}
    rows: list[dict] = []
    for code, pattern in patterns.items():
        match = re.search(pattern, text)
        if not match:
            continue
        rows.append({"code": code, "period": match.group(1), "value": match.group(2)})
        if match.group(3):
            rows.append({"code": code, "period": match.group(3), "value": match.group(4)})
    if not rows:
        raise ValueError("tier_forecast_not_found")
    date_match = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", text)
    released = f"{date_match.group(1)}-{int(date_match.group(2)):02d}-{int(date_match.group(3)):02d}" if date_match else None
    return rows, released


def parse_bis_policy_rates(raw: bytes) -> list[dict]:
    """BIS WS_CBPOL daily CSV as {code, period, value}; blank observations are skipped."""
    rows = []
    for item in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        code, period, value = BIS_POLICY_AREAS.get(item.get("REF_AREA", "")), item.get("TIME_PERIOD", ""), item.get("OBS_VALUE", "")
        if code and item.get("FREQ") == "D" and re.fullmatch(r"\d{4}-\d{2}-\d{2}", period) and value.strip():
            rows.append({"code": code, "period": period, "value": value.strip()})
    return rows


def carry_forward_weekdays(code: str, history: list[dict], start: date, end: date) -> list[dict]:
    """A step series known only at its change dates (CBC rates) as one value per weekday from start to end."""
    changes = sorted((row["period"], row["value"]) for row in history if row.get("period") and row.get("value") is not None)
    rows, day, index, current = [], start, 0, None
    while day <= end:
        while index < len(changes) and changes[index][0] <= day.isoformat():
            current = changes[index][1]
            index += 1
        if current is not None and day.weekday() < 5:
            rows.append({"code": code, "period": day.isoformat(), "value": current})
        day += timedelta(days=1)
    return rows


def parse_twse_margin_calls(payload: dict) -> list[dict]:
    """BFIJ3U_TREND rows -> daily accounts below 130% maintenance; a refused query ("沒有符合條件的資料") gives none."""
    rows = []
    for item in payload.get("data") or []:
        day, value = str(item.get("date", "")), item.get("belowAccNum")
        if len(day) == 8 and day.isdigit() and isinstance(value, (int, float)):
            rows.append({"code": "TW_MARGIN_CALL_ACCOUNTS", "period": f"{day[:4]}-{day[4:6]}-{day[6:]}", "value": value})
    return rows


def _today_taipei() -> date:
    return datetime.now(timezone(timedelta(hours=8))).date()


def parse_twse_share_counts(rows: list[dict]) -> dict[str, int]:
    """Company basic data (t187ap03_L) -> {code: issued ordinary shares}."""
    counts = {}
    for row in rows or []:
        raw = next((value for key, value in row.items() if str(key).startswith("已發行普通股數")), "")
        code = str(row.get("公司代號", "")).strip()
        if code and str(raw).strip().isdigit():
            counts[code] = int(str(raw).strip())
    return counts


def market_pe(payload: dict, shares: dict[str, int]) -> float | None:
    """BWIBBU_d table -> cap-weighted market P/E; stocks with no P/E (losses) or no share count are left out."""
    if payload.get("stat") != "OK": return None
    cap = earnings = 0.0
    for row in payload.get("data") or []:
        try: close, pe = float(str(row[2]).replace(",", "")), float(str(row[5]).replace(",", ""))
        except (ValueError, IndexError): continue
        count = shares.get(str(row[0]).strip())
        if not count or close <= 0 or pe <= 0: continue
        cap += close * count
        earnings += close * count / pe
    return round(cap / earnings, 2) if earnings > 0 else None


def parse_owid_population_csv(raw: bytes) -> list[dict]:
    """Entity,Code,Year,<population> rows for the four economies, persons converted to millions; blank values are skipped."""
    rows = []
    for item in csv.reader(io.StringIO(raw.decode('utf-8-sig'))):
        if len(item) < 4 or item[1] not in POPULATION_COUNTRY or not re.fullmatch(r'\d{4}', item[2]):
            continue
        try: persons = float(item[3])
        except ValueError: continue
        if persons > 0: rows.append({'code': POPULATION_COUNTRY[item[1]], 'period': item[2], 'value': round(persons / 1e6, 3)})
    return rows


def parse_bis_cpi_csv(raw: bytes) -> list[dict]:
    rows = []
    for item in csv.DictReader(io.StringIO(raw.decode('utf-8-sig'))):
        country, period, value = item.get('REF_AREA'), item.get('TIME_PERIOD', ''), item.get('OBS_VALUE', '')
        if country not in {'JP', 'KR'} or item.get('FREQ') != 'M' or item.get('UNIT_MEASURE') != '628' or not re.fullmatch(r'\d{4}-\d{2}', period):
            continue
        try: valid = math.isfinite(float(value)) and float(value) > 0
        except (TypeError, ValueError): valid = False
        if valid: rows.append({'code': f'{country}_CPI', 'period': period, 'value': value})
    return rows


# Money and central-bank liquidity series keep history since 2019, so charts show the 2020 expansion, the 2022-23
# contraction and the reverse repo draining to zero; two years of these slow-moving levels drew flat lines.
LONG_HISTORY_START = "2019-01"
LONG_HISTORY_CODES = {"M2SL", "WALCL", "WTREGEN", "RRPONTSYD", "ECBASSETSW", "JPNASSETS", "US_NET_LIQUIDITY",
    "US_NET_LIQUIDITY_DAILY", "TGA_DAILY"} | set(WORLD_MONEY_SERIES)


FULL_HISTORY_CODES = set(FINRA_MARGIN_SERIES) | {"GDP"}   # long-cycle series: the whole stored history, not the usual window


def parse_cier_new_orders(html: str) -> list[dict]:
    """The new-orders index from CIER's monthly PMI release text, with the month before it (value minus the stated change).

    The sub-index is only published in prose and PDFs. The first mention is the manufacturing total; unreadable wording
    gives no rows rather than a guess."""
    text = re.sub(r"\s+", "", unescape(re.sub(r"<[^>]+>", "", html)))
    month = re.search(r"(\d{4})年(\d{1,2})月[台臺]灣製造業採購經理人指數", text)
    found = re.search(r"新增訂單指數(回跌|下跌|續跌|驟跌|回升|上升|續揚|攀升|躍升)(\d+(?:\.\d+)?)個百分點至(\d+(?:\.\d+)?)%", text)
    if not month or not found:
        return []
    year, number = int(month.group(1)), int(month.group(2))
    value, change = float(found.group(3)), float(found.group(2))
    if not 20 <= value <= 90:
        return []
    before = value + change if "跌" in found.group(1) else value - change
    previous = (year - 1, 12) if number == 1 else (year, number - 1)
    return [{"code": "TW_PMI_NEW_ORDERS", "period": f"{y}-{m:02d}", "value": f"{v:.1f}"}
            for (y, m), v in ((previous, before), ((year, number), value))]


def parse_finra_margin_xlsx(raw: bytes) -> list[dict]:
    """FINRA margin-statistics.xlsx (Year-Month, debit, cash free credit, margin free credit; USD millions) as rows of
    US_MARGIN_DEBT (USD billions) and US_MARGIN_DEBT_CREDIT_RATIO (times, only when both credit columns are present).
    Read with the standard library: the sheet is plain shared strings plus numbers."""
    import zipfile
    from xml.etree import ElementTree
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    book = zipfile.ZipFile(io.BytesIO(raw))
    strings = ["".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t"))
               for si in ElementTree.fromstring(book.read("xl/sharedStrings.xml")).findall("m:si", ns)]
    sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
    rows = []
    for row in sheet.iter(f"{{{ns['m']}}}row"):
        cells = {}
        for cell in row.findall("m:c", ns):
            value = cell.find("m:v", ns)
            if value is None or value.text is None: continue
            column = re.match(r"[A-Z]+", cell.get("r", "")).group(0)
            cells[column] = strings[int(value.text)] if cell.get("t") == "s" else value.text
        period = str(cells.get("A", "")).strip()
        if not re.fullmatch(r"\d{4}-\d{2}", period): continue
        try:
            debit = float(cells["B"])
        except (KeyError, ValueError):
            continue
        rows.append({"code": "US_MARGIN_DEBT", "period": period, "value": round(debit / 1000, 2)})
        try:
            credit = float(cells["C"]) + float(cells["D"])
        except (KeyError, ValueError):
            continue
        if credit > 0:
            rows.append({"code": "US_MARGIN_DEBT_CREDIT_RATIO", "period": period, "value": round(debit / credit, 2)})
    return rows


def fred_fetch_order(codes, fetched_at: dict) -> list:
    """Series never stored come first, then the stalest; a budget that runs out mid-refresh then skips the freshest
    instead of always starving the series declared last (Korea/Japan trade on 2026-10-28)."""
    position = {code: i for i, code in enumerate(codes)}
    return sorted(codes, key=lambda code: (code in fetched_at, fetched_at.get(code, ''), position[code]))


def fred_observation_start(code: str, frequency: str, today: date) -> str:
    """First FRED observation date requested, including five calendar years for daily and weekly series."""
    if code == "GDP":
        return "1997-01-01"   # FINRA margin debt starts in 1997; their ratio needs GDP just as far back
    if code in LONG_HISTORY_CODES:
        return f"{LONG_HISTORY_START}-01"
    if frequency in ("daily", "weekly"):
        return (today - timedelta(days=1) if today.month == 2 and today.day == 29 else today).replace(year=today.year - 5).isoformat()
    return f"{today.year - 6}-01-01"


def snapshot_history(code: str, frequency: str, history: list[dict], months: int) -> list[dict]:
    """History sent to the dashboard: everything since 2019 for liquidity series, the usual window otherwise."""
    if code in FULL_HISTORY_CODES:
        return list(history)
    if code in LONG_HISTORY_CODES:
        return [row for row in history if row["period"] >= LONG_HISTORY_START]
    return history[-history_window(frequency, months):]


def history_window(frequency: str, months: int) -> int:
    """Observations per series in a snapshot: ~32 per month for daily, ~5 for weekly, at least 24 otherwise."""
    if frequency == "daily":
        return months * 32
    if frequency == "weekly":
        return months * 5
    return max(months, 24)


def _scaled(value: str, scale: float) -> str:
    if scale == 1:
        return value
    return f"{float(value) * scale:.10f}".rstrip("0").rstrip(".")


# U.S. Treasury daily par / real yield curves: the same constant-maturity yields FRED republishes as DGS* / DFII10 (H.15),
# but out the same day instead of the next evening. They only extend FRED by the days it does not have yet.
TREASURY_CURVE_URL = ("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
                      "{year}/all?type={kind}&field_tdr_date_value={year}&page&_format=csv")
TREASURY_PAR_COLUMNS = {"DGS3MO": "3 Mo", "DGS2": "2 Yr", "DGS10": "10 Yr"}
TREASURY_REAL_COLUMNS = {"DFII10": "10 YR"}


def treasury_curve_rows(raw: bytes | str, columns: dict[str, str]) -> dict[str, list[dict]]:
    """Treasury curve CSV (one row per day, MM/DD/YYYY, one column per maturity) -> {series code: rows, oldest first}.
    Blank / N/A cells, unparseable dates and columns that are absent are skipped; anything that is not the CSV gives {}."""
    text = raw.decode("utf-8-sig", errors="replace") if isinstance(raw, bytes) else raw
    out: dict[str, list[dict]] = {}
    try:
        for item in csv.DictReader(io.StringIO(text)):
            try:
                period = datetime.strptime(str(item.get("Date") or "").strip(), "%m/%d/%Y").date().isoformat()
            except ValueError:
                continue
            for code, column in columns.items():
                value = str(item.get(column) or "").strip()
                try:
                    float(value)
                except ValueError:
                    continue
                out.setdefault(code, []).append({"code": code, "period": period, "value": _scaled(value, 1)})
    except csv.Error:
        return {}
    return {code: sorted(rows, key=lambda row: row["period"]) for code, rows in out.items()}


def merge_newer_rows(rows: list[dict], extra: list[dict]) -> list[dict]:
    """rows plus the extra rows that are newer than the newest of rows; rows already there are never overwritten."""
    last = max((row["period"] for row in rows), default="")
    return rows + [row for row in extra if row["period"] > last]


def fred_observation_rows(code: str, observations: list, frequency: str, scale: float = 1) -> list[dict]:
    """FRED observations -> rows. "." marks a missing day; daily/weekly keep the date, others keep YYYY-MM."""
    rows = []
    for item in observations:
        value = str(item.get("value") or "").strip()
        if not value or value == ".":
            continue
        try:
            observation_date = date.fromisoformat(item["date"])
            float(value)
        except (KeyError, ValueError, TypeError):
            continue
        period = observation_date.isoformat() if frequency in ("daily", "weekly") else observation_date.isoformat()[:7]
        rows.append({"code": code, "period": period, "value": _scaled(value, scale)})
    return rows


def parse_ecb_csv(raw: bytes, code: str) -> list[dict]:
    """ECB Data Portal csvdata: one row per TIME_PERIOD with OBS_VALUE; blanks and NaN are unpublished."""
    rows = []
    for item in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
        period, value = str(item.get("TIME_PERIOD") or "").strip(), str(item.get("OBS_VALUE") or "").strip()
        if not re.fullmatch(r"\d{4}-\d{2}", period):
            continue
        try:
            if float(value) != float(value):
                continue
        except ValueError:
            continue
        rows.append({"code": code, "period": period, "value": value})
    return rows


def parse_boj_series(payload: dict, series_code: str, code: str, scale: float = 1) -> list[dict]:
    """BoJ Time-Series Data Search API (getDataCode): parallel SURVEY_DATES (YYYYMM) and VALUES arrays."""
    if payload.get("STATUS") != 200:
        raise RuntimeError(f"boj_status_{payload.get('STATUS')}:{payload.get('MESSAGEID')}")
    series = next((item for item in payload.get("RESULTSET") or [] if item.get("SERIES_CODE") == series_code), None)
    if not series:
        raise RuntimeError("boj_series_missing")
    values = series.get("VALUES") or {}
    rows = []
    for stamp, value in zip(values.get("SURVEY_DATES") or [], values.get("VALUES") or []):
        if value in (None, "") or not re.fullmatch(r"\d{6}", str(stamp)):
            continue
        rows.append({"code": code, "period": f"{str(stamp)[:4]}-{str(stamp)[4:]}", "value": _scaled(str(value), scale)})
    return rows


# EF15M01 rows: period, then 15 (level, YoY%) pairs; the last three pairs are M1A, M1B, M2. The column headers come
# back mis-encoded, so positions are fixed and a row with any other width is rejected.
CBC_MONEY_COLUMNS = {"TW_M1B": 27, "TW_M2": 29}


def parse_cbc_money_stock(payload: dict) -> list[dict]:
    rows = []
    for item in payload.get("data", {}).get("dataSets", []):
        if len(item) != 31:
            raise RuntimeError("cbc_money_stock_layout_changed")
        match = re.fullmatch(r"(\d{4})M(\d{2})", str(item[0]))
        if not match:
            continue
        for code, index in CBC_MONEY_COLUMNS.items():
            if re.fullmatch(r"\d+(?:\.\d+)?", str(item[index])):
                rows.append({"code": code, "period": f"{match.group(1)}-{match.group(2)}", "value": str(item[index])})
    return rows


def _twse_number(value) -> float | None:
    raw = str(value or "").replace(",", "").strip()
    try:
        return float(raw)
    except ValueError:
        return None                                       # "--" (no trade), blanks


def _twse_table(payload: dict, *fields: str) -> dict | None:
    return next((table for table in payload.get("tables") or [] if set(fields) <= set(table.get("fields") or [])), None)


def margin_loan_balance(margin: dict) -> float | None:
    """The market's margin loan balance (融資金額 今日餘額) in NT$ 100 million; None on a holiday."""
    summary = _twse_table(margin, "項目", "今日餘額")
    if not summary:
        return None
    column = summary["fields"].index("今日餘額")
    thousand = next((_twse_number(row[column]) for row in summary.get("data") or [] if str(row[0]).strip() == "融資金額(仟元)"), None)
    return thousand * 1000 / 1e8 if thousand else None


def twse_turnover_rows(payload: dict) -> list[dict]:
    """FMTQIK rows as {period: ISO date, value: trading value in NT$ 100 million}; dates are ROC ("115/10/28")."""
    fields = payload.get("fields") or []
    if "日期" not in fields or "成交金額" not in fields:
        return []
    day_at, value_at = fields.index("日期"), fields.index("成交金額")
    rows = []
    for row in payload.get("data") or []:
        match = re.fullmatch(r"(\d{2,3})/(\d{2})/(\d{2})", str(row[day_at]).strip())
        value = _twse_number(row[value_at])
        if match and value:
            period = f"{int(match.group(1)) + 1911}-{match.group(2)}-{match.group(3)}"
            rows.append({"period": period, "value": f"{value / 1e8:.2f}"})
    return rows


TX_CONTRACTS_CODE = "TX_CONTRACT_SETTLEMENTS"   # not a dashboard series: {day: {YYYYMM: settlement}} per TX contract


def tx_contract_settlements() -> dict[str, dict[str, float]]:
    """Daily settlement of every monthly TX contract, kept from the roll-spread fetch, so a stock future can be
    compared with the same-month TX (TXF in market history is a near-month chain without the contract month)."""
    entry = _macro_local_cache.get(f"series:{TX_CONTRACTS_CODE}")
    if entry is None:
        try:
            entry = next((item for item in market_macro_db.load_cached_series(max_age_days=400)
                          if item.get("code") == TX_CONTRACTS_CODE), None)
        except Exception:
            entry = None
        if entry:
            _macro_local_cache.set(f"series:{TX_CONTRACTS_CODE}", entry, FREE_SERIES_FALLBACK_SECONDS)
    return {row["period"]: row["contracts"] for row in (entry or {}).get("history") or []}


def _save_tx_contract_settlements(contracts: dict[str, dict[str, float]], keep_days: int = 400) -> None:
    cutoff = (datetime.now(UTC).date() - timedelta(days=keep_days)).isoformat()
    entry = {"code": TX_CONTRACTS_CODE, "fetchedAt": datetime.now(UTC).isoformat(), "source": "TAIFEX open data",
             "history": [{"period": day, "contracts": prices} for day, prices in sorted(contracts.items()) if day >= cutoff]}
    _macro_local_cache.set(f"series:{TX_CONTRACTS_CODE}", entry, FREE_SERIES_FALLBACK_SECONDS)
    try:
        market_macro_db.save_cached_series([entry])
    except Exception:
        logger.warning("Unable to save TX contract settlements")


def twse_taiex_rows(payload: dict) -> list[dict]:
    """FMTQIK rows as {period: ISO date, value: TAIEX close}."""
    fields = payload.get("fields") or []
    if "日期" not in fields or "發行量加權股價指數" not in fields:
        return []
    day_at, value_at = fields.index("日期"), fields.index("發行量加權股價指數")
    rows = []
    for row in payload.get("data") or []:
        match = re.fullmatch(r"(\d{2,3})/(\d{2})/(\d{2})", str(row[day_at]).strip())
        value = _twse_number(row[value_at])
        if match and value:
            rows.append({"period": f"{int(match.group(1)) + 1911}-{match.group(2)}-{match.group(3)}", "value": f"{value:.2f}"})
    return rows


def margin_maintenance(margin: dict, prices: dict) -> dict | None:
    """Listed-market margin maintenance ratio for one day: sum(margin lots x 1,000 x close) / margin loans, in percent.

    None for a day without both tables (holiday, or margin published before prices) and when the per-stock lots do
    not add up to the market total, so a partial table never shows as a falling ratio."""
    summary, stocks = _twse_table(margin, "項目", "今日餘額"), _twse_table(margin, "代號", "今日餘額")
    price_table = _twse_table(prices, "證券代號", "收盤價")
    if not summary or not stocks or not price_table:
        return None
    column = summary["fields"].index("今日餘額")
    totals = {str(row[0]).strip(): _twse_number(row[column]) for row in summary.get("data") or []}
    loans_thousand, total_lots = totals.get("融資金額(仟元)"), totals.get("融資(交易單位)")
    if not loans_thousand or not total_lots:
        return None
    code_at, close_at = price_table["fields"].index("證券代號"), price_table["fields"].index("收盤價")
    closes = {str(row[code_at]).strip(): _twse_number(row[close_at]) for row in price_table.get("data") or []}
    code_at, lots_at = stocks["fields"].index("代號"), stocks["fields"].index("今日餘額")   # first 今日餘額 is margin, then short
    collateral, lots, unpriced = 0.0, 0.0, 0.0
    for row in stocks.get("data") or []:
        held = _twse_number(row[lots_at]) or 0.0
        lots += held
        close = closes.get(str(row[code_at]).strip())
        if close is None:
            unpriced += held
        else:
            collateral += held * 1000 * close
    if abs(lots - total_lots) > total_lots * 0.001:
        return None
    loans = loans_thousand * 1000
    return {"ratio": collateral / loans * 100, "loanTwd": int(loans), "lots": int(lots), "unpricedLots": int(unpriced)}


def net_liquidity_rows(walcl: list[dict], tga: list[dict], rrp: list[dict]) -> list[dict]:
    """Weekly Fed net liquidity in USD billion: Wednesday total assets - Wednesday TGA - that day's ON RRP.
    RRP falls back to the latest day up to 7 days earlier (holidays); weeks missing either input are skipped."""
    tga_by_day = {row["period"]: float(row["value"]) for row in tga}
    rrp_days = sorted((row["period"], float(row["value"])) for row in rrp)
    rows = []
    for row in sorted(walcl, key=lambda item: item["period"]):
        day = row["period"]
        if day not in tga_by_day:
            continue
        floor = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
        reverse_repo = next((value for period, value in reversed(rrp_days) if floor <= period <= day), None)
        if reverse_repo is None:
            continue
        value = float(row["value"]) - tga_by_day[day] - reverse_repo
        rows.append({"code": "US_NET_LIQUIDITY", "period": day, "value": f"{value:.1f}"})
    return rows


def parse_dts_tga(payload: dict) -> list[dict]:
    """TGA closing balance rows (USD million in the API) as USD billion, one per record date."""
    rows = {}
    for item in payload.get("data") or []:
        if item.get("account_type") != DTS_TGA_ACCOUNT:
            continue
        try: value = float(item.get("open_today_bal"))
        except (TypeError, ValueError): continue
        rows[item["record_date"]] = {"code": "TGA_DAILY", "period": item["record_date"], "value": f"{value / 1000:.1f}"}
    return [rows[day] for day in sorted(rows)]


def parse_cbc_lending_rates(payload: dict) -> list[dict]:
    """CBC EH45m01 rows: [YYYYMmm, 購屋 amt, rate, 資本支出 amt, rate, 週轉金 amt, rate, 消費性 amt, rate, 總計 amt, rate]."""
    rows = []
    for item in payload.get("data", {}).get("dataSets", []):
        match = re.fullmatch(r"(\d{4})M(\d{2})", str(item[0])) if item else None
        if not match or len(item) < 11: continue
        period = f"{match.group(1)}-{match.group(2)}"
        for code, index in (("TW_BANK_LOAN_RATE", 10), ("TW_CONSUMER_LOAN_RATE", 8), ("TW_WORKING_CAPITAL_LOAN_RATE", 6)):
            if item[index] not in (None, "", "-"):
                rows.append({"code": code, "period": period, "value": item[index]})
    return rows


def parse_cbc_interbank_overnight(payload: dict, since: str) -> list[dict]:
    """CBC EG37D01 rows: [YYYYMMDD, overnight weighted average, high, low, ...]; keeps days on or after `since`."""
    rows = []
    for item in payload.get("data", {}).get("dataSets", []):
        if len(item) < 2 or not re.fullmatch(r"\d{8}", str(item[0])): continue
        period = f"{item[0][:4]}-{item[0][4:6]}-{item[0][6:8]}"
        if period >= since and item[1] not in (None, "", "-"):
            rows.append({"code": "TW_INTERBANK_OVERNIGHT", "period": period, "value": item[1]})
    return rows


def daily_net_liquidity_rows(walcl: list[dict], tga: list[dict], rrp: list[dict]) -> list[dict]:
    """Net liquidity for every TGA business day: latest Fed total assets within 8 days, that day's ON RRP (or up to 4
    days earlier for a holiday). Days missing an input are skipped rather than guessed."""
    assets = sorted((row["period"], float(row["value"])) for row in walcl)
    repo = sorted((row["period"], float(row["value"])) for row in rrp)
    def latest(series, day, days):
        floor = (date.fromisoformat(day) - timedelta(days=days)).isoformat()
        return next((value for period, value in reversed(series) if floor <= period <= day), None)
    rows = []
    for row in sorted(tga, key=lambda item: item["period"]):
        day = row["period"]
        total, reverse_repo = latest(assets, day, 8), latest(repo, day, 4)
        if total is None or reverse_repo is None:
            continue
        rows.append({"code": "US_NET_LIQUIDITY_DAILY", "period": day,
                     "value": f"{total - float(row['value']) - reverse_repo:.1f}"})
    return rows


def _request(url: str, body: dict | None = None, extra_headers: dict | None = None) -> tuple[int, bytes]:
    data = json.dumps(body).encode() if body is not None else None
    # Keep urllib's standard User-Agent and Accept headers. FRED stalls when it
    # receives the custom macro client headers, while its default headers return
    # the same payload immediately. BLS JSON POSTs still need an explicit type.
    # Only sources that reject urllib's agent (Yahoo chart) pass extra_headers.
    headers = {"Content-Type": "application/json"} if data else {}
    headers.update(extra_headers or {})
    request = urllib.request.Request(url, data=data, method="POST" if data else "GET", headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        # Never persist URLs or response bodies from authenticated FRED requests.
        raise RuntimeError(f"upstream_http_{exc.code}") from None
    except Exception as exc:
        raise RuntimeError(type(exc).__name__) from None


def _download_if_newer(url: str, last_modified: str | None) -> tuple[int, bytes, str | None]:
    """A large public file, only when it changed: (304, b"", ...) means the copy we worked from is still the newest."""
    request = urllib.request.Request(url, headers={**BROWSER_AGENT, **({"If-Modified-Since": last_modified} if last_modified else {})})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, response.read(), response.headers.get("Last-Modified")
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return 304, b"", last_modified
        raise RuntimeError(f"upstream_http_{exc.code}") from None
    except Exception as exc:
        raise RuntimeError(type(exc).__name__) from None


def _request_free_cached(cache_key: str, url: str, ttl_seconds: int = FREE_HTTP_TTL_SECONDS,
                         extra_headers: dict | None = None) -> tuple[int, bytes]:
    """Cache public-source HTTP responses per Python process to avoid repeat calls."""
    key = f"http:{cache_key}"
    cached = _macro_local_cache.get(key)
    if cached is not None:
        return cached
    response = _request(url, extra_headers=extra_headers)
    _macro_local_cache.set(key, response, ttl_seconds)
    return response


def _fetched_within(code: str, seconds: int) -> bool:
    """True when the cached series for code was fetched less than seconds ago (restored copies keep their fetchedAt)."""
    entry = _macro_local_cache.get(f"series:{code}")
    try: return (datetime.now(UTC) - datetime.fromisoformat(entry["fetchedAt"])).total_seconds() < seconds
    except (TypeError, KeyError, ValueError): return False


def _record_run(source: str, status: str, count: int = 0, detail: str = "", http_status: int | None = None) -> None:
    # Summary diagnostics are not provider requests; the reserved request already records its own failure.
    if status == "error": status = "diagnostic_error"
    if not market_macro_db.sessions:
        return
    now = datetime.now(UTC)
    try:
        with market_macro_db.sessions.begin() as session:
            session.add(MacroFetchRun(source=source, started_at=now, finished_at=now, status=status,
                http_status=http_status, record_count=count, detail=detail[:80]))
    except Exception:
        logger.exception("Unable to persist macro source run: %s", source)


class _CalendarText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_body = False
        self.text: list[str] = []
    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "header", "footer"):
            self.in_body = True
    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "header", "footer"):
            self.in_body = False
    def handle_data(self, data):
        if not self.in_body:
            self.text.append(data)


class MarketMacroService:
    def __init__(self):
        self._task: asyncio.Task | None = None
        self._lock = asyncio.Lock()
        self._cache: dict[int, tuple[float, dict]] = {}
        self._snapshot_locks = {months: asyncio.Lock() for months in (12, 24, 60)}
        self._sync_lock = threading.Lock()

    def _cache_free_series(self, rows: list[dict], definitions: dict, source: str, source_url: str,
        fresh_for_seconds: int = LOCAL_MACRO_TTL_SECONDS) -> int:
        """Keep free source observations in bounded process memory, not in maya_sawa_macro_observations.

        Each series is also copied to one row of maya_sawa_macro_cached_series so a restarted pod can
        serve it at once (restore_free_series_cache) instead of refetching against the daily budgets."""
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            grouped.setdefault(row["code"], []).append({"period": row["period"], "value": str(row["value"])})
        fetched_at = datetime.now(UTC).isoformat()
        entries = []
        for code, series_rows in grouped.items():
            series_rows.sort(key=lambda item: item["period"])
            entry = {
                "code": code, "name": definitions[code][0], "unit": definitions[code][1],
                "frequency": definitions[code][2], "source": source, "sourceUrl": source_url,
                "fetchedAt": fetched_at, "freshForSeconds": fresh_for_seconds, "history": series_rows,
            }
            _macro_local_cache.set(f"series:{code}", entry, FREE_SERIES_FALLBACK_SECONDS)
            entries.append(entry)
        try:
            market_macro_db.save_cached_series(entries)
        except Exception:
            logger.warning("Unable to save the restart copy of %s macro series", source)
        self._cache = {}
        return sum(len(items) for items in grouped.values())

    def restore_free_series_cache(self) -> int:
        """Reload the restart copy into process memory, keeping each series' original fetch time."""
        try:
            entries = market_macro_db.load_cached_series(max_age_days=FREE_SERIES_FALLBACK_SECONDS // 86400)
        except Exception:
            logger.warning("Unable to load the restart copy of macro series")
            return 0
        restored = 0
        for entry in entries:
            if entry.get("code") not in FREE_CACHE_CODES or _macro_local_cache.get(f"series:{entry['code']}"):
                continue
            age = (datetime.now(UTC) - datetime.fromisoformat(entry["fetchedAt"])).total_seconds()
            _macro_local_cache.set(f"series:{entry['code']}", entry, max(1, int(FREE_SERIES_FALLBACK_SECONDS - age)))
            restored += 1
        if restored:
            self._cache = {}
        return restored

    async def start(self):
        if not MACRO_ENABLED:
            logger.info("Macro data collection disabled by MACRO_ENABLED")
            return
        if self._task and not self._task.done():
            return
        restored = await asyncio.to_thread(self.restore_free_series_cache)
        logger.info("Restored %d cached macro series", restored)
        self._task = asyncio.create_task(self._run_loop(), name="market-macro-refresh")

    async def close(self):
        if self._task:
            self._task.cancel()
            try: await self._task
            except asyncio.CancelledError: pass
            self._task = None

    async def _run_loop(self):
        # Daily scheduled data collection; all replicas serialize on a PostgreSQL advisory lock.
        while True:
            try:
                await self.refresh()
                await beat("macro")
            except Exception:
                logger.exception("Macro scheduled refresh failed")
                await beat("macro", False)
            # Four refreshes daily; restarts reuse PostgreSQL (FRED_REFETCH_SECONDS).
            await asyncio.sleep(6 * 3600)

    async def refresh(self) -> dict:
        if not MACRO_ENABLED:
            return {"enabled": False, "reason": "disabled"}
        async with self._lock:
            return await asyncio.to_thread(self._refresh_sync)

    def _refresh_sync(self) -> dict:
        if not self._sync_lock.acquire(blocking=False):
            return {"enabled": True, "status": "already_running"}
        database_lock = None
        try:
            database_lock = market_macro_db.acquire_refresh_lock()
            if database_lock is None:
                return {"enabled": True, "status": "another_replica_or_database_unavailable"}
            output = {"enabled": True, "sources": {}}
            if FRED_KEY:
                # Calendar outages must not prevent the actual macro series from being
                # persisted. Each sync path records its own provider-call results.
                fred_result = {}
                for label, fetch in (("calendarEvents", self._fetch_fred_dates),
                                     ("rateObservations", self._fetch_fred_observations)):
                    try:
                        fred_result[label] = fetch()
                    except Exception as exc:
                        logger.warning("FRED %s refresh failed: %s", label, str(exc)[:80])
                        _record_run("FRED", "error", detail=f"{label}:{str(exc)[:60]}")
                output["sources"]["FRED"] = fred_result
            else:
                _record_run("FRED", "blocked", detail="missing_key")
                output["sources"]["FRED"] = "missing_key"
            if BLS_KEY:
                try: output["sources"]["BLS"] = self._fetch_bls()
                except Exception as exc:
                    logger.warning("BLS refresh failed: %s", str(exc)[:80]); _record_run("BLS", "error", detail=str(exc))
            else:
                _record_run("BLS", "blocked", detail="missing_key")
                output["sources"]["BLS"] = "missing_key"
            try: output["sources"]["FederalReserve"] = self._fetch_fed_calendar()
            except Exception as exc:
                logger.warning("Fed calendar refresh failed: %s", str(exc)[:80]); _record_run("FederalReserve", "error", detail=str(exc))
            for source_name, fetch in (("CBC", self._fetch_cbc_observations), ("CBCBorrowing", self._fetch_cbc_borrowing_rates), ("TaiwanCustoms", self._fetch_taiwan_trade),
                ("TPExGold", self._fetch_tpex_gold), ("YahooMarkets", self._fetch_yahoo_markets),
                ("CSPCapex", self._fetch_csp_capex), ("AIFinancing", self._fetch_ai_financing), ("TWSEMargin", self._fetch_twse_margin_maintenance), ("TWSEMarketTurnover", self._fetch_twse_turnover),
                ("TAIFEXRollSpread", self._fetch_tx_roll_spread), ("BISPolicyRates", self._fetch_policy_rates),
                ("DGBAS", self._fetch_dgbas_employment),
                ("DGBASPrices", self._fetch_taiwan_prices),
                ("WorldBank", self._fetch_world_bank_gold),
                ("UMichInflation", self._fetch_umich_inflation_expectations),
                ("PMI", self._fetch_pmi_series),
                ("TIER", self._fetch_tier_forecast), ("TAIFEXVix", self._fetch_tw_vix), ("CboeVixFutures", self._fetch_vix_futures),
                ("WorldMoney", self._fetch_world_money), ("BISCPI", self._fetch_asia_cpi), ("Population", self._fetch_population), ("FINRAMargin", self._fetch_finra_margin), ("BEAPrices", self._fetch_inflation_breadth), ("TWSEMarginCalls", self._fetch_twse_margin_calls), ("TWSEMarketPE", self._fetch_twse_market_pe),
                ("TreasuryDTS", self._fetch_treasury_dts)):
                try: output["sources"][source_name] = fetch()
                except Exception as exc:
                    logger.warning("%s refresh failed: %s", source_name, str(exc)[:80])
                    _record_run(source_name, "error", detail=str(exc)[:70])
            try: output["sources"]["FinanceCalendar"] = self._fetch_consensus_calendar()
            except Exception as exc:
                logger.warning("Consensus calendar refresh failed: %s", str(exc)[:80]); _record_run("FinanceCalendar", "error", detail=str(exc))
            market_macro_db.cleanup_fetch_runs(90)
            self._cache = {}
            return output
        finally:
            market_macro_db.release_refresh_lock(database_lock)
            self._sync_lock.release()

    def _fetch_bls(self) -> int:
        run_id = market_macro_db.reserve_source_call("BLS", daily_limit=BLS_DAILY_BUDGET)
        if run_id is None:
            raise RuntimeError("bls_daily_or_minute_budget_exhausted")
        codes = list(BLS_SERIES)
        body = {"seriesid": codes, "startyear": str(date.today().year - 6), "endyear": str(date.today().year), "registrationkey": BLS_KEY}
        try:
            status, raw = _request("https://api.bls.gov/publicAPI/v2/timeseries/data/", body)
            response = json.loads(raw)
            if response.get("status") != "REQUEST_SUCCEEDED":
                raise RuntimeError("bls_request_not_succeeded")
            rows = []
            for series in response.get("Results", {}).get("series", []):
                for item in series.get("data", []):
                    period = str(item.get("period", ""))
                    if not re.fullmatch(r"M(0[1-9]|1[0-2])", period): continue
                    footnotes = item.get("footnotes") or []
                    rows.append({"code": series["seriesID"], "period": f"{item['year']}-{period[1:]}",
                        "value": item["value"], "preliminary": any(note.get("code") == "P" for note in footnotes)})
            previous_employment = market_macro_db.latest_period("CES0000000001")
            previous_cpi = market_macro_db.latest_period("CUSR0000SA0")
            previous_ppi = market_macro_db.latest_period("WPUFD4")
            newest = {code: max((row["period"] for row in rows if row["code"] == code), default=None)
                for code in ("CES0000000001", "CUSR0000SA0", "WPUFD4")}
            with market_macro_db.sessions.begin() as session:
                for code, (name, unit, frequency) in BLS_SERIES.items():
                    session.merge(MacroSeries(code=code, name=name, unit=unit, frequency=frequency, source="BLS"))
            saved = market_macro_db.save_observations("BLS", rows)
            if previous_employment and newest["CES0000000001"] and newest["CES0000000001"] > previous_employment:
                market_macro_db.record_observed_release("employment", newest["CES0000000001"], "https://www.bls.gov/news.release/empsit.htm")
            if previous_cpi and newest["CUSR0000SA0"] and newest["CUSR0000SA0"] > previous_cpi:
                market_macro_db.record_observed_release("cpi", newest["CUSR0000SA0"], "https://www.bls.gov/news.release/cpi.htm")
            if previous_ppi and newest["WPUFD4"] and newest["WPUFD4"] > previous_ppi:
                market_macro_db.record_observed_release("ppi", newest["WPUFD4"], "https://www.bls.gov/news.release/ppi.htm")
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_fred_dates(self) -> int:
        # FRED authenticated API is the canonical calendar source. api_key never enters persisted URL/logs.
        count = 0
        failures = 0
        for release_id, (group, title) in FRED_RELEASES.items():
            if market_macro_db.succeeded_within("FRED", f"dates:{release_id}", FRED_REFETCH_SECONDS):
                continue  # already in PostgreSQL from this refresh window (e.g. the pod just restarted)
            run_id = market_macro_db.reserve_source_call("FRED", daily_limit=FRED_DAILY_BUDGET, minute_limit=60)
            if run_id is None:
                raise RuntimeError("fred_daily_or_minute_budget_exhausted")
            params = urllib.parse.urlencode({"release_id": release_id, "file_type": "json", "include_release_dates_with_no_data": "true",
                # Keep the response to the recent schedule window. A larger page
                # can stall from the production pod even though smaller pages work.
                "sort_order": "desc", "limit": "20", "offset": "0", "api_key": FRED_KEY})
            try:
                status, raw = _request(f"https://api.stlouisfed.org/fred/release/dates?{params}")
                payload = json.loads(raw)
                rows = payload.get("release_dates")
                if not isinstance(rows, list): raise RuntimeError("fred_response_invalid")
                # The keyed FRED API is authoritative for dates; its calendar HTML may enrich those
                # dates with a displayed release time (US Central). If that page fails, retain date-only.
                try:
                    release_times = self._fred_calendar_times(release_id)
                except Exception as exc:
                    logger.info("FRED release-time supplement unavailable for release %s: %s", release_id, str(exc)[:60])
                    release_times = {}
                events = []
                for item in rows:
                    try: scheduled = date.fromisoformat(item["date"])
                    except (KeyError, ValueError, TypeError): continue
                    if not date.today() - timedelta(days=7) <= scheduled <= date.today() + timedelta(days=90): continue
                    # Monthly release identity remains stable if the day is revised.
                    source_period = scheduled.isoformat() if release_id == "180" else scheduled.strftime("%Y-%m")
                    source_id = f"{release_id}:{source_period}"
                    local_time = release_times.get(scheduled)
                    events.append({"id": f"fred:{source_id}", "sourceId": source_id, "groupId": group,
                        "type": group, "title": title, "scheduledDate": scheduled,
                        "scheduledAt": local_time.astimezone(UTC) if local_time else None,
                        "timePrecision": "minute" if local_time else "date",
                        "scheduleVerification": "confirmed" if local_time else "date_only",
                        "sourceUrl": "https://fred.stlouisfed.org/releases/calendar"})
                saved = market_macro_db.save_events("FRED", events); count += saved
                market_macro_db.finish_source_call(run_id, "success", saved, detail=f"dates:{release_id}", http_status=status)
            except Exception as exc:
                market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
                failures += 1
                logger.warning("FRED release-date refresh failed for release %s: %s", release_id, str(exc)[:60])
        if failures == len(FRED_RELEASES):
            raise RuntimeError("fred_release_dates_all_failed")
        return count

    def _treasury_latest(self) -> dict[str, list[dict]]:
        """This year's Treasury par and real yield rows; any failure leaves FRED's own data untouched."""
        out: dict[str, list[dict]] = {}
        year = date.today().year
        for kind, columns in (("daily_treasury_yield_curve", TREASURY_PAR_COLUMNS), ("daily_treasury_real_yield_curve", TREASURY_REAL_COLUMNS)):
            try:
                url = TREASURY_CURVE_URL.format(year=year, kind=kind)
                _status, raw = _request_free_cached(f"treasury:{kind}:{year}", url, ttl_seconds=3600, extra_headers=BROWSER_AGENT)
                out.update(treasury_curve_rows(raw, columns))
            except Exception as exc:
                logger.warning("Treasury %s unavailable: %s", kind, str(exc)[:60])
        return out

    def _fetch_fred_observations(self) -> int:
        count = 0
        if market_macro_db.sessions:
            with market_macro_db.sessions.begin() as session:
                for code in FRED_PERSISTED:
                    name, unit, frequency = FRED_SERIES[code]
                    session.merge(MacroSeries(code=code, name=name, unit=unit, frequency=frequency, source="FRED"))
        failures = 0
        attempted = 0
        treasury = self._treasury_latest()
        cache = {code: _macro_local_cache.get(f"series:{code}") if code in FREE_CACHE_CODES else None for code in FRED_SERIES}
        # Persisted series already have rows in PostgreSQL, so they never jump ahead of a series with no data at all.
        for code in fred_fetch_order(list(FRED_SERIES),
                {**{code: "" for code in FRED_PERSISTED}, **{code: entry["fetchedAt"] for code, entry in cache.items() if entry}}):
            # Weekly/monthly/quarterly series change at most once a day; refetching them every 6 hours would
            # spend the FRED budget for nothing. Daily series and persisted series refresh every run.
            cached = cache[code]
            if cached and FRED_SERIES[code][2] != "daily" and \
                    (datetime.now(UTC) - datetime.fromisoformat(cached["fetchedAt"])).total_seconds() < 24 * 3600:
                continue
            window = FRED_REFETCH_SECONDS if FRED_SERIES[code][2] == "daily" else 24 * 3600
            if market_macro_db.succeeded_within("FRED", f"series:{code}", window):
                continue  # PostgreSQL already has it; a restart must not refetch
            attempted += 1
            run_id = market_macro_db.reserve_source_call("FRED", daily_limit=FRED_DAILY_BUDGET, minute_limit=60)
            if run_id is None: raise RuntimeError("fred_daily_or_minute_budget_exhausted")
            params = urllib.parse.urlencode({"series_id": code, "file_type": "json",
                "observation_start": fred_observation_start(code, FRED_SERIES[code][2], date.today()),
                "sort_order": "asc", "limit": "10000", "api_key": FRED_KEY})
            if FRED_SERIES[code][2] == "monthly":
                params += "&" + urllib.parse.urlencode({"frequency": "m", "aggregation_method": "eop"})
            try:
                status, raw = _request(f"https://api.stlouisfed.org/fred/series/observations?{params}")
                payload = json.loads(raw)
                observations = payload.get("observations")
                if not isinstance(observations, list): raise RuntimeError("fred_observation_response_invalid")
                rows = fred_observation_rows(code, observations, FRED_SERIES[code][2], FRED_SCALE.get(code, 1))
                if code in treasury:
                    rows = merge_newer_rows(rows, treasury[code])
                if code in FREE_CACHE_CODES:
                    # Low-frequency series are refetched daily, so they count as stale only after two missed days.
                    saved = self._cache_free_series(rows, FRED_SERIES, FRED_SOURCE_LABELS.get(code, "FRED"),
                        f"https://fred.stlouisfed.org/series/{code}",
                        fresh_for_seconds=12 * 3600 if FRED_SERIES[code][2] == "daily" else 48 * 3600)
                else:
                    saved = market_macro_db.save_observations("FRED", rows)
                count += saved
                market_macro_db.finish_source_call(run_id, "success", saved, detail=f"series:{code}", http_status=status)
            except Exception as exc:
                market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
                failures += 1
                logger.warning("FRED observation refresh failed for %s: %s", code, str(exc)[:60])
        if attempted and failures == attempted:
            raise RuntimeError("fred_observations_all_failed")
        histories = [(_macro_local_cache.get(f"series:{code}") or {}).get("history") or []
            for code in ("WALCL", "WTREGEN", "RRPONTSYD")]
        if all(histories):
            count += self._cache_free_series(net_liquidity_rows(*histories), DERIVED_SERIES, "FRED (derived)",
                "https://fred.stlouisfed.org/series/WALCL", fresh_for_seconds=48 * 3600)
        return count

    def _fetch_treasury_dts(self) -> int:
        """Daily TGA from the Daily Treasury Statement (free, no key), then daily net liquidity from it.

        Runs after FRED in the refresh so WALCL and ON RRP are already cached. Skipped when fetched within five hours."""
        if _fetched_within("TGA_DAILY", 5 * 3600):
            return 0
        run_id = market_macro_db.reserve_source_call("TreasuryDTS", daily_limit=8, minute_limit=2)
        if run_id is None: raise RuntimeError("treasury_dts_daily_budget_exhausted")
        try:
            query = urllib.parse.urlencode({
                "filter": f"record_date:gte:{LONG_HISTORY_START}-01,account_type:eq:{DTS_TGA_ACCOUNT}",
                "fields": "record_date,account_type,open_today_bal", "sort": "record_date", "page[size]": "10000"})
            url = f"https://api.fiscaldata.treasury.gov/services/api/fiscal_service/v1/accounting/dts/operating_cash_balance?{query}"
            status, raw = _request_free_cached("treasury:dts:tga", url, ttl_seconds=4 * 3600)
            rows = parse_dts_tga(json.loads(raw))
            if not rows: raise RuntimeError("treasury_dts_empty")
            saved = self._cache_free_series(rows, TREASURY_DTS_SERIES, "U.S. Treasury Daily Treasury Statement",
                "https://fiscaldata.treasury.gov/datasets/daily-treasury-statement/", fresh_for_seconds=48 * 3600)
            walcl, rrp = ((_macro_local_cache.get(f"series:{code}") or {}).get("history") or [] for code in ("WALCL", "RRPONTSYD"))
            derived = daily_net_liquidity_rows(walcl, rows, rrp)
            if derived:
                saved += self._cache_free_series(derived, DERIVED_SERIES, "U.S. Treasury DTS and FRED (derived)",
                    "https://fiscaldata.treasury.gov/datasets/daily-treasury-statement/", fresh_for_seconds=48 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_asia_cpi(self) -> int:
        cached = [_macro_local_cache.get(f'series:{code}') for code in ASIA_CPI_SERIES]
        if all(item and (datetime.now(UTC) - datetime.fromisoformat(item['fetchedAt'])).total_seconds() < 24 * 3600 for item in cached):
            return 0
        run_id = market_macro_db.reserve_source_call('BISCPI', daily_limit=8, minute_limit=2)
        if run_id is None: raise RuntimeError('bis_cpi_daily_budget_exhausted')
        try:
            url = 'https://stats.bis.org/api/v2/data/dataflow/BIS/WS_LONG_CPI/1.0/M.JP+KR.628?format=csv&startPeriod=' + LONG_HISTORY_START[:7]
            status, raw = _request_free_cached('bis:asia-cpi', url, ttl_seconds=12 * 3600)
            rows = parse_bis_cpi_csv(raw)
            if {row['code'] for row in rows} != set(ASIA_CPI_SERIES): raise RuntimeError('bis_cpi_response_incomplete')
            saved = self._cache_free_series(rows, ASIA_CPI_SERIES, 'BIS (national statistical sources)',
                'https://data.bis.org/topics/CPI', fresh_for_seconds=48 * 3600)
            market_macro_db.finish_source_call(run_id, 'success', saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, 'error', detail=str(exc))
            raise

    def _fetch_world_money(self) -> int:
        """Cache euro-area (ECB), Japan (BoJ) and Taiwan (CBC) money supply; FRED's OECD copies stopped in 2023."""
        run_id = market_macro_db.reserve_source_call("WorldMoney", daily_limit=12, minute_limit=3)
        if run_id is None: raise RuntimeError("world_money_daily_budget_exhausted")
        start_year = LONG_HISTORY_START[:4]
        sources = (
            ("ECB", "https://data-api.ecb.europa.eu/service/data/BSI/M.U2.Y.V.M20.X.I.U2.2300.Z01.E"
                f"?format=csvdata&detail=dataonly&startPeriod={start_year}-01",
                lambda raw: parse_ecb_csv(raw, "EZ_M2_INDEX"), "https://data.ecb.europa.eu/data/datasets/BSI"),
            ("BoJ", "https://www.stat-search.boj.or.jp/api/v1/getDataCode?format=json&lang=en&db=MD02"
                f"&code=MAM1NAM2M2MO&startDate={start_year}01",
                lambda raw: parse_boj_series(json.loads(raw), "MAM1NAM2M2MO", "JP_M2", scale=1 / 10000),
                "https://www.stat-search.boj.or.jp/"),
            ("CBC", "https://cpx.cbc.gov.tw/API/DataAPI/Get?FileName=EF15M01",
                lambda raw: [row for row in parse_cbc_money_stock(json.loads(raw)) if row["period"] >= f"{start_year}-01"],
                "https://cpx.cbc.gov.tw/Data/ExportToAPIInfo"),
        )
        saved, failures, status = 0, [], None
        for source, url, parse, source_url in sources:
            try:
                status, raw = _request_free_cached(f"world-money:{source}", url, ttl_seconds=12 * 3600)
                rows = parse(raw)
                if not rows:
                    raise RuntimeError("empty")
                saved += self._cache_free_series(rows, WORLD_MONEY_SERIES, source, source_url, fresh_for_seconds=48 * 3600)
            except Exception as exc:
                failures.append(f"{source}:{str(exc)[:30]}")
        if len(failures) == len(sources):
            market_macro_db.finish_source_call(run_id, "error", detail=";".join(failures))
            raise RuntimeError("world_money_all_sources_failed")
        market_macro_db.finish_source_call(run_id, "success", saved, detail=";".join(failures), http_status=status)
        return saved

    def _fetch_cbc_overnight_updates(self, history: list[dict]) -> list[dict]:
        """Bridge the CBC bulk export's publication lag with its daily table."""
        latest = max((row["period"] for row in history), default="")
        code = "TW_INTERBANK_OVERNIGHT"
        cached = _macro_local_cache.get(f"series:{code}") or {}
        updates = {}
        for page in range(1, 4):
            url = f"https://www.cbc.gov.tw/tw/lp-641-1-{page}-20.html"
            try:
                _, raw = _request_free_cached(f"cbc:overnight-daily:{page}", url)
                records = re.findall(
                    r"<tr[^>]*>\s*<td[^>]*>\s*<span>\s*(\d{4}/\d{2}/\d{2})\s*</span>\s*</td>"
                    r"\s*<td[^>]*>\s*<span>\s*([\d.]+|-)\s*</span>\s*</td>\s*</tr>",
                    raw.decode("utf-8-sig"),
                )
                if not records:
                    raise ValueError("CBC overnight table returned no rows")
            except Exception:
                logger.warning("CBC overnight daily page %s unavailable", page, exc_info=True)
                break
            for day, value in records:
                period = day.replace("/", "-")
                if period > latest and re.fullmatch(r"\d+(?:\.\d+)?", value):
                    updates.setdefault(period, {"code": code, "period": period, "value": value})
            if min(day.replace("/", "-") for day, _ in records) <= latest:
                break
        else:
            logger.warning("CBC overnight daily pages did not reach bulk export date %s", latest)
        for row in cached.get("history", []):
            if row["period"] > latest:
                updates.setdefault(row["period"], {**row, "code": code})
        return [updates[period] for period in sorted(updates)]

    def _fetch_cbc_borrowing_rates(self) -> int:
        """Refresh bank new-loan rates and interbank overnight rates every 12 hours."""
        if _fetched_within("TW_BANK_LOAN_RATE", 12 * 3600):
            return 0
        rows = []
        for file_name, parse in (("EH45m01", parse_cbc_lending_rates),
                                 ("EG37D01", lambda payload: parse_cbc_interbank_overnight(payload, since=f"{LONG_HISTORY_START}-01"))):
            run_id = market_macro_db.reserve_source_call("CBC", daily_limit=24, minute_limit=5)
            if run_id is None: raise RuntimeError("cbc_daily_budget_exhausted")
            try:
                status, raw = _request_free_cached(f"cbc:{file_name}", f"https://cpx.cbc.gov.tw/API/DataAPI/Get?FileName={file_name}")
                parsed = parse(json.loads(raw.decode("utf-8-sig") if isinstance(raw, bytes) else raw))
                market_macro_db.finish_source_call(run_id, "success", len(parsed), http_status=status)
                rows += parsed
            except Exception as exc:
                market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
                raise
        history = [row for row in rows if row["code"] == "TW_INTERBANK_OVERNIGHT"]
        rows.extend(self._fetch_cbc_overnight_updates(history))
        return self._cache_free_series(rows, CBC_BORROWING_SERIES, "CBC", "https://cpx.cbc.gov.tw/Data/ExportToAPIInfo")

    def _fetch_cbc_observations(self) -> int:
        """Persist official CBC policy-rate history and daily interbank USD/TWD history."""
        rows = []
        # CBC publishes the policy-rate history as [date, rediscount, secured loan, short-term loan].
        run_id = market_macro_db.reserve_source_call("CBC", daily_limit=24, minute_limit=5)
        if run_id is None: raise RuntimeError("cbc_daily_budget_exhausted")
        try:
            status, raw = _request_free_cached("cbc:EG28D01", "https://cpx.cbc.gov.tw/API/DataAPI/Get?FileName=EG28D01")
            payload = json.loads(raw)
            rows = []
            for item in payload.get("data", {}).get("dataSets", []):
                if len(item) < 4 or not re.fullmatch(r"\d{8}", str(item[0])): continue
                period = f"{item[0][:4]}-{item[0][4:6]}-{item[0][6:8]}"
                for code, index in (("CBC_REDISCOUNT", 1), ("CBC_SECURED_LOAN", 2), ("CBC_SHORT_TERM_LOAN", 3)):
                    if item[index] not in (None, "", "-"):
                        rows.append({"code": code, "period": period, "value": item[index]})
            policy_rows = rows
            market_macro_db.finish_source_call(run_id, "success", len(rows), http_status=status)
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

        # Official open data API, sourced by CBC from Taipei Forex Inc.; only retain recent history.
        run_id = market_macro_db.reserve_source_call("CBC", daily_limit=24, minute_limit=5)
        if run_id is None: raise RuntimeError("cbc_daily_budget_exhausted")
        try:
            status, raw = _request_free_cached("cbc:FTDOpenData_Day", "https://cpx.cbc.gov.tw/api/OpenData/FTDOpenData_Day")
            payload = json.loads(raw)
            fx_rows = []
            cutoff = date.today() - timedelta(days=365 * 6)
            for item in payload if isinstance(payload, list) else []:
                raw_date = str(item.get("\u65e5\u671f", ""))
                try: observation_date = datetime.strptime(raw_date, "%Y%m%d").date()
                except ValueError: continue
                if observation_date < cutoff: continue
                value = item.get("NTD_USD")
                if value in (None, "", "-"): continue
                fx_rows.append({"code": "CBC_USD_TWD", "period": observation_date.isoformat(), "value": value})
            market_macro_db.finish_source_call(run_id, "success", len(fx_rows), http_status=status)
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise
        return self._cache_free_series(policy_rows + fx_rows, {**CBC_SERIES, "CBC_USD_TWD": TAIWAN_SERIES["CBC_USD_TWD"]},
            "CBC", "https://cpx.cbc.gov.tw/Data/ExportToAPIInfo")

    def _fetch_taiwan_trade(self) -> int:
        """Persist Taiwan's free monthly Customs exports/imports CSV, including revisions."""
        run_id = market_macro_db.reserve_source_call("TaiwanCustoms", daily_limit=4, minute_limit=2)
        if run_id is None: raise RuntimeError("customs_daily_budget_exhausted")
        try:
            status, raw = _request_free_cached("customs:6053", "https://opendata.customs.gov.tw/data/6053/csv.csv")
            import csv
            import io
            rows = []
            export_field = "\u51fa\u53e3\u7e3d\u503c(\u65b0\u81fa\u5e63\u5343\u5143)"
            import_field = "\u9032\u53e3\u7e3d\u503c(\u65b0\u81fa\u5e63\u5343\u5143)"
            for item in csv.DictReader(io.StringIO(raw.decode("utf-8-sig"))):
                year = re.sub(r"\D", "", item.get("\u5e74\u5ea6", ""))
                month = re.sub(r"\D", "", item.get("\u6708\u4efd", ""))
                if len(year) != 3 or not month: continue
                period = f"{int(year) + 1911:04d}-{int(month):02d}"
                for code, field in (("TW_EXPORTS", export_field), ("TW_IMPORTS", import_field)):
                    value = re.sub(r"[^0-9.-]", "", item.get(field, ""))
                    if value: rows.append({"code": code, "period": period, "value": value})
            saved = self._cache_free_series(rows, TAIWAN_SERIES, "TaiwanCustoms", "https://data.gov.tw/dataset/6053")
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_tpex_gold(self) -> int:
        """Persist the free daily TPEx Taiwan-bank gold spot quote (TWD per tael)."""
        run_id = market_macro_db.reserve_source_call("TPEx", daily_limit=24, minute_limit=5)
        if run_id is None: raise RuntimeError("tpex_gold_daily_budget_exhausted")
        try:
            status, raw = _request_free_cached("tpex:gold_latest", "https://www.tpex.org.tw/openapi/v1/tpex_gold_latest")
            payload = json.loads(raw)
            rows = []
            for item in payload if isinstance(payload, list) else []:
                raw_date = str(item.get("Date", ""))
                try:
                    if len(raw_date) == 7:
                        observation_date = date(int(raw_date[:3]) + 1911, int(raw_date[3:5]), int(raw_date[5:7]))
                    else:
                        observation_date = datetime.strptime(raw_date, "%Y%m%d").date()
                except ValueError: continue
                value = item.get("TradingAvg.") or item.get("TradingLatestTradingInfo.LatestPrice")
                if value in (None, "", "-"): continue
                rows.append({"code": "TPEx_GOLD_TWD", "period": observation_date.isoformat(), "value": value})
            saved = self._cache_free_series(rows, TPEX_SERIES, "TPEx", "https://www.tpex.org.tw/openapi/")
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _yahoo_or_fred(self, code: str, symbol: str) -> tuple[list[dict], str, str, int | None]:
        """(rows, source, url, status). When Yahoo fails, FRED's copy of the same series extends what is stored."""
        try:
            url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(symbol)}?range=10y&interval=1d"
            status, raw = _request_free_cached(f"yahoo:{symbol}:10y", url, ttl_seconds=6 * 3600, extra_headers=BROWSER_AGENT)
            result = (json.loads(raw).get("chart", {}).get("result") or [{}])[0]
            zone = ZoneInfo(result.get("meta", {}).get("exchangeTimezoneName") or "America/New_York")
            closes = ((result.get("indicators", {}).get("quote") or [{}])[0]).get("close") or []
            rows = [{"code": code, "period": datetime.fromtimestamp(stamp, zone).date().isoformat(), "value": round(close, 2)}
                for stamp, close in zip(result.get("timestamp") or [], closes) if close]
            if not rows: raise RuntimeError("yahoo_no_rows")
            return rows, "Yahoo Finance", f"https://finance.yahoo.com/quote/{urllib.parse.quote(symbol)}/", status
        except Exception:
            backup = YAHOO_FRED_BACKUP.get(code)
            if not backup or not FRED_KEY: raise
            run_id = market_macro_db.reserve_source_call("FRED", daily_limit=FRED_DAILY_BUDGET, minute_limit=60)
            if run_id is None: raise
            try:
                params = urllib.parse.urlencode({"series_id": backup, "file_type": "json", "sort_order": "asc", "limit": "10000",
                    "observation_start": date.today().replace(year=date.today().year - 9, day=1).isoformat(), "api_key": FRED_KEY})
                status, raw = _request(f"https://api.stlouisfed.org/fred/series/observations?{params}")
                rows = fred_observation_rows(code, json.loads(raw).get("observations") or [], "daily")
                if not rows: raise RuntimeError("fred_no_rows")
                market_macro_db.finish_source_call(run_id, "success", len(rows), detail=f"backup:{backup}", http_status=status)
            except Exception as exc:
                market_macro_db.finish_source_call(run_id, "error", detail=type(exc).__name__)
                raise RuntimeError("yahoo_and_fred_failed") from None  # the FRED URL carries the key
            days = {row["period"]: {**row, "code": code} for row in (_macro_local_cache.get(f"series:{code}") or {}).get("history") or []}
            days.update({row["period"]: row for row in rows if row["period"] not in days})
            return list(days.values()), "FRED (Yahoo backup)", f"https://fred.stlouisfed.org/series/{backup}", status

    def _fetch_yahoo_markets(self) -> int:
        """Cache ten years of daily closes per Yahoo symbol; one failing symbol does not drop the others.

        Symbols whose series was fetched within the last five hours are skipped, so a pod restarted by a deploy
        (which restores the cache, then refreshes) spends no budget; the six-hourly loop still refetches them."""
        due = {code: symbol for code, symbol in YAHOO_SYMBOLS.items() if not _fetched_within(code, 5 * 3600)}
        if not due: return 0
        run_id = market_macro_db.reserve_source_call("Yahoo", daily_limit=12, minute_limit=2)
        if run_id is None: raise RuntimeError("yahoo_daily_budget_exhausted")
        saved, failures, status = 0, [], None
        for code, symbol in due.items():
            try:
                rows, source, source_url, status = self._yahoo_or_fred(code, symbol)
                if code in YAHOO_BIAS_INDICES:
                    from maya_sawa.services.taiex_bias import bias_series
                    closes_by_date = {row["period"]: float(row["value"]) for row in rows}
                    bias_rows = [
                        {"code": f"{code}_BIAS_{window}", "period": period, "value": value}
                        for window in YAHOO_BIAS_WINDOWS
                        for period, value in bias_series(closes_by_date, window).items()
                    ]
                    saved += self._cache_free_series(bias_rows, YAHOO_BIAS_SERIES, f"{source} {symbol} (computed)", source_url)
                saved += self._cache_free_series(rows, YAHOO_SERIES, source, source_url)
            except Exception as exc:
                failures.append(f"{code}:{str(exc)[:30]}")
        if len(failures) == len(due):
            market_macro_db.finish_source_call(run_id, "error", detail=";".join(failures))
            raise RuntimeError("yahoo_all_symbols_failed")
        market_macro_db.finish_source_call(run_id, "success", saved, detail=";".join(failures), http_status=status)
        return saved

    def _fetch_twse_margin_maintenance(self, today: date | None = None, max_days: int = 60) -> int:
        """Backfill the daily ratio one trading day at a time, newest first: two TWSE requests per day, at most
        max_days days per refresh (four refreshes a day fill a year in about a week). Stored days are not refetched."""
        run_id = market_macro_db.reserve_source_call("TWSE", daily_limit=8, minute_limit=2)
        if run_id is None: raise RuntimeError("twse_daily_budget_exhausted")
        # The same MI_MARGN response also gives the margin loan balance (TW_MARGIN_BALANCE, since 2026-10-29).
        # A day is due while either series lacks it; prices are fetched only when the ratio is missing.
        stored = lambda code: {row["period"]: row["value"] for row in (_macro_local_cache.get(f"series:{code}") or {}).get("history") or []}
        history, balances = stored("TW_MARGIN_MAINTENANCE"), stored("TW_MARGIN_BALANCE")
        day, attempts, added, status = today or datetime.now(ZoneInfo("Asia/Taipei")).date(), 0, 0, None
        try:
            while attempts < max_days and day > date.today() - timedelta(days=365 * 3 + 30):
                iso = day.isoformat()
                if day.weekday() < 5 and (iso not in history or iso not in balances):
                    attempts += 1
                    compact = day.strftime("%Y%m%d")
                    try:
                        status, raw_margin = _request_free_cached(f"twse:margin:{compact}", TWSE_MARGIN_URL.format(day=compact))
                        time.sleep(1)                     # TWSE throttles bursts
                        margin = json.loads(raw_margin)
                        balance = margin_loan_balance(margin)
                    except Exception:
                        # FinMind has the balance only; the maintenance ratio waits for TWSE.
                        from .chip_fallback import margin_balance_yi
                        balance, margin = margin_balance_yi(day), None
                        if balance is None:
                            raise
                    if balance is not None:               # None: holiday, so no price table either
                        balances[iso] = f"{balance:.2f}"
                        added += 1
                        if margin is not None and iso not in history:
                            status, prices = _request_free_cached(f"twse:prices:{compact}", TWSE_PRICE_URL.format(day=compact))
                            time.sleep(1)
                            result = margin_maintenance(margin, json.loads(prices))
                            if result:
                                history[iso] = f"{result['ratio']:.2f}"
                day -= timedelta(days=1)
            if added:
                rows = [{"code": code, "period": period, "value": value}
                    for code, series in (("TW_MARGIN_MAINTENANCE", history), ("TW_MARGIN_BALANCE", balances)) for period, value in sorted(series.items())]
                self._cache_free_series(rows, TWSE_MARGIN_SERIES, "TWSE (computed: MI_MARGN, MI_INDEX)",
                                        "https://www.twse.com.tw/zh/trading/margin/mi-margn.html")
            market_macro_db.finish_source_call(run_id, "success", added, http_status=status)
            return added
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_twse_turnover(self, today: date | None = None, months: int = 49) -> int:
        """Daily listed-market trading value, one FMTQIK request per month: the current month every run (it is
        still filling in), earlier months only while they have no stored day. Skipped within five hours of a fetch."""
        code = "TW_MARKET_TURNOVER"
        if _fetched_within(code, 5 * 3600): return 0
        run_id = market_macro_db.reserve_source_call("TWSETurnover", daily_limit=8, minute_limit=2)
        if run_id is None: raise RuntimeError("twse_turnover_daily_budget_exhausted")
        stored = {name: {row["period"]: row["value"] for row in (_macro_local_cache.get(f"series:{name}") or {}).get("history") or []}
                  for name in TWSE_TURNOVER_SERIES}
        parsers = {"TW_MARKET_TURNOVER": twse_turnover_rows, "TW_TAIEX": twse_taiex_rows}
        month, status = (today or datetime.now(ZoneInfo("Asia/Taipei")).date()).replace(day=1), None
        try:
            for index in range(months):
                prefix = month.strftime("%Y-%m")
                if index == 0 or any(not any(period.startswith(prefix) for period in history) for history in stored.values()):
                    compact = month.strftime("%Y%m%d")
                    status, raw = _request_free_cached(f"twse:turnover:{compact}", TWSE_TURNOVER_URL.format(day=compact))
                    time.sleep(1)                         # TWSE throttles bursts
                    payload = json.loads(raw)
                    for name, parse in parsers.items():
                        stored[name].update({row["period"]: row["value"] for row in parse(payload)})
                month = (month - timedelta(days=1)).replace(day=1)
            rows = [{"code": name, "period": period, "value": value}
                    for name, history in stored.items() for period, value in sorted(history.items())]
            saved = self._cache_free_series(rows, TWSE_TURNOVER_SERIES, "TWSE FMTQIK",
                                            "https://www.twse.com.tw/zh/trading/historical/fmtqik.html") if rows else 0
            from maya_sawa.services.taiex_bias import BIAS_WINDOWS, bias_series
            closes = {period: float(value) for period, value in stored["TW_TAIEX"].items()}
            bias_rows = [{"code": BIAS_WINDOWS[window], "period": period, "value": value}
                         for window in BIAS_WINDOWS for period, value in sorted(bias_series(closes, window).items())]
            if bias_rows: saved += self._cache_free_series(bias_rows, TAIEX_BIAS_SERIES, "TWSE FMTQIK (computed)",
                                                           "https://www.twse.com.tw/zh/trading/historical/fmtqik.html")
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_tx_roll_spread(self, today: date | None = None) -> int:
        """TX calendar spread and its excess over fair carry, from one request to TAIFEX's open data. That holds the latest
        trading day only, so it is added to what is stored; a failure rests six hours. Other inputs: CBC rediscount rate (cached CBC series), shares issued
        (open data), the index divisor (latest MI_INDEX), and cash dividends (TWT49U past, TWT48U announced)."""
        from maya_sawa.services import futures_roll, market_history_collector
        if _fetched_within("TX_ROLL_EXCESS_SPREAD", 5 * 3600): return 0
        if market_macro_db.failed_within("TAIFEXRoll", 6 * 3600): return 0
        rates = sorted((row["period"], float(row["value"])) for row in
                       (_macro_local_cache.get("series:CBC_REDISCOUNT") or {}).get("history") or [])
        if not rates: raise RuntimeError("cbc_rediscount_rate_missing")
        run_id = market_macro_db.reserve_source_call("TAIFEXRoll", daily_limit=8, minute_limit=2)
        if run_id is None: raise RuntimeError("taifex_roll_daily_budget_exhausted")
        today = today or datetime.now(ZoneInfo("Asia/Taipei")).date()
        stored = {code: {row["period"]: row["value"] for row in (_macro_local_cache.get(f"series:{code}") or {}).get("history") or []}
                  for code in TX_ROLL_SERIES}
        contracts = tx_contract_settlements()
        status = None
        try:
            settlements = futures_roll.parse_open_settlements(market_history_collector._taifex_open_data("DailyMarketReportFut"))
            if not settlements: raise ValueError("tx_settlements_not_found")
            status, raw = _request_free_cached("twse:shares", TWSE_SHARES_URL, ttl_seconds=24 * 3600)
            shares = futures_roll.parse_shares(json.loads(raw))
            divisor = None
            for back in range(7):                     # latest trading day with a closing table
                compact = (today - timedelta(days=back)).strftime("%Y%m%d")
                _, prices = _request_free_cached(f"twse:prices:{compact}", TWSE_PRICE_URL.format(day=compact))
                divisor = futures_roll.index_divisor(json.loads(prices), shares)
                if divisor: break
            if not divisor: raise RuntimeError("taiex_divisor_unavailable")
            first = min(settlements, default=today)
            _, past = _request_free_cached(f"twse:dividends:{first:%Y%m}",
                TWSE_PAST_DIVIDENDS_URL.format(start=first.replace(day=1).strftime("%Y%m%d"), end=today.strftime("%Y%m%d")),
                ttl_seconds=12 * 3600)
            _, upcoming = _request_free_cached("twse:dividends:upcoming", TWSE_UPCOMING_DIVIDENDS_URL, ttl_seconds=12 * 3600)
            dividends = futures_roll.parse_past_dividends(json.loads(past)) + futures_roll.parse_upcoming_dividends(json.loads(upcoming))
            rate_on = lambda day: next((value for period, value in reversed(rates) if period <= day.isoformat()), None)
            for row in futures_roll.roll_rows(settlements, dividends, shares, divisor, rate_on):
                stored["TX_CALENDAR_SPREAD"][row["period"]] = f"{row['spread']:.2f}"
                stored["TX_ROLL_EXCESS_SPREAD"][row["period"]] = f"{row['excess']:.2f}"
            contracts.update({day.isoformat(): prices for day, prices in settlements.items()})
            _save_tx_contract_settlements(contracts)
            rows = [{"code": code, "period": period, "value": value}
                    for code, history in stored.items() for period, value in sorted(history.items())]
            saved = self._cache_free_series(rows, TX_ROLL_SERIES, "TAIFEX, TWSE (computed)",
                                            "https://www.taifex.com.tw/cht/3/futDailyMarketReport") if rows else 0
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_policy_rates(self, today: date | None = None) -> int:
        """Four years of daily policy rates: BIS for the U.S., euro area, Japan and Korea (it lags about a week), and
        Taiwan's CBC rediscount rate carried to every weekday from the cached CBC series. Skipped within 12 hours."""
        if all(_fetched_within(code, 12 * 3600) for code in BIS_POLICY_AREAS.values()): return 0
        run_id = market_macro_db.reserve_source_call("BISPolicy", daily_limit=4, minute_limit=2)
        if run_id is None: raise RuntimeError("bis_policy_daily_budget_exhausted")
        today = today or datetime.now(ZoneInfo("Asia/Taipei")).date()
        start = today - timedelta(days=365 * 4)   # 2026-11-20: was 730; the weekly integrity scan wants 3 full years
        try:
            status, raw = _request_free_cached(f"bis:cbpol:{start:%Y-%m}", BIS_POLICY_URL.format(start=start.isoformat()),
                                               ttl_seconds=12 * 3600)
            rows = parse_bis_policy_rates(raw)
            if {row["code"] for row in rows} != set(BIS_POLICY_AREAS.values()): raise RuntimeError("bis_policy_response_incomplete")
            cbc = (_macro_local_cache.get("series:CBC_REDISCOUNT") or {}).get("history") or []
            rows += carry_forward_weekdays("POLICY_RATE_TW", cbc, start, today)
            saved = self._cache_free_series(rows, POLICY_RATE_SERIES, "BIS (central bank policy rates); CBC",
                                            "https://data.bis.org/topics/CBPOL", fresh_for_seconds=48 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_dgbas_employment(self) -> int:
        """Cache free DGBAS employment/unemployment totals; the API is monthly and anonymous."""
        if all(_fetched_within(code, 12 * 3600) for code in ("TW_EMPLOYED", "TW_UNEMPLOYED")): return 0
        run_id = market_macro_db.reserve_source_call("DGBAS", daily_limit=24, minute_limit=5)
        if run_id is None: raise RuntimeError("dgbas_daily_budget_exhausted")
        try:
            today = date.today()
            end_year, end_month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
            start_year, start_month = end_year - 4, end_month + 1   # 2026-11-20: 4 years, so 3 full years always show
            if start_month > 12:
                start_year, start_month = start_year + 1, 1
            start_period = f"{start_year}-M{start_month}"
            end_period = f"{end_year}-M{end_month}"
            rows = []
            saved_http_status = None
            for code, stat_id in (("TW_EMPLOYED", "1"), ("TW_UNEMPLOYED", "2")):
                path = f"A040101020/{stat_id}.1.1.M"
                query = urllib.parse.urlencode({"startTime": start_period, "endTime": end_period})
                url = f"https://nstatdb.dgbas.gov.tw/dgbasAll/webMain.aspx?sdmx/{path}&{query}"
                status, raw = _request_free_cached(f"dgbas:{code}:{start_period}:{end_period}", url)
                saved_http_status = status
                payload = json.loads(raw)
                data = payload.get("data", {})
                data_set = (data.get("dataSets") or [{}])[0]
                periods = data.get("structure", {}).get("dimensions", {}).get("observation", [{}])[0].get("values", [])
                series = next(iter(data_set.get("series", {}).values()), {})
                for period_index, values in series.get("observations", {}).items():
                    index = int(period_index)
                    # DGBAS fills months not yet published with 0; a population count is never 0.
                    if index >= len(periods) or not values or values[0] in (None, "") or float(values[0]) == 0:
                        continue
                    period = str(periods[index].get("id", ""))
                    match = re.fullmatch(r"(\d{4})-M(\d{1,2})", period)
                    if match:
                        rows.append({"code": code, "period": f"{match.group(1)}-{int(match.group(2)):02d}", "value": values[0]})
            # DGBAS defines the unemployment rate as unemployed / labour force (employed + unemployed).
            counts: dict[str, dict[str, float]] = {}
            for row in rows:
                counts.setdefault(row["period"], {})[row["code"]] = float(row["value"])
            for period, pair in sorted(counts.items()):
                employed, unemployed = pair.get("TW_EMPLOYED"), pair.get("TW_UNEMPLOYED")
                if employed and unemployed:
                    rows.append({"code": "TW_UNEMPLOYMENT_RATE", "period": period, "value": round(unemployed / (employed + unemployed) * 100, 2)})
            saved = self._cache_free_series(rows, DGBAS_SERIES, "DGBAS", "https://nstatdb.dgbas.gov.tw/dgbasAll/")
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=saved_http_status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_taiwan_prices(self) -> int:
        """Cache Taiwan's official CPI and PPI general indices from DGBAS, in process memory only."""
        if all(_fetched_within(code, 12 * 3600) for code in ("TW_CPI", "TW_PPI")): return 0
        run_id = market_macro_db.reserve_source_call("DGBASPrices", daily_limit=12, minute_limit=3)
        if run_id is None: raise RuntimeError("dgbas_prices_daily_budget_exhausted")
        try:
            today = date.today()
            end_year, end_month = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
            start_period = f"{end_year - 6}-M{end_month}"
            end_period = f"{end_year}-M{end_month}"
            query = urllib.parse.urlencode({"startTime": start_period, "endTime": end_period})
            rows = []
            status = None
            for code, table in (("TW_CPI", "A030101015"), ("TW_PPI", "A030701015")):
                url = f"https://nstatdb.dgbas.gov.tw/dgbasAll/webMain.aspx?sdmx/{table}/1.1.1.M&{query}"
                status, raw = _request_free_cached(f"dgbas:{code}:{start_period}:{end_period}", url, ttl_seconds=12 * 3600)
                data = json.loads(raw).get("data", {})
                data_set = (data.get("dataSets") or [{}])[0]
                periods = data.get("structure", {}).get("dimensions", {}).get("observation", [{}])[0].get("values", [])
                series = next(iter(data_set.get("series", {}).values()), {})
                for period_index, values in series.get("observations", {}).items():
                    index = int(period_index)
                    # Unpublished months come back as 0 or blank; an index level is never 0.
                    if index >= len(periods) or not values or values[0] in (None, "") or float(values[0]) == 0:
                        continue
                    match = re.fullmatch(r"(\d{4})-M(\d{1,2})", str(periods[index].get("id", "")))
                    if match:
                        rows.append({"code": code, "period": f"{match.group(1)}-{int(match.group(2)):02d}", "value": values[0]})
            if not rows:
                raise RuntimeError("dgbas_price_observations_empty")
            saved = self._cache_free_series(rows, DGBAS_SERIES, "DGBAS", "https://nstatdb.dgbas.gov.tw/dgbasAll/", fresh_for_seconds=12 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_cier_new_orders(self) -> int:
        """Adds the latest new-orders reading to what is already stored; a failure never fails the PMI refresh."""
        try:
            _, raw = _request_free_cached("cier:pmi-release", "https://www.cier.edu.tw/eco_cat/pmi-ch/", ttl_seconds=12 * 3600)
            rows = parse_cier_new_orders(raw.decode("utf-8", errors="replace"))
            if not rows:
                return 0
            kept = {row["period"]: row["value"] for row in (_macro_local_cache.get("series:TW_PMI_NEW_ORDERS") or {}).get("history", [])}
            kept.update({row["period"]: row["value"] for row in rows})
            return self._cache_free_series([{"code": "TW_PMI_NEW_ORDERS", "period": p, "value": v} for p, v in kept.items()],
                                           PMI_SERIES, "CIER", "https://www.cier.edu.tw/eco_cat/pmi-ch/", fresh_for_seconds=12 * 3600)
        except Exception as exc:
            logger.warning("CIER new-orders reading unavailable: %s", type(exc).__name__)
            return 0

    def _fetch_pmi_series(self) -> int:
        """Cache Taiwan PMI/NMI history from CIER's published monthly trend tables."""
        cache_key = "series:TW_PMI"
        existing = _macro_local_cache.get(cache_key)
        if existing and (datetime.now(UTC) - datetime.fromisoformat(existing["fetchedAt"])).total_seconds() < 12 * 3600:
            return sum(len((_macro_local_cache.get(f"series:{code}") or {}).get("history", [])) for code in PMI_SERIES if code.startswith("TW_"))
        run_id = market_macro_db.reserve_source_call("PMI", daily_limit=8, minute_limit=2)
        if run_id is None: raise RuntimeError("pmi_daily_budget_exhausted")
        try:
            status, raw = _request_free_cached("cier:pmi-trend", "https://www.cier.edu.tw/pmi-trend/", ttl_seconds=12 * 3600)
            html = raw.decode("utf-8", errors="replace")
            tables = re.findall(r"<table\b[^>]*>(.*?)</table>", html, flags=re.I | re.S)
            output: dict[str, list[dict]] = {"TW_PMI": [], "TW_PMI_ELECTRONICS": [], "TW_NMI": []}
            for table in tables:
                text = unescape(re.sub(r"<[^>]+>", " ", table))
                code = "TW_PMI" if "臺灣製造業PMI" in text else "TW_NMI" if "臺灣非製造業NMI" in text else None
                if not code:
                    continue
                # Since 2026-10 the PMI table also carries industry sub-indices; read the headline column by its header.
                column = 1
                electronics = None
                for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", table, flags=re.I | re.S):
                    cells = [unescape(re.sub(r"<[^>]+>", " ", cell)).strip() for cell in re.findall(r"<t[dh]\b[^>]*>(.*?)</t[dh]>", row, flags=re.I | re.S)]
                    header = next((index for index, cell in enumerate(cells) if cell.replace(" ", "") in ("臺灣製造業PMI", "臺灣非製造業NMI")), None)
                    if header is not None:
                        column = header
                        if code == "TW_PMI":
                            electronics = next((index for index, cell in enumerate(cells) if cell.replace(" ", "") == "電子暨光學"), None)
                        continue
                    if len(cells) <= column:
                        continue
                    period_match = re.fullmatch(r"(\d{4})/(\d{1,2})", cells[0])
                    value_match = re.search(r"\d+(?:\.\d+)?", cells[column].replace(",", ""))
                    if period_match and value_match:
                        output[code].append({"code": code, "period": f"{period_match.group(1)}-{int(period_match.group(2)):02d}", "value": value_match.group(0)})
                    industry = electronics is not None and len(cells) > electronics and re.search(r"\d+(?:\.\d+)?", cells[electronics])
                    if period_match and industry:
                        output["TW_PMI_ELECTRONICS"].append({"code": "TW_PMI_ELECTRONICS",
                            "period": f"{period_match.group(1)}-{int(period_match.group(2)):02d}", "value": industry.group(0)})
            # CIER dropped the NMI table from this page in 2026-10 (nmi-trend is 404); PMI alone is still worth keeping.
            if not output["TW_PMI"]:
                raise RuntimeError("cier_pmi_table_missing")
            saved = self._cache_free_series(output["TW_PMI"] + output["TW_PMI_ELECTRONICS"] + output["TW_NMI"], PMI_SERIES, "CIER", "https://www.cier.edu.tw/pmi-trend/", fresh_for_seconds=12 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved + self._fetch_cier_new_orders()
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_tw_vix(self, now: datetime | None = None) -> int:
        """Taiwan VIX, estimated once per trading day from TAIFEX's open data (services/taiwan_vix.py) and added to the
        official closes stored until 2026-12-24, which are never replaced. One request; a failure rests six hours."""
        from maya_sawa.services import market_history_collector, taiwan_vix
        now = now or datetime.now(ZoneInfo("Asia/Taipei"))
        stored = (_macro_local_cache.get("series:TW_VIX") or {}).get("history") or []
        newest = stored[-1]["period"] if stored else None
        if not taiwan_vix.due(newest, now) or _fetched_within("TW_VIX", 6 * 3600): return 0
        if market_macro_db.failed_within("TAIFEXVix", 6 * 3600): return 0
        run_id = market_macro_db.reserve_source_call("TAIFEXVix", daily_limit=4, minute_limit=2)
        if run_id is None: raise RuntimeError("taifex_vix_daily_budget_exhausted")
        try:
            day, books = taiwan_vix.settlement_books(market_history_collector._taifex_open_data("DailyMarketReportOpt"))
            value = taiwan_vix.estimate(day, books) if day else None
            if value is None: raise ValueError("taiwan_vix_not_computable")
            rows = [{"code": "TW_VIX", **row} for row in stored]
            if day.isoformat() not in {row["period"] for row in stored}:
                rows = sorted(rows + [{"code": "TW_VIX", "period": day.isoformat(), "value": f"{value:.2f}"}], key=lambda row: row["period"])
            saved = self._cache_free_series(rows, TW_VIX_SERIES, "TAIFEX (estimated)",
                                            "https://www.taifex.com.tw/cht/7/vixDaily3MNew", fresh_for_seconds=6 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc)[:70])
            raise

    def _fetch_vix_futures(self, days: int = 45, max_requests: int = 16) -> int:
        """Front-month VIX future settlement per past US trading day from Cboe's public settlement CSV, added to what is
        stored. Today is skipped (Cboe repeats the last settlement until the day settles); every six hours."""
        from maya_sawa.services import volatility
        if _fetched_within("VIX_FUT_FRONT", 6 * 3600): return 0
        run_id = market_macro_db.reserve_source_call("CboeVixFutures", daily_limit=8, minute_limit=2)
        if run_id is None: raise RuntimeError("cboe_vix_futures_daily_budget_exhausted")
        try:
            today = datetime.now(ZoneInfo("America/Chicago")).date()
            stored = (_macro_local_cache.get("series:VIX_FUT_FRONT") or {}).get("history") or []
            have = {row["period"] for row in stored}
            weekdays = [today - timedelta(days=back) for back in range(1, days + 1) if (today - timedelta(days=back)).weekday() < 5]
            missing = [day for day in weekdays if day.isoformat() not in have]
            if not missing:
                market_macro_db.finish_source_call(run_id, "success", 0)
                return 0
            # the weekday before the oldest wanted day is fetched too, to tell a holiday repeat from a new settlement
            wanted = sorted(missing)[-(max_requests - 1):]
            earlier = max((day for day in weekdays if day < wanted[0]), default=None)
            files, status = {}, None
            for day in ([earlier] if earlier else []) + wanted:
                status, raw = _request_free_cached(f"cboe:vx-settle:{day}", volatility.CBOE_SETTLEMENT_URL.format(day=day.isoformat()),
                                                   ttl_seconds=24 * 3600, extra_headers=BROWSER_AGENT)
                files[day] = raw.decode("utf-8", errors="replace")
                time.sleep(0.3)
            keep = {day.isoformat() for day in wanted}
            rows = [row for row in volatility.settlement_rows(files) if row["period"] in keep]
            if not rows and not stored: raise ValueError("cboe_vix_settlement_not_found")
            saved = self._cache_free_series(volatility.merge_history(stored, rows, "VIX_FUT_FRONT"), VIX_FUTURES_SERIES, "Cboe",
                                            "https://www.cboe.com/tradable_products/vix/vix_futures/", fresh_for_seconds=6 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc)[:70])
            raise

    def _fetch_twse_margin_calls(self) -> int:
        """Merge the dashboard's latest 60 days into the stored margin-call history (the endpoint has no older days)."""
        if _fetched_within("TW_MARGIN_CALL_ACCOUNTS", 6 * 3600): return 0
        run_id = market_macro_db.reserve_source_call("TWSEDashboard", daily_limit=8, minute_limit=2)
        if run_id is None: raise RuntimeError("twse_dashboard_daily_budget_exhausted")
        try:
            status, raw = _request_free_cached("twse:margin-calls", TWSE_MARGIN_CALL_URL, ttl_seconds=3 * 3600, extra_headers=BROWSER_AGENT)
            fresh = parse_twse_margin_calls(json.loads(raw))
            if not fresh: raise RuntimeError("twse_margin_calls_empty")
            history = {row["period"]: row["value"] for row in (_macro_local_cache.get("series:TW_MARGIN_CALL_ACCOUNTS") or {}).get("history") or []}
            history.update({row["period"]: row["value"] for row in fresh})
            rows = [{"code": "TW_MARGIN_CALL_ACCOUNTS", "period": period, "value": value} for period, value in sorted(history.items())]
            saved = self._cache_free_series(rows, TWSE_MARGIN_CALL_SERIES, "TWSE 臺股儀表板 (BFIJ3U)", TWSE_MARGIN_CALL_PAGE,
                                            fresh_for_seconds=48 * 3600)
            market_macro_db.finish_source_call(run_id, "success", len(fresh), http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc)[:70])
            raise

    def _fetch_csp_capex(self) -> int:
        """The five companies' SEC filings change four times a year, so one refresh a day is plenty (five requests, a few MB each)."""
        if _fetched_within("CSP_CAPEX", 12 * 3600): return 0
        from .csp_capex import CAPEX_TAGS, CSP_COMPANIES, OPERATING_CASH_TAG, csp_totals
        run_id = market_macro_db.reserve_source_call("SECCompanyFacts", daily_limit=12, minute_limit=6)
        if run_id is None: raise RuntimeError("sec_daily_budget_exhausted")
        try:
            companies: dict[str, dict] = {}
            for name, cik in CSP_COMPANIES.items():
                _, raw = _request(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", extra_headers=SEC_AGENT)
                facts = json.loads(raw).get("facts", {}).get("us-gaap", {})
                companies[name] = {tag: facts[tag] for tag in (*CAPEX_TAGS, OPERATING_CASH_TAG) if tag in facts}
            rows = [{"code": code, "period": row["period"], "value": row["value"]}
                    for code, tags in (("CSP_CAPEX", CAPEX_TAGS), ("CSP_OPERATING_CASH_FLOW", (OPERATING_CASH_TAG,)))
                    for row in csp_totals(companies, tags)]
            if not rows: raise RuntimeError("csp_capex_empty")
            from .csp_capex import capex_cash_flow_ratio
            by_code = {code: [r for r in rows if r["code"] == code] for code in ("CSP_CAPEX", "CSP_OPERATING_CASH_FLOW")}
            rows += [{"code": "CSP_CAPEX_OCF_RATIO", **r} for r in capex_cash_flow_ratio(by_code["CSP_CAPEX"], by_code["CSP_OPERATING_CASH_FLOW"])]
            saved = self._cache_free_series(rows, CSP_SERIES, "SEC EDGAR companyfacts (MSFT, GOOGL, AMZN, META, ORCL)", CSP_SOURCE_PAGE,
                                            fresh_for_seconds=3 * 24 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc)[:70])
            raise

    def _fetch_ai_financing(self) -> int:
        """CoreWeave and NVIDIA SEC filings change four times a year: one refresh a day, two requests."""
        if _fetched_within("CRWV_DEBT", 12 * 3600): return 0
        run_id = market_macro_db.reserve_source_call("SECCompanyFacts", daily_limit=12, minute_limit=6)
        if run_id is None: raise RuntimeError("sec_daily_budget_exhausted")
        try:
            wanted = {tag for _, tag, _ in FINANCING_SPECS.values()}
            companies: dict[str, dict] = {}
            for ticker, cik in FINANCING_COMPANIES.items():
                _, raw = _request(f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json", extra_headers=SEC_AGENT)
                facts = json.loads(raw).get("facts", {}).get("us-gaap", {})
                companies[ticker] = {tag: facts[tag] for tag in wanted if tag in facts}
            rows = financing_rows(companies)
            if not rows: raise RuntimeError("ai_financing_empty")
            saved = self._cache_free_series(rows, FINANCING_SERIES, "SEC EDGAR companyfacts (CoreWeave, NVIDIA)", CSP_SOURCE_PAGE,
                                            fresh_for_seconds=3 * 24 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc)[:70])
            raise

    def _twse_share_counts(self) -> dict[str, int]:
        _, raw = _request_free_cached("twse:company-shares", TWSE_SHARES_URL, ttl_seconds=24 * 3600, extra_headers=BROWSER_AGENT)
        return parse_twse_share_counts(json.loads(raw))

    def _twse_pe_table(self, day: date) -> dict:
        _, raw = _request_free_cached(f"twse:pe:{day:%Y%m%d}", TWSE_PE_URL.format(day=f"{day:%Y%m%d}"), ttl_seconds=24 * 3600, extra_headers=BROWSER_AGENT)
        return json.loads(raw)

    def _fetch_twse_market_pe(self) -> int:
        """Compute the market P/E for trading days not stored yet (newest first, a few per run) and merge into the history."""
        if _fetched_within("TW_MARKET_PE", 6 * 3600): return 0
        stored = {row["period"]: row["value"] for row in (_macro_local_cache.get("series:TW_MARKET_PE") or {}).get("history") or []}
        today = _today_taipei()
        wanted = [day for day in (today - timedelta(days=n) for n in range(PE_BACKFILL_DAYS))
                  if day.weekday() < 5 and day.isoformat() not in stored and day.isoformat() not in _pe_days_without_data][:PE_DAYS_PER_RUN]
        if not wanted: return 0
        run_id = market_macro_db.reserve_source_call("TWSEMarketPE", daily_limit=40, minute_limit=8)
        if run_id is None: raise RuntimeError("twse_pe_daily_budget_exhausted")
        try:
            shares = self._twse_share_counts()
            added = 0
            for day in wanted:
                value = market_pe(self._twse_pe_table(day), shares)
                if value is None: _pe_days_without_data.add(day.isoformat())
                else: stored[day.isoformat()] = value; added += 1
            rows = [{"code": "TW_MARKET_PE", "period": period, "value": value} for period, value in sorted(stored.items())]
            saved = self._cache_free_series(rows, TWSE_MARKET_PE_SERIES, "TWSE 個股本益比 (BWIBBU_d)", TWSE_PE_PAGE, fresh_for_seconds=72 * 3600) if stored else 0
            market_macro_db.finish_source_call(run_id, "success", added)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc)[:70])
            raise

    def _fetch_population(self) -> int:
        """Cache the four economies' yearly population from one Our World in Data CSV; it changes once a year."""
        if all(_fetched_within(code, 24 * 3600) for code in POPULATION_SERIES): return 0
        run_id = market_macro_db.reserve_source_call("OWIDPopulation", daily_limit=4, minute_limit=1)
        if run_id is None: raise RuntimeError("population_daily_budget_exhausted")
        try:
            status, raw = _request_free_cached("owid:population", POPULATION_URL, ttl_seconds=24 * 3600, extra_headers=BROWSER_AGENT)
            rows = parse_owid_population_csv(raw)
            if {row["code"] for row in rows} != set(POPULATION_SERIES): raise RuntimeError("population_response_incomplete")
            saved = self._cache_free_series(rows, POPULATION_SERIES, "Our World in Data (UN World Population Prospects)",
                "https://ourworldindata.org/grapher/population", fresh_for_seconds=14 * 24 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc)[:70])
            raise

    def _fetch_finra_margin(self) -> int:
        """Cache FINRA's monthly margin statistics (published mid-month for the prior month) from one xlsx."""
        if all(_fetched_within(code, 24 * 3600) for code in FINRA_MARGIN_SERIES): return 0
        run_id = market_macro_db.reserve_source_call("FINRAMargin", daily_limit=4, minute_limit=1)
        if run_id is None: raise RuntimeError("finra_margin_daily_budget_exhausted")
        try:
            status, raw = _request_free_cached("finra:margin", FINRA_MARGIN_URL, ttl_seconds=24 * 3600, extra_headers=BROWSER_AGENT)
            rows = parse_finra_margin_xlsx(raw)
            if {row["code"] for row in rows} != set(FINRA_MARGIN_SERIES): raise RuntimeError("finra_margin_response_incomplete")
            saved = self._cache_free_series(rows, FINRA_MARGIN_SERIES, "FINRA margin statistics", FINRA_MARGIN_PAGE,
                fresh_for_seconds=40 * 24 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc)[:70])
            raise

    def _fetch_tier_forecast(self) -> int:
        """Cache TIER's latest GDP / CPI forecast; it changes about four times a year, so one fetch a day is plenty."""
        if all(_fetched_within(code, 24 * 3600) for code in TIER_SERIES): return 0
        run_id = market_macro_db.reserve_source_call("TIER", daily_limit=4, minute_limit=1)
        if run_id is None: raise RuntimeError("tier_daily_budget_exhausted")
        try:
            status, raw = _request_free_cached("tier:macro-forecast", TIER_FORECAST_URL, ttl_seconds=24 * 3600, extra_headers=BROWSER_AGENT)
            rows, released = parse_tier_forecast(raw.decode("utf-8", errors="replace"))
            source = f"TIER {released}" if released else "TIER"
            saved = self._cache_free_series(rows, TIER_SERIES, source, TIER_FORECAST_URL, fresh_for_seconds=24 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc)[:70])
            raise

    def _fetch_umich_inflation_expectations(self) -> int:
        """Cache the University of Michigan's official monthly one-year inflation expectations CSV."""
        code = "UMICH_CPI_EXPECTED_1Y"
        existing = _macro_local_cache.get(f"series:{code}")
        if existing and (datetime.now(UTC) - datetime.fromisoformat(existing["fetchedAt"])).total_seconds() < 12 * 3600:
            return len(existing["history"])
        run_id = market_macro_db.reserve_source_call("UMichInflation", daily_limit=4, minute_limit=2)
        if run_id is None:
            raise RuntimeError("umich_inflation_daily_budget_exhausted")
        source_url = "https://www.sca.isr.umich.edu/files/tbcpx1px5.csv"
        try:
            status, raw = _request_free_cached("umich:inflation-expectations", source_url, ttl_seconds=12 * 3600)
            text = raw.decode("utf-8-sig", errors="replace")
            rows = csv.reader(text.splitlines())
            observations = []
            for row in rows:
                if len(row) < 4:
                    continue
                date_match = re.fullmatch(r"([A-Za-z]+)(?:\s*\([^)]*\))?", row[0].strip())
                if not date_match or not re.fullmatch(r"\d{4}", row[1].strip()):
                    continue
                try:
                    period = datetime.strptime(f"{date_match.group(1)} {row[1].strip()}", "%B %Y").strftime("%Y-%m")
                except ValueError:
                    continue
                value = row[3].strip()
                if re.fullmatch(r"\d+(?:\.\d+)?", value):
                    observations.append({"code": code, "period": period, "value": value})
            if not observations:
                raise RuntimeError("umich_inflation_csv_empty")
            saved = self._cache_free_series(observations, UMICH_SERIES, "University of Michigan Surveys of Consumers",
                "https://www.sca.isr.umich.edu/tables.html", fresh_for_seconds=12 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_inflation_breadth(self) -> int:
        """BEA's detail workbook (one a month), turned into the share of items rising at least 3% a year."""
        stored = market_macro_db.load_cached_payload(BREADTH_CODE)
        if stored and stored.get("version") != inflation_breadth.VERSION:
            stored = None     # counted the old way: read the file again now
        if stored and (datetime.now(UTC) - datetime.fromisoformat(stored["fetchedAt"])).total_seconds() < BREADTH_RECHECK_SECONDS:
            return 0
        run_id = market_macro_db.reserve_source_call("BEAPrices", daily_limit=6, minute_limit=2)
        if run_id is None: raise RuntimeError("bea_daily_budget_exhausted")
        try:
            status, raw, modified = _download_if_newer(inflation_breadth.WORKBOOK_URL, (stored or {}).get("lastModified"))
            found = stored if status == 304 and stored else inflation_breadth.from_workbook(raw)
            # Written again even when nothing changed: the restart copy and the series in memory expire after 30 days.
            market_macro_db.save_cached_series([{**found, "code": BREADTH_CODE, "fetchedAt": datetime.now(UTC).isoformat(), "lastModified": modified}])
            saved = self._cache_free_series(inflation_breadth.series_rows(found), BREADTH_SERIES, "U.S. Bureau of Economic Analysis",
                inflation_breadth.SOURCE_PAGE, fresh_for_seconds=48 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_world_bank_gold(self) -> int:
        """Load the free World Bank monthly gold history into process-local memory only."""
        existing = _macro_local_cache.get("series:WORLD_GOLD_USD")
        if existing and (datetime.now(UTC) - datetime.fromisoformat(existing["fetchedAt"])).total_seconds() < 45 * 24 * 3600:
            return len(existing["history"])
        run_id = market_macro_db.reserve_source_call("WorldBank", daily_limit=4, minute_limit=2)
        if run_id is None: raise RuntimeError("world_bank_daily_budget_exhausted")
        try:
            _, catalog = _request_free_cached("worldbank:catalog", "https://www.worldbank.org/en/research/commodity-markets", ttl_seconds=24 * 3600,
                extra_headers=BROWSER_AGENT)
            match = re.search(r"href=[\"']([^\"']*CMO-Historical-Data-Monthly\.xlsx[^\"']*)[\"']", catalog.decode("utf-8", errors="replace"), re.I)
            if not match:
                raise RuntimeError("world_bank_monthly_file_link_missing")
            url = urllib.parse.urljoin("https://www.worldbank.org", unescape(match.group(1)))
            status, raw = _request_free_cached("worldbank:pink-sheet-monthly", url, ttl_seconds=45 * 24 * 3600, extra_headers=BROWSER_AGENT)
            namespace = {"x": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
            with zipfile.ZipFile(io.BytesIO(raw)) as workbook:
                shared_root = ET.fromstring(workbook.read("xl/sharedStrings.xml"))
                shared = ["".join(node.text or "" for node in item.findall(".//x:t", namespace))
                    for item in shared_root.findall("x:si", namespace)]
                sheet = ET.fromstring(workbook.read("xl/worksheets/sheet2.xml"))
            rows = []
            for row in sheet.findall(".//x:sheetData/x:row", namespace):
                cells = {cell.attrib.get("r", ""): cell for cell in row.findall("x:c", namespace)}
                date_cell, gold_cell = cells.get(f"A{row.attrib.get('r')}"), cells.get(f"BR{row.attrib.get('r')}")
                if date_cell is None or gold_cell is None:
                    continue
                def cell_value(cell):
                    value = cell.find("x:v", namespace)
                    if value is None:
                        return ""
                    return shared[int(value.text)] if cell.attrib.get("t") == "s" else value.text or ""
                period_match = re.fullmatch(r"(\d{4})M(\d{1,2})", cell_value(date_cell).strip())
                price = cell_value(gold_cell).strip()
                if not period_match or not re.fullmatch(r"\d+(?:\.\d+)?", price):
                    continue
                rows.append({"code": "WORLD_GOLD_USD", "period": f"{period_match.group(1)}-{int(period_match.group(2)):02d}", "value": price})
            saved = self._cache_free_series(rows, DGBAS_COMMODITY_SERIES, "WorldBank", url, fresh_for_seconds=45 * 24 * 3600)
            market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
            return saved
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fred_calendar_times(self, release_id: str) -> dict[date, datetime]:
        today = date.today()
        params = urllib.parse.urlencode({"rid": release_id, "vs": (today - timedelta(days=7)).isoformat(),
            "ve": (today + timedelta(days=90)).isoformat(), "ob": "rd"})
        status, raw = _request(f"https://fred.stlouisfed.org/releases/calendar?{params}")
        html = raw.decode("utf-8", errors="replace")
        result: dict[date, datetime] = {}
        current_date: date | None = None
        for row in re.findall(r"<tr\b[^>]*>(.*?)</tr>", html, flags=re.I | re.S):
            plain = re.sub(r"<[^>]+>", " ", row)
            plain = re.sub(r"\s+", " ", plain).strip()
            date_match = re.search(r"(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday)\s+([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})", plain)
            if date_match:
                try: current_date = datetime.strptime(" ".join(date_match.groups()), "%B %d %Y").date()
                except ValueError: current_date = None
                continue
            time_match = re.search(r"\b(\d{1,2}):(\d{2})\s*(am|pm)\b", plain, re.I)
            if current_date and time_match:
                try:
                    hour, minute = int(time_match.group(1)), int(time_match.group(2))
                    if time_match.group(3).lower() == "pm" and hour != 12: hour += 12
                    if time_match.group(3).lower() == "am" and hour == 12: hour = 0
                    result[current_date] = datetime(current_date.year, current_date.month, current_date.day,
                        hour, minute, tzinfo=CENTRAL)
                except ValueError: continue
        return result

    def _fetch_fed_calendar(self) -> int:
        run_id = market_macro_db.reserve_source_call("FederalReserve", daily_limit=24, minute_limit=3)
        if run_id is None:
            raise RuntimeError("fed_calendar_budget_exhausted")
        try:
            return self._fetch_fed_calendar_reserved(run_id)
        except Exception as exc:
            market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
            raise

    def _fetch_consensus_calendar(self) -> int:
        """Cache calendar history and upcoming releases so CPI consensus can be charted beside actuals."""
        today = date.today()
        windows = ((today - timedelta(days=90), today), (today + timedelta(days=1), today + timedelta(days=90)))
        events_by_id: dict[str, dict] = {}
        for start, end in windows:
            run_id = market_macro_db.reserve_source_call("FinanceCalendar", daily_limit=8, minute_limit=2)
            if run_id is None:
                raise RuntimeError("consensus_calendar_budget_exhausted")
            try:
                query = urllib.parse.urlencode({"from": start.isoformat(), "to": end.isoformat(), "limit": "500"})
                status, raw = _request(f"https://www.financecalendar.com/wp-json/fc/v1/calendar?{query}")
                payload = json.loads(raw)
                if not isinstance(payload.get("events"), list):
                    raise RuntimeError("consensus_calendar_response_invalid")
                for item in payload["events"]:
                    title = str(item.get("title") or item.get("name") or "")
                    lowered = title.lower()
                    country = str(item.get("country") or item.get("country_code") or item.get("region") or "").strip().lower()
                    international_label = {'jp': 'Japan', 'jpn': 'Japan', 'japan': 'Japan',
                        'kr': 'Korea', 'kor': 'Korea', 'korea': 'Korea', 'south korea': 'Korea',
                        'eu': 'Euro area', 'ea': 'Euro area', 'euro area': 'Euro area', 'eurozone': 'Euro area',
                        'gb': 'UK', 'uk': 'UK', 'gbr': 'UK', 'united kingdom': 'UK'}.get(country)
                    is_us = country in {"us", "usa", "united states", "united states of america"} or bool(re.search(r"(?:\bu\.s\.\s|\bus\s|\bunited states\b)", lowered))
                    is_uk = country in {"gb", "uk", "gbr", "united kingdom", "great britain"} or bool(re.match(r"\s*(?:uk\s|u\.k\.\s)", lowered))
                    group = None
                    if "fomc" in lowered and ("decision" in lowered or "rate" in lowered):
                        group = "fed"
                    elif "cpi" in lowered and is_us:
                        group = "cpi"
                    elif "ppi" in lowered and is_us:
                        group = "ppi"
                    elif ("retail sales" in lowered or "retail trade" in lowered) and (is_us or is_uk):
                        group = "retail_sales"
                    elif any(term in lowered for term in ("nonfarm payroll", "employment situation", "us jobs report")):
                        group = "employment"
                    elif is_us and any(term in lowered for term in ("jobless claims", "initial claims", "weekly claims")):
                        group = "claims"
                    elif is_us and str(item.get("impact") or "").strip().lower() in {"medium", "high"} and any(term in lowered for term in (
                        "gdp", "gross domestic product", "pce", "personal consumption", "personal income", "personal spending",
                        "durable goods", "industrial production", "housing starts", "building permits", "new home sales",
                        "existing home sales", "consumer confidence", "consumer sentiment", "michigan sentiment", "trade balance",
                        "business inventories", "factory orders", "consumer credit", "leading indicators", "ism manufacturing",
                        "ism services", " ism pmi", "jobless claims", "initial claims", "weekly claims")):
                        group = "other"
                    if not group and international_label and str(item.get('impact') or '').lower() in {'medium', 'high'} and any(
                        term in lowered for term in ('cpi', 'inflation', 'unemployment', 'employment', 'interest rate',
                            'rate decision', 'retail sales', 'retail trade', 'exports', 'imports', 'trade balance', 'gdp', 'industrial production')):
                        group = 'other'
                    if not group:
                        continue
                    try:
                        scheduled = date.fromisoformat(str(item["date"])[:10])
                    except (KeyError, ValueError, TypeError):
                        continue
                    raw_time = item.get("time_utc")
                    try:
                        scheduled_at = datetime.fromisoformat(str(raw_time).replace("Z", "+00:00")) if raw_time else None
                    except ValueError:
                        scheduled_at = None
                    source_url = str(item.get("url") or "https://www.financecalendar.com/api/")
                    consensus, actual = item.get("consensus"), item.get("actual")
                    # Multiple countries and multiple releases can share a calendar date.
                    # Keep their identities distinct so one event cannot overwrite another.
                    event_title = f"UK {title}" if group == "retail_sales" and is_uk and not lowered.startswith(("uk ", "u.k.")) else title
                    if group == 'other' and international_label and not lowered.startswith(international_label.lower()):
                        event_title = f'{international_label} {title}'
                    title_key = hashlib.sha256(f"{country}:{title}".casefold().encode("utf-8")).hexdigest()[:12]
                    use_title_key = group == "other" or (group == "retail_sales" and is_uk)
                    identity = f"{scheduled.isoformat()}:{title_key}" if use_title_key else scheduled.isoformat()
                    event_id = f"financecalendar:{group}:{identity}"
                    protected_ism = group == "other" and "ism" in lowered
                    events_by_id[event_id] = {"id": event_id, "sourceId": f"{group}:{identity}",
                        "groupId": group, "type": group, "title": event_title, "scheduledDate": scheduled,
                        "scheduledAt": scheduled_at, "timePrecision": "minute" if scheduled_at else "date",
                        "scheduleVerification": "confirmed" if scheduled_at else "date_only",
                        "consensusValue": str(consensus) if not protected_ism and consensus not in (None, "") else None,
                        "actualValue": str(actual) if not protected_ism and actual not in (None, "") else None,
                        "expectationSource": "Finance Calendar", "sourceUrl": source_url}
                market_macro_db.finish_source_call(run_id, "success", len(payload["events"]), http_status=status)
            except Exception as exc:
                market_macro_db.finish_source_call(run_id, "error", detail=str(exc))
                raise
        saved = market_macro_db.update_event_expectations(list(events_by_id.values()))
        return saved

    def _fetch_fed_calendar_reserved(self, run_id: int) -> int:
        status, raw = _request("https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm")
        parser = _CalendarText(); parser.feed(raw.decode("utf-8", errors="replace"))
        text = " ".join(" ".join(parser.text).split())
        year = date.today().year
        events = []
        # Restrict parsing to calendar table rows; a free-text page scan can mistake unrelated dates for meetings.
        rows = re.findall(r"<tr\b[^>]*>(.*?)</tr>", raw.decode("utf-8", errors="replace"), flags=re.I | re.S)
        current_year = year
        for raw_row in rows:
            row_text = re.sub(r"<[^>]+>", " ", raw_row)
            row_text = re.sub(r"\s+", " ", row_text).strip()
            year_match = re.search(r"\b(20\d{2})\b", row_text)
            month_match = re.search(r"\b(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})\s*(?:[–-]\s*(\d{1,2}))?\b", row_text, re.I)
            if year_match and not month_match:
                current_year = int(year_match.group(1))
            if not month_match:
                continue
            month_name, first_day, meeting_end_day = month_match.groups()
            # FOMC statements follow the final meeting day; do not flag the opening day as the release.
            day = meeting_end_day or first_day
            yr = int(year_match.group(1)) if year_match else current_year
            try: scheduled = date(yr, datetime.strptime(month_name, "%B").month, int(day))
            except ValueError: continue
            if date.today() - timedelta(days=3) <= scheduled <= date.today() + timedelta(days=400):
                source_id = f"fomc:{scheduled:%Y-%m}"
                events.append({"id": f"fed:{source_id}", "sourceId": source_id, "groupId": "fed",
                    "type": "fed_rate_decision", "title": "FOMC rate decision", "scheduledDate": scheduled,
                    "scheduledAt": None, "timePrecision": "date", "scheduleVerification": "expected",
                    "sourceUrl": "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"})
        # De-duplicate repeated month/date strings from surrounding page text.
        unique = {event["id"]: event for event in events}
        saved = market_macro_db.save_events("FederalReserve", list(unique.values()))
        market_macro_db.finish_source_call(run_id, "success", saved, http_status=status)
        return saved

    async def _database_snapshot(self, months: int) -> dict:
        lock = self._snapshot_locks.get(months)
        if lock is None:
            return await asyncio.to_thread(market_macro_db.snapshot, months)
        async with lock:
            cache = self._cache  # an ingestion invalidation replaces this mapping during a pending read
            cached = cache.get(months)
            if cached and time.monotonic() - cached[0] < 300:
                return deepcopy(cached[1])
            result = await asyncio.to_thread(market_macro_db.snapshot, months)
            cache[months] = (time.monotonic(), deepcopy(result))
            return result

    async def get(self, history_months: int = 24) -> dict:
        history_months = min(max(history_months, 12), 60)
        result = await self._database_snapshot(history_months)
        result["enabled"] = MACRO_ENABLED
        result["configuration"] = {"BLS": "configured" if BLS_KEY else "missing_key", "FRED": "configured" if FRED_KEY else "missing_key"}
        local_indicators = []
        for code in FREE_CACHE_CODES:
            series = _macro_local_cache.get(f"series:{code}")
            if not series or not series["history"]:
                continue
            history = series["history"]
            latest = history[-1]
            previous = history[-2] if len(history) > 1 else None
            local_indicators.append({
                "code": code, "name": series["name"], "unit": series["unit"], "frequency": series["frequency"],
                "value": latest["value"], "referencePeriod": latest["period"],
                "previousValue": previous["value"] if previous else None,
                "previousPeriod": previous["period"] if previous else None,
                "change": float(latest["value"]) - float(previous["value"]) if previous else None,
                "source": series["source"], "sourceUrl": series["sourceUrl"], "fetchedAt": series["fetchedAt"],
                "cacheStale": (datetime.now(UTC) - datetime.fromisoformat(series["fetchedAt"])).total_seconds() > series.get("freshForSeconds", LOCAL_MACRO_TTL_SECONDS),
                "history": snapshot_history(code, series["frequency"], history, history_months),
            })
        result["indicators"] = [item for item in result.get("indicators", []) if item.get("code") not in FREE_CACHE_CODES] + local_indicators
        umich = next((item for item in local_indicators if item["code"] == "UMICH_CPI_EXPECTED_1Y"), None)
        if umich:
            for indicator in result["indicators"]:
                if indicator.get("code") == "CUUR0000SA0":
                    indicator["expectationHistory"] = [{**point, "source": umich["source"], "sourceUrl": umich["sourceUrl"]}
                        for point in umich["history"]]
        if local_indicators:
            result["status"] = "ready"
        known_sources = {item.get("source") for item in result.get("sources", [])}
        for source in {item["source"] for item in local_indicators} - known_sources:
            result.setdefault("sources", []).append({"source": source, "availability": "success", "stale": False,
                "lastSuccessAt": next(item["fetchedAt"] for item in local_indicators if item["source"] == source)})
        result["indicators"] = [with_chinese_amounts(item) for item in result["indicators"]]
        result["asOf"] = datetime.now(UTC).isoformat()
        return result


market_macro_service = MarketMacroService()
