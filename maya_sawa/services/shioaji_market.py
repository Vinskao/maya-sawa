import asyncio
import json
import logging
import os
import platform
import re
import time
from copy import deepcopy
from datetime import date, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import redis

from . import broker_contracts


logger = logging.getLogger(__name__)
TAIPEI_TZ = ZoneInfo("Asia/Taipei")
FUTURES_EXPIRY_ROLLOVER_TIME = (13, 45)


def resolve_shioaji_credentials() -> tuple[str | None, str | None]:
    """Pick the Shioaji API/secret key pair for the current machine.

    Local development uses a separate key per OS so two machines never share
    one session (Shioaji invalidates a key when another login reuses it):

    - macOS   -> SHIOAJI_LOCAL1_API_KEY / SHIOAJI_LOCAL1_SECRET_KEY
    - Windows -> SHIOAJI_LOCAL2_API_KEY / SHIOAJI_LOCAL2_SECRET_KEY

    If the OS-specific pair is not set (e.g. the Linux cloud deployment, where
    only the generic vars exist), fall back to SHIOAJI_API_KEY /
    SHIOAJI_SECRET_KEY. This means "local stage" is detected implicitly: the
    LOCAL* vars only live in local .env files.
    """
    system = platform.system()
    if system == "Darwin":
        prefix = "SHIOAJI_LOCAL1_"
    elif system == "Windows":
        prefix = "SHIOAJI_LOCAL2_"
    else:
        prefix = None

    if prefix:
        api_key = os.getenv(f"{prefix}API_KEY")
        secret_key = os.getenv(f"{prefix}SECRET_KEY")
        if api_key and secret_key:
            return api_key, secret_key

    return os.getenv("SHIOAJI_API_KEY"), os.getenv("SHIOAJI_SECRET_KEY")


class ShioajiNotConfiguredError(RuntimeError):
    pass


class ShioajiCacheUnavailableError(RuntimeError):
    pass


class ReadOnlyShioajiClient:
    """Expose only the Shioaji capabilities used by the market dashboard."""

    def __init__(self, api: Any, share_unit: Any = None) -> None:
        self._api = api
        self._share_unit = share_unit
        self.Contracts = api.Contracts
        self.stock_account = api.stock_account
        self.futopt_account = api.futopt_account

    def snapshots(self, contracts: list[Any]) -> Any:
        return self._api.snapshots(contracts)

    def usage(self) -> Any:
        return self._api.usage()

    def account_balance(self, account: Any) -> Any:
        return self._api.account_balance(account=account)

    def margin(self, account: Any) -> Any:
        return self._api.margin(account=account)

    def settlements(self, account: Any) -> Any:
        return self._api.settlements(account=account)

    def list_positions(self, account: Any) -> Any:
        return self._api.list_positions(account=account)

    def list_stock_positions(self) -> Any:
        return self._api.list_positions(
            account=self.stock_account,
            unit=self._share_unit,
        )

    def logout(self) -> Any:
        return self._api.logout()


def _has_price(row: dict[str, Any] | None) -> bool:
    try:
        return bool(row) and float(row.get("close") or 0) > 0
    except (TypeError, ValueError):
        return False


def _daily_close_quotes(instruments: list[dict[str, str]]) -> list[dict[str, Any]]:
    """Last stored official daily close (TWSE/TPEx for stocks, TAIFEX for futures) when no quote was ever saved."""
    from ..databases.market_history_db import market_history_db
    today = datetime.now(ZoneInfo("Asia/Taipei")).date()
    sources = {"stock": ["twse:daily-price", "tpex:daily-price"], "futures": ["taifex:daily-futures-price"]}
    rows = []
    for item in instruments:
        kind, code = item.get("productType"), str(item.get("code", "")).upper()
        points = market_history_db.history(code, today - timedelta(days=14), today, sources=sources.get(kind, []))["points"]
        closes = [(p, next((p["sources"][s] for s in sources.get(kind, []) if isinstance(p["sources"].get(s, {}).get("close"), (int, float))), None)) for p in points]
        closes = [(p, values) for p, values in closes if values and values["close"] > 0]
        if not closes:
            continue
        point, values = closes[-1]
        previous = closes[-2][1]["close"] if len(closes) > 1 else None
        change = values.get("change") if isinstance(values.get("change"), (int, float)) else (values["close"] - previous if previous else 0.0)
        base = values["close"] - change
        rows.append({"symbol": code, "name": point.get("name") or item.get("name") or code, "productType": kind,
                     "close": values["close"], "open": values.get("open", 0), "high": values.get("high", 0), "low": values.get("low", 0),
                     "change": change, "changePercent": round(change / base * 100, 2) if base else 0.0,
                     "volume": int(values.get("volume_shares") or values.get("volume_contracts") or 0),
                     "timestamp": f"{point['date']}T13:30:00+08:00"})
    return rows


_WARRANT_CODE = re.compile(r"(0[3-9]|7[0-3])\d{3}[0-9A-Z]")
_WARRANT_NAME = re.compile(r"[購售]\d")


def _is_warrant(code: str, name: str) -> bool:
    # ETFs also use six-character codes but start with "00", so they never match the ranges above.
    return bool(_WARRANT_CODE.fullmatch(code.upper())) or bool(_WARRANT_NAME.search(name))


def _stock_search_rank(row: dict[str, str], term: str) -> tuple:
    """Exact code/name first, then common stocks (4-digit codes), then names starting with the term, then ETFs."""
    code, name = row["code"].casefold(), row["name"].casefold()
    return (code != term and name != term, not (len(code) == 4 and code.isdigit()),
            not name.startswith(term), len(name), code)


# NT$ per index point (TAIFEX contract rules): TAIEX, mini and micro TAIEX; electronics and its mini; finance and its mini.
# The broker's contract data says nothing usable here (multiplier is 0).
INDEX_POINT_VALUES = {"TXF": 200, "MXF": 50, "TMF": 10, "EXF": 4000, "ZEF": 500, "FXF": 1000, "ZFF": 250}


