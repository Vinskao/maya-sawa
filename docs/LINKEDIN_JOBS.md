# LinkedIn 職缺與投遞

每 15 分鐘由 Maya Sawa 用 Gmail 唯讀 API 匯入最近 30 天的職缺通知。已匯入的 Gmail message ID 和 LinkedIn 職缺 ID 存在 market dashboard PostgreSQL。/palais 用 Keycloak 管理權限讀取及核准職缺。Codex 投遞排程每週一 03:00（台灣時間）以專用金鑰逐筆領取累積的已核准職缺（單次最多 10 筆）。原本每兩小時一次，因 LinkedIn 通知一週僅數封而改為每週。

```mermaid
flowchart LR
    Gmail["Gmail LinkedIn 通知"] -->|Gmail 唯讀 API| Poll["Maya Sawa 每 15 分鐘"]
    Poll --> DB[(PostgreSQL)]
    Palais["/palais 勾選同意"] -->|Keycloak 管理員 API| DB
    AI["Codex 投遞排程"] -->|claim / outcome| DB
    AI -->|保留唯一雇主職缺後送出| ATS["LinkedIn / 雇主 ATS"]
    ATS -->|確認回執| AI
```

```mermaid
stateDiagram-v2
    [*] --> pending: 匯入
    pending --> approved: 勾選同意
    approved --> pending: 撤銷
    approved --> claimed: 原子領取
    claimed --> needs_review: 重複疑慮、缺資料或登入
    claimed --> submitting: 唯一雇主職缺識別碼
    submitting --> submitted: 平台回執
    submitting --> uncertain: 結果待查
```

## 投遞紀錄與分析（2026-12-24）

投遞改由使用者的 Muse 代理處理，每送出一筆就寫進私有技能 repo 的總帳 `job-application-ledger/SKILL.md`。總帳是正本，這裡只存一份可查詢、可分析的副本。

```mermaid
flowchart LR
    M[Muse 送出投遞] --> L[私有 repo：投遞總帳 SKILL.md]
    L -->|sync.py 解析成欄位，遮掉薪資、email、電話、本名| P[PUT /market/linkedin-jobs/applications<br/>X-LinkedIn-Apply-Key]
    P -->|整份取代，一次交易| T[(maya_job_application)]
    T --> A[analyse：各狀態、管道回覆率、有無推薦信、等超過 14 天]
    A -->|manage-users| U[/palais 投遞紀錄/]
```

- 每筆只有：日期、公司、職稱、管道、狀態、一句狀態說明、推薦信有沒有留原文、有沒有附履歷、最後更新日。2026-12-25 使用者要求在面板展開看推薦信，所以再加三欄：推薦角度、落差說法、信件原文，只有站長登入後讀得到。**薪資數字、email、電話不送**：`sync.py` 先遮掉，伺服器看到還會用 422 擋下；多送任何欄位也一樣。
- 狀態：`waiting` 等回覆、`progress` 有進展、`closed` 結案、`withdrawn` 自己婉拒或撤回、`unknown` 總帳寫法無法判斷。回覆率的分母不含 `withdrawn`。
- 空的總帳會被拒絕，避免解析失敗時把紀錄清空。
- 樣本少時只看個數，不要解讀成哪種寫法比較有效。

## 憑證與部署

- 完成 Gmail 唯讀 OAuth 同意後，將 refresh token 與 OAuth 用戶端資料放入 Maya Sawa 命名空間的 `linkedin-gmail` Secret，鍵名為 `client_id`、`client_secret`、`refresh_token`。Pod 啟動時讀取環境變數 `LINKEDIN_GMAIL_*`。三項齊全才會輪詢，重新部署後生效。OAuth client 設定及本機授權方式見 [Gmail 授權說明](JOB_ALERTS_GMAIL.md)。
- 本機 Codex 排程從使用者私有檔 `~/.maya-sawa/gmail/linkedin_apply_key` 讀取 `X-LinkedIn-Apply-Key`。部署只放 SHA-256。該金鑰不具備核准權限。
- 在正式環境開啟收信之前，先確認 owner API 的 GET 可以看見既有資料、無權限時回傳 401/403，以及空佇列的 claim 回傳空值。初次匯入以待審核狀態寫入。沒有核准資料時，排程不接觸 ATS。

## 開發方法

1. 2026-11-19 先測同職缺重刊、跨平台的雇主 requisition 去重與只有已核准職缺可領取。以郵件和職缺的主鍵維持重跑一致性。領取用條件更新，最終送出要先寫入 submitting 及雇主職缺的唯一識別碼。識別碼採小寫，包含雇主或 ATS tenant 及原始 requisition ID。
2. 核對 ATS 和 Gmail 申請回執後才保留送出資格。領取後卡住、送出結果未知、或回執遺失時，保留現有狀態供人工查核。排程不會自動把這些資料放回待投遞佇列。
3. 以去除個資的 LinkedIn 郵件樣本測 MIME 職缺抽取與 Gmail 分頁。管理頁透過既有 Astro 內網代理呼叫 API。只在確認送出後寫入申請編號或平台回執文字，不存履歷或表單個資。

4. 2026-12-24 投遞紀錄：先寫 `tests/job_alerts/test_job_applications.py`（分析、整份取代、只有金鑰能寫、只有擁有者能讀、信件原文與空清單被拒），再寫 `services/job_alerts/applications.py`。總帳的解析放在技能 repo，和它的格式在一起，公開的本 repo 不含任何投遞內容。
5. 2026-12-25 推薦信內容：先改測試（站長讀得到、別人讀不到、四個文字欄位各塞薪資／email／電話都被擋、舊表自動補欄位），再改程式。遮蔽規則兩邊各有一份：`sync.py` 負責換字，伺服器的 `private_detail` 負責拒絕。測試只用虛構數字，不要貼總帳裡的真實金額。

## 測試

`poetry run python -m pytest tests/job_alerts -q` 覆蓋解析、分頁、匯入冪等、核准後才能領取及跨平台重複阻擋。正式 Gmail OAuth 與 ATS 送出需以部署後的授權帳號驗證。
