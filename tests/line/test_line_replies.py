from maya_sawa.services.line import replies

NAMES = {"2330": "台積電", "3017": "奇鋐", "AVGO-US": "博通", "6857-JP": "愛德萬測試", "2308": ""}


def read(kind, code):
    if kind == "macro":
        return {"productType": "macro", "code": "US", "revision": 3, "updatedAt": "2030-06-07T20:00:00+00:00", "content": "總經評論\n\n【給讀者】殖利率上升。\n\n細節"}
    return {"productType": "stock", "code": code, "name": NAMES[code], "revision": 1, "updatedAt": "2030-06-07T20:00:00+00:00",
            "content": "【結論】買（維持）\n重點\n\n【給讀者】營收成長。\n\n【本輪更新】收 2000 外資 -9,502 張"}


def test_codes_and_names_find_the_company_in_any_usual_spelling():
    for asked, code in (("2330", "2330"), (" ２３３０ ", "2330"), ("台積電", "2330"), ("avgo", "AVGO-US"), ("AVGO-US", "AVGO-US"),
                        ("6857", "6857-JP"), ("請問奇鋐現在怎麼看", "3017"), ("2330 可以嗎", "2330"), ("2308台達電", "2308")):
        assert replies.find_code(asked, NAMES) == code, asked
    for asked in ("台積電跟奇鋐比", "早安", "", "12330"):
        assert replies.find_code(asked, NAMES) is None, asked


def test_the_reply_is_the_reader_text_with_its_date_a_link_and_no_raw_data():
    text = replies.answer("台積電", lambda: NAMES, read)[0]
    for part in ("2330 台積電", "【結論】買（維持）", "營收成長。", "2030-06-08", "stocks/?stock=2330\n", "不是投資建議"):
        assert part in text
    assert "9,502" not in text


def test_an_analysis_without_a_plain_section_gives_the_conclusion_only():
    old = {**read("stock", "2330"), "content": "【結論】買（維持）\n重點：本站報告 5c069e62 擷取"}
    text = replies.answer("2330", lambda: NAMES, lambda kind, code: old)[0]
    assert "【結論】買（維持）" in text and "5c069e62" not in text and "stocks/?stock=2330" in text


def test_macro_help_and_uncovered_codes():
    assert "殖利率上升。" in replies.answer("總經", lambda: NAMES, read)[0]
    assert replies.answer("怎麼用", lambda: NAMES, read)[0] == replies.HELP
    assert "還沒有「9999」" in replies.answer("9999", lambda: NAMES, read)[0]
    assert replies.answer("我想問一下你們的服務內容", lambda: NAMES, read)[0] == replies.HELP


def test_a_reply_says_what_it_was_about_so_it_can_be_judged():
    assert replies.answer("台積電", lambda: NAMES, read)[1] == ("stock", "2330@1") and replies.answer("總經", lambda: NAMES, read)[1] == ("macro", "US@3")
    for asked in ("怎麼用", "9999", "早安"):
        assert replies.answer(asked, lambda: NAMES, read)[1] is None


def test_every_reply_offers_to_share_the_account_card_with_friends():
    from maya_sawa.services.line.client import text_message
    buttons = [row["action"] for row in text_message("x", replies.CHOICES)["quickReply"]["items"]]
    assert buttons[0] == {"type": "message", "label": "今日精讀", "text": "今日精讀"}
    assert buttons[-1] == {"type": "uri", "label": "分享給好友", "uri": "https://line.me/R/nv/recommendOA/%40432zqufw"}
