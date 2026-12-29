"""2026-12-24: the content decides who speaks. Maya: top-down; Chin: macro; Uiobbeci: industries and companies."""
from datetime import date
import shutil
import subprocess

import pytest
from sqlalchemy import create_engine, text as sql

from maya_sawa.databases.daily_maya_db import DailyMayaDatabase
from maya_sawa.databases.market_audio_db import MarketAudioDatabase
from maya_sawa.services import youtube_daily
from maya_sawa.services.daily_maya_cast import (cast_ids, cast_turns, check_speakers, clip_set, infer_speakers, owners_apply,
                                                paragraphs, parse_timeline, presenter_id)
from maya_sawa.services.market_audio_worker import MarketAudioWorker
from maya_sawa.services.market_presenters import PRESENTERS

TOP = '費城半導體指數昨晚又跌了，台股大盤也走弱，融資維持率掉回警戒附近，融資戶被迫賣股的風險升高。'
MACRO = '美國十年期公債殖利率站上百分之五，實質利率也升高，未來賺的錢換算成今天的價值就變少。'
CREDIT = '高收益債利差是信用較差的公司借錢時比美國政府多付的利息，最近還在縮小。'
INDUSTRY = '聯亞十一月營收大約是去年同期的三倍，毛利率接近六成，光通訊同業也跟著成長。'
START = '今天要看的是，機房越蓋越多，供應商多久才收得回錢。'
END = '總結來看，方向沒有變，接下來看驗證。今天的市場精讀到這裡，我們下次見。'


def who(*parts):
    return infer_speakers(list(parts))


def test_each_paragraph_goes_to_the_researcher_whose_field_it_is():
    assert who(START, TOP, MACRO, CREDIT, INDUSTRY, END) == ['maya', 'maya', 'chin', 'chin', 'uiobbeci', 'maya']


def test_only_the_researchers_with_something_to_say_appear():
    assert who(START, MACRO, INDUSTRY, END) == ['chin', 'chin', 'uiobbeci', 'uiobbeci']
    assert who(START, INDUSTRY, INDUSTRY, END) == ['uiobbeci'] * 4
    assert presenter_id(['chin', 'uiobbeci']) == 'cast' and presenter_id(['uiobbeci']) == 'uiobbeci'
    assert presenter_id(['maya', 'chin', 'uiobbeci']) == 'trio'


def test_the_writers_own_list_wins_and_a_wrong_one_is_explained():
    script = '\n\n'.join([START, MACRO, INDUSTRY])
    assert cast_ids(cast_turns(script, ['maya', 'chin', 'uiobbeci'])) == ['maya', 'chin', 'uiobbeci']
    assert '3 段' in check_speakers(script, ['maya']) and 'ann' in check_speakers(script, ['maya', 'chin', 'ann'])
    assert check_speakers(script, ['maya', 'chin', 'uiobbeci']) is None


def test_every_word_of_the_script_is_spoken_even_without_paragraphs():
    script = (TOP + MACRO + INDUSTRY) * 3
    assert ''.join(paragraphs(script)) == script
    assert ''.join(text for _, text in cast_turns(script)).replace('\n\n', '') == script


def test_the_split_starts_on_christmas_eve_and_leaves_older_episodes_alone():
    assert owners_apply(date(2026, 12, 24)) and not owners_apply(date(2026, 12, 23))


class Provider:
    def __init__(self): self.calls = []
    @staticmethod
    def billable_characters(text): return len(text)
    def synthesize(self, text, voice=None, style=None):
        self.calls.append((voice, text))
        return b'x' * 6000, 'audio/mpeg', voice
    def merge_parts(self, parts): return b''.join(parts)


def record(script, speakers=None):
    db, provider = MarketAudioDatabase(create_engine('sqlite:///:memory:')), Provider()
    db.enqueue('daily', '2026-12-24', 1, script)
    worker = MarketAudioWorker(db, provider, enabled=True, monthly_char_limit=100000, daily_speakers=lambda code: speakers,
                               japanese_translator=lambda code, text: pytest.fail('no Japanese edition any more'),
                               presenter_tone=lambda text, presenter: text)
    assert worker.process_one() == 'ready'
    return provider.calls, db.list_ready()


