# Scrcpy Games Pc

Juega los juegos de tu Android en la PC con teclado y mouse.

![Pestaña Conexión](capturas/conexion.jpg)

## ¿Qué hace?

Muestra la pantalla de tu teléfono en la PC (con [scrcpy](https://github.com/Genymobile/scrcpy)) y convierte tu teclado y mouse en toques para el juego:

- **Mira con el mouse:** apuntas moviendo el mouse, como en un juego de PC. F1 cambia entre modo puntero y modo mira.
- **Movimiento con WASD:** el joystick usa las teclas W, A, S y D.
- **Botones a tu gusto:** disparar, apuntar, saltar, agacharse, recargar y los que quieras, con el editor de botones.
- **Modo turbo:** ráfaga automática de disparos.
- **Control de retroceso:** baja la mira mientras disparas.
- **Retícula y crosshair** en pantalla, con estilo, color y tamaño que tú eliges.
- **Estado en vivo:** FPS, ping, temperatura y batería del teléfono.
- **Ajustes rápidos** para PC lenta, menos lag, equilibrado o mejor calidad.

## No necesitas instalar nada en el teléfono

El programa **no instala ninguna aplicación en tu Android**. Solo necesitas:

1. Activar la **Depuración USB** en el teléfono (Ajustes → Opciones de desarrollador).
2. Conectarlo a la PC con un cable USB y aceptar la huella de depuración cuando aparezca.

Para recibir los controles, el programa copia temporalmente un pequeño servidor a una carpeta del sistema del teléfono. Ese archivo no aparece como aplicación.

## Capturas

### Controles

![Pestaña Controles](capturas/controles.jpg)

### Editor de botones

Arrastra cada botón a su lugar en la pantalla del juego y ajusta la sensibilidad de la cámara.

![Editor de botones](capturas/editor-botones.jpg)

### Retícula

![Pestaña Retícula](capturas/reticula.jpg)

## Requisitos

- Windows 10 u 11. Windows 7 con Python 3.8 (sin probar en esta versión).
- Linux con X11 (no Wayland). En pruebas.
- Un teléfono Android con **Depuración USB** activada y un cable USB.

## Instalar (Windows)

Descarga el instalador `ScrcpyGamesPC_Instalar.exe` desde la sección **Releases** y ejecútalo. No necesitas permisos de administrador.

## Usar desde el código (Windows)

1. Descarga o clona este repositorio.
2. Haz doble clic en `ABRIR.bat`. Instala lo que falte (pynput) y abre el programa.
3. Pulsa **Descargar** en la tarjeta de scrcpy para bajar scrcpy y adb.

## Crear el instalador (Windows)

1. Pon scrcpy para Windows de 64 bits dentro de la carpeta `scrcpy` (ver `scrcpy/LEER_PRIMERO.txt`).
2. Haz doble clic en `CREAR_INSTALADOR.bat`.
3. El instalador queda en `instalador_salida\ScrcpyGamesPC_Instalar.exe`.

## Linux

Instala scrcpy, adb, tkinter y pynput, y abre el programa con `ABRIR.sh`.

## Licencia

Este proyecto es de **uso no comercial**: puedes usarlo, copiarlo y modificarlo, pero no venderlo ni cobrar por él. Ver [LICENSE](LICENSE). Las donaciones voluntarias son bienvenidas.

## Apoyar el proyecto

Si te sirve, puedes donar en PayPal: https://www.paypal.com/paypalme/danvill5

## Créditos y terceros

Este proyecto usa herramientas de terceros, cada una con su propia licencia. No se incluyen sus archivos en el repositorio.

- **[scrcpy](https://github.com/Genymobile/scrcpy)** de Genymobile, licencia Apache 2.0. Muestra la pantalla del teléfono. Si distribuyes scrcpy junto con este programa, incluye su archivo `LICENSE.txt`.
- **adb** (Android Debug Bridge), de Google, parte de Android SDK Platform-Tools, licencia Apache 2.0. Se comunica con el teléfono.
- **[pynput](https://github.com/moses-palmer/pynput)**, licencia LGPL-3.0. Captura el teclado y el mouse.
