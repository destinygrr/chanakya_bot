@echo off
cd /d "%~dp0"
py -m pip install -r requirements.txt
py -u bot.py %*
pause
