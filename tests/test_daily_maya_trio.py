from datetime import date

from sqlalchemy import create_engine, text as sql

from maya_sawa.databases.market_audio_db import MarketAudioDatabase
from maya_sawa.services.daily_maya_trio import split_turns, timeline_voice
from maya_sawa.services.market_audio_worker import MarketAudioWorker
from maya_sawa.services.market_presenters import presenter_for_day


def test_wednesday_is_the_trio_day_and_has_no_other_version():
    wednesday = presenter_for_day(date(2026, 12, 9))
    assert wednesday['id'] == 'trio' and not wednesday['japaneseVoice']
    assert presenter_for_day(date(2026, 12, 7))['japaneseVoice']  # Chin days keep Maya's Japanese edition


def test_turns_alternate_and_merge_short_paragraphs():
    script = '\n\n'.join(['甲' * 200, '乙' * 50, '丙' * 120, '丁' * 300, '戊' * 20])
    turns = split_turns(script, ['chin', 'uiobbeci'], min_chars=150)
    assert [speaker for speaker, _ in turns] == ['chin', 'uiobbeci', 'chin']
    assert ''.join(t for _, t in turns) == script.replace('\n\n', '')


def test_timeline_marks_start_seconds_from_constant_bitrate():
    assert timeline_voice([('maya', b'x' * 6000), ('chin', b'x' * 12000), ('uiobbeci', b'')]) == 'trio:maya@0.0,chin@1.0,uiobbeci@3.0'


def test_trio_episode_opens_in_japanese_then_alternates_voices():
    db = MarketAudioDatabase(create_engine('sqlite:///:memory:'))
    script = '\n\n'.join([('第一段' * 50 + '。') * 2, ('第二段' * 50 + '。') * 2, ('第三段' * 50 + '。') * 2])
    db.enqueue('daily', '2026-12-09', 1, script)
    calls = []

    class Provider:
        @staticmethod
        def billable_characters(text): return len(text)
        def synthesize(self, text, voice=None, style=None):
            calls.append(voice)
            return b'x' * 6000, 'audio/mpeg', voice
        def merge_parts(self, parts): return b''.join(parts)

    worker = MarketAudioWorker(db, Provider(), enabled=True, monthly_char_limit=100000,
                               presenter_tone=lambda text, presenter: text)
    assert worker.process_one() == 'ready'
    assert db.list_ready() and all(item['productType'] == 'daily' for item in db.list_ready())
    assert calls[0].startswith('ja-JP-')  # Maya's Japanese opening
    with db.engine.connect() as connection:
        voice, spoken = connection.execute(sql(
            "select voice, spoken_text from maya_sawa_market_audio where product_type = 'daily'")).one()
    assert voice.startswith('trio:maya@0.0,chin@1.0,uiobbeci@2.0')
    assert spoken.startswith('おはようございます。キャスターのMayaです。')


def test_each_chinese_presenter_introduces_themself_on_their_first_turn():
    """2026-12-09: after Maya's Japanese opening the Chinese presenters started reading without saying who they are."""
    db = MarketAudioDatabase(create_engine('sqlite:///:memory:'))
    script = '\n\n'.join([('第一段' * 50 + '。') * 2, ('第二段' * 50 + '。') * 2, ('第三段' * 50 + '。') * 2])
    db.enqueue('daily', '2026-12-09', 1, script)
    texts = []

    class Provider:
        @staticmethod
        def billable_characters(text): return len(text)
        def synthesize(self, text, voice=None, style=None):
            texts.append(text)
            return b'x' * 6000, 'audio/mpeg', voice
        def merge_parts(self, parts): return b''.join(parts)

    worker = MarketAudioWorker(db, Provider(), enabled=True, monthly_char_limit=100000,
                               presenter_tone=lambda text, presenter: text)
    assert worker.process_one() == 'ready'
    assert texts[1].startswith('早安，我是研究員陳子晴。第一段')
    assert texts[2].startswith('我是研究員Uiobbeci。第二段')
    assert texts[3].lstrip().startswith('第三段')  # only the first turn of each presenter


