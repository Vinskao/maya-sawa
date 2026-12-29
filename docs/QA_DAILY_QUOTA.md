# Maya 問答：Gemini Flash 與每日額度（2026-12-10）

聊天視窗 `POST /maya-sawa/qa/query`（含頁面分析）改用付費 Gemini key 的最便宜模型。

## 模型
- `QAChain` 透過 `qa_llm_kwargs()` 決定：`QA_LLM_PROVIDER=gemini`（預設）且有 `GEMINI_API_KEY` → `ChatOpenAI` 指向 Gemini 的 OpenAI 相容端點（`GEMINI_OPENAI_BASE_URL`），模型 `QA_GEMINI_MODEL`（預設 `gemini-2.5-flash-lite`）。2026-12-14 使用者指定所有 Gemini 文字呼叫固定用 2.5 Flash-Lite（`services/gemini_models.py`）；它呼叫失敗時只退到 `gemini-flash-lite-latest`，不再用一般 Flash。
- 沒有 key 或設 `QA_LLM_PROVIDER=openai` → 回到 `constants.json` 的 OpenAI 模型。
- 文章搜尋的 embedding 改用 Gemini `gemini-embedding-001`（最便宜的 Gemini embedding，截成 1536 維沿用 vector(1536) 欄位，`maya_sawa/services/embedding_service.py`）。舊的 OpenAI 向量在不同空間，部署後要重算一次文章、人物、報告的 embedding；重算前搜尋找不到文章，Maya 仍會回答。

## 每日額度（`core/services/qa_daily_quota.py`）
```mermaid
flowchart TD
  Q[POST /qa/query] --> R[每分鐘限流 enforce_qa_rate_limit]
  R --> T{有效 Keycloak token?}
  T -- 否 --> G[回「需要先登入」，不呼叫模型]
  T -- 是 --> B{全站今日額度還有?}
  B -- 否 --> Z[回「全站額度用完」，不呼叫模型]
  B -- 是 --> U{preferred_username 在 QA_UNLIMITED_USERNAMES?}
  U -- chiaki --> A[呼叫 Gemini]
  U -- 否 --> P{有特殊角色?}
  P -- 否 --> S[每日 3 次 QA_DAILY_LIMIT_STANDARD]
  P -- manage-users/checker --> M[每日 30 次 QA_DAILY_LIMIT_PRIVILEGED]
  S --> C{今日次數超過?}
  M --> C
  C -- 是 --> L[回「今天額度用完」]
  C -- 否 --> A
```
- 計數 key：`qa_daily:{sub}:{YYYY-MM-DD 台北}`，存 Redis（2 天過期），Redis 掛掉退回程序記憶體。
- 被擋時回 HTTP 200 + `quota: {reason: login_required|daily_limit|site_limit|too_long, limit}` 與中英文柔性文案，前端不用改就能顯示；不存對話。
- 每次嘗試都計數（含模型後來失敗的），避免重試刷額度。

- 個人題數之外還有全站每日總上限（2026-12-30），連不限題數的帳號也算在內：[GEMINI_BUDGET.md](GEMINI_BUDGET.md)。用完時 `reason` 是 `site_limit`；單題超過 2,000 字是 `too_long`，兩者都不扣個人題數。

## 使用者身分與角色關係（2026-12-11）
- `QA_USER_CHARACTERS`（`登入:角色`，逗號分隔）：`tianyikao@gmail.com:Wavo`。這個帳號登入時，每個 AI 角色都把使用者當成 Wavo 本人，帶入 Wavo 的資料與彼此關係。帳號也列在 `QA_UNLIMITED_USERNAMES`，和 chiaki 一樣不限次數。
- 每次提問把 AI 角色、使用者對應的角色、問題裡提到的角色（最多 6 人）兩兩查公開 `GET /tymb/people/relationships/{name}`（快取 5 分鐘），雙向寫進提示；查不到就略過，不影響回答。程式在 `maya_sawa/people/relationship_context.py`，用 contextvar 只套在這一次請求。
- 角色資料加入稱號 `title`；拿掉 email（不再給模型，避免被問出來）。`trait`、`description` 沒有進：`trait` 在後端刻意 write-only，`description` 沒存進資料庫，兩者都是成人內容，要用需另開只限擁有者的內部端點。

```mermaid
flowchart LR
  J[Keycloak token] --> U{QA_USER_CHARACTERS 有對應?}
  U -- 是 --> W[使用者＝Wavo，帶 Wavo 資料]
  U -- 否 --> N[一般訪客]
  W --> R[查關係 API：AI 角色、Wavo、問題裡的角色]
  N --> R
  R --> P[前綴到每個模型提示]
```

## 開發方法
先寫 `tests/api/test_qa_daily_quota.py`（訪客、一般 3 次、特權較高、chiaki 無限、Gemini 設定）再實作。數值只改環境變數。
