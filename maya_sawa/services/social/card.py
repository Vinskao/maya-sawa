"""Every post (Facebook, Instagram, Threads) carries one summary card rendered from the analysis: ticker, name, data date,
verdict, tags, close."""
import io
import os
import re
from datetime import datetime
from functools import lru_cache
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

CARD_SIZE = (1080, 1350)
TAIPEI = ZoneInfo('Asia/Taipei')
FONT_DIR = os.getenv('SOCIAL_CARD_FONT_DIR', '/usr/share/fonts/noto-tc')
TOKEN = re.compile(r'[A-Za-z0-9.,%+\-/:]+ ?|.', re.S)
CLOSING = set('，。、；：！？」』）》】,.;:!?)%')
BG, WHITE, DIM, LINE = (10, 10, 11), (244, 244, 244), (150, 150, 155), (70, 70, 76)  # the black card of the owner's reference image
MARGIN = 88
LEADING = 1.45  # line height of wrapped text, as a multiple of the font size


def wrap(text, width, measure):
    """Lines no wider than `width`: CJK breaks between characters, Latin words stay whole, blank lines are kept."""
    lines = []
    for paragraph in text.split('\n'):
        line = ''
        for token in TOKEN.findall(paragraph):
            if line and measure(line + token.rstrip()) > width:
                carry = ''
                if token.strip()[:1] in CLOSING:  # take the preceding characters down with the punctuation
                    cut = len(line) - 1
                    while cut > 0 and line[cut] in CLOSING:
                        cut -= 1
                    line, carry = line[:cut], line[cut:]
                lines.append(line)
                line = carry + token if carry else (token.lstrip() if token.strip() else '')
            else:
                line += token
        lines.append(line)
    return lines


def card_text(source):
    updated = datetime.fromisoformat(source['updatedAt']).astimezone(TAIPEI)
    title = '總經評論' if source['productType'] == 'macro' else source['code']
    return {'title': title, 'meta': f"AI 分析 rev {source['revision']} · {updated:%Y-%m-%d}",
            'body': source['content'].strip()}


FOOTER_URL = 'tymultiverse.cc'
VERDICT = re.compile(r'結論[：:]\s*([^。\n]+)。?([^\n]*)')
HEADER_VERDICT = re.compile(r'^【結論】\s*(\S+)')
AS_OF = re.compile(r'資料截點[：:]\s*本站\s*(\d{4})-(\d{2})-(\d{2})')
CLOSE = re.compile(r'(\d{1,2}/\d{1,2})\s*收\s*([\d,\.]+)\s*[（(]([+\-−]?[\d\.]+%)[）)]')
NEW_STATUS = re.compile(r'\s*(?:（新建）|\(新建\))$')
RESEARCH_NOTE = re.compile(r'\s*[（(]研究[圖图]\s*rev\b[^）)\n]*[）)]', re.I)


def company_name(source):
    if source['productType'] != 'stock':
        return ''
    if source.get('name'):
        return source['name']
    lines = [line.strip() for line in source['content'].splitlines() if line.strip()]
    for line in lines[:3]:
        name, separator, details = line.partition('｜')
        name = name.removeprefix(source['code'] + ' ').strip()
        if separator and not name.startswith('【') and details.lstrip().startswith(('資料截點：', '資料截點:')):
            return name if name != source['code'] else ''
    return ''


def parse_card(source):
    """Fields of the owner's card (ticker, name, data date, verdict, tags, close) read from the analysis text.
    Missing pieces come back empty so the card still renders."""
    content = source['content'].strip()
    lines = [line.strip() for line in content.split('\n') if line.strip()]
    updated = datetime.fromisoformat(source['updatedAt']).astimezone(TAIPEI)
    macro = source['productType'] == 'macro'
    verdict = tags = close = ''
    match = VERDICT.search(content)
    if match:
        verdict = match.group(1).strip()
        # The macro line continues with a long paragraph of figures: the card shows the verdict sentence only.
        rest = '' if macro else RESEARCH_NOTE.sub('', match.group(2))
        tags = ' · '.join(part.strip() for part in re.split(r'[、，,]', rest.split('時機')[0].strip(' 。')) if part.strip())
    elif lines and HEADER_VERDICT.match(lines[0]):
        verdict = HEADER_VERDICT.match(lines[0]).group(1)
    price = CLOSE.search(content)
    if price:
        close = f'{price.group(1)} 收盤  {price.group(2)}  （{price.group(3)}）'
    if not macro:
        verdict = NEW_STATUS.sub('', verdict)
    as_of = AS_OF.search(content)
    date = '.'.join(as_of.groups()) if as_of else f'{updated:%Y.%m.%d}'
    return {'code': '總經評論' if macro else source['code'], 'name': company_name(source), 'asOf': date, 'verdict': verdict,
            'tags': tags, 'close': close}


