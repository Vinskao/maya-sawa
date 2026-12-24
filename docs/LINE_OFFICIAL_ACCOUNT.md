# LINE 官方帳號（每週精選＋自動回覆＋選單）

LINE 主動發送按**收到的好友人數**計費，免費方案每月 200 則（2026-12 查：中用量 1,000 元／3,000 則、高用量 1,400 元／6,000 則，未稅）。
所以不像 Facebook、Threads 每篇都發：每週只發一則精選，其他由好友自己傳代號來問。**回覆不計費。**

```mermaid
flowchart LR
    A[(AI 個股分析<br/>總經、同業比較)] --> P{digest.py 挑選}
    P -->|沒有新內容| N[這週不發]
    P -->|有| Q{本月剩餘則數夠嗎}
    Q -->|不夠| T[Telegram 通知擁有者]
    Q -->|夠| B[週六 10:00 群發一次]
    B --> F((LINE 好友))
    F -->|傳代號、公司名、總經| W[/line/webhook 驗簽章]
    W --> R[replies.py 查目前分析]
    A --> R
    R -->|免費回覆| F
    M[menu.png＋menu.py] -->|圖或按鈕有變才重放一次| F
```

## 每週精選挑什麼（`services/line/digest.py`，純規則、不經模型）

1. **結論改變**的個股最優先（和一週前的版本比，例：中立 → 買）。
2. 這週有新證據的個股；內文寫「沒有新證據／新消息」、只更新價格的不放。兩類合計最多 3 檔。
3. 一則還沒發過的**同業比較**。
4. 總經一段。只有總經、沒有其他新內容的那週**不發**。

文字是網站上已公開的【給讀者】段落，只用整句縮短。和其他平台一樣，只用公開分析且要有研究報告；不含持股、成本、私人報告。

## 不重複、不超量

- 群發帶 `X-Line-Retry-Key`，同一週永遠是同一個值：逾時或重啟後重試，LINE 只會收一次（409＝先前已收下）。
- 發之前讀好友數與本月剩餘則數；不夠就不發，並用 Telegram 說明。
- LINE 明確拒絕時當週不再試，Telegram 通知一次。

## 自動回覆（`services/line/replies.py`）

代號、全形數字、公司名、句子裡唯一一家公司都認得；一次提到兩家不猜，回使用說明。沒有白話段落的舊分析只回結論與連結。
每則回覆下方有「分享給好友」按鈕，開啟 LINE 的分享畫面（`https://line.me/R/nv/recommendOA/%40432zqufw`），讓讀者把官方帳號的名片傳給好友或群組；只支援手機版 LINE。換成專屬 ID 時，這個網址（`replies.SHARE_URL`）和網站的加好友連結要一起改。
只回一對一聊天，不回群組。不保存也不記錄傳訊者與內容。`/line/webhook` 只接受用 channel secret 簽章的內容。

## 聊天室下方的選單（`services/line/menu.py`，2026-12-24）

六格：總經重點（直接在聊天室回覆）、查個股（打開鍵盤讓人輸入代號）、今日精讀、台股多空、同業比較（開網站的單一服務頁）、分享給好友。
選單不計入每月則數，只在手機版 LINE 顯示，所以回覆下方的按鈕仍保留給電腦版。

- 圖是 `menu.html` 截成的 `menu.png`（2500×1686，LINE 上限 1 MB）。改字或圖示：改 `menu.html`，用 Chrome 以 2500×1686 的視窗重截，按鈕順序和 `menu.ACTIONS` 一致（測試會比對）。
- 服務每 10 分鐘比對一次圖與按鈕的指紋；有變才上傳新的、設成所有好友的預設，再刪掉舊的。中途失敗會把做到一半的刪掉，下一輪重試。
- 不要在 LINE 後台另外建圖文選單：後台建的和 API 建的是兩套，會互相蓋過。

## 開通（只有擁有者能做的部分）

2026-12-24 已開通：帳號 `@432zqufw`（Birch Investments，輕用量方案），provider 也叫 Birch Investments。Provider 的名稱之後能改，但帳號連到哪個 provider 不能改。加好友連結 <https://line.me/R/ti/p/@432zqufw>。

1. 用 LINE 登入 <https://entry.line.biz/> 建立官方帳號。
2. 到 <https://manager.line.biz/> → 設定 → Messaging API → 啟用。
3. 到 <https://developers.line.biz/console/> 的 channel：
   - Basic settings：複製 **Channel secret**。
   - Messaging API：發行 **Channel access token (long-lived)**。
4. 在 Jenkins 的 **vinskao 資料夾**（`/jenkins/job/vinskao/credentials/`，不是系統的 Global，那裡是空的）新增兩個 Secret text：`LINE_CHANNEL_SECRET`、`LINE_CHANNEL_ACCESS_TOKEN`。金鑰只貼進 Jenkins，不貼到聊天、Git 或截圖。
5. 重新部署。webhook 網址由服務自己設定；同一頁把 **Use webhook** 打開（沒開會收到 Telegram 提醒）。
6. LINE Official Account Manager → 設定 → 回應設定：**Webhook 開**、**加入好友的歡迎訊息關**（服務自己會歡迎，不然會有兩則）、**自動回應訊息關**。若開了「聊天」，自動回應的開關會消失，改成關掉「回應時間」並選「手動聊天」，否則非回應時間仍會多回一則。

確認：`GET /maya-sawa/line/status`（擁有者）回傳帳號、剩餘則數、webhook 狀態與**下一則精選的預覽**。之後把加好友連結放進網站頁尾（前端 `src/scripts/socialLinks.ts`）。

2026-12-24 實測：傳「台積電」同一分鐘內回覆正確。同日修正：回覆的連結不再帶公司名（中文編碼後佔三行，網頁會自己查名稱）；精選小標「有新進展」改為「這週更新」，因為新的是分析，內文引用的可能是較早公布的數字。

兩個金鑰沒設定時，整個功能關閉：webhook 回 404、不會群發。

## 開發方法

1. 挑選與回覆是純函式，先寫 `tests/line/`；LINE 以 `httpx.MockTransport` 或假物件代替，測試不連網。
2. 用正式站的公開分析產生一篇預覽，讀過再上線。2026-12-23 這樣抓到：舊分析的「重點」會露出內部報告編號。
3. 要改發送頻率，先算好友數 × 每月次數有沒有超過方案。
