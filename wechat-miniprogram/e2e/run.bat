@echo off
chcp 65001 >nul
cd /d %~dp0
node runner.cjs
echo.
echo 报告目录：%~dp0artifacts
pause
