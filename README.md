# Bilibili Live Streaming Recorder (blrec-custom)

基於 [acgnhiki/blrec](https://github.com/acgnhiki/blrec)（`v2.0.0-beta.5`）深度翻新與強化穩定性的 B 站直播自動錄製工具（目前版本 **`v3.13.0`**，主分支 `master`）。

支援自動開播錄製、同步彈幕、無縫拼接、自動轉檔、硬碟空間回收與事件通知，並內建全新繁體中文網頁控制台與即時日誌檢視，即使背景常駐（無黑窗）掛機，也能只靠瀏覽器掌握多個直播間狀態。

## 畫面預覽

<table>
  <tr>
    <td align="center" width="33%"><img alt="盯台總覽（卡片模式）" src="docs/screenshots/tasks-cards.png" /><br /><sub>盯台總覽（卡片模式）</sub></td>
    <td align="center" width="33%"><img alt="盯台總覽（清單模式）" src="docs/screenshots/tasks-list.png" /><br /><sub>盯台總覽（清單模式）</sub></td>
    <td align="center" width="33%"><img alt="全站錄製歷史" src="docs/screenshots/history-overview.png" /><br /><sub>全站錄製歷史</sub></td>
  </tr>
  <tr>
    <td align="center" width="33%"><img alt="主播個人歷史與流水佔比" src="docs/screenshots/streamer-history.png" /><br /><sub>主播個人歷史與流水佔比</sub></td>
    <td align="center" width="33%"><img alt="即時日誌（跨檔最近 300 筆）" src="docs/screenshots/logs.png" /><br /><sub>即時日誌（跨檔最近 300 筆）</sub></td>
    <td align="center" width="33%"><img alt="關於與遠端自動更新" src="docs/screenshots/about-update.png" /><br /><sub>關於與遠端自動更新</sub></td>
  </tr>
</table>

---

## 主要特色

- **全新繁體中文網頁控制台**：支援深／淺色主題、手機直屏深度適配、卡片／清單雙視圖與頂部全域狀態列；內建即時日誌頁（`/logs`）取代黑窗，支援自動跨檔載入最近 300 筆紀錄、主播卡片與個人歷史頁直連及一鍵開啟本機日誌檔／資料夾。
- **彈性錄製控制與原畫保護**：支援全域／單房「依標題自動跳過錄製」（關鍵字與正規表示式，中途命中停錄並保留已錄檔）、直播中「本場不錄」（保留前段影片轉檔或清理半成品二選一、預設勾選「主播改標題後自動恢復錄製」、全程不斷線背景收存彈幕並於卡片即時顯示已收彈幕數），以及「跳過恢復優先維持真原畫」與跳過期間每 25 分鐘靜默保活；同步支援單房獨立存檔目錄覆寫與輸出檔名轉台灣繁體（`s2tw` 僅轉字體）。
- **三段式 H.265（HEVC）省硬碟策略**：全域與單房錄製設定支援三種編碼策略——`關閉（維持 H.264）`、`僅二壓時切 H.265`、`優先使用 H.265（省硬碟）`，遇 H.265 節點異常自動熔斷 15 分鐘退回 H.264；每次開播自動於日誌紀錄該房是否提供 H.265 串流，方便按需求為個別主播節省硬碟寫入量。
- **三層彈幕防護與即時落盤**：錄影與跳過期間自動啟用主備雙線搶抓與交易號優先去重（防連點小禮物誤去重與匿名彈幕誤殺）；壞節點跨房冷卻 60 秒實現 0.3 秒內極速切線，並於背景自動無縫回切新加坡主節點；雙線齊斷超過 1 秒自動補抓歷史彈幕與醒目留言；彈幕 `.xml` 每 5 秒即時寫盤並支援瀏覽器表格預覽。
- **錄製歷史、大航海三級與離線流水統計**：內建全站與主播個人歷史頁，涵蓋開播月曆＋12 個月快切列（清晰區分已錄製與天藍色跳過時段）、獨立統計累計錄製時長與主播開播總時長、大航海細分總督／提督／艦長三級與年艦分開統計、三色流水比例條（固定艦長 → SC → 禮物）、自動排除人氣紅包灌水、未開播離線流水自動記帳、彈幕自動壓縮封存、觀眾反查（整合在線與離線紀錄）、直播改標題時間軸、「曾跳過後恢復」標記與雙速率趨勢曲線；同場跨重啟自動續接並持久化記住跳過狀態。
- **無損轉檔、分段合併與影片體檢**：後處理佇列持久化支援斷電續轉與一鍵重試；歷史頁內建「手動無損轉 MP4」與「分段無損合併（影片無損拼接＋彈幕時間軸自動平移合併）」，並於盯台總覽內建「影片體檢／雙檔比對」（MPV 斷點預覽、安全移至資源回收桶）。
- **多線路容錯與 Cookie 憑證監控**：Multi-CDN 智慧選路與對沖下載、畫質自動回退（含 `25000`／`30000` 高畫質代碼）、錄製假死自動重啟與下播保底後處理；定時監控 B 站 Cookie 有效期（7 天／3 天／1 天／過期提醒）並於系統設定頁提供四色憑證健康徽章。
- **提早空間預警與跨磁碟備用搬移**：錄製期間自動預留 1.2 倍轉檔緩衝空間，同步監控主目錄與各單房自訂存檔目錄所在磁碟，低於水位時可自動安全搬移舊錄播至備用硬碟（複製驗大小後才刪原檔，備用碟滿時僅告警不刪檔），並內建空間回收排除保護名單避免誤刪錄製或轉檔中檔案。
- **遠端更新與失敗自動還原**：網頁「關於」頁支援檢查新版與預約下播自動套用，更新前驗校雜湊並備份舊版，啟動異常自動還原上線。
- **封面自動補齊 16:9**：因應部分直播封面非 16:9 的狀況（[相關說明](https://www.bilibili.com/video/BV1R9hd6aEwG/)），支援於錄製封面設定內獨立開關，透過 FFmpeg 自動將非 16:9 封面補齊為 16:9（逾時則降級保留原圖）。

  | 原始封面（非 16:9） | 自動補齊 16:9 |
  | :---: | :---: |
  | <img height="200" alt="【七海Nana7mi】封面-7" src="https://github.com/user-attachments/assets/9173a69a-4b73-4dab-9782-8b2a143bd3a1" /> | <img height="200" alt="【七海Nana7mi】封面-7_改" src="https://github.com/user-attachments/assets/c7246d6c-4e4f-4e6c-b87c-49f4f700733c" /> |

  <sub>示例封面主播：[七海Nana7mi](https://space.bilibili.com/434334701)</sub>
- **完整基礎錄播能力**：時間軸修復、自動分段、FLV 關鍵幀中繼資料寫入、FFmpeg 自動轉 MP4、多管道事件通知（Email / ServerChan / PushDeer / pushplus / Telegram / Bark）與 Webhook／REST API。

> 各版本完整更新紀錄請見 **[CHANGELOG.md](CHANGELOG.md)** 與 [Releases](https://github.com/Kerrychencl/blrec-custom/releases)。

---

## 快速開始（Windows 免安裝綠色版，推薦）

支援 Windows 10+ 或 Windows Server 2016+，壓縮包已內建獨立 Python 執行環境、`ffmpeg` 與 `ffprobe`（影片體檢點擊跳轉預覽所需之 `mpv` 為選用）。

- **首次安裝**：
  1. 前往 [Releases](https://github.com/Kerrychencl/blrec-custom/releases) 下載 `blrec-custom-v3.13.0-win64.zip`。
  2. 解壓縮後執行 `run.bat`（或直接執行 `run.ps1`）。
  3. 瀏覽器會自動開啟 `http://localhost:2233`。
- **從舊版升級**：
  1. 先完整關閉舊版程式，避免連接埠衝突。
  2. 將舊目錄中的 `settings.toml` 複製到新版目錄覆蓋。
  3. 執行新版目錄的 `run.bat` 啟動。
- **移除方式**：關閉程式後直接刪除資料夾即可。

> `run.bat` 會呼叫 `run.ps1` 啟動（內建退出碼 `75` 自動重啟看門狗）；如需修改連接埠或加入進階環境變數，請直接編輯 `run.ps1`。

### 安全提醒

- **預設僅限本機存取**：新版網頁介面以本機自用為定位，**未內建登入或 API Key 輸入畫面**，`run.ps1` 預設綁定 `127.0.0.1:2233` 且不啟用 API Key。
- **區網或外網存取**：請勿直接將未受保護的 `2233` 連接埠暴露於公網，建議透過 HTTPS 反向代理（Nginx、Caddy）或 VPN（如 Tailscale）控管存取。

---

## 進階說明（點擊展開）

<details>
<summary>完整功能與設定手冊</summary>

### 1. 錄製控制、跳過規則與原畫保護

- **依標題自動跳過錄製**：於「系統設定 → 錄製」或「單房設定 → 錄製」填寫多行標題不錄製規則（支援一般關鍵字與正規表示式，支援即時語法驗證）。開播、直播中途改標題或修改規則皆即時生效；中途命中會停錄並保留已錄檔案。
- **本場不錄（手動跳過）**：主播開播時於卡片或清單點擊「本場不錄」，可二選一「停止並保留已錄檔案（前段影片照常轉 MP4）」或「停止並刪除已錄檔案（清掉半成品，僅留內部彈幕與流水）」。彈窗預設勾選「主播改標題後自動恢復錄製」，主播換回想錄的主題即可自動續錄；亦可隨時手動按「恢復錄製」無縫接回同一場紀錄（歷史會標註「曾跳過後恢復」）。
- **原畫保護與靜默保活**：於「系統設定／單房設定 → 錄製」提供「跳過恢復優先維持真原畫」（預設開啟）。開播取到真原畫後，手動跳過期間會每 25 分鐘靜默保活一次，中途恢復錄製時先實測原畫網址是否仍可用，儘量不掉成二壓（可透過環境變數 `BLREC_ORIGIN_KEEPALIVE=0` 關閉保活）。
- **單房存檔目錄與檔名繁化**：單房「檔案輸出」可覆寫獨立存檔路徑；全域與單房皆可開啟「檔名轉台灣繁體（僅轉字體）」（`s2tw`，只轉字體不改慣用詞與資料庫原名）。

### 2. 三段式 H.265（HEVC）省硬碟策略

- 於「系統設定 → 錄製」或「單房設定 → 錄製」可切換 **H.265 編碼策略**：
  - **`關閉（維持 H.264）`**（預設）：維持原本 H.264 錄製邏輯。
  - **`僅二壓時切 H.265`**：拿到真原畫時照常錄真原畫，若該場已被 B 站壓成 `_bluray` 二壓流則改抓更省空間且畫質更好的 H.265。
  - **`優先使用 H.265（省硬碟）`**：只要房間提供 H.265 即優先抓取，以最小磁碟寫入量延長硬碟壽命。
- 若 H.265 節點回傳連續 HTTP 404，會自動熔斷 15 分鐘退回 H.264 不影響開錄；每次開播亦會於日誌紀錄該房是否支援 H.265，方便評估各房間適用策略。

### 3. 彈幕防護、即時寫盤與離線工具

- **三層彈幕防護**：開錄與純彈幕跳過期間自動啟用主備雙線搶抓並統一去重；壞節點跨房冷卻 60 秒加速切線、背景自動測通無縫回切新加坡主節點；雙線同時中斷超過 1 秒恢復後自動於背景補抓歷史彈幕與醒目留言。
- **即時寫盤與卡片顯示**：彈幕 `.xml` 每 5 秒落盤一次，跳過錄製期間可直接檢視持續成長的彈幕檔，卡片同步顯示已收彈幕數。
- **離線處理工具**：[tools/danmaku](tools/danmaku/README.md) 提供離線 `.xml` 樣式注入、時間裁切與平移；[tools/danmaku-viewer](tools/danmaku-viewer/README.md) 提供 Windows 右鍵 Edge 表格檢視與 MPV 時間點跳轉。

### 4. 錄製歷史、大航海三級與離線流水

- **全站與主播個人歷史**：提供區間切換（近 7 天／30 天／90 天／1 年／全部）、統一狀態篩選（錄製中／正常結束／異常中斷／跳過錄製／手動停止）、開播月曆與 12 個月快切長條、錄製時長與開播總時長分離顯示、雙速率曲線與直播中途改標題時間軸；主播頁頂部提供「查看日誌」一鍵篩選該房日誌。
- **流水與大航海口徑**：大航海細分為總督、提督、艦長三級（有出現才顯示），懸停提示將一般上艦與年艦／年提／年總督分開計數；人氣紅包自動排除於流水之外（觀眾反查仍保留並標註「不計入流水」）。
- **未開播離線流水**：下播待機期間收到的上艦、醒目留言與付費禮物會自動存入離線流水，計入主播區間預估總流水（滑鼠懸停即見在線／離線拆帳），並可於「觀眾反查」查閱完整明細。

### 5. 轉檔、分段合併、影片體檢與空間管理

- **後處理與補救工具**：支援斷電續轉與網頁一鍵重試失敗項目；歷史頁內建「手動無損轉 MP4」與「分段無損合併（影片拼接＋彈幕時間軸平移合併）」；盯台總覽內建「影片體檢／雙檔比對」（可設定 MPV 路徑一鍵跳轉斷點預覽，淘汰檔移至資源回收桶）。
- **硬碟空間與憑證保護**：錄製期間預留 1.2 倍轉檔緩衝並納管所有單房自訂目錄磁碟，支援自動搬移至備用碟（驗大小後刪原檔、滿碟只告警不刪檔）；「系統設定 → 網路請求 / Cookie」頂部提供四色憑證健康徽章與到期提醒。

</details>

<details>
<summary>其他安裝方式（Python .whl）、命令列與 API</summary>

### Python 套件安裝（`.whl`）

事前準備：`Python 3.8+`（建議 `3.10` 或 `3.11`）、`ffmpeg`、`ffprobe`。

> 請勿直接執行 `pip install blrec`，該指令會安裝 PyPI 上的上游原版而非本客製版。

### 外部工具依賴對照

| 工具 | 是否必要 | 免安裝綠色版 | 對應功能說明 |
| --- | --- | --- | --- |
| `Python 3.8+` | 必要 | 已內建 | 核心程式與網頁後端（建議 `3.10` 或 `3.11`） |
| `ffmpeg` | 必要 | 已內建 | 自動／手動無損轉 MP4、分段無損合併、封面轉 16:9 |
| `ffprobe` | 必要 | 已內建 | 串流偵測、影片體檢、時長探測與分段相容性檢查（通常隨 `ffmpeg` 附帶） |
| `mpv` | 選用 | 需另行安裝 | 僅用於「影片體檢」點擊異常時間點直接跳轉預覽；可透過 `BLREC_MPV_PATH` 指定路徑，未安裝不影響錄製與轉檔 |

> 若從原始碼或 `.whl` 安裝且未將 `ffmpeg`／`ffprobe` 加入系統 `PATH`，自動轉檔、手動無損轉 MP4、分段無損合併與影片體檢都會無法運作。
> 離線彈幕 XML 處理工具（轉網頁檢視樣式、裁切、平移）位於 [tools/danmaku](tools/danmaku/README.md)；本機右鍵彈幕檢視器（Edge 開啟＋MPV 跳轉）位於 [tools/danmaku-viewer](tools/danmaku-viewer/README.md)，均僅需 Python 標準函式庫。

```bash
# 從 Releases 下載對應版本的 .whl 後安裝或升級
pip install blrec-3.13.0-py3-none-any.whl --upgrade

# 移除
pip uninstall blrec
```

Windows 若缺少編譯工具導致相依套件安裝失敗，可安裝 [Microsoft C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/) 或改用免安裝綠色版。

### 命令列常用參數

```bash
blrec --help
blrec
blrec -c path/to/settings.toml -o path/to/records --log-dir path/to/logs --host 127.0.0.1 --port 2233 --ipv4
```

- 命令列參數會覆蓋設定檔內對應項目；預設設定位於 `~/.blrec/settings.toml`、日誌 `~/.blrec/logs`、錄播 `.`（綠色版分別對應目錄下 `settings.toml`、`日志文件`、`录播文件`）。
- 外部腳本直接呼叫後端 API 時，可搭配 `--key-file`、`--cert-file` 與 `--api-key`（或環境變數 `BLREC_API_KEY`，8～80 碼英數字）啟用後端驗證；同一 IP 連續錯誤 3 次會封鎖並回傳 `403`（重啟後清空）。

### ASGI 運行與 REST API

```bash
BLREC_CONFIG=path/to/settings.toml BLREC_OUT_DIR=path/to/dir BLREC_LOG_DIR=path/to/logs uvicorn blrec.web:app --host 127.0.0.1 --port 2233
```

- 啟動後可至 `http://localhost:2233/docs` 查看互動式 API 文件。
- 事件類型與 Webhook 格式可參考上游 [blrec Wiki](https://github.com/acgnhiki/blrec/wiki)。

</details>

<details>
<summary>進階環境變數（選用，共 16 項）</summary>

可在 `run.ps1`（如 `$env:BLREC_HEVC_ROOMS = "*"`）或系統環境中設定以下客製參數：

| 環境變數 | 預設值 | 說明 |
| --- | --- | --- |
| `BLREC_MULTI_CDN` | `1` | Multi-CDN 智慧選路開關，設為 `0` 關閉 |
| `BLREC_HLS_HEDGE_MS` | `500` | HLS 分片對沖下載觸發延遲（毫秒） |
| `BLREC_PLAYLIST_HEDGE_MS` | `700` | 播放清單對沖請求延遲（毫秒，最低不小於 `700`） |
| `BLREC_HEVC_ROOMS` | 空（關閉） | 啟用同畫質 HEVC 優先的房間號，逗號分隔（如 `12345,67890`），填 `*` 代表全部房間（網頁或 `settings.toml` 另設 `hevc_strategy` 時以該三段設定優先） |
| `BLREC_ORIGIN_KEEPALIVE` | `1` | 手動跳過錄製期間每 25 分鐘靜默保活快取真原畫網址的開關，設為 `0` 關閉 |
| `BLREC_COVER_16_9_MODE` | `blur` | 非 16:9 封面處理模式：`blur`（模糊補邊）、`crop`（置中裁切）或 `off`（關閉） |
| `BLREC_COVER_KEEP_ORIG` | `0` | 設為 `1` 時，轉成 16:9 後額外保留原始封面檔案 |
| `BLREC_TRY_RAW_STREAM` | `0` | 設為 `1` 時嘗試請求原始串流 |
| `BLREC_IPV4` | `0` | 設為 `1` 時強制僅使用 IPv4（同 `--ipv4`） |
| `BLREC_STALL_TIMEOUT_SEC` | `90` | 錄製無新資料寫入時觸發假死自動重啟的秒數（設為 `0` 關閉） |
| `BLREC_DANMAKU_CONNECT_INTERVAL` | `1.0` | 多房間建立彈幕連線的最小節流間隔（秒） |
| `BLREC_REC_PROGRESSIVE_TTL` | `0` | 設為 `1` 時允許空間回收於不足時逐步折半保護期（預設關閉，維持 24 小時保護） |
| `BLREC_MEMORY_AUTO_RESTART` | `0` | 設為 `1` 時，確認記憶體持續異常成長且全房間空閒、後處理清空後自動以退出碼 `75` 優雅退出供守護腳本重啟 |
| `BLREC_HISTORY_ENABLED` | `1` | 歷史錄製紀錄與速率採樣開關，設為 `0` 關閉 |
| `BLREC_HISTORY_RETENTION_DAYS` | `30` | 錄製歷史與速率曲線資料的最長保留天數 |
| `BLREC_MPV_PATH` | 自動偵測 `PATH` | 指定本機 `mpv.exe` 路徑，供影片體檢點擊異常時間點直接開啟跳轉 |

</details>

<details>
<summary>開發與建置（後端／webapp-next 前端）</summary>

```bash
git clone https://github.com/Kerrychencl/blrec-custom.git
cd blrec-custom

# 後端開發環境
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux / macOS: source .venv/bin/activate
pip install -e .[dev]
blrec

# 前端開發與建置（Node.js 18+ / pnpm，產物輸出至 src/blrec/data/webapp）
cd webapp-next
pnpm install
pnpm dev
pnpm build
```

</details>

---

## 相關連結與致謝

- **更新紀錄**：**[CHANGELOG.md](CHANGELOG.md)** ｜ [Releases](https://github.com/Kerrychencl/blrec-custom/releases)
- **常見問題**：[FAQ.md](FAQ.md)
- **致謝**：上游原版專案 [acgnhiki/blrec](https://github.com/acgnhiki/blrec)、Multi-CDN 選路思路參考 [Bilibili-thread-ripper](https://github.com/MrTangLuyao/Bilibili-thread-ripper)
