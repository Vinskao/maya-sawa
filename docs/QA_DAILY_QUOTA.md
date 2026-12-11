# Maya 問答：Gemini Flash 與每日額度（2026-12-10）

聊天視窗 `POST /maya-sawa/qa/query`（含頁面分析）改用付費 Gemini key 的最便宜模型。

## 模型
- `QAChain` 透過 `qa_llm_kwargs()` 決定：`QA_LLM_PROVIDER=gemini`（預設）且有 `GEMINI_API_KEY` → `ChatOpenAI` 指向 Gemini 的 OpenAI 相容端點（`GEMINI_OPENAI_BASE_URL`），模型 `QA_GEMINI_MODEL`（預設 `gemini-flash-lite-latest`）。
- 沒有 key 或設 `QA_LLM_PROVIDER=openai` → 回到 `constants.json` 的 OpenAI 模型。
- 文章搜尋的 embedding 改用 Gemini `gemini-embedding-001`（最便宜的 Gemini embedding，截成 1536 維沿用 vector(1536) 欄位，`maya_sawa/services/embedding_service.py`）。舊的 OpenAI 向量在不同空間，部署後要重算一次文章、人物、報告的 embedding；重算前搜尋找不到文章，Maya 仍會回答。

## 每日額度（`core/services/qa_daily_quota.py`）
```mermaid
flowchart TD
  Q[POST /qa/query] --> R[每分鐘限流 enforce_qa_rate_limit]
  R --> T{有效 Keycloak token?}
  T -- 否 --> G[回「需要先登入」，不呼叫模型]
  T -- 是 --> U{preferred_username 在 QA_UNLIMITED_USERNAMES?}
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
- 被擋時回 HTTP 200 + `quota: {reason: login_required|daily_limit, limit}` 與中英文柔性文案，前端不用改就能顯示；不存對話。
- 每次嘗試都計數（含模型後來失敗的），避免重試刷額度。

## 開發方法
先寫 `tests/api/test_qa_daily_quota.py`（訪客、一般 3 次、特權較高、chiaki 無限、Gemini 設定）再實作。數值只改環境變數。
