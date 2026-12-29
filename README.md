# ✈️ 機票低價看盤室 & 雷達 (GitHub Actions + GitHub Pages + Discord)

全自動雲端機票追蹤＋股市風格看盤系統：關掉電腦也能透過 **GitHub Actions** 每天定時掃描兩次（台北時間 **09:17 / 21:17**），持續累積未來一整年的來回票價存入 SQLite 歷史資料庫，並自動更新靜態看盤資料 [`docs/data/market.json`](docs/data/market.json)。當票價跌破 **`年均價 (Mean) - 2 × 標準差 (SD)`（布林通道下軌）** 時，立刻發送 Discord 通知，每週日晚間自動送出週趨勢摘要。

---

## ✨ 預設追蹤條件（10 國精選，可於 [`config.toml`](config.toml) 自由增減）

- **出發機場**：`TPE`（桃園國際機場，支援單一目的地覆蓋出發地）
- **停留天數**：`5～8` 天（來回）
- **轉機限制**：`ANY`（不限制轉機次數）
- **艙等／人數／幣別**：經濟艙、1 位成人、`TWD` 台幣
- **預設 10 個國家／機場**（可於看盤室勾選對比，也能直接增減）：
  - **南亞／中亞／東北亞探索**：斯里蘭卡 (`CMB`)、哈薩克 (`ALA`)、烏茲別克 (`TAS`)、蒙古 (`UBN`)
  - **日韓熱門**：東京 (`NRT`)、大阪 (`KIX`)、首爾 (`ICN`)
  - **東南亞**：曼谷 (`BKK`)
  - **歐洲**：蒙特內哥羅 (`TGD`)、倫敦 (`LHR`)
- **可切換資料來源**：預設免費直連 Google Flights (`google_flights_free`)，可一鍵切換為 `serpapi`、`searchapi`、`amadeus` 或設定自動備援 `fallback`

---

## 🚀 5 分鐘上線設定清單

### 1. 建立 GitHub Repository
將此專案推送到你的 GitHub（建議設為 **Public** 或 **Private** 皆可；Public 享有免費無限制 GitHub Actions 分鐘數與免費 GitHub Pages，Private 帳號每月也有 2,000 分鐘免費額度）。

### 2. 建立 Discord Webhook 並填入 GitHub Secrets
1. 在你的 Discord 伺服器選擇要收通知的頻道 → 點右側齒輪「**編輯頻道**」
2. 左側選單選「**整合**」→「**Webhook**」→「**新 Webhook**」→ 點「**複製 Webhook 網址**」
3. 到 GitHub Repository 頁面：
   `Settings` → `Secrets and variables` → `Actions` → `Secrets` 分頁 → 點 **New repository secret**
   - Name 填入：`DISCORD_WEBHOOK_URL`
   - Secret 貼上剛複製的 Discord Webhook 網址

### 3. 測試第一次執行
1. 到 GitHub Repository 的 **`Actions`** 分頁 → 左側選 **`Flight Deal Tracker`**
2. 若上方出現提示要求啟用 Workflow，點綠色按鈕啟用
3. 點右側 **`Run workflow`**：
   - 第一次先將 `mode` 選為 **`test_discord`** 執行，確認 Discord 收到「✅ 機票低價追蹤器連線測試成功」
   - 接著跑一次 `mode = normal`，就會建立第一批全年真實票價並更新 `data/flight_prices.db` 與 `docs/data/market.json`

---

## 📈 開啟免費機票看盤室（GitHub Pages）

1. 在 GitHub Repository 頁面點 **`Settings`** → 左側 **`Pages`**
2. **Build and deployment** → Source 選 **`Deploy from a branch`**
3. Branch 選 **`main`**、資料夾選 **`/docs`**，按 **Save**
4. 等約 1 分鐘後，畫面上方就會顯示你的專屬網址（`https://<你的帳號>.github.io/<repo名稱>/`），手機或電腦都能隨時打開看盤！

