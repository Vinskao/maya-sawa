"""Total market size (TAM) of each market a followed stock sells into: CCL, information security, 800G optics…

Every estimate is kept with its source, so an analysis can say how big the market is, how fast it grows and how the
estimate was revised, and size how far a rally driven by that market could reach. docs/MARKET_SIZE.md
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone

from sqlalchemy import Column, DateTime, Float, Integer, Text
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()
MARKET_ID = re.compile(r"^[a-z0-9][a-z0-9-]{1,47}$")
RECORD_CODE = re.compile(r"[A-Z0-9]{1,12}(?:-(?:[A-Z]{2}|CRYPTO))?")
CURRENCIES = {"USD", "TWD", "JPY", "KRW", "EUR", "CNY"}
UNITS = {"million": 1e6, "billion": 1e9, "trillion": 1e12}
CURRENCY_ZH = {"USD": "美元", "TWD": "新台幣", "JPY": "日圓", "KRW": "韓元", "EUR": "歐元", "CNY": "人民幣"}


class Market(Base):
    __tablename__ = "maya_sawa_market_size_market"
    id = Column(Text, primary_key=True)
    name_zh = Column(Text, nullable=False)
    name_en = Column(Text, nullable=False)
    group_id = Column(Text)               # industry group (market_industry_db), optional
    record_codes = Column(Text, nullable=False, default="[]")  # JSON list of stocks selling into this market
    updated_at = Column(DateTime(timezone=True), nullable=False)


class MarketEstimate(Base):
    """Append-only: one row per distinct estimate, so revisions stay visible."""
    __tablename__ = "maya_sawa_market_size_estimate"
    id = Column(Integer, primary_key=True, autoincrement=True)
    market_id = Column(Text, nullable=False, index=True)
    year = Column(Integer, nullable=False)
    value = Column(Float, nullable=False)
    currency = Column(Text, nullable=False)
    unit = Column(Text, nullable=False)
    forecast_year = Column(Integer)
    forecast_value = Column(Float)
    cagr_pct = Column(Float)
    source_name = Column(Text, nullable=False)
    source_url = Column(Text, nullable=False)
    source_date = Column(Text, nullable=False)
    note = Column(Text)
    editor = Column(Text, nullable=False)
    recorded_at = Column(DateTime(timezone=True), nullable=False)


def _positive(value, label: str, required: bool = True) -> float | None:
    if value is None and not required:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number") from None
    if not number > 0:
        raise ValueError(f"{label} must be positive")
    return number


def validate_market(body: dict) -> dict:
    """Raise ValueError with the first problem; an estimate without an https source is never stored."""
    if not isinstance(body, dict) or not MARKET_ID.match(str(body.get("id", ""))):
        raise ValueError("Market id must be a lowercase slug")
    name = body.get("name") or {}
    if not str(name.get("zh", "")).strip() or not str(name.get("en", "")).strip():
        raise ValueError("Market needs a zh and en name")
    codes = body.get("recordCodes")
    if not isinstance(codes, list) or not codes or not all(RECORD_CODE.fullmatch(str(c)) for c in codes):
        raise ValueError("recordCodes must list market instruments, e.g. 2383, MU-US or BTC-CRYPTO")
    if body.get("groupId") is not None and not MARKET_ID.match(str(body["groupId"])):
        raise ValueError("groupId must be a slug")
    e = body.get("estimate") or {}
    year = e.get("year")
    if not isinstance(year, int) or not 2000 <= year <= 2100:
        raise ValueError("estimate.year must be a year")
    _positive(e.get("value"), "estimate.value")
    if e.get("currency") not in CURRENCIES or e.get("unit") not in UNITS:
        raise ValueError("estimate.currency/unit not supported")
    if e.get("forecastYear") is not None:
        if not isinstance(e["forecastYear"], int) or not year < e["forecastYear"] <= 2100:
            raise ValueError("estimate.forecastYear must be after year")
        _positive(e.get("forecastValue"), "estimate.forecastValue")
    if e.get("cagrPct") is not None:
        _positive(e["cagrPct"] if e["cagrPct"] != 0 else None, "estimate.cagrPct", required=False)
    if not str(e.get("sourceName", "")).strip() or not str(e.get("sourceUrl", "")).startswith("https://"):
        raise ValueError("estimate needs sourceName and an https sourceUrl")
    try:
        date.fromisoformat(str(e.get("sourceDate", "")))
    except ValueError:
        raise ValueError("estimate.sourceDate must be YYYY-MM-DD") from None
    return body


def _estimate(row: MarketEstimate) -> dict:
    return {"year": row.year, "value": row.value, "currency": row.currency, "unit": row.unit, "forecastYear": row.forecast_year,
            "forecastValue": row.forecast_value, "cagrPct": row.cagr_pct, "sourceName": row.source_name,
            "sourceUrl": row.source_url, "sourceDate": row.source_date, "note": row.note, "recordedAt": row.recorded_at.isoformat()}


def _money(value: float, currency: str, unit: str) -> str:
    amount = value * UNITS[unit]
    zh = CURRENCY_ZH[currency]
    if amount >= 1e12:
        return f"{amount / 1e12:,.1f}".rstrip("0").rstrip(".") + f" 兆{zh}"
    return f"{amount / 1e8:,.0f} 億{zh}"


def size_line(market: dict) -> str:
    """One sentence for analyses and posts: size, forecast, growth and where the number comes from."""
    e = market["latest"]
    text = f"{market['name']['zh']}：{e['year']} 年約 {_money(e['value'], e['currency'], e['unit'])}"
    if e.get("forecastYear") and e.get("forecastValue"):
        text += f"，預估 {e['forecastYear']} 年 {_money(e['forecastValue'], e['currency'], e['unit'])}"
    if e.get("cagrPct"):
        text += f"（年複合成長 {e['cagrPct']:g}%）"
    return text + f"｜{e['sourceName']}，{e['sourceDate']}"


class MarketSizeDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def _require(self):
        if not self.sessions:
            raise RuntimeError("Market size database unavailable")

    def save(self, body: dict, editor: str, now: datetime | None = None) -> dict:
        self._require()
        validate_market(body)
        now = now or datetime.now(timezone.utc)
        e = body["estimate"]
        with self.sessions.begin() as session:
            row = session.get(Market, body["id"])
            codes = sorted({str(c).upper() for c in body["recordCodes"]} | (set(json.loads(row.record_codes)) if row else set()))
            session.merge(Market(id=body["id"], name_zh=body["name"]["zh"].strip(), name_en=body["name"]["en"].strip(),
                                 group_id=body.get("groupId"), record_codes=json.dumps(codes), updated_at=now))
            fields = dict(year=e["year"], value=float(e["value"]), currency=e["currency"], unit=e["unit"],
                          forecast_year=e.get("forecastYear"),
                          forecast_value=float(e["forecastValue"]) if e.get("forecastValue") is not None else None,
                          cagr_pct=float(e["cagrPct"]) if e.get("cagrPct") is not None else None,
                          source_name=e["sourceName"].strip(), source_url=e["sourceUrl"].strip(), source_date=str(e["sourceDate"]))
            latest = (session.query(MarketEstimate).filter_by(market_id=body["id"])
                      .order_by(MarketEstimate.id.desc()).first())
            if latest is None or any(getattr(latest, k) != v for k, v in fields.items()):
                session.add(MarketEstimate(market_id=body["id"], note=(e.get("note") or "").strip() or None, editor=editor,
                                           recorded_at=now, **fields))
        return self.market(body["id"])

    def _market(self, session, row: Market) -> dict:
        estimates = (session.query(MarketEstimate).filter_by(market_id=row.id).order_by(MarketEstimate.id.desc()).all())
        return {"id": row.id, "name": {"zh": row.name_zh, "en": row.name_en}, "groupId": row.group_id,
                "recordCodes": json.loads(row.record_codes), "updatedAt": row.updated_at.isoformat(),
                "latest": _estimate(estimates[0]) if estimates else None,
                "previous": _estimate(estimates[1]) if len(estimates) > 1 else None, "estimateCount": len(estimates)}

    def market(self, market_id: str) -> dict | None:
        self._require()
        with self.sessions() as session:
            row = session.get(Market, market_id)
            return self._market(session, row) if row else None

    def list_markets(self) -> list[dict]:
        self._require()
        with self.sessions() as session:
            return [self._market(session, row) for row in session.query(Market).order_by(Market.id).all()]

    def markets_for(self, record_code: str) -> list[dict]:
        code = record_code.strip().upper()
        return [m for m in self.list_markets() if code in m["recordCodes"]]


def _default_db():
    from .market_dashboard_db import market_dashboard_db
    return MarketSizeDatabase(market_dashboard_db.engine)


market_size_db = _default_db()
