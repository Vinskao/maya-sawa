"""Publish a skill article from stdin, inside the maya-sawa pod (local sessions have no agent key):

    ssh oke-node 'kubectl exec -i deploy/maya-sawa -- python -m maya_sawa.tools.skill_article' < article.md

Prints JSON: {"ok": true, "slug": ..., "url": ...} or {"ok": false, "status": ..., "detail": ...}; exit 1 when rejected."""
import json
import sys


def main(stdin=sys.stdin, stdout=sys.stdout, service=None):
    from ..services.skill_article import Rejected, publish_skill_article
    if service is None:
        from ..services.blog import BlogService
        from ..services.blog_postgres import get_postgres_store
        service = BlogService(get_postgres_store())
    markdown = stdin.read()
    try:
        state = publish_skill_article(service, markdown)
    except Rejected as exc:
        stdout.write(json.dumps({'ok': False, 'status': exc.status, 'detail': exc.detail}, ensure_ascii=False) + '\n')
        return 1
    slug = state.get('id') or state.get('slug')
    stdout.write(json.dumps({'ok': True, 'slug': slug, 'url': f'https://tymultiverse.cc/work/{slug}'}) + '\n')
    return 0


if __name__ == '__main__':
    sys.exit(main())
