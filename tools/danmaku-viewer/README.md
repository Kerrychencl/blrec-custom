# 本機彈幕 XML 檢視器（`danmaku-viewer`）

在 Windows 檔案總管對彈幕 `.xml` 檔按右鍵，直接用 Microsoft Edge 開啟表格化彈幕檢視器，並可點擊時間點透過 MPV 跳轉對應影片。僅使用 Python 標準函式庫。

## 檔案說明

- `danmaku_viewer.html`：彈幕檢視網頁本體
- `open_danmaku_viewer.pyw`：無視窗本機啟動器與 MPV 跳轉橋接服務（關閉分頁或閒置 75 秒後自動退出）
- `安裝右鍵選單_彈幕檢視器.bat`／`_install_context_menu.ps1`：註冊 `.xml` 右鍵選單「用彈幕檢視器開啟」
- `移除右鍵選單_彈幕檢視器.bat`：移除 `.xml` 右鍵選單

## 使用方式

1. 將此資料夾放到固定位置（例如 `blrec\tools\danmaku-viewer`）。
2. 雙擊 `安裝右鍵選單_彈幕檢視器.bat`（會自動尋找系統 `PATH` 的 `pythonw.exe`，或相鄰目錄的免安裝版 `python\pythonw.exe`）。
3. 之後對任意 `.xml` 彈幕檔按右鍵 →「用彈幕檢視器開啟」。
4. 若需要點擊彈幕時間點聯動跳轉影片，請安裝 `mpv` 並加入系統 `PATH`，或設定環境變數 `BLREC_MPV_PATH`（亦相容 `MPV_PATH`）指向 `mpv.exe`。

## 移除方式

雙擊 `移除右鍵選單_彈幕檢視器.bat` 即可清除右鍵選單項目。
