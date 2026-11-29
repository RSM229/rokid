@echo off
chcp 65001 >nul
cd /d %~dp0
if exist STOP del STOP
node loop.cjs
pause
