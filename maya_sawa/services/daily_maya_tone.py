"""Second AI pass after approval: add the day's presenter's own interjections to the approved script.

The personality comes from the PeopleSystem sheet (memberMain.personality, synced into the `people` table);
the speech style prompt lives in config/market-presenters.json. The AI may only insert words: anything that
changes, drops or reorders the approved text falls back to the original script, so facts never move.
"""
import logging

from .daily_maya_speech import InvalidSpokenTranscript, validate_spoken_transcript

logger = logging.getLogger(__name__)
MAX_GROWTH = 0.25  # interjections, not new paragraphs


def only_insertions(original, rewritten):
    """True when `original` is a subsequence of `rewritten` (every original character kept, in order)."""
    # Whitespace carries no speech (paragraph joins), so the AI may drop or add it.
    remaining = iter(''.join(rewritten.split()))
    return all(char in remaining for char in ''.join(original.split()))


def build_prompt(script, name, personality, style):
    sentences = max(1, script.count('。'))
    target = max(3, sentences // 4)
    return (
        f'你是播音稿潤飾員。今天的研究員是{name}。\n'
        f'{name}的性格（取自人物設定表）：{personality}\n'
        f'說話風格：{style}\n'
        f'請依這個性格與說話風格，在下面這份已核准的繁體中文研究員逐字稿中穿插語助詞，讓它聽起來像{name}本人在生活中自然說話。'
        f'用詞每天自然變化，不要每句都加：這份稿子約有{sentences}句，請加大約{target}處，平均分散在全篇（開頭、總經、個股、結語都要有）。'
        '句首語助詞後面一定要接中文逗號（例如「嗯，」「其實啊，」），句尾語助詞放在句號前（例如「喔。」「呢。」）。'
        '硬性規則：只能插入字詞，原稿每一個字都要原樣保留且順序不變，不可刪改、替換或重排任何字，不可新增事實、數字或判斷；'
        '只能用中文逗號與句號，不可用～、…、！、？、引號或其他符號；不要加開場白或自我介紹；不要輕浮、曖昧或性暗示。'
        '只輸出改好的逐字稿全文，不要任何說明。\n\n'
        f'{script}'
    )


def add_presenter_tone(script, name, personality, style, generate):
    if not style or not script:
        return script
    try:
        toned = (generate(build_prompt(script, name, personality or '', style)) or '').strip()
        validate_spoken_transcript(toned)
    except InvalidSpokenTranscript:
        logger.warning('Presenter tone pass returned unreadable text; using the approved script')
        return script
    except Exception:
        logger.warning('Presenter tone pass unavailable; using the approved script', exc_info=True)
        return script
    if not only_insertions(script, toned) or len(toned) > len(script) * (1 + MAX_GROWTH):
        logger.warning('Presenter tone pass changed the approved text; using the approved script')
        return script
    logger.info('Presenter tone added for %s: %d -> %d chars', name, len(script), len(toned))
    return toned
