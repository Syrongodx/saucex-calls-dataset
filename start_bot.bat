@echo off
rem Arranca el bot del grupo y el panel web en segundo plano (sin ventana).
cd /d "%~dp0"
start "" pythonw tools\tg_bot.py --log bot.log
start "" pythonw tools\dashboard.py --log dashboard.log
