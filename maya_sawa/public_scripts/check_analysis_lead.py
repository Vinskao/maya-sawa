"""Check an AI analysis before saving it (stdlib only; a routine runs it on its save body).

1. The first 200 characters are taken on their own (Threads accepts 200), so they must say which new report, earnings
   figure or macro number changed or kept the rating. They must not open with the data-cutoff header or with price action
   (price, moving averages, RSI, volume, support/resistance, flows): those are timing and belong after the opening.
2. The 【給讀者】 paragraph is posted on every social channel as it is. It must be understandable to a stranger, differ from
   the previous post, and hold no word about how the text was made (routines/guides/reader-post.md).

    python3 check_analysis_lead.py body.json [--previous previous.json] [--kind stock|macro|futures|crypto]

body.json is the save body {"model", "content", "expectedRevision"}; previous.json is the GET response of the current
analysis. Prints OK (exit 0) or NG with each problem (exit 1); exit 2 when body.json cannot be read. See docs/ANALYSIS_LEAD.md.
"""
import difflib
import json
import re
import sys

LIMIT = 200
RATINGS = ("買", "中立", "賣")
# What counts as new evidence: a report, a company result, or a macro figure.
EVIDENCE = ("報告", "財報", "季報", "營收", "毛利", "營業利益", "獲利", "EPS", "指引", "訂單", "資本支出", "出貨", "產能", "良率", "法說",
            "公告", "新聞稿", "10-Q", "10-K", "8-K", "決算", "月營收", "CPI", "PCE", "PPI", "PMI", "GDP", "利率", "通膨", "失業",
            "非農", "FOMC", "殖利率", "總經", "公布")
# The decision: kept or changed, and from what to what.
STANCE = ("維持", "改變", "上調", "下調", "升級", "降級", "由", "→", "改為", "轉為", "調升", "調降")
# Stock-price and technical action. Product prices ("DRAM 合約價上漲") and records ("營收創新高") are evidence, so they are not listed.
PRICE = (r"股價", r"收盤", r"均線", r"\bMA\s?\d+", r"\bRSI\b", r"成交量", r"量能", r"支撐", r"壓力位", r"K\s?線", r"跌破", r"站上",
         r"回測", r"回檔", r"籌碼", r"買賣超", r"融資", r"借券", r"單日\s?[-+−]?\d", r"\d\s?日\s?[-+−]\d")
HEADER = ("資料截點", "研究期間", "敘事主軸", "單位：")


def opening(content: str) -> str:
    return (content or "")[:LIMIT]


def check_lead(content: str, kind: str = "stock") -> list[str]:
    """Problems with the opening 200 characters (empty list = fine). kind 'macro' skips the rating-line rule."""
    head = opening(content)
    problems: list[str] = []
    lines = [line for line in head.splitlines() if line.strip()]
    if kind != "macro":
        first = lines[0] if lines else ""
        match = re.match(r"【結論】\s*(買|中立|賣)", first)
        if not match:
            problems.append("第一行必須是【結論】買／【結論】中立／【結論】賣之一")
        # The insight is the paragraph right after the rating line (or the rest of that line); a data-cutoff header
        # after it is fine, a header or price action in its place is not.
        body = lines[1] if len(lines) > 1 else (first[match.end():] if match else first)
        stance_text = "\n".join(lines[:2])
    else:  # macro commentary has no rating line: its first 200 characters are the insight
        body = head
        stance_text = head
    headers = [word for word in HEADER if word in body]
    if headers:
        problems.append(f"前 200 字不可放資料截點等標題（出現：{'、'.join(headers)}），標題行移到重點之後")
    prices = []
    for pattern in PRICE:
        found = re.search(pattern, body)
        if found:
            prices.append(found.group(0).strip())
    if prices:
        problems.append(f"前 200 字不可先講股價與技術面（出現：{'、'.join(prices)}），這些是進場時機，放到第二段之後")
    if not any(word in body for word in EVIDENCE):
        problems.append("前 200 字要寫出新證據：哪一份報告、財報或總經數字（缺少報告／財報／總經用語）")
    if not re.search(r"\d", body):
        problems.append("前 200 字的證據要附數字（含期間或日期）")
    if not any(word in stance_text for word in STANCE):
        problems.append("前 200 字要寫明這個證據讓建議「維持」或「改變」（含由舊結論到新結論）")
    return problems


# ---- the 【給讀者】 paragraph ----

