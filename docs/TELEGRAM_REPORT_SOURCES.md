# Telegram and YouTube as view sources (analysis, 2026-10-27)

Status (2026-10-27): **implemented without a login, for `t.me/ieobserve` and `t.me/Gooaye`** (`services/telegram_posts.py`,
tests `tests/market/reports/test_telegram_posts.py`). The MTProto analysis below stays as the fallback if the public preview ever stops
working or a private channel is needed.

## What is recorded (implemented)

- **Source:** the public preview `https://t.me/s/<channel>` needs no account, no API key and no session secret. It lists
  about 20 posts per page with the exact UTC time, and `?before=<id>` pages back through older posts. A trimmed real page of
  each channel is the test fixture.
- **What the channels contain:** neither posts broker PDFs. `ieobserve` writes short earnings commentary (Micron, SpaceX,
  Tesla) with a chart image and Patreon links; `Gooaye` announces podcast episodes and sells products. So each post with
  at least 15 characters of text is recorded; photo-only posts are skipped, and images are not downloaded.
- **How:** one library report per post (no PDF), `publisher` = the channel's display name, `published_at` = the post's
  Taipei date, `source_url` = `https://t.me/<channel>/<id>`, deduplicated by channel and post id. **Public**, with the
  source named (the owner decided 2026-10-27 that naming the source is enough). They are kept out of the PDF report list
  (`uploaded_by = telegram-collector`) so the list is not flooded. The claim-extraction routine (20:30 daily) tags stocks
  in them; their claims reach the target timeline as views that name the channel and link to the post (`sourceUrl`).
- **History and schedule:** the first run reads each channel's whole history (one request a second, about 100 pages for
  ieobserve); a run cut short resumes below the oldest recorded post; after that the backend reads one page a day (first
  pass 2 minutes after start). Posts from the last 14 days are queued for claim extraction at once; older ones wait in a
  backlog (`status = backlog`) that is released 30 a day, newest first, so the routine, which reads every pending report
  in one go, is not flooded.
- **Dates:** every report and view shows the day it was recorded in the database; a report without a publication date is
  marked as such ("發布日未填 · 入庫 <date>"), and timeline views fall back to the recording day (`dateKind: recorded`).
- **Note:** Gooaye's posts are mostly podcast announcements and ads, so expect few claims from it.

## Which Telegram API

| | Bot API | Telegram API (MTProto, a user-account client) |
|---|---|---|
| Read someone else's channel | No: a bot only gets a channel's posts after the channel adds it as an admin | Yes: history of any public channel the account can see |
| Download attached PDFs | Only in channels the bot is in | Yes |
| Needs | Bot token | `api_id`/`api_hash` from my.telegram.org and a one-time login with a phone code, which yields a session |
| Libraries | HTTP | Telethon / Pyrogram (Python), TDLib |

For channels we do not run, only MTProto works. `t.me/s/<channel>` (public web preview, no login) shows recent text
posts as HTML but not reliably the files; usable for text-only posts.

## Risks

- **Account:** Telegram's API terms forbid abuse such as flooding; fast polling triggers `FLOOD_WAIT` and heavy
  automated use can restrict the account. Use a secondary account and poll each channel every 15–30 minutes.
- **The session is a credential:** it logs in as the account. It lives only in a Jenkins credential / k8s Secret, never
  in the repo or logs (same rule as the IB login and the agent key). The first login needs a phone code, done locally.
- **Copyright:** broker reports are licensed to the broker's clients; channels often forward them without permission.
  Telegram PDFs are stored **private**; only facts (broker, date, rating, target) and a short reasoning in our own words
  are public, with attribution. Public analyses still use public reports only. Owner decision pending.
- **Not every channel posts broker reports.** Gooaye is a commentator's channel (opinions, not broker research); its
  posts would be "views" with the channel as publisher, not broker targets. Check each channel's content first.

## Design (when implemented)

1. Collector `services/telegram_reports.py` (Telethon): allow-listed channels, the last message id read per channel,
   read-only.
2. PDFs go to the report library (`market_reports`, private by default; sha256 drops reposts), with a new
   `source_kind`/`source_url` (`https://t.me/<channel>/<id>`). The claim-extraction routine extracts claims.
3. Text posts with an explicit broker, number and date become target rows (`source=telegram`).
4. Fixtures: a text post, a PDF post, the same PDF in two channels, a post without numbers, UTC timestamps,
   `FLOOD_WAIT`.

## Already done: views on the target timeline (2026-10-27)

- Target rows (`maya_sawa_market_price_target`) gained `thesis` (the broker's reasoning, max 300 characters) and
  `report_id` (the library report it came from). The Taiwan routine writes `thesis` for every news-sourced target.
- `GET /market/dashboard/targets/{code}` returns `views`: public report claims about the stock (codes `2330`, or
  `LITE-US` and `LITE` overseas), dated by publication or the claim's data date, newest first. Private reports never
  appear. If the report library is down, targets still load with `views: []`.
- The Targets tab draws views as diamonds under the chart (red tailwind, green headwind). Clicking a broker's dot or
  table row shows that call's reasoning, its source, and the claims from the same report (by `reportId`, else the same
  publisher on the same day). All views are listed below the broker table.
