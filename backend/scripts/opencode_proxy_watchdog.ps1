# opencode 代理看门狗：登录后常驻，端口没在监听就拉起代理（每 15 秒检查一次）。
# 由启动文件夹的 opencode-proxy.bat 以隐藏窗口运行。
$ErrorActionPreference = "SilentlyContinue"
# 由脚本位置推导 backend 目录（scripts/ 的上一级），不写死本机路径。
$backend = Split-Path -Parent $PSScriptRoot
$pythonw = Join-Path $backend "venv\Scripts\pythonw.exe"
$script = Join-Path $backend "scripts\opencode_proxy.py"
$errLog = Join-Path $backend "scripts\opencode_proxy.log"
$log = Join-Path $backend "scripts\opencode_proxy.watchdog.log"

function Test-ProxyPort {
    # 用 TcpClient 探活：Get-NetTCPConnection 在 TCP 表频繁变动时会长时间卡住，
    # 看门狗一旦卡在这次调用上就再也不会重启代理（线上出现过连续几天不拉起）。
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect("127.0.0.1", 8849, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(1000)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

while ($true) {
    if (-not (Test-ProxyPort)) {
        try {
            Start-Process -FilePath $pythonw -ArgumentList @($script) `
                -WorkingDirectory $backend -WindowStyle Hidden -RedirectStandardError $errLog
            Add-Content -Path $log -Value ((Get-Date -Format "s") + " started opencode proxy") -Encoding UTF8
        } catch {
            Add-Content -Path $log -Value ((Get-Date -Format "s") + " start failed: " + $_.Exception.Message) -Encoding UTF8
        }
        Start-Sleep -Seconds 5
    }
    Start-Sleep -Seconds 15
}
