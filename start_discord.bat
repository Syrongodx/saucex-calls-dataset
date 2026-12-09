@echo off
rem Arranca el bot de Discord en segundo plano (sin ventana).
rem El token se lee del vault local y nunca se escribe en este archivo.
cd /d "%~dp0"
set "TOKEN_FILE=%APPDATA%\OpenBot\agent-api-keys\.vault\agent-aff815a1-e003-4936-b5c7-463e29c057c9\DISCORD_BOT_TOKEN"
if not exist "%TOKEN_FILE%" (
  echo Falta el token del bot de Discord en:
  echo   %TOKEN_FILE%
  exit /b 1
)
set /p DISCORD_BOT_TOKEN=<"%TOKEN_FILE%"
start "" pythonw tools\discord_bot.py --log discord.log
