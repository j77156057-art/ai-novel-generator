# opencode 代理看门狗：登录后常驻，端口没在监听就拉起代理（每 15 秒检查一次）。
# 由启动文件夹的 opencode-proxy.bat 以隐藏窗口运行。
$ErrorActionPreference = "SilentlyContinue"

# 路径不能只靠 $PSScriptRoot：某些启动方式（计划任务、嵌套 powershell -File、
# 由 .bat 转发）拿不到它，Join-Path 会因空值直接失败，看门狗就变成「空转」——
# 代理停了几天也没人拉起。这里逐级回退，仍拿不到才记日志退出。
$scriptPath = $PSCommandPath
if (-not $scriptPath) { $scriptPath = $MyInvocation.MyCommand.Path }
if (-not $scriptPath) { $scriptPath = $MyInvocation.MyCommand.Definition }
$scriptsDir = if ($scriptPath) { Split-Path -Parent $scriptPath } else { "" }
$backend = if ($scriptsDir) { Split-Path -Parent $scriptsDir } else { "" }

$log = Join-Path (Get-Location).Path "opencode_proxy.watchdog.log"
if ($scriptsDir) { $log = Join-Path $scriptsDir "opencode_proxy.watchdog.log" }

function Write-WatchdogLog([string]$message) {
    try {
        Add-Content -Path $log -Value ((Get-Date -Format "s") + " " + $message) -Encoding UTF8
    } catch { }
}

if (-not $backend) {
    Write-WatchdogLog "fatal: cannot resolve script path (PSScriptRoot/PSCommandPath empty), cwd=$(Get-Location).Path"
    exit 1
}

$pythonw = Join-Path $backend "venv\Scripts\pythonw.exe"
$script = Join-Path $backend "scripts\opencode_proxy.py"
$errLog = Join-Path $backend "scripts\opencode_proxy.log"

function Test-ProxyPort {
    # 用 TcpClient 探活：Get-NetTCPConnection 在 TCP 表频繁变动时会长时间卡住，
    # 看门狗一旦卡在这次调用上就再也不会重启代理（线上出现过连续几天不拉起）。
    $client = $null
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $async = $client.BeginConnect("127.0.0.1", 8849, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(1000)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        if ($client) { try { $client.Close() } catch { } }
    }
}

Write-WatchdogLog "watchdog start pid=$PID pythonw_exists=$(Test-Path $pythonw)"
while ($true) {
    if (-not (Test-ProxyPort)) {
        try {
            Start-Process -FilePath $pythonw -ArgumentList @($script) `
                -WorkingDirectory $backend -WindowStyle Hidden -RedirectStandardError $errLog
            Write-WatchdogLog "started opencode proxy"
        } catch {
            Write-WatchdogLog ("start failed: " + $_.Exception.Message)
        }
        Start-Sleep -Seconds 5
    }
    Start-Sleep -Seconds 15
}
