# Social publishing (Facebook Page, Instagram, Threads, LinkedIn)

Maya Sawa itself posts every new public AI analysis revision to the Birch Investments Facebook Page, Instagram and
Threads. No ChatGPT task or Metricool is involved: the post text is the analysis verbatim, so no model is needed.
This replaces the ChatGPT/Metricool flow in [BIRCH_THREADS_PUBLISHING.md](BIRCH_THREADS_PUBLISHING.md), whose
Metricool connector could only schedule posts and never return a verified post URL.

LINE is separate because it charges per friend reached: one weekly digest and automatic replies, see
[LINE_OFFICIAL_ACCOUNT.md](LINE_OFFICIAL_ACCOUNT.md).

## What gets posted, when

- **When:** as soon as an analysis is saved (2026-11-02; was Wed/Fri/Sun 21:30). `market_ai_analysis_db.save` calls its
  listeners after commit; `runner.on_analysis_saved` fires `RunTrigger`, which waits 30 s so a batch of saves goes out
  in one run, and never runs two passes at once. A catch-up sweep every 10 minutes retries `queued`/`failed` posts. Only the
  current revision of each analysis is posted; older revisions saved in between are `superseded`.
- **Blog articles (2026-11-30):** new `/work` articles are a second source, posted once each with square flowchart cards; see [BLOG_SOCIAL_PUBLISHING.md](BLOG_SOCIAL_PUBLISHING.md).
- **Services (2026-12-24):** one post a day about one standalone entry of the site, a third source; see [SERVICE_PROMOTION.md](SERVICE_PROMOTION.md).
- **Sources:** the current `stock` analyses and `macro:US`, exactly what `/dashboard/analysis/{code}` serves
  publicly (`services/social/sources.py`). Never holdings, costs or private reports.
- **Coverage (2026-11-02):** every run takes the **latest** revision of every stock analysis and `macro:US` and makes
  sure it is published on every configured channel. Anything not yet posted, including analyses older than the first
  run, is queued and sent until all are out. There is no baseline skip any more.
- **Pacing:** analyses saved since the previous run go out at once (20 s between posts). Older unposted analyses
  (backlog, e.g. 27 at roll-out) go out **one analysis per 10 minutes** on every channel, so the account is not flagged
  as spam; never-tried backlog first, then retries of failed posts. The catch-up sweep runs every 10 minutes.
  `GET /social/status` returns `coverage` (per latest analysis, the state on each channel, `missing` if not queued yet)
  and `complete` (all published).
- **Text** (`services/social/post_text.py`): the analysis's reader section. Macro gets the title
  「總經評論｜所有個股分析共用」. Stock captions include the code and company name on the first line. Over the limit
  (Threads 500, Instagram 2,200, Facebook none) the front is kept, cut at a sentence or line end, and
  「更多請至我的網站：https://tymultiverse.cc/」 is appended unless the kept text already links the site.
  On Threads, Facebook and LinkedIn a last line asks for one press of feedback, only when nothing has to be cut for it
  ([FEEDBACK.md](FEEDBACK.md)).
- **Image on every platform (2026-11-02):** every post carries the same summary card (1080×1350, black, as in the owner's
  reference image): ticker + name, `DATA AS OF`, verdict (e.g. 買（維持）), the three tags, the close, `tymultiverse.cc`.
  The fields are read from the analysis text by `card.parse_card` (`【結論】`/`結論：`, `資料截點：本站`, `M/D 收 X（±Y%）`);
  the company name comes from the public research record, then falls back to the legacy analysis header.
  Stock covers omit the 「（新建）」 verdict suffix and the research revision note.
  missing fields stay empty and the card still renders. Facebook gets a photo post (`/photos`, text as caption),
  A macro verdict is a whole sentence: verdict and tags wrap inside the margins (`card.fit_lines`, no line starts with closing
  punctuation) and push the rest down; text past the space left is cut with `…` (2026-12-12).
  Instagram a single image, Threads an `IMAGE` post. The card is served publicly at
  `/maya-sawa/market/publishing/cards/{stock|macro}/{code}/{revision}.png` (current revision only, else 404).
