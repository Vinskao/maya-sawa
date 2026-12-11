from tests.test_research_mcp import client, rpc  # noqa: F401
from tests.social.test_publisher_auth import token  # noqa: F401
from maya_sawa.api import research_mcp as api


class FakeSkills:
    skills = {'character-fit': {'name': 'character-fit', 'description': 'build a character',
                                'content': '# Character fit\nsteps', 'files': {'refs/spec.md': 'spec'},
                                'updatedAt': '2026-12-11T00:00:00+00:00'}}

    def list(self):
        return [{k: v for k, v in s.items() if k != 'content'} | {'files': sorted(s['files'])}
                for s in self.skills.values()]

    def get(self, name):
        return self.skills.get(name)


def _call(client, bearer, name, arguments=None):
    return rpc(client, 'tools/call', {'name': name, 'arguments': arguments or {}}, bearer).json()['result']


def test_skills_tools_only_for_the_skills_role(client, token, monkeypatch):
    monkeypatch.setattr(api, 'get_shared_skills_db', lambda: FakeSkills())
    reader = token(aud=api.RESOURCE, scope=api.SCOPE, sub='reader')
    owner = token(aud=api.RESOURCE, scope=api.SCOPE, sub='owner',
                  resource_access={'ty-research-mcp': {'roles': ['research-reader', 'skills-reader']}})

    plain = [t['name'] for t in rpc(client, 'tools/list', bearer=reader).json()['result']['tools']]
    assert 'list_skills' not in plain and 'get_skill' not in plain
    assert _call(client, reader, 'list_skills')['isError'] is True   # unknown tool for plain readers

    full = [t['name'] for t in rpc(client, 'tools/list', bearer=owner).json()['result']['tools']]
    assert full[-2:] == ['list_skills', 'get_skill'] and 'get_stock_analysis' in full


def test_list_and_read_skill_and_file(client, token, monkeypatch):
    monkeypatch.setattr(api, 'get_shared_skills_db', lambda: FakeSkills())
    owner = token(aud=api.RESOURCE, scope=api.SCOPE, sub='owner',
                  resource_access={'ty-research-mcp': {'roles': ['skills-reader']}})

    listed = _call(client, owner, 'list_skills')['structuredContent']
    assert listed['skills'][0]['name'] == 'character-fit' and 'content' not in listed['skills'][0]

    skill = _call(client, owner, 'get_skill', {'name': 'character-fit'})['structuredContent']
    assert skill['content'].startswith('# Character fit') and skill['files'] == ['refs/spec.md']

    ref = _call(client, owner, 'get_skill', {'name': 'character-fit', 'file': 'refs/spec.md'})['structuredContent']
    assert ref['content'] == 'spec'
    assert _call(client, owner, 'get_skill', {'name': 'nope'})['structuredContent']['status'] == 'not_found'
    assert _call(client, owner, 'get_skill', {'name': '../etc'})['isError'] is True


def test_replace_all_makes_the_table_exactly_the_shared_list():
    from sqlalchemy import create_engine
    from maya_sawa.databases.shared_skills_db import SharedSkillsDatabase
    db = SharedSkillsDatabase(create_engine('sqlite://'))
    db.replace_all([{'name': 'a', 'description': 'A', 'content': 'x', 'files': {'r.md': 'r'}},
                    {'name': 'b', 'description': 'B', 'content': 'y'}])
    assert [s['name'] for s in db.list()] == ['a', 'b']
    db.replace_all([{'name': 'b', 'description': 'B2', 'content': 'y2'}])   # 'a' un-shared
    assert [s['name'] for s in db.list()] == ['b']
    assert db.get('b')['content'] == 'y2' and db.get('a') is None and db.get('b')['files'] == {}
