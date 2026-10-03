# 雲端部署

這份設定讓 Bot 在雲端執行，不需要開著開發者的電腦或手機。

## 必要設定

- 將 `DISCORD_TOKEN` 設為雲端平台的秘密變數。
- 不可把 `.env` 放進 GitHub、容器映像或聊天訊息。
- 將持久磁碟／Volume 掛載到 `/data`。
- 只開一個 Replica，避免同一 Bot Token 同時連線兩次。

## 混合 Runtime

Bot 會同時開啟：

- 小型 Gateway：只處理被 `@`、一般訊息事件與牌局期間需要監聽的規則。
- HTTP `POST /interactions`：處理斜線指令、按鈕、選單和 Modal。
- HTTP `GET /healthz`：回報 Gateway 是否已登入。

Public Key 預設會用 Bot Token 向 Discord 自動取得；也可透過
`DISCORD_PUBLIC_KEY` 手動設定。雲端上線並取得 HTTPS 網址後，在 Discord
Developer Portal 的 General Information 將 Interactions Endpoint URL 設為：

```text
https://你的雲端網址/interactions
```

Discord 會傳送簽章 PING 進行驗證；未通過 Ed25519 驗章的要求會回覆 401。

容器內的資料庫路徑是：

```text
CARD_BOT_DB_PATH=/data/card_bot.sqlite3
```

若沒有掛載 `/data`，雲端重建容器時，自訂牌組與牌局進度會消失。

## Docker 主機（包含 Oracle VM）

主機安裝 Docker 後，在專案根目錄建立只留在主機上的 `.env`：

```dotenv
DISCORD_TOKEN=你的新_Token
```

啟動：

```bash
docker compose up -d --build
docker compose logs -f card-bot
```

`compose.yaml` 已設定自動重啟與持久 Volume。

## Railway

`railway.toml` 和 `Dockerfile` 可直接建置。建置後在 Railway 加入 `DISCORD_TOKEN`，並新增掛載到 `/data` 的 Volume。

## 重啟後

牌桌、玩家、手牌、回合、確認狀態、塔羅進度與狼人殺日夜／討論串狀態都寫入 SQLite。Bot 重啟後會還原它們，並重新接管原訊息的按鈕。

雲端版上線後要關閉本機版，以免兩個程式同時控制機器人。

## Render 免費版：用手機喚醒

Render 的 Free Web Service 不要求加入付款方式。部署完成後會取得：

```text
https://你的服務名稱.onrender.com/
```

把這個網址加到手機主畫面。想玩時先打開它；網頁會自動等待，直到顯示
「機器人已上線」，接著便能回到 Discord 使用指令或 `@` 機器人。

建立服務時可使用根目錄的 `render.yaml`，並只選 `Free`：

- `DISCORD_TOKEN`：Discord Bot Token，必填秘密變數。
- `DISCORD_PUBLIC_KEY`：Developer Portal 的 Application Public Key，建議填入。
- `DISCORD_CLIENT_ID`：Discord Application ID；啟用網站 Discord 登入時填入。
- `DISCORD_CLIENT_SECRET`：Discord OAuth2 Client Secret，只能放在雲端秘密變數，不能提交到 Git。
- `DISCORD_OAUTH_REDIRECT_URI`：完整回呼網址，例如 `https://oreno-tong-card-bot.onrender.com/oauth/callback`。同一網址也必須加入 Developer Portal → OAuth2 → Redirects。
- `PUBLIC_BASE_URL`：網站根網址，例如 `https://oreno-tong-card-bot.onrender.com`。
- `DATABASE_URL`：Neon 免費 Postgres 的連線字串，用來保存未完牌局。
- 不要加入付款方式；若免費額度耗盡，讓服務暫停即可。

Render 免費服務閒置約 15 分鐘後會休眠；下次開喚醒網址即可重新啟動。
第一次喚醒可能需要一些時間，必須等網頁確認已上線後再送 Discord 指令。

Render 免費服務沒有持久磁碟。設定 `DATABASE_URL` 後，牌桌、玩家、手牌、回合、
確認狀態與狼人殺日夜／討論串狀態會存在 Neon，即使 Render 休眠、重啟或重新部署也能復原。自訂故事卡與
自訂神諭卡目前仍存在本機 SQLite，因此重新部署後可能需要重新匯入；內建遊戲不受影響。