- **Research diagrams as extra images (2026-11-02):** a stock's current `research` record holds Mermaid flowcharts (supply
  chain, technology). `diagram.mermaid_sources` walks the whole JSON and takes every string that is a flowchart, so no
  field names are assumed (25 stocks x 2 = 50 diagrams today; the ETF record has none). `parse_flowchart` reads the subset the
  records use (nodes in `[ ] ( ) { }`, `-->` `-.->` `==>` with `|labels|`, subgraphs with or without an id, nodes defined
  inline in edges), `to_dot` converts it, Graphviz `dot` lays it out (installed in the Dockerfile), and Pillow puts it on
  a 1080x1350 card with a heading. The pictures are public at
  `/maya-sawa/market/publishing/diagrams/{code}/{research_revision}/{n}.png` (current revision only, else 404).
  `runner.image_urls` returns card + diagrams: Facebook posts several photos in one post (unpublished uploads attached to
  one `/feed` post, max 10), Instagram and Threads post a carousel (IG max 10, Threads max 20), LinkedIn several images.
  Macro has no research record, so it gets the card alone. If the research lookup fails the post still goes out with the card.
  Instagram crops all carousel images to the first one's ratio, which is why every image is 1080x1350.
- **Order and pacing:** oldest revision first, Facebook → Instagram → Threads, 20 seconds between posts.

## Never posting twice

Table `maya_sawa_social_post` has one row per (revision, platform):

| State | Meaning | Next |
|---|---|---|
| `queued` | waiting | claimed atomically on the next run |
| `publishing` | claimed, request in flight | → `pending_review` if stuck 30 min |
| `published` | live; `post_id` and `url` stored | never touched again |
| `failed` | failed **before** the final publish call, nothing is live | retried on every run until it is posted; one Telegram alert after 3 failures |
| `pending_review` | final publish call timed out / 5xx / crashed: the post **may** be live | never resent; Telegram alert; check the platform by hand |
| `superseded` | a newer revision replaced it before it went out | the newer revision is posted instead |

An expired or revoked token (Graph error 190/102) puts the post back in `queued` without spending an attempt, pauses
only that platform for the run, and sends one Telegram alert per episode. Posts resume on the next run after the
credential is fixed.

## Owner endpoints

- `GET /maya-sawa/market/publishing/social/status`: `enabled`, which platforms are configured, the cursor, and every
  row. Requires the `manage-users` role.
- `POST /maya-sawa/market/publishing/social/run`: run once now (only when enabled). Same role.

## Credentials (Jenkins Secret text → K8s Secret `social-publish`, all optional)

| Jenkins credential ID | Value |
|---|---|
| `SOCIAL_PUBLISH_ENABLED` | `true` to start the scheduler |
| `META_PAGE_ACCESS_TOKEN` | a long-lived **user** token (with `pages_show_list`, `pages_manage_posts`, `pages_read_engagement`, `instagram_basic`, `instagram_content_publish`) **or** a Page token. A user token is swapped each run for the Birch Investments Page's own token via `/me/accounts` (2026-11-02: Jenkins held a user token and Facebook/Instagram were silently skipped). The user token expires after ~60 days; a Page token taken from it does not |
| `THREADS_ACCESS_TOKEN` | long-lived (60-day) Threads token from the app's Threads *User Token Generator*; used once as the seed |
| `META_PAGE_ID`, `INSTAGRAM_USER_ID`, `THREADS_USER_ID` | optional overrides; by default each run looks them up from the tokens (`/me` with the Page token returns the Page and its linked `instagram_business_account`; Threads `/me` returns the user id) |

Instagram is "configured" only when the Page has a linked Instagram professional account. When a run finds the Page
token but no linked Instagram, it sends one Telegram message (not one per run) saying Instagram is being skipped and how
to link it; the message re-arms once the link exists. Revisions that went out while Instagram was skipped are not
back-filled to Instagram later. A failed Page lookup (expired token, network) is *not* reported as a missing link.
A platform without its ids/token is skipped. Threads tokens are refreshed weekly by the server and the refreshed
token is kept in `maya_sawa_social_state` (Postgres), so the Jenkins value only seeds it. Never put tokens in Git,
prompts or screenshots.

### Getting the ids and tokens (owner, once)

1. developers.facebook.com → Create app (Business). Add the use cases for Pages management, Instagram API with
   Facebook Login, and the Threads API. Development mode is enough because you are the app admin; no App Review is
   needed for your own Page and accounts.
