@echo off
title JARVIS - Offline AI Assistant
chcp 65001 > nul
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
if not exist "jarvis.py" cd /d "C:\Users\sreed\AI_Learning_Lab\Jarvis_Core"
python jarvis.py
pause