- Tests: `tests/market/test_market_price_targets.py`; frontend `tests/market/priceTargets.test.ts`.

## YouTube transcripts (analysis, 2026-10-27; not implemented)

Asked for: Bloomberg Technology (youtube.com/c/BloombergTech) interviews as dated views.

- **Listing videos is easy:** each channel has an RSS feed, `https://www.youtube.com/feeds/videos.xml?channel_id=<id>`
  (no key, latest ~15 uploads). Alternatively the YouTube Data API v3 (`playlistItems` of the uploads playlist) with an
  API key and the free daily quota.
- **Transcripts are the hard part:** the official `captions.download` only works for videos you are allowed to edit,
  so it cannot read a third party's captions. Libraries such as `youtube-transcript-api` read the captions the web
  player loads; they are unofficial, can break, and YouTube often blocks requests from cloud-provider IPs (our OKE
  nodes), so a collector may have to run from the owner's machine like the IB gateway. Not yet tested here.
- **Fallback:** download the audio and transcribe it (Whisper). This needs the OpenAI quota, which is currently used up,
  and downloading may conflict with YouTube's terms. Not recommended.
- **Copyright:** transcripts are the publisher's text. Store them private; publish only short claims in our own words
  with the speaker, date and a timestamped link (`watch?v=<id>&t=<seconds>s`).
- **Fit with what exists:** a video becomes a private library "report" (`source_kind=youtube`, publisher = channel,
  speaker in the claim, `published_at` = upload date), with transcript minutes in place of pages. The claim-extraction
  routine tags codes (`LITE-US`, `2330`), and the views then appear on the target timeline with no new UI. One gap:
  `list_claims` serves public reports only, so private-source views need a decision (publish the extracted claims,
  or add a "public claim from a private source" flag).

## Status of the target timeline (2026-10-27 check)

- Yahoo collection works for US per-broker actions (LITE 352, META 526) and consensus (3081, 6857, ...).
- Bug fixed 2026-10-27: stocks held only as stock futures (2330 via QFFK6, 3008, 3017, 3105, 3324) were skipped, so they
  had no consensus. The collector now follows `underlyingCode`.
- The Taiwan routine's run on 2026-10-26 searched only the two Japanese stocks and wrote no targets, because it skipped
  §7 together with §3 for stocks without a new trading day. Its prompt now runs §7 for every TW/JP/KR stock.

## 2026-10-28：新增 TechNews 與 Bloomberg 頻道

`CHANNELS` 現在是 `ieobserve`、`Gooaye`、`technews_tw`（TechNews 科技新報）、`bloomberg`。兩個新頻道都有公開的網頁預覽，不需要登入，
流程與前兩個完全相同（每則貼文一份報告、最新 10 則列在研究報告清單、舊貼文每天分批萃取主張）。

- **TechNews** 多半是「熱門精選」的標題彙整，每則 200–250 字，可萃取的主張以產業新聞（記憶體、AI 伺服器、半導體）為主。
- **Bloomberg** 是英文新聞標題與摘要（約 150–400 字）；貼文內容會存進資料庫供主張萃取使用，網站只顯示主張與原貼文連結，不顯示全文。
- 每多一個頻道，歷史貼文就多一批待萃取（排程用 Opus 額度）：新頻道的舊貼文同樣每天最多放行 30 則（各頻道最新 10 則優先）。

## 2026-10-28：TechNews 的連結會點進去，全文存進資料庫

TechNews 的貼文是標題彙整，每個標題接一條 `pse.is` 短網址。對設定 `follow_links` 的頻道（目前只有 `technews_tw`），收集器會：

1. 跟著短網址到文章頁（`services/web_articles.py`）；只允許 `technews.tw`（含子網域），短網址只認 `pse.is`，轉址到其他網站就放棄；每秒一個請求，
   使用收集器自己的 User-Agent（不偽裝成瀏覽器）。TechNews 的 `robots.txt` 對 `GPTBot`、`ClaudeBot`、`anthropic-ai` 等 AI 爬蟲是封鎖的，
   對一般 User-Agent 開放文章頁；這個做法是擁有者明確選擇（個人、非商用研究）。
2. 取出標題、日期（來自網址 `/YYYY/MM/DD/`）與內文段落，濾掉廣告、分享與贊助的樣板文字，內文少於 100 字就不算文章。
3. 每篇文章存成**一份獨立的報告**（像那份 PDF 報告：標題、出版者「TechNews 科技新報」、發布日、全文、原文連結），進入主張萃取佇列。
   貼文本身只當索引（狀態 `digest`，不列出、不萃取），避免標題被重複萃取。連結都讀不到時，貼文退回成標題報告。
4. 同一篇文章被多則貼文引用只存一份（以文章網址去重）。

網站只顯示主張與「查看原文」連結，不顯示全文。這些文章沒有做向量化（語意搜尋用的 embedding），主張萃取不需要它。

