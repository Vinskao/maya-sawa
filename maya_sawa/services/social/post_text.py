"""Post text is written by the analysis itself, never by a model at publish time: the 【給讀者】 section (plain words for a
reader: what happened, why it matters, what to watch) after the 【結論】 line. Analyses without that section post only the
conclusion and highlight lines, never the price/chip data dump below them. Text without a 【結論】 line is posted verbatim."""
import re

from ..feedback_links import address
from .card import company_name

SITE = 'tymultiverse.cc'
SITE_LINE = '更多請至我的網站：https://tymultiverse.cc/'
MACRO_TITLE = '總經評論'
ASKED_IN = ('threads', 'facebook', 'linkedin')  # a link in an Instagram caption cannot be pressed; LINE has buttons
LIMITS = {'threads': 500, 'instagram': 2200, 'facebook': None, 'linkedin': 3000, 'line': 900}
BOUNDARIES = '\n。！？；'
READER = re.compile(r'【給讀者】[ \t]*(.*?)(?=\n[ \t]*\n|\n【|\Z)', re.S)


def reader_text(content):
    """The part of an analysis meant for readers: the first (結論) line plus the 【給讀者】 section, else the first two lines
    (結論 and 重點). Content with no 【結論】 first line is returned whole."""
    lines = [line.strip() for line in content.strip().split('\n') if line.strip()]
    if not lines or not lines[0].startswith('【結論】'):
        return content.strip()
    section = READER.search(content)
    if section and section.group(1).strip():
        return f'{lines[0]}\n\n{section.group(1).strip()}'
    return '\n'.join(lines[:2])


def _with_identity(source):
    content = reader_text(source['content'])
    if source['productType'] == 'macro':
        # The macro note has no 【結論】 first line; around the reader section are revision notes and data-check logs.
        section = READER.search(source['content'])
        if section and section.group(1).strip():
            content = section.group(1).strip()
        return content if content.startswith(MACRO_TITLE) else f'{MACRO_TITLE}\n\n{content}'
    code = source['code']
    name = company_name(source)
    first_line = content.split('\n', 1)[0]
    if code in first_line and (not name or name in first_line):
        return content
    title = f'{code} {name}' if name else code
    return f'{title}\n\n{content}'


def _fit(text, limit):
    if limit is None or len(text) <= limit:
        return text
    tail = '\n\n' + SITE_LINE
    budget = limit - len(tail)
    cut = text[:budget]
    boundary = max(cut.rfind(mark) for mark in BOUNDARIES)
    if boundary >= budget * 0.6:  # drop only the unfinished sentence, never most of the post
        cut = cut[:boundary + 1]
    cut = cut.rstrip()
    if SITE in cut:
        return cut
    return cut + tail


def build_post(source, platform):
    """The text for one platform: identity prefix when missing, then the reader part of the analysis within the limit."""
    if source['productType'] == 'blog':
        from .blog_social import post_text
        return _fit(post_text(source), LIMITS[platform])
    if source['productType'] == 'service':
        from .service_promo import post_text
        return post_text(source, platform)
    text = _with_identity(source)
    trimmed = reader_text(source['content']) != source['content'].strip() or (source['productType'] == 'macro' and READER.search(source['content']))
    if trimmed and SITE not in text:
        text = f'{text}\n\n{SITE_LINE}'
        if platform in ASKED_IN:
            asked = f"{text}\n這篇有幫助嗎？按一下：{address(platform, source['productType'], source['code'] + '.' + str(source['revision']))}"
            if LIMITS[platform] is None or len(asked) <= LIMITS[platform]:   # no word of the analysis is cut for it
                return asked
    return _fit(text, LIMITS[platform])


def postable(sources, report_codes=None):
    """What may go out. An analysis needs a 【給讀者】 section (else it waits for the next rewrite instead of going out as a
    data dump) and, for a stock, at least one research report behind it (`report_codes` = codes with report claims; None
    skips that check). Macro needs no per-stock report and blog articles are not analyses: both skip the report check."""
    def ready(source):
        if source['productType'] in ('blog', 'service'):
            return True
        section = READER.search(source['content'])
        if not (section and section.group(1).strip()):
            return False
        return source['productType'] != 'stock' or report_codes is None or source['code'] in report_codes
    return [source for source in sources if ready(source)]
