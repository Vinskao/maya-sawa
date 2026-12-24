import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool

from maya_sawa.api.market_audio import make_router as make_audio_router
from maya_sawa.api.podcast import make_router as make_podcast_router
from maya_sawa.databases.daily_maya_db import DailyMayaDatabase
from maya_sawa.databases.market_audio_db import MarketAudioDatabase

NOW = datetime(2026, 11, 3, 1, 30, tzinfo=timezone.utc)
CONFIG = {'title': 'Birch Investments 每日市場精讀', 'description': 'd', 'link': 'https://tymultiverse.cc/learn/',
          'language': 'zh-tw', 'author': 'Birch', 'ownerName': 'Birch', 'ownerEmail': 'postmaster@tymultiverse.cc',
          'imageUrl': 'https://tymultiverse.cc/images/podcast-cover.jpg', 'category': 'Business',
          'subcategory': 'Investing', 'audioBaseUrl': 'https://tymultiverse.cc/api/market/audio', 'disclaimer': '非投資建議。'}


def build(bilingual=False):
    engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
    daily = DailyMayaDatabase(engine)
    audio = MarketAudioDatabase(engine)
    approved, _ = daily.submit('2026-11-03', '已核准的稿。', ['stock:2330:2'], NOW, title='已核准的標題')
    daily.review(approved['id'], 'approved', 'ok', NOW)
    no_audio, _ = daily.submit('2026-11-02', '已核准但尚無語音。', ['stock:2330:2'], NOW, title='還沒有語音')
    daily.review(no_audio['id'], 'approved', 'ok', NOW)
    pending, _ = daily.submit('2026-11-03', '尚未核准的稿。', ['stock:2330:2'], NOW, title='尚未核准')
    audio.save('daily', approved['id'], 1, '已核准的稿。', b'ID3' + b'x' * 97, 'audio/mpeg', 'voice')
    if bilingual:
        audio.save('daily-ja', approved['id'], 1, '台湾市場の動き\n\n今日は台湾市場についてお話しします。',
                   b'ID3-ja', 'audio/mpeg', 'ja-JP-NanamiNeural')
    audio.save('daily', pending['id'], 1, '尚未核准的稿。', b'ID3-unapproved', 'audio/mpeg', 'voice')
    audio.save('stock', '2330', 1, '個股全文', b'ID3-stock', 'audio/mpeg', 'voice')
    app = FastAPI()
    app.include_router(make_podcast_router(audio, daily, CONFIG))
    app.include_router(make_audio_router(audio, daily))
    return TestClient(app), approved


def test_pair_has_distinct_guids_enclosures_and_shared_publication_time():
    client, approved = build(bilingual=True)
    items = ET.fromstring(client.get('/market/podcast.xml').content).findall('channel/item')
    by_guid = {item.findtext('guid'): item for item in items}
    zh, ja = by_guid[approved['id']], by_guid[approved['id'] + ':ja']
    assert ja.findtext('title') == '【日本語】台湾市場の動き'
    assert ja.findtext('pubDate') == zh.findtext('pubDate')
    assert ja.findtext('{http://purl.org/dc/elements/1.1/}language') == 'ja-JP'
    assert '今日は台湾市場についてお話しします。' in ja.findtext('description')
    path = f'/daily-ja/{approved["id"]}/1'
    assert ja.find('enclosure').get('url').endswith(path)
    assert client.get('/market/audio' + path).content == b'ID3-ja'
    assert all(item['productType'] != 'daily-ja' for item in client.get('/market/audio').json()['items'])


def test_feed_lists_only_approved_daily_episodes_that_have_audio():
    client, approved = build()
    response = client.get('/market/podcast.xml')
    assert response.status_code == 200
    assert response.headers['content-type'].startswith('application/rss+xml')
    items = ET.fromstring(response.content).findall('channel/item')
    assert [i.find('guid').text for i in items] == [approved['id']]
    assert items[0].find('title').text == '已核准的標題'
    assert items[0].find('enclosure').get('length') == '100'


def test_audio_catalog_carries_the_title_for_daily_items():
    client, approved = build()
    items = client.get('/market/audio').json()['items']
    daily = next(item for item in items if item['code'] == approved['id'])
    assert daily['title'] == '已核准的標題' and daily['day'] == '2026-11-03'
    assert daily['sources'] == ['stock:2330:2']
    assert 'size' in daily


def test_feed_is_cacheable_for_a_short_time():
    client, _ = build()
    assert 'max-age' in client.get('/market/podcast.xml').headers['cache-control']


def test_show_notes_name_the_company_and_survive_a_missing_name_list():
    def broken():
        raise RuntimeError('industry database down')
    for stock_names, expected in ((lambda: {'2330': '台積電'}, '個股分析 台積電（2330）（第 2 版）'), (broken, '個股分析 2330（第 2 版）')):
        engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        daily, audio = DailyMayaDatabase(engine), MarketAudioDatabase(engine)
        row, _ = daily.submit('2026-11-03', '已核准的稿。', ['stock:2330:2'], NOW, title='標題')
        daily.review(row['id'], 'approved', 'ok', NOW)
        audio.save('daily', row['id'], 1, '已核准的稿。', b'ID3' + b'x' * 97, 'audio/mpeg', 'voice')
        app = FastAPI()
        app.include_router(make_podcast_router(audio, daily, CONFIG, stock_names))
        response = TestClient(app).get('/market/podcast.xml')
        assert response.status_code == 200 and expected in response.text
