@echo off
title JARVIS Desktop
cd /d "%~dp0"
if not exist "jarvis_gui.py" cd /d "C:\Users\sreed\AI_Learning_Lab\Jarvis_Core"
start "" pythonw jarvis_gui.py
