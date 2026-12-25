"""English names of companies: Taiwan from exchange open data, Japan and Korea from the quote source, so nobody writes them from memory."""
import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

logger = logging.getLogger(__name__)
SOURCES = ("https://openapi.twse.com.tw/v1/opendata/t187ap03_L", "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O",
           "https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_R")
DAY = 86400


def read_names(rows: list[dict]) -> dict[str, str]:
    """The listed and the over-the-counter files use different field names."""
    pairs = ((str(row.get("公司代號") or row.get("SecuritiesCompanyCode") or "").strip(),
              str(row.get("英文簡稱") or row.get("Symbol") or "").strip()) for row in rows)
    return {code: name for code, name in pairs if code and name}


def read_short_names(rows: list[dict]) -> dict[str, str]:
    """{Chinese short name: English short name}, for pages that only have the Chinese one (the site's English layer)."""
    pairs = ((str(row.get("公司簡稱") or row.get("CompanyAbbreviation") or "").strip(),
              str(row.get("英文簡稱") or row.get("Symbol") or "").strip()) for row in rows)
    return {zh: en for zh, en in pairs if zh and en and not zh.isascii()}


class EnglishNames:
    def __init__(self, fetch=None, clock=time.monotonic):
        self.fetch, self.clock = fetch or self._download, clock
        self._names: dict[str, str] = {}
        self._short: dict[str, str] = {}
        self._until = 0.0
        self._lock = threading.Lock()

    @staticmethod
    def _download(url: str) -> list[dict]:
        answer = httpx.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        answer.raise_for_status()
        return answer.json()

    def _read(self, url: str) -> tuple[dict[str, str], dict[str, str]] | None:
        try:
            rows = self.fetch(url)
            return read_names(rows), read_short_names(rows)
        except Exception as exc:
            logger.warning("English names unavailable from %s: %s", url.split("/")[2], type(exc).__name__)
            return None

    def __call__(self) -> dict[str, str]:
        """Refreshed daily; a source that is down keeps yesterday's names and is asked again after ten minutes.
        All sources are asked at the same time, and readers who come meanwhile wait for the same download."""
        if self.clock() < self._until:
            return self._names
        with self._lock:
            if self.clock() < self._until:
                return self._names
            with ThreadPoolExecutor(len(SOURCES)) as pool:
                files = list(pool.map(self._read, SOURCES))
            found, short = {}, {}
            for by_code, by_name in filter(None, files):
                found.update(by_code)
                short = {**by_name, **short}  # a listed company keeps its name over an emerging one
            self._names = {**self._names, **found}
            self._short = {**self._short, **short}
            self._until = self.clock() + (DAY if None not in files else 600)
        return self._names

    def by_chinese_name(self) -> dict[str, str]:
        self()
        return self._short


CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=1d&interval=1d"
SUFFIXES = {"JP": [".T"], "KR": [".KS", ".KQ"], "HK": [".HK"]}
LEGAL_FORM = re.compile(r"[\s,]+(co|corp|corporation|inc|ltd|limited|company|holdings)\.?(,?\s*ltd\.?)?$", re.IGNORECASE)


def short_name(name: str) -> str:
    """'Kohoku Kogyo CO.,LTD.' -> 'Kohoku Kogyo'"""
    return LEGAL_FORM.sub("", name.strip()).strip(" ,.") or name.strip()


class OverseasNames:
    """English names for record codes such as 6524-JP. A name found is kept; a miss is asked again after ten minutes."""

    def __init__(self, fetch=None, clock=time.monotonic):
        self.fetch, self.clock = fetch or self._download, clock
        self._names: dict[str, str] = {}
        self._retry: dict[str, float] = {}

    @staticmethod
    def _download(symbol: str) -> str:
        answer = httpx.get(CHART_URL.format(symbol=symbol), timeout=4, headers={"User-Agent": "Mozilla/5.0"})
        answer.raise_for_status()
        return answer.json()["chart"]["result"][0]["meta"].get("longName") or ""

    def _find(self, record_code: str) -> str:
        code, _, market = record_code.rpartition("-")
        for suffix in SUFFIXES.get(market, []):
            try:
                if name := self.fetch(code + suffix):
                    return short_name(name)
            except Exception as exc:
                logger.warning("English name of %s unavailable: %s", record_code, type(exc).__name__)
        return ""

    def __call__(self, record_codes: list[str]) -> dict[str, str]:
        asked = [code for code in record_codes if code not in self._names and self.clock() >= self._retry.get(code, 0)]
        with ThreadPoolExecutor(8) as pool:
            for code, name in zip(asked, pool.map(self._find, asked)):
                if name:
                    self._names[code] = name
                else:
                    self._retry[code] = self.clock() + 600
        return {code: self._names[code] for code in record_codes if code in self._names}


english_names = EnglishNames()
overseas_names = OverseasNames()
