"""The broker's contract list files, kept so a new container does not download them again (docs/HOME_MARKET_CACHE.md)."""
from datetime import datetime

from sqlalchemy import Column, DateTime, LargeBinary, Text
from sqlalchemy.orm import declarative_base, sessionmaker

from .schedule_run_db import aware

Base = declarative_base()


class BrokerContractFile(Base):
    __tablename__ = "maya_sawa_broker_contract_file"
    name = Column(Text, primary_key=True)
    downloaded_at = Column(DateTime(timezone=True), nullable=False)
    content = Column(LargeBinary, nullable=False)


class BrokerContractDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def save(self, name: str, downloaded_at: datetime, content: bytes) -> None:
        if not self.sessions:
            return
        with self.sessions.begin() as session:
            session.merge(BrokerContractFile(name=name, downloaded_at=downloaded_at, content=content))

    def since(self, moment: datetime) -> dict[str, bytes]:
        if not self.sessions:
            return {}
        with self.sessions() as session:
            return {row.name: row.content for row in session.query(BrokerContractFile) if aware(row.downloaded_at) >= moment}


_db: BrokerContractDatabase | None = None


def broker_contract_db() -> BrokerContractDatabase:
    global _db
    if _db is None:
        from .market_dashboard_db import market_dashboard_db
        _db = BrokerContractDatabase(market_dashboard_db.engine)
    return _db
