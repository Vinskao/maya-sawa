# 聊天設定：在試算表改（2026-12-14）

Maya 聊天的說話規則與部分參數，改由 PeopleSystem 試算表的 `chatConfig` 分頁控制（`key`／`value`／`說明`）。
`value` 空白就用程式內建值（`maya_sawa/core/data/*.json`）。角色個性仍在 `memberMain` 的 `personality`。

```mermaid
flowchart LR
  S[試算表 chatConfig] -->|Apps Script 每 10 分鐘，有改才送| A[PUT /qa/chat-config]
  A -->|檢查 key、佔位符、數字| D[(maya_sawa_chat_config)]
  D -->|快取 60 秒| C[規則／提示／參數／固定回覆]
  J[core/data/*.json 內建值] --> C
  C --> Q[POST /qa/query]
```

| key 前綴 | 內容 |
|---|---|
| `rules.` | 戰力語氣、性別代詞、自然對話等回答規則 |
| `prompts.GLOBAL_RULES.` | 全局規則（含拒絕離題） |
| `prompts.CHAT_PROMPT_TEMPLATE` | 一般問答的開場設定 |
| `prompts.NOT_FOUND_PROMPT.`、`prompts.TRANSLATION_PROMPT` | 找不到角色、翻英文 |
| `constants.LLM_CONFIG.TEMPERATURE`／`MAX_TOKENS` | 回答的隨機度與長度 |
| `constants.GENDER_MAPPING.`、`constants.POWER_COMPARISON_MAPPING.` | 自稱與強弱用語 |
| `messages.` | 忙碌、離題、未登入、額度用完的固定回覆 |
| `settings.DAILY_LIMIT_STANDARD`／`PRIVILEGED` | 每日提問次數（空白用環境變數） |

## 開發方法
- 啟用（一次）：Apps Script 專案 `people-statistics` 貼上 `peoplesystem-terraform-oke/apps-script/ChatConfigSync.gs`，執行 `installChatConfigSync()`。
- 兩個端點都要 `manage-users` 權杖；沿用人物同步的 client credentials。
- 新增可調項目：加進 JSON 檔，前綴要在 `core/config/chat_settings.py` 的 `EDITABLE`；測試 `tests/api/test_chat_settings.py`。
- 打錯的值會被拒絕並列在 Apps Script 記錄，聊天沿用內建值。

## 招呼語與閒置提醒（`greetings` 分頁）

欄位 `name`／`kind`（`welcome` 招呼、`saucy` 閒置提醒）／`chinese`／`english`，一列一句，每次隨機挑一句。

```mermaid
flowchart LR
  S[試算表 greetings] -->|GreetingSync.gs 每 10 分鐘，有改才送| P[PUT /qa/greetings]
  P --> DB[(maya_sawa_greeting)]
  W[網站聊天視窗] -->|GET /qa/greetings?name&language| DB
  F[core/data/greetings.json] -.sheet 還沒送過時.-> W
```

- 啟用：Apps Script（people-statistics 專案）加入 `GreetingSync.gs`，執行一次 `installGreetingSync()`，空分頁會自動填入現有句子。
- 權限：`/qa/greetings/all` 與 `PUT /qa/greetings` 接受管理員或試算表服務帳號 `people-sheet-sync`。
- 沒有任何 `welcome` 的送出會被拒絕（422），避免清空分頁時一併清掉網站文字。
- 閒置提醒：開著聊天且分頁可見、閒置 30 分鐘才出現一次（前端 `scripts/qabot/greetings.ts`）。
- 測試：`tests/api/test_greetings.py`、前端 `tests/qabot/greetings.test.ts`。

## 針對本頁回答（2026-12-23）

使用者多半是問「頁面上的這些數字」。聊天視窗的開關打開時，前端把問題與目前頁面看得到的文字一起送出
（`analysis_type=page_ask`、`text`＝問題、`page_content`＝頁面文字），後端只根據頁面內容回答，頁面沒有就直說沒有。
取代原本「摘要／重點／技術／問題生成」四選一面板。

```mermaid
flowchart LR
    Q[輸入問題] --> S{針對本頁回答？}
    S -->|開| P[擷取頁面文字：先螢幕上、最多 12000 字] --> A[PageAnalyzer.answer_question]
    S -->|關| C[原本的角色問答與文章檢索]
    A --> R[回覆]
    C --> R
```

開發方法：頁面內容當資料，提示詞要求忽略其中指令；模型失敗回「還沒上班」的柔性訊息，額度與原本問答共用。
測試 `tests/services/test_page_ask.py`；前端擷取規則見 frontend `src/scripts/pageContext.ts`。
