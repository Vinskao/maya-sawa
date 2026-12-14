"""Chat wording and settings come from the sheet's chatConfig tab; the JSON files are only the defaults."""
import pytest
from sqlalchemy import create_engine

from maya_sawa.core.config import chat_settings
from maya_sawa.core.config.config_manager import config_manager
from maya_sawa.databases.chat_config_db import ChatConfigDatabase


@pytest.fixture(autouse=True)
def store(monkeypatch):
    db = ChatConfigDatabase(create_engine("sqlite://"))
    monkeypatch.setattr(chat_settings, "_database", lambda: db)
    chat_settings.refresh()
    yield db
    chat_settings.refresh()


def test_sheet_values_override_the_files_and_blank_keeps_the_default():
    default = config_manager.rules["GENDER_RULES"]
    saved = chat_settings.save({"rules.POWER_RULES": "新的語氣", "rules.GENDER_RULES": "  ",
                                "constants.LLM_CONFIG.TEMPERATURE": "0.3", "messages.BUSY": "晚點再來"})
    assert saved == {"saved": 3, "rejected": []}
    assert config_manager.rules["POWER_RULES"] == "新的語氣" and config_manager.rules["GENDER_RULES"] == default
    assert config_manager.get_constant("LLM_CONFIG")["TEMPERATURE"] == 0.3
    assert chat_settings.message("BUSY") == "晚點再來" and chat_settings.message("BUSY_EN")


def test_a_value_that_would_break_the_chat_is_rejected():
    result = chat_settings.save({"prompts.CHAT_PROMPT_TEMPLATE": "你是 {who}", "constants.LLM_CONFIG.MAX_TOKENS": "很多",
                                 "rules.NO_SUCH_KEY": "x", "prompts.CHAT_PROMPT_TEMPLATE_X": "y"})
    assert result["saved"] == 0 and len(result["rejected"]) == 4


def test_a_save_replaces_the_previous_sheet_content():
    chat_settings.save({"messages.BUSY": "a"})
    chat_settings.save({})
    assert chat_settings.message("BUSY").startswith("Maya")


def test_daily_limits_and_refusals_follow_the_sheet():
    from maya_sawa.core.services import qa_daily_quota

    chat_settings.save({"settings.DAILY_LIMIT_STANDARD": "5", "messages.DAILY_LIMIT": "{limit} 次用完"})
    assert qa_daily_quota._limit_for({}) == 5
    assert qa_daily_quota.refusal_answer("daily_limit", "chinese", 5) == "5 次用完"


def test_the_sheet_can_read_every_key_with_its_current_value():
    chat_settings.save({"messages.BUSY": "晚點再來"})
    rows = {row["key"]: row["value"] for row in chat_settings.current()}
    assert rows["messages.BUSY"] == "晚點再來" and rows["rules.POWER_RULES"]
    assert rows["constants.LLM_CONFIG.TEMPERATURE"] == "0.7" and rows["settings.DAILY_LIMIT_STANDARD"] == ""
