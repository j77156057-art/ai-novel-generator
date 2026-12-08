# 登录时后台拉起 opencode 本地代理（8849），不弹黑窗。
$ErrorActionPreference = "Stop"
$backend = "c:\Users\h'h'h\WorkBuddy\2026-10-12-11-59-30\ai-novel-generator\backend"
$python = Join-Path $backend "venv\Scripts\pythonw.exe"
$script = Join-Path $backend "scripts\opencode_proxy.py"
$log = Join-Path $backend "scripts\opencode_proxy.log"

if (-not (Test-Path $python)) { $python = Join-Path $backend "venv\Scripts\python.exe" }
# 已在监听就不重复启动
$existing = Get-NetTCPConnection -LocalPort 8849 -State Listen -ErrorAction SilentlyContinue
if (-not $existing) {
    Start-Process -FilePath $python -ArgumentList @($script) -WorkingDirectory $backend `
        -WindowStyle Hidden -RedirectStandardError $log
}
