"""The welcome and idle-reminder lines last sent from the sheet's greetings tab."""
from sqlalchemy import Column, Integer, Text, delete
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class GreetingRow(Base):
    __tablename__ = 'maya_sawa_greeting'

    position = Column(Integer, primary_key=True, autoincrement=False)
    name = Column(Text, nullable=False, index=True)
    kind = Column(Text, nullable=False)
    chinese = Column(Text, nullable=False)
    english = Column(Text, nullable=False)


class GreetingDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def read(self, name: str | None = None) -> list[dict[str, str]]:
        if not self.sessions:
            return []
        with self.sessions() as session:
            query = session.query(GreetingRow)
            if name is not None:
                query = query.filter(GreetingRow.name == name)
            return [{"name": r.name, "kind": r.kind, "chinese": r.chinese, "english": r.english}
                    for r in query.order_by(GreetingRow.position)]

    def names(self) -> list[str]:
        if not self.sessions:
            return []
        with self.sessions() as session:
            rows = session.query(GreetingRow.name).filter(GreetingRow.kind == "welcome").order_by(GreetingRow.position)
            return list(dict.fromkeys(name for (name,) in rows))

    def replace(self, items: list[dict[str, str]]) -> None:
        if not self.sessions:
            raise RuntimeError('Greeting database unavailable')
        with self.sessions.begin() as session:
            session.execute(delete(GreetingRow))
            session.add_all(GreetingRow(position=i, **item) for i, item in enumerate(items))
