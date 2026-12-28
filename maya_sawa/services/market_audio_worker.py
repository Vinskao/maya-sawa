"""One-job worker; automatic invocation is deliberately controlled by deployment config."""
import hashlib
import logging
import os
from datetime import date

from ..databases.market_audio_db import AudioBudgetExceeded
from .daily_maya_speech import InvalidSpokenTranscript, prepare_spoken_transcript
from .daily_maya_cast import cast_ids, cast_turns, owners_apply, presenter_id, with_introductions
from .daily_maya_trio import split_turns, timeline_voice, trio_opening
from .market_presenters import PRESENTERS, called, presenter_for_day, presenter_greeting

logger = logging.getLogger(__name__)
ESTIMATED_USD_PER_MILLION_CHARACTERS = 15.0


def audio_autogen_is_configured(environ=None):
    values = environ if environ is not None else os.environ
    if (values.get('MARKET_AUDIO_AUTOGEN_ENABLED', '').strip().lower() != 'true'
            or values.get('MARKET_AUDIO_AZURE_ENABLED', '').strip().lower() != 'true'
            or not values.get('AZURE_SPEECH_KEY', '').strip()
            or values.get('MARKET_AUDIO_SPEECH_REGION', '').strip().lower()
            not in {'eastus', 'westeurope', 'southeastasia', 'chinanorth3'}):
        return False
    try:
        return int(values.get('MARKET_AUDIO_MONTHLY_CHARACTER_LIMIT', '0')) > 0
    except (TypeError, ValueError):
        return False


