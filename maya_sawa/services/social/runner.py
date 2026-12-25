"""Publisher: every new public analysis revision goes to every configured channel as soon as it is saved.

A save fires `RunTrigger` (coalesced over a short delay); an hourly catch-up sweep retries failed/queued posts."""
import asyncio
import json
import logging
import os
import threading
from datetime import datetime, timedelta, timezone

from .meta import Ambiguous, AuthError, PublishError
from . import linkedin
from .outbox import MAX_ATTEMPTS
from ..schedule_log import beat

logger = logging.getLogger(__name__)
CURSOR = 'cursor'
TRIGGER_DELAY_SECONDS = 30  # saves within this window go out in one run
CATCHUP_SECONDS = 600  # sweep: retries and the next backlog item
BACKLOG_AT = 'backlog_at'
BACKLOG_GAP = timedelta(minutes=9)  # backlog goes out one analysis per sweep (10 min); 9 min so a sweep a moment early still counts


class RunTrigger:
    """Run `run` once, `delay` seconds after the first fire; fires while one is pending join it. Runs never overlap."""

    def __init__(self, run, delay=TRIGGER_DELAY_SECONDS):
        self.run, self.delay = run, delay
        self._lock, self._running = threading.Lock(), threading.Lock()
        self._pending = False

    def fire(self):
        with self._lock:
            if self._pending:
                return
            self._pending = True
        timer = threading.Timer(self.delay, self._go)
        timer.daemon = True
        timer.start()

    def _go(self):
        with self._running:
            with self._lock:
                self._pending = False  # a save during this run schedules the next one
            try:
                self.run()
            except Exception:
                logger.exception('Triggered social publish run failed')


def run_once(outbox, *, sources, current, publishers, now, notify, pause=lambda seconds: None):
    """One pass. `sources(None)` lists the latest public analysis of every stock plus macro:US; each must end up
    published on every configured channel, so anything not yet posted (including old backlog) is queued and sent."""
    outbox.stall(now)
    channels = [channel for channel in ('facebook', 'instagram', 'threads', 'linkedin') if channel in publishers]
    last_run = outbox.get(CURSOR)
    fresh = set()  # saved since the previous run: posted at once; everything else is backlog, paced
    for source in sorted(sources(None), key=lambda row: row['updatedAt']):
        updated = datetime.fromisoformat(source['updatedAt'])
        outbox.ensure(source['id'], channels, updated)
        if last_run and updated > datetime.fromisoformat(last_run):
            fresh.add(source['id'])
    outbox.set(CURSOR, now.isoformat())

    backlog_at = outbox.get(BACKLOG_AT)
    backlog_open = backlog_at is None or now - datetime.fromisoformat(backlog_at) >= BACKLOG_GAP
    backlog_item = None
    # stable sort: fresh saves first, then never-tried backlog, then retries of failed posts; oldest first within each
    due = sorted(outbox.due(), key=lambda row: (row['id'] not in fresh, row['state'] == 'failed'))
    blocked, published, first = set(), 0, True
    for row in due:
        channel = row['channel']
        if channel in blocked or channel not in publishers:
            continue
        if row['id'] not in fresh:
            if not backlog_open or (backlog_item and backlog_item != row['id']):
                continue
            if backlog_item is None:
                backlog_item = row['id']
                outbox.set(BACKLOG_AT, now.isoformat())
        kind, code, revision = row['id'].split(':')
        source = current(kind, code)
        if not source or source['revision'] != int(revision):
            outbox.supersede(row['id'], channel)
            continue
        if not outbox.claim(row['id'], channel, now):
            continue
        if not first:
            pause(20)  # space posts out; bursts look like spam to the platforms
        first = False
        try:
            result = publishers[channel](source)
        except AuthError as exc:
            outbox.requeue(row['id'], channel, exc)
            blocked.add(channel)
            if outbox.get(f'alerted:{channel}') is None:
                outbox.set(f'alerted:{channel}', 'auth')
                notify(channel, 'auth')
            continue
        except Ambiguous as exc:
            outbox.review(row['id'], channel, exc)
            notify(channel, 'pending_review')
            continue
        except PublishError as exc:
            outbox.failed(row['id'], channel, exc)
            alert_key = f"alerted:failing:{row['id']}:{channel}"
            if row['attempts'] + 1 >= MAX_ATTEMPTS and outbox.get(alert_key) is None:
                outbox.set(alert_key, str(exc)[:200])
                notify(channel, 'failing')
            continue
        except Exception as exc:  # unexpected: treat like an unknown outcome, never resend blindly
            logger.exception('Social publish crashed for %s %s', channel, row['id'])
            outbox.review(row['id'], channel, type(exc).__name__)
            notify(channel, 'pending_review')
            continue
        outbox.published(row['id'], channel, result.get('id'), result.get('url'))
        outbox.delete(f'alerted:{channel}')
        outbox.delete(f"alerted:failing:{row['id']}:{channel}")
        published += 1
    return {'published': published}


