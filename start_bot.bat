@echo off
rem Arranca el bot del grupo en segundo plano (sin ventana).
cd /d "%~dp0"
start "" pythonw tools\tg_bot.py --log bot.log
