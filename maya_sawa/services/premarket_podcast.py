"""Separate Telegram premarket episode using the daily show's speech provider and budget."""
import logging
import os
import re

from .daily_maya_speech import prepare_spoken_transcript

logger = logging.getLogger(__name__)
NAMES = {
    "道瓊": "道瓊",
    "標普 500": "標普五百",
    "那斯達克": "那斯達克",
    "費城半導體": "費城半導體",
    "台積電 ADR": "台積電在美國掛牌的存託憑證",
}
MOVE = re.compile(r"^(.+?) (\d{2}/\d{2}) 收 [\d,.]+，[+-][\d,.]+（([+-]\d+\.\d+)%）")
CLOCK = re.compile(r"^(\d{2})/(\d{2}) (\d{2}):(\d{2})$")


def scripts(lines, events, close_day, news="", flow=None):
    moves = {}
    for line in lines:
        match = MOVE.match(line)
        if match and match[1] in NAMES and match[2] == close_day:
            moves[match[1]] = float(match[3])

    reading, spoken = [], []
    if moves:
        month, day = map(int, close_day.split("/"))
        reading.append(f"美東 {month}/{day} 收盤\n" + "，".join(
            f"{label}{'漲' if pct > 0 else '跌'} {abs(pct):.2f}%" if pct else f"{label}持平"
            for label, pct in moves.items()
        ) + "。")
        spoken.append(f"先看美東{month}月{day}日收盤。")
        spoken.append("，".join(
            f"{NAMES[label]}{'上漲' if pct > 0 else '跌'}百分之{abs(pct):.2f}" if pct else f"{NAMES[label]}持平"
            for label, pct in moves.items()
        ) + "。")
    reading_events, spoken_events = [], []
    for event in events[:3]:
        clock = CLOCK.fullmatch(event["time"])
        if not clock or not re.fullmatch(r"[\u3400-\u9fffA-Za-z0-9 ]{2,50}", event["label"]):
            continue
        month, day, hour, minute = map(int, clock.groups())
        reading_events.append(f"{month}/{day} {hour:02}:{minute:02} {event['label']}")
        label = {"美國 CPI": "美國消費者物價指數", "美國 PPI": "美國生產者物價指數",
                 "美國 FOMC 利率決策": "聯準會利率決議"}.get(event["label"], event["label"])
        clock_phrase = f"{hour}點" + (f"{minute}分" if minute else "整")
        spoken_events.append(f"{month}月{day}日{clock_phrase}公布{label}。")
    if reading_events:
        reading.append("接下來的數據（台北時間）\n" + "\n".join(reading_events))
        spoken.append("接下來看台北時間。" + "".join(spoken_events))
    if flow:
        reading.append(flow[0])
        spoken.append(flow[1])
    if news:
        try:
            news = prepare_spoken_transcript(news)
        except ValueError:
            news = ""
        if news and len(news) <= 170 and news.endswith("。"):
            reading.append("市場消息\n" + news)
            spoken.append("消息方面。" + news)
    return "\n\n".join(reading), prepare_spoken_transcript("這裡是美股盤前重點。" + "".join(spoken)) if reading else ""


def send_episode(kind, title, body, *, spoken, day, provider=None, database=None, upload=None, send_text=None):
    from . import telegram_notify
    from .market_audio_worker import audio_autogen_is_configured
    from .daily_maya_cast import owners_apply
    from .market_presenters import PRESENTERS, presenter_for_day

    send_text = send_text or telegram_notify.send
    if spoken and os.getenv("NEWS_DIGEST_PODCAST_ENABLED") == "true" and audio_autogen_is_configured():
        try:
            from .azure_speech_rest import AzureSpeechRestProvider

            provider = provider or AzureSpeechRestProvider()
            if database is None:
                from ..main import market_audio_db
                database = market_audio_db
            upload = upload or telegram_notify.send_audio
            text = prepare_spoken_transcript(spoken)
            database.reserve_monthly_characters(
                provider.billable_characters(text), int(os.environ["MARKET_AUDIO_MONTHLY_CHARACTER_LIMIT"])
            )
            # The market before the open is Maya's field since the researchers split the work (2026-12-24).
            presenter = PRESENTERS['maya'] if owners_apply(day) else presenter_for_day(day)
            audio, mime, _ = provider.synthesize(text, voice=presenter["voice"])
            if audio and mime == "audio/mpeg" and upload(title, body, audio).get("sent"):
                return {"sent": True}
        except Exception as exc:
            logger.warning("Premarket podcast unavailable: %s", type(exc).__name__)
    return send_text(kind, title, body)
