# 公開資料 API（網站「API」分頁）

網站導覽列「關於」右邊的「API」分頁（`/api-reference/`）列出任何人都能呼叫的**市場資料**端點。清單不是手寫的，
前端直接讀 `GET /maya-sawa/public-openapi.json`，所以不會和實際部署的端點有出入。

## 怎麼公開一個新的 API（不用動網站）

在路由的裝飾器加一行，網站的 API 分頁會自己出現它，前端不用改：

```python
from ..core.public_api import public_data

@router.get("/dashboard/foo/{code}", **public_data("中文說明", "分組名稱"))
async def get_foo(code: str): ...
```

- 分組名稱就是頁面上的標題；沒出現過的名稱會自動變成新的一組。
- 沒有加標記的路由永遠不會公開。FastAPI 內建的 `/openapi.json` 列出全部 100 多個端點（含內部、管理與 agent key 的路由），公開頁面不用它，
  改讀 `GET /maya-sawa/public-openapi.json`（只含有標記的 GET，不含請求內容與資料結構）。
- `tests/api/test_public_api.py` 在每次測試時檢查所有有標記的路由：必須是 GET、沒有登入／agent key／內部密鑰的依賴（含在函式裡直接讀標頭的情況）、
  有中文說明；持股、用量、通知、上傳、搜尋等都不能被標記。標錯了測試會失敗。

## 認證現況（Python 服務）

| 類型 | 怎麼驗證 | 例子 |
|---|---|---|
| 公開唯讀 | 無 | `/market/dashboard`、`/market/dashboard/history/{code}`、`/market/reports`、`/market/watch`（即本頁清單） |
| 擁有者 | Keycloak JWT + `manage-users` 角色 | `/market/portfolio`、`/market/usage`、`/market/notifications`（訪客只拿得到這次造訪期間的）、`POST /market/reports`、`/market/reports/web` |
| 排程 agent | `X-Market-Agent-Key`（雲端環境的代理自動加；後端只存 SHA-256） | `PUT …/analysis/{code}`、`POST /market/notify`、`/market/watch`、`/market/routine-usage`、`/market/reports/pending` |
| 內部 | `require_internal_secret` | `/market/internal/*` |

## 誰看得到創辦人的持股（2026-12-25）

使用者原話：「登入才能看創辦人前三大以外的標的物以及報酬率」。

| 誰 | 持股 | 公司事件 | 鈴鐺訊息 | 報酬率 |
|---|---|---|---|---|
| 沒登入 | 部位最大的三個標的，另附 `more`＝還有幾檔沒列 | 這三個標的的事件，另附 `more`＝還有幾則 | 拿掉「持股與觀察清單」整段，以及提到持股的那一行 | 看不到（401） |
| 登入（任何帳號） | 全部標的 | 全部 | 原文 | 看得到，只有百分比 |
| 排程（agent key） | 全部標的，分析才不會漏 | 全部 | 不讀 | 不需要，看不到 |
| 擁有者 | 全部，加上金額 | 全部 | 全部歷史 | 全部 |

```mermaid
flowchart LR
  R["讀 /market/dashboard、/dashboard/brief、/dashboard/events、<br/>/benchmark/monitor、/industries/unclassified、/notifications"] --> Q{有登入，或帶排程金鑰？}
  Q -->|有| A[全部標的]
  Q -->|沒有，或憑證無效| V[前三大＋more]
  P["讀 /market/portfolio/returns"] --> S{有登入？}
  S -->|有| T[報酬率與計算範圍]
  S -->|沒有| X[401，網頁請訪客登入]
  W[每日精讀的撰稿人，沒有金鑰] --> U["/market/daily-maya/updates<br/>每檔附 numbers 與 events，不說是不是持股"]
```

- 規則寫在 `services/holdings_visibility.py`，由伺服器刪掉名稱，不是在網頁上遮起來。同一檔的現股和期貨算一個標的，順序照部位大小。
- 單一股票的行情、籌碼、分析仍然公開；不公開的是「這一檔是創辦人的持股」。
- 事件清單涵蓋全部持股和這週交易過的股票，等於持股清單，所以跟持股用同一條規則（2026-12-26 補上；原本任何人都讀得到）。盤前摘要的「持股與觀察清單」逐檔點名，鈴鐺也一樣處理。
- 撰稿人沒有金鑰，所以 `updates` 除了改版的分析，也列出有新事件的公司；少了它，稿子會因為漏寫被退，撰稿人卻不知道要寫誰。
- 每日精讀是公開的，所以稿子不說哪一檔是持股；`daily_maya_editorial.holding_disclosures` 會退稿（外資持股、大戶持股這類籌碼用語不受影響）。
- 新增會列出持股的端點時，加上 `everything: bool = Depends(sees_all_holdings)`，並在 `tests/market/test_holdings_visibility.py` 的清單補一筆。
- `tests/market/test_holdings_readers.py` 會自己找出每一個讀完整持股清單的函式。新的函式沒有登記「誰看得到結果」，或端點沒有確認呼叫者，測試就失敗，不會部署。先決定訪客看得到什麼，再登記。

