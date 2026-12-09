from pathlib import Path

from maya_sawa.services import market_macro

RAW = (Path(__file__).parents[2] / 'fixtures/macro/finra_margin_statistics.xlsx').read_bytes()


def test_finra_series_are_monthly_free_cache_codes_with_full_history():
    assert set(market_macro.FINRA_MARGIN_SERIES) == {'US_MARGIN_DEBT', 'US_MARGIN_DEBT_CREDIT_RATIO'}
    assert set(market_macro.FINRA_MARGIN_SERIES) <= market_macro.FREE_CACHE_CODES
    history = [{'period': f'{2010 + i // 12}-{i % 12 + 1:02d}', 'value': '1'} for i in range(200)]
    assert len(market_macro.snapshot_history('US_MARGIN_DEBT_CREDIT_RATIO', 'monthly', history, 24)) == 200


def test_ratio_is_debit_over_cash_plus_margin_free_credit():
    rows = market_macro.parse_finra_margin_xlsx(RAW)
    by = {(r['code'], r['period']): r['value'] for r in rows}
    # 2026-10: 1,448,360 / (210,290 + 212,890) = 3.42 (USD millions in the file)
    assert by[('US_MARGIN_DEBT_CREDIT_RATIO', '2026-10')] == 3.42
    assert by[('US_MARGIN_DEBT', '2026-10')] == 1448.36


def test_months_without_margin_account_credit_have_debt_but_no_ratio():
    rows = market_macro.parse_finra_margin_xlsx(RAW)
    ratio_periods = sorted(r['period'] for r in rows if r['code'] == 'US_MARGIN_DEBT_CREDIT_RATIO')
    debt_periods = sorted(r['period'] for r in rows if r['code'] == 'US_MARGIN_DEBT')
    assert ratio_periods[0] == '2010-02'
    assert debt_periods[0] < '2000-01'


def test_finra_collector_stores_both_series_from_one_request(monkeypatch):
    calls = []
    monkeypatch.setattr(market_macro, '_request_free_cached', lambda *a, **k: calls.append(a) or (200, RAW))
    monkeypatch.setattr(market_macro.market_macro_db, 'reserve_source_call', lambda *a, **k: 1)
    monkeypatch.setattr(market_macro.market_macro_db, 'finish_source_call', lambda *a, **k: None)
    monkeypatch.setattr(market_macro, '_fetched_within', lambda *a, **k: False)
    saved = []
    service = market_macro.MarketMacroService()
    monkeypatch.setattr(service, '_cache_free_series', lambda rows, *a, **k: saved.extend(rows) or len(rows))
    assert service._fetch_finra_margin() > 300
    assert len(calls) == 1 and {row['code'] for row in saved} == set(market_macro.FINRA_MARGIN_SERIES)