2. Instagram must be a professional (Business/Creator) account linked to the Birch Investments Page.
3. Facebook/Instagram: in Graph API Explorer, get a user token with `pages_show_list`, `pages_read_engagement`,
   `pages_manage_posts`, `instagram_basic`, `instagram_content_publish`; exchange it for a long-lived user token
   (`/oauth/access_token?grant_type=fb_exchange_token`); `GET /me/accounts` returns the Page id and Page token;
   `GET /{page-id}?fields=instagram_business_account` returns the Instagram user id.
4. Threads: add `birch_investments` as a Threads tester and accept the invite in Threads settings; authorize with
   `threads_basic`, `threads_content_publish`; exchange for a long-lived token (`grant_type=th_exchange_token`);
   `GET https://graph.threads.net/v1.0/me?fields=id,username` returns the user id.
5. Save the six values as Jenkins Secret text credentials, then rebuild maya-sawa. Check
   `/social/status`; the first scheduled run (or `POST /social/run`) records the baseline.

## LinkedIn (personal profile, added 2026-11-02)

`services/social/linkedin.py` posts as the owner's own profile through "Share on LinkedIn" (`w_member_social`, self-serve;
`POST /v2/ugcPosts`, images via `/v2/assets?action=registerUpload`). The post is the analysis text (limit 3,000) with the
same summary card. Posting as a company Page would need the Community Management API (LinkedIn review), not done.

| Jenkins credential ID | Value |
|---|---|
| `LINKEDIN_ACCESS_TOKEN` | OAuth token with `w_member_social` (+ `openid profile` to look up the member). **Expires in ~60 days, no refresh token for self-serve apps: re-authorize about every two months** |
| `LINKEDIN_PERSON_URN` | optional, `urn:li:person:<id>`; otherwise looked up from `/v2/userinfo` |

