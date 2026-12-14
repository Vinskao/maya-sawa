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
