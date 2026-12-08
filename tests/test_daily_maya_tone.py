import pytest

from maya_sawa.services.daily_maya_tone import add_presenter_tone, only_insertions

SCRIPT = '今天先講總經，淨流動性小幅回升。台積電十一月營收年增百分之三十，毛利率維持高檔。'


def test_insertions_kept_and_prompt_has_sheet_personality_and_style():
    seen = {}

    def generate(prompt):
        seen['p'] = prompt
        return '嗯，今天先講總經，淨流動性小幅回升喔。那個，台積電十一月營收年增百分之三十，毛利率維持高檔呢。'

    out = add_presenter_tone(SCRIPT, '陳子晴', '話不多、容易害羞', '輕聲說話', generate)
    assert out.startswith('嗯，')
    assert '請加大約3處' in seen['p'] and '後面一定要接中文逗號' in seen['p']
    assert '話不多、容易害羞' in seen['p'] and '輕聲說話' in seen['p'] and SCRIPT in seen['p']


@pytest.mark.parametrize('bad', [
    '今天先講總經，淨流動性小幅回升。台積電十一月營收年增百分之四十，毛利率維持高檔。',  # changed a number
    '今天先講總經。',  # dropped content
    '嗯～今天先講總經，淨流動性小幅回升。台積電十一月營收年增百分之三十，毛利率維持高檔。',  # punctuation not readable
    SCRIPT + '嗯' * 2000,  # far too much added
])
def test_changed_or_unreadable_output_falls_back_to_original(bad):
    assert add_presenter_tone(SCRIPT, '陳子晴', 'p', 's', lambda _: bad) == SCRIPT


def test_ai_failure_falls_back_to_original():
    def boom(_):
        raise RuntimeError('quota')
    assert add_presenter_tone(SCRIPT, '陳子晴', 'p', 's', boom) == SCRIPT


def test_only_insertions():
    assert only_insertions('abc', 'xaybzc')
    assert not only_insertions('abc', 'acb')
    assert only_insertions('好。 先看', '好喔。嗯，先看')