def test_three_fields_make_a_three_voice_episode_with_introductions():
    calls, ready = record('\n\n'.join([START, TOP, MACRO, INDUSTRY, END]))
    voices = {key: PRESENTERS[key]['voice'] for key in ('maya', 'chin', 'uiobbeci')}
    assert [voice for voice, _ in calls] == [voices['maya'], voices['chin'], voices['uiobbeci'], voices['maya']]
    assert calls[0][1].startswith('早安，我是基金經理人Maya。')
    assert calls[1][1].startswith('我是總經研究員陳子晴。') and calls[2][1].startswith('我是產業研究員Uiobbeci。')
    assert not calls[3][1].startswith('我是')
    assert [(row['productType'], row['presenter']) for row in ready] == [('daily', 'trio')]
    assert ready[0]['voice'] == 'trio:maya@0.0,chin@1.0,uiobbeci@2.0,maya@3.0'


def test_two_fields_make_a_two_voice_episode_and_one_field_a_single_voice():
    _, two = record('\n\n'.join([MACRO, INDUSTRY]))
    assert two[0]['presenter'] == 'cast' and two[0]['voice'] == 'cast:chin@0.0,uiobbeci@1.0'
    calls, one = record('\n\n'.join([INDUSTRY, INDUSTRY]))
    assert len(calls) == 1 and one[0]['presenter'] == 'uiobbeci' and one[0]['voice'] == PRESENTERS['uiobbeci']['voice']


def test_speakers_are_stored_with_the_draft():
    from datetime import datetime, timezone
    db = DailyMayaDatabase(create_engine('sqlite:///:memory:'))
    now = datetime(2026, 12, 24, tzinfo=timezone.utc)
    row, _ = db.submit('2026-12-24', '內容。', ['macro:US:1'], now, speakers=['chin'])
    assert row['speakers'] == ['chin']
    assert db.submit('2026-12-24', '另一篇。', ['macro:US:1'], now)[0]['speakers'] is None


