param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('Apply', 'Verify')]
    [string]$Action,

    [Parameter(Mandatory = $true)]
    [string]$BaseDir,

    [string]$HealthUrl = 'http://127.0.0.1:2233/api/v1/app/info',

    [int]$ProcessId = 0,

    [int]$TimeoutSec = 45
)

$ErrorActionPreference = 'Stop'

$StagingDir = if ($env:BLREC_UPDATE_DIR) { $env:BLREC_UPDATE_DIR } else { Join-Path $BaseDir '_update_staging' }
$LogDir = Join-Path $BaseDir '日志文件'
$WatchdogLog = Join-Path $LogDir 'headless_watchdog.log'
$PendingFile = Join-Path $StagingDir 'pending_update.json'
$VerifyFile = Join-Path $StagingDir 'verify_pending.json'
$ResultFile = Join-Path $StagingDir 'last_result.json'

if (-not (Test-Path -LiteralPath $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir -Force | Out-Null
}
if (-not (Test-Path -LiteralPath $StagingDir)) {
    New-Item -ItemType Directory -Path $StagingDir -Force | Out-Null
}

function Write-UpdateLog {
    param([string]$Message)
    $ts = (Get-Date).ToString('yyyy-MM-dd HH:mm:ss')
    Add-Content -LiteralPath $WatchdogLog -Value "[$ts] [updater] $Message" -Encoding UTF8 -ErrorAction SilentlyContinue
}

function Write-LastResult {
    param(
        [string]$Status,
        [string]$FromVersion,
        [string]$ToVersion,
        [string]$Message
    )
    $payload = [ordered]@{
        status       = $Status
        from_version = $FromVersion
        to_version   = $ToVersion
        timestamp    = [double][DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        message      = $Message
    }
    $json = $payload | ConvertTo-Json -Depth 4
    $tmp = "$ResultFile.tmp"
    [System.IO.File]::WriteAllText($tmp, $json, [System.Text.UTF8Encoding]::new($false))
    Move-Item -LiteralPath $tmp -Destination $ResultFile -Force
}

function Read-JsonFile {
    param([string]$Path)
    if (-not (Test-Path -LiteralPath $Path)) { return $null }
    $raw = [System.IO.File]::ReadAllText($Path, [System.Text.Encoding]::UTF8)
    return ($raw | ConvertFrom-Json)
}

function Remove-BlrecPackageItems {
    param([string]$SitePackages)
    $pkgDir = Join-Path $SitePackages 'blrec'
    if (Test-Path -LiteralPath $pkgDir) {
        Remove-Item -LiteralPath $pkgDir -Recurse -Force
    }
    Get-ChildItem -LiteralPath $SitePackages -Directory -Filter 'blrec-*.dist-info' -ErrorAction SilentlyContinue | ForEach-Object {
        Remove-Item -LiteralPath $_.FullName -Recurse -Force
    }
}

function Restore-BlrecBackup {
    param(
        [string]$BackupDir,
        [string]$SitePackages
    )
    if (-not (Test-Path -LiteralPath (Join-Path $BackupDir 'blrec'))) {
        throw "備份目錄不完整，找不到 $BackupDir\blrec"
    }
    Remove-BlrecPackageItems -SitePackages $SitePackages
    Copy-Item -LiteralPath (Join-Path $BackupDir 'blrec') -Destination (Join-Path $SitePackages 'blrec') -Recurse -Force
    Get-ChildItem -LiteralPath $BackupDir -Directory -Filter 'blrec-*.dist-info' -ErrorAction SilentlyContinue | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $SitePackages $_.Name) -Recurse -Force
    }
}

