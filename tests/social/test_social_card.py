import io

from PIL import Image

from pathlib import Path

from maya_sawa.services.social.card import CARD_SIZE, card_text, parse_card, render_card, wrap

ANALYSIS_6187 = (Path(__file__).parents[1] / 'fixtures' / 'analysis_6187.txt').read_text(encoding='utf-8')


def test_wrap_breaks_cjk_by_character_and_keeps_latin_words_whole():
    assert wrap('台積電毛利率改善', 4, len) == ['台積電毛', '利率改善']
    assert wrap('AI capex 強', 6, len) == ['AI ', 'capex ', '強']
    assert wrap('第一段\n\n第二段', 10, len) == ['第一段', '', '第二段']


def test_card_text_uses_title_revision_and_taipei_date():
    stock = {'productType': 'stock', 'code': '2330', 'revision': 4,
             'updatedAt': '2026-10-30T17:30:00+00:00', 'content': '結論：中性'}
    text = card_text(stock)
    assert text['title'] == '2330'
    assert text['meta'] == 'AI 分析 rev 4 · 2026-10-31'  # 17:30 UTC is the next day in Taipei
    assert text['body'] == '結論：中性'
    macro = dict(stock, productType='macro', code='US')
    assert card_text(macro)['title'] == '總經評論'


def test_render_card_returns_a_portrait_png_even_for_long_text():
    source = {'productType': 'stock', 'code': '2330', 'revision': 4,
              'updatedAt': '2026-10-30T10:00:00+00:00', 'content': '需求強勁。' * 600}
    image = Image.open(io.BytesIO(render_card(source)))
    assert image.format == 'PNG'
    assert image.size == CARD_SIZE == (1080, 1350)


def test_parse_card_reads_name_verdict_tags_date_and_close_from_a_real_analysis():
    """The card the owner wants on every platform (2026-11-02): 6187 萬潤 / DATA AS OF / 買（維持） / tags / 收盤."""
    source = {'productType': 'stock', 'code': '6187', 'revision': 13, 'updatedAt': '2026-10-28T12:00:00+00:00',
              'content': ANALYSIS_6187}
    assert parse_card(source) == {
        'code': '6187', 'name': '萬潤', 'asOf': '2026.10.28', 'verdict': '買（維持）',
        'tags': '循環順風 · 技術力中性 · 交貨順風', 'close': '10/28 收盤  1,345  （+4.67%）'}


def test_parse_card_degrades_gracefully_when_fields_are_missing():
    source = {'productType': 'stock', 'code': '2330', 'revision': 1, 'updatedAt': '2026-10-30T10:00:00+00:00',
              'content': '沒有結論格式的文字'}
    card = parse_card(source)
    assert card['code'] == '2330' and card['verdict'] == '' and card['close'] == '' and card['tags'] == ''
    assert card['asOf'] == '2026.10.30'  # falls back to the revision date (Taipei)
    macro = {'productType': 'macro', 'code': 'US', 'revision': 9, 'updatedAt': '2026-10-27T10:00:00+00:00',
             'content': '結論：中性。通膨降溫。'}
    assert parse_card(macro)['code'] == '總經評論' and parse_card(macro)['verdict'] == '中性'


def test_card_footer_uses_the_new_domain_and_the_card_still_renders_for_a_real_analysis():
    source = {'productType': 'stock', 'code': '6187', 'revision': 13, 'updatedAt': '2026-10-28T12:00:00+00:00',
              'content': ANALYSIS_6187}
    assert Image.open(io.BytesIO(render_card(source))).size == CARD_SIZE
    from maya_sawa.services.social import card
    assert card.FOOTER_URL == 'tymultiverse.cc' and 'tatdvsonorth' not in card.FOOTER_URL


def test_fit_size_shrinks_text_until_it_fits_the_card_width_but_never_below_the_minimum():
    """2026-11-02 production (8996): '中立（由買改為中立）' at a fixed size ran off the right edge of the card."""
    from maya_sawa.services.social.card import fit_size
    cjk = lambda text, size: len(text) * size  # every character is a full-width square
    assert fit_size('買（維持）', 150, 48, 904, cjk) == 150  # short text keeps the big size
    size = fit_size('中立（由買改為中立）', 150, 48, 904, cjk)
    assert 48 <= size < 150 and cjk('中立（由買改為中立）', size) <= 904
    assert fit_size('很長' * 40, 150, 48, 904, cjk) == 48  # at the floor it stops (caller wraps or clips)