### 看盤室功能亮點
- **自選股報價清單（左側）**：支援關鍵字搜尋、區域篩選、只看破下軌買點，並可用勾選框自選要列入比較的國家。
- **布林通道主圖（TradingView 風格）**：顯示 `Mean` 均線、`±N·SD` 通道帶、破下軌買進點標記；支援切換「全年出發日曲線 / 歷史採集走勢」、切換 `5/6/7/8` 天停留天數、拖曳 **SD 門檻滑桿 (`1.0–3.0`)** 即時試算買點。
- **月份價格熱力圖 & 買進訊號快訊**：橫向比較已勾選國家的便宜月份，或直接從訊號表一鍵跳轉 Google Flights 查票。
- **⚙️ 自訂航線管理（出發地＋目的地）**：支援在網頁上直接新增／編輯／開關／刪除完整航線（可自訂不同出發地如 `TPE`、`KHH`、`TSA` 與任意 3 碼目的地 IATA），提供三種更新方式：
  1. **看盤室一鍵同步回 GitHub**（填入僅存本機瀏覽器的 Fine-Grained Token，一鍵更新 `config.toml` 並自動觸發抓價）
  2. **GitHub Actions 免改檔表單**：到 **`Actions`** → **`Manage Flight Routes`** → **`Run workflow`**，直接填寫出發地、目的地、名稱與區域即可自動新增／移除／停用並立即抓價
  3. **複製 TOML / 本機 CLI**：複製產生的 `[[destinations]]` 片段貼回 [`config.toml`](config.toml)，或於本機執行 `python -m src.manage_routes add --origin KHH --destination FUK --name "高雄 → 福岡"`

---

## 🔄 如何切換查票資料來源（可切換架構）

| Provider 名稱 | 費用／額度 | 需要設定的 GitHub Secrets | 切換方式 |
|---|---|---|---|
| `google_flights_free`（預設） | **完全免費**（免 API Key） | 無 | 預設即啟用 |
| `serpapi` | 免費方案 250 次/月；付費約 \$50/5000 次 | `SERPAPI_API_KEY` | 在 Actions **Variables** 新增 `FLIGHT_PROVIDER = serpapi` |
| `searchapi` | 免費試用後付費方案 | `SEARCHAPI_API_KEY` | 在 Actions **Variables** 新增 `FLIGHT_PROVIDER = searchapi` |
| `amadeus` | 開發者測試環境免費額度（約 2,000 次/月） | `AMADEUS_CLIENT_ID`、`AMADEUS_CLIENT_SECRET`（可選 Variable `AMADEUS_ENV=production`） | 在 Actions **Variables** 新增 `FLIGHT_PROVIDER = amadeus` |
| `mock` | 離線假資料（測試用） | 無 | CLI 加 `--provider mock` |

---

## 💻 本機開發與測試

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# 執行完整單元與整合測試（零網路依賴）
python -m unittest discover -s tests -v

# 重新產生 GitHub Pages 看盤室展示資料（docs/data/market.json）
python -m src.main --export-demo-dashboard

# 依據真實歷史資料重建公開機票優惠網站（首頁 + 熱門航線 SEO 專頁 + 隱私頁 + 看盤室）
python -m src.site_builder

# 啟動本機預覽伺服器（支援 /taipei-to-tokyo-cheap-flights 等乾淨網址）
python -m src.site_builder --serve --port 8000

# 使用 mock 資料進行完整流程 Dry-Run（含週摘要預覽，不寫入 data/）
python -m src.main --provider mock --dry-run --no-save --weekly-summary
```

## 🌐 公開機票優惠網站與商業化設定（Go-Live 前預備）

- **公開首頁 (`/`)**：預設瀏覽全部最新機票優惠，並於瀏覽器即時篩選出發機場（`TPE`、`KHH`、`RMQ`）、目的地、停留天數與折扣等級；資料庫尚無報價之機場／航線均誠實標示為資料尚缺。
- **熱門目的地 SEO 專頁**：針對資料最完整的 5–10 個航線自動產生易讀網址（例如 `/taipei-to-tokyo-cheap-flights/`、`/taipei-to-osaka-cheap-flights/`），內含真實最低價、年均價、月份最低價表、近 3 週走勢圖與降價提醒表單。
- **降價提醒表單 (`#alerts`)**：免帳號、免付費，支援選擇出發機場與追蹤目的地並驗證輸入；於 [`docs/site-config.js`](docs/site-config.js) 填入表單服務端點（如 Formspree / Cloudflare Worker）即可正式上線寄信。
- **廣告版位、聯盟連結與揭露**：全站每頁皆含 CLS 預留廣告版位、可見聯盟行銷揭露與隱私權聲明（另附 `/privacy/` 專頁）；正式上線前請於 [`docs/site-config.js`](docs/site-config.js) 填入審核通過的廣告聯播網與聯盟追蹤 ID。
- **進階布林通道看盤室 (`/terminal/`)**：保留完整 TradingView 風格布林通道圖表與自訂航線同步功能。
