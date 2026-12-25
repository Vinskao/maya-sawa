import asyncio
from datetime import date, datetime
from zoneinfo import ZoneInfo

from maya_sawa.services import sector_linkage as linkage

TAIPEI = ZoneInfo('Asia/Taipei')
SECTORS = [{'id': 'power', 'name': '重電／電力',
            'us': [{'symbol': 'VST', 'name': 'Vistra'}, {'symbol': 'CEG', 'name': 'Constellation'}],
            'tw': [{'code': '1519', 'name': '華城', 'yahoo': '1519.TW'}, {'code': '1513', 'name': '中興電', 'yahoo': '1513.TW'}]}]


def test_alerts_when_a_us_name_and_a_taiwan_name_in_the_same_sector_both_rise():
    [alert] = linkage.find_links(SECTORS, {'VST': 6.2, 'CEG': 0.5}, {'1519': 4.1, '1513': 1.0})
    assert alert['sector'] == 'power'
    assert '重電／電力' in alert['title']
    assert 'VST Vistra +6.2%' in alert['body'] and '1519 華城 +4.1%' in alert['body']
    assert 'CEG' not in alert['body'] and '1513' not in alert['body']


def test_no_alert_when_only_one_market_moves_or_both_fall():
    assert linkage.find_links(SECTORS, {'VST': 6.2}, {'1519': 1.0}) == []
    assert linkage.find_links(SECTORS, {'VST': 1.0}, {'1519': 6.0}) == []
    assert linkage.find_links(SECTORS, {'VST': -6.0}, {'1519': -6.0}) == []


def _chart(*days):
    stamps = [int(datetime(2026, 12, day, 12, tzinfo=TAIPEI).timestamp()) for day, _ in days]
    return {'chart': {'result': [{'meta': {'exchangeTimezoneName': 'Asia/Taipei'}, 'timestamp': stamps,
                                  'indicators': {'quote': [{'close': [close for _, close in days]}]}}]}}


def test_last_move_is_the_change_between_the_two_latest_closes():
    assert linkage.last_move(_chart((14, 100.0), (15, None), (16, 105.0))) == (date(2026, 12, 16), 5.0)
    assert linkage.last_move(_chart((16, 105.0))) is None


def test_the_monitor_sends_each_sector_once_a_day_and_only_while_taipei_trades():
    sent, claims = [], set()

    class Store:
        def record(self, key, day, note):
            if (key, day) in claims:
                return False
            claims.add((key, day))
            return True

        def release(self, key, day):
            claims.discard((key, day))

    moves = {'VST': (date(2026, 12, 16), 6.0), 'CEG': None, '1519.TW': (date(2026, 12, 17), 4.0),
             '1513.TW': (date(2026, 12, 16), 9.0)}  # yesterday's bar must not count as today
    monitor = linkage.SectorLinkageMonitor(SECTORS, fetch=moves.get, store=Store(), send=lambda a: sent.append(a) or True)

    def run(hour, minute):
        return asyncio.run(monitor.check(datetime(2026, 12, 17, hour, minute, tzinfo=TAIPEI)))

    assert run(8, 0) == []
    assert len(run(9, 30)) == 1
    assert run(9, 40) == []
    assert len(sent) == 1 and '1513' not in sent[0]['body']


def test_the_shipped_sector_list_covers_power_in_both_markets():
    sectors = {s['id']: s for s in linkage.load_sectors()}
    assert sectors['power']['us'] and sectors['power']['tw']
    assert all(s['us'] and s['tw'] and s['name'] for s in sectors.values())


def test_holdings_are_starred_and_their_sector_comes_first():
    sectors = SECTORS + [{'id': 'memory', 'name': '記憶體', 'us': [{'symbol': 'MU', 'name': 'Micron'}],
                          'tw': [{'code': '2408', 'name': '南亞科', 'yahoo': '2408.TW'}]}]
    alerts = linkage.find_links(sectors, {'VST': 9.0, 'MU': 4.0}, {'1519': 9.0, '2408': 3.5}, held={'2408'})
    assert [a['sector'] for a in alerts] == ['memory', 'power']
    assert '★2408 南亞科' in alerts[0]['body'] and '★' not in alerts[1]['body']


def test_sectors_found_together_arrive_as_one_message():
    one, two = ({'telegram': 'news', 'sector': s, 'title': f'重點：{s}', 'body': f'body-{s}'} for s in ('a', 'b'))
    assert linkage.compose([one]) == one
    merged = linkage.compose([one, two])
    assert merged['title'] == '重點：2 個類股美股大漲、台股同步上漲'
    assert merged['body'].index('重點：a') < merged['body'].index('body-a') < merged['body'].index('重點：b')


def test_a_restart_does_not_send_the_same_sector_again(monkeypatch):
    """Every deployment during trading hours sent the alert once more: the claim was never written to the database."""
    from sqlalchemy import create_engine
    from sqlalchemy.pool import StaticPool

    from maya_sawa.services import market_automation

    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    monkeypatch.setattr(market_automation, '_store', market_automation.AutomationStore(engine))
    moves = {'VST': (date(2026, 12, 16), 6.0), '1519.TW': (date(2026, 12, 17), 4.0)}
    sent, now = [], datetime(2026, 12, 17, 9, 30, tzinfo=TAIPEI)

    def pod():
        return linkage.SectorLinkageMonitor(SECTORS, fetch=moves.get, send=lambda a: sent.append(a) or True, held=set)

    assert len(asyncio.run(pod().check(now))) == 1
    assert asyncio.run(pod().check(now)) == []
    assert len(sent) == 1


def test_without_a_database_the_alert_is_still_sent(monkeypatch):
    from maya_sawa.services import market_automation

    monkeypatch.setattr(market_automation, '_store', market_automation.AutomationStore(None))
    moves = {'VST': (date(2026, 12, 16), 6.0), '1519.TW': (date(2026, 12, 17), 4.0)}
    monitor = linkage.SectorLinkageMonitor(SECTORS, fetch=moves.get, send=lambda a: True, held=set)
    assert len(asyncio.run(monitor.check(datetime(2026, 12, 17, 9, 30, tzinfo=TAIPEI)))) == 1
