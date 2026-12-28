from datetime import date

from maya_sawa.services.market_presenters import (PRESENTERS, presenter_for_day, presenter_for_voice, presenter_style,
                                                 public_presenter_settings)
from maya_sawa.services.market_presenters import presenter_greeting


def test_greeting_names_the_presenter_of_that_weekday():
    # Mon Chin, Tue duo (read by Uiobbeci until Maya's part exists), Thu Uiobbeci
    assert presenter_greeting(presenter_for_day(date(2026, 11, 9))) == '早安，我是研究員陳子晴。'
    assert presenter_greeting(presenter_for_day(date(2026, 11, 10))) == '早安，我是研究員Uiobbeci。'
    assert presenter_greeting(presenter_for_day(date(2026, 11, 12))) == '早安，我是研究員Uiobbeci。'


def test_daily_presenter_schedule_and_media_are_centralized():
    assert [presenter_for_day(date(2026, 11, day))['id'] for day in range(2, 9)] == [
        'chin', 'duo', 'trio', 'uiobbeci', 'chin', 'uiobbeci', 'duo'
    ]
    assert PRESENTERS['maya']['video_file'] == 'reporterMaya.mp4'
    assert PRESENTERS['uiobbeci']['video_file'] == 'reporterUiobbeci.mp4'
    assert PRESENTERS['uiobbeci']['voice'] == 'zh-CN-XiaoyiNeural'
    assert PRESENTERS['chin']['voice'] == 'zh-CN-Xiaoqi:DragonHDFlashLatestNeural'
    assert presenter_for_day(date(2026, 11, 3))['voice'] == 'zh-CN-XiaoyiNeural'
    assert presenter_for_voice(PRESENTERS['uiobbeci']['voice'])['id'] == 'uiobbeci'
    assert presenter_for_voice(None)['id'] == 'chin'
    assert public_presenter_settings()['weeklyPresenterIds'][1] == 'duo'


def test_chin_read_the_former_maya_chinese_days_until_the_content_decided():
    xiaoqi = 'zh-CN-Xiaoqi:DragonHDFlashLatestNeural'
    wednesday = presenter_for_day(date(2026, 12, 7))  # Monday (Wednesday became the trio day)
    assert wednesday['id'] == 'chin' and wednesday['voice'] == xiaoqi
    assert wednesday['japaneseVoice'] == 'ja-JP-NanamiNeural'
    assert presenter_greeting(wednesday) == '早安，我是研究員陳子晴。'
    assert presenter_greeting(wednesday, 'ja') == 'おはようございます。キャスターのMayaです。'
    assert presenter_for_voice(xiaoqi)['id'] == 'chin' and presenter_for_voice(None)['id'] == 'chin'
    assert PRESENTERS['chin']['video_file'] == 'reporter陳子晴.mp4' and PRESENTERS['chin']['imageFile'] == 'reporter陳子晴.png'
    assert not presenter_for_day(date(2026, 12, 10)).get('japaneseVoice')   # Uiobbeci days have no Japanese
    assert public_presenter_settings()['chin']['name'] == '陳子晴'


def test_duo_days_read_chinese_by_uiobbeci_and_japanese_by_maya():
    # 2026-12-08 user decision: on duo days Maya's part is the Japanese edition.
    tuesday = presenter_for_day(date(2026, 12, 8))
    assert tuesday['id'] == 'duo' and tuesday['voice'] == 'zh-CN-XiaoyiNeural'
    assert tuesday['japaneseVoice'] == 'ja-JP-NanamiNeural'
    assert presenter_greeting(tuesday) == '早安，我是研究員Uiobbeci。'
    assert presenter_greeting(tuesday, 'ja') == 'おはようございます。キャスターのMayaです。'


def test_public_settings_expose_trio_videos_and_seats():
    trio = public_presenter_settings()['trio']
    assert trio['imageFile'] == 'reporterTrio.png'
    assert trio['videos']['chin'] == ['reporterTrio陳子晴.mp4', 'reporterTrio陳子晴2.mp4']
    assert trio['seats'] == {'left': 'chin', 'right': 'uiobbeci'}


def test_the_three_researchers_have_different_chinese_voices_and_a_field_each():
    """2026-12-24: Maya speaks Chinese again, in a voice that is neither Chin's nor Uiobbeci's."""
    people = [PRESENTERS[who] for who in ('maya', 'chin', 'uiobbeci')]
    voices = [person['voice'] for person in people]
    assert len(set(voices)) == 3 and all(voice.startswith('zh-CN-') for voice in voices)
    assert '由上而下' in people[0]['covers'] and '基金經理人' in people[0]['covers']
    assert people[1]['role'] == '總經研究員' and people[2]['role'] == '產業研究員'
    assert all(person['leavesToOthers'] and person['speechStyle'] for person in people)
    assert public_presenter_settings()['maya']['voice'] == voices[0]
    style = presenter_style(date(2026, 12, 24))
    assert [person['id'] for person in style['researchers']] == ['maya', 'chin', 'uiobbeci', 'kagura', 'shuan', 'yui', 'doire']


def test_maya_is_introduced_as_a_fund_manager_not_a_researcher():
    from maya_sawa.services.invitation import ROLES
    from maya_sawa.services.market_presenters import PRESENTERS, called

    assert PRESENTERS['maya']['role'] == ROLES['maya'] == '基金經理人'
    assert called(PRESENTERS['maya']) == '基金經理人Maya'
    assert called(PRESENTERS['chin']) == '研究員陳子晴'


def test_each_researcher_has_one_assistant_per_market():
    from maya_sawa.services.market_presenters import ASSISTANTS, PRESENTERS

    seats = {(one['reportsTo'], one['market']): (one['name'], one['role']) for one in ASSISTANTS}
    assert seats == {
        ('chin', 'taiwan'): ('Kagura', '台股總經研究助理'), ('chin', 'us'): ('Shuan', '美股總經研究助理'),
        ('uiobbeci', 'us'): ('Yui', '美股產業研究助理'), ('uiobbeci', 'taiwan'): ('Doire', '台股產業研究助理')}
    assert all(one['covers'] and one['speechStyle'] and len(one['skills']) == 3 for one in ASSISTANTS)
    assert all(one['videoFile'] == f"reporter{one['name']}.mp4" for one in ASSISTANTS)
    everyone = [PRESENTERS[who]['voice'] for who in ('maya', 'chin', 'uiobbeci', 'kagura', 'shuan', 'yui', 'doire')]
    assert len(set(everyone)) == 7  # the voice decides the delivery, so nobody may share one
