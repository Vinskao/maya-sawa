"""Owner 2026-12-14: every Gemini text call uses 2.5 Flash-Lite; only another Lite may stand in."""
from maya_sawa.api import ai_visibility
from maya_sawa.core.config.config import Config
from maya_sawa.services import gemini_models, news_digest

MODEL, SPARE = "gemini-2.5-flash-lite", "gemini-flash-lite-latest"


def test_every_caller_starts_with_2_5_flash_lite_and_has_only_a_lite_spare():
    assert (gemini_models.MODEL, gemini_models.SPARE) == (MODEL, SPARE)
    assert news_digest.GEMINI_MODEL == ai_visibility.GEMINI_MODEL == Config.QA_GEMINI_MODEL == MODEL
    assert news_digest.GEMINI_FALLBACK_MODELS == (SPARE,)


def test_the_search_probe_moves_to_the_spare_when_the_model_is_gone(monkeypatch):
    urls = []

    def post(url, **kwargs):
        urls.append(url)
        code = 404 if MODEL in url else 200
        return type("R", (), {"status_code": code, "json": lambda self: {"ok": code}})()

    monkeypatch.setattr(ai_visibility.httpx, "post", post)
    assert ai_visibility.ask_gemini("k", "key") == {"ok": 200}
    assert [MODEL in urls[0], SPARE in urls[1]] == [True, True]
