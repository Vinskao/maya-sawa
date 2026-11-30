# 部落格文章自動發社群與技能文章（2026-11-30）

## 做什麼

- `/work` 每篇 2026-11-30 之後發布的新文章，自動發到 Facebook 粉專、Instagram、Threads、LinkedIn，每個平台各一次。
- 貼文圖片是文章裡的 Mermaid 流程圖，畫成 1080×1080 正方形卡片；超過 5 個框的圖自動拆成多張（最多 10 張）。文章沒有可畫的流程圖時，改用標題卡。
- 每篇文章至少要有一張流程圖（`flowchart TD`），框和箭頭文字 16 字以內，手機才看得清楚。前端「存入並發布」與 agent 寫入都會檢查。
- 一個共用技能（`ty-multiverse-skills`）對應一篇 `skill-<技能名>` 文章。寫入前一律經過內容過濾：色情或成人內容、金鑰、內網位址、個人 email 任何一項命中就拒絕。

## 架構

```mermaid
flowchart TD
  S["技能定稿"] --> W["Agent 改寫成文章"]
  W --> F{"內容過濾<br/>與流程圖檢查"}
  F -->|命中| W
  F -->|通過| B["blog 發布"]
  E["編輯器發布"] --> B
  B --> Q["社群佇列"]
  Q --> C["正方形流程圖卡"]
  C --> P["FB IG Threads LinkedIn"]
```

## 狀態存哪裡

| 問題 | 存放處 |
|---|---|
| 有沒有新文章、發到哪些平台了 | `maya_sawa_social_post`，一列一個（`blog:{slug}:1`, 平台），狀態機與分析貼文相同（見 `SOCIAL_PUBLISHING.md`）。revision 固定為 1，所以改文章不會重發。 |
| 哪個技能寫過文章、對應哪一版技能 | `ty-multiverse-skills/ARTICLE_LEDGER.json`（技能名 → slug、技能 commit、發布時間、狀態） |
| 文章內容與版本 | 既有 `blog_article_state`／`blog_article_revisions` |

`/maya-sawa/market/publishing/social/status` 的 `coverage` 也會列出 `blog:*` 來源。

## 程式位置

- `services/social/blog_social.py`：從 Markdown 取出 flowchart、轉成社群來源、貼文文字（標題＋描述＋全文連結）、正方形卡片、手機可讀性檢查。
- `services/social/diagram.py`：`render_diagram_card(..., size, brand)`，分析貼文仍是 1080×1350。
- `services/social/runner.py`：`run_now` 把 `blog_sources()` 併進來源；`image_urls` 對 blog 改走卡片網址。blog 儲存不可用時只略過 blog，不影響分析貼文。
- `api/blog.py`：`GET /blog/social/cards/{slug}/{n}.png`（公開，只限已發布文章）、`POST /blog/agent/skill-article`（`X-Market-Agent-Key`，只能寫 `skill-*`）。
- `services/skill_article.py`：兩條寫入路徑共用的檢查與發布。
- `services/blog_safety.py`：內容過濾。回應只列類別（`adult`、`secret:*`、`private:*`），不回顯命中的文字。
- `tools/skill_article.py`：本機 session 沒有 agent key，從 stdin 在 pod 內發布：
  `ssh oke-node 'kubectl exec -i deploy/maya-sawa -- python -m maya_sawa.tools.skill_article' < article.md`
- 前端：`src/scripts/work/writingGuide.ts`（規範與 `auditArticle`）、`src/scripts/work/markdown.ts`（```mermaid 轉成 `<pre class="mermaid">`）、文章頁載入 `MermaidLoader`。

## 設定

- `BLOG_SOCIAL_SINCE`（預設 `2026-11-30T00:00:00+08:00`）：只發這個時間之後的 `publishDate`，舊文章不補發。
- `BLOG_SOCIAL_CARD_BASE_URL`（預設 `https://tymultiverse.cc/maya-sawa/blog/social/cards`）。
- 需要 `BLOG_ENABLED=true` 與 `SOCIAL_PUBLISH_ENABLED=true`；平台憑證沿用 `social-publish` Secret。

## 開發方法

1. **先定狀態存哪**：沿用既有 outbox，而不是新表。blog 只是另一種來源，id 格式 `kind:code:revision` 不變，所以既有的防重複、重試、告警、`pending_review` 全部直接適用。
2. **revision 固定 1**：分析是「每個新版本都要發」，文章是「每篇發一次」。用固定 revision 表達，不改狀態機。
3. **先寫測試**：`tests/social/test_blog_social.py`（來源、截止時間、文字長度、卡片網址、手機檢查）、`tests/blog/test_blog_safety.py`（中英文成人用語、字邊界、金鑰與 placeholder、email／內網 IP）、`tests/blog/test_blog_skill_agent.py`（key、slug 範圍、建立後更新、流程圖必填、拒絕不回顯、公開卡片、pod 工具）。
4. **兩道防線**：撰寫的 agent 依技能 `skill-to-article` 自行刪除敏感內容；伺服器的過濾器是最後防線，任何命中都拒絕，不自動刪改。
5. **驗證**：部署後 `GET /maya-sawa/blog/social/cards/<slug>/0.png` 看圖；`social/status` 看 `blog:<slug>:1` 在四個平台都 `published`。

## 限制

- Graphviz 只支援 flowchart 子集（節點、`-->`、標籤、subgraph）；sequenceDiagram 等其他圖不會變成社群圖片。
- 過濾器是關鍵字與樣式比對，擋不住改寫過的隱晦內容，所以撰寫端的刪改仍是主要防線。
- 文章若在發布後才補上流程圖，已發出的貼文不會更新。
