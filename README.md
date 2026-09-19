# Discord 朋友卡牌 Bot

可以在 Discord 文字頻道和朋友玩：

- **大老二**：3～4 人，私人選牌、公開出牌與 Pass。
- **抽鬼牌**：2～8 人，自動消對，只顯示其他玩家的牌數與可抽位置。
- **99**：一般或 Party 模式，可自訂起手牌、中央起始點數及是否加入鬼牌。
- **吹牛**：自由宣告與指定點數模式，支援鬼牌、質疑、失敗額度、俄羅斯輪盤與雙鬼事件。
- **UNO**：一般、Jump-In、連出與 Party；支援疊加、選色、Challenge、喊 UNO、7-0 與 Shuffle Hands。
- **狼人殺**：基本／森林模式、常見人數模板、私人角色空間、日夜流程、遺言、獵人與放逐投票。
- **塔羅**：完整 78 張 RWS 牌義、正逆位、Major-only 與六種牌陣。
- **故事卡**：十種平等素材分類、四種內建靈感組合、場景／自訂抽法與伺服器專屬牌庫。
- **Emoji 神諭**：輸入問題後，從內建 Unicode Emoji 或本伺服器自訂表符中等機率抽 1～10 張；可選目前頻道或私人討論串，不附牌義與解讀。

每個文字頻道可以開一桌。手牌會用 Discord 的「僅你可見」互動訊息顯示，不會公開給其他玩家。

各主要模組都有僅自己可見的說明指令：`/card poker help`、`/card uno help`、`/card werewolf help`、`/card tarot help`、`/card story help`、`/card oracle help`。內容會列出模式差異、設定含義與勝負／使用條件。

> 牌局會寫入 SQLite 或 `DATABASE_URL` 指定的 Postgres；重新啟動後會接續未完成牌局。這個版本只有娛樂用的虛擬卡牌，不含下注或เงินจริง。

## 採用規則

### 大老二

- 牌點由小到大：`3 4 5 6 7 8 9 10 J Q K A 2`。
- 花色由小到大：`♣ 梅花、♦ 方塊、♥ 紅心、♠ 黑桃`。
- 持有 **♣3** 的玩家先出，第一手必須包含 ♣3。
- 每局先隨機排列玩家，再把持有 ♣3 的玩家移到第一位，之後照座位順序輪流出牌。
- 無法平均分配的餘牌，第一張給原始發牌後持有 ♣3 的玩家；其餘依原始手牌的最小牌由小到大分配，且每人至多先補一張。
- 可在開局前用牌桌按鈕選擇是否使用鬼牌。小王、大王大於 2，可作最高單張；兩張鬼牌可一起當一對，但不作百搭牌。
- 可出單張、一對、三條，或五張牌型；房主可在開局前關閉「三條」這個獨立牌型，預設開啟，且不影響葫蘆與鐵支。
- 五張牌型由小到大：順子、同花、葫蘆、鐵支、同花順。
- 順子依上述牌點連續，因此 `J-Q-K-A-2` 有效且最大；`A-2-3-4-5`、`2-3-4-5-6` 無效。
- 同點數的單張與對子以其中最大花色比較；同花先逐張比點數，再比花色。
- 所有人 Pass 後，由最後出牌的人重新領出。有人出完手牌後立即獲勝。

各地大老二規則略有不同；以上規則集中在 `src/card_party_bot/games.py`，之後可以依你們的習慣調整。

### 抽鬼牌

- 使用完整 52 張牌並額外加入一張真正的「鬼牌」，共 53 張；最後持有鬼牌的玩家落敗。
- 發牌後以及每次抽牌後，Bot 都會自動丟棄相同點數的一對牌。
- 依座位順序從下一位仍有牌的玩家手中抽一張。
- 每次開啟抽牌選單時，都會重新隨機打亂對方的隱藏位置，不能靠上次的位置記牌。
- 最後拿著鬼牌的玩家輸。
- 結束時會在當前遊戲聊天室公開宣布勝利玩家與持鬼牌的落敗玩家。

## 1. 建立 Discord Bot