def fit_lines(text, max_size, min_size, width, height, measure):
    """(size, lines) for text that must stay in a width × height box: one line when it fits, else wrapped at the
    largest size whose lines fit the height; at min_size the overflow is cut with an ellipsis."""
    if measure(text, max_size) <= width:
        return max_size, [text]
    size = max_size
    while True:
        lines = [line.rstrip() for line in wrap(text, width, lambda line: measure(line, size))]
        room = max(1, int(height // (size * LEADING)))
        if len(lines) <= room:
            return size, lines
        if size <= min_size:
            last = lines[room - 1]
            while last and measure(last + '…', size) > width:
                last = last[:-1]
            return size, lines[:room - 1] + [last + '…']
        size -= 2


@lru_cache(maxsize=32)
def _font(weight, size):
    path = os.path.join(FONT_DIR, f'NotoSansTC-{weight}.otf')
    if os.path.exists(path):
        return ImageFont.truetype(path, size)
    return ImageFont.load_default(size)  # tests and local runs without the bundled CJK font


def fit_size(text, max_size, min_size, width, measure):
    """The largest font size (stepping down by 2) at which `measure(text, size)` fits in `width`; not below min_size."""
    size = max_size
    while size > min_size and measure(text, size) > width:
        size -= 2
    return size


def card_font_sizes(card, measure):
    """Font sizes for the card lines, each shrunk so long text (e.g. 中立（由買改為中立）) stays inside the margins."""
    width = CARD_SIZE[0] - 2 * MARGIN
    return {
        'headline': fit_size(f"{card['code']}    {card['name']}".rstrip(), 84, 40, width, measure),
        'verdict': fit_size(card['verdict'] or '—', 150, 48, width, measure),
        'tags': fit_size(card['tags'].replace(' · ', '  ·  '), 38, 22, width, measure),
        'close': fit_size(card['close'], 48, 26, width, measure),
    }


def render_card(source):
    card = parse_card(source)
    image = Image.new('RGB', CARD_SIZE, BG)
    draw = ImageDraw.Draw(image)
    width = CARD_SIZE[0] - 2 * MARGIN
    sizes = card_font_sizes(card, lambda text, size: draw.textlength(text, font=_font('Bold', size)))
    sizes['close'] = fit_size(card['close'], 48, 26, width,
                              lambda text, size: draw.textlength(text, font=_font('Regular', size)))
    draw.rounded_rectangle([40, 40, CARD_SIZE[0] - 40, CARD_SIZE[1] - 40], radius=28, outline=LINE, width=3)
    left = MARGIN
    draw.text((left, 100), 'BIRCH INVESTMENTS', font=_font('Bold', 44), fill=WHITE)
    draw.text((left, 164), '樺樹資本工具', font=_font('Regular', 32), fill=DIM)
    draw.line([left, 236, left + width, 236], fill=LINE, width=2)
    headline = f"{card['code']}    {card['name']}".rstrip()
    draw.text((left, 276), headline, font=_font('Bold', sizes['headline']), fill=WHITE)
    draw.text((left, 400), f"DATA AS OF {card['asOf']}", font=_font('Regular', 30), fill=DIM)
    # A stock verdict is a few characters; a macro one is a whole sentence, so both blocks wrap and push what follows down.
    verdict = card['verdict'] or '—'
    if draw.textlength(verdict, font=_font('Bold', sizes['verdict'])) <= width:
        draw.text((left, 480), verdict, font=_font('Bold', sizes['verdict']), fill=WHITE)
        bottom = 480 + sizes['verdict'] * LEADING
    else:
        size, lines = fit_lines(verdict, 64, 38, width, 330,
                                lambda text, size: draw.textlength(text, font=_font('Bold', size)))
        for index, line in enumerate(lines):
            draw.text((left, 480 + index * size * LEADING), line, font=_font('Bold', size), fill=WHITE)
        bottom = 480 + len(lines) * size * LEADING
    top = max(690, bottom + 24)
    if card['tags']:
        size, lines = fit_lines(card['tags'].replace(' · ', '  ·  '), 38, 28, width, 1050 - top,
                                lambda text, size: draw.textlength(text, font=_font('Regular', size)))
        for index, line in enumerate(lines):
            draw.text((left, top + index * size * LEADING), line, font=_font('Regular', size), fill=DIM)
        top += len(lines) * size * LEADING
    rule = max(790, top + 24)
    if card['close'] or rule <= 1050:
        draw.line([left, min(rule, 1060), left + width, min(rule, 1060)], fill=LINE, width=2)
    if card['close']:
        draw.text((left, min(rule, 960) + 40), card['close'], font=_font('Regular', sizes['close']), fill=WHITE)
    draw.text((left, 1090), '完整研究與資料來源', font=_font('Regular', 32), fill=DIM)
    draw.text((left, 1146), FOOTER_URL, font=_font('Regular', 38), fill=WHITE)
    draw.text((left, 1236), 'TY MARKET LAB · TY MULTIVERSE', font=_font('Regular', 26), fill=DIM)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', optimize=True)
    return buffer.getvalue()
