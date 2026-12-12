"""2026-12-12: SEC financials refreshed only inside the IBKR collection, so with IB logged out since 10/29 every US
holding's filings went stale and the US routine fell back to sec.gov, which its cloud environment blocks."""
import asyncio

from maya_sawa.services import overseas_financials as of


class FakeDb:
    def market_codes(self, market, kind='profile'):
        return ['LITE', 'META'] if market == 'US' else []

    def latest(self, code, market, kind, successful=True):
        return {'conid': {'LITE': 1, 'META': 2}[code]} if kind == 'profile' else None


class FakeCollector:
    db = FakeDb()


def test_refresh_us_financials_runs_for_every_known_us_holding_without_ib(monkeypatch):
    calls = []

    async def fake_collect(collector, code, market, conid):
        calls.append((code, market, conid))

    monkeypatch.setattr(of, 'collect_sec_financials', fake_collect)
    assert asyncio.run(of.refresh_us_financials(FakeCollector(), pause=0)) == 2
    assert calls == [('LITE', 'US', 1), ('META', 'US', 2)]


def test_one_failing_holding_does_not_stop_the_rest(monkeypatch):
    calls = []

    async def fake_collect(collector, code, market, conid):
        calls.append(code)
        if code == 'LITE':
            raise RuntimeError('boom')

    monkeypatch.setattr(of, 'collect_sec_financials', fake_collect)
    assert asyncio.run(of.refresh_us_financials(FakeCollector(), pause=0)) == 1
    assert calls == ['LITE', 'META']
