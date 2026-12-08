from datetime import date

from maya_sawa.services.daily_maya_japanese import translate_daily_script
from maya_sawa.services.market_presenters import presenter_style


def test_chin_day_gives_her_style_and_maya_japanese():
    style = presenter_style(date(2026, 12, 7))  # Monday
    assert style['chinese']['name'] == '陳子晴'
    assert '害羞' in style['chinese']['speechStyle']
    assert style['japanese']['name'] == 'Maya'
    assert style['japanese']['speechStyle']


def test_duo_day_chinese_is_uiobbeci_and_thursday_has_no_japanese():
    assert presenter_style(date(2026, 12, 8))['chinese']['name'] == 'Uiobbeci'
    assert presenter_style(date(2026, 12, 10))['japanese'] is None


def test_translator_prompt_carries_japanese_style():
    seen = {}

    def generate(prompt):
        seen['prompt'] = prompt
        return '{"title":"テスト","content":"' + 'ええ、株価が上がりました。' * 10 + '"}'

    translate_daily_script('標題', '股價上漲了。' * 10, generate, 'ふむを使う')
    assert 'ふむを使う' in seen['prompt']
