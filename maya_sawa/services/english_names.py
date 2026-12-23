"""Official English short names of Taiwan companies (exchange open data), so nobody writes them from memory."""
import logging
import time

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


class EnglishNames:
    def __init__(self, fetch=None, clock=time.monotonic):
        self.fetch, self.clock = fetch or self._download, clock
        self._names: dict[str, str] = {}
        self._until = 0.0

    @staticmethod
    def _download(url: str) -> list[dict]:
        answer = httpx.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        answer.raise_for_status()
        return answer.json()

    def __call__(self) -> dict[str, str]:
        """Refreshed daily; a source that is down keeps yesterday's names and is asked again after ten minutes."""
        if self.clock() < self._until:
            return self._names
        found, complete = {}, True
        for url in SOURCES:
            try:
                found.update(read_names(self.fetch(url)))
            except Exception as exc:
                complete = False
                logger.warning("English names unavailable from %s: %s", url.split("/")[2], type(exc).__name__)
        self._names = {**self._names, **found}
        self._until = self.clock() + (DAY if complete else 600)
        return self._names


english_names = EnglishNames()
