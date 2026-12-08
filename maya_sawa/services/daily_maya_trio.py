"""Trio episodes (Wednesday, 2026-12-08): Maya opens in Japanese, then the two seated presenters read the Chinese
script in turns. The audio is synthesized segment by segment and joined; the segment start times travel in the
recording's voice field ("trio:maya@0,chin@7.4,...") so the Learn page can switch to the speaking presenter's video."""
import re

MP3_BITS_PER_SECOND = 48_000  # azure_speech_rest.OUTPUT_FORMAT is audio-24khz-48kbitrate-mono-mp3 (constant bitrate)
MIN_SEGMENT_CHARS = 300  # about a minute per turn


def trio_opening(presenters, trio):
    left, right = (presenters[trio['seats'][side]]['name'] for side in ('left', 'right'))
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


def timeline_voice(segments):
    """segments: [(speaker_id, audio_bytes)] in play order -> 'trio:maya@0,chin@7.4,...'"""
    start, marks = 0.0, []
    for speaker, audio in segments:
        marks.append(f'{speaker}@{start:.1f}')
        start += mp3_seconds(audio)
    return 'trio:' + ','.join(marks)
