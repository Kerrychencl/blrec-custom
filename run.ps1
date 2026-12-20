chcp 65001 > $null
Set-Location $PSScriptRoot
$env:PATH = ".\ffmpeg\bin;.\python;" + $env:PATH

# 不使用代理
$env:no_proxy = "*"

# 主機與連接埠綁定，可依需求修改（預設僅限本機連線，不啟用 API Key）
$env:host = "127.0.0.1"
$env:port = 2233

# 若需開放區網存取並啟用 API Key，可將 host 改為 0.0.0.0，
# 並在下方啟動參數補上 "--api-key", "你的密鑰"（8~80 碼英數字）。

# 預設日誌與錄影輸出資料夾（沿用既有部署目錄名稱，可依本機需求調整）
$env:BLREC_DEFAULT_LOG_DIR = "日志文件"
$env:BLREC_DEFAULT_OUT_DIR = "录播文件"

# 常用選用環境變數範例（移除行首 # 即可啟用）
# $env:BLREC_HLS_HEDGE_MS = "800"        # HLS 多線路備援競速延遲（毫秒，預設 500）
# $env:BLREC_MEMORY_AUTO_RESTART = "0"   # 記憶體達門檻且閒置時自動重啟（0 關閉、1 開啟）
# $env:BLREC_MPV_PATH = "C:\mpv\mpv.exe"   # 影片體檢 MPV 斷點預覽用的播放器位置（未設定時自動尋找系統 PATH）

# 輕量看門狗：結束碼 75（RESTART_EXIT_CODE）代表程式請求自動重啟，等候 3 秒後重新啟動；
# 其他結束碼（正常結束或手動關閉）則跳出迴圈並暫停視窗。
$restartExitCode = 75
$firstRun = $true

while ($true) {
    $argsList = @("-m", "blrec", "-c", "settings.toml", "--host", $env:host, "--port", "$($env:port)", "--ipv4")
    if ($firstRun) {
        $argsList = @("-m", "blrec", "-c", "settings.toml", "--open", "--host", $env:host, "--port", "$($env:port)", "--ipv4")
        $firstRun = $false
    }

    & python @argsList
    $exitCode = $LASTEXITCODE

    if ($exitCode -eq $restartExitCode) {
        Write-Host "偵測到程式請求自動重啟（結束碼 $exitCode），3 秒後重新啟動..." -ForegroundColor Yellow
        Start-Sleep -Seconds 3
        continue
    }

    break
}

pause
