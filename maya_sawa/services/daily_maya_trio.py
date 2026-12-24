"""Trio episodes (Wednesday, 2026-12-08): Maya opens in Japanese, then the two seated presenters read the Chinese
script in turns. The audio is synthesized segment by segment and joined; the segment start times travel in the
recording's voice field ("trio:maya@0,chin@7.4,...") so the Learn page can switch to the speaking presenter's video."""
import re

MP3_BITS_PER_SECOND = 48_000  # azure_speech_rest.OUTPUT_FORMAT is audio-24khz-48kbitrate-mono-mp3 (constant bitrate)
MIN_SEGMENT_CHARS = 300  # about a minute per turn


def trio_opening(presenters, trio):
    from .market_presenters import japanese_spoken_name
    # Japanese voices read Chinese names with kanji readings (陳子晴 -> ちんししせい); say them in katakana instead.
    left, right = (japanese_spoken_name(presenters[trio['seats'][side]]) for side in ('left', 'right'))
    return (f"おはようございます。キャスターの{presenters[trio['opener']]['name']}です。"
            f"向かって左は{left}さん、右は{right}さんです。"
            "ここからは中国語で、お二人が交代で解説します。")


def split_turns(script, rotation, min_chars=MIN_SEGMENT_CHARS):
    """Paragraphs (or sentences, for a one-paragraph script) grouped into turns of at least min_chars, alternating speakers."""
    pieces = [part.strip() for part in re.split(r'\n\s*\n|\n', script) if part.strip()]
    if len(pieces) < 2:
        pieces = [part for part in re.findall(r'[^。！？]+[。！？]?', script) if part.strip()]
    turns = []
    for piece in pieces:
        if turns and len(turns[-1]) < min_chars:
            turns[-1] += piece
        else:
            turns.append(piece)
    if len(turns) > 1 and len(turns[-1]) < min_chars // 2:
        last = turns.pop()
        turns[-1] += last
    return [(rotation[index % len(rotation)], text) for index, text in enumerate(turns)]


def mp3_seconds(audio):
    return len(audio) * 8 / MP3_BITS_PER_SECOND


def timeline_voice(segments, prefix='trio'):
    """segments: [(speaker_id, audio_bytes)] in play order -> 'trio:maya@0,chin@7.4,...' (`cast:` when two researchers speak)"""
    start, marks = 0.0, []
    for speaker, audio in segments:
        marks.append(f'{speaker}@{start:.1f}')
        start += mp3_seconds(audio)
    return prefix + ':' + ','.join(marks)


def build_opening_prompt(names, personality, style, default):
    maya, left, right = names
    return (f"你是日本女研究員 {maya}，正在錄每日市場節目的開場。\n"
            f"Maya 的個性（取自人物設定表）：{personality}\n說話風格：{style}\n"
            f"請用日文寫一段 2 到 4 句的開場白：打招呼並自我介紹，介紹向かって左的{left}和右的{right}"
            "（名字照原樣寫），最後說接下來由兩位用中文輪流解說。\n"
            "每天的說法要自然變化，符合這個個性；不要提到任何市場數字或內容；不輕浮、不曖昧。\n"
            f"參考範例（不要照抄）：{default}\n只輸出開場白本身。")


def write_opening(default, names, personality, style, generate, max_chars=200):
    """AI-written Japanese opening in Maya's voice; any failure or a draft missing a name falls back to default."""
    try:
        text = (generate(build_opening_prompt(names, personality, style, default)) or '').strip()
    except Exception:
        return default
    text = ' '.join(text.split())
    if (not text or len(text) > max_chars or not all(name in text for name in names)
            or not re.search(r'[぀-ヿ]', text)):
        return default
    return text
