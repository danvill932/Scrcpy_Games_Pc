# Scrcpy Games Pc

Juega los juegos de tu Android en la PC con teclado y mouse. El programa muestra la pantalla
del teléfono (con [scrcpy](https://github.com/Genymobile/scrcpy)) y convierte tu mouse y teclado
en toques: mira, joystick, turbo, botones, retícula y crosshair.

## Requisitos

- Windows 10 u 11 (también funciona en Windows 7 con Python 3.8).
- Un teléfono Android con **Depuración USB** activada.
- Python 3.8 o más nuevo, solo si lo usas desde el código fuente.

## Usarlo desde el código (Windows)

1. Descarga o clona este repositorio.
2. Haz doble clic en `ABRIR.bat`. Instala lo que falte (pynput) y abre el programa.
3. Pulsa **Descargar** en la tarjeta de scrcpy para bajar scrcpy y adb.

## Crear el programa para otras personas (Windows)

1. Pon scrcpy para Windows 64 bits dentro de la carpeta `scrcpy` (ver `scrcpy/LEER_PRIMERO.txt`).
2. Haz doble clic en `CREAR_INSTALADOR.bat`.
3. El instalador queda en `instalador_salida\ScrcpyGamesPC_Instalar.exe`.

## Linux

Solo con X11 (no Wayland). Instala scrcpy, adb, tkinter y pynput, y abre con `ABRIR.sh`.

## Apoyar el proyecto

Si te sirve, puedes donar en PayPal: https://www.paypal.com/paypalme/danvill5

## Licencia

Este proyecto es de **uso no comercial**: puedes usarlo, copiarlo y modificarlo, pero no venderlo ni cobrar por él. Ver [LICENSE](LICENSE). Las donaciones voluntarias son bienvenidas.

## Créditos y terceros

Este proyecto usa herramientas de terceros, cada una con su propia licencia. No se incluyen sus archivos en el repositorio.

- **[scrcpy](https://github.com/Genymobile/scrcpy)** de Genymobile, licencia Apache 2.0. Muestra la pantalla del teléfono. Si distribuyes scrcpy junto con este programa, incluye su archivo `LICENSE.txt`.
- **adb** (Android Debug Bridge), de Google, parte de Android SDK Platform-Tools, licencia Apache 2.0. Se comunica con el teléfono.
- **[pynput](https://github.com/moses-palmer/pynput)**, licencia LGPL-3.0. Captura el teclado y el mouse.
