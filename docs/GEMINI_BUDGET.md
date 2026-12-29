# Gemini 全站每日總上限（2026-12-30）

使用者要求：Gemini 要有總上限。原本只有每人每日題數，任何人都能註冊，多一個帳號就多 3 題，搜尋、上傳與排程也不在上限內。現在每一個送往 Gemini 的請求，送出前都先從當天的預算扣掉估算費用；扣不下去就不送。

```mermaid
flowchart TD
  A[聊天] --> G
  B[報告語意搜尋] --> G
  C[會員上傳報告、文章向量化] --> G
  D[排程：盤前摘要、總經解讀、法說會簡報、口播稿、AI 曝光] --> G
  G[gemini_budget.reserve<br/>估算這次的費用] --> P{資料庫讀得到<br/>而且當天還夠?}
  P -- 是 --> S[扣掉費用，送出請求]
  P -- 否 --> X[不送出，BudgetReached]
```

## 規則

| 項目 | 值 | 改哪裡 |
|---|---|---|
| 全站每日總上限 | 估算 US$1 | `k8s/deployment.yaml` 的 `GEMINI_DAILY_BUDGET_USD` |
| 一般會員可用到的比例 | 50%，用到後會員停、擁有者與排程繼續 | `GEMINI_MEMBER_SHARE`（預設 0.5） |
| 單題長度 | 2,000 字 | `QA_MAX_QUESTION_CHARS` |
| 會員報告做語意索引的字數 | 每份前 400,000 字，其餘照樣保存、可用關鍵字搜尋 | `api/market_reports.py` 的 `MEMBER_INDEX_CHARS` |

- **重設時間**：台北時間午夜。計數在 PostgreSQL `maya_sawa_gemini_spend`（一天一列），pod 或 Redis 重啟不會歸零。
- **沒有例外**：不限題數的帳號、管理員和排程都算在總上限內。計數讀不到時當成用完，不呼叫 Gemini。
- **同時送出也不會超過**：用一個帶條件的 `UPDATE` 扣款，不是先讀再寫。
- **金額是估算**：輸入以一個字一個 token 算（英文會高估），輸出以最多 token 數或 4,000 計，不認得的模型用最貴的價格。價格表在 `services/gemini_budget.py`，換模型時一起改。帳單以 Google 為準，Google 後台另外設預算警示仍有必要。
- **用完時**：聊天回「今天全站的 AI 額度已經用完了…」（`quota.reason = site_limit`），不扣個人題數；語意搜尋回 429；上傳照樣保存並等待審核，只是沒有語意索引；排程走原本「Gemini 沒有回應」的路徑。
- **大量重算向量**前先估費用，不夠時暫時調高 `GEMINI_DAILY_BUDGET_USD`。

## 報告語意搜尋要登入

`GET /market/reports/search` 原本不用登入，每次查詢都會用到 Gemini。現在要帶排程金鑰（`X-Market-Agent-Key`）或登入；登入者的搜尋算進每天的題數。關鍵字搜尋 `/market/reports/fulltext` 不用 Gemini，維持公開。

## 開發方法

1. 先寫失敗測試 `tests/services/test_gemini_budget.py`：不超過上限、換日歸零、同時請求、每一個入口在用完或讀不到計數時都沒有送出請求、未登入的搜尋在呼叫 Gemini 前被拒絕。
2. 新增會呼叫 Gemini 的程式，在送出請求的前一行呼叫 `gemini_budget.reserve(...)`。`test_every_file_that_names_the_gemini_address_takes_from_the_budget` 會擋住漏掉的檔案。
3. 聊天模型走 OpenAI 相容端點，扣款掛在共用 HTTP client 的 request hook（`core/qa/qa_chain.py`），SDK 自己的重試和備援模型也算。
4. 單元測試不碰真的計數：`tests/conftest.py` 換成永遠有額度的假物件。
