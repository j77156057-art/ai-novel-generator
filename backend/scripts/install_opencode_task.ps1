# 以管理员权限安装 opencode 代理的常驻计划任务（开机启动 + 崩溃自动重启）。
$ErrorActionPreference = "Stop"
# 由脚本位置推导 backend 目录（scripts/ 的上一级），不写死本机路径。
$backend = Split-Path -Parent $PSScriptRoot
$python = Join-Path $backend "venv\Scripts\pythonw.exe"
$script = Join-Path $backend "scripts\opencode_proxy.py"

# 已有监听先停掉，避免 SYSTEM 任务抢先失败
$existing = Get-NetTCPConnection -LocalPort 8849 -State Listen -ErrorAction SilentlyContinue
if ($existing) {
    $existing | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object {
        Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue
    }
    Start-Sleep -Seconds 1
}

$action = New-ScheduledTaskAction -Execute $python -Argument ('"' + $script + '"') -WorkingDirectory $backend
$trigger = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName "opencode-proxy" -Action $action -Trigger $trigger `
    -Principal $principal -Settings $settings `
    -Description "opencode go local proxy for Trae custom model" -Force | Out-Null
Start-ScheduledTask -TaskName "opencode-proxy"

# 启动文件夹的旧入口不再需要，避免重复拉起
$bat = Join-Path ([Environment]::GetFolderPath('Startup')) "opencode-proxy.bat"
if (Test-Path $bat) { Remove-Item $bat -Force }

Start-Sleep -Seconds 2
$p = Get-NetTCPConnection -LocalPort 8849 -State Listen -ErrorAction SilentlyContinue
if ($p) {
    "OK pid=" + ($p | Select-Object -First 1).OwningProcess
} else {
    "FAILED: not listening"
}
