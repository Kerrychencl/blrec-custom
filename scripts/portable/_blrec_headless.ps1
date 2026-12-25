$ErrorActionPreference = 'Stop'
$BaseDir = $PSScriptRoot
Set-Location -LiteralPath $BaseDir

# 單實例保護：避免誤點雙開搶佔 2233 埠
$MutexName = 'Global\blrec_headless_watchdog_mutex'
$CreatedNew = $false
$Mutex = New-Object System.Threading.Mutex($true, $MutexName, [ref]$CreatedNew)
if (-not $CreatedNew) {
    $Mutex.Dispose()
    exit 0
}

$PidFile           = Join-Path $BaseDir 'blrec_headless.pid'
$LogDir            = Join-Path $BaseDir '日志文件'
$WatchdogLog       = Join-Path $LogDir 'headless_watchdog.log'
$StdOutLog         = Join-Path $LogDir 'headless_stdout.log'
$StdErrLog         = Join-Path $LogDir 'headless_stderr.log'
$PythonExe         = Join-Path $BaseDir 'python\python.exe'
$SettingsPath      = Join-Path $BaseDir 'settings.toml'
$ApplyUpdateScript = Join-Path $BaseDir '_blrec_apply_update.ps1'
$UpdateStagingDir  = Join-Path $BaseDir '_update_staging'

if (-not (Test-Path -LiteralPath $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}

function Write-WatchdogLog {
    param([string]$Message)
    $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    Add-Content -LiteralPath $WatchdogLog -Value "[$ts] $Message" -Encoding UTF8
}

function Test-BlrecHealth {
    param(
        [string]$Url,
        [int]$TimeoutMs = 5000
    )
    $resp = $null
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Method = 'GET'
        $req.Proxy = $null
        $req.Timeout = $TimeoutMs
        $req.ReadWriteTimeout = $TimeoutMs
        $resp = $req.GetResponse()
        $code = [int]$resp.StatusCode
        return ($code -ge 200 -and $code -lt 300)
    }
    catch {
        return $false
    }
    finally {
        if ($null -ne $resp) {
            try { $resp.Close() } catch {}
            try { $resp.Dispose() } catch {}
        }
    }
}

