"""Blog articles as a social source (2026-11-30): every article published after the cutoff is posted once on every
channel, with its Mermaid flowcharts drawn as square cards readable on a phone.

State lives in the same `maya_sawa_social_post` outbox as the analyses (id `blog:{slug}:1`). The revision is always 1,
so editing an article never posts it again."""
import io
import os
import re
from datetime import datetime, timezone

from PIL import Image, ImageDraw

SITE = 'https://tymultiverse.cc'
SQUARE = (1080, 1080)
BRAND = 'TY MULTIVERSE · 技術筆記'
DEFAULT_SINCE = '2026-11-30T00:00:00+08:00'
MAX_IMAGES = 10
EXCLUDED_TAGS = {'Daily Reading'}  # the automatic daily market reading is not a technical article
NODE_FONT, EDGE_FONT = 22, 18  # points in Graphviz; analysis cards use 14 / 11 and are too small on a phone
MAX_BOXES = 4  # boxes per card: fewer boxes per card means larger text once the card is shrunk to a phone screen
MAX_LABEL = 16  # characters per box; longer text wraps into tiny type once the chart is scaled onto a phone card
FENCE = re.compile(r'^```mermaid[ \t]*\n(.*?)^```', re.M | re.S)


def since():
    return datetime.fromisoformat(os.getenv('BLOG_SOCIAL_SINCE', DEFAULT_SINCE))


def markdown_flowcharts(markdown):
    """Every ```mermaid block that is a flowchart (other diagram types cannot be drawn by the Graphviz renderer)."""
    from .diagram import FLOW
    return [block.strip() for block in FENCE.findall(markdown or '') if FLOW.match(block.strip())]


def _aware(value):
    stamp = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def blog_sources(articles, cutoff=None):
    """Published articles (the public list rows) dated at or after the cutoff, as outbox sources."""
    cutoff = cutoff or since()
    items = []
    for article in articles:
        published = _aware(article['publishDate'])
        if published < cutoff or EXCLUDED_TAGS & set(article.get('tags') or []):
            continue
        items.append({'id': f"blog:{article['id']}:1", 'productType': 'blog', 'code': article['id'], 'revision': 1,
                      'updatedAt': published.isoformat(), 'title': article['title'],
                      'description': article.get('description', ''), 'content': ''})
    return items


def post_text(source):
    return f"{source['title']}\n\n{source['description']}\n\n全文：{SITE}/work/{source['code']}"


def pages(markdown):
    """(flowchart source, page) for every card: big charts are split into pages of at most 5 boxes."""
    from .diagram import parse_flowchart, split_graph
    out = []
    for chart in markdown_flowcharts(markdown):
        try:
            total = len(split_graph(parse_flowchart(chart), MAX_BOXES))
        except ValueError:
            continue  # a construct the renderer does not support: skip that chart, never fail the post
        out += [(chart, page) for page in range(total)]
    return out[:MAX_IMAGES]


def image_urls(source, read_article):
    base = os.getenv('BLOG_SOCIAL_CARD_BASE_URL', f'{SITE}/maya-sawa/blog/social/cards').rstrip('/')
    try:
        count = len(pages(read_article(source['code']).get('content', '')))
    except Exception:
        count = 0
    return [f"{base}/{source['code']}/{index}.png" for index in range(max(count, 1))]


def mobile_issues(chart):
    """Why a flowchart would be unreadable on a phone; empty means fine. Many boxes are fine: they are paged."""
    from .diagram import FLOW, parse_flowchart
    if not chart or not FLOW.match(chart.strip()):
        return ['not a Mermaid flowchart (use "flowchart TD")']
    try:
        graph = parse_flowchart(chart.strip())
    except ValueError as exc:
        return [f'unsupported syntax: {exc}']
    labels = list(graph['nodes'].values()) + [edge[2] for edge in graph['edges'] if edge[2]]
    return [f'label longer than {MAX_LABEL} characters: {label[:20]}…' for label in labels
            if len(re.sub(r'<br\s*/?>', '', label)) > MAX_LABEL]


def render_card(article, index):
    """Card `index` of an article: a diagram page, or a title card when the article has no drawable flowchart."""
    from .diagram import render_diagram_card
    found = pages(article.get('content', ''))
    if index >= max(len(found), 1):
        raise IndexError(index)
    if found:
        chart, page = found[index]
        return render_diagram_card(article['title'], chart, page, size=SQUARE, brand=BRAND, max_nodes=MAX_BOXES,
                                   node_font=NODE_FONT, edge_font=EDGE_FONT)
    return render_title_card(article['title'], article.get('description', ''))


def render_title_card(title, description):
    from .card import BG, DIM, FOOTER_URL, WHITE, _font, wrap
    image = Image.new('RGB', SQUARE, BG)
    draw = ImageDraw.Draw(image)
    margin = 72
    draw.text((margin, 72), BRAND, font=_font('Bold', 34), fill=WHITE)
    y = 220
    for line in wrap(title, SQUARE[0] - 2 * margin, lambda text: draw.textlength(text, font=_font('Bold', 64)))[:4]:
        draw.text((margin, y), line, font=_font('Bold', 64), fill=WHITE)
        y += 84
    y += 30
    for line in wrap(description, SQUARE[0] - 2 * margin, lambda text: draw.textlength(text, font=_font('Regular', 40)))[:5]:
        draw.text((margin, y), line, font=_font('Regular', 40), fill=DIM)
        y += 56
    draw.text((margin, SQUARE[1] - 100), FOOTER_URL, font=_font('Regular', 34), fill=DIM)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', optimize=True)
    return buffer.getvalue()
