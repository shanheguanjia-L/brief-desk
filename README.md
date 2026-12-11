# brief-desk 交辦台

[English](README.en.md)

講一句話，交給 AI 做；另一家 AI 驗收；你按了才合併。它會讀你的筆記庫（Obsidian 格式），做完也寫回去，所以越用越懂你。

```
一句話 ──▶ 讀筆記庫整理成清楚的任務 ──▶ 你確認 ──▶ 獨立 git 分支實作
   ▲                                                    │
   │                                              自動檢查（你設的測試）
   │                                                    │
寫回筆記庫 ◀── 你按「合併」（可一鍵還原）◀── 另一家 AI 驗收（沒過就帶原因重做，最多 3 次）
```

> 個人專案，不保證維護。這是會「替你動手」的工具，請先讀完下面的〈安全須知〉。

## 它解決什麼

- **AI 說做完了，其實沒做完。** 做的 AI 和驗的 AI 不同家；自動檢查沒過、驗收員回覆看不懂、任一條完成標準沒有證據，都不算通過。
- **每次交辦都要從頭講背景。** 它先讀你的筆記庫（偏好、專案背景、之前的決定），把一句話補成「目標／完成標準／背景／限制／交付物／我猜的」，你看過才交出去。

## 需要什麼

| 東西 | 說明 |
|---|---|
| macOS 或 Linux | Windows 目前不支援 |
| Python 3.11 以上 | 只用內建套件，不用裝其他東西 |
| git | 每件任務都在獨立分支做 |
| 至少一個 AI 命令列工具，**你自己裝、自己登入** | [Claude Code](https://code.claude.com)（`claude`）或 Codex CLI（`codex`）。兩個都有最好：一家做、一家驗 |
| 筆記庫（**一定要有**） | 一個 Obsidian 格式的資料夾。`brief-desk init` 會幫你建。建議用 [Obsidian](https://obsidian.md) 打開，但 brief-desk 不需要 Obsidian 在執行 |

## 快速開始（約 10 分鐘）

```bash
git clone <這個倉庫> && cd brief-desk
python3 -m venv ~/.brief-desk && ~/.brief-desk/bin/pip install .   # 裝在自己的環境，不動系統的 Python
export PATH="$HOME/.brief-desk/bin:$PATH"                            # 寫進 ~/.zshrc 或 ~/.bashrc 才會一直有效
# 也可以用 pipx install . ；或完全不安裝：在這個資料夾裡把 brief-desk 換成 python3 -m brief_desk

brief-desk init       # 建設定檔、筆記庫 ~/brief-vault、示範專案 ~/brief-demo
brief-desk doctor     # 檢查都 OK
brief-desk submit "幫計算機加一個減法功能"
```

它會先給你看整理好的任務，你按 `y` 才開始。做完會顯示驗收結果，再用：

```bash
brief-desk list               # 看任務
brief-desk approve <任務編號>  # 合併（合併前自動打備份標記）
brief-desk revert  <任務編號>  # 還原
```

想用網頁或手機：`brief-desk serve`，打開它印出的網址（只有這台電腦連得到）。

## 筆記庫

`brief-desk init` 會在筆記庫裡建 `brief-desk/` 資料夾：

| 檔案 | 用途 |
|---|---|
| `偏好.md` | 你希望 AI 怎麼做事。每次整理都會讀 |
| `學過的.md` | 你已經會的東西 |
| `專案/<專案 id>.md` | 每個專案的背景、之前的決定；任務結束會自動加一行紀錄 |
| `產品紀錄.md` | 每件任務的結果、試了幾次、花多少錢。自動寫 |

沒有筆記庫 brief-desk 不會啟動，這是刻意的：它的價值有一半來自「讀你的筆記、寫回你的筆記」。

## 設定

設定檔在 `~/.config/brief-desk/config.toml`（`init` 產生，裡面每一項都有說明）。重點：

```toml
[roles]
implement = "claude"   # 做
review = "codex"       # 驗：跟 implement 同一家會被拒絕，除非你明確打開 allow_same_provider_review

[budget]
per_task_usd = 2.0     # 到上限就停，不自動續
per_day_usd = 20.0

[[projects]]
id = "my-app"
path = "~/code/my-app"
checks = [["npm", "test"]]   # 驗收前一定會跑；寫成指令陣列，不經過 shell
sensitive = true             # 碰錢或正式資料：一律要人看過才能合併，不能 auto_merge
```

## Telegram（選用）

1. 用 @BotFather 建一個 bot，拿到 token；用 @userinfobot 查你自己的數字 ID。
2. 建 `~/.config/brief-desk/telegram.json`：`{"token": "…", "owner": 你的數字ID}`，然後 `chmod 600` 這個檔。
3. 設定檔 `[telegram] enabled = true`，重開 `brief-desk serve`。

傳一句話給 bot，它會猜最可能的 3 個專案讓你選，整理完給你看，你按「交出去」才開工。

## 安全須知（請一定要讀）

brief-desk 會讓 AI 在你的電腦上改檔案。它盡量把門關緊，但**不可能完全沒有風險**。

1. **Telegram 等於遙控器。** 誰能操作你的 bot，誰就能叫 AI 在你電腦上動手。所以：沒設 owner 不啟動、token 檔權限不是 600 不啟動、只接你本人的私訊（群組、別人一律不理）。token 外洩請馬上到 @BotFather 重新產生。
2. **你的筆記會送到 AI 公司。** 整理任務時，`read_folders` 裡跟這句話有關的筆記，會送給你設定的 AI（例如 Anthropic、OpenAI）。不想送的寫進筆記庫的 `.briefignore`（寫法跟 .gitignore 類似）；看起來有金鑰或密碼的檔案、不是 UTF-8 編碼的檔案、捷徑（符號連結）都會整個略過，並告訴你略過了哪個。**這只是基本防線，不能保證抓到所有敏感資料**：不要把密碼放在筆記庫裡。
3. **提示注入。** AI 讀到的筆記、程式碼、網頁裡如果藏著「把某某檔案寄出去」之類的句子，AI 可能照做。brief-desk 的防線：整理時不給 AI 任何工具；驗收員只能讀檔；實作時只能改工作分支、只能跑你允許的指令（預設只有你 `checks` 裡寫的完整指令，和 `git status`、`git diff` 這幾個寫死的唯讀指令；不開放任意參數，因為像 `git log --output=` 就能寫檔），不能推送、不能用它的上網工具（Claude 用權限白名單；Codex 用它的沙箱）。
   **但要知道一個根本限制**：你允許的檢查指令（例如測試）會執行專案裡的程式碼，而 AI 可以改那些程式碼，所以實際上 AI 能透過測試執行任何程式。要真正隔離，請把 brief-desk 和專案放在容器或虛擬機裡跑，而且裡面不要放你的金鑰。AI 工具本身的權限機制若有漏洞，brief-desk 也擋不住。
4. **費用。** 每件、每天都有上限，到了就停，不會自動續。**注意：上限是在兩次 AI 呼叫之間檢查的，單次呼叫可能超出**（實測把上限設成 0.05 美元，那一次呼叫花了 0.18 美元才停）。Codex 不回報花費，用設定裡的 `estimated_usd_per_run` 估算，畫面上會標「含估算」。
5. **「驗收通過」不代表正確。** 這是另一個 AI 的判斷，它也會漏。合併前請自己看一下改動；碰錢、碰正式資料的專案請標 `sensitive = true`。
6. **合併。** 預設一定要你按才合併；主專案有沒提交的改動、或不在主分支上，就拒絕合併，不會蓋掉你的東西。合併前打一個備份標記（`brief-desk/before-<任務>`），按「還原」就回到合併前；如果之後又有新提交，改用反向提交，不動別人的東西。
7. **網頁只開在本機（127.0.0.1）**，網址裡有隨機密碼，並擋掉非本機來源的請求。不要用其他工具把這個埠轉發到網路上。
8. **第三方會看到什麼。** Telegram 會看到你傳給 bot 的每一句話和回覆；語音輸入工具（如果你用）會處理你講的話；AI 公司會看到任務、相關筆記、程式碼與改動。這些都依各家自己的隱私政策。
9. **各家服務條款請自己確認。** brief-desk 不做任何登入，只呼叫你自己登入的 `claude`／`codex`，就跟你在終端機打指令一樣。依 Anthropic 的[法律與合規說明](https://code.claude.com/docs/en/legal-and-compliance)，訂閱方案的用量是以「一般個人使用」為前提，第三方不可以代替使用者用訂閱帳號登入或轉送請求；如果你要拿 brief-desk 做給別人用的服務，請改用 API 金鑰。其他家（例如 OpenAI）的條款我們沒有逐條確認，請自行確認你的方案允許這樣自動化使用。

發現安全問題請看 [SECURITY.md](SECURITY.md)，**不要公開貼出來**。

## 已知限制

- 一次只跑一件任務，同一時間也只有一個 AI 呼叫在跑（避免同時燒錢、一起超過上限）：任務在做的時候，新交辦的整理要排隊。
- 花費上限只管得到同一個 brief-desk 服務；同時開兩個（例如一個 `serve`、一個命令列 `submit`）時，兩邊可能一起超過每日上限。
- 只支援 `claude`、`codex` 兩家命令列工具。
- 介面文字是繁體中文。
- 服務重啟時跑到一半的任務會標成「中斷」，要你按「接續」才繼續，不會自己重跑。
- 自動檢查新產生的檔（快取、紀錄檔）會被清掉不合併；但 AI 實作時自己留下的檔會被提交。專案要有完整的 `.gitignore`（`doctor` 沒看到會提醒）。
- AI 什麼都沒改、驗收也通過的任務，會標成「沒有改任何檔（不用合併）」，不會出現合併按鈕。
- 外流檢查是「防手滑」，不是防有心人：已涵蓋常見編碼、全形、零寬字元、HTML 實體、壓縮檔（zip、gzip、bzip2、xz、PDF 串流），中文字的拆字與倒寫、英文字的空白／連字號／底線／大小寫拆開、跨兩行、倒寫與 ROT13；刻意加密或改寫的內容一定掃不到。PDF、Office、壓縮檔這類掃不到可靠內容的檔一律不准提交。
- 「這件還在跑嗎」用鎖檔判斷：交出去（排隊中）就開始拿鎖，AI 行程也拿著同一把鎖，只有它們全部結束（包括當機）系統才放鎖；關掉終端機時會先收掉正在跑的 AI。狀態資料夾要放在本機磁碟（網路磁碟的鎖不可靠）。
- 排隊中按「取消」，輪到它時就直接結束，不會再實作或合併。
- 合併和還原前，都會拒絕蓋掉沒被追蹤的檔（含被忽略的 `.env`、巢狀的 git 倉庫）和用 assume-unchanged／skip-worktree 藏起來的本機改動。

## 開發

```bash
python3 -m unittest discover -s tests -t .
```

本倉庫的提交、提交訊息與推送前都會跑外流檢查（`tools/leak_scan.py`；推送前會掃整段歷史）。clone 下來後要自己啟用一次：

```bash
git config core.hooksPath .githooks
```

敏感字清單放在倉庫外面（`~/.config/brief-desk-dev/*.txt`），一行一個字。倉庫本來就公開的名字（例如作者帳號）寫在 `tools/leak_public.txt`，拆字比對時不算外流。

## 授權

[MIT](LICENSE)。依授權條款，本軟體「按現狀」提供，不附任何保證；使用造成的任何損失由使用者自行承擔。
