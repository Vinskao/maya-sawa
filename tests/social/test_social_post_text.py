from maya_sawa.services.social.post_text import SITE_LINE, build_post


def source(content, kind='stock', code='2330'):
    return {'id': f'{kind}:{code}:4', 'productType': kind, 'code': code, 'revision': 4,
            'updatedAt': '2026-10-30T10:00:00+00:00', 'content': content}


def test_short_stock_post_is_verbatim_with_code_added_only_when_missing():
    assert build_post(source('結論：中性'), 'threads') == '2330\n\n結論：中性'
    assert build_post(source('2330 台積電｜結論：中性'), 'threads') == '2330 台積電｜結論：中性'


def test_macro_post_uses_the_shared_title():
    assert build_post(source('結論：中性', 'macro', 'US'), 'facebook') == '總經評論\n\n結論：中性'


def test_stock_caption_names_the_company_from_research_or_the_analysis_header():
    current = dict(source('【結論】中立（維持）\n\n【給讀者】華通仍在等待新訂單。', code='2313'), name='華通')
    legacy = source('【結論】買\n萬潤｜資料截點：本站 2026-10-28', code='6187')
    assert build_post(current, 'instagram').startswith('2313 華通\n\n【結論】中立（維持）')
    assert build_post(legacy, 'threads').startswith('6187 萬潤\n\n【結論】買')


def test_threads_keeps_the_front_within_500_and_appends_the_site_line():
    content = '2330 分析\n' + '需求強勁，毛利改善。' * 80
    post = build_post(source(content), 'threads')
    assert len(post) <= 500
    assert post.endswith('\n\n' + SITE_LINE)
    kept = post.removesuffix('\n\n' + SITE_LINE)
    assert content.startswith(kept)
    assert kept.endswith('。')  # cut at a sentence boundary, not mid-sentence


def test_site_link_is_not_repeated_when_the_kept_text_already_has_it():
    content = '2330 完整研究 https://tymultiverse.cc/ \n' + '內容。' * 400
    post = build_post(source(content), 'threads')
    assert post.count('tymultiverse.cc') == 1
    assert len(post) <= 500


def test_instagram_limit_is_2200_and_facebook_keeps_the_full_text():
    content = '2330 ' + '段落內容。' * 1000
    assert len(build_post(source(content), 'instagram')) <= 2200
    assert build_post(source(content), 'facebook') == content


def test_hard_cut_when_there_is_no_boundary_near_the_limit():
    content = '2330' + 'x' * 2000
    post = build_post(source(content), 'threads')
    assert len(post) == 500
    assert post.startswith('2330xxx')
    assert post.endswith(SITE_LINE)


DUMP = ('【結論】買（維持）\n重點：TWSE 累計損益表前 9 個月營收 38,987 億元、毛利率 66.79%、EPS 78.75 元。\n\n'
        '【給讀者】台積電這輪沒有新消息，先看下週的月營收。AI 需求還在，所以維持買進；股價回檔是時機問題，不是看法改變。\n\n'
        '【2026-12-01 本輪更新】MA5／10／20／60＝2,207／2,157／2,210／2,368；外資 -1149 張（5 日 -51302）。\n' + '籌碼數字。' * 300)


def test_post_is_the_reader_section_not_the_data_dump():
    for platform in ('threads', 'instagram', 'facebook', 'linkedin'):
        post = build_post(source(DUMP), platform)
        assert post.startswith('2330\n\n【結論】買（維持）')
        assert '先看下週的月營收' in post
        assert 'MA5' not in post and '外資 -1149' not in post and '營收 38,987' not in post
        assert SITE_LINE in post


def test_without_a_reader_section_only_conclusion_and_highlight_lines_are_posted():
    post = build_post(source(DUMP.replace('【給讀者】', '【別的段落】')), 'facebook')
    assert '重點：TWSE' in post and 'MA5' not in post and '別的段落' not in post


def test_macro_uses_the_reader_section_too():
    post = build_post(source('【結論】中立\n重點：CPI 3.1%。\n\n【給讀者】利率政策還在觀望，先別追高。\n\n細節 99.9', 'macro', 'US'), 'threads')
    assert '利率政策還在觀望' in post and '細節' not in post


def test_only_analyses_with_a_reader_section_are_postable():
    from maya_sawa.services.social.post_text import postable
    with_section = source(DUMP)
    without = source('【結論】中立\n重點：月營收年增 168.82%、毛利率 68.59%。', code='7717')
    blog = {'id': 'blog:x:1', 'productType': 'blog', 'code': 'x', 'revision': 1, 'content': ''}
    assert postable([with_section, without, blog]) == [with_section, blog]


def test_macro_without_a_verdict_first_line_posts_only_the_reader_section():
    """2026-12-15: Instagram got the whole macro note, with version addenda, data-check log and series codes."""
    content = ('總經評論｜第 30 版｜新公布：金融環境指標轉寬鬆\n\n【給讀者】借錢成本沒有回頭，接下來看 12/15 的 PPI。\n\n'
               '結論：維持「中性」。需求端 230.42 億美元。\n\n─── 第 30 版增補（資料檢查 2026-12-15）───\nDGS10 4.86%')
    for platform in ('instagram', 'threads', 'facebook', 'linkedin'):
        ask = '' if platform == 'instagram' else f'\n這篇有幫助嗎？按一下：https://tymultiverse.cc/feedback/{platform}/macro-US.4'
        assert build_post(source(content, 'macro', 'US'), platform) == (
            f'總經評論\n\n借錢成本沒有回頭，接下來看 12/15 的 PPI。\n\n{SITE_LINE}{ask}')
