from datetime import datetime, timezone

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from maya_sawa.databases.market_macro_db import MarketMacroDatabase, MacroFetchRun
from maya_sawa.services import market_macro


def database():
    db = object.__new__(MarketMacroDatabase)
    db.engine = create_engine('sqlite://')
    db.sessions = sessionmaker(bind=db.engine)
    with db.engine.begin() as connection:
        connection.exec_driver_sql('CREATE TABLE maya_sawa_macro_fetch_runs (id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, started_at DATETIME, finished_at DATETIME, status TEXT, http_status INTEGER, record_count INTEGER, detail TEXT)')

    @event.listens_for(db.engine, 'before_cursor_execute', retval=True)
    def replace_postgres_lock(connection, cursor, statement, parameters, context, many):
        return ('SELECT 1', ()) if 'pg_advisory_xact_lock' in statement else (statement, parameters)
    return db


def test_budget_rejections_are_not_new_upstream_requests():
    db = database()
    with db.sessions.begin() as session:
        for _ in range(8):
            session.add(MacroFetchRun(source='FRED', started_at=datetime.now(timezone.utc), status='error',
                                     record_count=0, detail='rateObservations:fred_daily_or_minute_budget_exhausted'))
    assert db.reserve_source_call('FRED', daily_limit=1) is not None
    assert db.reserve_source_call('FRED', daily_limit=1) is None


def test_summary_errors_do_not_double_charge_a_failed_request(monkeypatch):
    db = database()
    monkeypatch.setattr(market_macro, 'market_macro_db', db)
    market_macro._record_run('PMI', 'error', detail='upstream_http_503')
    with db.sessions() as session:
        assert session.query(MacroFetchRun).one().status == 'diagnostic_error'
    assert db.reserve_source_call('PMI', daily_limit=1) is not None


def test_a_source_budget_counts_only_its_own_calls_not_names_that_start_with_it():
    # 2026-10-29: "DGBAS" was counted with LIKE 'DGBAS%', so every DGBASPrices request also spent DGBAS's budget.
    db = database()
    with db.sessions.begin() as session:
        for _ in range(3):
            session.add(MacroFetchRun(source='DGBASPrices', started_at=datetime.now(timezone.utc), status='success', record_count=1, detail=''))
    assert db.reserve_source_call('DGBAS', daily_limit=1) is not None


def test_fred_has_no_daily_cap_only_a_per_minute_guard():
    # FRED limits requests per minute (120); a self-imposed daily cap only blocked our own refreshes (2026-11-27).
    from datetime import timedelta
    db = database()
    now = datetime.now(timezone.utc)
    with db.sessions.begin() as session:
        for i in range(1000):  # a busy day, all older than a minute
            session.add(MacroFetchRun(source='FRED', started_at=now - timedelta(hours=2, seconds=i), status='success',
                                      record_count=1, detail=''))
    assert market_macro.FRED_DAILY_BUDGET is None
    assert db.reserve_source_call('FRED', daily_limit=None, minute_limit=60) is not None
    with db.sessions.begin() as session:
        for _ in range(60):
            session.add(MacroFetchRun(source='FRED', started_at=now, status='success', record_count=1, detail=''))
    assert db.reserve_source_call('FRED', daily_limit=None, minute_limit=60) is None  # stays under FRED's 120/min


def test_a_restart_does_not_refetch_what_the_database_already_has(monkeypatch):
    """Every successful FRED call is recorded with what it fetched; a restart reads that and skips it."""
    from datetime import timedelta
    db = database()
    monkeypatch.setattr(market_macro, 'market_macro_db', db)
    now = datetime.now(timezone.utc)
    with db.sessions.begin() as session:
        session.add(MacroFetchRun(source='FRED', started_at=now - timedelta(hours=1), status='success',
                                  record_count=3, detail='series:DGS10'))
        session.add(MacroFetchRun(source='FRED', started_at=now - timedelta(hours=7), status='success',
                                  record_count=3, detail='dates:10'))
        session.add(MacroFetchRun(source='FRED', started_at=now - timedelta(minutes=5), status='error',
                                  record_count=0, detail='series:ICSA'))
    assert db.succeeded_within('FRED', 'series:DGS10', 5 * 3600)
    assert not db.succeeded_within('FRED', 'dates:10', 5 * 3600)       # older than the refresh interval
    assert not db.succeeded_within('FRED', 'series:ICSA', 5 * 3600)    # a failure is retried
    assert not db.succeeded_within('FRED', 'series:WALCL', 5 * 3600)   # never fetched


def test_a_source_rests_after_its_last_call_failed():
    from datetime import timedelta
    db = database()
    now = datetime.now(timezone.utc)

    def ran(source, status, hours):
        with db.sessions.begin() as session:
            session.add(MacroFetchRun(source=source, started_at=now - timedelta(hours=hours), status=status, record_count=0, detail=''))
    ran('Refused', 'success', 9), ran('Refused', 'error', 2)
    ran('Recovered', 'error', 3), ran('Recovered', 'success', 1)
    assert db.failed_within('Refused', 6 * 3600)
    assert not db.failed_within('Refused', 3600)          # rested long enough: ask again
    assert not db.failed_within('Recovered', 6 * 3600)
    assert not db.failed_within('Never asked', 6 * 3600)
