"""The chat settings last sent from the sheet's chatConfig tab (key -> text)."""
from sqlalchemy import Column, Text, delete
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class ChatConfigRow(Base):
    __tablename__ = 'maya_sawa_chat_config'

    key = Column(Text, primary_key=True)
    value = Column(Text, nullable=False)


class ChatConfigDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def read(self) -> dict[str, str]:
        if not self.sessions:
            return {}
        with self.sessions() as session:
            return {row.key: row.value for row in session.query(ChatConfigRow)}

    def replace(self, items: dict[str, str]) -> None:
        if not self.sessions:
            raise RuntimeError('Chat config database unavailable')
        with self.sessions.begin() as session:
            session.execute(delete(ChatConfigRow))
            session.add_all(ChatConfigRow(key=key, value=value) for key, value in items.items())
