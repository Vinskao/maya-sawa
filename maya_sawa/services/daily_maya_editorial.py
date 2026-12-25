"""Conservative editorial flags; a reviewer must still check evidence and causality."""
import re

_PRICE = re.compile(r'股價|股价|股市價格|收盤價|收盘价|現價|现价')
_TECHNICAL = re.compile(r'均線|均线|\d+\s*[日天]\s*[線线]')
_EVIDENCE = re.compile(r'財報|财报|營收|营收|獲利|获利|法說|法说|指引|報告|报告|訂單|订单|CPI|PCE|PMI|通膨|利率|出口|政策|公告', re.I)
_CAUSE = re.compile(r'因為|由于|由於|因|受|受到|源於|源于')


def review_price_language(content: str) -> list[str]:
    """Flag technical quote recitals and price-first causal framing.

    This is a lexical guard, not proof that a claimed causal link is true.
    """
    issues = []
    for sentence in re.split(r'[。！？\n]+', content or ''):
        if _TECHNICAL.search(sentence):
            issues.append('避免均線及行情數字堆砌')
        match = _PRICE.search(sentence)
        if not match:
            continue
        before = sentence[:match.start()]
        if not (_CAUSE.search(before) and _EVIDENCE.search(before)):
            issues.append('股價只能作為有證據支持的結果')
    return issues


MAX_SPOKEN_DECIMALS = 3  # per paragraph; every reading approved since the rule of 2026-12-08 stays within it
_NUMERAL = '零〇一二三四五六七八九十百千兩0-9'
# 百分之一百八十二點五九, 二點八七, 1.52 — but not the clock (十點三十分).
_SPOKEN_DECIMAL = re.compile(f'(?:百分之)?[{_NUMERAL}]+[點.][零〇一二三四五六七八九0-9]+(?![{_NUMERAL}]*分(?!之))')


def number_recitals(content: str) -> list[str]:
    """Paragraphs of the spoken script that read out a row of exact decimals; the listener keeps none of them."""
    heavy = []
    for index, paragraph in enumerate((p for p in re.split(r'\n+', content or '') if p.strip()), 1):
        found = _SPOKEN_DECIMAL.findall(paragraph)
        if len(found) > MAX_SPOKEN_DECIMALS:
            heavy.append(f'第 {index} 段 {len(found)} 個（{"、".join(found[:3])}…）')
    if not heavy:
        return []
    return ['content 有段落連續唸帶小數的數字：' + '；'.join(heavy) + '。每段最多兩個數字，先講代表什麼，再取整或用比較，'
            '例如「是去年同期的三倍左右」「快百分之四」，精確數字只放 reading']


# 外資持股, 大戶持股, 內部人十一月持股 and 持股比率 are chip data; what is left over is "this is one of our holdings".
_CHIP_HOLDING = re.compile(r'(?:外資|投信|自營商|法人|大戶|散戶|內部人|董監事?|經理人|股東|合計|公司派|張以[上下])[^，。；：\n]{0,8}?持股'
                           r'|持股(?:比[率例重]|占比|結構|分散|餘額|變化|增加|減少|增減|四百|一千|張數)')
_OWN_HOLDING = re.compile(r'持股|(?:我們|手上|目前|沒有|已經?|創辦人)持有|持有的(?:標的|小型|股票裡)')


def holding_disclosures(text: str) -> list[str]:
    """Phrases that say what the founder does or does not hold. Visitors may know only the three largest holdings
    (docs/PUBLIC_API.md), and a reading is public, so it talks about companies and never about whose they are."""
    rest = _CHIP_HOLDING.sub('', text or '')
    found = [rest[max(0, m.start() - 6):m.end() + 6].replace('\n', ' ').strip() for m in _OWN_HOLDING.finditer(rest)]
    if not found:
        return []
    return ['稿子說出了哪些股票是持股：' + '、'.join(f'「{x}」' for x in found[:5]) + '。精讀是公開的，直接寫公司名稱就好，'
            '不說是持股、有持有或沒有持有，也不用「接著看持股」這種轉場']
