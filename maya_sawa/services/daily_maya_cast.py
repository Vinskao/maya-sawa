"""Who says what in the daily reading (2026-12-24): each paragraph is spoken by the researcher whose field it is.

Maya: top-down (market, leverage, positions). Chin: macro. Uiobbeci: industries and companies. From ASSISTANTS_SPEAK_FROM the
four assistants speak too: they explain what they looked up, and afterwards their researcher draws it together. How many of the
seven appear depends on that day's content; nobody appears without something to say.
The writer names the owners (`speakers`, one id per paragraph). Without them the words of each paragraph decide between the three.
"""
from datetime import date
import re

from .market_presenters import ASSISTANTS_SPEAK_FROM, CAST_CLIPS, CONTENT_OWNERS_FROM, PRESENTERS, SPEAKERS

RESEARCHERS = ('maya', 'chin', 'uiobbeci')
MIN_CHUNK_CHARS = 150

# Counted per paragraph; the field with the most hits owns it.
_WORDS = {
    'maya': '(?<!贏過)(?<!跑贏)(?<!比)(?<!輸給)(?<!和)大盤|加權指數|費城半導體指數|標普|那斯達克|期貨|融資維持率|融資戶|融資緩衝|追繳|斷頭|去槓桿|槓桿|部位|加碼|減碼|停損|'
            '曝險|風險控制|恐慌|市場情緒|逆價差|選擇權|持股比重',
    'chin': '殖利率|實質利率|名目利率|折現率|通膨|物價|就業|失業|非農|聯準會|央行|升息|降息|流動性|信用利差|利差|高收益債|'
            '金融壓力指數|美元|匯率|公債|景氣|出口|國內生產毛額|總經|消費支出|關稅',
    'uiobbeci': '營收|毛利|存貨|庫存|訂單|法說|財報|每股獲利|每股盈餘|資本支出|雲端業者|供應鏈|晶片|光通訊|雷射|載板|機櫃|'
                '散熱|液冷|伺服器|產能|稼動率|出貨|量產|同業|客戶|製程|封裝|記憶體|投信|外資',
}
_PATTERNS = {who: re.compile(words) for who, words in _WORDS.items()}


def owners_apply(day: date) -> bool:
    """Episodes before this day keep the weekday presenters they were recorded with."""
    return day >= CONTENT_OWNERS_FROM


def paragraphs(script: str) -> list[str]:
    parts = [part.strip() for part in re.split(r'\n+', script) if part.strip()]
    if len(parts) > 1:
        return parts
    chunks: list[str] = []  # an old-style script in one block: whole sentences, about half a minute each
    for sentence in re.findall(r'[^。！？]+[。！？]?', script):
        if chunks and len(chunks[-1]) < MIN_CHUNK_CHARS:
            chunks[-1] += sentence
        elif sentence.strip():
            chunks.append(sentence)
    return chunks


def check_speakers(script: str, speakers: list[str]) -> str | None:
    """Reason the writer's list cannot be used, or None."""
    count = len(paragraphs(script))
    if len(speakers) != count:
        return f'speakers 要和 content 的段落一一對應：content 有 {count} 段，speakers 有 {len(speakers)} 個'
    unknown = sorted(set(speakers) - set(SPEAKERS))
    if unknown:
        return f'speakers 只能是 {"、".join(SPEAKERS)}，不能有 {"、".join(unknown)}'
    return None


def team_problem(day: date, speakers: list[str] | None) -> str | None:
    """Why this order of speakers does not follow the division of work, or None: assistants explain, their researcher sums up after."""
    if day < ASSISTANTS_SPEAK_FROM or (speakers and set(speakers) - set(SPEAKERS)):
        return None
    helpers = [who for who in speakers or [] if PRESENTERS[who].get('reportsTo')]
    if not helpers:
        return ('speakers 至少要有一位研究助理：kagura（台灣總經）、shuan（美國總經）、yui（美國產業）、doire（台灣產業）。'
                '助理先說明查到的研究，再由 chin 或 uiobbeci 用另一段統整')
    for who in dict.fromkeys(helpers):
        boss = PRESENTERS[who]['reportsTo']
        last = len(speakers) - 1 - speakers[::-1].index(who)
        if boss not in speakers[last + 1:]:
            return f'{who} 說明之後，要有一段由 {boss} 統整總結'
    return None


# Whose skill a paragraph uses (owner, 2026-12-29: "whoever's skill is used must come out and speak"). Only words that belong to one
# assistant; checked against the fourteen episodes before that day.
_FINANCE = '(?:財報|營收|資本支出|財測|法說|毛利|每股)'
_SKILLS = {who: re.compile(words) for who, words in {
    'kagura': '外銷訂單|(?:台灣|海關|我國)[^，。]{0,6}出口|出口(?:年增|金額|統計|值)|景氣(?:對策)?(?:燈號|信號)|台幣[^，。]{0,4}(?:匯率|升值|貶值|升破|貶破|走強|走弱)|'
              '(?:台灣|我國)央行|央行理監事',
    'shuan': '聯準會|非農|殖利率|(?:實質|十年期|三十年期|政策)利率|美國[^，。]{0,6}(?:通膨|就業|失業|物價)|消費者物價|個人消費支出|信用利差|高收益債|淨流動性|金融壓力指數',
    'yui': f'雲端(?:業者|服務商|大廠|巨頭)|(?:微軟|亞馬遜|谷歌|臉書|甲骨文|輝達|超微|博通|美光|高通|英特爾)[^，。]{{0,10}}{_FINANCE}',
    'doire': '營收|毛利率|存貨|庫存|每股盈餘|每股獲利|法說',
}.items()}


