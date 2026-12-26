"""Skill articles are written by an agent from private notes: adult content and secrets must never reach the blog."""
from maya_sawa.services.blog_safety import findings


def test_clean_engineering_text_passes():
    text = '## 問題\nRabbitMQ consumer 在 ack 前 commit。Use `kubectl get pods` and set the token via a Secret.\n'
    assert findings(text) == []


def test_adult_terms_are_flagged_in_chinese_and_english():
    assert 'adult' in findings('這個模組讓角色穿衣時也顯示陰毛')
    assert 'adult' in findings('An NSFW body replacer')
    assert 'adult' in findings('調教場景觸發')


def test_english_words_need_word_boundaries():
    assert findings('Essex sextant analysis') == []
    assert 'adult' in findings('a sex scene mod')


def test_secrets_are_flagged_but_placeholders_are_not():
    assert 'secret:github-token' in findings('push with ghp_' + 'a' * 36)
    assert 'secret:jwt' in findings('Bearer eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N')
    assert 'secret:private-key' in findings('-----BEGIN OPENSSH PRIVATE KEY-----')
    assert 'secret:assignment' in findings('RABBITMQ_PASSWORD=made-up-value-1')
    assert findings('RABBITMQ_PASSWORD=<from-secret>') == []
    assert findings('password: ${DB_PASSWORD}') == []
    assert 'secret:telegram-bot' in findings('123456789:AAH' + 'x' * 32)


def test_personal_data_is_flagged():
    assert 'private:email' in findings('寄到 someone@gmail.com')
    assert 'private:internal-ip' in findings('operator 機 10.0.0.69')
    assert findings('see https://tymultiverse.cc/work and noreply@anthropic.com') == []
