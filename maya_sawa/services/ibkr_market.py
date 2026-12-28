"""Interactive Brokers Client Portal API (CPAPI v1) integration.

Unlike Shioaji (API-key based), CPAPI requires a stateful Client Portal Gateway
that is authenticated through a browser login. This service only *reads* from a
gateway that is already running and authenticated; it never handles credentials.

Caching mirrors ``shioaji_market.py``: a background loop fetches a fresh snapshot
from the gateway and writes it to Redis, and request handlers only ever read the
cached payload. A second loop pings the gateway once a minute, which keeps the
market-data session open, so the human only needs to re-authenticate (2FA) when
the session hard-expires (~24h).

Locally the gateway runs at https://localhost:5050 (port 5000 collides with the
macOS AirPlay receiver). In the cluster the gateway URL is provided via env.
"""

import asyncio
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import redis

from ..databases.ibkr_research_db import get_ibkr_research_db
from .ibkr_research import ibkr_research_collector

logger = logging.getLogger(__name__)

# Live USD->TWD rate, no API key required. Falls back to FX_FALLBACK on failure.
_FX_FALLBACK_USD_TWD = 31.5


_PING_SECONDS = 60
REOPEN_MINUTES = (10, 30, 60, 120)  # after the first, second, third and every later opening of the same login


def reopen_due(note: dict, login: int | None, now: datetime) -> bool:
    """Open the market-data session: at once for a new login, after a growing wait when the same login dropped."""
    if login is None:
        return False
    if login != note.get('initializedFor') or not note.get('openedAt'):
        return True
    wait = REOPEN_MINUTES[min(int(note.get('tries') or 1), len(REOPEN_MINUTES)) - 1]
    return now - datetime.fromisoformat(note['openedAt']) >= timedelta(minutes=wait)


def daily_nav(answer: dict) -> dict[str, float]:
    """{date: net value} from POST /pa/performance; {} when it is not in the account's base currency (USD) or empty."""
    nav = answer.get('nav') or {}
    series = (nav.get('data') or [{}])[0]
    if series.get('baseCurrency', 'USD') != 'USD':
        return {}
    return {f"{d[:4]}-{d[4:6]}-{d[6:8]}": float(v) for d, v in zip(nav.get('dates') or [], series.get('navs') or []) if v}


class IbkrNotConfiguredError(RuntimeError):
    """IBKR integration is disabled via configuration."""


class IbkrCacheUnavailableError(RuntimeError):
    """Redis cache is unreachable or holds no IBKR snapshot yet."""


class IbkrUnavailableError(RuntimeError):
    """Gateway is unreachable or the session is not authenticated."""


