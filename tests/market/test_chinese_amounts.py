"""2026-12-25: the macro commentary said the five cloud providers spent 「230.42 億美元」 in a quarter. The API gives 230.42
with the unit "USD billion", so it was 2,304 億美元. The slip went through twenty published revisions, the yearly outlook and
three daily readings, because every writer converted the unit alone. Code converts it now."""
import asyncio

import pytest

from maya_sawa.services.chinese_amounts import amount_zh, with_chinese_amounts


@pytest.mark.parametrize("value, unit, expected", [
    ("230.42", "USD billion", "2,304 億美元"),          # CSP_CAPEX, the published mistake
    ("198.6", "USD billion", "1,986 億美元"),
    ("0.77", "USD billion", "7.7 億美元"),
    ("1.415", "USD billion", "14.2 億美元"),
    ("6749.679", "USD billion", "6.75 兆美元"),
    ("33067.806", "billions of dollars", "33.07 兆美元"),
    ("748738", "millions of dollars", "7,487 億美元"),
    ("75302480000", "USD", "753 億美元"),
    ("627.4633", "JPY trillion", "627.46 兆日圓"),
    ("5905.921", "EUR billion", "5.91 兆歐元"),
    ("4203.95", "TWD 100 million", "4,204 億元"),
    ("71313849", "NTD million", "71.31 兆元"),
    ("2771747986", "NTD thousand", "2.77 兆元"),
    ("181000", "persons", "18.1 萬人"),
    ("159209", "thousand persons", "1.59 億人"),
])
def test_amounts_are_put_into_the_chinese_number_system(value, unit, expected):
    assert amount_zh(value, unit) == expected


@pytest.mark.parametrize("value, unit", [("5.03", "percent"), ("9831.27", "index points"), ("86.64", "USD/barrel"), (None, "USD billion"),
                                         ("", "USD billion"), (".", "USD billion"), ("5", "")])
def test_anything_that_is_not_an_amount_is_left_alone(value, unit):
    assert amount_zh(value, unit) is None


def test_an_indicator_gets_the_level_the_previous_level_and_the_signed_change():
    capex = with_chinese_amounts({"code": "CSP_CAPEX", "unit": "USD billion", "value": "230.42", "previousValue": "181.54", "change": 48.88})
    assert (capex["valueZh"], capex["previousZh"], capex["changeZh"]) == ("2,304 億美元", "1,815 億美元", "+489 億美元")
    payrolls = with_chinese_amounts({"code": "CES0000000001", "unit": "thousand persons", "value": "159209", "previousValue": "159273", "change": -64.0})
    assert payrolls["changeZh"] == "-6.4 萬人"
    first = with_chinese_amounts({"code": "CRWV_RPO", "unit": "USD billion", "value": "132.3", "previousValue": None, "change": None})
    assert first["valueZh"] == "1,323 億美元" and "previousZh" not in first and "changeZh" not in first
    rate = {"code": "DGS10", "unit": "percent", "value": "5.03", "previousValue": "5.02", "change": 0.01}
    assert with_chinese_amounts(rate) == rate


def test_the_macro_endpoint_every_writer_reads_carries_them(monkeypatch):
    from maya_sawa.services import market_macro

    service = market_macro.market_macro_service

    async def snapshot(months):
        return {"status": "ready", "events": [], "sources": [], "indicators": [
            {"code": "RSAFS", "unit": "millions of dollars", "value": "748738", "previousValue": "740000", "change": 8738.0},
            {"code": "DGS10", "unit": "percent", "value": "5.03", "previousValue": "5.02", "change": 0.01}]}

    # The cloud capital spending does not come from the table but from the in-process cache; both paths need the text.
    capex = {"name": "Capital spending", "unit": "USD billion", "frequency": "quarterly", "source": "SEC", "sourceUrl": "https://sec.gov",
             "fetchedAt": "2026-12-24T00:00:00+00:00", "history": [{"period": "2026-06", "value": "181.54"}, {"period": "2026-09", "value": "230.42"}]}
    monkeypatch.setattr(service, "_database_snapshot", snapshot)
    monkeypatch.setattr(market_macro, "_macro_local_cache", {"series:CSP_CAPEX": capex})
    indicators = {item["code"]: item for item in asyncio.run(service.get(24))["indicators"]}
    assert indicators["CSP_CAPEX"]["valueZh"] == "2,304 億美元" and indicators["CSP_CAPEX"]["changeZh"] == "+489 億美元"
    assert indicators["RSAFS"]["valueZh"] == "7,487 億美元"
    assert "valueZh" not in indicators["DGS10"]