class MarketAudioWorker:
    def __init__(self, database, provider, max_attempts=3, enabled=False, monthly_char_limit=None,
                 daily_only=False, eligible_daily_codes=None, daily_brief_day=None, tone_provider=None,
                 japanese_translator=None, presenter_tone=None, opening_writer=None, daily_speakers=None):
        self.database = database
        self.provider = provider
        self.max_attempts = max_attempts
        self.enabled = enabled
        self.daily_only = daily_only
        self.eligible_daily_codes = eligible_daily_codes
        self.daily_brief_day = daily_brief_day
        self.japanese_translator = japanese_translator
        self.daily_speakers = daily_speakers
        self.opening_writer = opening_writer  # (trio, default opening) -> Maya's AI-written Japanese opening
        self.presenter_tone = presenter_tone  # (spoken_text, presenter) -> text with the presenter's interjections
        self.tone_provider = tone_provider  # () -> (tone, last session change); None keeps every episode in the normal voice
        configured_limit = monthly_char_limit if monthly_char_limit is not None else os.getenv('MARKET_AUDIO_MONTHLY_CHARACTER_LIMIT', '0')
        self.monthly_char_limit = int(configured_limit)
        if enabled and self.monthly_char_limit < 1:
            raise ValueError('An explicit positive monthly character limit is required to enable speech')

    def process_one(self):
        if not self.enabled:
            return None
        eligible_codes = self.eligible_daily_codes() if self.daily_only and self.eligible_daily_codes else None
        if self.daily_only and eligible_codes is None:
            return None
        job = self.database.claim(self.max_attempts, product_type='daily' if self.daily_only else None,
                                  codes=eligible_codes if self.daily_only else None)
        if job is None:
            return None
        try:
            source_text = job['sourceText']
            digest = hashlib.sha256(source_text.encode('utf-8')).hexdigest()
            if digest != job['sourceSha256']:
                raise ValueError('Source integrity check failed')
            spoken_text = (prepare_spoken_transcript(source_text)
                           if job['productType'] == 'daily' else source_text)
            brief_day = None
            if job['productType'] == 'daily' and self.daily_brief_day:
                brief_day = self.daily_brief_day(job['code'])
            elif job['productType'] == 'daily':
                try:
                    brief_day = date.fromisoformat(job['code'])
                except ValueError:
                    brief_day = None
            by_content = bool(brief_day and owners_apply(brief_day))
            presenter = presenter_for_day(brief_day) if brief_day and not by_content else None
            identifier = (job['productType'], job['code'], job['revision'])
            japanese = None
            # Only Maya reads a Japanese version (Chin and Duo days); Uiobbeci days stay Chinese only.
            if job['productType'] == 'daily' and self.japanese_translator and presenter and presenter.get('japaneseVoice'):
                if self.database.voice('daily-ja', job['code'], job['revision']):
                    # The pair was committed before the worker recorded the final job status.
                    self.database.finish_job(*identifier, 'ready')
                    return 'ready'
                title, transcript = self.japanese_translator(job['code'], spoken_text)
                japanese = (f'{title}\n\n{transcript}', presenter_greeting(presenter, 'ja') + transcript)
            trio_turns = None
            recorded_as = presenter['id'] if presenter else None
            if by_content:
                # 2026-12-24: every paragraph is spoken by the researcher whose field it is, so an episode has one to three voices.
                # Split the approved text first: cleaning it for speech joins the paragraphs.
                turns = [(who, prepare_spoken_transcript(text)) for who, text in cast_turns(
                    source_text, self.daily_speakers(job['code']) if self.daily_speakers else None)]
                recorded_as = presenter_id(cast_ids(turns))
                if self.presenter_tone:
                    turns = [(who, self.presenter_tone(text, PRESENTERS[who])) for who, text in turns]
                trio_turns = with_introductions(turns)
                spoken_text = '\n\n'.join(text for _, text in trio_turns)
            elif presenter and presenter['id'] == 'trio' and job['productType'] == 'daily':
                # Maya opens in Japanese, then the seated presenters alternate; each turn gets its own tone pass.
                opening = trio_opening(PRESENTERS, presenter)
                if self.opening_writer:
                    opening = self.opening_writer(presenter, opening)
                trio_turns = [(presenter['opener'], opening)]
                introduced = set()
                for speaker, text in split_turns(spoken_text, presenter['rotation']):
                    if self.presenter_tone:
                        text = self.presenter_tone(text, PRESENTERS[speaker])
                    if speaker not in introduced:
                        # Each Chinese presenter says who they are on their first turn (after the tone pass).
                        hello = '早安，' if not introduced else ''
                        text = f"{hello}我是{called(PRESENTERS[speaker])}。" + text.lstrip()
                        introduced.add(speaker)
                    trio_turns.append((speaker, text))
                spoken_text = '\n\n'.join(text for _, text in trio_turns)
            elif presenter:
                # Added after the transcript check so the AI script never has to introduce the presenter.
                # Second AI pass (after approval, after the Japanese translation of the clean script): the day's
                # presenter's interjections. Falls back to the approved text on any failure.
                if job['productType'] == 'daily' and self.presenter_tone:
                    spoken_text = self.presenter_tone(spoken_text, presenter)
                spoken_text = presenter_greeting(presenter) + spoken_text
            character_counter = getattr(self.provider, 'billable_characters', None)
            if not callable(character_counter):
                raise ValueError('Speech provider must supply a billable character counter')
            try:
                billable_characters = character_counter(spoken_text)
                if japanese:
                    billable_characters += character_counter(japanese[1])
                self.database.reserve_monthly_characters(billable_characters, self.monthly_char_limit)
            except AudioBudgetExceeded:
                self.database.finish_job(job['productType'], job['code'], job['revision'], 'blocked', 'AudioBudgetExceeded')
                logger.warning('Market audio job blocked product=%s code=%s revision=%s attempts=%d monthly_cap_chars=%d',
                               job['productType'], job['code'], job['revision'], job['attempts'], self.monthly_char_limit)
                return 'budget_blocked'
            monthly_reserved = self.database.monthly_reserved_characters()
            logger.info(
                'Market audio estimated_list_usd product=%s code=%s revision=%s attempt=%d billable_chars=%d '
                'attempt_estimate_usd=%.6f month_reserved_chars=%d month_estimate_usd=%.6f cap_chars=%d rate_usd_per_million=%.2f',
                job['productType'], job['code'], job['revision'], job['attempts'], billable_characters,
                billable_characters * ESTIMATED_USD_PER_MILLION_CHARACTERS / 1_000_000,
                monthly_reserved,
                monthly_reserved * ESTIMATED_USD_PER_MILLION_CHARACTERS / 1_000_000,
                self.monthly_char_limit, ESTIMATED_USD_PER_MILLION_CHARACTERS)
            options = {'voice': presenter['voice']} if presenter else {}
            if job['productType'] == 'daily' and self.tone_provider:
                try:
                    tone, change = self.tone_provider()
                except Exception:
                    tone, change = 'normal', None
                if tone in ('angry', 'cheerful'):
                    options['style'] = tone
                logger.warning('Market audio tone code=%s tone=%s taiex_last_session_change=%s', job['code'], tone, change)
            try:
                if trio_turns:
                    parts = []
                    for speaker, text in trio_turns:
                        opener = bool(presenter) and speaker == presenter['opener']
                        turn_options = ({'voice': PRESENTERS[speaker]['japaneseVoice']} if opener
                                        else {**options, 'voice': PRESENTERS[speaker]['voice']})
                        part, content_type, _ = self.provider.synthesize(text, **turn_options)
                        if not part or content_type != 'audio/mpeg':
                            raise ValueError('Provider returned incomplete trio audio')
                        parts.append((speaker, part))
                    audio = self.provider.merge_parts([part for _, part in parts])
                    voice = (PRESENTERS[recorded_as]['voice'] if recorded_as in PRESENTERS and recorded_as != 'trio'
                             else timeline_voice(parts, recorded_as))
                else:
                    audio, content_type, voice = self.provider.synthesize(spoken_text, **options)
            except TypeError as exc:
                if presenter:
                    raise RuntimeError('Speech provider does not support presenter voice selection') from exc
                raise
            if not audio or not content_type or not voice:
                raise ValueError('Provider returned incomplete audio')
            if presenter and presenter['id'] == 'duo':
                voice = 'duo:uiobbeci:maya-pending'
            chinese_recording = (*identifier, source_text, audio, content_type, voice, spoken_text,
                                 recorded_as)
            if japanese:
                ja_audio, ja_type, ja_voice = self.provider.synthesize(japanese[1], voice=presenter['japaneseVoice'])
                if not ja_audio or ja_type != 'audio/mpeg' or not ja_voice:
                    raise ValueError('Provider returned incomplete Japanese audio')
                self.database.save_many([
                    chinese_recording,
                    ('daily-ja', job['code'], job['revision'], japanese[0], ja_audio, ja_type, ja_voice, japanese[1], 'maya'),
                ])
            else:
                self.database.save(*chinese_recording)
            self.database.finish_job(*identifier, 'ready')
            logger.info('Market audio job ready product=%s code=%s revision=%s attempts=%d',
                        job['productType'], job['code'], job['revision'], job['attempts'])
            return 'ready'
        except InvalidSpokenTranscript as exc:
            self.database.finish_job(job['productType'], job['code'], job['revision'], 'failed', type(exc).__name__[:80])
            logger.error('Market audio job failed product=%s code=%s revision=%s attempts=%d error_type=%s',
                         job['productType'], job['code'], job['revision'], job['attempts'], type(exc).__name__)
            return 'failed'
        except Exception as exc:
            status = 'retry' if job['attempts'] < self.max_attempts else 'failed'
            # Persist only the exception class, never provider messages that may contain credentials.
            self.database.finish_job(job['productType'], job['code'], job['revision'], status,
                                     type(exc).__name__[:80])
            logger.warning('Market audio job %s product=%s code=%s revision=%s attempts=%d/%d error_type=%s',
                           status, job['productType'], job['code'], job['revision'], job['attempts'],
                           self.max_attempts, type(exc).__name__)
            return status