class IbkrMarketService:
    def __init__(self) -> None:
        self._refresh_task: asyncio.Task[None] | None = None
        self._ping_task: asyncio.Task[None] | None = None
        self._cached_account_id: str | None = None
        self._cache_seconds = int(os.getenv("IBKR_REFRESH_SECONDS", "240"))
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
    def enabled(self) -> bool:
        return os.getenv("IBKR_ENABLED", "false").lower() == "true"

    @property
    def gateway_url(self) -> str:
        return os.getenv("IBKR_GATEWAY_URL", "https://localhost:5050").rstrip("/")

    @property
    def _base(self) -> str:
        return f"{self.gateway_url}/v1/api"

    # ----- public, cache-backed -------------------------------------------------

    async def get_snapshot(self) -> dict[str, Any]:
        """Return the cached IBKR snapshot (USD + TWD-converted figures)."""
        if not self.enabled:
            raise IbkrNotConfiguredError("IBKR integration is disabled")
        try:
            cached = await asyncio.to_thread(self._read_cached_payload, "IBKR")
        except redis.RedisError:
            cached = None
        if cached is None:
            saved = await asyncio.to_thread(get_ibkr_research_db().latest, 'ACCOUNT', 'PRIVATE', 'portfolio')
            if not saved:
                raise IbkrCacheUnavailableError("No persisted IBKR snapshot available")
            cached = saved['payload']
        return cached

    async def start_background_refresh(self) -> None:
        if not self.enabled:
            return
        if self._refresh_task is not None and not self._refresh_task.done():
            return
        self._refresh_task = asyncio.create_task(self._refresh_loop())
        self._ping_task = asyncio.create_task(self._ping_loop())

    async def refresh_cache_now(self) -> bool:
        try:
            snapshot = await self._fetch_snapshot_live()
        except (IbkrNotConfiguredError, IbkrUnavailableError) as exc:
            logger.warning("IBKR refresh skipped: %s", exc)
            return False
        except Exception:
            logger.exception("Unexpected error fetching IBKR snapshot")
            return False
        try:
            stamp = datetime.now(timezone.utc)
            period = stamp.strftime('%Y-%m-%dT%H:') + str(stamp.minute // 15 * 15).zfill(2)
            await asyncio.to_thread(get_ibkr_research_db().save, 'ACCOUNT', 'PRIVATE', 0, 'portfolio', snapshot, period=period)
        except Exception:
            logger.exception("IBKR persistence failed; snapshot will not be treated as collected")
            return False
        try:
            await asyncio.to_thread(self._write_cached_payload, "IBKR", snapshot)
        except redis.RedisError:
            logger.exception("Failed to write IBKR snapshot to Redis")
        return True

    async def refresh_performance(self, now: datetime | None = None) -> bool:
        """IBKR's own net value per day of the past year, about once a day. Our snapshots began on 2026-10-16 and miss
        days without a login; this has every day, so the return over all accounts (account_series) needs no guess."""
        now = now or datetime.now(timezone.utc)
        db = get_ibkr_research_db()
        last = await asyncio.to_thread(db.latest, 'ACCOUNT', 'PRIVATE', 'performance', successful=False)
        rest = timedelta(hours=20 if last and last['status'] == 'ok' else 6)
        if last and now - datetime.fromisoformat(last['fetchedAt']) < rest:
            return False
        try:
            async with self._client() as client:
                account = await self._resolve_account_id(client)
                resp = await client.post(f"{self._base}/pa/performance", json={'acctIds': [account], 'period': '1Y'})
                resp.raise_for_status()
                nav = daily_nav(resp.json())
        except Exception as exc:
            logger.warning("IBKR daily net value not read: %s", type(exc).__name__)
            nav = {}
        await asyncio.to_thread(db.save, 'ACCOUNT', 'PRIVATE', 0, 'performance', {'currency': 'USD', 'nav': nav},
                                status='ok' if nav else 'unavailable')
        return bool(nav)

    async def market_data_session(self) -> tuple[bool, bool]:
        """(live, resumed) for the gateway's market-data session, recorded for market_automation.

        Portfolio reads keep working after this session lapses ("no bridge"), so it is checked on its own.
        Only authenticated observations count as successful, so `latest` is the last time it was live.

        A browser login only signs in to the portal; the market-data session still needs
        POST /iserver/auth/ssodh/init (`reopen_due` says when). It is never sent while another session competes, and
        after a drop only with growing waits, so the owner's phone or TWS is not thrown out again and again.
        """
        db = get_ibkr_research_db()
        previous = await asyncio.to_thread(db.latest, 'ACCOUNT', 'PRIVATE', 'iserver_session', successful=False)
        note = {k: v for k, v in ((previous or {}).get('payload') or {}).items() if k in ('initializedFor', 'openedAt', 'tries')}
        now = datetime.now(timezone.utc)
        try:
            async with self._client() as client:
                state = await self._auth_status(client)
                if not self._live(state) and not state.get('competing'):
                    login = await self._login_time(client)
                    if reopen_due(note, login, now):
                        tries = int(note.get('tries') or 0) + 1 if login == note.get('initializedFor') else 1
                        note = {'initializedFor': login, 'openedAt': now.isoformat(), 'tries': tries}
                        logger.info("IBKR market-data session: opening it, try %s of this login", tries)
                        await client.post(f"{self._base}/iserver/auth/ssodh/init", json={'publish': True, 'compete': True})
                        state = await self._auth_status(client)
            live = self._live(state)
        except Exception:
            live = False
        await asyncio.to_thread(db.save, 'ACCOUNT', 'PRIVATE', 0, 'iserver_session',
                                {'authenticated': live, **self.session_note(note, live, now)}, status='ok' if live else 'unavailable')
        return live, live and (previous is None or previous['status'] != 'ok')

    @staticmethod
    def session_note(note: dict, live: bool, now: datetime) -> dict:
        """What to remember about the last opening; after an hour of working session the waits start over."""
        opened = note.get('openedAt')
        if live and opened and now - datetime.fromisoformat(opened) > timedelta(hours=1):
            return {**note, 'tries': 1}
        return note

    @staticmethod
    def _live(state: dict) -> bool:
        return bool(state.get('authenticated')) and bool(state.get('connected'))

    async def _auth_status(self, client) -> dict:
        resp = await client.post(f"{self._base}/iserver/auth/status")
        resp.raise_for_status()
        return resp.json()

    async def _login_time(self, client) -> int | None:
        """AUTH_TIME of the current browser login, or None when nobody is signed in."""
        try:
            resp = await client.get(f"{self._base}/sso/validate")
            resp.raise_for_status()
            return resp.json().get('AUTH_TIME')
        except Exception:
            return None

    async def refresh_once(self) -> None:
        if not await self.refresh_cache_now():
            return
        await self.refresh_performance()
        try:
            live, resumed = await self.market_data_session()
            if live:
                snapshot = await self.get_snapshot()
                await ibkr_research_collector.collect(self, snapshot.get('positions', []), retry_failed=resumed)
        except Exception:
            logger.exception("IBKR research collection failed; portfolio remains available")
        try:
            # Fresh overseas bars may make an analysis routine due, and the status drives the login prompt.
            from . import market_automation
            await market_automation.check(market_automation.automation_store(), market_automation.IbkrSource())
        except Exception:
            logger.exception("Market routine check failed")

    async def _refresh_loop(self) -> None:
        while True:
            try:
                await self.refresh_once()
                await asyncio.sleep(self._cache_seconds)
            except asyncio.CancelledError:
                raise
            except Exception:
                await asyncio.sleep(self._cache_seconds)
                continue

    async def _ping_loop(self) -> None:
        """Keep the market-data session open. IBKR closes it after five minutes without a call and asks for POST /tickle
        about once a minute; portfolio reads do not count. A ping neither signs in nor takes the session from the phone."""
        while True:
            await asyncio.sleep(_PING_SECONDS)
            try:
                async with self._client() as client:
                    (await client.post(f"{self._base}/tickle")).raise_for_status()
            except Exception as exc:  # signed out or restarting: the refresh loop reports it, the next ping tries again
                logger.debug("IBKR ping failed: %s", type(exc).__name__)

    async def close(self) -> None:
        for task in (self._refresh_task, self._ping_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        self._refresh_task = self._ping_task = None

    # ----- gateway fetch --------------------------------------------------------

    def _client(self) -> httpx.AsyncClient:
        # Gateway uses a self-signed cert; verify=False is expected here.
        return httpx.AsyncClient(verify=False, timeout=10.0)

    async def _resolve_account_id(self, client: httpx.AsyncClient) -> str:
        configured = os.getenv("IBKR_ACCOUNT_ID")
        if configured:
            return configured
        if self._cached_account_id:
            return self._cached_account_id
        resp = await client.get(f"{self._base}/portfolio/accounts")
        resp.raise_for_status()
        accounts = resp.json()
        if not accounts:
            raise IbkrUnavailableError("No IBKR accounts returned by the gateway")
        self._cached_account_id = str(accounts[0]["accountId"])
        return self._cached_account_id

    async def _fetch_fx(
        self, client: httpx.AsyncClient
    ) -> tuple[dict[str, float], str]:
        """Return {currency: TWD-per-unit} and the rate source."""
        override = os.getenv("USD_TWD_RATE")
        if override:
            try:
                return {"USD": float(override)}, "manual"
            except ValueError:
                logger.warning("Invalid USD_TWD_RATE=%r, ignoring", override)
        fx_url = os.getenv("IBKR_FX_URL", "https://open.er-api.com/v6/latest/USD")
        try:
            resp = await client.get(fx_url)
            resp.raise_for_status()
            # rates[CUR] = units of CUR per 1 USD; TWD per 1 CUR = rates[TWD]/rates[CUR].
            rates = resp.json()["rates"]
            twd_per_usd = float(rates["TWD"])
            to_twd = {
                cur: twd_per_usd / float(value)
                for cur, value in rates.items()
                if value
            }
            return to_twd, "live"
        except Exception as exc:  # noqa: BLE001 - fall back to a sane default
            logger.warning("FX fetch failed (%s); trying Yahoo", type(exc).__name__)
        try:
            return await self._yahoo_fx(client), "yahoo"
        except Exception as exc:  # noqa: BLE001
            logger.warning("Yahoo FX failed (%s); using USD fallback only", type(exc).__name__)
            return {"USD": _FX_FALLBACK_USD_TWD}, "fallback"

    @staticmethod
    async def _yahoo_fx(client: httpx.AsyncClient) -> dict[str, float]:
        """Same shape as above for the currencies a position can be in; TWD is required."""
        per_usd = {}
        for code in ("TWD", "JPY", "KRW", "HKD", "EUR"):
            resp = await client.get(f"https://query1.finance.yahoo.com/v8/finance/chart/{code}=X",
                                    params={"range": "5d", "interval": "1d"}, headers={"User-Agent": "Mozilla/5.0"})
            resp.raise_for_status()
            per_usd[code] = float(resp.json()["chart"]["result"][0]["meta"]["regularMarketPrice"])
        return {"USD": per_usd["TWD"], **{code: per_usd["TWD"] / value for code, value in per_usd.items()}}

    async def _fetch_snapshot_live(self) -> dict[str, Any]:
        if not self.enabled:
            raise IbkrNotConfiguredError("IBKR integration is disabled")

        async with self._client() as client:
            try:
                account_id = await self._resolve_account_id(client)
                ledger_resp = await client.get(
                    f"{self._base}/portfolio/{account_id}/ledger"
                )
                ledger_resp.raise_for_status()
                ledger = ledger_resp.json()
                summary_resp = await client.get(
                    f"{self._base}/portfolio/{account_id}/summary"
                )
                summary_resp.raise_for_status()
                summary = summary_resp.json()
                positions_raw = await self._fetch_positions(client, account_id)
            except httpx.HTTPError as exc:
                raise IbkrUnavailableError(
                    "IBKR gateway is unreachable or not authenticated"
                ) from exc

            base = ledger.get("BASE", {})

            def _amount(key: str) -> float:
                node = summary.get(key) or {}
                return float(node.get("amount") or 0.0)

            cash_usd = float(base.get("cashbalance") or _amount("totalcashvalue"))
            netliq_usd = float(
                base.get("netliquidationvalue") or _amount("netliquidation")
            )
            gross_position_usd = _amount("grosspositionvalue")
            unrealized_usd = float(base.get("unrealizedpnl") or 0.0)
            realized_usd = float(base.get("realizedpnl") or 0.0)

            to_twd, rate_source = await self._fetch_fx(client)
            usd_rate = to_twd.get("USD", _FX_FALLBACK_USD_TWD)

            positions = self._build_positions(positions_raw, to_twd)

        return {
            "accountId": account_id,
            "baseCurrency": "USD",
            "usdTwdRate": round(usd_rate, 4),
            "rateSource": rate_source,
            "usd": {
                "cashBalance": round(cash_usd, 2),
                "netLiquidation": round(netliq_usd, 2),
                "grossPositionValue": round(gross_position_usd, 2),
                "unrealizedPnl": round(unrealized_usd, 2),
                "realizedPnl": round(realized_usd, 2),
            },
            "twd": {
                "cashBalance": round(cash_usd * usd_rate, 2),
                "netLiquidation": round(netliq_usd * usd_rate, 2),
                "grossPositionValue": round(gross_position_usd * usd_rate, 2),
                "unrealizedPnl": round(unrealized_usd * usd_rate, 2),
            },
            "positions": positions,
            "fetchedAt": datetime.now(timezone.utc).isoformat(),
            "source": "Interactive Brokers CPAPI",
        }

    async def _fetch_positions(
        self, client: httpx.AsyncClient, account_id: str
    ) -> list[dict[str, Any]]:
        """Page through /positions/{pageId} (30 per page) and return raw rows."""
        rows: list[dict[str, Any]] = []
        for page in range(10):  # safety cap; retail accounts have few positions
            resp = await client.get(
                f"{self._base}/portfolio/{account_id}/positions/{page}"
            )
            resp.raise_for_status()
            chunk = resp.json()
            if not chunk:
                break
            rows.extend(chunk)
            if len(chunk) < 30:
                break
        return rows

    @staticmethod
    def _build_positions(
        rows: list[dict[str, Any]], to_twd: dict[str, float]
    ) -> list[dict[str, Any]]:
        """Convert raw IBKR positions to NT$, dropping zero-quantity rows."""
        positions: list[dict[str, Any]] = []
        for row in rows:
            qty = float(row.get("position") or 0)
            if qty == 0:
                continue
            currency = str(row.get("currency") or "USD")
            rate = to_twd.get(currency, to_twd.get("USD", _FX_FALLBACK_USD_TWD))
            market_value = float(row.get("mktValue") or 0)
            pnl = float(row.get("unrealizedPnl") or 0)
            code = str(row.get("ticker") or row.get("contractDesc") or row.get("conid") or "?")
            name = str(row.get("name") or row.get("chineseName") or row.get("contractDesc") or code)
            positions.append(
                {
                    "code": code,
                    "conid": row.get("conid"),
                    "exchange": row.get("listingExchange"),
                    "name": name,
                    "assetClass": str(row.get("assetClass") or ""),
                    "currency": currency,
                    "quantity": qty,
                    "averagePrice": float(row.get("avgCost") or 0),
                    "lastPrice": float(row.get("mktPrice") or 0),
                    "marketValue": round(market_value, 2),
                    "marketValueTwd": round(market_value * rate, 2),
                    "pnl": round(pnl, 2),
                    "pnlTwd": round(pnl * rate, 2),
                }
            )
        return positions

    # ----- redis cache (mirrors shioaji_market) ---------------------------------

    def _redis_key(self, key: str) -> str:
        return f"{self._cache_prefix}:{key.lower()}"

    def _read_cached_payload(self, key: str) -> dict[str, Any] | None:
        raw = self._redis.get(self._redis_key(key))
        if not raw:
            return None
        return json.loads(raw)["payload"]

    def _write_cached_payload(self, key: str, payload: dict[str, Any]) -> None:
        envelope = {
            "cachedAt": datetime.now(timezone.utc).isoformat(),
            "payload": payload,
        }
        self._redis.set(self._redis_key(key), json.dumps(envelope, ensure_ascii=True))


def merge_ibkr_into_portfolio(
    portfolio: dict[str, Any], ibkr: dict[str, Any]
) -> dict[str, Any]:
    """Fold IBKR TWD-converted figures into a Shioaji portfolio payload.

    Adds IBKR cash, net-liquidation and unrealized P/L into the unified NT$
    totals, and records the IBKR contribution under `ibkr` for the frontend.
    Mutates and returns `portfolio`.
    """
    twd = ibkr["twd"]

    # Capture Taiwan-only figures BEFORE folding IBKR in, for the region split.
    tw_cash = portfolio.get("cashBalance")
    tw_total = portfolio.get("totalAssetsEstimated")
    tw_pnl = portfolio.get("totalPnl", 0)

    if portfolio.get("cashBalance") is not None:
        portfolio["cashBalance"] = round(portfolio["cashBalance"] + twd["cashBalance"], 2)
    if portfolio.get("totalAssetsEstimated") is not None:
        portfolio["totalAssetsEstimated"] = round(
            portfolio["totalAssetsEstimated"] + twd["netLiquidation"], 2
        )
    portfolio["totalPnl"] = round(
        portfolio.get("totalPnl", 0) + twd["unrealizedPnl"], 2
    )

    # Longs minus shorts. IBKR's own gross value adds a short as if it were one more holding.
    if any(float(item.get("quantity") or 0) < 0 for item in ibkr.get("positions") or []):
        twd["netPositionValue"] = round(sum(float(item.get("marketValueTwd") or 0) for item in ibkr["positions"]), 2)
    os_exposure = twd.get("netPositionValue", twd["grossPositionValue"])

    os_netliq_usd = ibkr["usd"]["netLiquidation"]
    os_leverage = (
        round(os_exposure / twd["netLiquidation"], 4)
        if os_netliq_usd and twd["netLiquidation"]
        else None
    )
    tw_exposure = portfolio.get("totalPositionExposure", 0)
    total_assets = portfolio.get("totalAssetsEstimated")
    total_leverage = (
        round((tw_exposure + os_exposure) / total_assets, 4)
        if total_assets
        else None
    )
    portfolio["regions"] = {
        "taiwan": {
            "cash": tw_cash,
            "totalAssets": tw_total,
            "totalPnl": round(tw_pnl, 2),
            "leverage": portfolio.get("leverageRatio"),
        },
        "overseas": {
            "cash": twd["cashBalance"],
            "totalAssets": twd["netLiquidation"],
            "totalPnl": twd["unrealizedPnl"],
            "leverage": os_leverage,
        },
        "total": {
            "cash": portfolio.get("cashBalance"),
            "totalAssets": total_assets,
            "totalPnl": portfolio.get("totalPnl"),
            "leverage": total_leverage,
        },
    }

    formulas = portfolio.setdefault("summaryFormulas", {})
    ibkr_cash = int(twd["cashBalance"])
    ibkr_netliq = int(twd["netLiquidation"])
    if formulas.get("cashBalance"):
        formulas["cashBalance"] = f"{formulas['cashBalance']} + IBKR {ibkr_cash:,}"
    if formulas.get("totalAssetsEstimated"):
        formulas["totalAssetsEstimated"] = (
            f"{formulas['totalAssetsEstimated']} + IBKR {ibkr_netliq:,}"
        )

    portfolio["ibkr"] = ibkr
    note = portfolio.get("valuationNote", "")
    portfolio["valuationNote"] = (
        f"{note}; includes IBKR @ {ibkr['usdTwdRate']} USD/TWD"
        if note
        else f"Includes IBKR @ {ibkr['usdTwdRate']} USD/TWD"
    )
    return portfolio


def attach_taiwan_only_regions(portfolio: dict[str, Any]) -> dict[str, Any]:
    """Set `regions` with overseas zeroed, for when IBKR is unavailable."""
    cash = portfolio.get("cashBalance")
    total = portfolio.get("totalAssetsEstimated")
    pnl = portfolio.get("totalPnl", 0)
    portfolio["regions"] = {
        "taiwan": {
            "cash": cash,
            "totalAssets": total,
            "totalPnl": round(pnl, 2),
            "leverage": portfolio.get("leverageRatio"),
        },
        "overseas": {"cash": 0, "totalAssets": 0, "totalPnl": 0, "leverage": None},
        "total": {
            "cash": cash,
            "totalAssets": total,
            "totalPnl": round(pnl, 2),
            "leverage": portfolio.get("leverageRatio"),
        },
    }
    return portfolio


ibkr_market_service = IbkrMarketService()