def coverage(outbox, sources, channels):
    """For the latest revision of every public analysis: its state on each channel ('missing' = not queued yet)."""
    states = {(row['id'], row['channel']): row['state'] for row in outbox.posts()}
    report = [{'id': source['id'], 'updatedAt': source['updatedAt'],
               'channels': {channel: states.get((source['id'], channel), 'missing') for channel in channels}}
              for source in sorted(sources, key=lambda row: row['updatedAt'], reverse=True)]
    return {'complete': all(state == 'published' for row in report for state in row['channels'].values()),
            'sources': report}


# ---- production wiring ----

_task = None


def enabled():
    return os.getenv('SOCIAL_PUBLISH_ENABLED', 'false').lower() == 'true'


def card_url(source):
    base = os.getenv('SOCIAL_CARD_BASE_URL', 'https://tymultiverse.cc/maya-sawa/market/publishing/cards').rstrip('/')
    return f"{base}/{source['productType']}/{source['code']}/{source['revision']}.png"


def image_urls(source, read_research=None, read_article=None):
    """The card first, then every Mermaid diagram of the stock's current research record (macro has no research).
    A blog article gets square cards of its own flowcharts instead (see blog_social)."""
    if source['productType'] == 'blog':
        from . import blog_social
        return blog_social.image_urls(source, read_article or _read_article)
    if source['productType'] == 'service':
        from . import service_promo
        return [service_promo.image_url(source)]
    urls = [card_url(source)]
    if source['productType'] != 'stock':
        return urls[:10]  # Instagram carousels hold at most 10 images
    try:
        if read_research is None:
            from ...databases.market_ai_analysis_db import market_ai_analysis_db
            read_research = lambda code: market_ai_analysis_db.read('research', code).get('analysis')
        record = read_research(source['code'])
        if record:
            from .diagram import diagram_pages
            base = card_url(source).rsplit('/cards/', 1)[0]
            count = len(diagram_pages(json.loads(record['content'])))
            urls += [f"{base}/diagrams/{source['code']}/{record['revision']}/{index}.png" for index in range(count)]
    except Exception:
        logger.warning('Research diagrams unavailable for %s; posting the card alone', source['code'])
    return urls[:10]  # Instagram carousels hold at most 10 images


def post_parts(source, channel):
    """What a publisher gets: the text for this channel, its pictures, and the film when the post is one."""
    from . import service_promo
    from .post_text import build_post
    return build_post(source, channel), image_urls(source), service_promo.video_url(source)


def _blog_service():
    if os.getenv('BLOG_ENABLED', 'false').lower() != 'true':
        return None
    from ..blog import BlogService
    from ..blog_postgres import get_postgres_store
    return BlogService(get_postgres_store())


def _read_article(slug):
    return _blog_service().read(slug)


def blog_sources():
    """New published articles; an unavailable blog store never blocks the analyses."""
    try:
        service = _blog_service()
        if service is None:
            return []
        from .blog_social import blog_sources as build
        return build(service.list())
    except Exception:
        logger.warning('Blog articles unavailable for social publishing this run')
        return []


def threads_token(outbox, refresh=None, now=None):
    """Seed from the secret once, then keep the refreshed 60-day token in the database; refresh weekly."""
    from .meta import refresh_threads_token
    now = now or datetime.now(timezone.utc)
    token = outbox.get('threads_token') or os.getenv('THREADS_ACCESS_TOKEN', '').strip()
    if not token:
        return None
    refreshed = outbox.updated_at('threads_token')
    if refreshed is None or now - refreshed > timedelta(days=7):
        try:
            token = (refresh or refresh_threads_token)(token)
            outbox.set('threads_token', token)
        except PublishError:
            logger.warning('Threads token refresh failed; using the current token')
    return token


def instagram_token(outbox, refresh=None, now=None):
    """Instagram Login token: seed from the secret once, then keep the refreshed 60-day token in the database."""
    from .meta import refresh_instagram_token
    now = now or datetime.now(timezone.utc)
    token = outbox.get('instagram_token') or os.getenv('INSTAGRAM_ACCESS_TOKEN', '').strip()
    if not token:
        return None
    refreshed = outbox.updated_at('instagram_token')
    if refreshed is None or now - refreshed > timedelta(days=7):
        try:
            token = (refresh or refresh_instagram_token)(token)
            outbox.set('instagram_token', token)
        except PublishError:
            logger.warning('Instagram token refresh failed; using the current token')
    return token


