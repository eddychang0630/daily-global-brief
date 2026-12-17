# 🌐 每日國際早報（Daily Global Brief）

自動化全球時事整理系統：每天早上 07:30（台灣時間）自動抓取國際權威媒體 RSS 與全球災害即時資料，交由 **Gemini AI 總編輯** 去重、篩選、翻譯為繁體中文重點與影響分析，並透過 **LINE 官方帳號 Flex Message 滑動卡片** 推播到手機，同時自動產出 **純靜態網頁版完整日報與歷史存檔（GitHub Pages）**。

---

## 📰 六大精選板塊與關注區域

1. **🌋 全球重大災害與極端氣候**：GDACS 全球災害預警、USGS 地震即時資料（全球 M5.5+、東亞/台灣周邊 M5.0+）、ReliefWeb。
2. **🌍 地緣政治與國際安全**：BBC World、Al Jazeera、NPR、Google News World。
3. **🧠 各大 AI 模型最新動態**：OpenAI (GPT)、Google DeepMind (Gemini)、Anthropic (Claude)、Meta (Llama)、xAI (Grok)、DeepSeek、Qwen、Mistral、Hugging Face 官方部落格與模型新聞。
4. **💻 科技、半導體與算力基建**：TechCrunch、The Verge、Ars Technica、Hacker News、NVIDIA/TSMC 與資料中心供應鏈。
5. **📈 美股與全球總經財經**：CNBC、MarketWatch、Financial Times、BBC Business、聯準會/美股/日本央行專項追蹤。
6. **🇹🇼 外媒視角看台灣**：國際媒體提及 Taiwan / TSMC / 台海之重點報導與 Taipei Times。

重點區域覆蓋：**美國、中國、日本、歐盟/英國、中東、印太（韓國/印度/東南亞）、台灣**。

---

## 🔒 公開 GitHub Pages 資安防護設計（零金鑰外流、零攻擊面）

本專案從架構層面避免任何機密外流或 API 被濫用：

1. **純靜態 HTML，無後端與前端 API 呼叫**：`docs/` 內只有靜態新聞網頁與公開新聞 JSON，**不含任何 API Key、Token、LINE User ID 或可被呼叫的後端端點**，外部無法透過網頁攻擊或盜用你的額度。
2. **所有金鑰強制隔離**：本機使用 `.env`（已列入 `.gitignore`）；雲端全部存於 **GitHub Repository Secrets**，程式碼完全不寫死金鑰。
3. **CI 推送前自動資安閘門**：GitHub Actions 每次 commit 前會強制執行 `python -m src.main --scan-only`，掃描 `docs/` 是否誤含金鑰或 Token 特徵，若偵測到異常直接中止；且僅 `git add docs/`，絕不使用 `git add .`。
4. **嚴防 XSS 與偽造連結**：
   - 所有輸出至 HTML 的文字均經 `html.escape` 轉義，網頁內建嚴格 `Content-Security-Policy (CSP)`。
   - AI 產出的每一條網址都會與真實抓回的 RSS URL 比對驗證，且僅允許 `http://` 與 `https://`，杜絕 `javascript:` 注入或 AI 幻覺假連結。
5. **Workflow 觸發權限最小化**：僅允許 `schedule`（定時排程）與 `workflow_dispatch`（僅限倉庫擁有者手動按），**絕不開啟 `pull_request` 觸發**，防止外人發 PR 試圖竊取 Secrets。
6. **日誌遮罩**：所有錯誤日誌均經過 `redact_secrets()` 處理，防止例外訊息意外印出憑證。

---

## 🚀 快速開始（本機安裝與測試）

### 1. 安裝 Python 套件
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

### 2. 免金鑰預覽測試（驗證抓取＋網頁版型＋LINE 卡片結構）
```powershell
python -m src.main --mock --dry-run
```
執行完成後，直接用瀏覽器打開 `docs/index.html` 即可看到即時抓取新聞渲染出的網頁版早報！

### 3. 申請兩組免費 API 金鑰

#### (A) Google Gemini API Key
1. 前往 [Google AI Studio](https://aistudio.google.com/apikey) 登入 Google 帳號。
2. 點選 **Create API key**，複製金鑰。

#### (B) LINE Messaging API（個人官方帳號）
1. 前往 [LINE Developers Console](https://developers.line.biz/console/) 登入。
2. 建立一個 Provider → 建立一個 **Messaging API** Channel（名稱可取「我的每日國際早報」）。
3. 進入該 Channel 的 **Messaging API** 分頁：
   - 掃描 QR Code 把這個官方帳號加為好友。
   - 在最下方 **Channel access token (long-lived)** 點 **Issue** 取得 Token。
4. 進入 **Basic settings** 分頁：
   - 捲到最下方 **Your user ID**（`U` 開頭的 33 碼字串），複製下來就是 `LINE_USER_ID`。
5. （建議）前往 [LINE Official Account Manager](https://manager.line.biz/) → 設定 → 回應設定 → 關閉「自動回應訊息」，避免平時誤傳訊息收到制式回覆。

### 4. 填入本機 `.env` 並執行完整測試
```powershell
Copy-Item .env.example .env
```
編輯 `.env` 填入 `GEMINI_API_KEY`、`LINE_CHANNEL_ACCESS_TOKEN`、`LINE_USER_ID`，接著執行：
```powershell
python -m src.main
```
幾秒後你的手機 LINE 就會收到一組 6 張可左右滑動的早報卡片（只消耗 **1 則** 免費額度，每月 200 則免費額度完全夠用）！

---

## ☁️ 上線 GitHub Actions + GitHub Pages（免開電腦全自動）

1. 在 GitHub 建立一個 **Public** 倉庫（例如 `daily-global-brief`）。
2. 將本機程式碼推上 GitHub（`.env` 已被 `.gitignore` 保護，推之前可用 `git status` 確認沒有 `.env`）：
   ```powershell
   git init
   git add .
   git status   # 再次確認 .env 不在清單中！
   git commit -m "init: daily global news briefing"
   git branch -M main
   git remote add origin https://github.com/你的帳號/daily-global-brief.git
   git push -u origin main
   ```
3. 到 GitHub 倉庫的 **Settings → Secrets and variables → Actions**：
   - 在 **Secrets** 分頁新增 3 個機密變數：
     - `GEMINI_API_KEY`
     - `LINE_CHANNEL_ACCESS_TOKEN`
     - `LINE_USER_ID`
   - 在 **Variables** 分頁新增 1 個公開變數（讓 LINE 卡片附上網頁連結）：
     - `PUBLIC_SITE_URL` = `https://你的帳號.github.io/daily-global-brief`
4. 開啟 GitHub Pages：
   - 到 **Settings → Pages** → Source 選 **Deploy from a branch** → Branch 選 `main`、資料夾選 `/docs` → Save。
5. 手動測試跑一次：
   - 到 **Actions** 分頁 → 點左側 **Daily Global News Briefing** → 點 **Run workflow**！
   - 之後每天台灣時間早上 **07:30** 就會自動準時推播到你手機，並同步更新網頁存檔。

---

## 🛠️ 自訂調整

- **增減新聞來源 / 調整每板塊則數 / 調整地震門檻**：直接編輯 `config/sources.yaml`。
- **調整推播時間**：修改 `.github/workflows/daily_briefing.yml` 的 `cron`（注意 GitHub Actions 使用 UTC 時間，台灣時間減 8 小時）。
- **只想要私密不公開網頁**：改用 Private 倉庫並在 workflow 中加上 `--skip-web`，一樣每天免費自動推播 LINE！
