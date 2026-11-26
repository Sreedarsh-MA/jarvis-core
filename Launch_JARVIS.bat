@echo off
title JARVIS - AI Assistant
chcp 65001 > nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not exist "jarvis.py" (
  echo jarvis.py not found next to this launcher.
  pause
  exit /b 1
)
python jarvis.py
pause
