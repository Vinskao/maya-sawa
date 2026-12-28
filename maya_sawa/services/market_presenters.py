"""Shared presenter schedule loaded from the checked-in JSON configuration."""
from datetime import date, datetime
import json
from pathlib import Path


_SETTINGS_PATH = Path(__file__).resolve().parents[2] / 'config' / 'market-presenters.json'
with _SETTINGS_PATH.open(encoding='utf-8') as settings_file:
    _SETTINGS = json.load(settings_file)

PRESENTERS = {
    key: {**value, 'video_file': value.get('videoFile') or value.get('imageFile')}
    for key, value in _SETTINGS.items()
    if key in {'maya', 'chin', 'uiobbeci', 'duo', 'trio'}
}
WEEKLY_PRESENTER_IDS = tuple(_SETTINGS['weeklyPresenterIds'])
# From this day the content decides who speaks (daily_maya_cast.py); the weekday table only describes older episodes.
CONTENT_OWNERS_FROM = date.fromisoformat(_SETTINGS['contentOwnersFrom'])
CAST_CLIPS = _SETTINGS['castClips']
# Whose field each kind of AI analysis is (analysis_researcher.py).
ANALYSIS_OWNERS = _SETTINGS['analysisOwners']
ANALYSIS_OWNERS_FROM = datetime.fromisoformat(_SETTINGS['analysisOwnersFrom'])
# Two under each researcher, one per market (2026-12-28). They explain what they looked up; the researcher draws the conclusion and signs.
ASSISTANTS = tuple(_SETTINGS['assistants'])
ASSISTANTS_SPEAK_FROM = date.fromisoformat(_SETTINGS['assistantsSpeakFrom'])
PRESENTERS |= {one['id']: {**one, 'video_file': one['videoFile']} for one in ASSISTANTS}
# Everybody who can speak in an episode: Maya, the two researchers, the four assistants.
SPEAKERS = ('maya', 'chin', 'uiobbeci', *(one['id'] for one in ASSISTANTS))


def team_member(name: str | None) -> dict | None:
    """One of the seven by name: Maya, the two researchers, the four assistants."""
    wanted = (name or '').strip().lower()
    return next((one for one in _team() if one['name'].lower() == wanted), None)


def team_roster() -> str:
    """What the chat may say about colleagues: name, job and field."""
    boss = {one['id']: one['name'] for one in _team()}
    return '\n'.join(f"- {one['name']}：{one['role']}" + (f"，協助{boss[one['reportsTo']]}" if one.get('reportsTo') else '')
                     + f"。{one['covers']}" for one in _team())


def _team() -> list[dict]:
    return [PRESENTERS[who] for who in SPEAKERS]


def _japanese_speaker(presenter):
    """Only Maya has a Japanese version: Chin's days and Duo days (her part, 2026-12-08) add one read by Maya. Uiobbeci days are Chinese only."""
    key = presenter.get('japaneseSpeaker')
    return PRESENTERS[key] if key else None


def _day_japanese(presenter, speaker):
    """An explicit japaneseSpeaker (null on trio days: only the trio episode exists) wins over the speaker's own."""
    if 'japaneseSpeaker' in presenter:
        return _japanese_speaker(presenter)
    return _japanese_speaker(speaker)


def presenter_for_day(day: date):
    presenter = PRESENTERS[WEEKLY_PRESENTER_IDS[day.weekday()]]
    speaker = PRESENTERS[presenter['speaker']] if presenter.get('speaker') else presenter
    japanese = _day_japanese(presenter, speaker)
    return {**presenter, 'voice': speaker['voice'], 'japaneseVoice': japanese['japaneseVoice'] if japanese else None}


def japanese_spoken_name(presenter):
    """Name as the Japanese voice should say it: katakana close to the Mandarin sound (nameJa), else the name itself."""
    return presenter.get('nameJa') or presenter['name']


def called(presenter):
    """How one presenter is introduced. Maya is a fund manager, not a researcher (2026-12-28)."""
    if presenter.get('reportsTo'):
        return f"{presenter['role']}{presenter['name']}"
    return f"{'基金經理人' if presenter.get('id') == 'maya' else '研究員'}{presenter['name']}"


def presenter_greeting(presenter, language='zh'):
    """Opening line read before the script. Duo days are read by the speaker until Maya's part exists."""
    speaker = PRESENTERS[presenter['speaker']] if presenter.get('speaker') else presenter
    if language == 'ja':
        speaker = _japanese_speaker(presenter) or _japanese_speaker(speaker) or speaker
        return f"おはようございます。キャスターの{speaker['name']}です。"
    return f"早安，我是{called(speaker)}。"


def presenter_style(day: date):
    """Who reads day's episode and how the AI writer should make it sound (personality from the PeopleSystem sheet)."""
    if day >= CONTENT_OWNERS_FROM:
        return {'day': day.isoformat(), 'presenterId': 'by-content',
                'researchers': [{key: PRESENTERS[who][key] for key in
                                 ('id', 'name', 'role', 'covers', 'leavesToOthers', 'personality', 'speechStyle')}
                                for who in SPEAKERS]}
    presenter = PRESENTERS[WEEKLY_PRESENTER_IDS[day.weekday()]]
    speaker = PRESENTERS[presenter['speaker']] if presenter.get('speaker') else presenter
    japanese = _day_japanese(presenter, speaker)
    return {
        'day': day.isoformat(),
        'presenterId': presenter['id'],
        'chinese': {'name': speaker['name'], 'personality': speaker.get('personality'), 'speechStyle': speaker.get('speechStyle')},
        'japanese': ({'name': japanese['name'], 'personality': japanese.get('personality'),
                      'speechStyle': japanese.get('speechStyleJa')} if japanese else None),
    }


def presenter_for_voice(voice: str | None):
    return next((presenter for presenter in PRESENTERS.values() if voice and voice in (presenter.get('voice'), *presenter.get('formerVoices', []))), PRESENTERS['chin'])


def public_presenter_settings():
    return {
        'chin': {key: PRESENTERS['chin'][key] for key in ('id', 'name', 'nameEn', 'videoFile', 'imageFile', 'voice')},
        'maya': {'id': PRESENTERS['maya']['id'], 'name': PRESENTERS['maya']['name'],
                 'videoFile': PRESENTERS['maya']['videoFile'], 'voice': PRESENTERS['maya']['voice']},
        'uiobbeci': {'id': PRESENTERS['uiobbeci']['id'], 'name': PRESENTERS['uiobbeci']['name'],
                     'videoFile': PRESENTERS['uiobbeci']['videoFile'], 'voice': PRESENTERS['uiobbeci']['voice']},
        'duo': {key: PRESENTERS['duo'][key] for key in ('id', 'name', 'videoFile', 'speaker', 'mayaStatus')},
        'trio': {key: PRESENTERS['trio'][key] for key in ('id', 'name', 'imageFile', 'opener', 'rotation', 'seats', 'videos')},
        **{one['id']: {key: one[key] for key in ('id', 'name', 'role', 'reportsTo', 'videoFile', 'voice')} for one in ASSISTANTS},
        'castClips': CAST_CLIPS,
        'weeklyPresenterIds': list(WEEKLY_PRESENTER_IDS),
    }