def test_japanese_opening_says_chinese_names_with_their_chinese_sound():
    """2026-12-09: Nanami read 陳子晴 with Japanese kanji readings; Maya says it in katakana close to Mandarin."""
    from maya_sawa.services.daily_maya_trio import trio_opening
    from maya_sawa.services.market_presenters import PRESENTERS, japanese_spoken_name
    assert japanese_spoken_name(PRESENTERS['chin']) == 'チェン・ズーチン'
    opening = trio_opening(PRESENTERS, presenter_for_day(date(2026, 12, 9)))
    assert '陳子晴' not in opening and 'チェン・ズーチン' in opening


def test_opening_uses_ai_text_only_when_it_names_all_three():
    from maya_sawa.services.daily_maya_trio import write_opening
    names = ('Maya', '陳子晴', 'Uiobbeci')
    good = 'さて、おはようございます。Mayaです。左に陳子晴さん、右にUiobbeciさん。ここからは中国語でどうぞ。'
    assert write_opening('DEFAULT', names, '冷靜', 'style', lambda prompt: good) == good
    assert write_opening('DEFAULT', names, '冷靜', 'style', lambda prompt: 'おはようございます。Mayaです。') == 'DEFAULT'
    assert write_opening('DEFAULT', names, '冷靜', 'style', lambda prompt: 1 / 0) == 'DEFAULT'
    prompts = []
    write_opening('DEFAULT', names, '冷靜自律', 'です・ます調', lambda prompt: prompts.append(prompt) or '')
    assert '冷靜自律' in prompts[0] and 'です・ます調' in prompts[0]


def test_worker_passes_the_default_opening_to_the_ai_writer():
    db = MarketAudioDatabase(create_engine('sqlite:///:memory:'))
    db.enqueue('daily', '2026-12-09', 1, ('第一段' * 50 + '。') * 4)

    class Provider:
        @staticmethod
        def billable_characters(text): return len(text)
        def synthesize(self, text, voice=None, style=None): return b'x' * 6000, 'audio/mpeg', voice
        def merge_parts(self, parts): return b''.join(parts)

    seen = []
    worker = MarketAudioWorker(db, Provider(), enabled=True, monthly_char_limit=100000,
                               opening_writer=lambda trio, default: seen.append(default) or 'AIの開場です。')
    assert worker.process_one() == 'ready'
    assert seen[0].startswith('おはようございます。')
    with db.engine.connect() as connection:
        spoken = connection.execute(sql("select spoken_text from maya_sawa_market_audio where product_type = 'daily'")).scalar()
    assert spoken.startswith('AIの開場です。')


def test_recordings_store_who_read_them():
    """2026-12-09: the Learn page showed 陳子晴 on old Maya episodes because it guessed from the voice."""
    db = MarketAudioDatabase(create_engine('sqlite:///:memory:'))
    db.enqueue('daily', '2026-12-09', 1, ('第一段' * 50 + '。') * 4)
    db.enqueue('daily', '2026-12-07', 1, '今天市場的第一段內容。')

    class Provider:
        @staticmethod
        def billable_characters(text): return len(text)
        def synthesize(self, text, voice=None, style=None): return b'x' * 6000, 'audio/mpeg', voice
        def merge_parts(self, parts): return b''.join(parts)

    worker = MarketAudioWorker(db, Provider(), enabled=True, monthly_char_limit=100000,
                               japanese_translator=lambda code, text: ('タイトル', '本文。'))
    assert worker.process_one() == 'ready' and worker.process_one() == 'ready'
    presenters = {(item['productType'], item['code']): item['presenter'] for item in db.list_ready()}
    assert presenters == {('daily', '2026-12-09'): 'trio', ('daily', '2026-12-07'): 'chin',
                          ('daily-ja', '2026-12-07'): 'maya'}


def test_youtube_treats_trio_voice_as_trio():
    from maya_sawa.services.youtube_daily import presenter_for_voice
    assert presenter_for_voice('trio:maya@0.0,chin@7.4') == 'trio'
