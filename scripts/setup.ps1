<##
.SYNOPSIS
  Prepare a local development environment without changing existing configuration.

.DESCRIPTION
  Creates backend\venv when absent, installs pinned backend requirements, installs
  frontend dependencies with npm ci, and creates backend\.env from the example only
  when the user has not created one. Existing .env and databases are never replaced.
##>
[CmdletBinding()]
param(
    [string]$PythonCommand = "python",
    [switch]$SkipBackend,
    [switch]$SkipFrontend
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$backend = Join-Path $root "backend"
$frontend = Join-Path $root "frontend"

function Invoke-Checked([string]$File, [string[]]$Arguments, [string]$WorkingDirectory) {
    Write-Host "> $File $($Arguments -join ' ')" -ForegroundColor DarkGray
    Push-Location $WorkingDirectory
    try {
        & $File @Arguments
        if ($LASTEXITCODE -ne 0) { throw "命令失败（exit=$LASTEXITCODE）：$File" }
    } finally { Pop-Location }
}

if (-not (Get-Command $PythonCommand -ErrorAction SilentlyContinue)) {
    throw "找不到 Python 命令 '$PythonCommand'，请安装 Python 3.11–3.13。"
}
if (-not (Get-Command npm -ErrorAction SilentlyContinue)) {
    throw "找不到 npm，请安装 Node.js 18+。"
}

if (-not $SkipBackend) {
    $venvPython = if ($IsWindows -or $env:OS -eq "Windows_NT") {
        Join-Path $backend "venv\Scripts\python.exe"
    } else {
        Join-Path $backend "venv/bin/python"
    }
    if (-not (Test-Path $venvPython)) {
        Invoke-Checked $PythonCommand @("-m", "venv", "venv") $backend
    }
    Invoke-Checked $venvPython @("-m", "pip", "install", "-r", "requirements.txt") $backend
    $envFile = Join-Path $backend ".env"
    if (-not (Test-Path $envFile)) {
        Copy-Item (Join-Path $backend ".env.example") $envFile
        Write-Host "已创建 backend/.env。密钥仍需由你自行填写。" -ForegroundColor Yellow
    } else {
        Write-Host "保留现有 backend/.env。" -ForegroundColor DarkGray
    }
}

if (-not $SkipFrontend) {
    Invoke-Checked "npm" @("ci", "--no-audit", "--no-fund") $frontend
}

Write-Host "`n初始化完成，运行环境自检：" -ForegroundColor Green
& $PythonCommand (Join-Path $PSScriptRoot "doctor.py")
if ($LASTEXITCODE -ne 0) {
    throw "环境自检未通过，请按上面的建议处理。"
}
Write-Host "`n下一步：运行 start-dev.bat" -ForegroundColor Green
