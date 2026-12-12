# opencode 代理看门狗：登录后常驻，端口没在监听就拉起代理（每 15 秒检查一次）。
# 由启动文件夹的 opencode-proxy.bat 以隐藏窗口运行。
$ErrorActionPreference = "SilentlyContinue"
# 由脚本位置推导 backend 目录（scripts/ 的上一级），不写死本机路径。
$backend = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $backend "venv\Scripts\pythonw.exe"
$script = Join-Path $backend "scripts\opencode_proxy.py"
$log = Join-Path $backend "scripts\opencode_proxy.watchdog.log"

while ($true) {
    $listening = Get-NetTCPConnection -LocalPort 8849 -State Listen -ErrorAction SilentlyContinue
    if (-not $listening) {
        Start-Process -FilePath $pythonw -ArgumentList @($script) `
            -WorkingDirectory $backend -WindowStyle Hidden
        try {
            Add-Content -Path $log -Value ((Get-Date -Format "s") + " started opencode proxy") -Encoding UTF8
        } catch { }
        Start-Sleep -Seconds 5
    }
    Start-Sleep -Seconds 15
}
