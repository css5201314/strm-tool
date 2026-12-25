@echo off
chcp 65001 >nul
cd /d %~dp0
python strm_tool.py || py strm_tool.py
pause