def test_video_uses_the_clips_of_exactly_the_people_in_the_episode():
    assert clip_set(['maya', 'chin', 'uiobbeci'])['maya'] == ['reporterTrioMaya.mp4']
    assert clip_set(['uiobbeci', 'maya'])['uiobbeci'] == ['reporterDuoUiobbeci.mp4']
    assert clip_set(['chin', 'uiobbeci'])['chin'] == ['reporter陳子晴.mp4']
    assert youtube_daily.presenter_for_voice('cast:chin@0.0,uiobbeci@9.0') == 'cast'
    assert youtube_daily.presenter_for_voice(PRESENTERS['maya']['voice']) == 'maya'
    assert youtube_daily.clip_name(PRESENTERS['maya']['voice'], 1) == 'reporterMaya2.mp4'
    assert parse_timeline('cast:chin@0.0,uiobbeci@9.5') == [('chin', 0.0), ('uiobbeci', 9.5)]
    assert parse_timeline('zh-CN-XiaoyiNeural') == []


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='needs ffmpeg')
def test_real_video_switches_to_the_speaker_at_the_right_second(tmp_path):
    """Chin's clip is red, Uiobbeci's is green and a different size; she takes over at 3 s of an 8 s narration."""
    def clip(color, size):
        path = tmp_path / f'{color}.mp4'
        subprocess.run(['ffmpeg', '-y', '-f', 'lavfi', '-i', f'color={color}:s={size}:d=1.2:r=24', '-pix_fmt', 'yuv420p', str(path)],
                       check=True, capture_output=True)
        return path.read_bytes()
    data = {'reporter陳子晴.mp4': clip('red', '608x832'), 'reporterUiobbeci.mp4': clip('lime', '768x832')}
    mp3 = tmp_path / 'a.mp3'
    subprocess.run(['ffmpeg', '-y', '-f', 'lavfi', '-i', 'sine=d=8', '-b:a', '48k', str(mp3)], check=True, capture_output=True)
    out = tmp_path / 'out.mp4'
    out.write_bytes(youtube_daily.build_mp4(mp3.read_bytes(), 'cast:chin@0.0,uiobbeci@3.0', fetch=data.__getitem__))
    assert abs(youtube_daily.probe_seconds(str(out)) - 8) < 0.3

    def pixel(second):
        raw = subprocess.run(['ffmpeg', '-v', 'error', '-ss', str(second), '-i', str(out), '-frames:v', '1', '-vf', 'crop=2:2:960:270',
                              '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], check=True, capture_output=True).stdout
        return 'red' if raw[0] > raw[1] else 'green'
    assert [pixel(second) for second in (0.5, 2.7, 3.3, 7.5)] == ['red', 'red', 'green', 'green']


def test_a_missing_clip_falls_back_to_the_picture_instead_of_the_wrong_person():
    assert youtube_daily.build_turns('.', None, None, 5, 'cast:chin@0.0,uiobbeci@3.0', fetch=lambda name: 1 / 0, run=None) is False


# ---- 2026-12-28: the four assistants speak too ----

def test_assistants_explain_and_their_researcher_sums_up_after_them():
    from maya_sawa.services.daily_maya_cast import team_problem

    day = date(2026, 12, 29)
    assert team_problem(day, ['maya', 'shuan', 'chin', 'yui', 'doire', 'uiobbeci', 'maya']) is None
    assert team_problem(day, ['maya', 'doire', 'uiobbeci', 'maya']) is None  # only who has something new
    assert '至少要有一位研究助理' in team_problem(day, ['maya', 'chin', 'maya']) and team_problem(day, None)
    assert '由 chin 統整' in team_problem(day, ['maya', 'chin', 'kagura', 'maya'])
    assert '由 uiobbeci 統整' in team_problem(day, ['shuan', 'chin', 'yui', 'maya'])
    assert team_problem(date(2026, 12, 28), ['maya', 'chin', 'maya']) is None
    assert team_problem(day, ['nobody']) is None  # check_speakers already says so


def test_whose_skill_is_used_has_to_speak():
    """2026-12-29: the first episode with assistants gave the cloud companies' spending to Chin, so Yui, whose skill it is, was missing."""
    from maya_sawa.services.daily_maya_cast import skill_problem

    day = date(2026, 12, 29)
    rates, cloud = '十年期實質利率沒有變。', '利率沒有下來。雲端業者的資本支出最新一季仍是兩千多億美元，沒有下修。'
    revenue, both = '中磊十一月營收比去年多五成。', '這兩家營收有支撐。'
    parts = ['追繳戶少了，壓力解除了嗎。', rates, cloud, revenue, both, '大盤壓力緩和。']
    said = skill_problem(day, '\n\n'.join(parts), ['maya', 'shuan', 'chin', 'doire', 'uiobbeci', 'maya'])
    assert '雲端業者的資本支出' in said and '由 yui 說明' in said and 'shuan' not in said and 'doire' not in said and 'kagura' not in said
    parts.insert(3, '微軟這一季的資本支出又增加。')
    assert skill_problem(day, '\n\n'.join(parts), ['maya', 'shuan', 'chin', 'yui', 'doire', 'uiobbeci', 'maya']) is None  # not all seven: nothing about Taiwan's exports
    assert skill_problem(day, '\n\n'.join(['外銷訂單年增兩成。', *parts]), ['maya', 'maya', 'shuan', 'chin', 'yui', 'doire', 'uiobbeci', 'maya']).count('由 kagura 說明') == 1
    assert skill_problem(date(2026, 12, 28), rates, ['chin']) is None and skill_problem(day, rates, ['chin', 'maya']) is None  # the count is reported elsewhere


@pytest.mark.parametrize('text, who', [
    ('海關出口金額創新高。', ['kagura']), ('景氣燈號轉為黃紅燈。', ['kagura']), ('台幣匯率升破三十。', ['kagura']), ('聯準會按兵不動。', ['shuan']),
    ('美國十一月通膨降溫。', ['shuan']), ('輝達財報優於預期，毛利率持平。', ['yui', 'doire']), ('博通營收年增三成。', ['yui']), ('聯亞存貨增加。', ['doire']),
    ('大盤量縮，維持率下滑。', []), ('賣壓出口在季線。', []), ('外資連買八天。', [])])
def test_the_words_that_belong_to_one_assistant(text, who):
    from maya_sawa.services.daily_maya_cast import skills_used

    assert sorted(skills_used(text)) == sorted(who)


def test_assistants_introduce_themselves_and_use_their_own_clips():
    from maya_sawa.services.daily_maya_cast import with_introductions

    assert with_introductions([('maya', '開場。'), ('shuan', '通膨。'), ('chin', '統整。')])[1] == ('shuan', '我是美股總經研究助理Shuan。通膨。')
    assert presenter_id(['maya', 'shuan', 'chin']) == 'cast' and presenter_id(['chin', 'maya', 'uiobbeci']) == 'trio'
    clips = clip_set(['maya', 'doire', 'uiobbeci'])
    assert clips['doire'] == ['reporterDoire.mp4', 'reporterDoire2.mp4'] and clips['maya'] == ['reporterTrioMaya.mp4']  # studio, cut to the assistant outside
    assert parse_timeline('cast:maya@0.0,yui@7.5') == [('maya', 0.0), ('yui', 7.5)]


def test_the_sheet_personality_of_an_assistant_never_reaches_the_tone_prompt():
    from maya_sawa.main import _sheet_personality

    assert _sheet_personality(PRESENTERS['yui']) == PRESENTERS['yui']['personality']


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg not installed')
def test_an_assistant_without_a_clip_is_a_picture_and_the_others_keep_their_clips(tmp_path):
    def made(name, *args):
        subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', *args, str(tmp_path / name)], check=True)
        return (tmp_path / name).read_bytes()
    clip = made('c.mp4', '-f', 'lavfi', '-i', 'testsrc=size=320x180:rate=30:duration=1', '-pix_fmt', 'yuv420p')
    still = made('s.webp', '-f', 'lavfi', '-i', 'color=c=red:size=1280x720', '-frames:v', '1')
    sound = made('a.mp3', '-f', 'lavfi', '-i', 'sine=duration=9')
    asked = []

    def fetch(name):
        asked.append(name)
        if name.startswith('reporterDoire'):
            raise RuntimeError('404')
        return still if name.endswith('.webp') else clip
    (tmp_path / 'out.mp4').write_bytes(youtube_daily.build_mp4(sound, 'cast:maya@0.0,doire@3.0,uiobbeci@6.0', fetch=fetch))
    assert youtube_daily.ASSISTANT_STILL.format('doire') in asked and 'reporterTrio.png' not in asked
    pixel = subprocess.run(['ffmpeg', '-loglevel', 'error', '-ss', '4.5', '-i', str(tmp_path / 'out.mp4'), '-frames:v', '1', '-vf', 'scale=1:1',
                            '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'], capture_output=True, check=True).stdout
    assert pixel[0] > 150 and pixel[1] < 90  # the red picture while Doire speaks
    assert abs(youtube_daily.probe_seconds(str(tmp_path / 'out.mp4')) - 9) < 0.5


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg not installed')
def test_a_tall_clip_is_shown_from_the_head_to_the_waist_and_never_below_the_top_half(tmp_path):
    """480 x 832 like the real ones: green above the head, red from head to waist, blue from the middle down."""
    clip, out = str(tmp_path / 'tall.mp4'), str(tmp_path / 'out.mp4')
    bands = 'color=c=red:size=480x832:rate=16:duration=1,drawbox=y=0:h=112:c=green:t=fill,drawbox=y=420:h=412:c=blue:t=fill'
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', bands, '-pix_fmt', 'yuv420p', clip], check=True)
    subprocess.run(youtube_daily.framed_pingpong_command(clip, out, youtube_daily.OUTSIDE_VIEW), check=True, capture_output=True)
    raw = subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', out, '-frames:v', '1', '-vf', 'crop=2:540:960:0', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                         capture_output=True, check=True).stdout
    column = [raw[row * 6:row * 6 + 3] for row in range(540)]
    assert len(column) == 540 and all(red > 200 and green < 60 and blue < 60 for red, green, blue in column[4:536])


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg not installed')
@pytest.mark.parametrize('who', ['kagura', 'doire'])
def test_the_belly_is_never_in_the_public_video(who, tmp_path):
    """Red only inside the rows the public may see, blue everywhere else: not one blue row comes out."""
    top, bottom = youtube_daily.PRESENTERS[who]['publicRows']
    clip, out = str(tmp_path / 'tall.mp4'), str(tmp_path / 'out.mp4')
    bands = f'color=c=blue:size=480x832:rate=16:duration=1,drawbox=y={top - 2}:h={bottom - top + 4}:c=red:t=fill'
    subprocess.run(['ffmpeg', '-loglevel', 'error', '-y', '-f', 'lavfi', '-i', bands, '-pix_fmt', 'yuv420p', clip], check=True)
    subprocess.run(youtube_daily.framed_pingpong_command(clip, out, youtube_daily.clip_view(who)), check=True, capture_output=True)
    raw = subprocess.run(['ffmpeg', '-loglevel', 'error', '-i', out, '-frames:v', '1', '-vf', 'crop=2:540:960:0', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-'],
                         capture_output=True, check=True).stdout
    assert len(raw) == 540 * 6 and all(raw[row * 6] > 200 and raw[row * 6 + 2] < 60 for row in range(540))


def test_only_episodes_with_somebody_shown_closer_are_uploaded_again():
    version = youtube_daily.video_version
    assert version('cast:maya@0,shuan@5,chin@9') == version('cast:maya@0,uiobbeci@5') == f'{youtube_daily.VIDEO_VERSION}-cast'
    assert version('cast:maya@0,doire@5') == version('cast:maya@0,kagura@5') == f'{youtube_daily.VIDEO_VERSION}-cast-closer'
    assert youtube_daily.clip_view('yui') == youtube_daily.OUTSIDE_VIEW and youtube_daily.clip_view('maya') == youtube_daily.PUBLIC_VIEW
