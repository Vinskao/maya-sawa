import xml.etree.ElementTree as ET

from maya_sawa.services.podcast_feed import build_podcast_rss, describe_sources

ITUNES = '{http://www.itunes.com/dtds/podcast-1.0.dtd}'
CONFIG = {
    'title': 'Birch Investments 每日市場精讀',
    'description': '每日市場精讀。',
    'link': 'https://tymultiverse.cc/learn/',
    'language': 'zh-tw',
    'author': 'Birch Investments',
    'ownerName': 'Birch Investments',
    'ownerEmail': 'postmaster@tymultiverse.cc',
    'imageUrl': 'https://tymultiverse.cc/images/podcast-cover.jpg',
    'category': 'Business',
    'subcategory': 'Investing',
    'audioBaseUrl': 'https://tymultiverse.cc/api/market/audio',
    'disclaimer': '本節目為 AI 合成語音，內容僅供參考，不構成投資建議。',
}


def episode(**overrides):
    row = {'id': 'a1b2', 'revision': 1, 'day': '2026-11-03', 'title': '淨流動性與聯發科的出貨驗證',
           'content': '第一段。第二段 & 風險 <測試>。', 'sources': ['stock:2330:2', 'macro-node:NET-LIQUIDITY:2',
                                                              'https://www.bls.gov/news.release/empsit.nr0.htm'],
           'createdAt': '2026-11-03T01:40:00+00:00', 'size': 719136}
    row.update(overrides)
    return row


def parse(items):
    return ET.fromstring(build_podcast_rss(items, CONFIG))


def test_channel_has_the_fields_spotify_requires():
    channel = parse([episode()]).find('channel')
    assert channel.find('title').text == 'Birch Investments 每日市場精讀'
    assert channel.find('language').text == 'zh-tw'
    assert channel.find(ITUNES + 'explicit').text == 'false'
    assert channel.find(ITUNES + 'owner/' + ITUNES + 'email').text == 'postmaster@tymultiverse.cc'
    assert channel.find(ITUNES + 'image').get('href') == 'https://tymultiverse.cc/images/podcast-cover.jpg'
    category = channel.find(ITUNES + 'category')
    assert category.get('text') == 'Business' and category.find(ITUNES + 'category').get('text') == 'Investing'


def test_each_episode_has_title_enclosure_guid_and_date():
    item = parse([episode()]).find('channel/item')
    assert item.find('title').text == '淨流動性與聯發科的出貨驗證'
    enclosure = item.find('enclosure')
    assert enclosure.get('url') == 'https://tymultiverse.cc/api/market/audio/daily/a1b2/1'
    assert enclosure.get('type') == 'audio/mpeg' and enclosure.get('length') == '719136'
    guid = item.find('guid')
    assert guid.text == 'a1b2' and guid.get('isPermaLink') == 'false'
    assert item.find('pubDate').text == 'Tue, 03 Nov 2026 01:40:00 +0000'


def test_show_notes_list_readable_sources_and_the_disclaimer_with_escaping():
    notes = parse([episode()]).find('channel/item/description').text
    assert '第一段。' in notes and '&amp; 風險 &lt;測試&gt;' in notes
    assert 'TY Multiverse 個股分析 2330（第 2 版）' in notes
    assert 'TY Multiverse 總經分析：Fed 資產負債表與淨流動性（第 2 版）' in notes
    assert 'https://www.bls.gov/news.release/empsit.nr0.htm' in notes
    assert '不構成投資建議' in notes
    assert 'stock:2330:2' not in notes


def test_newest_episode_first_and_untitled_legacy_episode_gets_a_dated_title():
    older = episode(id='old', day='2026-11-02', title=None, createdAt='2026-11-02T01:40:00+00:00')
    newer = episode(id='new', day='2026-11-03')
    titles = [i.find('title').text for i in parse([older, newer]).findall('channel/item')]
    assert titles == ['淨流動性與聯發科的出貨驗證', '每日市場精讀｜2026/11/02']


def test_episode_without_audio_size_is_left_out_of_the_feed():
    items = parse([episode(id='ready'), episode(id='nosize', size=0)]).findall('channel/item')
    assert [i.find('guid').text for i in items] == ['ready']


def test_describe_sources_covers_known_reference_types_and_keeps_unknown_text():
    assert describe_sources(['stock:2330:2']) == ['TY Multiverse 個股分析 2330（第 2 版）']
    assert describe_sources(['macro-node:NET-LIQUIDITY:2']) == ['TY Multiverse 總經分析：Fed 資產負債表與淨流動性（第 2 版）']
    # 2026-12-23: listeners saw internal codes (CREDIT-SPREADS, macro:US:33)
    assert describe_sources(['macro:US:33']) == ['TY Multiverse 美國總體經濟分析（第 33 版）']
    assert describe_sources(['macro-node:RETIRED-NODE:1']) == ['TY Multiverse 總經分析（第 1 版）']
    names = {'3081': '聯亞', 'AVGO-US': 'Broadcom'}
    assert describe_sources(['stock:3081:4', 'stock:AVGO-US:1'], names) == [
        'TY Multiverse 個股分析 聯亞（3081）（第 4 版）', 'TY Multiverse 個股分析 Broadcom（AVGO）（第 1 版）']
    assert describe_sources(['https://example.com/a?b=1']) == ['https://example.com/a?b=1']
    assert describe_sources(['something-else']) == ['something-else']


def test_company_names_come_from_industry_groups_then_research_records_without_the_code():
    from maya_sawa.services.company_names import company_names
    research = [{'code': 'AVGO-US', 'name': 'Broadcom'}, {'code': '2383', 'name': '台光電 2383'}, {'code': '3081', 'name': '聯亞光電'},
                {'code': '2308', 'name': '台達電 2308（電源與散熱／AI 資料中心）'}, {'code': 'JBL-US', 'name': 'Jabil（JBL-US）'}, {'code': '9999', 'name': None}]

    def broken():
        raise RuntimeError('down')
    assert company_names(lambda: {'3081': '聯亞'}, lambda: research) == {
        '3081': '聯亞', 'AVGO-US': 'Broadcom', '2383': '台光電', '2308': '台達電', 'JBL-US': 'Jabil'}
    assert company_names(broken, lambda: research)['AVGO-US'] == 'Broadcom'
    assert company_names(lambda: {'3081': '聯亞'}, broken) == {'3081': '聯亞'}
