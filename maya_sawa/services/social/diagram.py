"""Research records hold Mermaid flowcharts (supply chain, technology). Social posts get them as images: the Mermaid
subset the records use is parsed here, converted to Graphviz DOT, laid out by `dot`, and placed on a 1080x1350 card
(the same size as the summary card, because Instagram crops every carousel image to the first one's ratio)."""
import io
import re
import subprocess

from PIL import Image, ImageDraw

from .card import BG, CARD_SIZE, DIM, FOOTER_URL, WHITE, _font, fit_size

FLOW = re.compile(r'^\s*(flowchart|graph)\s+(TB|TD|BT|LR|RL)\b', re.I)
ARROW = re.compile(r'\s*(-\.->|-->|==>|---)\s*(?:\|([^|]*)\|\s*)?')
NODE = re.compile(r'^\s*([A-Za-z0-9_]+)\s*(?:\[\s*"?(.*?)"?\s*\]|\(\s*"?(.*?)"?\s*\)|\{\s*"?(.*?)"?\s*\})?\s*$')
SUBGRAPH = re.compile(r'^\s*subgraph\s+([A-Za-z0-9_]+)\s*(?:\[\s*"?(.*?)"?\s*\])?\s*$')
IGNORED = ('classDef', 'class ', 'style ', 'linkStyle', 'direction', '%%')
TITLES = {'supplyChain': '供應鏈', 'technology': '技術路線'}


def mermaid_sources(record, prefix=''):
    """Every Mermaid flowchart anywhere in a research record, as (dotted path, source): no field names assumed."""
    found = []
    if isinstance(record, str):
        if FLOW.match(record):
            found.append((prefix, record))
    elif isinstance(record, dict):
        for key, value in record.items():
            found += mermaid_sources(value, f'{prefix}.{key}' if prefix else key)
    elif isinstance(record, list):
        for index, value in enumerate(record):
            found += mermaid_sources(value, f'{prefix}.{index}' if prefix else str(index))
    return found


def parse_flowchart(source):
    lines = source.strip().split('\n')
    head = FLOW.match(lines[0])
    graph = {'direction': 'TB' if head.group(2).upper() == 'TD' else head.group(2).upper(), 'nodes': {}, 'clusters': [],
             'edges': []}
    stack = []

    def node(token):
        match = NODE.match(token)
        if not match:
            raise ValueError(f'Unsupported Mermaid node: {token!r}')
        key = match.group(1)
        label = next((g for g in match.groups()[1:] if g is not None), None)
        if label is not None or key not in graph['nodes']:
            graph['nodes'][key] = label if label is not None else graph['nodes'].get(key, key)
        if stack and key not in stack[-1]['nodes']:
            stack[-1]['nodes'].append(key)
        return key

    for raw in lines[1:]:
        line = raw.strip()
        if not line or line.startswith(IGNORED):
            continue
        if line.startswith('subgraph'):
            match = SUBGRAPH.match(line)
            if match:
                stack.append({'id': match.group(1), 'title': match.group(2) or match.group(1), 'nodes': []})
            else:  # `subgraph 中文標題`: no id, the whole rest is the title
                title = line[len('subgraph'):].strip().strip('"')
                stack.append({'id': f"S{len(graph['clusters']) + len(stack)}", 'title': title, 'nodes': []})
        elif line == 'end':
            if stack:
                graph['clusters'].append(stack.pop())
        else:
            pieces = ARROW.split(line)  # token, arrow, label, token, arrow, label, token ...
            keys = [node(pieces[0])]
            for index in range(1, len(pieces), 3):
                target = node(pieces[index + 2])
                graph['edges'].append((keys[-1], target, (pieces[index + 1] or '').strip(), pieces[index] == '-.->'))
                keys.append(target)
    return graph


def _wrap(label, width=16):
    """Break long labels (CJK counts as two columns) so nodes stay narrow enough for a portrait card."""
    lines, current, used = [], '', 0
    for char in label:
        size = 2 if ord(char) > 0x2E80 else 1
        inside_word = char.isascii() and char.isalnum() and current[-1:].isascii() and current[-1:].isalnum()
        if used + size > width * 2 and current and not inside_word:  # never cut 'S1' into 'S' and '1'
            lines.append(current)
            current, used = '', 0
        current += char
        used += size
    return lines + [current]