1. 前往 [Discord Developer Portal](https://discord.com/developers/applications)，建立一個 Application。
2. 在 **Bot** 頁面建立 Bot，複製 Token。Token 等同密碼，請勿貼到聊天、提交到 Git，或分享給朋友。
3. 在 **Installation** 設定伺服器安裝，加入 `bot` 與 `applications.commands` scopes。
4. Bot 權限至少選擇：View Channels、Send Messages、Embed Links、Read Message History、Create Public Threads、Create Private Threads、Send Messages in Threads、Pin Messages、Manage Threads、Manage Messages；若要使用 UNO Party 文字代理，再加入 Manage Webhooks。
5. 用安裝連結把 Bot 邀請到你的 Discord 伺服器。

一般遊戲全部使用斜線指令和按鈕，不需要 Message Content Intent。只有 UNO Party 的 Prefix／Suffix 文字懲罰代理需要選擇性開啟此 Intent；未開啟時牌局仍可正常進行。

## 2. 安裝與啟動

### 最簡單：Windows 雙擊啟動

直接雙擊專案內的 `start-bot.cmd`。第一次執行會自動建立環境並安裝套件，接著要求你貼上 Bot Token；輸入時不會顯示字元是正常的。保持黑色視窗開啟，Bot 就會保持在線。關閉視窗則 Bot 離線。

Token 只會寫入本機 `.env`，請勿把該檔案或 Token 傳給任何人。

### 手動安裝

需要 Python 3.11 或以上版本。在這個資料夾執行：

```powershell
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1
python -m pip install -e .
Copy-Item .env.example .env
```

打開 `.env`，填入：

```dotenv
DISCORD_TOKEN=你的_Bot_Token
```

指令採全域註冊，讓任何邀請 Bot 的伺服器都能使用同一份 `/card` 指令。Bot 啟動時也會清除舊版曾建立的伺服器專用副本，避免 Discord 顯示兩組重複指令。

啟動：

```powershell
python -m card_party_bot
```

看到 `Logged in as ...` 後即可回 Discord 使用。

Bot 啟動後會先註冊全域 `/card` 指令，並立即同步到已加入的伺服器。因此第一次啟動後，通常重新打開 Discord 的指令選單就會看到 `/card poker ...`。只有邀請 Bot 或給身分組並不會自行註冊指令；執行中的 Bot 程式才會完成這一步。

在文字頻道直接 `@Oreno Tong`，Bot 也會回覆簡短的自我介紹，方便確認它目前在線。

### 每個伺服器獨立選擇遊戲模組

- 具備「管理伺服器」權限的人可在該伺服器使用 `/card settings`。
- Bot 會私下傳送一條 10 分鐘內有效、只能儲存一次的管理連結。
- 喚醒頁也可用 Discord 登入，以 `identify guilds` 權限一次管理自己有「管理伺服器」權限、且已邀請機器人的多個伺服器。
- 網站登入需在部署環境設定 `DISCORD_CLIENT_ID`、`DISCORD_CLIENT_SECRET` 與 `DISCORD_OAUTH_REDIRECT_URI`；Client Secret 絕不可提交到 Git。
- 管理頁可分別開關大老二、抽鬼牌、99、吹牛、UNO、塔羅、故事卡與 Emoji 神諭；各伺服器的選擇互不影響。
- 所有現有遊戲預設開啟；各伺服器可分別關閉狼人殺或其他不想使用的模組。
- 關閉模組只會阻止建立新的遊戲，不會強制中斷已經開始的牌局。
- 公開喚醒頁不會顯示管理連結；知道喚醒網址的人可以幫忙叫醒 Bot，但無法因此更改伺服器設定。

## 3. 遊玩方式

### 兩種建立牌局方式

- 新手可以使用 `/card poker create` 或 `/card poker create-thread`，直接從 `game` 下拉選單挑大老二、抽鬼牌、99、99 Party 或兩種吹牛。
- 也可直接使用 `/card poker_big_two create`、`/card poker_old_maid create`、`/card poker_99 create`、`/card poker_99_party create`。
- 直接入口的第二段以底線組合完整遊戲／模式，第三段 `create` 是動作；吹牛的新永久識別字尚未命名，所以目前只在快速選單出現，不會沿用舊指令。

- `/card poker create game:大老二`：在目前頻道建桌。
- `/card poker create-thread game:大老二`：自動建立一個獨立遊戲討論串並建桌。
- 大老二牌桌建立後，由房主按 **使用鬼牌／不使用鬼牌**，以及 **使用三條／不使用三條**；開始玩家確認後會鎖定設定。
- 朋友按 **加入**，房主按 **開始確認**；所有玩家按 **確認參加** 後才會自動發牌。
- 開始確認後會鎖定玩家名單，舊的加入／離開按鈕不能再改動名單或取消確認。
- 開局時 Bot 會公布並釘選隨機玩家順序；大老二由 ♣3 持有者排第一。每回合會 @ 下一位玩家。
- **看手牌**：只有按下按鈕的人看得到。
- 大老二輪到你時按 **出牌** 選 1～5 張，或按 **Pass**。
- 抽鬼牌輪到你時按 **抽一張**，或使用 `/card poker draw`，再選擇其中一個隱藏位置。若成功配成一對，頻道只會公開「已丟棄一對牌」，不公開點數或花色。
- 開局順序公告及每次輪到新玩家的訊息都會附上該遊戲的操作按鈕，不必回頭尋找最初的牌桌訊息。
- `/card poker table`：私下查看桌面狀態。
- `/card flip`（掀翻牌桌）：Poker 與 UNO 共用；任何已加入目前牌桌的玩家都能立刻中斷遊戲，但保留所在頻道或討論串。`/card poker flip` 與 `/card uno flip` 保留為別名。
- `/card forget`（遺忘它吧）：Poker 與 UNO 共用；只會在當前討論串沒有進行中的牌局時刪除。若還在遊玩，需先結束或「掀翻牌桌」。Bot 需要「管理討論串」權限；房主資料會保存，Bot 重啟後仍可驗證。`/card poker forget` 與 `/card uno forget` 保留為別名。
- `/card poker close`：房主關桌。

### 99

- 每人預設 5 張、中央預設從 50 開始；直接入口可調整。
- 黑桃 A 與已加入牌組的兩張鬼牌歸零；其他 A 在一般模式為 `+1`。
- 2、3、6、7、8、9 加牌面；4 反轉；5 指定下一位；10 為 ±10；J 為 Pass；Q 為 ±20；K 設為 99。
- 每次出牌後立即補一張；沒有任何合法牌可出者依序淘汰，直到剩一位贏家。
- Party 模式完整保留一般規則，僅追加：非黑桃 A 改成全員手牌逆時針輪轉，7 改成指定另一位玩家交換整手牌。

### 吹牛

- 「自由宣告」：使用完整 54 張牌，每手可蓋 1～4 張並用 `A*2 4*1` 形式自由宣告；開局整理真正四條，收牌後再自動整理。
- 「指定點數」：只用 A／J／Q／K 與雙鬼，Bot 每局隨機指定唯一宣告點數。
- 只有下一位玩家能接受或質疑上一手；實際蓋牌與鬼牌會在質疑時公開結算。

### UNO

- 新手入口：`/card uno create` 或 `/card uno create-thread`，從選單選一般、Jump-In、連出或 Party。
- 直接入口：`/card uno_normal create`、`/card uno_jump_in create`、`/card uno_combo create`、`/card uno_party create`。
- 2～10 人、每人 7 張、隨機順序；第一位出完手牌者立即獲勝，不使用 500 分制。
- 以按鈕／選單操作出牌、抽牌、選色、喊 UNO、抓漏喊與 Wild +4 Challenge。
- 每次出牌後會公開該玩家還剩幾張；打出最後一張前必須先按「UNO！」，手牌不是 1 張卻亂喊也能被其他玩家抓漏喊。
- Party 固定包含 7 指定交換、0 依方向輪轉、Wild Shuffle Hands，以及剩餘手牌最多者作為唯一懲罰對象。
- 牌局、Challenge、待抽張數與 UNO 狀態會保存；Bot 重啟後可接續。

## 狼人殺

- `/card werewolf create` 只能從一般文字頻道建立。
- 房主選基本／森林模式、狼人平票方式、預言家查驗顯示與是否使用遺言。
- 全員確認後建立公開主討論串、私人角色空間、狼人密談與墓園；夜晚主串封存，白天重新開放。
- 目前支援 5～12 人；5 人固定雙狼且沒有預言家，其餘使用文件中的常見模板。
- 牌都蓋著出，公開訊息只顯示宣告張數與點數。下家可按「抓吹牛」，其他玩家也可在放行前抓。
- 如果宣告是假的，出牌者收下整疊；如果是真的，抓錯的玩家收下整疊。最後一手仍可被抓，無人抓或查驗為真才獲勝。

牌局正常結束、被掀翻或關桌時，Bot 會自動取消釘選該局的玩家順序訊息。

同一頻道只能有一桌；要同時玩多桌，請使用不同文字頻道。

### 故事卡

- `/card story three`：人、地、事。
- `/card story full`：人、地、物、事、衝突、氣氛。
- `/card story character`：人、人物特徵、目標、秘密。
- `/card story hook`：事件、衝突、秘密。
- `/card story scene` 或 `/card story custom`：分別設定人、人物特徵、事、時、地、物、衝突、氣氛、目標、秘密的張數；至少一類大於 0。
- 每個抽牌指令可選內建、自訂或混合牌庫；在一般文字頻道使用時會自動建立故事討論串。
- 具備「管理伺服器」權限者可用 `add`、`delete`、`import` 管理自訂卡；匯入支援 JSON 檔或指定分類的多行文字，`list`、`export` 可查看及匯出。

### Emoji 神諭

- `/card oracle draw source:<來源> location:<目前頻道／私人討論串> question:<問題> count:<1～10>`：針對必填問題從指定來源等機率抽取，同一次不重複。
- 選擇私人討論串時，Bot 會在目前文字頻道建立私人討論串並只邀請提問者。
- 正常回覆只顯示原問題與抽中的 Emoji／表符，不提供牌位、牌義或解讀。
- 除原問題與固定欄位標示外，不加名稱、編號、牌位、分類、關鍵字、牌義或解讀。
- 自訂牌庫只接受目前伺服器自己的 Discord 自訂 Emoji，不能把別服 Emoji 加進來；被刪除的 Emoji 抽牌時會自動略過。
- 具備「管理伺服器」權限者可用 `add`、`delete`、`import` 管理自訂卡；`list`、`export` 可查看及匯出。

故事卡、神諭自訂牌庫、撲克牌局與塔羅進度都會保存於
`data/card_bot.sqlite3`，重新啟動後會還原並重新接管原訊息按鈕。可使用
`CARD_BOT_DB_PATH` 指定雲端持久磁碟的路徑。

若要讓 Bot 在電腦關機後仍運作，請參考 [DEPLOY.md](DEPLOY.md)。專案已附
`Dockerfile`、`compose.yaml` 與 `railway.toml`；Token 不會被包進容器。

雲端版採混合 Runtime：小型 Gateway 保留在線狀態與 `@Bot` 自我介紹；
`/card`、按鈕與選單由 `/interactions` HTTP 入口處理，每次操作才載入、更新並儲存牌局。

### 塔羅

- 快速入口：`/card tarot create`，從選單選 RWS 規則、牌陣與目前頻道／私人討論串。
- 直接入口：`/card tarot_rws_daily create`、`tarot_rws_single`、`tarot_rws_three`、`tarot_rws_relationship`、`tarot_rws_celtic`、`tarot_rws_custom`。
- 建立牌局時會顯示一次本局採用的 RWS 規則體系；開始抽牌後不再重複整段規則說明。
- 開始前可洗牌、切牌；開始後由建立者逐張按「抽一張」，完成時列出位置、牌名、正逆位及靜態關鍵字。
- 選擇「私人討論串」時，Bot 會先建立隱藏討論串再把發起者加入；其他未被邀請的一般成員看不到內容。
- Bot 不會把牌面改寫成對人生的確定判斷，也不會宣稱預測必然發生。

## 測試

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
```