READER = re.compile(r"【給讀者】[ \t]*(.*?)(?=\n[ \t]*\n|\n【|\Z)", re.S)   # the same rule as services/social/post_text.py
POSTED = ("stock", "macro")          # only these are posted; futures and crypto analyses have no public paragraph
READER_CHARS = (90, 280)
READER_SENTENCES = (3, 6)
MAX_FIGURES = 2                      # outside the market-size sentence, which may hold two of its own
# Words about how the text was made. A reader sees a company, not our database or its versions.
OWN_WORDS = (r"[這本上前]一?輪", r"本站", r"站內", r"資料庫", r"第\s*\d+\s*版", r"[上前首]一?版", r"版次", r"revision", r"由無分析",
             r"查不到", r"沒有?查到", r"找不到", r"[暫先]不[寫談推]\w?", r"出處", r"可核對", r"補齊資料", r"資料截點", r"尚未整理", r"已整理的", r"三項判斷")
OWN_WORDS_SHOWN = ("這輪", "本站", "站內", "查不到", "暫不寫", "先不談", "出處", "首版")      # the ones the guide names
JARGON = (r"均線", r"(?<!成交)量比", r"籌碼", r"\bMA\s?\d+", r"\bRSI\b", r"箱型")
INDICATOR_CODES = r"\b(?:DGS\d+|DFII\d+|WALCL|RSAFS|ICSA|RRPONTSYD|BAML\w+|[A-Z]{2,}_[A-Z0-9_]+)\b"
CONDITION = ("若", "如果", "要是", "只要", "一旦", "能不能", "能否", "是否", "有沒有", "會不會", "是不是", "高於", "低於", "超過", "跌破", "守住", "守不住", "站穩", "回到")
DATED = r"\d{1,2}/\d{1,2}|\d{1,2}\s*月\s*\d{1,2}\s*日"
MARKET_SIZE = r"市場.*(?:億|兆|規模|市占)"
NOT_FIGURES = (r"\d{4}\s*[/-]\s*\d{1,2}(?:\s*[/-]\s*\d{1,2})?", r"\d{1,2}/\d{1,2}", r"\d{4}\s*年", r"\d{1,2}\s*[到至~～–-]\s*\d{1,2}\s*月",
               r"\d{1,2}\s*月(?:\s*\d{1,2}\s*[日號])?", r"\bQ[1-4]|(?:FY|第)\s*\d+", r"\d+\s*(?:奈米|年期|個交易日|個月|天|週|季|年)",
               r"[A-Za-z][A-Za-z.]*-?\d+\w*", r"\d+(?:\.\d+)?[A-Z]\w*")


def reader_section(content: str) -> str:
    found = READER.search(content or "")
    return found.group(1).strip() if found else ""


def _sentences(text: str, marks: str = "。！？") -> list[str]:
    return [part.strip() for part in re.findall(rf"[^{marks}]+[{marks}]?", text) if part.strip(marks + " \n")]


def figures(text: str) -> list[str]:
    """The different figures a reader has to take in. Dates, periods and product names (GB10, 2 奈米) are not figures."""
    for pattern in NOT_FIGURES:
        text = re.sub(pattern, " ", text)
    return list(dict.fromkeys(re.findall(r"\d[\d,]*(?:\.\d+)?", text)))


def _repeated(text: str, previous: str) -> list[str]:
    """Clauses of `text` that already stood in the previous post, word for word or nearly."""
    bare = lambda part: re.sub(r"[\s，、,；。！？]", "", part)
    before = [bare(part) for part in _sentences(previous, "。！？；")]
    return [part for part in _sentences(text, "。！？；") if len(bare(part)) >= 8
            and any(difflib.SequenceMatcher(None, bare(part), old).ratio() >= 0.9 for old in before)]


def _found(patterns, text: str) -> list[str]:
    return list(dict.fromkeys(hit.group(0) for pattern in patterns for hit in re.finditer(pattern, text)))