def build_publishers(outbox, notify=None):
    """Only two secrets are required (Page token, Threads token); ids come from the environment or the tokens.

    `notify(channel, reason)` is told once when the Page has no linked Instagram account, until that is fixed."""
    from . import meta
    publishers = {}
    page_token = os.getenv('META_PAGE_ACCESS_TOKEN', '').strip()
    if page_token:
        page_id, ig_user = os.getenv('META_PAGE_ID', '').strip(), os.getenv('INSTAGRAM_USER_ID', '').strip()
        looked_up = False
        if not (page_id and ig_user):
            try:
                found = meta.discover_page(page_token)
                page_id, ig_user = page_id or found['page_id'], ig_user or (found['instagram_id'] or '')
                page_token = found.get('page_token') or page_token  # a user token is swapped for the Page's own token
                looked_up = True
                _lookup_alert(outbox, notify, 'facebook', None)
            except meta.PublishError as exc:
                logger.warning('Facebook Page lookup failed (%s); Facebook and Instagram skipped this run', exc)
                _lookup_alert(outbox, notify, 'facebook', str(exc))
        _instagram_link_alert(outbox, notify, linked=bool(ig_user), checked=looked_up or bool(ig_user))
        if page_id:
            page = meta.FacebookPage(page_id, page_token)
            publishers['facebook'] = lambda source: page.publish(*post_parts(source, 'facebook'))
        if page_id and ig_user:
            ig = meta.Instagram(ig_user, page_token)
            publishers['instagram'] = lambda source: ig.publish(*post_parts(source, 'instagram'))
    ig_login_token = instagram_token(outbox)
    if ig_login_token:  # Instagram Login API: independent of the Page link, so it replaces the Page-based publisher
        try:
            login_user = meta.discover_instagram_user(ig_login_token)
        except meta.PublishError:
            logger.warning('Instagram Login lookup failed; Instagram skipped this run')
        else:
            ig_direct = meta.Instagram(login_user, ig_login_token, base=meta.INSTAGRAM_LOGIN)
            publishers['instagram'] = lambda source: ig_direct.publish(*post_parts(source, 'instagram'))
            outbox.delete('alerted:instagram_link')
    token = threads_token(outbox)
    if token:
        threads_user = os.getenv('THREADS_USER_ID', '').strip()
        if not threads_user:
            try:
                threads_user = meta.discover_threads_user(token)
                _lookup_alert(outbox, notify, 'threads', None)
            except meta.PublishError as exc:
                logger.warning('Threads user lookup failed (%s); Threads skipped this run', exc)
                _lookup_alert(outbox, notify, 'threads', str(exc))
        if threads_user:
            threads = meta.Threads(threads_user, token)
            publishers['threads'] = lambda source: threads.publish(*post_parts(source, 'threads'))
    linkedin_token = os.getenv('LINKEDIN_ACCESS_TOKEN', '').strip()
    if linkedin_token:
        author = os.getenv('LINKEDIN_PERSON_URN', '').strip()
        if not author:
            try:
                author = linkedin.discover_person(linkedin_token)
            except PublishError:
                logger.warning('LinkedIn member lookup failed; LinkedIn skipped this run')
        if author:
            profile = linkedin.LinkedIn(author, linkedin_token)
            publishers['linkedin'] = lambda source: profile.publish(*post_parts(source, 'linkedin'))
    return publishers


def _lookup_alert(outbox, notify, channel, error):
    """A channel whose account lookup fails publishes nothing; tell the owner once per outage, with the platform's reason."""
    key = f'alerted:lookup:{channel}'
    if error is None:
        outbox.delete(key)
    elif notify and outbox.get(key) is None:
        outbox.set(key, error[:200])
        notify(channel, 'lookup')


def _instagram_link_alert(outbox, notify, linked, checked):
    """Instagram posts only exist when the Page has a linked professional account; say so once instead of skipping silently."""
    if not checked:
        return  # the Page lookup failed: we do not know, so do not claim the link is missing
    if linked:
        outbox.delete('alerted:instagram_link')
    elif notify and outbox.get('alerted:instagram_link') is None:
        outbox.set('alerted:instagram_link', 'not_linked')
        notify('instagram', 'not_linked')


