"""Azure Speech REST adapter. It is opt-in and reads credentials only from process env."""
from html import escape
import re
import os
from pathlib import Path
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from .market_audio_text import split_speech_text
from .market_presenters import PRESENTERS


VOICE = PRESENTERS['chin']['voice']
STYLES = {'angry', 'cheerful'}  # Azure speaking styles used for the narration tone (services/voice_tone.py)
STYLE_DEGREE = '1.5'
# How a researcher always sounds, whatever the market did (config/market-presenters.json, `delivery`): Maya is cold and low.
DELIVERY = {presenter['voice']: presenter['delivery'] for presenter in PRESENTERS.values() if presenter.get('delivery')}
SUPPORTED_REGIONS = {'eastus', 'westeurope', 'southeastasia', 'chinanorth3'}
OUTPUT_FORMAT = 'audio-24khz-48kbitrate-mono-mp3'


def merge_mp3_parts(parts, ffmpeg=None):
    if not parts or any(not part for part in parts):
        raise ValueError('Nonempty MP3 parts are required')
    if len(parts) == 1:
        return parts[0]
    executable = ffmpeg or os.getenv('FFMPEG_PATH', 'ffmpeg')
    try:
        with tempfile.TemporaryDirectory(prefix='market-audio-') as directory:
            root = Path(directory)
            files = []
            for index, part in enumerate(parts):
                path = root / f'part-{index:04d}.mp3'
                path.write_bytes(part)
                files.append(path.resolve().as_posix().replace("'", "\\'"))
            listing = root / 'concat.txt'
            listing.write_text(''.join(f"file '{path}'\n" for path in files), encoding='utf-8')
            output = root / 'merged.mp3'
            subprocess.run([executable, '-hide_banner', '-loglevel', 'error', '-y', '-f', 'concat',
                            '-safe', '0', '-i', str(listing), '-map', '0:a:0', '-c:a', 'copy',
                            '-map_metadata', '-1', str(output)], check=True, capture_output=True, timeout=120)
            merged = output.read_bytes()
    except (OSError, subprocess.SubprocessError):
        raise RuntimeError('MP3 segments could not be merged into playable audio') from None
    if not merged:
        raise RuntimeError('MP3 merge returned empty audio')
    return merged


# 長 is zhang3 (grow, elder, head of) in these words but the Chinese voices often read it chang2 (long): the 12/04 episode
# read 營收成長 as "chéng cháng". Only these words are pinned; 長線、長期、長度 stay with the voice.
ZHANG_WORDS = ("成長", "增長", "生長", "助長", "消長", "年長", "長大", "長輩", "長官", "董事長", "執行長", "財務長", "營運長",
               "技術長", "部長", "院長", "市長", "局長", "處長", "社長", "校長", "家長", "首長", "組長", "總長", "會長", "署長")
_ZHANG = re.compile("|".join(sorted(ZHANG_WORDS, key=len, reverse=True)))
_PINNED_ZHANG = '<phoneme alphabet="sapi" ph="zhang 3">長</phoneme>'
# The Chinese voices swallow part of an English name: the 12/25 to 12/28 openings were heard as 「我是…研究員馬」, and Shuan as 說.
# Written in Chinese every syllable is spoken. Only the speech request changes; the transcript keeps the names.
SPOKEN_NAMES = {"maya": "瑪雅", "kagura": "卡古拉", "shuan": "舒安", "yui": "優依", "doire": "朵兒"}
_NAMES = re.compile(rf'(?<![A-Za-z])(?:{"|".join(SPOKEN_NAMES)})(?![A-Za-z])', re.I)


def pin_pronunciation(escaped: str) -> str:
    """Already XML-escaped Chinese text as the voice should say it: 長 as zhang3 in the zhang words, English names in Chinese."""
    return _ZHANG.sub(lambda m: m.group(0).replace("長", _PINNED_ZHANG), _NAMES.sub(lambda m: SPOKEN_NAMES[m.group(0).lower()], escaped))


