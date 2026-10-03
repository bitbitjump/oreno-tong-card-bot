@echo off
chcp 65001 >nul
title Oreno Tong Card Bot
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\start_bot.ps1"
echo.
echo 機器人已停止。按任意鍵關閉視窗。
pause >nul

