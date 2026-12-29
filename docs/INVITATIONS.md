# 每日精讀的分享會邀請函

2026-12-25 使用者指示：每集精讀都有專長不同的研究員參與（2026-12-29 起含研究助理，最多七位），把它包裝成研討會的邀請函，接上推廣系統，**至少做到 LINE 推播**，次數要在免費額度內。
文字全部取自已核准的精讀，不呼叫模型。前端的單日頁在前端倉庫 `docs/STANDALONE_TOOLS.md`。

```mermaid
flowchart TD
    R[(已核准的精讀<br/>標題、小標、講者)] --> I[services/invitation.py<br/>誰講、講什麼、幾分幾秒]
    A[(完成的錄音<br/>每位講者開始的時間)] --> I
    I --> J[/market/invitations/日期/]
    I --> P[invitation_promo.py<br/>三種尺寸的圖]
    J --> W[前端 /tools/reading/日期]
    P --> W
    I --> L{LINE：這天在額度內嗎}
    L -->|是| N((LINE 好友))
    I --> S{INVITATION_PROMOTION_ENABLED}
    S -->|true| O[(社群 outbox)] --> F[Facebook、Instagram、Threads、LinkedIn]
    N & F -->|連結帶 utm| W
    W -->|聽完、看完| D[(maya_sawa_feedback)]
    N -->|按鈕| D
```

## 規則

- **只放當天的講者**，不放創辦人（使用者指示）。
- **有出聲的人都要有臉、名字和議程一行，研究助理也一樣**（使用者 2026-12-29）。三位以內照原版；四位以上由 `_Page.crowd` 排版：貼文圖一列，預覽圖與六位以上的 LINE 圖分兩列，上列是基金經理人與研究員，下列是研究助理。
- **研究員圖片一律用商務穿搭，只截頭到胸口**（使用者指示：其他穿搭不雅觀）。檔案在 `services/social/speakers/`，640×800，用
  `scripts/speaker_portraits.py` 從角色原圖裁。陳子晴沒有商務版原圖，用的是黑色西裝背心那張，截到領口；有新圖時重裁即可。
- 標題含「持股」「持倉」「其他」的段落不上邀請函（「內部人持股」除外）。審稿備註不從這支 API 回傳。
- 圖上、貼文與 LINE 都寫明講者是 TY Multiverse 的 AI 研究員、非投資建議。不加「合成語音」「不是真人」這類附註（使用者 2026-12-25：AI 研究員和人一樣對待，skill `ai-colleagues`）。
- 2026-12-24 以前沒有邀請函：當時由星期決定誰念，不是由內容決定。
- 提到研究員一律寫名字，不用代名詞；Maya 的頭銜是「基金經理人」，陳子晴是總經研究員、Uiobbeci 是產業研究員，不寫「主播」。

## 端點

| 路徑 | 說明 |
|---|---|
| `GET /market/invitations` | 有邀請函的日期、標題與講者，新的在前 |
| `GET /market/invitations/{日期}` | 單日：講者、各段主題與開始秒數、文字版、語音網址；`latest` 是最新一集 |
| `GET /market/publishing/invitations/{日期}/{形狀}.png` | `post` 1080×1350、`preview` 1200×630、`line` 1024×676。錄音還沒好時沒有時間，只快取 5 分鐘 |

## 什麼時候發

| 管道 | 時間 | 開關 |
|---|---|---|
| LINE | 週一、三、六錄音做好後，額度不夠就只剩週六（[LINE_OFFICIAL_ACCOUNT.md](LINE_OFFICIAL_ACCOUNT.md)） | `LINE_INVITATION_ENABLED`，開 |
| Facebook、Instagram、Threads、LinkedIn | 每天一篇，錄音做好後、18:00 前，過了當天就不補發 | `INVITATION_PROMOTION_ENABLED`，**開**（使用者 2026-12-25 看過圖文後同意） |

發送、重試、絕不重發沿用 [SERVICE_PROMOTION.md](SERVICE_PROMOTION.md) 的 outbox，貼文代碼是 `reading.invite-<日期>`。

## 開發方法

1. 用真實公開的一集做固定樣本（`tests/fixtures/daily_readings.json`），先寫失敗測試再實作；2026-12-25 另把 48 集已發布的都跑過一次，人工讀過最新 16 集。
2. **每位講者至少一行，議程從 0:00 開始**：第一段沒有自己的小標時寫「開場」；某位講者整集都沒有小標時寫該領域（2026-12-25 實例：第一個小標對到第二位講者，Maya 的開場就不見了）。
3. **小標對到講者**：閱讀版和朗讀稿用字不同，比對兩邊共用的字組，找出最像的那一段，用那一段的講者。
4. 錄音裡的講者順序和稿子不一致時不顯示時間，寧可少一個資訊也不標錯。
5. 圖用 Pillow 畫，版型照使用者給的研討會海報：極淺藍底、大圓角棚拍照、粗體名字。標題在標點處換行，不斷在詞中間。
6. 本機沒有正式站的字型，預覽時把 `card._font` 換成 `C:/Windows/Fonts/NotoSansTC-VF.ttf`。

執行：`poetry run python -m pytest tests/test_invitation.py tests/social/test_invitation_promo.py tests/social/test_invitation_api.py tests/line -q`
