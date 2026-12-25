from maya_sawa.services.daily_maya_editorial import holding_disclosures, number_recitals, review_price_language


def test_rejects_stock_price_level_anywhere_not_financial_data():
    assert review_price_language('財報顯示營收年增 20%。目前股價為 120 元。')
    assert not review_price_language('財報顯示營收年增 20%，DRAM 合約價為 120 美元。')


def test_price_movement_cannot_be_cause_but_can_be_effect():
    assert review_price_language('因為股價大跌，所以公司前景變差。')
    assert review_price_language('股價大跌，因此下調投資判斷。')
    assert not review_price_language('因財報低於預期，今天股價大跌。')


def test_unattributed_price_movement_is_flagged_for_review():
    assert review_price_language('市場消息。今天股價大漲。')


def test_rejects_common_stock_quote_without_copula():
    assert review_price_language('台積電目前股價 120 元。')
    assert review_price_language('收盤價：1,200 元。')


def test_price_quote_allowed_when_relevant_financial_cause_is_present():
    assert not review_price_language('因財報超越預期，台積電目前股價 120 元。')


def test_event_cause_may_include_price_level_and_percentage():
    assert not review_price_language('因財報不如預期，蘋果股價下跌 10%，收於 120 元。')


def test_raw_moving_average_quote_dump_is_flagged():
    assert review_price_language('10/28 收 2,425（+1.04%），5 日 +0.2%、20 日 -3.0%；高於 5 日線 2,407，低於 10 日線 2,430。')


# Two real paragraphs about the same company: what listeners complained about, and what was approved after the rule.
RECITED_1206 = ('第三季營收年增百分之一百八十二點五九，每股盈餘年增百分之四百六十七點五九，毛利率百分之五十八點五六，年增十四點九二個百分點，'
                '十月營收年增百分之一百八十二點九六。要留意的是存貨天數比上一季增加二十四點一五天，來到一百三十六點六二天。')
DIGESTED_1224 = ('基本面仍支持高速傳輸需求擴張，十一月營收是去年同期的三倍左右，毛利率接近六成。要防的是存貨，上一季存貨週轉天數多了二十四天左右，'
                 '如果貨越堆越久，毛利率又下滑，這個判斷才會動搖。')


def test_a_paragraph_that_recites_decimals_is_reported_with_its_position_and_the_numbers():
    """2026-12-25: every ChatGPT draft of 12-20 to 12-24 was rejected for this, always after the run had ended."""
    problems = number_recitals('今天的問題很簡單。\n\n' + RECITED_1206)
    assert len(problems) == 1
    assert '第 2 段' in problems[0] and '百分之一百八十二點五九' in problems[0] and '取整' in problems[0]


def test_digested_numbers_dates_and_clock_times_are_not_a_recital():
    assert number_recitals(DIGESTED_1224) == []
    assert number_recitals('十點三十分開會，十一點零五分散會，下午一點三十分開記者會，兩點十分收盤，三點二十分公布。') == []
    # Up to three decimals in one paragraph were approved since the rule of 2026-12-08.
    assert number_recitals('殖利率是五點零二，實質利率是二點八七，利差是三點五七。') == []


def test_a_reading_never_says_which_shares_are_holdings():
    """2026-12-25: visitors may know only the three largest holdings; 29 of 49 readings had named others."""
    for said in ('甲公司是持股，股價漲勢跟大盤差不多。', '接著看持股，今天是全面急彈。', '其他持股方面，乙公司昨天也爆量大漲。', '丙公司不是持股。',
                 '個股這邊，持有的標的裡，今天要驗證的是丁公司。', '## 個股：其他持股', '回到台股持股，利率壓力並沒有平均落在每一檔身上。'):
        assert len(holding_disclosures(said)) == 1, said
    # Chip data uses the same word.
    for chips in ('四百張以上大戶持股週增一點七一。', '外資持股比率二十日增一個百分點。', '戊公司十一月有內部人持股增加，但可能包含員工認股。',
                  '董事與經理人合計持股，分別增加約兩成。', '實質利率越高代表持有股票的機會成本越高。', '這些持股變化都不能直接說成買進。'):
        assert holding_disclosures(chips) == [], chips