try {
    if (-not (Test-Path -LiteralPath $PythonExe)) {
        Write-WatchdogLog '找不到 python\python.exe，已中止啟動。'
        exit 1
    }
    if (-not (Test-Path -LiteralPath $SettingsPath)) {
        Write-WatchdogLog '找不到 settings.toml，已中止啟動。'
        exit 1
    }

    # 完整保留環境變數與 ffmpeg 路徑
    $env:PATH                  = "$BaseDir\ffmpeg\bin;$BaseDir\python;$env:PATH"
    $env:no_proxy              = '*'
    $env:BLREC_DEFAULT_LOG_DIR = '日志文件'
    $env:BLREC_DEFAULT_OUT_DIR = '录播文件'
    $env:BLREC_HLS_HEDGE_MS    = '800'
    $env:BLREC_HEVC_ROOMS      = ''
    $env:PYTHONUTF8            = '1'
    $env:BLREC_UPDATE_WATCHDOG = if (Test-Path -LiteralPath $ApplyUpdateScript) { '1' } else { '0' }
    $env:BLREC_UPDATE_DIR      = $UpdateStagingDir

    # 本機專用設定：檔案存在才載入（可在其中設定 $env:BLREC_BIND_HOST = '0.0.0.0'）
    $LocalEnvScript = Join-Path $PSScriptRoot '_blrec_local_env.ps1'
    if (Test-Path -LiteralPath $LocalEnvScript) { . $LocalEnvScript }

    $bindHost         = if ($env:BLREC_BIND_HOST) { $env:BLREC_BIND_HOST } else { '127.0.0.1' }
    $port             = 2233
    $healthUrl        = "http://127.0.0.1:${port}/api/v1/app/info"
    $warmupSec        = 60
    $probeIntervalSec = 30
    $maxProbeFails    = 3
    $argsList         = @('-m', 'blrec', '-c', 'settings.toml', '--host', $bindHost, '--port', "$port", '--ipv4')

    $rapidCrashCount = 0
    Write-WatchdogLog "啟動 blrec 背景守護（PID=$PID，位址=http://${bindHost}:${port}，健康檢查=每 ${probeIntervalSec}s 連敗 ${maxProbeFails} 次重啟）"

    while ($true) {
        $startTime = Get-Date
        $proc = Start-Process -FilePath $PythonExe `
            -ArgumentList $argsList `
            -WorkingDirectory $BaseDir `
            -WindowStyle Hidden `
            -RedirectStandardOutput $StdOutLog `
            -RedirectStandardError $StdErrLog `
            -PassThru

        # 記錄守護與 blrec 的 PID，供停止腳本使用
        "$PID,$($proc.Id)" | Set-Content -LiteralPath $PidFile -Encoding ASCII

        # 若剛套用完更新，進行啟動健康驗證；失敗則自動還原舊版並重開
        $verifyMarker = Join-Path $UpdateStagingDir 'verify_pending.json'
        if ((Test-Path -LiteralPath $ApplyUpdateScript) -and (Test-Path -LiteralPath $verifyMarker)) {
            & $ApplyUpdateScript -Action Verify -BaseDir $BaseDir -HealthUrl $healthUrl -ProcessId $proc.Id -TimeoutSec 45
            $verifyExit = $LASTEXITCODE
            if ($verifyExit -eq 2) {
                $rapidCrashCount = 0
                Write-WatchdogLog '新版本啟動驗證失敗並已自動還原舊版，2 秒後以舊版重新啟動...'
                Start-Sleep -Seconds 2
                continue
            }
        }

        $lastProbeTime    = $startTime
        $unhealthyCount   = 0
        $killedByWatchdog = $false

        while (-not $proc.WaitForExit(5000)) {
            $now = Get-Date
            if ((($now - $startTime).TotalSeconds) -lt $warmupSec) {
                continue
            }
            if ((($now - $lastProbeTime).TotalSeconds) -lt $probeIntervalSec) {
                continue
            }
            $lastProbeTime = $now
            if (Test-BlrecHealth -Url $healthUrl -TimeoutMs 5000) {
                if ($unhealthyCount -gt 0) {
                    Write-WatchdogLog 'blrec 健康檢查恢復正常。'
                }
                $unhealthyCount = 0
            } else {
                $unhealthyCount += 1
                Write-WatchdogLog "blrec 健康檢查無回應（第 ${unhealthyCount}/${maxProbeFails} 次）。"
                if ($unhealthyCount -ge $maxProbeFails) {
                    Write-WatchdogLog "blrec 連續 ${maxProbeFails} 次無回應（疑似假死），正在強制結束並準備重啟..."
                    $killedByWatchdog = $true
                    try {
                        & taskkill.exe /PID $proc.Id /T /F | Out-Null
                    } catch {}
                    $proc.WaitForExit(5000) | Out-Null
                    break
                }
            }
        }

        $exitCode = if ($killedByWatchdog) { -1 } else { $proc.ExitCode }
        $elapsed  = ((Get-Date) - $startTime).TotalSeconds

        if (-not $killedByWatchdog -and $exitCode -eq 0) {
            Write-WatchdogLog 'blrec 正常結束（結束碼 0），守護停止。'
            break
        }

        if (-not $killedByWatchdog -and $exitCode -eq 76 -and (Test-Path -LiteralPath $ApplyUpdateScript)) {
            Write-WatchdogLog '收到版本更新訊號（結束碼 76），開始套用暫存更新並重啟...'
            & $ApplyUpdateScript -Action Apply -BaseDir $BaseDir
            $rapidCrashCount = 0
            Start-Sleep -Seconds 1
            continue
        }

        if (-not $killedByWatchdog -and $exitCode -eq 75) {
            Write-WatchdogLog '收到安全重啟訊號（結束碼 75），2 秒後自動重啟...'
            $rapidCrashCount = 0
            Start-Sleep -Seconds 2
            continue
        }

        if ($elapsed -lt 30) {
            $rapidCrashCount += 1
        } else {
            $rapidCrashCount = 0
        }

        if ($rapidCrashCount -ge 3) {
            Write-WatchdogLog "blrec 在 30 秒內連續異常閃退達 3 次（最後結束碼：$exitCode），已停止自動重啟，請檢查日誌。"
            break
        }

        Write-WatchdogLog "blrec 異常結束（結束碼：$exitCode，運行 $([math]::Round($elapsed, 1)) 秒），5 秒後自動重啟..."
        Start-Sleep -Seconds 5
    }
}
catch {
    Write-WatchdogLog "守護腳本發生例外：$($_.Exception.Message)"
}
finally {
    if (Test-Path -LiteralPath $PidFile) {
        Remove-Item -LiteralPath $PidFile -Force -ErrorAction SilentlyContinue
    }
    try { $Mutex.ReleaseMutex() } catch {}
    $Mutex.Dispose()
}