class AzureSpeechRestProvider:
    def __init__(self, environ=None, opener=None, timeout=30, chunk_limit=2000,
                 min_request_interval=3.1, sleep=time.sleep, monotonic=time.monotonic,
                 merge_parts=merge_mp3_parts, voice=None):
        self.environ = environ if environ is not None else os.environ
        self.opener = opener or urllib.request.urlopen
        self.timeout = timeout
        self.chunk_limit = chunk_limit
        self.min_request_interval = min_request_interval
        self.sleep = sleep
        self.monotonic = monotonic
        self.merge_parts = merge_parts
        self.voice = voice or VOICE
        self.last_request_at = None

    @property
    def enabled(self):
        return self.environ.get('MARKET_AUDIO_AZURE_ENABLED', '').strip().lower() == 'true'

    @staticmethod
    def billable_characters(text):
        # SSML contains only the required speak/voice wrappers; metered text is XML escaped.
        return len(escape(text, quote=False))

    def synthesize(self, text, voice=None, style=None):
        if not self.enabled:
            raise RuntimeError('Azure Speech provider is disabled')
        if not isinstance(text, str) or not text.strip():
            raise ValueError('Speech text is required')
        region = self.environ.get('MARKET_AUDIO_SPEECH_REGION', '').strip().lower()
        if region not in SUPPORTED_REGIONS:
            raise ValueError('Unsupported Azure Speech region')
        key = self.environ.get('AZURE_SPEECH_KEY', '').strip()
        if not key:
            raise RuntimeError('Azure Speech credential is not configured')
        if self.chunk_limit < 1:
            raise ValueError('Speech chunk limit must be positive')
        voice = voice or self.voice
        if style is not None and style not in STYLES:
            raise ValueError('Speech style is invalid')
        if not isinstance(voice, str) or not voice.strip() or len(voice) > 128:
            raise ValueError('Speech voice is invalid')
        chunks = split_speech_text(text, self.chunk_limit)
        locale = 'ja-JP' if voice.startswith('ja-JP-') else 'zh-CN'
        speak = (lambda chunk: escape(chunk, quote=False)) if locale == 'ja-JP' else (lambda chunk: pin_pronunciation(escape(chunk, quote=False)))
        own = DELIVERY.get(voice)
        audio_parts = []
        for chunk in chunks:
            if self.last_request_at is not None and self.min_request_interval > 0:
                wait = self.min_request_interval - (self.monotonic() - self.last_request_at)
                if wait > 0:
                    self.sleep(wait)
            if own:
                volume = f' volume="{own["volume"]}"' if own.get('volume') else ''
                said = f'<prosody pitch="{own["pitch"]}" rate="{own["rate"]}"{volume}>{speak(chunk)}</prosody>'
                if own.get('style'):  # not every voice has styles
                    said = f'<mstts:express-as style="{own["style"]}">{said}</mstts:express-as>'
                ssml = (
                    f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang="{locale}">'
                    f'<voice name="{escape(voice, quote=True)}">{said}</voice></speak>'
                )
            elif style:  # the style tag needs the mstts namespace; the plain SSML below stays exactly as it was
                ssml = (
                    f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" xmlns:mstts="https://www.w3.org/2001/mstts" xml:lang="{locale}">'
                    f'<voice name="{escape(voice, quote=True)}"><mstts:express-as style="{style}" styledegree="{STYLE_DEGREE}">'
                    f'{speak(chunk)}</mstts:express-as></voice></speak>'
                )
            else:
                ssml = (
                    f'<speak version="1.0" xml:lang="{locale}">'
                    f'<voice name="{escape(voice, quote=True)}">{speak(chunk)}</voice>'
                    '</speak>'
                )
            request = urllib.request.Request(
                f'https://{region}.tts.speech.microsoft.com/cognitiveservices/v1',
                data=ssml.encode('utf-8'),
                headers={
                    'Ocp-Apim-Subscription-Key': key,
                    'Content-Type': 'application/ssml+xml',
                    'X-Microsoft-OutputFormat': OUTPUT_FORMAT,
                    'User-Agent': 'TY-Multiverse-MarketAudio',
                }, method='POST',
            )
            self.last_request_at = self.monotonic()
            try:
                with self.opener(request, timeout=self.timeout) as response:
                    audio = response.read()
                    content_type = response.headers.get('Content-Type', 'audio/mpeg').split(';', 1)[0]
            except (urllib.error.URLError, TimeoutError, OSError):
                # Keep URL/key/provider response details out of app logs and persisted job errors.
                raise RuntimeError('Azure Speech request failed') from None
            if not audio:
                raise RuntimeError('Azure Speech returned empty audio')
            if content_type not in {'audio/mpeg', 'audio/mp3'}:
                raise RuntimeError('Azure Speech returned an unexpected audio format')
            audio_parts.append(audio)
        return self.merge_parts(audio_parts), 'audio/mpeg', voice
