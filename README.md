# Bilibili Live Streaming Recorder (blrec-custom)

基於 [acgnhiki/blrec](https://github.com/acgnhiki/blrec)（`v2.0.0-beta.5`）深度翻新與強化穩定性的 B 站直播自動錄製工具（目前版本 **`v3.3.0`**，主分支 `custom-slim`）。

支援自動開播錄製、同步彈幕、無縫拼接、自動轉檔、硬碟空間回收與事件通知；本版特別重做全站繁體中文網頁控制台並內建即時日誌檢視，即使在背景常駐（無黑窗）掛機，也能只靠瀏覽器一眼掌握多個直播間的即時狀態。

## 畫面預覽

<img width="49%" alt="image" src="https://github.com/user-attachments/assets/b8411c08-73ad-46c2-842b-2653df05f87b" />
<img width="49%" alt="image" src="https://github.com/user-attachments/assets/3f056740-2c64-46f0-9b66-08feef574854" />

<img width="49%" alt="image" src="https://github.com/user-attachments/assets/f5130471-a69c-408e-b5ba-40d602ebf916" />
<img width="49%" alt="image" src="https://github.com/user-attachments/assets/7f917e28-5d7a-423c-b073-b01b88a9a7d3" />

<img width="49%" alt="image" src="https://github.com/user-attachments/assets/011eaf73-cb77-46a1-b1dd-7e320e3faf6d" />
<img width="49%" alt="image" src="https://github.com/user-attachments/assets/01dba5f2-6455-48a7-a459-d17c264ec5de" />


---

## 本版（`blrec-custom v3.3.0`）核心強化

### `v3.3.0` 監控輕量化、轉檔重試與憑證健康狀態介面
- **網頁一鍵重試轉檔失敗與 B 站憑證健康狀態**：盯台總覽頂部於有失敗項目時顯示精簡警告橫幅，支援展開明細與「全部重試／單筆重試」，錄製歷史頁與單場檔案明細同步提供「重新轉檔」按鈕；新增唯讀憑證健康狀態介面（絕不回傳原始 Cookie／`SESSDATA`），於系統設定「網路請求 / Cookie」頂部以四色徽章呈現憑證有效期限與狀態。
- **修正 CPU 顯示 `0%` 並大幅降低網頁監控負擔**：啟動時重複使用同一個處理程序監控物件修正 CPU 長期為 `0%`；警告列改讀記憶體最近 50 筆警告緩衝不再每 6 秒讀硬碟日誌，大日誌查詢移至背景執行緒；放寬轉檔期間任務輪詢間隔至 `1200ms` 並避免與即時事件重複刷新。
- **清理舊版前端與啟動腳本看門狗**：移除上游舊版 `webapp/` 目錄；`run.ps1` 補上繁體中文說明、常用環境變數範例與結束碼 `75` 自動重啟看門狗。
- **核心模組離線測試與程式碼結構整理**：新增 27 項完全離線的單元測試覆蓋五大核心自訂模組，並純結構拆分 `history/store.py` 與四支過長前端元件以提升長期可維護性。

### `v3.2.0` 新增長駐可靠度、斷電續轉與錄製歷史曲線
- **SQLite 錄製歷史、心跳異常偵測與新版網頁曲線**：背景批次記錄每場錄製摘要、存活心跳與網路下載／硬碟寫入速率，不阻塞錄製主流程；重啟時自動將上次未正常結束的心跳場次標記為「異常中斷」並記下最後存活時間；速率資料自動多階降頻壓縮（5 秒→1 分鐘→5 分鐘）並預設保留 30 天，新版網頁新增「錄製歷史」頁與純向量雙速率趨勢曲線，並同步補齊 `25000`（原畫真彩）與 `30000`（杜比）畫質選單。
- **持久化後處理佇列、斷電續做與手動重試**：以原子寫入保存每個後處理任務狀態（待處理、進行中、已完成、失敗與原因），重啟自動清理殘留 `.part.mp4` 並接續轉檔，來源檔遺失時安全略過不卡佇列；持久化未完成任務自動納入空間回收排除保護名單，並提供查詢失敗清單與手動重新排隊後端介面。
- **長駐記憶體趨勢監控與全空閒安全自重啟**：每 5 分鐘採樣主程式記憶體與任務／連線狀態，1 小時滾動視窗偵測持續單向異常成長並透過現有通知管道預警（內建 6 小時冷卻）；預設僅預警，啟用 `BLREC_MEMORY_AUTO_RESTART=1` 後於全房間空閒與後處理清空時以非 0 退出碼優雅重啟交由守護腳本拉起。
- **Windows 子程式生命週期綁定、轉檔診斷去重與主播名分級快取**：Windows 下將 `ffmpeg`／`ffprobe` 透過 Job Object 綁定主程式生命週期防止殭屍子程式殘留；轉檔錯誤輸出正規化合併重複警告並限制上限同時保留關鍵致命錯誤；主播名常態每 10 分鐘查詢一次、開播瞬間與手動刷新強制更新且防空白污染，同步更新預設 Chrome User-Agent。
- **關機 WebSocket 清理與錄播姬彈幕相容**：程式退出時主動斷開活躍 WebSocket 連線避免卡關機；支援讀取錄播姬格式 XML 並修正醒目留言金額單位。

### `v3.1.0` 新增穩定性與無人值守改進
- **HLS 嚴格語意指紋免切片與容錯**：使用 `ffprobe` 雜湊值搭配軌道編號、時間基準與規格層級比對，實質相同時免重複切檔、缺雜湊時保守切片；開頭段驗證加入次數上限並修補單線路首片失敗漏送開頭段的問題。
- **彈幕 `-352` 背景冷卻與內嵌 XML 瀏覽器介面**：多房間建立彈幕連線加入節流；觸發 `-352` 風控時改由背景冷卻 5 分鐘並重整 WBI 金鑰，不阻塞開機或關機；過濾 XML 1.0 非法字元並內嵌類錄播姬風格表格介面，瀏覽器直接開啟 `.xml` 即可檢視彈幕；補齊 `25000`／`30000` 高畫質代碼。
- **錄製假死自動重啟**：背景監控位元組進度，90 秒無新寫入且超過冷卻期時自動重啟並保留統計；正常斷線等待期間不提前切檔，手動停止時立刻中止重啟。
- **原子化轉檔、開機殘檔補轉與空間排除保護**：轉檔先寫 `.part.mp4` 成功後再改名、去填充失敗自動重試、相容新版 FFmpeg 容量單位；開機自動掃描未轉完 `.m4s` 殘檔補轉；空間回收改為成組清附屬檔並加入排除保護名單（絕不誤刪當前轉檔、排隊或錄製中檔案），保護期折半預設關閉以守住 24 小時安全期。
- **快速併發關機與日誌整理**：退出防重入、多房間改為併發停止大幅縮短關機耗時；修復監控與彈幕寫檔停止競態；統一攔截標準日誌並降低第三方套件刷屏。

### 全新繁體中文網頁介面與無黑窗監看（`v3.0.0` 起）
- **現代化網頁翻新**：以 React + TypeScript + Tailwind CSS 全新重構（`webapp-next/`），靜態檔案由舊版超過 1,600 個精簡為 3 個；預設深色並支援深色／淺色主題切換與偏好記憶。
- **頂部全域總覽條**：常駐顯示錄製中台數、後處理中台數、總寫入速度、CPU 與記憶體使用率，右上角集中收納近期警告／錯誤快報與重啟／結束選單。
- **盯台總覽雙視圖**：
  - **狀態分區卡片視圖**：錄製中與後處理中房間自動置頂呈現時長、寫入速度、檔案大小、彈幕數、實測畫質與後處理進度條；待機與已停止房間以緊湊卡片呈現，並嚴格保留設定順序不再跳動。
  - **精簡清單視圖**：一列一個房間對齊即時數據，預設直接展開目前線路主機與串流格式（FLV／fMP4）。
- **內建網頁即時日誌（取代黑窗）**：新增即時日誌頁面（`/logs`）與日誌查詢介面，支援切換歷史 `.log` 檔、依等級過濾（全部／INFO+／WARNING+／ERROR）、房間號與關鍵字搜尋、自動輪詢與自動捲底。

### 串流錄製與長期掛機穩定性強化
- **Multi-CDN 智慧選路與對沖下載**：參考 [Bilibili-thread-ripper](https://github.com/MrTangLuyao/Bilibili-thread-ripper) 設計，依實際分片總耗時動態排序各節點，支援海外節點優先、雙階段對沖請求、慢速節點冷卻與防頻繁抖動切換。
- **畫質回退、FLV 防護與後處理保底**：補上畫質自動回退、FLV 分析保護，以及停止任務時避免漏掉後處理（轉封裝／寫入中繼資料）的修正。
- **取流節流與日誌降噪**：取流連續失敗時採階梯式拉長重試間隔並折疊重複警告；串流結束後的殘留 ENDLIST 改為持續跳過並降級除錯日誌；修復下播空窗期重複觸發事件與通知的問題。
- **Cookie 到期主動監控**：定時檢測 Bilibili Cookie 有效狀態（7天/3天/1天/過期），即將失效或已失效時主動提醒，避免無聲降畫質。
- **防卡死與彈幕重連加固**：封面與彈幕改為非阻塞鎖避免多房互卡；修復停錄佇列阻塞、彈幕半開死連線、冷門房間重連觸頂失聯，以及漏片彈幕時間軸異常跳動。
- **封面自動 16:9 與轉檔安全**：因應部分直播封面非 16:9 的狀況（[相關說明](https://www.bilibili.com/video/BV1R9hd6aEwG/)），自動透過 FFmpeg 將非 16:9 封面補齊為 16:9（逾時則降級保留原圖）；轉封裝參數與子行程回收加固，免疫特殊字元路徑與殘留程序。

  | 原始封面（非 16:9） | 自動補齊 16:9 |
  | :---: | :---: |
  | <img height="200" alt="【七海Nana7mi】封面-7" src="https://github.com/user-attachments/assets/9173a69a-4b73-4dab-9782-8b2a143bd3a1" /> | <img height="200" alt="【七海Nana7mi】封面-7_改" src="https://github.com/user-attachments/assets/c7246d6c-4e4f-4e6c-b87c-49f4f700733c" /> |

  <sub>示例封面主播：[七海Nana7mi](https://space.bilibili.com/434334701)</sub>
- **程式碼瘦身**：去重整併核心模組（程式碼精簡約 19%），並於啟動時輸出關鍵參數摘要與規範退出碼，方便搭配外部看門狗腳本自動重啟。

---

## 基礎功能

- 自動偵測開播並完成直播錄製，同步保存彈幕
- 自動修復時間軸跳變、反跳；串流參數改變時自動分段，避免花屏
- 串流中斷自動無縫拼接，降低錄播檔案碎片化
- 自動為 `flv` 寫入關鍵幀等中繼資料，播放拖曳進度條不卡頓
- 可選錄製畫質、自訂儲存路徑與檔名、依檔案大小或時長自動分段
- 支援透過 `ffmpeg` 自動將錄播轉封裝為 `mp4`
- 硬碟空間偵測，空間不足時自動清理舊錄播檔
- 事件通知（支援 Email、`ServerChan`、`PushDeer`、`pushplus`、`Telegram`、`Bark`）
- `Webhook`（可搭配 `REST API` 自訂錄製控制、壓制或上傳流程）

---

## 安裝與升級

### 1. Windows 免安裝綠色版（推薦）

支援 Windows 10+ 或 Windows Server 2016+，壓縮包已內建獨立 Python 執行環境與 `ffmpeg`，免額外安裝環境。

- **首次安裝**：
  1. 前往 [Releases](https://github.com/Kerrychencl/blrec-custom/releases) 下載 `blrec-custom-v3.3.0-win64.zip`。
  2. 解壓縮後執行 `run.bat`（或直接執行 `run.ps1`）。
  3. 瀏覽器會自動開啟 `http://localhost:2233`。
- **從舊版升級**：
  1. 先完整關閉舊版程式，避免連接埠衝突。
  2. 將舊目錄中的 `settings.toml` 複製到新版目錄覆蓋。
  3. 執行新版目錄的 `run.bat` 啟動。
- **移除方式**：關閉程式後直接刪除資料夾即可。

> **預設啟動說明**：`run.bat` 會直接呼叫 `run.ps1` 啟動；預設僅綁定本機 `127.0.0.1:2233` 且不啟用 API Key。若需修改綁定位址、連接埠或加入進階環境變數，請直接編輯 `run.ps1`。

### 2. Python 套件安裝（`.whl`）

**事前準備**：`Python 3.8+`（建議 `3.10` 或 `3.11`）、`ffmpeg`、`ffprobe`。

> 請勿直接執行 `pip install blrec`，該指令會安裝 PyPI 上的上游原版而非本客製版。

- **安裝／升級**：從 [Releases](https://github.com/Kerrychencl/blrec-custom/releases) 下載對應版本的 `.whl` 檔案後執行：
  ```bash
  pip install blrec-3.3.0-py3-none-any.whl --upgrade
  ```
- **移除**：
  ```bash
  pip uninstall blrec
  ```
- Windows 若缺少編譯工具導致相依套件安裝失敗，可安裝 [Microsoft C++ Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/) 或改用免安裝綠色版。

### 3. Docker（自行建置）

本專案未在 Docker Hub 發布預建映像（`acgnhiki/blrec` 為上游原版映像）。若需於容器內執行本版，請在專案根目錄依 [Dockerfile](Dockerfile) 自行建置映像；容器內預設路徑為設定 `/cfg/settings.toml`、日誌 `/log`、錄播 `/rec`，預設開放連接埠 `2233`。

---

## 使用方式與安全提醒

### 命令列常用參數

查看完整說明：
```bash
blrec --help
```

預設啟動（瀏覽器開啟 `http://localhost:2233`）：
```bash
blrec
```
- 預設設定檔位置：`~/.blrec/settings.toml`（綠色版為當前目錄 `settings.toml`）
- 預設日誌目錄：`~/.blrec/logs`（綠色版為當前目錄 `日志文件`）
- 預設錄播目錄：`.`（綠色版為當前目錄 `录播文件`）

指定路徑與網路綁定（**命令列參數會覆蓋設定檔內對應項目**）：
```bash
blrec -c path/to/settings.toml -o path/to/records --log-dir path/to/logs --host 127.0.0.1 --port 2233 --ipv4
```

### 網路安全與 API Key 注意事項

- **預設僅限本機存取**：新版網頁介面（`webapp-next`）以本機自用為定位，**未內建登入或 API Key 輸入彈窗**，因此 `run.ps1` 預設綁定 `127.0.0.1` 且不加 `--api-key`。
- **若需區網或外網存取**：請勿直接將未受保護的 `2233` 連接埠暴露於公網，建議透過 HTTPS 反向代理（如 Nginx、Caddy）或內網穿透／VPN（如 Tailscale）控管存取權限。
- **後端 `--api-key` 驗證**：若為外部自動化腳本直接呼叫後端 API，仍可搭配 `--key-file`、`--cert-file` 與 `--api-key`（或環境變數 `BLREC_API_KEY`，長度 8～80 碼英數字）啟用後端驗證；同一 IP 連續錯誤 3 次會被加入黑名單並回傳 `403`（重啟後清空）。

### 進階環境變數（選用）

可在 `run.ps1`（如 `$env:BLREC_HEVC_ROOMS = "*"`）或系統環境中設定以下客製參數微調行為：

| 環境變數 | 預設值 | 說明 |
| --- | --- | --- |
| `BLREC_MULTI_CDN` | `1` | Multi-CDN 智慧選路開關，設為 `0` 關閉 |
| `BLREC_HLS_HEDGE_MS` | `500` | HLS 分片對沖下載觸發延遲（毫秒） |
| `BLREC_PLAYLIST_HEDGE_MS` | `700` | 播放清單對沖請求延遲（毫秒，最低不小於 `700`） |
| `BLREC_HEVC_ROOMS` | 空（關閉） | 啟用同畫質 HEVC 優先的房間號，逗號分隔（如 `12345,67890`），填 `*` 代表全部房間 |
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

### 作為 ASGI 應用運行

```bash
BLREC_CONFIG=path/to/settings.toml BLREC_OUT_DIR=path/to/dir BLREC_LOG_DIR=path/to/logs uvicorn blrec.web:app --host 127.0.0.1 --port 2233
```

### REST API 與 Webhook

- 啟動後可至 `http://localhost:2233/docs` 查看自動產生的互動式 API 文件。
- 支援的事件類型與 Webhook 推送格式，可參考上游 [blrec Wiki](https://github.com/acgnhiki/blrec/wiki)。

---

## 開發與建置

### 1. 取得原始碼

```bash
git clone -b custom-slim https://github.com/Kerrychencl/blrec-custom.git
cd blrec-custom
```

### 2. 後端開發環境

```bash
python -m venv .venv
# Windows PowerShell: .\.venv\Scripts\Activate.ps1
# Linux / macOS: source .venv/bin/activate
pip install -e .[dev]
blrec
```

### 3. 前端開發與建置（`webapp-next/`）

新版前端採用 React + TypeScript + Vite + Tailwind CSS，使用 `pnpm` 管理相依套件（建議 Node.js 18+）：

```bash
cd webapp-next
pnpm install
pnpm dev      # 本機開發預覽
pnpm build    # 建置並輸出至 ../src/blrec/data/webapp
```

> 舊版前端（`webapp/`）已移除；新版前端原始碼位於 `webapp-next/`，建置後的靜態產物輸出至 `src/blrec/data/webapp/` 供程式啟動與打包使用。

---

## 參考文件與相關工具

- **本版更新紀錄**：[Releases](https://github.com/Kerrychencl/blrec-custom/releases)
- **上游既有文件**：[FAQ](FAQ.md) ｜ [CHANGELOG](CHANGELOG.md)

| 名稱 | 連結 | 簡介 |
| --- | --- | --- |
| 錄播姬 | [官網](https://rec.danmuji.org/) | 簡單易用、成熟穩定的 B 站直播錄製工具 |
| rclone | [官網](https://rclone.org/) | 掛載雲端空間以存放或同步錄播檔案 |
| alist | [官網](https://alist-doc.nn.ci/) | 雲端檔案瀏覽與線上播放 |
| filebrowser | [官網](https://filebrowser.org/) | 伺服器網頁檔案管理 |

---

## 致謝

- 上游原版專案：[acgnhiki/blrec](https://github.com/acgnhiki/blrec)
- Multi-CDN 選路思路參考：[Bilibili-thread-ripper](https://github.com/MrTangLuyao/Bilibili-thread-ripper)
