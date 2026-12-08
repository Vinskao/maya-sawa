from datetime import date

from maya_sawa.services.market_presenters import PRESENTERS, add_fillers, presenter_for_day

TEXT = '台積電今天上漲。外資連三天買超。營收年增三成。毛利率維持高檔。法說會在下週。成交量放大。'


def test_chin_gets_shy_fillers_and_is_deterministic():
    out = add_fillers(TEXT, PRESENTERS['chin'])
    assert out != TEXT
    assert any(word in out for word in PRESENTERS['chin']['fillers']['lead'])
    assert out == add_fillers(TEXT, PRESENTERS['chin'])
    # Facts are untouched: removing fillers gives the sentences back.
    for sentence in TEXT.split('。')[:-1]:
        assert sentence in out


def test_presenters_sound_different():
    assert add_fillers(TEXT, PRESENTERS['chin']) != add_fillers(TEXT, PRESENTERS['uiobbeci'])


def test_duo_uses_uiobbeci_and_japanese_uses_maya():
    duo = presenter_for_day(date(2026, 12, 8))  # Tuesday
    assert duo['id'] == 'duo'
    assert any(w in add_fillers(TEXT, duo) for w in PRESENTERS['uiobbeci']['fillers']['lead'])
    ja = 'TSMCが上昇しました。外国人が買い越しました。売上は三割増えました。利益率は高いです。来週は説明会です。'
    out = add_fillers(ja, duo, 'ja')
    assert any(w in out for w in PRESENTERS['maya']['fillers']['lead'])


def test_numbers_and_short_text_left_alone():
    assert add_fillers('', PRESENTERS['chin']) == ''
    assert add_fillers('上漲 3.5%。', PRESENTERS['chin']).count('3.5%') == 1