def test_card_text_sizes_all_fit_inside_the_margins_for_the_longest_real_verdict():
    from maya_sawa.services.social.card import CARD_SIZE, MARGIN, card_font_sizes
    cjk = lambda text, size: len(text) * size
    card = {'code': '8996', 'name': '高力熱處理工業', 'asOf': '2026.10.28', 'verdict': '中立（由買改為中立）',
            'tags': '循環順風 · 技術力中性 · 交貨中性', 'close': '10/28 收盤  1,585  （+8.19%）'}
    sizes = card_font_sizes(card, cjk)
    width = CARD_SIZE[0] - 2 * MARGIN
    assert cjk(card['verdict'], sizes['verdict']) <= width
    assert cjk(f"{card['code']}    {card['name']}", sizes['headline']) <= width
    assert cjk(card['tags'].replace(' · ', '  ·  '), sizes['tags']) <= width
    assert cjk(card['close'], sizes['close']) <= width


def test_long_macro_verdict_and_tags_wrap_inside_the_card(monkeypatch):
    """2026-12-12 production: a sentence-long macro verdict and its follow-up ran off the right edge."""
    from PIL import ImageDraw
    from maya_sawa.services.social.card import MARGIN
    drawn = []
    original = ImageDraw.ImageDraw.text

    def record(self, xy, text, *args, **kwargs):
        drawn.append((text, self.textbbox(xy, text, font=kwargs.get('font'))))
        return original(self, xy, text, *args, **kwargs)

    monkeypatch.setattr(ImageDraw.ImageDraw, 'text', record)
    content = ('結論：台股科技股總經環境維持「中性」，但風險端比上一版升高、利率評價逆風尚未解除。'
               + '需求端：五大雲端業者 2026Q3 資本支出 230.42 億美元、營運現金流 198.6 億、' * 8)
    render_card({'productType': 'macro', 'code': 'US', 'revision': 29,
                 'updatedAt': '2026-12-12T10:00:00+00:00', 'content': content})
    assert [(text, box[2]) for text, box in drawn if box[2] > CARD_SIZE[0] - MARGIN] == []
    footer_top = next(box[1] for text, box in drawn if text == '完整研究與資料來源')
    body = [box for text, box in drawn if '台股' in text or '需求端' in text or '資本支出' in text]
    assert body and max(box[3] for box in body) < footer_top
    assert ''.join(t for t, _ in drawn).count('解除') == 1  # the whole verdict sentence is on the card


def test_wrap_never_starts_a_line_with_closing_punctuation():
    assert wrap('維持「中性」，但', 6, len) == ['維持「中', '性」，但']
    assert wrap('升高。', 2, len) == ['升', '高。']


def test_huatong_card_uses_company_name_and_omits_internal_research_status():
    source = {'productType': 'stock', 'code': '2313', 'revision': 1,
              'updatedAt': '2026-11-30T10:00:00+00:00', 'name': '華通',
              'content': '【結論】中立（維持）\n結論：中立（新建）。循環順風、技術力中性、交貨中性（研究圖 rev 1・本輪首建）'}
    card = parse_card(source)
    assert card['name'] == '華通'
    assert card['verdict'] == '中立'
    assert card['tags'] == '循環順風 · 技術力中性 · 交貨中性'
    source['content'] = '【結論】中立 (新建)'
    assert parse_card(source)['verdict'] == '中立'


def test_macro_card_shows_only_the_verdict_sentence():
    """2026-12-15: the macro card printed the whole number paragraph, cut at every comma ('6 · 380 億美元')."""
    card = parse_card({'productType': 'macro', 'code': 'US', 'revision': 30, 'updatedAt': '2026-12-15T02:00:00+00:00',
                       'content': '結論：維持「中性」。需求端：剩餘履約義務 6,380 億美元，順風不變。'})
    assert card['verdict'] == '維持「中性」' and card['tags'] == ''
