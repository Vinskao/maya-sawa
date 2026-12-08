"""Shared presenter schedule loaded from the checked-in JSON configuration."""
from datetime import date
import hashlib
import json
import re
from pathlib import Path


_SETTINGS_PATH = Path(__file__).resolve().parents[2] / 'config' / 'market-presenters.json'
with _SETTINGS_PATH.open(encoding='utf-8') as settings_file:
    _SETTINGS = json.load(settings_file)

PRESENTERS = {
    key: {**value, 'video_file': value['videoFile']}
    for key, value in _SETTINGS.items()
    if key in {'maya', 'chin', 'uiobbeci', 'duo'}
}
WEEKLY_PRESENTER_IDS = tuple(_SETTINGS['weeklyPresenterIds'])


def _japanese_speaker(presenter):
    """Only Maya has a Japanese version: Chin's days and Duo days (her part, 2026-12-08) add one read by Maya. Uiobbeci days are Chinese only."""
    key = presenter.get('japaneseSpeaker')
    return PRESENTERS[key] if key else None


def presenter_for_day(day: date):
    presenter = PRESENTERS[WEEKLY_PRESENTER_IDS[day.weekday()]]
    speaker = PRESENTERS[presenter['speaker']] if presenter.get('speaker') else presenter
    japanese = _japanese_speaker(presenter) or _japanese_speaker(speaker)
    return {**presenter, 'voice': speaker['voice'], 'japaneseVoice': japanese['japaneseVoice'] if japanese else None}


def presenter_greeting(presenter, language='zh'):
    """Opening line read before the script. Duo days are read by the speaker until Maya's part exists."""
    speaker = PRESENTERS[presenter['speaker']] if presenter.get('speaker') else presenter
    if language == 'ja':
        speaker = _japanese_speaker(presenter) or _japanese_speaker(speaker) or speaker
        return f"おはようございます。キャスターの{speaker['name']}です。"
    return f"早安，我是主播{speaker['name']}。"


_SENTENCE = re.compile(r'[^。！？!?\n]+[。！？!?]*\n*|\n+')


def add_fillers(text, presenter, language='zh'):
    """Sprinkle the reader's own interjections into the spoken script (personality column of the PeopleSystem sheet).

    Deterministic per sentence so a retried job sounds the same; only words are added, facts are never changed.
    """
    speaker = PRESENTERS[presenter['speaker']] if presenter.get('speaker') else presenter
    if language == 'ja':
        speaker = _japanese_speaker(presenter) or _japanese_speaker(speaker) or speaker
    fillers = speaker.get('fillers')
    if not fillers or not text:
        return text
    every, lead, tail = fillers.get('every', 3), fillers.get('lead', []), fillers.get('tail', [])
    out = []
    for index, sentence in enumerate(_SENTENCE.findall(text)):
        pick = int(hashlib.sha256(sentence.encode('utf-8')).hexdigest(), 16)
        if index % every == 1 and lead and sentence.strip():
            sentence = lead[pick % len(lead)] + sentence.lstrip()
        elif index % every == 2 and tail and sentence.endswith('。'):
            sentence = sentence[:-1] + tail[pick % len(tail)] + '。'
        out.append(sentence)
    return ''.join(out)


def presenter_for_voice(voice: str | None):
    return next((presenter for presenter in PRESENTERS.values() if voice and presenter.get('voice') == voice), PRESENTERS['chin'])


def public_presenter_settings():
    return {
        'chin': {key: PRESENTERS['chin'][key] for key in ('id', 'name', 'nameEn', 'videoFile', 'imageFile', 'voice')},
        'maya': {'id': PRESENTERS['maya']['id'], 'name': PRESENTERS['maya']['name'],
                 'videoFile': PRESENTERS['maya']['videoFile'], 'voice': PRESENTERS['chin']['voice']},
        'uiobbeci': {'id': PRESENTERS['uiobbeci']['id'], 'name': PRESENTERS['uiobbeci']['name'],
                     'videoFile': PRESENTERS['uiobbeci']['videoFile'], 'voice': PRESENTERS['uiobbeci']['voice']},
        'duo': {key: PRESENTERS['duo'][key] for key in ('id', 'name', 'videoFile', 'speaker', 'mayaStatus')},
        'weeklyPresenterIds': list(WEEKLY_PRESENTER_IDS),
    }
