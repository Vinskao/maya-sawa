from maya_sawa.services.premarket_podcast import scripts


def test_dual_script_keeps_dates_and_numbers_but_uses_spoken_punctuation():
    reading, spoken = scripts(
        ["道瓊 12/02 收 51,257.32，+321.99（+0.63%），本週 +0.95%",
         "費城半導體 12/02 收 9,626.80，-256.39（-2.59%）",
         "VIX 12/03 收 21.66，+3.28（+17.85%）"],
        [{"label": "美國初領失業金", "time": "12/03 21:30"}],
        "12/02",
    )
    assert "費城半導體跌 2.59%" in reading
    assert "費城半導體跌百分之2.59" in spoken
    assert "21點30分" in spoken
    assert "VIX" not in spoken
    assert "/" not in spoken


def test_invalid_optional_news_does_not_enter_either_script():
    _, spoken = scripts([], [], "", "亞馬遜雲端發表新晶片。")
    assert "亞馬遜雲端發表新晶片" in spoken
    assert scripts([], [], "", "https://example.com") == ("", "")


def test_episode_reserves_budget_before_speech_and_falls_back_to_text(monkeypatch):
    from types import SimpleNamespace
    from maya_sawa.services.premarket_podcast import send_episode
    from maya_sawa.services import market_audio_worker
    from datetime import date

    monkeypatch.setattr(market_audio_worker, "audio_autogen_is_configured", lambda: True)
    monkeypatch.setenv("NEWS_DIGEST_PODCAST_ENABLED", "true")
    monkeypatch.setenv("MARKET_AUDIO_MONTHLY_CHARACTER_LIMIT", "100000")
    calls = []
    provider = SimpleNamespace(
        billable_characters=len,
        synthesize=lambda *a, **kw: (calls.append("speech") or b"audio", "audio/mpeg", "voice"),
    )
    database = SimpleNamespace(reserve_monthly_characters=lambda *a: calls.append("budget"))
    result = send_episode(
        "news", "美股盤前", "閱讀版", spoken="美股盤前。", day=date(2026, 12, 4),
        provider=provider, database=database,
        upload=lambda *a: calls.append("upload") or {"sent": False},
        send_text=lambda *a: calls.append("text") or {"sent": True},
    )
    assert result["sent"]
    assert calls == ["budget", "speech", "upload", "text"]


def test_weekday_scheduler_delivers_matching_reading_and_spoken_versions(monkeypatch):
    import asyncio
    from datetime import date, datetime, timezone
    from maya_sawa.services import news_digest, premarket_podcast

    async def facts(client, session, *, before):
        assert session == "us" and before == date(2026, 12, 3)
        return ["道瓊 12/02 收 51,257.32，+321.99（+0.63%）"], []

    def deliver(store, session, day, title, body, *, send):
        assert session == "us"
        return send("news", title, body)["sent"]

    def send(kind, title, body, *, spoken, day):
        assert "12/3（台北）" in title
        assert "道瓊漲 0.63%" in body
        assert "道瓊上漲百分之0.63" in spoken
        return {"sent": True}

    monkeypatch.setenv("NEWS_DIGEST_PODCAST_ENABLED", "true")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(news_digest, "market_facts", facts)
    monkeypatch.setattr(news_digest, "load_events", lambda now: [])
    monkeypatch.setattr(news_digest, "deliver", deliver)
    monkeypatch.setattr(premarket_podcast, "send_episode", send)
    now = datetime(2026, 12, 3, 13, tzinfo=timezone.utc)
    assert asyncio.run(news_digest.run_session(None, "us", date(2026, 12, 3), now, None))
