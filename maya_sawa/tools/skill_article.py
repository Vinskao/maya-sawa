"""Finalize and publish skill articles from inside the maya-sawa pod (local sessions have no agent key):

    ssh oke-node 'kubectl exec -i deploy/maya-sawa -- python -m maya_sawa.tools.skill_article finalize <skill> <commit>'
    ssh oke-node 'kubectl exec -i deploy/maya-sawa -- python -m maya_sawa.tools.skill_article publish --commit <commit>' < article.md

`finalize` records that the skill is finished at that Git commit (the explicit gate); `publish` reads the article from
stdin and only succeeds from the finalized commit. Prints JSON; exit 1 when rejected."""
import json
import sys


def main(stdin=sys.stdin, stdout=sys.stdout, service=None, argv=None):
    from ..services.skill_article import Rejected, publish_skill_article
    from ..services.skill_finalization import SkillFinalizations
    argv = list(sys.argv[1:] if argv is None else argv)
    if service is None:
        from ..services.blog import BlogService
        from ..services.blog_postgres import get_postgres_store
        service = BlogService(get_postgres_store())
    finalizations = SkillFinalizations(service.store)
    out = lambda payload: stdout.write(json.dumps(payload, ensure_ascii=False) + '\n')
    if argv[:1] == ['finalize'] and len(argv) == 3:
        try:
            out(finalizations.finalize(argv[1], argv[2], 'pod-tool'))
        except ValueError as exc:
            out({'ok': False, 'status': 422, 'detail': str(exc)})
            return 1
        return 0
    if argv[:1] == ['publish'] and len(argv) == 3 and argv[1] == '--commit':
        try:
            state = publish_skill_article(service, stdin.read(), finalizations=finalizations, source_commit=argv[2])
        except Rejected as exc:
            out({'ok': False, 'status': exc.status, 'detail': exc.detail})
            return 1
        slug = state.get('id') or state.get('slug')
        out({'ok': True, 'slug': slug, 'url': f'https://tymultiverse.cc/work/{slug}'})
        return 0
    out({'ok': False, 'status': 2, 'detail': 'usage: finalize <skill> <commit> | publish --commit <commit> < article.md'})
    return 2


if __name__ == '__main__':
    sys.exit(main())
