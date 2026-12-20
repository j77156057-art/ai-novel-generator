@echo off
chcp 65001 >nul
cd /d "%~dp0.."
python scripts\doctor.py %*
if errorlevel 1 (
  echo.
  echo 环境自检发现需要处理的问题。
)
