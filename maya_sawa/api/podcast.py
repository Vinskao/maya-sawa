"""Public podcast RSS for approved daily readings that already have finished audio."""
import asyncio
import json
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

from ..services.podcast_feed import build_podcast_rss

_CONFIG_PATH = Path(__file__).resolve().parents[2] / 'config' / 'podcast.json'


def load_podcast_config():
    with _CONFIG_PATH.open(encoding='utf-8') as config_file:
        return json.load(config_file)


def make_router(audio_db, daily_db, config=None):
    config = config or load_podcast_config()
    router = APIRouter(tags=['podcast'])

    def episodes():
        approved = {row['id']: row for row in daily_db.published()}
        ready = {(audio['productType'], audio['code'], audio['revision']): audio
                 for audio in audio_db.list_ready() if audio.get('size') and audio['code'] in approved}
        japanese = audio_db.japanese_podcast_scripts({
            code for product, code, revision in ready
            if product == 'daily-ja' and ('daily', code, revision) in ready
        })
        items = []
        for (product, code, revision), audio in ready.items():
            if product != 'daily':
                continue
            row = approved[code]
            episode = {'id': code, 'revision': revision, 'day': row['day'], 'title': row.get('title'),
                       'content': row['content'], 'reading': row.get('reading'), 'sources': row['sources'],
                       'createdAt': audio['createdAt'], 'size': audio['size']}
            items.append(episode)
            script = japanese.get((code, revision))
            if script and (ja_audio := ready.get(('daily-ja', code, revision))):
                title, _, content = script.partition('\n\n')
                if title and content:
                    items.append({**episode, 'title': f'【日本語】{title}', 'content': content, 'reading': None,
                                  'language': 'ja-JP', 'size': ja_audio['size']})
        return items

    @router.get('/market/podcast.xml')
    async def feed():
        try:
            items = await asyncio.to_thread(episodes)
        except Exception as exc:
            raise HTTPException(503, 'Podcast feed unavailable') from exc
        return Response(content=build_podcast_rss(items, config), media_type='application/rss+xml; charset=utf-8',
                        headers={'Cache-Control': 'public, max-age=300'})

    return router
