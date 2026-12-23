# 會員自己的資產

每個登入的人都能記自己的持股與現金，網頁是 `https://tymultiverse.cc/my-assets`。不收券商帳號、密碼、交易金鑰，也不收截圖。產品決定與三階段規劃見技能 `member-product-principles`。

```mermaid
flowchart TD
    P[會員在網頁輸入或貼上表格] --> V["POST /preview<br/>讀懂文字、逐列檢查、列出會變動什麼"]
    S[會員把截圖交給自己的 AI<br/>AI 照提示詞回表格] --> P
    V --> C{本人按確認}
    A[會員的 AI 直接連線] -->|propose_holdings| Q[(待確認清單)]
    Q --> C
    C -->|PUT /holdings 或 /proposals/id/confirm| H[(maya_sawa_member_holding)]
    H --> M["GET /market/my-assets<br/>用已存的收盤價與匯率換算台幣"]
    B[(maya_sawa_price_bars)] --> M
    H -->|只送代號，不送是誰| L[price_fallback 每個市場收盤後補價]
    L --> B
    H --> D[每 30 分鐘記一次當日總值]
```

## 誰能看
- 身分只看驗證過的登入憑證（`sub`），不收請求裡的欄位。每一句查詢都帶它。
- 需要 `member` 角色（自行註冊的帳號都有）。
- **創辦人沒有第二份**：`manage-users` 的帳號讀到 `{"founder": true}`，寫入一律 403；創辦人的資產來自券商，在首頁看。
- 沒有公開或分享功能。維運者技術上看得到資料庫，隱私權頁有寫明。
- 數字不進記錄檔、AI 分析、通知。

## 端點（`/maya-sawa/market/my-assets`）

| 方法 | 用途 |
|---|---|
| `GET ` | 持有項目、台幣市值、每日總值、待確認提案 |
| `POST /preview` | `text`（貼上的文字）或 `rows`，加 `mode`。不存任何東西 |
| `PUT /holdings` | 存預覽過的 `rows`，要帶預覽拿到的 `version` |
| `DELETE /holdings/{id}`、`DELETE ` | 刪一筆、全部刪除（含歷史與提案） |
| `POST /proposals/{id}/confirm`、`DELETE /proposals/{id}` | 確認或丟掉 AI 的提案 |

- `merge` 只更新列出的項目；`replace` 另外刪掉「列出的帳戶裡」沒列到的項目，別的帳戶不動。
- 預覽之後資料變了（另一支手機改過），確認會回 409，要重新預覽。
- 沒寫成本時保留原本的成本，不清掉。
- 每人最多 200 筆持有、5 份待確認提案，提案 30 天過期。

## 讀文字的規則（`services/member_assets.py`）
- 接受 CSV、試算表複製的定位字元、Markdown 表格，也認得常見券商匯出的欄名；AI 寫在表格前面的說明會略過。
- 「張數」欄自動乘 1000。現金可為負（借款）。沒有市價的東西用 `OTHER`，自己填單價。
- 讀不懂就指出第幾列、哪一欄，**不猜**。同一帳戶同一代號出現兩次會回報，不自動相加。

## 價格
- 會員持有的代號加進 `price_fallback` 的收盤後清單；新代號約兩分鐘內補上。匯率用同一張表，市場代號 `FX`（`FX:USD` 是 1 美元等於多少台幣）。
- 沒有價格的項目標成缺價，不估算；有缺價的日子不記每日總值，避免看起來像虧損。
- 損益用今天的匯率換算成本，所以不含匯差。每日總值包含存入與提出，不是報酬率。

## 會員的 AI 直接連線（`/market/my-assets/mcp`）
只有一個工具 `propose_holdings`：能送提案，**不能讀持股，也不能直接存**。

目前關閉（`MEMBER_ASSETS_MCP_URL` 是空的，端點回 404，網頁不顯示連線說明）。要開啟：
1. Keycloak 建立公開 client（PKCE S256、關閉 Full Scope Allowed），redirect URI 用各家 AI 實際顯示的回呼網址，不用萬用路徑。做法見技能 `keycloak-mcp-oauth`。
2. 建立 client scope `assets.propose`，加 Audience mapper，值是 `https://tymultiverse.cc/maya-sawa/market/my-assets/mcp`，只給這個 client。
3. `k8s/deployment.yaml` 設 `MEMBER_ASSETS_MCP_URL` 為同一個網址，部署。
4. 用一般會員帳號從 Claude 或 ChatGPT 連一次，送一份提案並在網頁確認；再確認這個登入打不開 `GET /market/my-assets`。

## 開發方法
先寫測試再寫程式：`poetry run python -m pytest tests/market/test_member_assets.py -q`（資料庫用記憶體 SQLite，價格用固定值，不連網）。鎖住的行為：會員互相讀不到也刪不到、創辦人不會有第二份、預覽不存檔、過期的預覽不能確認、AI 只能提案、缺價不估算、全部刪除後不會被排程寫回。
