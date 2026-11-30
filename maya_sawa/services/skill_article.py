"""One shared skill = one technical article (2026-11-30).

Both write paths use this: the agent-key endpoint (cloud routines) and `python -m maya_sawa.tools.skill_article`
run inside the pod through `ssh oke-node` (local sessions, which never hold the key). Every article must pass the
content filter and carry at least one phone-readable flowchart, which is also the picture posted to social media."""
import re

from .blog import Missing
from .blog_markdown import parse_markdown

SKILL_SLUG = re.compile(r'^skill-[a-z0-9]+(?:-[a-z0-9]+)*$')
EDITOR = 'agent:skill-article'


class Rejected(Exception):
    def __init__(self, status, detail):
        super().__init__(detail)
        self.status, self.detail = status, detail


def publishable_issues(markdown):
    """Content-filter findings (category names only, never the matched text) and flowchart problems."""
    from .blog_safety import findings
    from .social.blog_social import markdown_flowcharts, mobile_issues
    issues = findings(markdown)
    charts = markdown_flowcharts(markdown)
    if not charts:
        issues.append('flowchart: at least one ```mermaid flowchart TD block is required')
    for chart in charts:
        issues += [f'flowchart: {issue}' for issue in mobile_issues(chart)]
    return issues


def publish_skill_article(service, markdown, slug=None, *, finalizations, source_commit):
    """Create or update, then publish, the skill-<name> article. Returns the stored state.

    Gate (2026-12-01): the skill must have been finalized by an admin, and `source_commit` must be the finalized
    commit. The first call creates the article; later versions update the same article. Each publication records its
    source commit and the article revision on the finalization record."""
    try:
        slug, draft = parse_markdown(markdown, slug)
    except ValueError as exc:
        raise Rejected(422, str(exc))
    if not SKILL_SLUG.match(slug):
        raise Rejected(422, 'Only skill-<name> slugs are accepted')
    skill = slug[len('skill-'):]
    record = finalizations.get(skill)
    if record is None:
        raise Rejected(409, {'blocked': ['not-finalized']})
    if source_commit != record['commit']:
        raise Rejected(409, {'blocked': ['commit-mismatch']})
    issues = publishable_issues(markdown)
    if issues:
        raise Rejected(422, {'blocked': issues})
    try:
        existing = service.read(slug, admin=True)
    except Missing:
        existing = None
    if existing and existing.get('deleted'):
        raise Rejected(409, 'The article was deleted by an editor; restore it before the agent may update it')
    state = service.save(slug, draft, existing['etag'] if existing else None, EDITOR)
    state = service.action(slug, 'publish', state['etag'], EDITOR)
    finalizations.record_publication(skill, record['commit'], slug, state.get('published'))
    return state