需要 SSO token 的端點無法在頁面上直接呼叫，頁面註明「請聯繫網站擁有者」。

## Spring Boot（ty-multiverse-backend）

不加 swagger：它的公開端點是人物、武器、圖庫與 AI 用量統計，都不是市場資料。

## 不用登入就能寫入的端點（2026-12-25）

只有 `tests/security/test_open_endpoints.py` 的 `OPEN_WRITES` 清單上那幾條，每條旁邊寫了自己的保護方式。新增寫入端點卻沒有驗證呼叫者，這個測試會失敗。

```mermaid
flowchart LR
  V[訪客] -->|自己瀏覽器產生的隨機代號| H[讀自己的聊天紀錄]
  M[已登入] --> Q[問 Maya，每日有額度]
  M --> L[合成影片]
  O[擁有者] --> A[聊天名單、統計、刪除、同步、轉向量]
```

- 合成影片在 `core/security.py` 就先擋掉未登入的請求，不會先收下最大 1 GB 的上傳。
- 開發方法：新增寫入端點時先決定誰能用，加上 `require_*` 相依，再於該測試補一筆；真的要公開才加進 `OPEN_WRITES` 並寫明保護方式。

## 回應結構（schema）與各平台合法查詢範例

`public_data` 另有兩個選填參數，網站 API 分頁會顯示：

```python
@router.get("/dashboard/overseas/{code}",
            **public_data("說明", "行情與標的", schema=public_schemas.OVERSEAS, examples=public_schemas.OVERSEAS_EXAMPLES))
```

- `schema`：200 回應的 JSON Schema（行內，不用 `$ref`、不產生 `components`）。頁面把它攤平成「欄位／型別／說明」表（`points[].date` 這種路徑）。
- `examples`：`{venue, title, path}` 清單，頁面依 `venue` 分組並產生可直接貼上的 `curl`。
- 內容集中在 `maya_sawa/core/public_schemas.py`，欄位依正式站實際回應整理。目前已有 schema＋範例的路由：`history`、`fundamentals`、`overseas`、`analysis`；其他公開路由尚未補 schema。

| 平台 | 代號格式 | 合法範例 |
|---|---|---|
| 台股 | 4 碼數字 | `/market/dashboard/history/2330?start=2026-10-01&end=2026-10-31`、`/market/dashboard/fundamentals/2330` |
| IBKR 美股／日股 | 代號＋`market=US\|JP\|KR\|HK` | `/market/dashboard/overseas/LITE?market=US`、`/market/dashboard/overseas/6857?market=JP` |
| Binance | 幣別代號（`BTC`、`ETH`，不是 `BTCUSDT`）＋`market=CRYPTO` | `/market/dashboard/overseas/BTC?market=CRYPTO` |

```mermaid
flowchart LR
    D["路由 @router.get(..., **public_data(summary, group, schema, examples))"] --> B["build_public_openapi<br/>只收有標記的 GET"]
    B --> J["GET /public-openapi.json"]
    J --> F["前端 publicSpec.ts<br/>publicOperations / schemaRows / groupExamples"]
    F --> P["/api-reference/ 分頁：參數、各平台範例、回應結構"]
    T["tests/api/test_public_api.py<br/>範例必須屬於該路由、參數合法"] -.守門.-> D
```

## 開發方法

0. 持股規則（2026-12-25）先盤點誰在讀這些端點：網頁、AI 助理、Claude 排程（雲端代理自動帶金鑰）、ChatGPT 撰稿任務（沒有金鑰）。沒有金鑰的那一個改從它本來就會讀的端點拿同樣的數字，再關掉完整清單。
1. 先到正式站打公開端點，取得真實回應，再寫 schema；不憑程式碼猜欄位（Binance 的代號是 `BTC` 而不是 `BTCUSDT`，就是這樣發現的）。
2. 測試先行：`tests/api/test_public_api.py` 檢查每個範例都落在對應路由、query 參數有宣告、`market` 值合法；測試不呼叫 handler（避免連資料庫或官方來源）。
3. 前端把「攤平 schema」「依平台分組」「組 curl」寫成純函式並測試（`tests/api/publicSpec.test.ts`），頁面只負責畫。
