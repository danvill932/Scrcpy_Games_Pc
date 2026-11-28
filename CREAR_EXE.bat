@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Crear Scrcpy Games Pc portable

set PY=
py -3 --version >nul 2>nul && set PY=py -3
if not defined PY (
  python --version >nul 2>nul && set PY=python
)
if not defined PY (
  echo.
  echo  Para crear el programa portable necesitas Python SOLO en esta PC.
  echo  Instalalo desde python.org/downloads marcando "Add python.exe to PATH"
  echo  y vuelve a abrir este archivo.
  echo.
  start https://www.python.org/downloads/
  pause
  exit /b 1
)

echo [1/3] Instalando herramientas...
%PY% -m pip install --quiet --disable-pip-version-check pynput pyinstaller
if errorlevel 1 goto fallo

echo [2/3] Creando el programa (tarda 1 o 2 minutos)...
%PY% -m PyInstaller --noconfirm --clean --onedir --noconsole --name ScrcpyGamesPC --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 scrcpy_games_pc.py
if errorlevel 1 goto fallo

echo [3/3] Armando la carpeta portable...
if exist Scrcpy_Games_Pc_Portable rmdir /s /q Scrcpy_Games_Pc_Portable
xcopy /e /i /y /q dist\ScrcpyGamesPC Scrcpy_Games_Pc_Portable >nul
if exist scrcpy xcopy /e /i /y /q scrcpy Scrcpy_Games_Pc_Portable\scrcpy >nul
if exist perfiles xcopy /e /i /y /q perfiles Scrcpy_Games_Pc_Portable\perfiles >nul
copy /y LEEME.txt Scrcpy_Games_Pc_Portable\LEEME.txt >nul
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
if exist ScrcpyGamesPC.spec del ScrcpyGamesPC.spec

echo.
echo  LISTO. Se creo la carpeta  Scrcpy_Games_Pc_Portable
echo  Copiala a una USB o a cualquier PC con Windows y abre ScrcpyGamesPC.exe
echo  No necesita instalar Python.
echo.
pause
exit /b 0

:fallo
echo.
echo  Algo fallo. Copia el texto de arriba y mandamelo.
pause
exit /b 1
