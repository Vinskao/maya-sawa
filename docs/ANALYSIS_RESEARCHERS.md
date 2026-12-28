# 三位研究員：分工與經驗

2026-12-25 使用者決定：個股、總經與同業比較也照三位研究員分工，網站標出是誰寫的。每日精讀的分工見 [MARKET_AUDIO.md](MARKET_AUDIO.md)「誰的內容就誰說」。

| 種類（productType） | 負責 |
|---|---|
| `macro`、`macro-node` | 陳子晴 |
| `macro-node` 的 `FOCUS-LEVERAGE`（融資、成交量、期貨轉倉） | Maya |
| `stock`、`research`、`peer` | Uiobbeci |
| `futures`、`crypto`、`outlook` | Maya |

正本是 `config/market-presenters.json` 的 `analysisOwners`；例外寫成 `種類:代碼`。

```mermaid
flowchart LR
  C[config/market-presenters.json<br/>analysisOwners、covers、leavesToOthers] --> R[routines/*.md<br/>「由誰負責」一節]
  R --> W[Claude 分析排程<br/>用負責人的角度寫] --> D[(分析與版本)]
  C --> O[analysis_researcher.py]
  D --> O
  O -->|這一版由排程寫，而且在分工開始之後| N[API 的 researcher：id、name、role]
  O -->|舊版，或站長自己寫的| X[researcher：null]
  N --> S[網站顯示「某某 · 模型 · 時間」]
```

- 分工只決定角度與範圍。格式、評級、檢查與來源規則不變，文章裡不署名、不加口吻。
- 名字由伺服器依種類算出，不請模型填，所以不會寫錯人，也不用改資料表。
- `analysisOwnersFrom` 之前的版本不掛名，因為不是照這個分工寫的。

## 研究助理

2026-12-28 使用者決定：總經與產業再依市場細分，兩位研究員下面各有兩位助理。正本是 `config/market-presenters.json` 的 `assistants`。

```mermaid
flowchart TD
  M[Maya<br/>基金經理人]
  C[陳子晴<br/>總經研究員] --> K[Kagura<br/>台股總經研究助理]
  C --> S[Shuan<br/>美股總經研究助理]
  U[Uiobbeci<br/>產業研究員] --> Y[Yui<br/>美股產業研究助理]
  U --> D[Doire<br/>台股產業研究助理]
  C -->|總經結論| M
  U -->|產業結論| M
```

- 助理決定「先查哪些資料」，研究員下結論。分析仍掛研究員的名字，助理不出聲音、不記經驗。
- 2026-12-29 起助理也在每日精讀出聲，各有三項技能，學到的經驗記在自己名下（只收自己出場的精讀）；AI 分析仍由所屬研究員掛名。見 `docs/MARKET_AUDIO.md`「七個人都出聲」。
- 聊天視窗選得到七位（2026-12-28）。只有管理員能跟「角色」聊天；其他人一律走 `QAChain.get_work_answer`：提示只有七人的職稱、範圍與文章，不讀角色資料、武器、關係，也不附圖片。問到名單以外的角色回答不認識。

```mermaid
flowchart LR
  Q[POST /qa/query] --> A{管理員？}
  A -->|是| C[角色聊天 get_answer]
  A -->|不是| W[工作回答 get_work_answer<br/>七人的職務與文章]
```

- 開發方法：改人或範圍時，同時改 JSON、三份排程指示的「研究助理」一行、每日精讀規則 `routines/guides/daily-reading.md` 第 4 節，以及前端 `src/storages/researchers.json` 的 `assistants`。頭像是 `public/assets/researcher-<id>.webp`，只裁頭部。

## 經驗與技能發展

2026-12-25 使用者決定：三人的角色與技能不同，經驗也會不同，所以記進資料庫，並顯示在關於頁。

```mermaid
flowchart LR
  P[過去的經驗<br/>GET /market/researchers/人/experience] -->|動筆前先讀| W[排程寫分析或精讀]
  W --> S[(分析版本、已核准的精讀)]
  W -->|有學到才記，每人每天最多 3 筆| C{來源存在、屬於這個人<br/>雙語、沒有代名詞}
  S --> C
  C -->|不符合| R[422，說明原因]
  C -->|符合| D[(maya_researcher_experience)]
  J[config/researcher-experience.json<br/>19 筆：取自已發布的精讀] -->|啟動時補一次| D
  D --> P
  D --> O[GET /market/researchers]
  S -->|寫過幾份、念過幾集| O
  O --> A[關於頁：技能發展與經驗]
```

- 一筆經驗＝一項技能＋一份真的存在的作品（`stock:3081:12` 或 `daily:2026-12-24`）。同一份作品的同一項技能只記一次。
- 技能發展只算「累積幾筆、最近哪一天」，不給等級或分數，因為沒有東西能量出分數。
- 起始的 19 筆逐條對照過精讀原文。之後只由排程或站長新增。
- 提到研究員一律寫名字，不用「她」或 she／her；伺服器會退回。

## 開發方法

1. 改分工：改 JSON，再對一次五份排程指示的「由誰負責」。新增分析種類時沒有指定負責人，`tests/market/test_analysis_researcher.py` 會失敗。
2. 前端名字與職稱的中英文在 `src/storages/researchers.json`，只用 API 的 `id` 對照。
3. 技能清單在 `config/market-presenters.json` 各人的 `skills`。改名可以，`id` 不要改，舊經驗靠 `id` 對應。
4. 規則是純函式（`services/researcher_experience.py` 的 `problem`），測試 `tests/api/test_researchers.py` 用假的分析與精讀，不連網。
5. 驗證：`python -m pytest tests/market/test_analysis_researcher.py tests/automation/test_routine_prompts.py`；上線後看下一輪排程存的版本有沒有 `researcher`。
