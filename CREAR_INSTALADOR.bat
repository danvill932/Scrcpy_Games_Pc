@echo off
chcp 65001 >nul
title Crear instalador de Scrcpy Games PC
cd /d "%~dp0"

if not exist "scrcpy\scrcpy.exe" (
  echo [ERROR] Falta scrcpy\scrcpy.exe. Lee scrcpy\LEER_PRIMERO.txt
  pause
  exit /b 1
)
if not exist "scrcpy\adb.exe" (
  echo [ERROR] Falta scrcpy\adb.exe. Lee scrcpy\LEER_PRIMERO.txt
  pause
  exit /b 1
)

echo Version de Python que se usara:
python --version
echo.
echo [1/3] Instalando PyInstaller (la version compatible con este Python)...
python -m pip install --upgrade pyinstaller
if errorlevel 1 goto fallo
echo Instalando pynput (teclado y mouse) para incluirlo en el programa...
python -m pip install --upgrade pynput
if errorlevel 1 goto fallo

echo [2/3] Creando el programa (carpeta dist\ScrcpyGamesPC)...
python -m PyInstaller --noconfirm --clean --windowed --onedir ^
  --name ScrcpyGamesPC --icon icono_scrcpy_games.ico ^
  --collect-all pynput --hidden-import pynput.keyboard._win32 --hidden-import pynput.mouse._win32 ^
  --add-data "icono_scrcpy_games.ico;." --add-data "icono_scrcpy_games.png;." ^
  scrcpy_games_pc.py
if errorlevel 1 goto fallo

echo Copiando scrcpy y adb junto al programa...
xcopy /E /I /Y /Q "scrcpy" "dist\ScrcpyGamesPC\scrcpy" >nul
if errorlevel 1 goto fallo

echo [3/3] Creando el instalador...
set ISCC="C:\Program Files (x86)\Inno Setup 6\ISCC.exe"
if not exist %ISCC% set ISCC="C:\Program Files\Inno Setup 6\ISCC.exe"
if not exist %ISCC% (
  echo.
  echo Programa listo en: dist\ScrcpyGamesPC\ScrcpyGamesPC.exe
  echo Para crear el instalador, instala Inno Setup 6 (gratis) y vuelve a ejecutar este archivo.
  pause
  exit /b 0
)
%ISCC% instalador.iss
if errorlevel 1 goto fallo
echo.
echo LISTO. Instalador en: instalador_salida\ScrcpyGamesPC_Instalar.exe
pause
exit /b 0

:fallo
echo.
echo [ERROR] Algo fallo. Copia el texto de arriba y envialo.
pause
exit /b 1
