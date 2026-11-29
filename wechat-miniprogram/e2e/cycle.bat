@echo off
chcp 65001 >nul
cd /d %~dp0
if exist STOP del STOP
set MP_ROUNDS=1
node loop.cjs
echo.
echo 本轮结束：看 artifacts\loop-*\report.html 和 D:/xm/自动化测试结果.xlsx
pause
