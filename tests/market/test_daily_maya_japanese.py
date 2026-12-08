import json

import pytest

from maya_sawa.services.daily_maya_japanese import translate_daily_script


@pytest.mark.parametrize('result', [
    None, '{"title":"中文標題","content":"今天台灣市場表現平穩。"}',
    '{"title":"台湾市場","content":"# 見出し\n台湾市場についてお話しします。"}',
    '{"title":"台湾市場","content":"今日は。"}',
])
def test_translation_rejects_missing_mixed_format_or_truncated_output(result):
    with pytest.raises(ValueError):
        translate_daily_script('台灣市場', '今天我們先談台灣市場，接著說明產業與公司的營運狀況。',
                               lambda _: result)


def test_translation_accepts_a_japanese_title_and_full_spoken_script():
    content = '台湾市場を確認します。次に、業界と各社の業績についてお話しします。'
    def provider(prompt):
        assert '今天先談台灣市場' in prompt
        return json.dumps({'title': '台湾市場と企業業績', 'content': content}, ensure_ascii=False)

    assert translate_daily_script('台灣市場', '今天先談台灣市場，接著說明產業與公司的營運狀況。',
                                  provider) == ('台湾市場と企業業績', content)
