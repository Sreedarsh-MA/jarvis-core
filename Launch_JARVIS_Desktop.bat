@echo off
title JARVIS Desktop
cd /d "%~dp0"
if not exist "jarvis_gui.py" (
  echo jarvis_gui.py not found next to this launcher.
  pause
  exit /b 1
)
start "" pythonw jarvis_gui.py
