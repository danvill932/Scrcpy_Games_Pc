@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Scrcpy Games Pc

set PY=
py -3 --version >nul 2>nul && set PY=py -3
if not defined PY (
  python --version >nul 2>nul && set PY=python
)
if not defined PY (
  echo.
  echo  No encontre Python en tu PC.
  echo  1. Se va a abrir la pagina de descarga: python.org/downloads
  echo  2. Instala Python y MARCA la casilla "Add python.exe to PATH"
  echo  3. Cuando termine, vuelve a abrir este archivo ABRIR.bat
  echo.
  start https://www.python.org/downloads/
  pause
  exit /b 1
)

rem Solo instala pynput si falta (asi abre mas rapido y no necesita internet cada vez)
%PY% -c "import pynput" >nul 2>nul
if errorlevel 1 (
  echo Preparando la primera vez...
  %PY% -m pip install --quiet --disable-pip-version-check pynput
)

rem Se abre como modulo para que Python guarde el programa ya preparado y arranque mas rapido
%PY% -c "import scrcpy_games_pc as m; m.main()"
if errorlevel 1 (
  echo.
  echo Algo fallo. Copia el texto de arriba y mandamelo.
  pause
)
