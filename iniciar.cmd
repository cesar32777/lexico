@echo off
rem Abre la ventana de dictado sin consola. Los errores quedan en %USERPROFILE%\.voz\voz.log
set HF_HUB_DISABLE_SYMLINKS_WARNING=1
start "" "%USERPROFILE%\.voz\.venv\Scripts\pythonw.exe" "%USERPROFILE%\.voz\voz.py"