def _q(text):
    return '"' + text.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _label(text, width=16):
    """A quoted DOT label: each wrapped line escaped on its own, then joined with DOT's own break (backslash + n).
    Escaping after joining would turn that break into a visible backslash-n."""
    return '"' + '\\n'.join(line.replace('\\', '\\\\').replace('"', '\\"') for line in _wrap(text, width)) + '"'


def choose_direction(direction, width, height):
    """A wide top-to-bottom drawing (many siblings in one rank) is flipped to left-to-right so it becomes tall and its
    text stays readable once scaled into a portrait card."""
    if direction in ('TB', 'TD', 'BT') and width > height * 1.4:
        return 'LR'
    return direction


def to_dot(source, direction=None):
    return graph_to_dot(parse_flowchart(source), direction)


def graph_to_dot(graph, direction=None, ghosts=(), node_font=14, edge_font=11):
    """`ghosts` are neighbours that belong to another page: drawn dashed and dim so an edge never dangles."""
    font = 'Noto Sans TC'
    out = ['digraph G {', f'  rankdir={direction or graph["direction"]}; bgcolor="#0a0a0b"; pad=0.2; nodesep=0.35; ranksep=0.45;',
           f'  node [shape=box style="rounded,filled" fillcolor="#1c1c20" color="#46464c" fontcolor="#f4f4f4" fontname={_q(font)} fontsize={node_font} margin="0.18,0.1"];',
           f'  edge [color="#8a8a90" fontcolor="#b4b4b9" fontname={_q(font)} fontsize={edge_font} arrowsize=0.7];']
    clustered = {key for cluster in graph['clusters'] for key in cluster['nodes']}
    for key, label in graph['nodes'].items():
        if key not in clustered:
            dim = ' style="rounded,dashed" fontcolor="#8a8a90" color="#5a5a60"' if key in ghosts else ''
            out.append(f'  {_q(key)} [label={_label(label)}{dim}];')
    for cluster in graph['clusters']:
        out.append(f'  subgraph cluster_{cluster["id"]} {{ label={_label(cluster["title"], 22)}; style="rounded,dashed"; '
                   f'color="#5a5a60"; fontcolor="#d0d0d4"; fontname={_q(font)}; fontsize=13;')
        for key in cluster['nodes']:
            out.append(f'    {_q(key)} [label={_label(graph["nodes"][key])}];')
        out.append('  }')
    for a, b, label, dashed in graph['edges']:
        attrs = [f'label={_label(label, 18)}'] if label else []
        if dashed:
            attrs.append('style=dashed')
        out.append(f'  {_q(a)} -> {_q(b)}' + (f' [{" ".join(attrs)}]' if attrs else '') + ';')
    out.append('}')
    return '\n'.join(out)


MAX_SCALE = 2.5  # small diagrams may be enlarged; text must stay readable on a phone


def fit_scale(width, height, box):
    return min(box[0] / width, box[1] / height, MAX_SCALE)


def pick_readable(drawings, box):
    """The drawing that can be enlarged the most inside the card box: the layout whose text ends up biggest on a phone.
    A wide left-to-right chart shrinks to a thin strip on a portrait card; its top-to-bottom layout fills the card."""
    return max(drawings, key=lambda image: fit_scale(image.width, image.height, box))


MAX_NODES = 5  # more boxes than this on one phone-sized card and the text is too small to read


