"""Skills the owner chose to share with remote agents through the research MCP (docs/SKILLS_MCP.md).

Only skills whose SKILL.md front matter says `share: mcp` are uploaded (skills repo: publish-mcp-skills.py);
the private skills repository itself never reaches this service or the public maya-sawa repo.
"""
from datetime import datetime, timezone
import json

from sqlalchemy import Column, DateTime, Text, delete
from sqlalchemy.orm import declarative_base, sessionmaker

Base = declarative_base()


class SharedSkill(Base):
    __tablename__ = 'maya_sawa_shared_skill'
    name = Column(Text, primary_key=True)
    description = Column(Text, nullable=False)
    content = Column(Text, nullable=False)   # SKILL.md
    files = Column(Text, nullable=False)     # JSON {relative path: text} of the skill's other text files
    updated_at = Column(DateTime(timezone=True), nullable=False)


class SharedSkillsDatabase:
    def __init__(self, engine):
        self.sessions = sessionmaker(bind=engine) if engine else None
        if engine:
            Base.metadata.create_all(engine)

    def replace_all(self, skills: list[dict]) -> int:
        """Make the table exactly `skills` (one transaction), so un-sharing a skill removes it."""
        now = datetime.now(timezone.utc)
        with self.sessions.begin() as session:
            session.execute(delete(SharedSkill))
            for item in skills:
                session.add(SharedSkill(
                    name=item['name'], description=item.get('description', ''), content=item['content'],
                    files=json.dumps(item.get('files', {}), ensure_ascii=False), updated_at=now,
                ))
        return len(skills)

    def list(self) -> list[dict]:
        with self.sessions() as session:
            rows = session.query(SharedSkill).order_by(SharedSkill.name).all()
            return [{'name': r.name, 'description': r.description, 'files': sorted(json.loads(r.files)),
                     'updatedAt': r.updated_at.isoformat()} for r in rows]

    def get(self, name: str) -> dict | None:
        with self.sessions() as session:
            row = session.get(SharedSkill, name)
            if row is None:
                return None
            return {'name': row.name, 'description': row.description, 'content': row.content,
                    'files': json.loads(row.files), 'updatedAt': row.updated_at.isoformat()}


def get_shared_skills_db():
    from .market_dashboard_db import market_dashboard_db

    return SharedSkillsDatabase(market_dashboard_db.engine)
