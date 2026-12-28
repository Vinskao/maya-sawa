import pytest

from maya_sawa.services.azure_speech_rest import AzureSpeechRestProvider, VOICE


def test_provider_is_disabled_without_explicit_opt_in(monkeypatch):
    monkeypatch.delenv('MARKET_AUDIO_AZURE_ENABLED', raising=False)
    monkeypatch.setenv('AZURE_SPEECH_KEY', 'test-key')
    monkeypatch.setenv('MARKET_AUDIO_SPEECH_REGION', 'eastus')
    with pytest.raises(RuntimeError, match='disabled'):
        AzureSpeechRestProvider().synthesize('hello')


def test_rest_provider_posts_escaped_ssml_to_regional_endpoint(monkeypatch):
    monkeypatch.setenv('MARKET_AUDIO_AZURE_ENABLED', 'true')
    monkeypatch.setenv('AZURE_SPEECH_KEY', 'do-not-print-this')
    monkeypatch.setenv('MARKET_AUDIO_SPEECH_REGION', 'eastus')
    captured = {}

    def fake_urlopen(request, timeout):
        captured['url'] = request.full_url
        captured['headers'] = request.headers
        captured['body'] = request.data.decode()
        captured['timeout'] = timeout
        class Response:
            headers = {'Content-Type': 'audio/mpeg'}
            def read(self): return b'mp3-data'
            def __enter__(self): return self
            def __exit__(self, *args): return None
        return Response()

    monkeypatch.setattr('maya_sawa.services.azure_speech_rest.urllib.request.urlopen', fake_urlopen)
    audio, mime, voice = AzureSpeechRestProvider().synthesize('A & B <C>')
    assert audio == b'mp3-data' and mime == 'audio/mpeg'
    assert voice == 'zh-CN-Xiaoqi:DragonHDFlashLatestNeural'
    assert captured['url'] == 'https://eastus.tts.speech.microsoft.com/cognitiveservices/v1'
    assert captured['headers']['Ocp-apim-subscription-key'] == 'do-not-print-this'
    assert '<voice name="zh-CN-Xiaoqi:DragonHDFlashLatestNeural">A &amp; B &lt;C&gt;</voice>' in captured['body']
    assert captured['headers']['X-microsoft-outputformat'] == 'audio-24khz-48kbitrate-mono-mp3'


@pytest.mark.parametrize(('selected_voice', 'locale', 'script'), [
    ('zh-CN-Xiaoxiao2:DragonHDFlashLatestNeural', 'zh-CN', '你好'),
    ('ja-JP-NanamiNeural', 'ja-JP', 'おはようございます。'),
])
def test_provider_accepts_configured_voice_and_sets_ssml_locale(monkeypatch, selected_voice, locale, script):
    monkeypatch.setenv('MARKET_AUDIO_AZURE_ENABLED', 'true')
    monkeypatch.setenv('AZURE_SPEECH_KEY', 'fake-key')
    monkeypatch.setenv('MARKET_AUDIO_SPEECH_REGION', 'eastus')
    captured = []

    def fake_urlopen(request, timeout):
        captured.append(request.data.decode())
        class Response:
            headers = {'Content-Type': 'audio/mpeg'}
            def read(self): return b'mp3-data'
            def __enter__(self): return self
            def __exit__(self, *args): return None
        return Response()

    monkeypatch.setattr('maya_sawa.services.azure_speech_rest.urllib.request.urlopen', fake_urlopen)
    audio, mime, voice = AzureSpeechRestProvider(voice=selected_voice).synthesize(script)
    assert (audio, mime, voice) == (b'mp3-data', 'audio/mpeg', selected_voice)
    assert f'<voice name="{selected_voice}">{script}</voice>' in captured[0]
    assert f'xml:lang="{locale}"' in captured[0]
    assert VOICE == 'zh-CN-Xiaoqi:DragonHDFlashLatestNeural'


def test_provider_rejects_unsupported_region_and_missing_key(monkeypatch):
    monkeypatch.setenv('MARKET_AUDIO_AZURE_ENABLED', 'true')
    monkeypatch.setenv('AZURE_SPEECH_KEY', 'test-key')
    monkeypatch.setenv('MARKET_AUDIO_SPEECH_REGION', 'wrong-region')
    with pytest.raises(ValueError, match='region'):
        AzureSpeechRestProvider().synthesize('hello')
    monkeypatch.setenv('MARKET_AUDIO_SPEECH_REGION', 'eastus')
    monkeypatch.delenv('AZURE_SPEECH_KEY')
    with pytest.raises(RuntimeError, match='credential'):
        AzureSpeechRestProvider().synthesize('hello')