def split_graph(graph, limit=MAX_NODES):
    """A big flowchart as several small ones. Nodes are grouped by subgraph (kept together when they fit), packed in
    reading order into pages of at most `limit` real nodes. Each page keeps the edges touching its own nodes, and a
    neighbour on another page is added as a dim ghost node so the connection is still visible.
    Returns [(page graph, ghost keys)]; a graph that already fits is one page, unchanged."""
    if len(graph['nodes']) <= limit:
        return [(graph, set())]
    owner = {key: cluster['id'] for cluster in graph['clusters'] for key in cluster['nodes']}
    units = {}
    for key in graph['nodes']:
        units.setdefault(owner.get(key), []).append(key)
    pages, current = [], []
    for unit in units.values():
        for start in range(0, len(unit), limit):  # a subgraph bigger than a page is cut in reading order
            part = unit[start:start + limit]
            if current and len(current) + len(part) > limit:
                pages.append(current)
                current = []
            current = current + part
    if current:
        pages.append(current)
    result = []
    for keys in pages:
        inside = set(keys)
        edges = [e for e in graph['edges'] if e[0] in inside or e[1] in inside]
        ghosts = {k for e in edges for k in e[:2]} - inside
        shown = inside | ghosts
        clusters = [{**c, 'nodes': [k for k in c['nodes'] if k in inside]} for c in graph['clusters']]
        result.append(({'direction': graph['direction'], 'nodes': {k: v for k, v in graph['nodes'].items() if k in shown},
                        'clusters': [c for c in clusters if c['nodes']], 'edges': edges}, ghosts))
    return result


def diagram_pages(record):
    """Every card a research record needs, flattened: (dotted path, source, page index, page count)."""
    cards = []
    for path, source in mermaid_sources(record):
        total = len(split_graph(parse_flowchart(source)))
        cards += [(path, source, part, total) for part in range(total)]
    return cards


def _draw(source, direction=None, page=0, max_nodes=MAX_NODES, node_font=14, edge_font=11):
    graph, ghosts = split_graph(parse_flowchart(source), max_nodes)[page]
    try:
        done = subprocess.run(['dot', '-Tpng', '-Gdpi=130'], input=graph_to_dot(graph, direction, ghosts, node_font, edge_font).encode(),
                              capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f'Graphviz unavailable: {type(exc).__name__}') from exc
    if done.returncode != 0:
        raise RuntimeError(f'Graphviz failed: {done.stderr.decode(errors="replace")[:200]}')
    return Image.open(io.BytesIO(done.stdout)).convert('RGB')


def render_diagram_card(title, source, page=0, size=CARD_SIZE, brand='BIRCH INVESTMENTS', max_nodes=MAX_NODES,
                        node_font=14, edge_font=11):
    """One page of the diagram on a card (1080x1350 by default; blog posts use 1080x1080) with a heading;
    raises RuntimeError if Graphviz fails."""
    total = len(split_graph(parse_flowchart(source), max_nodes))
    if total > 1:
        title = f'{title} ({page + 1}/{total})'
    margin = 64
    top, bottom = 220, size[1] - 150
    box = (size[0] - 2 * margin, bottom - top)
    draw_args = (max_nodes, node_font, edge_font)
    diagram = pick_readable([_draw(source, None, page, *draw_args), _draw(source, 'TB', page, *draw_args),
                             _draw(source, 'LR', page, *draw_args)], box)
    image = Image.new('RGB', size, BG)
    draw = ImageDraw.Draw(image)
    draw.text((margin, 64), brand, font=_font('Bold', 34), fill=WHITE)
    title_size = fit_size(title, 52, 28, size[0] - 2 * margin, lambda text, size: draw.textlength(text, font=_font('Bold', size)))
    draw.text((margin, 118), title, font=_font('Bold', title_size), fill=WHITE)
    scale = fit_scale(diagram.width, diagram.height, box)
    fitted = (max(1, int(diagram.width * scale)), max(1, int(diagram.height * scale)))  # not `size`: that is the card
    diagram = diagram.resize(fitted, Image.LANCZOS)
    image.paste(diagram, (margin + (box[0] - fitted[0]) // 2, top + (box[1] - fitted[1]) // 2))
    draw.text((margin, size[1] - 100), FOOTER_URL, font=_font('Regular', 34), fill=DIM)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', optimize=True)
    return buffer.getvalue()


def diagram_title(record, path):
    return f"{record.get('name', '')} · {TITLES.get(path.split('.')[-1], path.split('.')[-1])}".strip(' ·')
