$ErrorActionPreference = 'Stop'
$scriptDir = $PSScriptRoot
$viewerPyw = Join-Path $scriptDir 'open_danmaku_viewer.pyw'
if (-not (Test-Path -LiteralPath $viewerPyw)) {
    throw "找不到 open_danmaku_viewer.pyw：$viewerPyw"
}

$candidates = @(
    (Get-Command pythonw.exe -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source -ErrorAction SilentlyContinue)
    (Join-Path $scriptDir '..\..\python\pythonw.exe')
    (Join-Path $scriptDir '..\python\pythonw.exe')
) | Where-Object { $_ -and (Test-Path -LiteralPath $_) }

$pythonw = $candidates | Select-Object -First 1
if (-not $pythonw) {
    throw '找不到 pythonw.exe：請先安裝 Python 並加入系統 PATH，或使用包含 python\pythonw.exe 的免安裝版。'
}
$pythonw = (Resolve-Path -LiteralPath $pythonw).Path

$key = 'HKCU:\Software\Classes\SystemFileAssociations\.xml\shell\OpenWithDanmakuViewer'
$label = '用彈幕檢視器開啟'
New-Item -Path "$key\command" -Force | Out-Null
Set-ItemProperty -Path $key -Name '(default)' -Value $label

$edge = @(
    'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe'
    'C:\Program Files\Microsoft\Edge\Application\msedge.exe'
) | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if ($edge) {
    Set-ItemProperty -Path $key -Name 'Icon' -Value "$edge,0"
}

$cmd = "`"$pythonw`" `"$viewerPyw`" `"%1`""
Set-ItemProperty -Path "$key\command" -Name '(default)' -Value $cmd
Write-Host "[OK] 已安裝 .xml 右鍵選單「$label」（使用：$pythonw）" -ForegroundColor Green