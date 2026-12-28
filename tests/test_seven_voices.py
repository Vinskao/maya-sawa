"""Seven people, seven voices (2026-12-28): each one is a different speaker, and the three fierce assistants keep their delivery."""
import re

from maya_sawa.services.azure_speech_rest import AzureSpeechRestProvider
from maya_sawa.services.market_presenters import PRESENTERS


def speaker(voice: str) -> str:
    """zh-CN-Xiaoyu:DragonHDFlashLatestNeural and zh-CN-XiaoyuMultilingualNeural are the same person."""
    return re.match(r"[a-z]{2}-[A-Z]{2}-([A-Z][a-z]+)", voice).group(1)


def test_all_seven_are_different_speakers():
    voices = {who: speaker(presenter["voice"]) for who, presenter in PRESENTERS.items() if "voice" in presenter}  # duo and trio are groups, not people
    assert len(voices) == 7
    assert len(set(voices.values())) == 7, voices


def spoken(who: str) -> str:
    sent = []

    class Response:
        headers = {"Content-Type": "audio/mpeg"}
        def __enter__(self): return self
        def __exit__(self, *_): return False
        def read(self): return b"mp3"

    provider = AzureSpeechRestProvider(environ={"MARKET_AUDIO_AZURE_ENABLED": "true", "MARKET_AUDIO_SPEECH_REGION": "eastus", "AZURE_SPEECH_KEY": "k"},
                                       opener=lambda request, timeout: sent.append(request.data.decode()) or Response())
    provider.synthesize("存貨又增加了。", PRESENTERS[who]["voice"])
    return sent[0]


def test_the_three_assistants_sound_fierce_and_young():
    assert '<prosody pitch="+2%" rate="+10%" volume="+20%">' in spoken("kagura")
    assert '<prosody pitch="-17%" rate="+12%" volume="+20%">' in spoken("shuan")
    assert '<mstts:express-as style="angry"><prosody pitch="+0%" rate="+0%">' in spoken("doire")


def test_maya_is_unchanged():
    assert '<mstts:express-as style="serious"><prosody pitch="-10%" rate="-8%">' in spoken("maya")