def test_long_text_is_split_under_request_limit_without_losing_any_content(monkeypatch):
    monkeypatch.setenv('MARKET_AUDIO_AZURE_ENABLED', 'true')
    monkeypatch.setenv('AZURE_SPEECH_KEY', 'fake')
    monkeypatch.setenv('MARKET_AUDIO_SPEECH_REGION', 'eastus')
    chunks = []
    def fake_urlopen(request, timeout):
        chunks.append(request.data.decode())
        class Response:
            headers = {'Content-Type': 'audio/mpeg'}
            def read(self): return f'part-{len(chunks)}|'.encode()
            def __enter__(self): return self
            def __exit__(self, *args): return None
        return Response()
    monkeypatch.setattr('maya_sawa.services.azure_speech_rest.urllib.request.urlopen', fake_urlopen)
    source = ('完整段落。' * 400) + '最後完整結尾。'
    provider = AzureSpeechRestProvider(chunk_limit=500, min_request_interval=0, sleep=lambda _: None,
                                       merge_parts=lambda parts: b''.join(parts))
    audio, _, _ = provider.synthesize(source)
    assert len(chunks) > 1
    assert all(len(body) < 3000 for body in chunks)
    inner_text = ''.join(body.split('<voice name="' + VOICE + '">')[1].split('</voice>')[0] for body in chunks)
    from html import unescape
    assert unescape(inner_text) == source
    assert audio == b''.join(f'part-{index}|'.encode() for index in range(1, len(chunks) + 1))


def test_zhang_words_are_read_zhang_not_chang():
    # 2026-12-08: the 12/04 episode read 營收成長 as "chéng cháng". 長 meaning grow/elder is pinned to zhang3;
    # 長 meaning long (長線, 長期) is left to the voice.
    from maya_sawa.services.azure_speech_rest import pin_pronunciation
    pinned = '<phoneme alphabet="sapi" ph="zhang 3">長</phoneme>'
    assert pin_pronunciation('營收成長沒有，高成長不是') == f'營收成{pinned}沒有，高成{pinned}不是'
    assert pin_pronunciation('董事長與執行長、年增長') == f'董事{pinned}與執行{pinned}、年增{pinned}'
    assert pin_pronunciation('人工智慧長線，長期持有') == '人工智慧長線，長期持有'
    assert pin_pronunciation('A &amp; B') == 'A &amp; B'


def test_maya_is_written_in_chinese_for_the_voice():
    # 2026-12-28: "Maya" at the end of a clause was heard as one syllable (馬).
    from maya_sawa.services.azure_speech_rest import pin_pronunciation
    assert pin_pronunciation('早安，我是基金經理人Maya。') == '早安，我是基金經理人瑪雅。'
    assert pin_pronunciation('交給 maya 看') == '交給 瑪雅 看'
    assert pin_pronunciation('Mayan 與 Uiobbeci') == 'Mayan 與 Uiobbeci'
    assert pin_pronunciation('Kagura，Shuan，Yui，Doire') == '卡古拉，舒安，優依，朵兒'


def test_pinned_pronunciation_goes_into_chinese_ssml_only(monkeypatch):
    monkeypatch.setenv('MARKET_AUDIO_AZURE_ENABLED', 'true')
    monkeypatch.setenv('AZURE_SPEECH_KEY', 'k')
    monkeypatch.setenv('MARKET_AUDIO_SPEECH_REGION', 'eastus')
    bodies = []

    def fake_urlopen(request, timeout):
        bodies.append(request.data.decode())
        class Response:
            headers = {'Content-Type': 'audio/mpeg'}
            def read(self): return b'mp3'
            def __enter__(self): return self
            def __exit__(self, *args): return None
        return Response()
    monkeypatch.setattr('maya_sawa.services.azure_speech_rest.urllib.request.urlopen', fake_urlopen)
    AzureSpeechRestProvider().synthesize('營收成長')
    AzureSpeechRestProvider().synthesize('成長', voice='ja-JP-NanamiNeural')
    assert 'ph="zhang 3"' in bodies[0] and 'phoneme' not in bodies[1]


@pytest.mark.parametrize('style', [None, 'cheerful', 'angry'])
def test_maya_always_sounds_cold_and_low(monkeypatch, style):
    """2026-12-27: chosen by the user from recorded samples (F). A good or bad day on the market does not change it."""
    from maya_sawa.services.market_presenters import PRESENTERS
    monkeypatch.setenv('MARKET_AUDIO_AZURE_ENABLED', 'true')
    monkeypatch.setenv('AZURE_SPEECH_KEY', 'fake-key')
    monkeypatch.setenv('MARKET_AUDIO_SPEECH_REGION', 'eastus')
    captured = []

    def fake_urlopen(request, timeout):
        captured.append(request.data.decode())
        class Response:
            headers = {'Content-Type': 'audio/mpeg'}
            def read(self): return b'mp3-data'
            def __enter__(self): return self
            def __exit__(self, *args): return None
        return Response()

    monkeypatch.setattr('maya_sawa.services.azure_speech_rest.urllib.request.urlopen', fake_urlopen)
    voice = PRESENTERS['maya']['voice']
    assert AzureSpeechRestProvider().synthesize('A & B', voice=voice, style=style)[2] == voice == 'zh-CN-XiaomoNeural'
    assert ('<voice name="zh-CN-XiaomoNeural"><mstts:express-as style="serious"><prosody pitch="-10%" rate="-8%">A &amp; B</prosody>'
            '</mstts:express-as></voice>') in captured[0]