**範圍限制。** 為避免第一次收集把多年歷史丟進萃取佇列，`technews_tw` 只讀最近 30 天、`bloomberg` 最近 60 天（`CHANNEL_SETTINGS`）。
Bloomberg 的連結不跟（付費牆，且貼文本身就是標題與摘要）。

## 2026-11-02：MacroMicro 財經M平方（RSS，不是 /quickie 頁面）

**為什麼是 RSS。** `https://www.macromicro.me/quickie` 與 `/blog/...` 頁面被 Cloudflare 機器人挑戰擋下（HTTP 403、
`cf-mitigated: challenge`，2026-11-02 實測）。收集器不嘗試繞過驗證。`https://www.macromicro.me/feed` 是開放的 RSS
（`robots.txt` 只禁 `/user/*`、`/shared_chart*`、`/api/keepalive`），目前 10 則（行情快報、MM 一週盤前、創辦人撰文），
每則有 600–2200 字摘要。**限制：** 只有摘要沒有全文；我無法確認它涵蓋了 `/quickie` 頁面上的所有內容。

```mermaid
flowchart TD
    Daily[Telegram 收集器每日一輪] --> Pass1[Telegram 四個頻道]
    Daily --> Feed[GET macromicro.me/feed<br/>誠實的 User-Agent，不跟轉址]
    Feed -->|403 挑戰頁／連線失敗| Err[回報 error 或 unreadable，不影響其他來源]
    Feed -->|RSS| Parse[parse_feed：標題、連結、guid、+0800 發布時間、摘要]
    Parse --> Skip{摘要 ≥ 100 字？}
    Skip -->|否| Skipped[skipped]
    Skip -->|是| Save[save_extracted：公開報告<br/>出版者 MacroMicro 財經M平方，附原文連結]
    Save -->|14 天內| Pending[claims_pending]
    Save -->|更早| Backlog[backlog，每天放行]
    Pending --> Routine[每日 20:30 主張萃取排程]
    Backlog --> Routine
    Routine --> Claims[主張與「查看原文」連結顯示在網站]
```

- 以 feed 的 `guid` 去重（`sha256("macromicro:"+guid)`），每天讀一次，重跑不會重複入庫。
- 併入 `TelegramPostCollector.collect_now`（同一個每日流程），失敗只在回傳寫 `error`／`unreadable`。
- 網站只顯示主張與原文連結，不顯示摘要全文（同 TechNews／Bloomberg）。MacroMicro 的付費內容未被讀取。

### 開發方法

1. 先實測來源：`/quickie` 403（挑戰頁）→ 不繞過；找公開入口，`/feed` 回 200 且 `robots.txt` 不禁止。
2. 存一份真實回應當範例檔 `tests/fixtures/macromicro_feed.xml`（3 則、內文截短、保留真實的 `&amp;amp;` 雙重跳脫），
   邊界案例用小段 XML 造：挑戰頁、空字串、缺日期／缺連結／壞日期、短到沒內容的項目、舊項目進 backlog。
3. 先寫失敗測試（模組不存在），再實作 `services/macromicro_feed.py`；抓取（`fetch_feed`）與解析、入庫分開，測試不連網。
4. 併入既有每日流程而不是另開排程，主張萃取排程不需要改。
5. 用真實線上 feed 手動解析一次驗證（10 則、無殘留 `&amp;`）；部署後看 `GET /market/reports/collector`
   是否出現 `MacroMicro 財經M平方`，隔天 20:30 後確認 `claims_pending` 轉為 `ready`。
6. 下次接新的公開來源：先確認 robots 與是否有挑戰頁；有挑戰就找 RSS／官方 API，沒有就不接，並把限制寫進文件。

測試：`poetry run python -m pytest tests/market/reports/test_macromicro_feed.py tests/market/reports/test_telegram_posts.py -q`（27 passed）。
已知缺口：部署後的真實入庫與隔日萃取尚未驗證；前端報告清單是否正確顯示新出版者尚未檢查。

## 擁有者指定的官方來源（2026-12-03）

`services/trusted_sources.py` 的 `SOURCES` 登記了擁有者指定、每天自動抓取的官方文件（目前：OpenAI 後量子密碼聯合聲明、NIST IR 8547、NIST 後量子密碼專案頁）。
- 每筆是固定的 https 網址加自己的允許網域；轉址只能落在允許網域，不接受請求或網頁內容裡的網址。新增來源 = 改程式加測試，清單本身就是信任決定。
- 與 Telegram 收集同一個每日流程（`collect_now`）。文字先過 `report_security` 的指令注入篩檢（命中就隔離、不存），再以公開報告存入（`status=claims_pending`，上傳者 `trusted-sources`），之後走既有的主張萃取與審核。
- 網頁以可讀文字的雜湊判斷有沒有變（選單與腳本不算）；內容變了就是新的一份報告，沒變就視為已存在。PDF 以檔案內容判斷。
- 不抓 X／推特貼文（登入牆、無法驗證原文）與媒體轉述；那些只當線索。