Setup (owner): developers.linkedin.com → Create app (needs a LinkedIn Company Page association, which cannot be changed
later, an app logo, and acceptance of LinkedIn's terms) → Products: add *Share on LinkedIn* and *Sign In with LinkedIn
using OpenID Connect* → Auth tab: generate a token with scopes `openid profile w_member_social` → save as the Jenkins
Secret text above and rebuild. A 401 puts the post back in `queued` and sends one Telegram alert, like the other channels.

## Tests (diagrams)

`tests/social/test_social_diagram.py` parses all 50 real diagrams (`tests/fixtures/research_diagrams.json`, public data); its
rendering test needs Graphviz and is skipped on machines without it (it runs in a Docker image with `dot`).

## Tests

`poetry run python -m pytest tests/social/test_social_post_text.py tests/social/test_social_card.py tests/social/test_social_meta.py tests/social/test_social_runner.py tests/social/test_social_api.py -q`

Trigger tests: `test_a_new_analysis_revision_triggers_one_coalesced_run`, `test_a_failing_run_does_not_stop_later_triggers`,
`test_saving_an_analysis_notifies_listeners_only_for_a_new_revision`.

The Meta responses in `tests/fixtures/meta_responses.json` follow Meta's documentation. Replace them with trimmed live
captures (no tokens) after the first real run.

## 架構圖

```mermaid
flowchart LR
    subgraph Source["資料來源（公開）"]
        A[("market_ai_analysis<br/>個股分析 + macro:US")]
        N[("research<br/>公司名稱")]
    end
    subgraph Maya["maya-sawa（FastAPI，K8s）"]
        W["market_ai_analysis_db.save<br/>新 revision commit 後"] -->|"listener"| G["RunTrigger<br/>30 秒合併、不重疊"]
        S["catch-up sweep<br/>每 10 分鐘（補發一篇＋重試）"] --> G
        G --> R["runner.run_once"]
        R -->|"cursor 之後有更新的 revision"| O[("maya_sawa_social_post<br/>outbox：每 revision × 平台一列")]
        O -->|"claim（原子）"| P["post_text<br/>各平台字數規則"]
        P --> M["meta.py<br/>Graph / Threads client"]
        C["/cards/{kind}/{code}/{rev}.png<br/>公開文字卡"] -.IG 抓圖.-> M
        F["補上公司名稱"] --> C
        F --> P
        R -->|"授權失效 / 結果不明 / IG 未連結"| T["Telegram 通知（每情況一次）"]
    end
    A --> R
    N --> F
    M --> FB["Facebook 粉專 /feed"]
    M --> IG["Instagram media → media_publish"]
    M --> TH["Threads threads → threads_publish"]
    J["Jenkins credentials<br/>→ K8s Secret social-publish"] -.token.-> Maya
```

### 單一貼文的狀態機

```mermaid
stateDiagram-v2
    [*] --> queued: 新 revision
    queued --> publishing: claim
    publishing --> published: 成功（存 post_id / url）
    publishing --> failed: 最終發布前失敗（每輪重試直到成功，3 次後通知一次）
    failed --> queued: 下一輪重試
    publishing --> queued: 授權失效（不扣次數，只暫停該平台）
    publishing --> pending_review: 最終發布逾時 / 5xx / 崩潰（可能已發出，絕不重送）
    queued --> superseded: 有更新的 revision
    published --> [*]
```

## 開發方法（這次串接 FB / IG / Threads 的做法，之後同類串接照做）

1. **先寫「不重發」的規則，再寫程式。** 外部平台沒有冪等鍵，所以先定義狀態（上表）與「結果不明就不重送」，再寫 `outbox.py`。重發比漏發糟。
2. **測試先行，外部服務一律注入。** `meta.py` 的 client、`runner.run_once` 的 `sources / current / publishers / notify / pause` 都由參數傳入，測試不連網；每個狀態轉換、每種錯誤（190/102、逾時、5xx）各一個測試（`tests/test_social_*.py`）。
3. **回應 fixture 先照官方文件，真實發過後換成實測。** `tests/fixtures/meta_responses.json`（去掉 token）。
4. **憑證走 Jenkins Secret text → K8s Secret，全部選填。** 沒設就略過該平台；id（Page、IG、Threads user）由 token 反查，少填兩個值。Threads 長效 token 由伺服器每週續期、存資料庫。
5. **先上線「只記基準線」再開始發。** 第一次排程只記 cursor，確認狀態端點與通知都正常後，下一輪才真的發。
6. **平台限制寫成可測的純函式。** 字數上限、截斷位置、IG 文字卡尺寸都在 `post_text.py` / `card.py`，不寫在排程裡。
7. **失敗要通知、且只通知一次。** 授權失效、結果不明、IG 未連結都發 Telegram，用 outbox 的 `alerted:*` 鍵去重，情況恢復後重新武裝。
8. **觸發改成事件驅動（2026-11-02）。** 不再靠 GPT 排程，所以改為分析一存檔就發：DB 層只提供 listener 清單（不 import 社群模組），runner 啟用時才註冊；listener 出錯不影響存檔；`RunTrigger` 先寫測試（合併、失敗後仍可再觸發）。保留每 10 分鐘 sweep 補重試；積壓的舊分析每 10 分鐘只發一篇（擔心 Threads 判定 spam，由使用者選擇）。
9. **覆蓋率取代基準線（2026-11-02）。** 需求改為「每個標的與總經的最新一篇都要發過」，所以拿掉第一次只記基準線的設計，每輪以全部最新 revision 為準補齊；`coverage()` 先寫測試，再接到 status。
10. **Token 類型不要假設。** 線上發現存的是 user token；先用真實錯誤回應（#100 nonexisting field）寫失敗測試，再讓 `discover_page` 兩種都吃。
11. **文件與架構圖同一個 commit。** 見工作區 `AGENTS.md`「新流程／架構要畫圖並記錄方法」。
12. **封面與貼文共用公開研究紀錄的公司名稱（2026-12-12）。** 兩條入口都透過 `sources.with_company_name` 讀取同代號的公開研究紀錄。沒有名稱時沿用舊版分析標頭，兩處都缺少名稱時顯示代號。以 2313 華通的版型重現問題，再測封面移除建檔註記、貼文標頭補上公司名稱及 PNG 路由取用研究紀錄。用 `poetry run python -m pytest tests/social -q` 驗證，測試不觸發外部發文。

## 2026-11-12：Meta 封鎖 API 與 Facebook 貼文位置

- **症狀**：11/2 23:40 之後，Facebook、Instagram、Threads 都沒有新貼文，只剩 LinkedIn 正常。
- **原因**：Graph 與 Threads 的 `/me` 都回 `400 code 200「API access blocked」`。token 沒過期，是 Meta 封鎖了 app 的 API 權限。
- **為什麼拖了十天**：查詢帳號失敗只記 log，不通知。
- **改法**：
  - 查詢帳號失敗時，每次中斷發一則 Telegram（`notify_owner(channel, 'lookup')`）。查詢成功後清掉旗標，下次中斷會再通知。
  - Facebook 單張圖原本走 `/photos`，貼文會進粉專「相片」而不是「貼文」。現在改成和多圖相同：先上傳不公開的照片，再用 `/feed` 加 `attached_media` 發一則貼文。

## 2026-12-03：貼文改發「給讀者」段，不再貼整份分析

IG 貼文被指品質太低：以前貼文是分析原文，原文後半是價格、均線、籌碼、期貨的數字紀錄，沒有人看得懂為什麼重要。
現在 `post_text.reader_text` 只發兩樣：第一行 `【結論】` 加分析自己寫的 `【給讀者】` 段（白話 3–5 句：發生什麼、為什麼重要、接下來看什麼）。
沒有 `【給讀者】` 段的分析只發 `【結論】` 與 `重點：` 兩行，不再貼數字紀錄；沒有 `【結論】` 第一行的文字照舊整段發。所有平台一致，並附網站連結。
文字不經模型，是排程寫分析時一併寫好（規則只有一份：`routines/guides/reader-post.md`，存檔前由 `check_analysis_lead.py` 檢查，見 `ANALYSIS_LEAD.md`）。已發布的貼文不會重發。

**補充（同日，以 7717 為例）：** 沒有 `【給讀者】` 段的分析，退回兩行也還是 `重點：` 的術語與數字（7717 首版就是這樣），所以改成「不發」：
`post_text.postable` 在 `runner.run_now` 把這類分析濾掉，等排程下一次重寫出 `【給讀者】` 段才排入。
代價：新規則上線到各檔下次被重寫之間，這些檔不會有新貼文，`/social/status` 的 coverage 也不列它們。

## 2026-12-03：沒有研究報告的個股不發，排進「等報告」佇列

個股分析要發文，除了要有 `【給讀者】` 段，**還要至少有一份公開、已就緒的研究報告有提到這個代碼**（`market_reports_db.report_codes()`）。總經與部落格文章不需要。

```mermaid
flowchart TD
  Run[每輪發文 runner.sources] --> Check{個股有報告主張？}
  Check -- 有且有給讀者段 --> Post[排入發文佇列]
  Check -- 沒有報告 --> Wait[(maya_sawa_social_report_wait<br/>state=open)]
  Finder[報告尋找 routine<br/>routines/report-finder.md] -->|GET social/reports-wanted| Wait
  Finder -->|PUT .../candidates 官方文件連結| Wait
  Wait --> Owner[擁有者上傳報告 → 主張萃取與審核]
  Owner --> Covered[該代碼有報告主張]
  Covered -->|下一輪 wait_sync 轉 done| Post
```

- 佇列是 `maya_sawa_social_report_wait`（代碼、首次與最近一次出現、候選文件 JSON）。每輪 `wait_sync` 寫入缺報告的個股，並把已有報告的轉成 `done`。
- 兩個 agent key 端點：`GET /market/publishing/social/reports-wanted`（等待清單）與 `PUT .../reports-wanted/{code}/candidates`（寫入候選連結：只收 https、去重、每檔最多 5 筆）。
- **限制：** 報告上傳只有擁有者能做（PDF 上傳流程），所以尋找員只能「提議連結」，不能自己上傳。要全自動，得另外做後端抓取官方 PDF 的功能（要防 SSRF 與檔案來源驗證）。
- 排程（雲端 routine）還沒建立；提示在 `routines/report-finder.md`。

## 2026-12-15：總經貼文只發給讀者看的部分

總經分析沒有【結論】第一行，之前整份原文（版本增補、資料檢查紀錄、指標代碼）照貼。現在有【給讀者】段就只發「總經評論」加該段與網站連結；圖卡只印結論那一句。已發出的貼文不會自動修改。

```mermaid
flowchart LR
  A[總經分析全文] --> B[貼文：給讀者段＋網站連結]
  A --> C[圖卡：結論第一句]
```