class ShioajiMarketService:
    def __init__(self) -> None:
        self._api: Any = None
        self._login_lock = asyncio.Lock()
        self._request_lock = asyncio.Lock()
        self._refresh_task: asyncio.Task[None] | None = None
        self._quote_interval_seconds = max(900, int(os.getenv("SHIOAJI_QUOTE_CACHE_SECONDS", "900")))
        self._last_quote_attempt = float("-inf")
        self._last_futures_attempt = float("-inf")
        self._latest_quotes: dict[str, tuple[float, list[dict]]] = {}   # what the shared cache holds, by source
        self._last_usage_attempt = float("-inf")
        self._pending_quotes: list[dict] = []
        self._portfolio_cache_seconds = int(
            os.getenv("SHIOAJI_PORTFOLIO_CACHE_SECONDS", "1140")
        )
        self._last_portfolio_refresh = 0.0
        self._cache_prefix = os.getenv(
            "SHIOAJI_REDIS_CACHE_PREFIX",
            "maya-sawa:market",
        )
        self._redis = redis.Redis(
            host=os.getenv("REDIS_HOST", "127.0.0.1"),
            port=int(os.getenv("REDIS_CUSTOM_PORT", 6379)),
            password=(os.getenv("REDIS_PASSWORD") or "").strip() or None,
            db=int(os.getenv("SHIOAJI_REDIS_DB", "0")),
            decode_responses=True,
        )

    @property
    def configured(self) -> bool:
        api_key, secret_key = resolve_shioaji_credentials()
        return bool(api_key and secret_key)

    @property
    def portfolio_enabled(self) -> bool:
        # Account data is opt-in because the public dashboard has no user login.
        return os.getenv("SHIOAJI_PORTFOLIO_ENABLED", "false").lower() == "true"

    async def get_taiex_futures_quote(self) -> dict[str, Any]:
        return await self._get_cached_payload("TXF")

    async def get_dashboard_quotes(self, instruments: list[dict[str, str]]) -> list[dict[str, Any]]:
        """Never hits the broker (the background refresh owns that). Each instrument gets the best price on hand:
        live Redis cache -> last saved snapshot in PostgreSQL -> last stored daily close. `quoteSource` says which.
        """
        requested = {(item.get("productType"), str(item.get("code", "")).upper()) for item in instruments}
        if not requested:
            return []
        found: dict[tuple[str, str], dict[str, Any]] = {}

        def add(rows: list[dict[str, Any]] | None, source: str) -> None:
            for row in rows or []:
                key = (str(row.get("productType")), str(row.get("symbol", "")).upper())
                if key in requested and key not in found and _has_price(row):
                    found[key] = {**row, "quoteSource": source}
        try:
            add(await asyncio.to_thread(self._read_cached_payload, "DASHBOARD_QUOTES_V3"), "live")
        except redis.RedisError:
            logger.warning("Market quote cache unavailable; serving last PostgreSQL snapshot")

        def missing() -> list[dict[str, str]]:
            return [item for item in instruments if (item.get("productType"), str(item.get("code", "")).upper()) not in found]
        from ..databases.market_fundamentals_db import market_fundamentals_db
        if missing():
            add(await asyncio.to_thread(market_fundamentals_db.quote_snapshots, missing()), "snapshot")
        if missing():
            add(await asyncio.to_thread(_daily_close_quotes, missing()), "dailyClose")
        return list(found.values())

    async def search_contracts(self, query: str, product_type: str | None = None) -> list[dict[str, str]]:
        return await self._run_with_relogin(lambda api: self._search_contracts(api, query, product_type))

    async def get_mini_tsmc_futures_quote(self) -> dict[str, Any]:
        return await self._get_cached_payload("QFFR1")

    async def get_portfolio(self) -> dict[str, Any]:
        return await self._get_cached_payload("PORTFOLIO")

    async def get_usage(self) -> dict[str, Any]:
        return await self._get_cached_payload("USAGE")

    @staticmethod
    def _stock_underlying_code(contract: Any) -> str:
        kind = getattr(contract, "underlying_kind", "")
        kind = str(getattr(kind, "value", kind) or "").upper()
        code = str(getattr(contract, "underlying_code", "") or "").strip()
        return code if kind == "S" and code.isdigit() and len(code) == 4 else ""

    async def _get_cached_payload(self, key: str) -> dict[str, Any]:
        try:
            cached = await asyncio.to_thread(self._read_cached_payload, key)
        except redis.RedisError:
            cached = None
        if cached is not None:
            return cached
        from ..databases.market_fundamentals_db import market_fundamentals_db
        persisted = await asyncio.to_thread(market_fundamentals_db.quote_snapshots,
                                            [{"productType": "futures", "code": key}])
        if persisted:
            return persisted[0]
        raise ShioajiCacheUnavailableError(
            f"No persisted market snapshot available for {key}"
        )

    async def start_background_refresh(self) -> None:
        if self._refresh_task is not None and not self._refresh_task.done():
            return

        self._refresh_task = asyncio.create_task(self._refresh_loop())

    @staticmethod
    def _taiwan_only(items: list[dict[str, str]]) -> list[dict[str, str]]:
        return [item for item in items if str(item.get("market") or "TW").upper() == "TW"]

    @classmethod
    def quote_selection(cls, items: list[dict[str, str]]) -> list[dict[str, str]]:
        """The Taiwan instruments the refresh quotes, one per (type, code). The live quote cache is keyed by this exact list,
        so anything that reads those quotes (the dashboard events) must build its list the same way or it never hits the cache."""
        return list({(item.get("productType"), item.get("code", "").upper()): item for item in cls._taiwan_only(items)}.values())

    @staticmethod
    def _traded_this_week() -> list[dict[str, str]]:
        """Stocks held or traded since Monday stay quoted (and in the intraday alert scope) after they are sold."""
        try:
            from ..databases.market_dashboard_db import market_dashboard_db
            from .intraday_alerts import week_start
            return market_dashboard_db.traded_since(week_start(datetime.now(TAIPEI_TZ)))
        except Exception:
            logger.exception("This week's traded symbols unavailable")
            return []

    async def _refresh_quote_batch(self, selected: list[dict[str, str]]) -> list[dict]:
        from ..databases.market_fundamentals_db import market_fundamentals_db
        if not self._pending_quotes:
            now = time.monotonic()
            from . import futures_session, twse_quotes
            local = datetime.now(TAIPEI_TZ)
            broker = os.getenv("SHIOAJI_QUOTE_POLL_ENABLED", "false").lower() == "true"
            interval = self._quote_interval_seconds if broker else twse_quotes.INTERVAL_SECONDS
            quotes_due = now - self._last_quote_attempt >= interval and (broker or twse_quotes.collecting(local))
            futures_due = (not broker and self.configured and futures_session.session(local) is not None
                           and now - self._last_futures_attempt >= self._quote_interval_seconds)
            if not market_fundamentals_db.quote_storage_ready or not (quotes_due or futures_due):
                return []
            rows = []
            if quotes_due:
                self._last_quote_attempt = now
                rows = (await self._run_with_relogin(lambda api: self._fetch_dashboard_quotes(api, selected), retry=False) if broker
                        else await asyncio.to_thread(twse_quotes.fetch_taiwan_quotes, selected))
                self._latest_quotes["quotes"] = (now, [row for row in rows if _has_price(row)])
            if futures_due:
                self._last_futures_attempt = now
                try:
                    futures = await self._run_with_relogin(lambda api: self._fetch_futures_quotes(api, selected), retry=False)
                    self._latest_quotes["futures"] = (now, [row for row in futures if _has_price(row)])
                    rows = rows + futures
                except Exception:
                    logger.warning("Futures quotes unavailable; the stored prices stay", exc_info=True)
            self._pending_quotes = [row for row in rows if _has_price(row)]
        valid = self._pending_quotes
        if not valid:
            return []
        await asyncio.to_thread(market_fundamentals_db.save_quote_snapshots, valid)
        self._pending_quotes = []
        quotes = [{key: value for key, value in row.items() if key != "snapshotKey"} for row in valid]
        try:
            ttl = self._quote_interval_seconds + 60  # covers the longer (broker) interval
            for row, quote in zip(valid, quotes):
                if alias := row.get("snapshotKey"):
                    await asyncio.to_thread(self._write_cached_payload, alias, quote, ttl)
            current = [{key: value for key, value in row.items() if key != "snapshotKey"}
                       for taken, rows in self._latest_quotes.values() if time.monotonic() - taken < ttl for row in rows]
            await asyncio.to_thread(self._write_cached_payload, "DASHBOARD_QUOTES_V3", current or quotes, ttl)
        except redis.RedisError:
            logger.warning("Market quote Redis write failed; PostgreSQL snapshots are available")
        return quotes

    async def refresh_cache_now(self) -> None:
        if time.monotonic() - self._last_usage_attempt >= 3600:
            self._last_usage_attempt = time.monotonic()
            await self._refresh_payload("USAGE", self._fetch_usage_payload)
        try:
            from ..databases.market_dashboard_db import market_dashboard_db
            selected = market_dashboard_db.latest_auto().get("positions", []) + market_dashboard_db.custom_symbols() + market_dashboard_db.watch_symbols() + self._traded_this_week()
            japan = [item for item in selected if item.get("productType") == "stock" and str(item.get("market") or "").upper() == "JP"]
            us_holdings = [item for item in selected if item.get("productType") == "stock" and str(item.get("market") or "").upper() == "US"]
            selected = self.quote_selection(selected)  # Shioaji only knows Taiwan contracts; JP/US codes would match the wrong company
            valid_rows = await self._refresh_quote_batch(selected)
            if valid_rows:
                try:  # intraday ±5% / pullback alerts to Telegram (docs/INTRADAY_ALERTS.md); never blocks the refresh
                    from .intraday_alerts import intraday_alert_monitor
                    await intraday_alert_monitor.check([row for row in valid_rows if row.get("productType") != "index"])
                except Exception:
                    logger.exception("Intraday alert check failed (non-fatal)")
            try:  # Japanese holdings and this week's trades: Yahoo quotes, polled by the alert monitor (docs/INTRADAY_ALERTS.md)
                from .intraday_alerts import intraday_alert_monitor
                await intraday_alert_monitor.check_japan(list({item.get("code", "").upper(): item for item in japan}.values()))
            except Exception:
                logger.exception("Japan intraday alert check failed (non-fatal)")
            try:  # the rolling US watch list plus US holdings, from Yahoo (docs/US_WATCH.md)
                from .us_watch import us_watch_monitor
                await us_watch_monitor.refresh()
                us_items = await us_watch_monitor.items()
                followed = {item["code"] for item in us_items}
                us_items += [{"code": str(item.get("code", "")).upper(), "name": item.get("name") or "", "market": "US", "context": "持股"}
                             for item in us_holdings if str(item.get("code", "")).upper() not in followed]
                await intraday_alert_monitor.check_us(list({item["code"]: item for item in us_items}.values()))
            except Exception:
                logger.exception("US watch / intraday check failed (non-fatal)")
            try:  # every strong Taiwan stock, holding or not (docs/TW_WATCH.md)
                from .tw_watch import tw_watch_monitor
                await tw_watch_monitor.refresh({str(item.get("code", "")).upper() for item in selected if item.get("productType") == "stock"})
            except Exception:
                logger.exception("Taiwan strong-stock scan failed (non-fatal)")
            try:  # US names of a sector jumped and its Taiwan names are rising (docs/SECTOR_LINKAGE.md)
                from .sector_linkage import sector_linkage_monitor
                await sector_linkage_monitor.check()
            except Exception:
                logger.exception("Sector linkage check failed (non-fatal)")
            try:  # the TAIEX itself, from Yahoo
                await intraday_alert_monitor.check_index()
            except Exception:
                logger.exception("Index intraday alert check failed (non-fatal)")
            try:  # Taiwan and SOX moving together on volume, once after the close
                await intraday_alert_monitor.check_resonance()
            except Exception:
                logger.exception("Synchronised-move check failed (non-fatal)")
            try:  # the momentum rules' daily reading
                await intraday_alert_monitor.check_strategy()
            except Exception:
                logger.exception("Momentum strategy check failed (non-fatal)")
        except Exception:
            logger.exception("Failed to refresh dashboard quote snapshot (non-fatal)")
        portfolio_due = (
            time.monotonic() - self._last_portfolio_refresh
            >= self._portfolio_cache_seconds
        )
        if self.portfolio_enabled and portfolio_due:
            refreshed = await self._refresh_payload("PORTFOLIO", self._fetch_portfolio)
            if refreshed:
                self._last_portfolio_refresh = time.monotonic()
        if self._api is not None:
            await asyncio.to_thread(broker_contracts.keep)

    async def _refresh_loop(self) -> None:
        while True:
            try:
                await self.refresh_cache_now()
                await asyncio.sleep(60)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(60)
                continue

    async def close(self) -> None:
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            try:
                await self._refresh_task
            except asyncio.CancelledError:
                pass
            self._refresh_task = None
        await self._reset_api()

    async def _refresh_payload(self, key: str, fetcher: Any) -> bool:
        try:
            payload = await self._run_with_relogin(fetcher)
        except Exception:
            logger.exception("Failed to refresh Shioaji market payload: %s", key)
            return False
        if key == "PORTFOLIO":
            try:
                from ..databases.portfolio_history_db import portfolio_history_db
                from ..databases.market_dashboard_db import market_dashboard_db
                await asyncio.to_thread(portfolio_history_db.record_taiwan, payload)
                fixed_quote = await asyncio.to_thread(self._read_cached_payload, "TXF")
                # The automatic universe is shared across brokers. A Taiwan-only
                # background refresh must not erase overseas holdings between visits.
                selection_payload = deepcopy(payload)
                try:
                    from .ibkr_market import ibkr_market_service, merge_ibkr_into_portfolio
                    overseas = await ibkr_market_service.get_snapshot()  # cache/DB only
                    merge_ibkr_into_portfolio(selection_payload, overseas)
                except Exception:
                    logger.info('IBKR cached selection unavailable during Taiwan refresh')
                await asyncio.to_thread(market_dashboard_db.record_portfolio, selection_payload,
                                        fixed_quote.get("symbol") if fixed_quote else None)
            except Exception:
                logger.exception("Failed to record Taiwan portfolio/dashboard history (non-fatal)")
        try:
            await asyncio.to_thread(self._write_cached_payload, key, payload)
        except redis.RedisError:
            logger.exception("Failed to write Shioaji market payload to Redis: %s", key)
            return False
        return True

    async def _run_with_relogin(self, operation: Any, *, retry: bool = True) -> Any:
        async with self._request_lock:
            api = await self._get_api()
            try:
                return await asyncio.to_thread(operation, api)
            except Exception:
                # Shioaji sessions can be invalidated by another login using the
                # same key. Recreate the session once before surfacing the error.
                await self._reset_api()
                if not retry:
                    raise
                api = await self._get_api()
                return await asyncio.to_thread(operation, api)

    async def _reset_api(self) -> None:
        async with self._login_lock:
            api = self._api
            self._api = None
            if api is not None:
                try:
                    await asyncio.to_thread(api.logout)
                except Exception:
                    pass

    async def _get_api(self) -> Any:
        if self._api is not None:
            return self._api
        if not self.configured:
            raise ShioajiNotConfiguredError(
                "SHIOAJI_API_KEY and SHIOAJI_SECRET_KEY are required"
            )

        async with self._login_lock:
            if self._api is not None:
                return self._api
            self._api = await asyncio.to_thread(self._login)
            return self._api

    @staticmethod
    def _login() -> Any:
        try:
            import shioaji as sj
        except ImportError as exc:
            raise RuntimeError("Shioaji is not installed") from exc

        api_key, secret_key = resolve_shioaji_credentials()
        if not (api_key and secret_key):
            raise ShioajiNotConfiguredError(
                "SHIOAJI_API_KEY and SHIOAJI_SECRET_KEY are required"
            )
        broker_contracts.restore()   # without the files the login downloads the whole list again
        api = sj.Shioaji(simulation=os.getenv("SHIOAJI_SIMULATION", "false").lower() == "true")
        api.login(
            api_key=api_key,
            secret_key=secret_key,
            fetch_contract=True,
        )
        return ReadOnlyShioajiClient(api, share_unit=sj.Unit.Share)

    @staticmethod
    def _fetch_dashboard_quotes(api: Any, instruments: list[dict[str, str]]) -> list[dict[str, Any]]:
        found: dict[tuple[str, str], Any] = {}
        aliases = {}
        futures = None
        for instrument in instruments:
            code, kind = instrument["code"], instrument["productType"]
            if kind == "stock":
                try:
                    contract = api.Contracts.Stocks[code]
                except Exception:
                    continue
            else:
                if futures is None:
                    futures = list(ShioajiMarketService._iter_futures_contracts(api.Contracts.Futures))
                contract = next((item for item in futures if str(getattr(item, "code", "")).upper() == code.upper()), None)
                if contract is None:
                    continue
            found[(kind, str(contract.code).upper())] = contract
        for alias, resolve in (("TXF", ShioajiMarketService._nearest_txf_contract),
                               ("QFFR1", ShioajiMarketService._mini_tsmc_contract)):
            try:
                contract = resolve(api)
            except RuntimeError:
                continue
            identity = ("futures", str(contract.code).upper())
            found[identity] = contract
            aliases[identity] = alias
        for (kind, _), contract in list(found.items()):
            if kind != "futures":
                continue
            underlying = ShioajiMarketService._stock_underlying_code(contract)
            if underlying and ("stock", underlying) not in found:
                try:
                    found[("stock", underlying)] = api.Contracts.Stocks[underlying]
                except (KeyError, AttributeError):
                    continue
        if not found:
            return []
        snapshots = api.snapshots(list(found.values()))
        results = []
        for (identity, contract), snapshot in zip(found.items(), snapshots):
            result = ShioajiMarketService._snapshot_payload_from_snapshot(contract, snapshot)
            result["productType"] = identity[0]
            if identity in aliases:
                result["snapshotKey"] = aliases[identity]
            results.append(result)
        return results

    @staticmethod
    def _fetch_futures_quotes(api: Any, instruments: list[dict[str, str]]) -> list[dict[str, Any]]:
        """TXF's front month (also stored under the TXF alias) and every held contract, in one request."""
        wanted = {str(item.get("code") or "").upper() for item in instruments if item.get("productType") == "futures"}
        front = ShioajiMarketService._nearest_txf_contract(api)
        found = {str(contract.code).upper(): contract for contract in ShioajiMarketService._iter_futures_contracts(api.Contracts.Futures)
                 if str(getattr(contract, "code", "")).upper() in wanted}
        found[str(front.code).upper()] = front
        rows = []
        for contract, snapshot in zip(found.values(), api.snapshots(list(found.values()))):
            row = {**ShioajiMarketService._snapshot_payload_from_snapshot(contract, snapshot), "productType": "futures"}
            rows.append({**row, "snapshotKey": "TXF"} if contract is front else row)
        return rows

    @staticmethod
    def _search_contracts(api: Any, query: str, product_type: str | None) -> list[dict[str, str]]:
        term = query.strip().casefold()
        if not term:
            return []
        results: list[dict[str, str]] = []
        # Split mixed searches into separate buckets so stock/ warrant volume
        # cannot consume all result slots before futures are considered.
        stock_results: list[dict[str, str]] = []
        futures_results: list[dict[str, str]] = []
        if product_type in (None, "stock"):
            stocks = getattr(api.Contracts, "Stocks", None)
            candidates = ShioajiMarketService._iter_contracts(stocks) if stocks is not None else []
            for contract in candidates:
                code, name = str(getattr(contract, "code", "")), str(getattr(contract, "name", ""))
                security_type = getattr(contract, "security_type", "")
                security_type = str(getattr(security_type, "value", security_type) or "").upper()
                # Shioaji lists warrants under Stocks with security_type STK, so also match the TWSE/TPEx
                # warrant code ranges (listed 03xxxx–09xxxx, OTC 70xxxx–73xxxx) and 購/售 names.
                if security_type == "WRT" or _is_warrant(code, name):
                    continue
                if term in code.casefold() or term in name.casefold():
                    stock_results.append({"code": code, "name": name, "productType": "stock"})
        if product_type in (None, "futures"):
            seen: set[str] = set()
            futures = list(ShioajiMarketService._iter_futures_contracts(api.Contracts.Futures))
            contracts_by_code = {str(getattr(item, "code", "")).upper(): item for item in futures}
            for contract in futures:
                code, name = str(getattr(contract, "code", "")), str(getattr(contract, "name", ""))
                if not code or (term not in code.casefold() and term not in name.casefold()):
                    continue
                # R1/R2 are rolling aliases, not stable historical identities.
                target_code = str(getattr(contract, "target_code", "") or "").strip()
                is_rolling_alias = len(code) >= 2 and code[-2].upper() == "R" and code[-1] in "12"
                canonical_code = target_code if is_rolling_alias and target_code else code
                canonical_contract = contracts_by_code.get(canonical_code.upper(), contract)
                if canonical_code.upper() in seen:
                    continue
                seen.add(canonical_code.upper())
                underlying_code = ShioajiMarketService._stock_underlying_code(canonical_contract)
                futures_results.append({"code": canonical_code,
                    "name": str(getattr(canonical_contract, "name", "") or name),
                    "productType": "futures",
                    "deliveryMonth": str(getattr(canonical_contract, "delivery_month", "") or ""),
                    **({"underlyingCode": underlying_code}
                       if underlying_code else {})})
        key = lambda row: (row["code"], row["productType"])
        stock_results.sort(key=lambda row: _stock_search_rank(row, term))
        if product_type == "stock":
            return stock_results[:20]
        if product_type == "futures":
            return sorted(futures_results, key=key)[:20]
        # Keep useful coverage of both product classes for an unfiltered
        # search. Futures keep their own 10 slots even with many stock matches.
        return stock_results[:10] + sorted(futures_results, key=key)[:10]

    @staticmethod
    def _snapshot_payload_from_snapshot(contract: Any, snapshot: Any) -> dict[str, Any]:
        payload = {
            "symbol": str(contract.code), "name": str(getattr(contract, "name", "") or ""),
            "deliveryMonth": getattr(contract, "delivery_month", None),
            "close": float(snapshot.close or 0), "open": float(snapshot.open or 0),
            "high": float(snapshot.high or 0), "low": float(snapshot.low or 0),
            "change": float(getattr(snapshot, "change_price", 0) or 0),
            "changePercent": float(getattr(snapshot, "change_rate", 0) or 0),
            "volume": int(snapshot.total_volume or snapshot.volume or 0),
            "timestamp": ShioajiMarketService._format_timestamp(snapshot.ts),
            "fetchedAt": datetime.now(timezone.utc).isoformat(), "source": "Sinopac Shioaji",
        }
        # Shares traded = total traded amount / volume-weighted average price. Snapshot volume units (lots vs shares)
        # differ by product, so volume alerts never use them directly (docs/INTRADAY_ALERTS.md).
        amount, average = float(getattr(snapshot, "total_amount", 0) or 0), float(getattr(snapshot, "average_price", 0) or 0)
        payload["volumeShares"] = round(amount / average) if amount > 0 and average > 0 else None
        underlying_code = ShioajiMarketService._stock_underlying_code(contract)
        if underlying_code:
            payload["underlyingCode"] = underlying_code
        return payload

    @staticmethod
    def _fetch_usage_payload(api: Any) -> dict[str, Any]:
        usage = api.usage()
        mb = 1024 * 1024
        return {
            "connections": int(getattr(usage, "connections", 0) or 0),
            "bytes": int(getattr(usage, "bytes", 0) or 0),
            "limitBytes": int(getattr(usage, "limit_bytes", 0) or 0),
            "remainingBytes": int(getattr(usage, "remaining_bytes", 0) or 0),
            "usedMb": round((getattr(usage, "bytes", 0) or 0) / mb, 2),
            "limitMb": round((getattr(usage, "limit_bytes", 0) or 0) / mb, 2),
            "remainingMb": round((getattr(usage, "remaining_bytes", 0) or 0) / mb, 2),
            "fetchedAt": datetime.now(timezone.utc).isoformat(),
            "source": "Sinopac Shioaji",
        }

    @staticmethod
    def _fetch_portfolio(api: Any) -> dict[str, Any]:
        balance = None
        balance_error = None
        try:
            balance = api.account_balance(account=api.stock_account)
        except Exception as exc:
            balance_error = ShioajiMarketService._public_account_error(exc)
        cash = (
            float(getattr(balance, "acc_balance", 0) or 0)
            if balance is not None
            else None
        )
        pending_settlement = 0.0
        if cash is not None:
            # The bank balance lags trades by T+2; add the unsettled buy (-) / sell (+) amounts.
            try:
                settlements = list(api.settlements(api.stock_account) or [])
                pending_settlement = sum(
                    float(getattr(item, "amount", 0) or 0)
                    for item in settlements
                    if int(getattr(item, "T", 0) or 0) > 0
                )
            except Exception as exc:
                logger.warning("Shioaji settlements unavailable: %s", ShioajiMarketService._public_account_error(exc))
                pending_settlement = 0.0
            cash += pending_settlement
        try:
            stock_positions = api.list_stock_positions()
        except Exception as exc:
            stock_positions = []
            stock_error = ShioajiMarketService._public_account_error(exc)
        else:
            stock_error = None

        stock_position_payloads: list[dict[str, Any]] = []
        for position in stock_positions:
            quantity = int(getattr(position, "quantity", 0) or 0)
            average_price = float(getattr(position, "price", 0) or 0)
            pnl = float(getattr(position, "pnl", 0) or 0)
            cost_value = average_price * quantity
            market_value = max(cost_value + pnl, 0)
            last_price = market_value / quantity if quantity else 0
            code = str(getattr(position, "code", ""))
            try:
                stock_name = str(getattr(api.Contracts.Stocks[code], "name", "") or "")
            except Exception:
                stock_name = ""
            stock_position_payloads.append(
                ShioajiMarketService._position_payload(
                    position,
                    "stock",
                    market_value,
                    allocation_value=market_value,
                    last_price=last_price,
                    name=stock_name,
                )
            )

        futures_margin = None
        futures_margin_error = None
        try:
            futures_margin = api.margin(api.futopt_account)
        except Exception as exc:
            futures_margin_error = ShioajiMarketService._public_account_error(exc)

        try:
            futures_positions = api.list_positions(api.futopt_account)
        except Exception as exc:
            futures_positions = []
            futures_error = ShioajiMarketService._public_account_error(exc)
        else:
            futures_error = None

        futures_position_payloads: list[dict[str, Any]] = []
        for position in futures_positions:
            code = str(getattr(position, "code", ""))
            contract = ShioajiMarketService._find_contract_by_code(api, code)
            contract_name = str(getattr(contract, "name", "") or "")
            last_price = float(getattr(position, "last_price", 0) or 0)
            contract_value, contract_size_shares, valuation_formula = (
                ShioajiMarketService._futures_contract_value_details(
                position,
                contract=contract,
                contract_name=contract_name,
            )
            )
            payload = ShioajiMarketService._position_payload(
                position,
                "futures",
                market_value=contract_value,
                allocation_value=contract_value,
                last_price=last_price,
                name=contract_name,
                contract_size_shares=contract_size_shares,
                valuation_formula=valuation_formula,
            )
            if point_value := INDEX_POINT_VALUES.get(code[:3].upper()):
                payload["pointValue"] = point_value
            elif contract_size_shares and getattr(contract, "underlying_code", None):
                payload["underlyingCode"] = str(contract.underlying_code)
            futures_position_payloads.append(payload)

        positions = stock_position_payloads + futures_position_payloads
        stock_market_value = sum(item["allocationValue"] for item in stock_position_payloads)
        # Net: a short takes exposure away. Added up without the sign, a hedge looked like more leverage (2026-12-28).
        futures_contract_exposure = sum(
            -item["allocationValue"] if item["signedQuantity"] < 0 else item["allocationValue"] for item in futures_position_payloads
        )
        total_position_exposure = stock_market_value + futures_contract_exposure
        total_pnl = sum(item["pnl"] for item in positions)
        futures_equity = float(getattr(futures_margin, "equity", 0) or 0)
        futures_available_cash = float(getattr(futures_margin, "available_margin", 0) or 0)
        display_cash = (
            cash + futures_available_cash
            if cash is not None
            else None
        )
        total_assets = (
            cash + stock_market_value + futures_equity
            if cash is not None
            else None
        )
        leverage_ratio = (
            round(
                (futures_contract_exposure + stock_market_value + cash) / total_assets,
                4,
            )
            if cash is not None and total_assets and total_assets > 0
            else None
        )
        percentage_base = total_assets or total_position_exposure
        for item in positions:
            item["assetPercentage"] = (
                round(item["allocationValue"] / percentage_base * 100, 2)
                if percentage_base > 0
                else 0
            )

        return {
            "cashBalance": round(display_cash, 2) if display_cash is not None else None,
            "stockCashBalance": (cash - pending_settlement) if cash is not None else None,
            "pendingSettlement": round(pending_settlement, 2),
            "futuresAvailableCash": round(futures_available_cash, 2),
            "balanceAvailable": balance is not None,
            "balanceError": balance_error,
            "accountErrors": {
                key: value for key, value in {
                    "stock": stock_error,
                    "futures": futures_error,
                    "futuresMargin": futures_margin_error,
                }.items() if value
            },
            "balanceDate": str(getattr(balance, "date", "") or "") if balance else "",
            "totalAssetsEstimated": round(total_assets, 2) if total_assets is not None else None,
            "totalPositionExposure": round(total_position_exposure, 2),
            "stockMarketValue": round(stock_market_value, 2),
            "futuresContractExposure": round(futures_contract_exposure, 2),
            "futuresEquity": round(futures_equity, 2),
            "leverageRatio": leverage_ratio,
            "totalPnl": round(total_pnl, 2),
            "summaryFormulas": {
                "cashBalance": (
                    f"{int(cash):,} + {int(futures_available_cash):,}"
                    if cash is not None
                    else None
                ),
                "totalAssetsEstimated": (
                    f"{int(cash):,} + {int(stock_market_value):,} + {int(futures_equity):,}"
                    if cash is not None
                    else None
                ),
                "totalPnl": " + ".join(
                    f"{str(item.get('name') or item.get('code') or '?')} {item['pnl']:+,.0f}"
                    for item in positions
                ) or "0",
                "leverageRatio": (
                    f"({int(futures_contract_exposure):,} + {int(stock_market_value):,} + {int(cash):,}) / "
                    f"({int(futures_equity):,} + {int(stock_market_value):,} + {int(cash):,})"
                    if cash is not None and total_assets and total_assets > 0
                    else None
                ),
            },
            "positionCount": len(positions),
            "cashPercentage": (
                round(display_cash / total_assets * 100, 2)
                if display_cash is not None and total_assets and total_assets > 0
                else 0
            ),
            "positions": positions,
            "stockPositions": stock_position_payloads,
            "futuresPositions": futures_position_payloads,
            "futuresSummary": {
                "equity": futures_equity,
                "equityAmount": float(getattr(futures_margin, "equity_amount", 0) or 0),
                "availableMargin": futures_available_cash,
                "openPositionPnl": float(getattr(futures_margin, "future_open_position", 0) or 0),
                "maintenanceMargin": float(getattr(futures_margin, "maintenance_margin", 0) or 0),
                "initialMargin": float(getattr(futures_margin, "initial_margin", 0) or 0),
                "positionCount": len(futures_position_payloads),
            },
            "fetchedAt": datetime.now(timezone.utc).isoformat(),
            "source": "Sinopac Shioaji",
            "valuationNote": (
                "Stock cash plus stock market value plus futures equity"
                if cash is not None
                else "Stock and futures exposure only; cash balance unavailable"
            ),
        }

    @staticmethod
    def _position_payload(
        position: Any,
        product_type: str,
        market_value: float,
        allocation_value: float | None = None,
        last_price: float | None = None,
        name: str = "",
        contract_size_shares: int | None = None,
        valuation_formula: str | None = None,
    ) -> dict[str, Any]:
        direction = getattr(position, "direction", "")
        payload = {
            "code": str(getattr(position, "code", "")),
            "name": name,
            "productType": product_type,
            "direction": str(getattr(direction, "value", direction)),
            "quantity": int(getattr(position, "quantity", 0) or 0),
            "signedQuantity": ShioajiMarketService._signed_quantity(position),
            "ydQuantity": int(getattr(position, "yd_quantity", 0) or 0),
            "averagePrice": float(getattr(position, "price", 0) or 0),
            "lastPrice": round(
                last_price
                if last_price is not None
                else float(getattr(position, "last_price", 0) or 0),
                4,
            ),
            "pnl": float(getattr(position, "pnl", 0) or 0),
            "marketValue": round(market_value, 2),
            "allocationValue": round(
                allocation_value if allocation_value is not None else market_value,
                2,
            ),
        }
        if contract_size_shares is not None:
            payload["contractSizeShares"] = contract_size_shares
        if valuation_formula:
            payload["valuationFormula"] = valuation_formula
        return payload

    @staticmethod
    def _futures_contract_shares(
        code: str,
        contract: Any | None = None,
        contract_name: str = "",
    ) -> int | None:
        resolved_name = contract_name or str(getattr(contract, "name", "") or "")
        underlying_kind = str(getattr(contract, "underlying_kind", "") or "").upper()
        underlying_code = str(getattr(contract, "underlying_code", "") or "")
        if underlying_kind == "S":
            return 100 if "小型" in resolved_name else 2000
        if not underlying_kind and underlying_code.isdigit() and len(underlying_code) == 4:
            return 100 if "小型" in resolved_name else 2000
        return None

    @staticmethod
    def _futures_contract_value_details(
        position: Any,
        contract: Any | None = None,
        contract_name: str = "",
    ) -> tuple[float, int | None, str]:
        code = str(getattr(position, "code", "") or "")
        contract_shares = ShioajiMarketService._futures_contract_shares(
            code,
            contract=contract,
            contract_name=contract_name,
        )
        quantity = abs(int(getattr(position, "quantity", 0) or 0))
        last_price = float(getattr(position, "last_price", 0) or 0)
        if contract_shares and quantity > 0 and last_price > 0:
            contract_value = contract_shares * quantity * last_price
            return (
                float(contract_value),
                contract_shares,
                f"{quantity} * {last_price:g} * {contract_shares}",
            )
        if point_value := INDEX_POINT_VALUES.get(code[:3].upper()):
            return float(point_value * quantity * last_price), None, f"{quantity} * {last_price:g} * {point_value}"
        fallback_value = float(abs(getattr(position, "last_price", 0) or 0) * quantity)
        return fallback_value, None, f"{quantity} * {last_price:g}"

    @staticmethod
    def _futures_contract_value(
        position: Any,
        contract: Any | None = None,
        contract_name: str = "",
    ) -> float:
        value, _contract_shares, _formula = ShioajiMarketService._futures_contract_value_details(
            position,
            contract=contract,
            contract_name=contract_name,
        )
        return value

    @staticmethod
    def _signed_quantity(position: Any) -> int:
        quantity = int(getattr(position, "quantity", 0) or 0)
        direction = str(getattr(getattr(position, "direction", ""), "value", getattr(position, "direction", "")))
        return -quantity if direction.lower() == "sell" else quantity

    @staticmethod
    def _public_account_error(exc: Exception) -> str:
        message = str(exc)
        if "Account Not Acceptable" in message:
            return "Account Not Acceptable"
        return "Account data unavailable"

    def _redis_key(self, key: str) -> str:
        return f"{self._cache_prefix}:{key.lower()}"

    def _read_cached_payload(self, key: str) -> dict[str, Any] | None:
        raw = self._redis.get(self._redis_key(key))
        if not raw:
            return None
        envelope = json.loads(raw)
        return envelope["payload"]

    def _write_cached_payload(self, key: str, payload: dict[str, Any], ttl_seconds: int | None = None) -> None:
        envelope = {
            "cachedAt": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }
        serialized = json.dumps(envelope, ensure_ascii=True)
        if ttl_seconds:
            self._redis.set(self._redis_key(key), serialized, ex=ttl_seconds)
        else:
            self._redis.set(self._redis_key(key), serialized)

    @staticmethod
    def _nearest_txf_contract(api: Any, now: datetime | None = None) -> Any:
        contracts = [
            contract
            for contract in api.Contracts.Futures.TXF
            if getattr(contract, "delivery_date", None)
            and getattr(contract, "code", "").upper().startswith("TXF")
        ]
        if not contracts:
            raise RuntimeError("No active TXF contracts returned by Shioaji")

        active = [
            contract
            for contract in contracts
            if ShioajiMarketService._is_active_futures_contract(contract, now)
        ]
        candidates = active or contracts
        return min(
            candidates,
            key=ShioajiMarketService._contract_sort_key,
        )

    @staticmethod
    def _mini_tsmc_contract(api: Any, now: datetime | None = None) -> Any:
        qff_contracts = list(getattr(api.Contracts.Futures, "QFF", []) or [])
        candidates = [
            contract
            for contract in qff_contracts
            if str(getattr(contract, "underlying_code", "")) == "2330"
        ]
        if not candidates:
            raise RuntimeError("QFFR1 mini TSMC futures contract was not returned")
        return ShioajiMarketService._nearest_contract(candidates, now)

    @staticmethod
    def _nearest_contract(contracts: list[Any], now: datetime | None = None) -> Any:
        dated = [
            contract for contract in contracts
            if getattr(contract, "delivery_date", None)
        ]
        if not dated:
            return contracts[0]
        active = [
            contract for contract in dated
            if ShioajiMarketService._is_active_futures_contract(contract, now)
        ]
        return min(
            active or dated,
            key=ShioajiMarketService._contract_sort_key,
        )

    @staticmethod
    def _is_active_futures_contract(contract: Any, now: datetime | None = None) -> bool:
        current = now.astimezone(TAIPEI_TZ) if now else datetime.now(TAIPEI_TZ)
        delivery_date = ShioajiMarketService._parse_date(contract.delivery_date)
        if delivery_date > current.date():
            return True
        if delivery_date < current.date():
            return False
        return (current.hour, current.minute) < FUTURES_EXPIRY_ROLLOVER_TIME

    @staticmethod
    def _contract_sort_key(contract: Any) -> tuple[date, bool]:
        code = str(getattr(contract, "code", "")).upper()
        is_continuous = len(code) >= 2 and code[-2] == "R" and code[-1].isdigit()
        return ShioajiMarketService._parse_date(contract.delivery_date), is_continuous

    @staticmethod
    def _find_contract_by_code(api: Any, code: str) -> Any:
        futures = getattr(api.Contracts, "Futures", None)
        if futures is None:
            return None
        for contract in ShioajiMarketService._iter_futures_contracts(futures):
            if str(getattr(contract, "code", "")) == code:
                return contract
        return None

    @staticmethod
    def _iter_futures_contracts(futures: Any):
        seen_ids: set[int] = set()

        def yield_contracts_from_group(group: Any):
            group_id = id(group)
            if group_id in seen_ids:
                return
            seen_ids.add(group_id)

            values = group.values() if hasattr(group, "values") else group
            try:
                for item in values:
                    if isinstance(item, str):
                        continue
                    if getattr(item, "code", None) is not None:
                        yield item
                    elif hasattr(item, "values") or not isinstance(item, (str, bytes)):
                        yield from yield_contracts_from_group(item)
            except TypeError:
                return

        try:
            for group in futures:
                yield from yield_contracts_from_group(group)
        except TypeError:
            pass

        for group_name in dir(futures):
            if group_name.startswith("_"):
                continue
            try:
                group = getattr(futures, group_name)
                yield from yield_contracts_from_group(group)
            except (TypeError, AttributeError):
                continue

    _iter_contracts = _iter_futures_contracts

    @staticmethod
    def _parse_date(value: Any) -> date:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        return datetime.strptime(str(value).replace("/", "-"), "%Y-%m-%d").date()

    @staticmethod
    def _format_timestamp(value: Any) -> str | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=TAIPEI_TZ).isoformat()
            return value.astimezone(TAIPEI_TZ).isoformat()
        if isinstance(value, (int, float)):
            divisor = 1_000_000_000 if value > 10_000_000_000 else 1
            # Shioaji snapshots expose ts as an epoch-like integer whose wall-clock
            # value already matches Taiwan market time, so we preserve the local
            # clock reading and attach the Taipei offset instead of shifting it.
            local_clock = datetime.fromtimestamp(value / divisor, tz=timezone.utc).replace(tzinfo=TAIPEI_TZ)
            return local_clock.isoformat()
        return str(value)


shioaji_market_service = ShioajiMarketService()
