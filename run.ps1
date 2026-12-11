chcp 65001 > $null
Set-Location $PSScriptRoot
$env:PATH = ".\ffmpeg\bin;.\python;" + $env:PATH

# 不使用代理
$env:no_proxy = "*"

# 主機與連接埠綁定，可依需求修改（預設僅限本機連線，不啟用 API Key）
$env:host = "127.0.0.1"
$env:port = 2233

# 若需開放區網存取並啟用 API Key，可將 host 改為 0.0.0.0，
# 並在下方指令補上 --api-key "你的密鑰"（8~80 碼英數字）。

$env:BLREC_DEFAULT_LOG_DIR = "日志文件"
$env:BLREC_DEFAULT_OUT_DIR = "录播文件"

python -m blrec -c settings.toml --open --host $env:host --port $env:port --ipv4

pause