function Get-AppInfoJson {
    param(
        [string]$Url,
        [int]$TimeoutMs = 3000
    )
    $resp = $null
    $reader = $null
    try {
        $req = [System.Net.HttpWebRequest]::Create($Url)
        $req.Method = 'GET'
        $req.Proxy = $null
        $req.Timeout = $TimeoutMs
        $req.ReadWriteTimeout = $TimeoutMs
        $resp = $req.GetResponse()
        if ([int]$resp.StatusCode -lt 200 -or [int]$resp.StatusCode -ge 300) {
            return $null
        }
        $reader = New-Object System.IO.StreamReader($resp.GetResponseStream(), [System.Text.Encoding]::UTF8)
        $body = $reader.ReadToEnd()
        return ($body | ConvertFrom-Json)
    }
    catch {
        return $null
    }
    finally {
        if ($null -ne $reader) { try { $reader.Dispose() } catch {} }
        if ($null -ne $resp) {
            try { $resp.Close() } catch {}
            try { $resp.Dispose() } catch {}
        }
    }
}

function Expand-SafeWheel {
    param(
        [string]$WheelPath,
        [string]$ExtractDir
    )
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    if (Test-Path -LiteralPath $ExtractDir) {
        Remove-Item -LiteralPath $ExtractDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $ExtractDir -Force | Out-Null

    $zip = [System.IO.Compression.ZipFile]::OpenRead($WheelPath)
    try {
        $fullExtractRoot = [System.IO.Path]::GetFullPath($ExtractDir)
        if (-not $fullExtractRoot.EndsWith([System.IO.Path]::DirectorySeparatorChar)) {
            $fullExtractRoot += [System.IO.Path]::DirectorySeparatorChar
        }
        foreach ($entry in $zip.Entries) {
            $norm = $entry.FullName.Replace('\', '/')
            if ($norm.StartsWith('/') -or $norm -match '^[A-Za-z]:' -or ($norm.Split('/') -contains '..')) {
                throw "更新套件包含不安全的路徑成員：$($entry.FullName)"
            }
            $destPath = [System.IO.Path]::GetFullPath((Join-Path $ExtractDir $norm))
            if (-not $destPath.StartsWith($fullExtractRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
                throw "更新套件路徑越界：$($entry.FullName)"
            }
            if ($entry.FullName.EndsWith('/') -or $entry.FullName.EndsWith('\')) {
                if (-not (Test-Path -LiteralPath $destPath)) {
                    New-Item -ItemType Directory -Path $destPath -Force | Out-Null
                }
            } else {
                $parent = [System.IO.Path]::GetDirectoryName($destPath)
                if ($parent -and -not (Test-Path -LiteralPath $parent)) {
                    New-Item -ItemType Directory -Path $parent -Force | Out-Null
                }
                [System.IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $destPath, $true)
            }
        }
    }
    finally {
        $zip.Dispose()
    }
}

if ($Action -eq 'Apply') {
    if (-not (Test-Path -LiteralPath $PendingFile)) {
        Write-UpdateLog '找不到 pending_update.json，略過更新套用。'
        exit 0
    }

    $pending = $null
    $fromVer = ''
    $toVer = ''
    $sitePackages = Join-Path $BaseDir 'python\Lib\site-packages'
    $backupDir = Join-Path $StagingDir 'backup'
    $extractDir = Join-Path $StagingDir 'extract'
    $backupReady = $false

    try {
        $pending = Read-JsonFile -Path $PendingFile
        $fromVer = [string]$pending.from_version
        $toVer = [string]$pending.version
        $wheelPath = [string]$pending.wheel_path
        $expectedSha = ([string]$pending.sha256).Trim().ToLowerInvariant()

        if (-not [string]::IsNullOrWhiteSpace([string]$pending.target_site_packages)) {
            $candidateSp = [System.IO.Path]::GetFullPath([string]$pending.target_site_packages)
            if (Test-Path -LiteralPath (Join-Path $candidateSp 'blrec')) {
                $sitePackages = $candidateSp
            }
        }

        if (-not (Test-Path -LiteralPath $wheelPath)) {
            throw "找不到暫存更新檔：$wheelPath"
        }
        if (-not (Test-Path -LiteralPath (Join-Path $sitePackages 'blrec'))) {
            throw "找不到目前安裝目錄：$sitePackages\blrec"
        }

        if ($expectedSha) {
            $actualSha = (Get-FileHash -LiteralPath $wheelPath -Algorithm SHA256).Hash.ToLowerInvariant()
            if ($actualSha -ne $expectedSha) {
                throw "更新檔 SHA256 校驗失敗（預期 $expectedSha，實際 $actualSha）"
            }
        }

        Write-UpdateLog "開始解壓並驗證更新套件 v$toVer..."
        Expand-SafeWheel -WheelPath $wheelPath -ExtractDir $extractDir

        $newPkg = Join-Path $extractDir 'blrec'
        if (-not (Test-Path -LiteralPath (Join-Path $newPkg '__init__.py'))) {
            throw '解壓後的更新套件缺少 blrec\__init__.py'
        }
        if (-not (Test-Path -LiteralPath (Join-Path $newPkg 'data\webapp\index.html'))) {
            throw '解壓後的更新套件缺少 blrec\data\webapp\index.html'
        }

        # 建立舊版備份
        if (Test-Path -LiteralPath $backupDir) {
            Remove-Item -LiteralPath $backupDir -Recurse -Force
        }
        New-Item -ItemType Directory -Path $backupDir -Force | Out-Null
        Copy-Item -LiteralPath (Join-Path $sitePackages 'blrec') -Destination (Join-Path $backupDir 'blrec') -Recurse -Force
        Get-ChildItem -LiteralPath $sitePackages -Directory -Filter 'blrec-*.dist-info' -ErrorAction SilentlyContinue | ForEach-Object {
            Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $backupDir $_.Name) -Recurse -Force
        }
        $backupReady = $true

        # 替換新版本檔案
        Write-UpdateLog "正在將 blrec 由 v$fromVer 替換為 v$toVer..."
        Remove-BlrecPackageItems -SitePackages $sitePackages
        Move-Item -LiteralPath $newPkg -Destination (Join-Path $sitePackages 'blrec') -Force
        Get-ChildItem -LiteralPath $extractDir -Directory -Filter 'blrec-*.dist-info' -ErrorAction SilentlyContinue | ForEach-Object {
            Move-Item -LiteralPath $_.FullName -Destination (Join-Path $sitePackages $_.Name) -Force
        }

        Remove-Item -LiteralPath $extractDir -Recurse -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $PendingFile -Force -ErrorAction SilentlyContinue

        $verifyPayload = [ordered]@{
            from_version  = $fromVer
            to_version    = $toVer
            site_packages = $sitePackages
            backup_dir    = $backupDir
            wheel_path    = $wheelPath
            applied_at    = [double][DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        }
        $verifyJson = $verifyPayload | ConvertTo-Json -Depth 4
        $verifyTmp = "$VerifyFile.tmp"
        [System.IO.File]::WriteAllText($verifyTmp, $verifyJson, [System.Text.UTF8Encoding]::new($false))
        Move-Item -LiteralPath $verifyTmp -Destination $VerifyFile -Force

        Write-UpdateLog "檔案替換完成（v$fromVer -> v$toVer），準備啟動新版本並進行健康驗證。"
        exit 0
    }
    catch {
        $errMsg = $_.Exception.Message
        Write-UpdateLog "套用更新失敗：$errMsg"
        if ($backupReady) {
            try {
                Restore-BlrecBackup -BackupDir $backupDir -SitePackages $sitePackages
                Write-UpdateLog "已從備份還原舊版 v$fromVer。"
            } catch {
                Write-UpdateLog "還原舊版備份失敗：$($_.Exception.Message)"
            }
        }
        Remove-Item -LiteralPath $extractDir -Recurse -Force -ErrorAction SilentlyContinue
        Remove-Item -LiteralPath $PendingFile -Force -ErrorAction SilentlyContinue
        Write-LastResult -Status 'failed' -FromVersion $fromVer -ToVersion $toVer -Message "套用更新至 v$toVer 失敗：$errMsg"
        exit 1
    }
}

if ($Action -eq 'Verify') {
    if (-not (Test-Path -LiteralPath $VerifyFile)) {
        exit 0
    }

    $verify = Read-JsonFile -Path $VerifyFile
    $fromVer = [string]$verify.from_version
    $toVer = [string]$verify.to_version
    $sitePackages = [string]$verify.site_packages
    $backupDir = [string]$verify.backup_dir
    $wheelPath = [string]$verify.wheel_path

    Write-UpdateLog "正在驗證新版本 v$toVer 啟動狀態（最長等待 ${TimeoutSec} 秒）..."
    $deadline = (Get-Date).AddSeconds([Math]::Max(5, $TimeoutSec))
    $verified = $false
    $failReason = "在 ${TimeoutSec} 秒內未偵測到新版本健康回應"

    while ((Get-Date) -lt $deadline) {
        if ($ProcessId -gt 0) {
            $p = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
            if ($null -eq $p) {
                $failReason = '新版本程序在驗證完成前異常結束'
                break
            }
        }
        $info = Get-AppInfoJson -Url $HealthUrl -TimeoutMs 3000
        if ($null -ne $info -and $info.version) {
            $reported = [string]$info.version
            if (-not $toVer -or $reported -eq $toVer) {
                $verified = $true
                break
            } else {
                $failReason = "啟動回報版本不符（預期 v$toVer，實際 v$reported）"
            }
        }
        Start-Sleep -Seconds 1
    }

    if ($verified) {
        Write-UpdateLog "新版本 v$toVer 啟動驗證通過，正在清理暫存與舊版備份。"
        Remove-Item -LiteralPath $VerifyFile -Force -ErrorAction SilentlyContinue
        if ($backupDir -and (Test-Path -LiteralPath $backupDir)) {
            Remove-Item -LiteralPath $backupDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        if ($wheelPath -and (Test-Path -LiteralPath $wheelPath)) {
            Remove-Item -LiteralPath $wheelPath -Force -ErrorAction SilentlyContinue
        }
        Write-LastResult -Status 'applied' -FromVersion $fromVer -ToVersion $toVer -Message "已成功由 v$fromVer 更新至 v$toVer"
        exit 0
    }

    Write-UpdateLog "新版本 v$toVer 驗證失敗（$failReason），開始自動還原舊版 v$fromVer..."
    if ($ProcessId -gt 0) {
        try {
            & taskkill.exe /PID $ProcessId /T /F 2>$null | Out-Null
        } catch {}
        for ($i = 0; $i -lt 10; $i++) {
            if ($null -eq (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)) { break }
            Start-Sleep -Milliseconds 500
        }
    }

    try {
        Restore-BlrecBackup -BackupDir $backupDir -SitePackages $sitePackages
        Remove-Item -LiteralPath $VerifyFile -Force -ErrorAction SilentlyContinue
        if ($backupDir -and (Test-Path -LiteralPath $backupDir)) {
            Remove-Item -LiteralPath $backupDir -Recurse -Force -ErrorAction SilentlyContinue
        }
        if ($wheelPath -and (Test-Path -LiteralPath $wheelPath)) {
            Remove-Item -LiteralPath $wheelPath -Force -ErrorAction SilentlyContinue
        }
        Write-UpdateLog "已成功自動還原至舊版 v$fromVer，準備重新啟動。"
        Write-LastResult -Status 'rolled_back' -FromVersion $fromVer -ToVersion $toVer -Message "更新至 v$toVer 後啟動驗證失敗（$failReason），已自動還原至 v$fromVer"
        exit 2
    }
    catch {
        $rbErr = $_.Exception.Message
        Write-UpdateLog "自動還原失敗：$rbErr"
        Remove-Item -LiteralPath $VerifyFile -Force -ErrorAction SilentlyContinue
        Write-LastResult -Status 'failed' -FromVersion $fromVer -ToVersion $toVer -Message "更新至 v$toVer 失敗且自動還原異常：$rbErr"
        exit 1
    }
}