#!/bin/sh
# Lanzador para Linux (sesión X11 / Xorg). Uso: ./ABRIR.sh
cd "$(dirname "$0")" || exit 1

if [ "$XDG_SESSION_TYPE" = "wayland" ]; then
  echo "Estas en Wayland. La mira necesita una sesion X11 (Xorg)."
  echo "Cierra sesion y en la pantalla de login elige la opcion 'Xorg' o 'X11'."
  exit 1
fi
if [ -z "$DISPLAY" ]; then
  echo "No encuentro una pantalla X. Abre el programa desde el escritorio (sesion X11)."
  exit 1
fi
if ! command -v python3 >/dev/null 2>&1; then
  echo "Falta python3. Instala con: sudo apt install python3 python3-tk python3-pynput"
  exit 1
fi
if ! python3 -c "import tkinter, pynput" >/dev/null 2>&1; then
  echo "Faltan dependencias. Instala con:"
  echo "  sudo apt install python3-tk python3-pynput scrcpy adb"
  exit 1
fi
exec python3 -c "import scrcpy_games_pc as m; m.main()"