def check_reader(content: str, previous: str | None = None, kind: str = "stock") -> list[str]:
    """Problems with the paragraph that is posted (empty list = fine), each with what to do about it."""
    text = reader_section(content)
    if not text:
        return ["沒有【給讀者】段，這份分析不會發到社群：依 routines/guides/reader-post.md 補一段"]
    problems: list[str] = []
    sentences = _sentences(text)
    if not READER_CHARS[0] <= len(text) <= READER_CHARS[1]:
        problems.append(f"【給讀者】{len(text)} 字，要 {READER_CHARS[0]} 到 {READER_CHARS[1]} 字")
    if not READER_SENTENCES[0] <= len(sentences) <= READER_SENTENCES[1]:
        problems.append(f"【給讀者】{len(sentences)} 句，要 {READER_SENTENCES[0]} 到 {READER_SENTENCES[1]} 句，而且中間不可空行")
    first_line = content.strip().split("\n", 1)[0] if kind == "stock" else ""
    if own := _found(OWN_WORDS, first_line + "\n" + text):
        problems.append(f"寫到自己的作業過程（{'、'.join(own)}）：讀者不需要知道，整句刪掉；要記錄就寫在分析內文")
    if jargon := _found(JARGON, text):
        problems.append(f"盤面術語（{'、'.join(jargon)}）改成白話，或刪掉")
    if kind == "macro" and (codes := _found((INDICATOR_CODES,), text)):
        problems.append(f"指標代碼（{'、'.join(codes)}）改寫成中文名稱")
    size = [sentence for sentence in sentences if re.search(MARKET_SIZE, sentence)]
    main, market = figures("".join(s for s in sentences if s not in size)), figures("".join(size))
    if len(main) > MAX_FIGURES:
        problems.append(f"有 {len(main)} 個數字（{'、'.join(main)}），最多 {MAX_FIGURES} 個：留下支撐結論的，其他改用文字（多三成、將近翻倍）")
    if len(market) > MAX_FIGURES:
        problems.append(f"市場規模那一句有 {len(market)} 個數字（{'、'.join(market)}），只留市場多大和公司占多少")
    if kind == "stock" and not re.search(DATED, text):
        problems.append("沒有日期：寫出支撐結論的那個事件是哪一天（例 12/16）、公司說了什麼")
    if sentences and not any(word in sentences[-1] for word in CONDITION):
        problems.append("最後一句只說接下來看什麼，沒說看到什麼結果會讓看法更穩或改變（用「若…就…」「能不能…」寫出來）")
    before = reader_section(previous or "")
    if before:
        repeated = _repeated(text, before)
        old_opening = _sentences(before, "。！？；")[0]
        if repeated and repeated[0] == _sentences(text, "。！？；")[0] and _repeated(repeated[0], old_opening):
            problems.append(f"開頭和上一篇貼文一樣（{repeated[0][:30]}）：換一個開頭")
        if len(repeated) >= 2:
            problems.append(f"有 {len(repeated)} 句和上一篇貼文一樣（{'／'.join(part[:16] for part in repeated)}）：同一群讀者昨天看過了，換一個角度寫")
    return problems


def _read_content(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        raw = handle.read()
    try:
        data = json.loads(raw)
        if isinstance(data, dict) and "analysis" in data:   # the GET response of the current analysis; null before the first version
            data = data["analysis"] or {}
        return data.get("content") or "" if isinstance(data, dict) else raw
    except ValueError:
        return raw


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):  # Chinese output must survive a legacy console code page (Windows)
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    options = {"--kind": "stock", "--previous": ""}
    paths = []
    args = iter(argv)
    for arg in args:
        if arg in options:
            options[arg] = next(args, options[arg])
        else:
            paths.append(arg)
    kind = options["--kind"]
    if not paths:
        print("usage: check_analysis_lead.py body.json [--previous previous.json] [--kind stock|macro|futures|crypto]")
        return 2
    try:
        content = _read_content(paths[0])
    except OSError as error:
        print(f"cannot read {paths[0]}: {type(error).__name__}")
        return 2
    previous = ""
    if options["--previous"]:
        try:
            previous = _read_content(options["--previous"])
        except OSError as error:
            print(f"（讀不到上一版 {options['--previous']}：{type(error).__name__}，這次不比對重複）")
    problems = check_lead(content, kind)
    reader_problems = check_reader(content, previous, kind) if kind in POSTED else []
    if not problems and not reader_problems:
        print(f"OK: 前 {LIMIT} 字有新證據、數字與建議；開頭是：{opening(content)[:60]!r}…")
        if kind in POSTED:
            print(f"會發出去的文字：{reader_section(content)}")
        return 0
    if problems:
        print("NG: 前 200 字需要重寫")
        for problem in problems:
            print(f"- {problem}")
        print(f"目前前 {LIMIT} 字：{opening(content)!r}")
    if reader_problems:
        print("NG: 【給讀者】需要重寫（這一段會原樣發到社群，收不回來）")
        for problem in reader_problems:
            print(f"- {problem}")
        print(f"目前這一段：{reader_section(content)}")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