def notify_owner(channel, reason):
    from .. import telegram_notify
    names = {'facebook': 'Facebook 粉專', 'instagram': 'Instagram', 'threads': 'Threads', 'linkedin': 'LinkedIn'}
    name = names.get(channel, channel)
    if reason == 'auth':
        body = (f'{name} 授權失效，該平台貼文已保留在佇列、不會遺失。\n'
                '請更新 Jenkins credential 後重新部署；恢復後下次排程會補發。')
    elif reason == 'failing':
        body = (f'{name} 有貼文連續發布失敗 {MAX_ATTEMPTS} 次（平台拒絕，尚未發出）。之後每輪仍會自動重試直到發出；'
                '請看 /maya-sawa/market/publishing/social/status 的 error 欄位。')
    elif reason == 'lookup':
        body = (f'{name} 查不到帳號，這個平台暫停發文（貼文留在佇列，恢復後補發）。\n'
                '平台回應「API access blocked」代表 Meta 封鎖了 app 的 API 權限：請到 developers.facebook.com 的 app 主控台看「警示／App 審查」。'
                '若是 token 過期，請更新 Jenkins credential 後重新部署。')
    elif reason == 'not_linked':
        body = ('Instagram 尚未連結到 Facebook 粉專，這一輪只發 Facebook 與 Threads，Instagram 被略過；'
                '之後才連結的話，被略過的貼文不會補發。\n'
                '請在 Instagram App：個人檔案 → 編輯個人檔案 → 粉專，選 Birch Investments 連結。'
                '連結後若仍被略過，請重新產生 META_PAGE_ACCESS_TOKEN（選到 Instagram 帳號）並更新 Jenkins。')
    else:
        body = (f'{name} 有一則貼文發布結果不明，已標為 pending_review、不會自動重送。\n'
                '請到平台確認是否已發出。')
    try:
        telegram_notify.send('attention', 'Birch 社群發文需要處理', body)
    except Exception:
        logger.warning('Social publishing alert was not delivered')


def run_now():
    from ...databases.market_ai_analysis_db import market_ai_analysis_db
    from ...databases.market_dashboard_db import market_dashboard_db
    from . import service_promo
    from .outbox import SocialOutbox
    from .post_text import postable
    from .sources import public_sources, with_company_name
    outbox = SocialOutbox(market_dashboard_db.engine)

    def current(kind, code):
        if kind == 'service':
            return service_promo.current(outbox, code)
        if kind == 'blog':
            found = [source for source in blog_sources() if source['code'] == code]
            return found[0] if found else None  # unpublished or deleted: the queued post is superseded
        return with_company_name(market_ai_analysis_db.read(kind, code).get('analysis'))

    def sources(since):
        from ...databases.market_reports_db import market_reports_db
        found = public_sources(since, limit=None)['sources']
        covered = market_reports_db.report_codes()
        # a stock with no report is not posted; it waits in the report queue for the report finder
        outbox.wait_sync([s['code'] for s in found if s['productType'] == 'stock' and s['code'] not in covered],
                         covered, datetime.now(timezone.utc))
        return postable(found, covered) + blog_sources() + service_promo.sources(outbox, datetime.now(timezone.utc))

    return run_once(outbox, sources=sources,
                    current=current,
                    publishers=build_publishers(outbox, notify_owner), now=datetime.now(timezone.utc), notify=notify_owner,
                    pause=lambda seconds: __import__('time').sleep(seconds))


def _logged_run():
    logger.info('Social publish run: %s', run_now())


trigger = RunTrigger(_logged_run)


def on_analysis_saved(product_type, code, revision):
    """Listener for market_ai_analysis_db: post the new revision right away."""
    if enabled():
        trigger.fire()


async def scheduler():
    """Catch-up sweep: retries failed/queued posts and anything a lost trigger missed."""
    while True:
        try:
            await asyncio.to_thread(trigger.fire)
            await beat("social-posts")
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception('Social publish sweep failed')
            await beat("social-posts", False)
        await asyncio.sleep(CATCHUP_SECONDS)


def start():
    global _task
    if not enabled():
        return
    from ...databases.market_ai_analysis_db import market_ai_analysis_db
    if on_analysis_saved not in market_ai_analysis_db.listeners:
        market_ai_analysis_db.listeners.append(on_analysis_saved)
    if _task is None or _task.done():
        _task = asyncio.create_task(scheduler())


async def stop():
    global _task
    if _task:
        _task.cancel()
        try:
            await _task
        except asyncio.CancelledError:
            pass
        _task = None
