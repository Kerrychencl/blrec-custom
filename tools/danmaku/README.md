# 彈幕 XML 處理工具（`danmaku_tool.py`）

僅使用 Python 標準函式庫（無額外套件依賴），支援 `blrec` 與 BililiveRecorder（錄播姬）產生的彈幕 `.xml` 檔案。

## 檔案說明

- `danmaku_tool.py`：主程式（轉換網頁檢視樣式、裁切前段、時間平移、擷取區間、查看資訊）
- `一鍵掃描並轉UI.bat`：遞迴掃描所在目錄下所有 `.xml`，替缺少樣式的檔案產生 `-ui.xml`
- `拖曳XML到此轉UI.bat`：將一個或多個 `.xml` 檔案拖曳到圖示上即可轉換

## 命令列用法

```bash
# 轉成帶網頁 UI 樣式的 XML（另存 -ui.xml）
python danmaku_tool.py style "你的彈幕.xml"

# 直接覆蓋原檔案
python danmaku_tool.py style "你的彈幕.xml" -i

# 整目錄遞迴掃描轉換
python danmaku_tool.py style "資料夾路徑" -r

# 裁切前段彈幕（影片前段被剪掉時平移時間軸）
python danmaku_tool.py trim "你的彈幕.xml" -c 1:33:36.687

# 時間平移（正數延後、負數提前，單位秒）
python danmaku_tool.py shift "你的彈幕.xml" -s +60
python danmaku_tool.py shift "你的彈幕.xml" -s -30.5

# 擷取指定時間區間（起點歸零）
python danmaku_tool.py range "你的彈幕.xml" --start 0:10:00 --end 1:00:00

# 查看彈幕檔基本資訊
python danmaku_tool.py info "你的彈幕.xml"
```

## 備註

- 兩支 `.bat` 啟動器會依序尋找同目錄、`Tool\` 子目錄或上一層目錄中的 `danmaku_tool.py`。
- 若只需使用，直接將這三個檔案放在錄播根目錄即可。
