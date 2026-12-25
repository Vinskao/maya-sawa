"""A new container puts back today's contract list instead of downloading it: 37 MB of a 500 MB allowance each time."""
import os
import time
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.databases.broker_contract_db import BrokerContractDatabase
from maya_sawa.services import broker_contracts as module

NAME = "contracts-1.5.8-FUT-TW.parquet"


@pytest.fixture
def container(monkeypatch, tmp_path):
    """container(name) is a machine with its own empty folder; the database outlives them all."""
    db = BrokerContractDatabase(create_engine("sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}))
    monkeypatch.setattr(module, "broker_contract_db", lambda: db)

    def start(name):
        monkeypatch.setattr(module, "FOLDER", tmp_path / name)
        monkeypatch.setattr(module, "_known", {})
        return tmp_path / name
    return start


def download(folder, content=b"list", age=60):
    folder.mkdir(exist_ok=True)
    (folder / NAME).write_bytes(content)
    os.utime(folder / NAME, (time.time() - age,) * 2)


def test_the_next_container_gets_the_list_without_downloading(container):
    first = container("first")
    assert module.restore() == 0
    download(first)
    (first / "token_pool").mkdir()
    (first / "token_pool" / "secret").write_text("token")
    assert module.keep() == 1 and module.keep() == 0
    second = container("second")
    assert module.restore() == 1
    assert (second / NAME).read_bytes() == b"list" and [path.name for path in second.iterdir()] == [NAME]
    assert module.keep() == 0                             # putting it back does not make it look newer


def test_a_list_from_before_eight_in_the_morning_is_not_put_back(container):
    download(container("first"))
    module.keep()
    folder = container("second")
    assert module.restore(datetime.now(timezone.utc) + timedelta(days=1)) == 0
    assert not folder.exists()
    taipei = timezone(timedelta(hours=8))
    assert module.list_day_start(datetime(2026, 12, 25, 7, 59, tzinfo=taipei)) == datetime(2026, 12, 24, 8, tzinfo=taipei)
    assert module.list_day_start(datetime(2026, 12, 25, 8, 0, tzinfo=taipei)) == datetime(2026, 12, 25, 8, tzinfo=taipei)


def test_a_file_still_being_written_is_left_for_later(container):
    download(container("first"), age=0)
    assert module.keep() == 0


def test_files_the_library_has_are_never_overwritten(container):
    download(container("first"))
    module.keep()
    folder = container("second")
    download(folder, b"newer")
    assert module.restore() == 0 and (folder / NAME).read_bytes() == b"newer"


def test_a_broken_database_never_stops_the_login(container, monkeypatch):
    download(container("first"))
    monkeypatch.setattr(module, "broker_contract_db", lambda: 1 / 0)
    assert module.keep() == 0
    container("second")
    assert module.restore() == 0