def skills_used(paragraph: str) -> dict[str, str]:
    """{assistant: the clause that uses that assistant's skill}. The figures of an American company are Yui's alone."""
    found = {}
    for clause in re.split('[，。]', paragraph):
        theirs = [who for who, words in _SKILLS.items() if words.search(clause)]
        for who in theirs:
            if who != 'doire' or 'yui' not in theirs:
                found.setdefault(who, clause.strip())
    return found


def skill_problem(day: date, script: str, speakers: list[str] | None) -> str | None:
    """Which assistant's skill the script uses without that assistant explaining it, or None. Others may mention it as well."""
    if day < ASSISTANTS_SPEAK_FROM or not speakers or check_speakers(script, speakers):
        return None
    used, explained = {}, set()
    for who, part in zip(speakers, paragraphs(script)):
        for owner, clause in skills_used(part).items():
            used.setdefault(owner, clause)
            if owner == who:
                explained.add(owner)
    missing = [f"「{clause[:40]}」用到 {who}（{PRESENTERS[who]['role']}）的技能，要有一段由 {who} 說明，放在 {PRESENTERS[who]['reportsTo']} 統整之前；"
               '這件事今天沒有新內容就整句拿掉' for who, clause in used.items() if who not in explained]
    return '用到誰的技能，那個人就要出來講：' + '。'.join(missing) if missing else None


def _owner(paragraph: str) -> str | None:
    scores = {who: len(pattern.findall(paragraph)) for who, pattern in _PATTERNS.items()}
    best = max(scores.values())
    if not best:
        return None
    return next(who for who in ('chin', 'uiobbeci', 'maya') if scores[who] == best)


def infer_speakers(parts: list[str]) -> list[str]:
    owners = [_owner(part) for part in parts]
    # Opening and closing tie the fields together, which is Maya's work, but only when the day has work of hers.
    body = owners[1:-1] if len(owners) > 2 else owners
    if len(owners) > 2 and 'maya' in body:
        owners[0] = owners[-1] = 'maya'
    elif len(owners) > 2:
        owners[0], owners[-1] = None, None
    for index, owner in enumerate(owners):
        if owner is None and index and owners[index - 1]:
            owners[index] = owners[index - 1]
    first = next((owner for owner in owners if owner), 'maya')
    return [owner or first for owner in owners]


def cast_turns(script: str, speakers: list[str] | None = None) -> list[tuple[str, str]]:
    """[(researcher id, text)] in reading order; neighbouring paragraphs of one researcher are one turn."""
    parts = paragraphs(script)
    if not speakers or check_speakers(script, speakers):
        speakers = infer_speakers(parts)
    turns: list[tuple[str, str]] = []
    for who, part in zip(speakers, parts):
        if turns and turns[-1][0] == who:
            turns[-1] = (who, turns[-1][1] + '\n\n' + part)
        else:
            turns.append((who, part))
    return turns


def cast_ids(turns: list[tuple[str, str]]) -> list[str]:
    """Who is in the episode, in order of first appearance."""
    return list(dict.fromkeys(who for who, _ in turns))


def presenter_id(ids: list[str]) -> str:
    """Stored with the recording: one speaker's id, `trio` for exactly Maya and the two researchers, `cast` for any other group."""
    return ids[0] if len(ids) == 1 else 'trio' if set(ids) == set(RESEARCHERS) else 'cast'


def with_introductions(turns: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """Each researcher says who she is and what she covers the first time she speaks."""
    seen: set[str] = set()
    out = []
    for who, text in turns:
        if who not in seen:
            hello = '' if seen else '早安，'
            text = f"{hello}我是{PRESENTERS[who]['role']}{PRESENTERS[who]['name']}。{text.lstrip()}"
            seen.add(who)
        out.append((who, text))
    return out


def clip_set(ids) -> dict[str, list[str]]:
    """The videos for this combination: all three in frame, Maya and Uiobbeci in frame, otherwise whoever is speaking.

    With an assistant, the picture cuts between the studio (the three at their desks) and the assistant outside."""
    people = set(ids)
    if people - set(RESEARCHERS):
        return {**CAST_CLIPS['solo'], **CAST_CLIPS['trio']}
    if people == set(RESEARCHERS):
        return CAST_CLIPS['trio']
    if people == {'maya', 'uiobbeci'}:
        return CAST_CLIPS['maya+uiobbeci']
    return CAST_CLIPS['solo']


def parse_timeline(voice: str) -> list[tuple[str, float]]:
    """'cast:maya@0.0,chin@7.4' or 'trio:…' -> [(id, start second)]."""
    prefix, _, marks = voice.partition(':')
    if prefix not in ('trio', 'cast'):
        return []
    out = []
    for mark in marks.split(','):
        who, _, start = mark.partition('@')
        try:
            if who in SPEAKERS:
                out.append((who, float(start)))
        except ValueError:
            continue
    return out
