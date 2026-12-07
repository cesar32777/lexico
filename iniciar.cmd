@echo off
rem Abre la ventana de dictado sin consola. Los errores quedan en voz.log, junto a este archivo.
set HF_HUB_DISABLE_SYMLINKS_WARNING=1
start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0voz.py"
