try { $Host.UI.RawUI.WindowTitle = 'BLREC 錄播工具' } catch {}
Set-Location -LiteralPath $PSScriptRoot

$BaseDir           = $PSScriptRoot
$pythonExe         = Join-Path $BaseDir 'python\python.exe'
$settingsPath      = Join-Path $BaseDir 'settings.toml'
$ApplyUpdateScript = Join-Path $BaseDir '_blrec_apply_update.ps1'
$UpdateStagingDir  = Join-Path $BaseDir '_update_staging'

if (-not (Test-Path -LiteralPath $pythonExe)) {
    Write-Host '找不到 python\python.exe，請確認 blrec 目錄是否完整。' -ForegroundColor Red
    Read-Host '按 Enter 鍵結束視窗' | Out-Null
    exit 1
}
if (-not (Test-Path -LiteralPath $settingsPath)) {
    Write-Host '找不到 settings.toml，請確認設定檔是否存在。' -ForegroundColor Red
    Read-Host '按 Enter 鍵結束視窗' | Out-Null
    exit 1
}

$env:PATH                  = "$BaseDir\ffmpeg\bin;$BaseDir\python;$env:PATH"
$env:no_proxy              = '*'
$env:BLREC_DEFAULT_LOG_DIR = '日志文件'
$env:BLREC_DEFAULT_OUT_DIR = '录播文件'
$env:BLREC_HLS_HEDGE_MS    = '800'
$env:BLREC_HEVC_ROOMS      = ''
$env:PYTHONUTF8            = '1'
$env:BLREC_UPDATE_WATCHDOG = if (Test-Path -LiteralPath $ApplyUpdateScript) { '1' } else { '0' }
$env:BLREC_UPDATE_DIR      = $UpdateStagingDir

# 本機專用設定：檔案存在才載入
$LocalEnvScript = Join-Path $BaseDir '_blrec_local_env.ps1'
if (Test-Path -LiteralPath $LocalEnvScript) { . $LocalEnvScript }

$bindHost  = if ($env:BLREC_BIND_HOST) { $env:BLREC_BIND_HOST } else { '127.0.0.1' }
$port      = 2233
$healthUrl = "http://127.0.0.1:${port}/api/v1/app/info"

$firstRun = $true
$rapidCrashCount = 0

while ($true) {
    $argsList = @('-m', 'blrec', '-c', 'settings.toml', '--host', $bindHost, '--port', "$port", '--ipv4')
    if ($firstRun) {
        $argsList = @('-m', 'blrec', '-c', 'settings.toml', '--open', '--host', $bindHost, '--port', "$port", '--ipv4')
        $firstRun = $false
    }

    $startTime = Get-Date
    $verifyMarker = Join-Path $UpdateStagingDir 'verify_pending.json'
    if ((Test-Path -LiteralPath $ApplyUpdateScript) -and (Test-Path -LiteralPath $verifyMarker)) {
        $proc = Start-Process -FilePath $pythonExe -ArgumentList $argsList -WorkingDirectory $BaseDir -NoNewWindow -PassThru
        & $ApplyUpdateScript -Action Verify -BaseDir $BaseDir -HealthUrl $healthUrl -ProcessId $proc.Id -TimeoutSec 45
        if ($LASTEXITCODE -eq 2) {
            $rapidCrashCount = 0
            Write-Host '新版本啟動驗證失敗並已自動還原舊版，2 秒後重新啟動...' -ForegroundColor Yellow
            Start-Sleep -Seconds 2
            continue
        }
        $proc.WaitForExit()
        $exitCode = $proc.ExitCode
    } else {
        & $pythonExe @argsList
        $exitCode = $LASTEXITCODE
    }

    $elapsed = ((Get-Date) - $startTime).TotalSeconds

    if ($exitCode -eq 0) {
        break
    }

    if ($exitCode -eq 76 -and (Test-Path -LiteralPath $ApplyUpdateScript)) {
        Write-Host '收到版本更新訊號，正在套用暫存更新並重啟...' -ForegroundColor Cyan
        & $ApplyUpdateScript -Action Apply -BaseDir $BaseDir
        $rapidCrashCount = 0
        Start-Sleep -Seconds 1
        continue
    }

    if ($exitCode -eq 75) {
        Write-Host '收到安全重啟訊號，2 秒後自動重啟...' -ForegroundColor Cyan
        $rapidCrashCount = 0
        Start-Sleep -Seconds 2
        continue
    }

    if ($elapsed -lt 30) {
        $rapidCrashCount += 1
    } else {
        $rapidCrashCount = 0
    }

    $nowText = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    if ($rapidCrashCount -ge 3) {
        Write-Host "[$nowText] blrec 在 30 秒內連續異常閃退達 3 次（最後結束碼：$exitCode），已停止自動重啟，請檢查日誌。" -ForegroundColor Red
        Read-Host '按 Enter 鍵結束視窗' | Out-Null
        break
    }

    Write-Host "[$nowText] blrec 異常結束（結束碼：$exitCode，運行 $([math]::Round($elapsed, 1)) 秒），5 秒後自動重啟..." -ForegroundColor Yellow
    Start-Sleep -Seconds 5
}