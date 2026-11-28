# -*- coding: utf-8 -*-
"""
Scrcpy Games Pc
===========
Muestra la pantalla de tu teléfono Android en la PC (Windows) y te deja jugar
con teclado y mouse.

Etapa 1: ventana con botón "Conectar" (espejo por USB, usando scrcpy).
Etapa 2: controlar el teléfono con mouse y teclado (clic = toque, Esc = Atrás...).
Etapa 3: mapeo de teclas (WASD = joystick, clic = disparar, teclas = botones)
         con un editor para colocar cada botón.

Cómo funciona: scrcpy dibuja la pantalla (solo video). Este programa abre un
segundo "canal de control" con el teléfono y envía los toques (multitáctil)
directamente, con muy poco retraso.
"""
import base64
import copy
import ctypes
import json
import math
import os
import platform
import queue
import random
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
import zipfile
from pathlib import Path

try:
    import tkinter as tk
    from tkinter import ttk, messagebox, simpledialog, colorchooser
except Exception:  # pragma: no cover
    tk = None

IS_WIN = sys.platform == "win32"
NOWIN = 0x08000000 if IS_WIN else 0  # CREATE_NO_WINDOW

if IS_WIN:
    # Para que las coordenadas del mouse coincidan con los píxeles reales.
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

if IS_WIN:
    # Copias propias de las librerías de Windows. IMPORTANTE: no se deben cambiar los tipos de
    # ctypes.windll.user32 porque pynput (teclado/mouse) usa esas mismas funciones y se rompería.
    _U = ctypes.WinDLL("user32", use_last_error=True)
    _K = ctypes.WinDLL("kernel32", use_last_error=True)
else:
    _U = _K = None

_W = ctypes.WinDLL("winmm") if IS_WIN else None   # reloj fino de Windows: solo se enciende cuando hace falta


def boost_priority():
    """Prioridad un poco más alta para que el teclado y el mouse respondan aunque la PC vaya justa."""
    if not IS_WIN:
        return
    try:
        _K.GetCurrentProcess.restype = ctypes.c_void_p
        _K.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        _K.SetPriorityClass(_K.GetCurrentProcess(), 0x8000)    # ABOVE_NORMAL_PRIORITY_CLASS
    except Exception:
        pass

def total_ram_mb():
    """Memoria RAM instalada en MB (Windows y Linux). None si no se puede leer."""
    try:
        if IS_WIN:
            class _MEMSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = _MEMSTATUSEX()
            st.dwLength = ctypes.sizeof(_MEMSTATUSEX)
            if not _K.GlobalMemoryStatusEx(ctypes.byref(st)):
                return None
            mb = int(st.ullTotalPhys // (1024 * 1024))
            return mb or None
        mb = int(os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // (1024 * 1024))
        return mb or None
    except Exception:
        return None


def hardware_tier():
    """Nivel de la PC: 'muy_lenta' (1 GB de RAM o menos, p. ej. un Pentium D con poca memoria),
    'lenta' (2 núcleos o menos) o 'normal'."""
    ram = total_ram_mb()
    if ram is not None and ram <= 1536:
        return "muy_lenta"
    if (os.cpu_count() or 4) <= 2:
        return "lenta"
    return "normal"


# Valores de arranque según el nivel de la PC. Solo se usan si el usuario no eligió algo antes.
#   tick: cada cuánto revisa el reloj de mapeo (s). cam: cada cuánto manda movimiento de cámara (s).
#   ping: cada cuánto mide ping/temperatura (s). hud_ms: cada cuánto refresca la ventana de estado (ms).
TIER_DEFAULTS = {
    "muy_lenta": {"calidad": "800", "fps": "30", "bitrate": "4", "hwdec": "Software",
                  "buffer": "Bajo (30 ms)", "audio": False, "hud": False,
                  "tick": 0.003, "cam": 0.005, "ping": 3.0, "hud_ms": 500},
    "lenta": {"calidad": "1024", "fps": "30", "bitrate": "6", "hwdec": "Automática (GPU)",
              "buffer": "Bajo (30 ms)", "audio": True, "hud": False,
              "tick": 0.002, "cam": 0.0035, "ping": 2.0, "hud_ms": 500},
    "normal": {"calidad": "1920", "fps": "60", "bitrate": "16", "hwdec": "Automática (GPU)",
               "buffer": "Bajo (30 ms)", "audio": True, "hud": True,
               "tick": 0.002, "cam": 0.0035, "ping": 1.0, "hud_ms": 250},
}
TIER_NAMES = {"muy_lenta": "Muy ligero (PC con 1 GB de RAM)", "lenta": "PC lenta", "normal": "Normal"}


if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent
SCRCPY_DIR = APP_DIR / "scrcpy"
# Windows 7: la última versión de scrcpy puede no abrir, así que se baja esta versión fijada.
# Si no funciona en tu PC, cambia el número (versiones: github.com/Genymobile/scrcpy/releases).
SCRCPY_WIN7_TAG = "v1.25"
PROFILES_DIR = APP_DIR / "perfiles"
SETTINGS_FILE = APP_DIR / "ajustes.json"
WINDOW_TITLE = "Scrcpy Games Pc - pantalla del telefono"
REMOTE_JAR = "/data/local/tmp/tcgames-server.jar"

DOWN, UP, MOVE = 0, 1, 2
KEYCODES = {
    "ATRAS": 4, "INICIO": 3, "RECIENTES": 187, "MENU": 82,
    "VOL+": 24, "VOL-": 25, "ENCENDIDO": 26,
}

DEFAULT_PROFILE = {
    "nombre": "Predeterminado",
    "tecla_mira": "f1",
    "tecla_turbo": "f4",
    "tecla_pantalla": "f11",
    "tecla_retroceso": "f5",
    "tecla_ayuda": "f6",
    "tecla_reticula": "f7",
    "reticula": {"activo": False, "solo_mira": False, "estilo": "Cruz", "color": "#00ff66", "tamano": 18,
                 "grosor": 2, "hueco": 4, "x": 0, "y": 0, "contorno": True},
    "retroceso": {"activo": False, "fuerza": 30, "invertir": False},
    "ayuda": {"activo": False, "porcentaje": 60},
    "joystick": {
        "x": 0.16, "y": 0.70, "radio": 0.12,
        "teclas": {"arriba": "w", "abajo": "s", "izquierda": "a", "derecha": "d"},
    },
    "camara": {
        "x": 0.72, "y": 0.45, "mira_x": 1.0, "mira_y": 1.0,
        "limite_x": 0.25, "limite_y": 0.35, "mantener": True, "preparar": True,
        "suavizado": 20,
    },
    "botones": [
        {"nombre": "Disparar", "tecla": "mouse_left", "x": 0.88, "y": 0.62, "tamano": 0.05, "turbo": 0},
        {"nombre": "Apuntar", "tecla": "mouse_right", "x": 0.80, "y": 0.45, "tamano": 0.05},
        {"nombre": "Saltar", "tecla": "space", "x": 0.92, "y": 0.80, "tamano": 0.05},
        {"nombre": "Agacharse", "tecla": "ctrl", "x": 0.86, "y": 0.88, "tamano": 0.05},
        {"nombre": "Recargar", "tecla": "r", "x": 0.75, "y": 0.85, "tamano": 0.05},
    ],
    "sistema": {"esc": "ATRAS", "f2": "INICIO", "f3": "RECIENTES"},
}


PRETTY = {"mouse_left": "clic izq", "mouse_right": "clic der", "mouse_middle": "clic medio",
          "space": "espacio", "ctrl": "Ctrl", "shift": "Shift", "alt": "Alt", "esc": "Esc",
          "tab": "Tab", "enter": "Enter", "up": "↑", "down": "↓", "left": "←", "right": "→"}


def pretty_key(k):
    k = str(k)
    return PRETTY.get(k, k.upper() if len(k) <= 2 else k)


def restore_cursors():
    """Devuelve los cursores normales de Windows (por si quedaron ocultos)."""
    if IS_WIN:
        try:
            _U.SystemParametersInfoW(0x0057, 0, None, 0)
        except Exception:
            pass


# --------------------------------------------------------------------------
# Perfiles
# --------------------------------------------------------------------------
def merge_defaults(p, d):
    out = copy.deepcopy(d)
    for k, v in p.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = merge_defaults(v, out[k])
        else:
            out[k] = v
    return out


def safe_name(n):
    n = re.sub(r"[^\w\- ]", "", n, flags=re.UNICODE).strip()
    return n or "Perfil"


def fire_index(p):
    """Posición del botón de disparo dentro del perfil (por nombre, o el clic izquierdo)."""
    bs = p.get("botones", [])
    for i, b in enumerate(bs):
        n = str(b.get("nombre", "")).lower()
        if "dispar" in n or "fire" in n or "shoot" in n:
            return i
    for i, b in enumerate(bs):
        if b.get("tecla") == "mouse_left":
            return i
    return None


def aim_index(p):
    """Posición del botón de apuntar dentro del perfil."""
    bs = p.get("botones", [])
    for i, b in enumerate(bs):
        n = str(b.get("nombre", "")).lower()
        if "apunt" in n or "aim" in n:
            return i
    for i, b in enumerate(bs):
        if b.get("tecla") == "mouse_right":
            return i
    return None


SPECIALS = (
    ("tecla_mira", "Modo mira", "f1"),
    ("tecla_turbo", "Modo turbo", "f4"),
    ("tecla_pantalla", "Pantalla completa", "f11"),
    ("tecla_retroceso", "Control de retroceso", "f5"),
    ("tecla_ayuda", "Ayuda de puntería", "f6"),
    ("tecla_reticula", "Retícula", "f7"),
)


def fill_size(pw, ph, mw, mh):
    """Resolución del teléfono con la misma forma que el monitor (sin bordes negros)."""
    long_, short = max(pw, ph), min(pw, ph)
    ratio = max(mw, mh) / float(min(mw, mh))
    if long_ / float(short) >= ratio:
        s_, l_ = short, int(round(short * ratio / 2.0) * 2)
    else:
        l_, s_ = long_, int(round(long_ / ratio / 2.0) * 2)
    return (s_, l_) if ph > pw else (l_, s_)


PENDING_FILE = APP_DIR / "resolucion_pendiente.json"


def load_pending():
    try:
        return json.loads(PENDING_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_pending(d):
    try:
        PENDING_FILE.write_text(json.dumps(d), encoding="utf-8")
    except Exception:
        pass


def clear_pending():
    try:
        PENDING_FILE.unlink()
    except Exception:
        pass


def save_profile(p):
    PROFILES_DIR.mkdir(exist_ok=True)
    path = PROFILES_DIR / (safe_name(p["nombre"]) + ".json")
    path.write_text(json.dumps(p, indent=2, ensure_ascii=False), encoding="utf-8")


def list_profiles():
    PROFILES_DIR.mkdir(exist_ok=True)
    names = sorted(f.stem for f in PROFILES_DIR.glob("*.json"))
    if not names:
        save_profile(DEFAULT_PROFILE)
        names = [DEFAULT_PROFILE["nombre"]]
    return names


def load_profile(name):
    path = PROFILES_DIR / (name + ".json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        data["nombre"] = name
        return merge_defaults(data, DEFAULT_PROFILE)
    except Exception:
        p = copy.deepcopy(DEFAULT_PROFILE)
        p["nombre"] = name
        return p


def load_settings():
    try:
        return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def store_settings(d):
    try:
        SETTINGS_FILE.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


# --------------------------------------------------------------------------
# scrcpy / adb
# --------------------------------------------------------------------------
class Tools:
    def __init__(self):
        self.scrcpy = None
        self.adb = None
        self.server = None
        self.version = None
        self.has_print_fps = False
        self.help_text = ""

    @property
    def ready(self):
        return bool(self.scrcpy and self.adb and self.server and self.version)

    def supports(self, flag):
        """True si esta versión de scrcpy conoce esa opción (así nunca se rompe por una opción desconocida)."""
        return flag in self.help_text

    def locate(self):
        exe = "scrcpy.exe" if IS_WIN else "scrcpy"
        adbn = "adb.exe" if IS_WIN else "adb"
        dirs = [SCRCPY_DIR]
        found = shutil.which("scrcpy")
        if found:
            dirs.append(Path(found).parent)
        self.scrcpy = self.adb = self.server = self.version = None
        for d in dirs:
            if not (d / exe).exists():
                continue
            self.scrcpy = str(d / exe)
            if (d / adbn).exists():
                self.adb = str(d / adbn)
            else:
                self.adb = shutil.which("adb")
            for nm in ("scrcpy-server", "scrcpy-server.jar"):
                if (d / nm).exists():
                    self.server = str(d / nm)
                    break
            self.version = self._read_version()
            try:
                hp = subprocess.run([self.scrcpy, "--help"], capture_output=True, text=True,
                                    timeout=15, creationflags=NOWIN)
                self.help_text = (hp.stdout or "") + (hp.stderr or "")
                self.has_print_fps = "--print-fps" in self.help_text
            except Exception:
                self.help_text = ""
                self.has_print_fps = False
            return self.ready
        return False

    def _read_version(self):
        try:
            out = subprocess.run([self.scrcpy, "--version"], capture_output=True, text=True,
                                 timeout=15, creationflags=NOWIN).stdout
            m = re.search(r"scrcpy\s+(\d+(?:\.\d+)+\S*)", out)
            return m.group(1) if m else None
        except Exception:
            return None

    def run_adb(self, *args, serial=None, timeout=20, binary=False):
        cmd = [self.adb]
        if serial:
            cmd += ["-s", serial]
        cmd += list(args)
        if binary:
            return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NOWIN)
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=timeout, creationflags=NOWIN)

    def devices(self):
        res = []
        if not self.adb:
            return res
        out = self.run_adb("devices", "-l").stdout or ""
        started = False
        for line in out.splitlines():
            if line.startswith("List of devices"):
                started = True
                continue
            if not started or not line.strip() or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                m = re.search(r"model:(\S+)", line)
                res.append((parts[0], parts[1], m.group(1) if m else ""))
        return res

    def download(self, progress):
        """Baja la última versión de scrcpy para Windows desde GitHub."""
        if not IS_WIN:
            raise RuntimeError("En Linux instala scrcpy y adb con tu gestor de paquetes: sudo apt install scrcpy adb")
        win7 = platform.release() == "7"
        api = "https://api.github.com/repos/Genymobile/scrcpy/releases/" + (
            ("tags/" + SCRCPY_WIN7_TAG) if win7 else "latest")
        hdr = {"User-Agent": "TCGamesPC"}
        with urllib.request.urlopen(urllib.request.Request(api, headers=hdr), timeout=30) as r:
            rel = json.load(r)
        asset = None
        for a in rel.get("assets", []):
            if re.match(r"scrcpy-win64-v[\d.]+\.zip$", a["name"]):
                asset = a
                break
        if not asset:
            raise RuntimeError("No encontré el archivo de scrcpy para Windows en GitHub.")
        tmp = Path(tempfile.mkdtemp())
        zpath = tmp / "scrcpy.zip"
        req = urllib.request.Request(asset["browser_download_url"], headers=hdr)
        with urllib.request.urlopen(req, timeout=60) as r, open(zpath, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(65536)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                progress(done, total)
        with zipfile.ZipFile(zpath) as z:
            z.extractall(tmp / "x")
        root = None
        for p in (tmp / "x").rglob("scrcpy.exe"):
            root = p.parent
            break
        if root is None:
            raise RuntimeError("El archivo descargado no tiene scrcpy.exe.")
        # Se copia encima: no borra otros archivos de la carpeta.
        shutil.copytree(root, SCRCPY_DIR, dirs_exist_ok=True)
        shutil.rmtree(tmp, ignore_errors=True)


class ControlLink:
    """Canal de control con el teléfono (servidor scrcpy solo-control)."""

    def __init__(self, tools, serial, log):
        self.tools = tools
        self.serial = serial
        self.log = log
        self.sock = None
        self.proc = None
        self.port = None
        self.alive = False
        self.screen_off = False
        self.lock = threading.Lock()
        self._pend = {}                # último movimiento pendiente por dedo (se agrupan)
        self._pend_ev = threading.Event()
        self._flusher = None
        self.tail = []
        self.nlines = 0

    def start(self):
        t = self.tools
        r = t.run_adb("push", t.server, REMOTE_JAR, serial=self.serial, timeout=60)
        if r.returncode != 0:
            raise RuntimeError("No pude copiar el servidor al teléfono: " +
                               ((r.stderr or r.stdout) or "").strip())
        scid = random.randint(1, 0x7FFFFFFF)
        name = "scrcpy_%08x" % scid
        r = t.run_adb("forward", "tcp:0", "localabstract:" + name, serial=self.serial)
        m = re.search(r"(\d+)", r.stdout or "")
        if r.returncode != 0 or not m:
            raise RuntimeError("No pude abrir el túnel con el teléfono: " +
                               ((r.stderr or r.stdout) or "").strip())
        self.port = int(m.group(1))
        cmd = [t.adb, "-s", self.serial, "shell", "CLASSPATH=" + REMOTE_JAR, "app_process", "/",
               "com.genymobile.scrcpy.Server", t.version, "scid=%08x" % scid, "log_level=info",
               "video=false", "audio=false", "control=true", "tunnel_forward=true",
               "send_dummy_byte=false", "send_device_meta=false", "cleanup=false"]
        self.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, encoding="utf-8", errors="replace",
                                     creationflags=NOWIN)
        threading.Thread(target=self._pump_output, daemon=True).start()

        deadline = time.time() + 10
        while time.time() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("El servidor del teléfono se cerró. " + " | ".join(self.tail[-4:]))
            try:
                s = socket.create_connection(("127.0.0.1", self.port), timeout=2)
                try:
                    s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except OSError:
                    pass
                s.settimeout(0.5)
                try:
                    data = s.recv(1)
                    if data == b"":
                        s.close()
                        time.sleep(0.3)
                        continue
                except socket.timeout:
                    pass
                s.settimeout(None)
                self.sock = s
                break
            except OSError:
                time.sleep(0.3)
        if not self.sock:
            raise RuntimeError("No pude conectar con el teléfono. " + " | ".join(self.tail[-4:]))
        self.alive = True
        threading.Thread(target=self._reader, daemon=True).start()

    def _pump_output(self):
        try:
            for line in self.proc.stdout:
                line = line.strip()
                if not line:
                    continue
                self.tail.append(line)
                if len(self.tail) > 20:
                    self.tail.pop(0)
                self.nlines += 1
                if self.nlines <= 30 or "ERROR" in line or "Exception" in line:
                    self.log("[teléfono] " + line)
        except Exception:
            pass

    def _reader(self):
        try:
            while True:
                data = self.sock.recv(4096)
                if not data:
                    break
        except Exception:
            pass
        if self.alive:
            self.log("AVISO: el teléfono cerró el canal de control (no recibirá toques).")
        self.alive = False

    def _send(self, msg):
        if not self.sock:
            return
        with self.lock:
            try:
                self.sock.sendall(msg)
            except OSError:
                self.alive = False

    def touch(self, action, pointer_id, x, y, w, h, pressure=0xFFFF):
        msg = struct.pack(">BBQiiHHHII", 2, action, pointer_id, int(x), int(y),
                          int(w), int(h), pressure, 0, 0)
        if action == MOVE:
            # Los movimientos se agrupan: se manda solo la última posición cada 8 ms (unas 125 veces
            # por segundo). Los juegos dibujan a 60-120 cuadros, así que no se nota, y adb trabaja mucho menos.
            with self.lock:
                self._pend[pointer_id] = msg
                if self._flusher is None:
                    self._flusher = threading.Thread(target=self._flush_loop, daemon=True)
                    self._flusher.start()
            self._pend_ev.set()
            return
        with self.lock:
            prev = self._pend.pop(pointer_id, None)     # primero el movimiento pendiente de este dedo
            if prev is not None:
                self._send_locked(prev)
            self._send_locked(msg)

    def _send_locked(self, msg):
        if not self.sock:
            return
        try:
            self.sock.sendall(msg)
        except OSError:
            self.alive = False

    def _flush_loop(self):
        while True:
            self._pend_ev.wait()
            time.sleep(0.008)
            with self.lock:
                self._pend_ev.clear()
                items = list(self._pend.values())
                self._pend.clear()
                for msg in items:
                    self._send_locked(msg)

    def keycode(self, code):
        for act in (0, 1):
            self._send(struct.pack(">BBIII", 0, act, code, 0, 0))

    def set_screen(self, on):
        self.screen_off = not on
        self._send(struct.pack(">BB", 10, 1 if on else 0))

    def close(self):
        try:
            if self.screen_off:
                self.set_screen(True)
        except Exception:
            pass
        try:
            if self.sock:
                self.sock.close()
        except Exception:
            pass
        self.sock = None
        self.alive = False
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
        except Exception:
            pass
        try:
            if self.port:
                self.tools.run_adb("forward", "--remove", "tcp:%d" % self.port,
                                   serial=self.serial, timeout=5)
        except Exception:
            pass


# --------------------------------------------------------------------------
# Ventana de scrcpy (Windows)
# --------------------------------------------------------------------------
class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


# --------------------------------------------------------------------------
# Ventana y cursor en Linux (X11). Misma interfaz que WinGeom. Requiere sesión Xorg, no Wayland.
# Usa libX11 directamente con ctypes (sin paquetes extra). Si no hay pantalla X, todo queda en "no".
# --------------------------------------------------------------------------
class X11Geom:
    _lib = None          # libX11 ya cargada; False si no se pudo cargar

    @classmethod
    def _load(cls):
        if cls._lib is None:
            cls._lib = False
            try:
                import ctypes.util
                lib = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
                c_ul, c_int, c_uint, c_vp, c_long = ctypes.c_ulong, ctypes.c_int, ctypes.c_uint, ctypes.c_void_p, ctypes.c_long
                P = ctypes.POINTER
                sig = {
                    "XInitThreads": ([], c_int),
                    "XOpenDisplay": ([ctypes.c_char_p], c_vp),
                    "XDefaultRootWindow": ([c_vp], c_ul),
                    "XInternAtom": ([c_vp, ctypes.c_char_p, c_int], c_ul),
                    "XQueryTree": ([c_vp, c_ul, P(c_ul), P(c_ul), P(P(c_ul)), P(c_uint)], c_int),
                    "XGetWindowProperty": ([c_vp, c_ul, c_ul, c_long, c_long, c_int, c_ul,
                                            P(c_ul), P(c_int), P(c_ul), P(c_ul), P(c_vp)], c_int),
                    "XTranslateCoordinates": ([c_vp, c_ul, c_ul, c_int, c_int, P(c_int), P(c_int), P(c_ul)], c_int),
                    "XGetGeometry": ([c_vp, c_ul, P(c_ul), P(c_int), P(c_int), P(c_uint), P(c_uint),
                                      P(c_uint), P(c_uint)], c_int),
                    "XWarpPointer": ([c_vp, c_ul, c_ul, c_int, c_int, c_uint, c_uint, c_int, c_int], c_int),
                    "XRaiseWindow": ([c_vp, c_ul], c_int),
                    "XSetInputFocus": ([c_vp, c_ul, c_int, c_ul], c_int),
                    "XGetInputFocus": ([c_vp, P(c_ul), P(c_int)], c_int),
                    "XFlush": ([c_vp], c_int),
                    "XFree": ([c_vp], c_int),
                    "XSetErrorHandler": ([c_vp], c_vp),
                }
                for name, (args, res) in sig.items():
                    fn = getattr(lib, name)
                    fn.argtypes = args
                    fn.restype = res
                lib.XInitThreads()
                # Un error de X (ventana que ya no existe) no debe cerrar el programa.
                cls._err_cb = ctypes.CFUNCTYPE(c_int, c_vp, c_vp)(lambda d, e: 0)
                lib.XSetErrorHandler(ctypes.cast(cls._err_cb, c_vp))
                cls._lib = lib
            except Exception:
                cls._lib = False
        return cls._lib

    def __init__(self, title):
        self.title = title
        self.hwnd = None
        self.pid = None          # proceso de scrcpy
        self.extra = set()       # ventanas propias que no cuentan como "otra aplicación"
        self._hidden = False
        self._lock = threading.RLock()
        self._atoms = {}
        self._titles = {}
        self.dpy = None
        self.root = 0
        self.u = None
        lib = self._load()
        if lib:
            try:
                self.dpy = lib.XOpenDisplay(None)     # usa la variable DISPLAY
            except Exception:
                self.dpy = None
            if self.dpy:
                self.root = lib.XDefaultRootWindow(self.dpy)
                self.u = lib

    def _atom(self, name):
        if name not in self._atoms:
            self._atoms[name] = self.u.XInternAtom(self.dpy, name.encode(), 0)
        return self._atoms[name]

    def _prop(self, win, name, req=0, length=1024):
        """Lee una propiedad. Formato 32 -> lista de enteros; formato 8 -> bytes. None si no existe."""
        lib = self.u
        at, n, after = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_ulong()
        fmt = ctypes.c_int()
        ptr = ctypes.c_void_p()
        st = lib.XGetWindowProperty(self.dpy, win, self._atom(name), 0, length, 0, req,
                                    ctypes.byref(at), ctypes.byref(fmt), ctypes.byref(n),
                                    ctypes.byref(after), ctypes.byref(ptr))
        if st != 0 or not ptr.value:
            return None
        try:
            if fmt.value == 32:
                arr = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ulong))
                return [arr[i] for i in range(n.value)]
            return ctypes.string_at(ptr.value, n.value)
        finally:
            lib.XFree(ptr)

    def _name(self, win):
        v = self._prop(win, "_NET_WM_NAME", self._atom("UTF8_STRING"), 512)
        if not isinstance(v, bytes):
            v = self._prop(win, "WM_NAME", 0, 512)
        if not isinstance(v, bytes):
            return None
        return v.decode("utf-8", "replace")

    def _children(self, win):
        kids = ctypes.POINTER(ctypes.c_ulong)()
        root, parent, n = ctypes.c_ulong(), ctypes.c_ulong(), ctypes.c_uint()
        if not self.u.XQueryTree(self.dpy, win, ctypes.byref(root), ctypes.byref(parent),
                                 ctypes.byref(kids), ctypes.byref(n)):
            return []
        try:
            return [kids[i] for i in range(n.value)]
        finally:
            if kids:
                self.u.XFree(ctypes.cast(kids, ctypes.c_void_p))

    def _alive(self, win):
        r, x, y, w, h, bw, dp = (ctypes.c_ulong(), ctypes.c_int(), ctypes.c_int(),
                                 ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint())
        return bool(self.u.XGetGeometry(self.dpy, win, ctypes.byref(r), ctypes.byref(x), ctypes.byref(y),
                                        ctypes.byref(w), ctypes.byref(h), ctypes.byref(bw), ctypes.byref(dp)))

    def _search(self, title, limit=3000):
        """Busca una ventana por su título recorriendo el árbol de ventanas."""
        stack, seen = [(self.root, 0)], 0
        while stack and seen < limit:
            w, depth = stack.pop()
            seen += 1
            if w != self.root and self._name(w) == title:
                return w
            if depth < 8:
                for c in self._children(w):
                    stack.append((c, depth + 1))
        return None

    def _find(self):
        if not self.dpy:
            return None
        with self._lock:
            if self.hwnd and self._alive(self.hwnd):
                return self.hwnd
            self.hwnd = self._search(self.title)
            return self.hwnd

    def client(self):
        h = self._find()
        if not h:
            return None
        with self._lock:
            r, x0, y0 = ctypes.c_ulong(), ctypes.c_int(), ctypes.c_int()
            w, hh, bw, dp = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
            if not self.u.XGetGeometry(self.dpy, h, ctypes.byref(r), ctypes.byref(x0), ctypes.byref(y0),
                                       ctypes.byref(w), ctypes.byref(hh), ctypes.byref(bw), ctypes.byref(dp)):
                return None
            tx, ty, child = ctypes.c_int(), ctypes.c_int(), ctypes.c_ulong()
            self.u.XTranslateCoordinates(self.dpy, h, self.root, 0, 0,
                                         ctypes.byref(tx), ctypes.byref(ty), ctypes.byref(child))
            if w.value <= 0 or hh.value <= 0:
                return None
            return tx.value, ty.value, w.value, hh.value

    def foreground(self):
        """True si la ventana activa es la del teléfono (o algo que pertenece a ella)."""
        if not self.dpy:
            return False
        with self._lock:
            act = self._prop(self.root, "_NET_ACTIVE_WINDOW", 0, 1)     # lo dice el gestor de ventanas
            if act:
                fg = act[0]
            else:                                                       # si no hay gestor, el foco de teclado
                f, rev = ctypes.c_ulong(), ctypes.c_int()
                self.u.XGetInputFocus(self.dpy, ctypes.byref(f), ctypes.byref(rev))
                fg = f.value
            if not fg or fg == 1:                                       # 1 = PointerRoot (sin foco fijo)
                return False
            h = self._find()
            if h and fg == h:
                return True
            if fg in self.extra:
                return True
            if self.pid:
                pids = self._prop(fg, "_NET_WM_PID", 0, 1)
                if pids and pids[0] == self.pid:
                    return True
        return False

    def find_title(self, title):
        if not self.dpy:
            return None
        with self._lock:
            w = self._titles.get(title)
            if w and self._alive(w):
                return w
            w = self._search(title)
            if w:
                self._titles[title] = w
            return w

    def focus(self):
        h = self._find()
        if h and self.dpy:
            with self._lock:
                self.u.XRaiseWindow(self.dpy, h)
                self.u.XSetInputFocus(self.dpy, h, 2, 0)          # RevertToParent, CurrentTime
                self.u.XFlush(self.dpy)

    def set_cursor(self, x, y):
        if self.dpy:
            with self._lock:
                self.u.XWarpPointer(self.dpy, 0, self.root, 0, 0, 0, 0, int(x), int(y))
                self.u.XFlush(self.dpy)

    def hide_cursor(self, hide):
        # En X11 el cursor se queda visible: ocultarlo requiere XFixes, que aquí no se usa.
        self._hidden = bool(hide)

    def clip(self, rect):
        # En X11 no se confina el cursor: el modo alternativo ya lo recentra cuando se aleja.
        return


class WinGeom:
    def __init__(self, title):
        self.title = title
        self.hwnd = None
        self.u = None
        if IS_WIN:
            u = _U
            u.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
            u.FindWindowW.restype = ctypes.c_void_p
            u.IsWindow.argtypes = [ctypes.c_void_p]
            u.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(RECT)]
            u.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(POINT)]
            u.GetForegroundWindow.restype = ctypes.c_void_p
            u.ClipCursor.argtypes = [ctypes.POINTER(RECT)]
            u.CreateCursor.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p]
            u.CreateCursor.restype = ctypes.c_void_p
            u.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            u.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
            u.SetForegroundWindow.argtypes = [ctypes.c_void_p]
            u.SetSystemCursor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
            self.u = u
        self._hidden = False
        self.pid = None          # proceso de scrcpy
        self.extra = set()       # ventanas propias que no cuentan como "otra aplicación"

    def _find(self):
        if not self.u:
            return None
        if self.hwnd and self.u.IsWindow(self.hwnd):
            return self.hwnd
        self.hwnd = self.u.FindWindowW(None, self.title)
        return self.hwnd

    def client(self):
        h = self._find()
        if not h:
            return None
        rc = RECT()
        pt = POINT(0, 0)
        self.u.GetClientRect(h, ctypes.byref(rc))
        self.u.ClientToScreen(h, ctypes.byref(pt))
        w, hh = rc.right - rc.left, rc.bottom - rc.top
        if w <= 0 or hh <= 0:
            return None
        return pt.x, pt.y, w, hh

    def foreground(self):
        """True si la ventana activa es la del teléfono (o algo que pertenece a ella)."""
        if not self.u:
            return False
        fg = self.u.GetForegroundWindow()
        if not fg:
            return False
        h = self._find()
        if h and fg == h:
            return True
        if fg in self.extra:
            return True
        if self.pid:
            pid = ctypes.c_ulong(0)
            self.u.GetWindowThreadProcessId(fg, ctypes.byref(pid))
            if pid.value == self.pid:
                return True
        return False

    def find_title(self, title):
        if not self.u:
            return None
        try:
            return self.u.FindWindowW(None, title)
        except Exception:
            return None

    def focus(self):
        h = self._find()
        if h and self.u:
            try:
                self.u.ShowWindow(h, 9)
                self.u.SetForegroundWindow(h)
            except Exception:
                pass

    def set_cursor(self, x, y):
        if self.u:
            self.u.SetCursorPos(int(x), int(y))

    def hide_cursor(self, hide):
        """Hace invisible el cursor de Windows (o lo devuelve a la normalidad)."""
        if not self.u:
            return
        try:
            if hide and not self._hidden:
                n = 32 * 32 // 8
                and_mask = (ctypes.c_ubyte * n)(*([0xFF] * n))
                xor_mask = (ctypes.c_ubyte * n)(*([0x00] * n))
                for cid in (32512, 32513, 32514, 32515, 32649, 32650):
                    h = self.u.CreateCursor(None, 0, 0, 32, 32, and_mask, xor_mask)
                    if h:
                        self.u.SetSystemCursor(h, cid)
                self._hidden = True
            elif not hide and self._hidden:
                restore_cursors()
                self._hidden = False
        except Exception:
            pass

    def clip(self, rect):
        """Encierra el cursor en un rectángulo (l, t, r, b). None = liberar."""
        if not self.u:
            return
        try:
            if rect is None:
                self.u.ClipCursor(None)
            else:
                rc = RECT(int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
                self.u.ClipCursor(ctypes.byref(rc))
        except Exception:
            pass


# --------------------------------------------------------------------------
# Lógica del mapeo (teclado/mouse -> toques)
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# Mouse directo (Raw Input): movimientos reales del mouse, sin depender del cursor
# --------------------------------------------------------------------------
if IS_WIN:
    class _WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", ctypes.c_uint),
                    ("lpfnWndProc", ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
                                                       ctypes.c_size_t, ctypes.c_ssize_t)),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", ctypes.c_void_p), ("hIcon", ctypes.c_void_p),
                    ("hCursor", ctypes.c_void_p), ("hbrBackground", ctypes.c_void_p),
                    ("lpszMenuName", ctypes.c_wchar_p), ("lpszClassName", ctypes.c_wchar_p)]

    class _MSG(ctypes.Structure):
        _fields_ = [("hwnd", ctypes.c_void_p), ("message", ctypes.c_uint), ("wParam", ctypes.c_size_t),
                    ("lParam", ctypes.c_ssize_t), ("time", ctypes.c_uint32), ("pt", POINT)]

    class _RAWINPUTDEVICE(ctypes.Structure):
        _fields_ = [("usUsagePage", ctypes.c_ushort), ("usUsage", ctypes.c_ushort),
                    ("dwFlags", ctypes.c_uint32), ("hwndTarget", ctypes.c_void_p)]

    class _RAWINPUTHEADER(ctypes.Structure):
        _fields_ = [("dwType", ctypes.c_uint32), ("dwSize", ctypes.c_uint32),
                    ("hDevice", ctypes.c_void_p), ("wParam", ctypes.c_size_t)]

    class _RAWMOUSE(ctypes.Structure):
        _fields_ = [("usFlags", ctypes.c_ushort), ("ulButtons", ctypes.c_uint32),
                    ("ulRawButtons", ctypes.c_uint32), ("lLastX", ctypes.c_int32),
                    ("lLastY", ctypes.c_int32), ("ulExtraInformation", ctypes.c_uint32)]

    class _RAWINPUT(ctypes.Structure):
        _fields_ = [("header", _RAWINPUTHEADER), ("mouse", _RAWMOUSE)]


class RawMouse:
    """Recibe cuánto se mueve el mouse de verdad. Solo escucha mientras el modo mira está activo,
    así no gasta nada de procesador el resto del tiempo (eso causaba tirones en la imagen)."""

    def __init__(self, callback):
        self.cb = callback
        self.ok = False
        self.ready = threading.Event()
        self.ack = threading.Event()
        self.hwnd = None
        self.registered = False
        if IS_WIN:
            self._buf = ctypes.create_string_buffer(256)
            self._ri = _RAWINPUT.from_buffer(self._buf)
            self._sz = ctypes.c_uint(256)
            self._hdr = ctypes.sizeof(_RAWINPUTHEADER)

    def start(self):
        if not IS_WIN:
            return False
        threading.Thread(target=self._run, daemon=True).start()
        self.ready.wait(3)
        return self.ok

    def enable(self, flag):
        """Activa o desactiva la escucha. Devuelve True si quedó como se pidió."""
        if not self.ok or not self.hwnd:
            return False
        try:
            self.ack.clear()
            _U.PostMessageW(self.hwnd, 0x0401, 1 if flag else 0, 0)
            if not self.ack.wait(0.5):
                return False
            return bool(self.registered) if flag else True
        except Exception:
            return False

    def _register(self, u, on):
        rid = _RAWINPUTDEVICE(1, 2, 0x100 if on else 0x1, self.hwnd if on else None)  # 0x1 = quitar
        ok = u.RegisterRawInputDevices(ctypes.byref(rid), 1, ctypes.sizeof(rid))
        self.registered = bool(ok) and on
        return bool(ok)

    def _handle(self, u, lparam):
        sz = self._sz
        sz.value = len(self._buf)
        r = u.GetRawInputData(lparam, 0x10000003, self._buf, ctypes.byref(sz), self._hdr)
        if r == 0xFFFFFFFF or r == 0:
            return
        ri = self._ri
        if ri.header.dwType == 0 and not (ri.mouse.usFlags & 1):  # 0 = mouse, bit 1 = coordenadas absolutas
            dx, dy = ri.mouse.lLastX, ri.mouse.lLastY
            if dx or dy:
                self.cb(dx, dy)

    def _run(self):
        try:
            u = _U
            k = _K
            proc_t = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint,
                                        ctypes.c_size_t, ctypes.c_ssize_t)
            u.DefWindowProcW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            u.DefWindowProcW.restype = ctypes.c_ssize_t
            u.GetRawInputData.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p,
                                          ctypes.POINTER(ctypes.c_uint), ctypes.c_uint]
            u.GetRawInputData.restype = ctypes.c_uint
            u.RegisterRawInputDevices.argtypes = [ctypes.POINTER(_RAWINPUTDEVICE), ctypes.c_uint, ctypes.c_uint]
            u.PostMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            u.PostMessageW.restype = ctypes.c_int
            u.CreateWindowExW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint,
                                          ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                          ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
            u.CreateWindowExW.restype = ctypes.c_void_p
            u.GetMessageW.argtypes = [ctypes.POINTER(_MSG), ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint]
            k.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
            k.GetModuleHandleW.restype = ctypes.c_void_p

            def proc(hwnd, msg, wp, lp):
                if msg == 0x00FF:  # WM_INPUT
                    try:
                        self._handle(u, lp)
                    except Exception:
                        pass
                elif msg == 0x0401:  # nuestro mensaje: activar / desactivar
                    try:
                        self._register(u, bool(wp))
                    except Exception:
                        self.registered = False
                    self.ack.set()
                    return 0
                return u.DefWindowProcW(hwnd, msg, wp, lp)

            self._proc = proc_t(proc)
            wc = _WNDCLASSW()
            wc.lpfnWndProc = self._proc
            wc.hInstance = k.GetModuleHandleW(None)
            wc.lpszClassName = "TCGamesRawInput"
            u.RegisterClassW(ctypes.byref(wc))
            hwnd = u.CreateWindowExW(0, "TCGamesRawInput", "TCGamesRawInput", 0, 0, 0, 0, 0,
                                     ctypes.c_void_p(-3), None, wc.hInstance, None)  # -3 = ventana solo de mensajes
            if not hwnd:
                raise RuntimeError("no se pudo crear la ventana de mensajes")
            self.hwnd = hwnd
            if not self._register(u, True):          # prueba: Windows debe aceptar el mouse directo
                raise RuntimeError("Windows no aceptó el mouse directo")
            self._register(u, False)                 # y se queda apagado hasta que se entre al modo mira
            self.ok = True
            self.ready.set()
            msg = _MSG()
            while u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                u.TranslateMessage(ctypes.byref(msg))
                u.DispatchMessageW(ctypes.byref(msg))
        except Exception:
            self.ok = False
            self.ready.set()


class PointerPool:
    def __init__(self):
        self.free = list(range(10))
        self.used = {}

    def acquire(self, owner):
        if owner in self.used:
            return self.used[owner]
        if not self.free:
            return None
        pid = self.free.pop(0)
        self.used[owner] = pid
        return pid

    def release(self, owner):
        pid = self.used.pop(owner, None)
        if pid is not None:
            self.free.append(pid)
            self.free.sort()


class Mapper:
    def __init__(self, geom, on_mode=None):
        self.geom = geom
        self.on_mode = on_mode or (lambda m: None)
        self.link = None
        self.profile = None
        self.phys = None          # (ancho, alto) físico del teléfono
        self.orient = "auto"      # auto / h / v
        self.lock = threading.RLock()
        self.pool = PointerPool()
        self.keys_down = set()
        self.mira = False
        self.joy_on = False
        self.cam_on = False
        self.cam_pos = [0.0, 0.0]
        self.cam_dx = 0.0
        self.cam_dy = 0.0
        self.cam_last = 0.0
        self.last_move = 0.0
        self.focus_check = 0.0
        self.last_dims = None
        self.last_pos = {}
        self.hide_cursor = True
        self.mouse_dpi = 800
        self.on_fullscreen = None
        self.on_profile_change = None
        self.raw_active = False
        self.last_xy = None
        self.warp_until = 0.0
        self.joy_target = None
        self.joy_cur = (0.0, 0.0)
        self.joy_start = 0.0
        self.turbo = {}
        self.held = set()
        self.wake = threading.Event()  # despierta el reloj cuando hay algo que atender
        self._dims_t = None            # caché de la ventana (se consulta cada 50 ms, no en cada movimiento)
        self._fg_t = None              # caché de "¿la ventana del teléfono está en primer plano?" (cada 100 ms)
        self._acc = threading.Lock()   # candado solo para el movimiento acumulado del mouse
        self.raw_enable = None
        self.buf = [0.0, 0.0]        # movimiento de la cámara pendiente de enviar (píxeles del teléfono)
        self._cam_sent = 0.0
        self.cam_ey = 0.0
        self._tick_t = time.perf_counter()
        self.tick_period = 0.002     # cada cuánto revisa el reloj de mapeo (s); en PCs lentas se alarga
        self.cam_interval = 0.0035   # cada cuánto envía el movimiento de cámara (s)

    # ---- geometría ----
    def dims(self):
        # Con caché: en Windows cada consulta son varias llamadas a la API, y un mouse de 1000 Hz
        # haría miles por segundo. La ventana casi nunca cambia en 50 ms.
        now = time.perf_counter()
        if self._dims_t is not None and now - self._dims_t[0] < 0.05:
            return self._dims_t[1]
        d = self._dims_now()
        self._dims_t = (now, d)
        return d

    def _fg_ok(self):
        now = time.perf_counter()
        if self._fg_t is None or now - self._fg_t[0] >= 0.1:
            self._fg_t = (now, self.geom.foreground())
        return self._fg_t[1]

    def _dims_now(self):
        c = self.geom.client()
        if not c or not self.phys:
            return None
        left, top, cw, ch = c
        big, small = max(self.phys), min(self.phys)
        if self.orient == "h":
            land = True
        elif self.orient == "v":
            land = False
        else:
            land = cw >= ch
        dw, dh = (big, small) if land else (small, big)
        scale = min(cw / dw, ch / dh)
        vw, vh = dw * scale, dh * scale
        d = dict(dw=dw, dh=dh, vw=vw, vh=vh, left=left, top=top, cw=cw, ch=ch,
                 ox=left + (cw - vw) / 2, oy=top + (ch - vh) / 2)
        self.last_dims = d
        return d

    # ---- toques ----
    def down(self, owner, fx, fy):
        self.wake.set()
        d = self.dims()
        if not d or not self.link:
            return False
        if owner in self.pool.used:
            return True
        pid = self.pool.acquire(owner)
        if pid is None:
            return False
        self.last_pos[owner] = (fx, fy)
        self._send(DOWN, pid, fx, fy, d)
        return True

    def move(self, owner, fx, fy):
        d = self.dims()
        pid = self.pool.used.get(owner)
        if not d or pid is None or not self.link:
            return
        self.last_pos[owner] = (fx, fy)
        self._send(MOVE, pid, fx, fy, d)

    def up(self, owner):
        pid = self.pool.used.get(owner)
        if pid is None:
            return
        d = self.dims() or self.last_dims
        if d and self.link:
            fx, fy = self.last_pos.get(owner, (0.5, 0.5))
            self._send(UP, pid, fx, fy, d)
        self.pool.release(owner)
        self.last_pos.pop(owner, None)

    def _send(self, action, pid, fx, fy, d):
        x = min(max(fx, 0.0), 1.0) * (d["dw"] - 1)
        y = min(max(fy, 0.0), 1.0) * (d["dh"] - 1)
        self.link.touch(action, pid, x, y, d["dw"], d["dh"], 0 if action == UP else 0xFFFF)

    def release_all(self):
        with self.lock:
            for owner in list(self.pool.used):
                self.up(owner)
            self.keys_down.clear()
            self.turbo.clear()
            self.held.clear()
            self.cam_ey = 0.0
            self.buf = [0.0, 0.0]
            self.joy_on = False
            self.joy_target = None
            self.cam_on = False
            self._take_motion()

    # ---- modo mira ----
    def set_mira(self, on):
        if on == self.mira:
            return
        self.mira = on
        self.wake.set()
        if self.raw_enable and self.raw_active:
            if not self.raw_enable(on) and on:
                self.raw_active = False       # el mouse directo no respondió: se usa el modo alternativo
        if on:
            d = self.dims()
            if d:
                cx = int(d["left"] + d["cw"] / 2)
                cy = int(d["top"] + d["ch"] / 2)
                half = max(40, int(min(d["cw"], d["ch"]) / 5))
                if self.raw_active:
                    # con el mouse directo basta con que el cursor no salga de la ventana
                    self.geom.clip((d["left"] + 3, d["top"] + 3, d["left"] + d["cw"] - 3, d["top"] + d["ch"] - 3))
                else:
                    self.geom.clip((cx - half, cy - half, cx + half, cy + half))
                self.last_xy = None
                self.warp_until = 0.0
                self.geom.set_cursor(cx, cy)
                if self.hide_cursor:
                    self.geom.hide_cursor(True)
                cam = (self.profile or {}).get("camara") or {}
                if cam.get("mantener", True) and self.link:
                    self._cam_touch()
        else:
            self.geom.clip(None)
            self.geom.hide_cursor(False)
            self.buf = [0.0, 0.0]
            if self.cam_on:
                self.up("cam")
                self.cam_on = False
        self.on_mode(on)

    # ---- teclado ----
    def on_key(self, name, pressed):
        """Devuelve una frase que explica qué hizo con la tecla (sirve para el diagnóstico)."""
        self.wake.set()
        with self.lock:
            if not self.link or not self.profile:
                return "sin conexión"
            if pressed:
                if name in self.keys_down:
                    return "repetida"
                self.keys_down.add(name)
            else:
                self.keys_down.discard(name)
            p = self.profile
            if pressed and name == p.get("tecla_mira", "f1"):
                self.set_mira(not self.mira)
                return "modo mira " + ("ACTIVADO" if self.mira else "desactivado")
            if pressed and name == p.get("tecla_turbo", "f4"):
                self.toggle_turbo()
                return "turbo"
            if pressed and name == p.get("tecla_retroceso", "f5"):
                self.toggle_option("retroceso", "Control de retroceso")
                return "control de retroceso"
            if pressed and name == p.get("tecla_ayuda", "f6"):
                self.toggle_option("ayuda", "Ayuda de puntería")
                return "ayuda de puntería"
            if pressed and name == p.get("tecla_reticula", "f7"):
                self.toggle_option("reticula", "Retícula")
                return "retícula"
            if pressed and name == p.get("tecla_pantalla", "f11"):
                if self.on_fullscreen:
                    self.on_fullscreen()
                return "pantalla completa"
            if pressed and self.mira and name == "esc":
                self.set_mira(False)
                return "modo mira desactivado"
            j = p.get("joystick")
            if j and name in j["teclas"].values():
                self.update_joystick()
                return "joystick"
            used = []
            for i, b in enumerate(p.get("botones", [])):
                if b.get("tecla") == name and not name.startswith("mouse_"):
                    self.button(i, b, pressed)
                    used.append(b.get("nombre", "botón"))
            if used:
                return "botón " + ", ".join(used)
            code = KEYCODES.get(p.get("sistema", {}).get(name, ""))
            if pressed and code:
                self.link.keycode(code)
                return "tecla del sistema"
            return "sin acción (esa tecla no está asignada a nada)" if pressed else ""

    def toggle_turbo(self):
        p = self.profile
        i = fire_index(p)
        if i is None:
            return
        b = p["botones"][i]
        if (b.get("turbo", 0) or 0) > 0:
            b["turbo_last"] = b["turbo"]
            b["turbo"] = 0
            on = False
        else:
            b["turbo"] = int(b.get("turbo_last", 12) or 12)
            on = True
        if self.on_profile_change:
            self.on_profile_change(p, "Turbo", on)

    def toggle_option(self, key, label):
        p = self.profile
        r = p.setdefault(key, {})
        r["activo"] = not r.get("activo", False)
        if self.on_profile_change:
            self.on_profile_change(p, label, r["activo"])

    def fire_held(self):
        i = fire_index(self.profile)
        return i is not None and ("btn%d" % i) in self.held

    def aim_held(self):
        i = aim_index(self.profile)
        return i is not None and ("btn%d" % i) in self.held

    def button(self, idx, b, pressed):
        owner = "btn%d" % idx
        rate = b.get("turbo", 0) or 0
        if pressed:
            self.held.add(owner)
            if rate > 0:
                if owner in self.turbo:
                    return
                self.turbo[owner] = {"b": b, "next": time.perf_counter() + 0.5 / rate, "down": True}
            self.down(owner, b["x"], b["y"])
        else:
            self.held.discard(owner)
            self.turbo.pop(owner, None)
            self.up(owner)

    def update_joystick(self):
        j = self.profile.get("joystick")
        if not j:
            return
        t = j["teclas"]
        dx = (t["derecha"] in self.keys_down) - (t["izquierda"] in self.keys_down)
        dy = (t["abajo"] in self.keys_down) - (t["arriba"] in self.keys_down)
        if dx == 0 and dy == 0:
            if self.joy_on:
                self.up("joy")
                self.joy_on = False
            self.joy_target = None
            return
        d = self.dims()
        if not d:
            return
        n = math.hypot(dx, dy)
        dx, dy = dx / n, dy / n
        r = j["radio"]
        self.joy_target = (j["x"] + dx * r * d["dh"] / d["dw"], j["y"] + dy * r)
        if not self.joy_on:
            if self.down("joy", j["x"], j["y"]):
                self.joy_on = True
                self.joy_cur = (j["x"], j["y"])
                self.joy_start = time.perf_counter()

    def _joystick_step(self, now):
        """Desliza el dedo del joystick poco a poco hacia la dirección elegida."""
        if not (self.joy_on and self.joy_target) or now - self.joy_start < 0.03:
            return
        d = self.dims()
        if not d:
            return
        j = self.profile["joystick"]
        cx, cy = self.joy_cur
        tx, ty = self.joy_target
        ex, ey = (tx - cx) * d["dw"], (ty - cy) * d["dh"]
        dist = math.hypot(ex, ey)
        if dist < 0.5:
            return
        step = max(j["radio"] * d["dh"] * 0.25, 1.0)
        if dist <= step:
            cx, cy = tx, ty
        else:
            cx += ex / dist * step / d["dw"]
            cy += ey / dist * step / d["dh"]
        self.joy_cur = (cx, cy)
        self.move("joy", cx, cy)

    def _turbo_step(self, now):
        for owner, st in list(self.turbo.items()):
            if now < st["next"]:
                continue
            rate = max(st["b"].get("turbo", 1) or 1, 1)
            half = 0.5 / rate
            st["next"] += half                 # mantiene el ritmo promedio aunque un ciclo llegue tarde
            if st["next"] < now - 0.05:
                st["next"] = now + half
            if st["down"]:
                self.up(owner)
                st["down"] = False
            else:
                self.down(owner, st["b"]["x"], st["b"]["y"])
                st["down"] = True

    # ---- mouse ----
    def on_click(self, name, pressed, px, py):
        self.wake.set()
        with self.lock:
            if not self.link or not self.profile:
                return
            d = self.dims()
            if not d:
                return
            if self.mira:
                for i, b in enumerate(self.profile.get("botones", [])):
                    if b.get("tecla") == name:
                        self.button(i, b, pressed)
                return
            fx = (px - d["ox"]) / d["vw"]
            fy = (py - d["oy"]) / d["vh"]
            if name == "mouse_left":
                if pressed:
                    if 0 <= fx <= 1 and 0 <= fy <= 1:
                        self.down("mouse", fx, fy)
                else:
                    self.up("mouse")
            elif name == "mouse_right" and pressed:
                self.link.keycode(KEYCODES["ATRAS"])
            elif name == "mouse_middle" and pressed:
                self.link.keycode(KEYCODES["INICIO"])

    def _add_motion(self, dx, dy):
        with self._acc:
            self.cam_dx += dx
            self.cam_dy += dy
        if not self.wake.is_set():          # despierta el reloj si estaba en reposo
            self.wake.set()

    def _take_motion(self):
        with self._acc:
            dx, dy = self.cam_dx, self.cam_dy
            self.cam_dx = self.cam_dy = 0.0
        return dx, dy

    def active(self):
        """True si hay algo de mapeo que vigilar de vez en cuando (mira, dedo apoyado, turbo, joystick)."""
        return bool(self.mira or self.pool.used or self.turbo or self.cam_on or self.joy_on)

    def needs_fast(self):
        """True solo si hay que atender muchas veces por segundo: movimiento pendiente, turbo, joystick
        o retroceso al disparar. Con la mira quieta, el reloj descansa."""
        if self.turbo or (self.joy_on and self.joy_target and self.joy_cur != self.joy_target):
            return True
        if self.mira and self.profile:
            if self.cam_dx or self.cam_dy or self.cam_ey or abs(self.buf[0]) >= 0.05 or abs(self.buf[1]) >= 0.05:
                return True
            r = self.profile.get("retroceso") or {}
            if r.get("activo") and self.fire_held():
                return True
        return False

    def on_raw(self, dx, dy):
        """Movimiento real del mouse (Raw Input). No usa el candado principal para no trabarse."""
        if self.mira and self.link and self.profile:
            self._add_motion(dx, dy)

    def on_move(self, px, py):
        with self.lock:
            if not self.link or not self.profile:
                return
            if self.mira:
                if self.raw_active or not self._fg_ok():
                    return
                d = self.dims()
                if not d:
                    return
                now = time.perf_counter()
                if now < self.warp_until or self.last_xy is None:
                    self.last_xy = (px, py)
                    return
                self._add_motion(px - self.last_xy[0], py - self.last_xy[1])
                self.last_xy = (px, py)
                cx = int(d["left"] + d["cw"] / 2)
                cy = int(d["top"] + d["ch"] / 2)
                half = max(40, int(min(d["cw"], d["ch"]) / 5))
                if abs(px - cx) > half * 0.5 or abs(py - cy) > half * 0.5:
                    self.geom.set_cursor(cx, cy)
                    self.last_xy = (cx, cy)
                    self.warp_until = now + 0.02
            elif "mouse" in self.pool.used:
                now = time.perf_counter()
                if now - self.last_move < 0.008:
                    return
                self.last_move = now
                d = self.dims()
                if not d:
                    return
                fx = min(max((px - d["ox"]) / d["vw"], 0.0), 1.0)
                fy = min(max((py - d["oy"]) / d["vh"], 0.0), 1.0)
                self.move("mouse", fx, fy)

    # ---- cámara con el mouse ----
    def _cam_touch(self):
        """Apoya el dedo de la cámara en su punto de inicio. La pequeña 'preparación' (ir y volver en el
        mismo instante) evita la zona muerta de los juegos, que era lo que causaba los saltos."""
        c = self.profile.get("camara")
        d = self.dims()
        if not c or not d:
            return False
        ax, ay = c["x"], c["y"]
        if not self.down("cam", ax, ay):
            return False
        self.cam_on = True
        self.cam_pos = [ax, ay]
        if c.get("preparar", True):
            p = min(28.0 / d["dw"], c.get("limite_x", 0.2) * 0.5)
            self.move("cam", ax + p, ay)
            self.move("cam", ax, ay)
        self.cam_last = time.perf_counter()
        return True

    def camera(self, dx, dy, ey=0.0):
        c = self.profile.get("camara")
        d = self.dims()
        if not c or not d:
            return
        sx = c.get("mira_x", 1.0)
        sy = c.get("mira_y", 1.0)
        if self.raw_active:
            # el mouse directo cuenta "pasos" que dependen de los DPI: se normaliza a 800 DPI
            f = 800.0 / max(100.0, float(self.mouse_dpi))
            sx, sy = sx * f, sy * f
        else:
            sx, sy = sx * 2.0, sy * 2.0   # el cursor se mueve menos que el mouse real
        k = 1.0
        a = self.profile.get("ayuda") or {}
        if a.get("activo") and (self.fire_held() or self.aim_held()):
            k = min(1.0, max(0.1, a.get("porcentaje", 60) / 100.0))
        ax, ay = c["x"], c["y"]
        lx, ly = c.get("limite_x", 0.2), c.get("limite_y", 0.3)
        # movimiento 1:1 (lineal, sin aceleración). El suavizado solo reparte el movimiento en
        # varios envíos seguidos: la distancia total que recorre la mira es exactamente la misma.
        self.buf[0] += dx * sx * k
        self.buf[1] += dy * sy * k
        alpha = 1.0 - 0.9 * min(max(float(c.get("suavizado", 20)), 0.0), 100.0) / 100.0
        # el suavizado se aplica por envío: si se envía menos seguido, se compensa para que el
        # tiempo que tarda en asentarse el movimiento sea el mismo que antes (a 0.0035 s por envío)
        alpha = alpha ** (self.cam_interval / 0.0035)
        ox = self.buf[0] if abs(self.buf[0]) < 0.5 else self.buf[0] * alpha
        oy = self.buf[1] if abs(self.buf[1]) < 0.5 else self.buf[1] * alpha
        self.buf[0] -= ox
        self.buf[1] -= oy
        mx = ox / d["dw"]
        my = (oy + ey) / d["dh"]
        if not self.cam_on:
            if not self._cam_touch():
                return
        nx, ny = self.cam_pos[0] + mx, self.cam_pos[1] + my
        if abs(nx - ax) > lx or abs(ny - ay) > ly:
            # el dedo llegó al borde: se levanta y se vuelve a apoyar en el centro sin pausa
            self.up("cam")
            self.cam_on = False
            if not self._cam_touch():
                return
            nx = ax + max(-lx, min(lx, mx))
            ny = ay + max(-ly, min(ly, my))
        self.cam_pos = [min(max(nx, 0.0), 1.0), min(max(ny, 0.0), 1.0)]
        self.move("cam", self.cam_pos[0], self.cam_pos[1])

    def tick(self):
        with self.lock:
            if not self.link or not self.profile:
                return
            now = time.perf_counter()
            dt = min(max(now - self._tick_t, 0.0), 0.05)
            self._tick_t = now
            self._joystick_step(now)
            self._turbo_step(now)
            r = self.profile.get("retroceso") or {}
            if self.mira and r.get("activo") and self.fire_held():
                # empuja la mira hacia abajo (o hacia arriba si está invertido) mientras se dispara
                self.cam_ey += r.get("fuerza", 30) * 8.0 * dt * (-1.0 if r.get("invertir") else 1.0)
            pend = (self.cam_dx or self.cam_dy or self.cam_ey or
                    abs(self.buf[0]) >= 0.05 or abs(self.buf[1]) >= 0.05)
            if self.mira and pend:
                if now - self._cam_sent >= self.cam_interval:       # por defecto cada 3.5 ms (~285 envíos/s)
                    self._cam_sent = now
                    mdx, mdy = self._take_motion()
                    self.camera(mdx, mdy, self.cam_ey)
                    self.cam_ey = 0.0
                    self.cam_last = now
            elif self.cam_on:
                c = self.profile.get("camara") or {}
                idle = now - self.cam_last
                if not c.get("mantener", True):
                    if idle > 0.15:
                        self.up("cam")
                        self.cam_on = False
                elif idle > 0.35:
                    # el dedo se queda apoyado; si está lejos del centro y no hay movimiento, se recentra
                    # en silencio para no llegar al borde en plena acción
                    far = (abs(self.cam_pos[0] - c.get("x", 0)) > 0.4 * c.get("limite_x", 0.2) or
                           abs(self.cam_pos[1] - c.get("y", 0)) > 0.4 * c.get("limite_y", 0.3))
                    if far:
                        self.up("cam")
                        self.cam_on = False
                        self._cam_touch()
                    self.cam_last = now
            if (self.mira or self.pool.used) and now - self.focus_check > 0.25:
                self.focus_check = now
                if not self.geom.foreground():
                    self.release_all()
                    self.set_mira(False)


# --------------------------------------------------------------------------
# Captura global de teclado y mouse
# --------------------------------------------------------------------------
ALIAS = {"shift_l": "shift", "shift_r": "shift", "ctrl_l": "ctrl", "ctrl_r": "ctrl",
         "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt", "cmd": "win", "cmd_l": "win",
         "cmd_r": "win"}


def key_name(key):
    from pynput import keyboard
    if isinstance(key, keyboard.KeyCode):
        vk = getattr(key, "vk", None)
        if vk is not None:
            if 0x41 <= vk <= 0x5A:
                return chr(vk).lower()
            if 0x30 <= vk <= 0x39:
                return chr(vk)
            if 0x60 <= vk <= 0x69:
                return "num%d" % (vk - 0x60)
        if key.char:
            return key.char.lower()
        return "vk%s" % vk
    name = getattr(key, "name", str(key))
    return ALIAS.get(name, name)


def _key_vk(key):
    """Código de tecla de Windows (virtual-key) de una tecla de pynput."""
    vk = getattr(key, "vk", None)
    if vk is None:
        vk = getattr(getattr(key, "value", None), "vk", None)
    return vk


MOUSE_VK = {"mouse_left": 0x01, "mouse_right": 0x02, "mouse_middle": 0x04}
_USER32_KEYS = ctypes.WinDLL("user32") if IS_WIN else None


def _key_is_down(vk):
    """True si Windows dice que la tecla o botón sigue apretado. Fuera de Windows no sabe: dice que sí."""
    if not IS_WIN or not vk:
        return True
    try:
        return bool(_USER32_KEYS.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return True


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def _cursor_pos():
    """Posición del cursor en Windows (None si no se puede leer)."""
    if not IS_WIN or _USER32_KEYS is None:
        return None
    p = _POINT()
    return (p.x, p.y) if _USER32_KEYS.GetCursorPos(ctypes.byref(p)) else None


class _Btn:
    def __init__(self, name):
        self.name = name


class MousePoller(threading.Thread):
    """Mouse en Windows: lee la posición y los botones unas 125 veces por segundo.
    Un escuchador de pynput llama a Python en cada movimiento (con un mouse de 1000 Hz son miles de
    veces por segundo) y eso consume mucho procesador. Aquí el costo es fijo, sin importar la velocidad
    del mouse, y no se pierde movimiento porque el programa suma las diferencias entre lecturas."""

    def __init__(self, hook, period=0.008, pos_fn=None, down_fn=None):
        super().__init__(daemon=True)
        self.hook = hook
        self.period = period
        self._pos_fn = pos_fn or _cursor_pos
        self._down_fn = down_fn or _key_is_down
        self._stop_ev = threading.Event()
        self._last = None
        self._down = {}

    def stop(self):
        self._stop_ev.set()

    def poll_once(self):
        pt = self._pos_fn()
        if not pt:
            return
        if pt != self._last:
            self._last = pt
            self.hook._move(pt[0], pt[1])
        for name, vk in MOUSE_VK.items():
            down = bool(self._down_fn(vk))
            if down != self._down.get(name, False):
                self._down[name] = down
                self.hook._click(pt[0], pt[1], _Btn(name[len("mouse_"):]), down)

    def run(self):
        while not self._stop_ev.is_set():
            try:
                self.poll_once()
            except Exception:
                pass
            self._stop_ev.wait(self.period)


class InputHook:
    def __init__(self, mapper, geom):
        from pynput import keyboard, mouse
        self.mapper = mapper
        self.geom = geom
        self.capture = None
        self.log = None
        self.verbose = lambda: False
        self.suppress_until = 0.0
        self._last_warn = 0.0
        self._last_err = 0.0
        self._vk = {}                  # código de tecla de Windows por nombre (para revisar si sigue apretada)
        self._mdown = {}               # botones del mouse apretados -> código de Windows
        self._last_xy = (0, 0)
        self._resync_t = 0.0
        self.kb = keyboard.Listener(on_press=self._press, on_release=self._release)
        self.ms = self._make_ms()

    def _make_ms(self):
        if IS_WIN:
            return MousePoller(self)
        return mouse.Listener(on_move=self._move, on_click=self._click)

    def start(self):
        self.kb.start()
        self.ms.start()

    def stop(self):
        self.kb.stop()
        self.ms.stop()

    def resync(self):
        """Suelta lo que el mapeador cree apretado pero Windows dice que ya está suelto.
        Pasa si Windows pierde un evento de soltar (p. ej. cuando el procesador va al límite)."""
        now = time.perf_counter()
        if now - self._resync_t < 0.5:
            return
        self._resync_t = now
        m = self.mapper
        for name in list(m.keys_down):
            vk = self._vk.get(name)
            if vk and not _key_is_down(vk):
                m.on_key(name, False)
        for name, vk in list(self._mdown.items()):
            if vk and not _key_is_down(vk):
                self._mdown.pop(name, None)
                m.on_click(name, False, self._last_xy[0], self._last_xy[1])

    def ensure_alive(self):
        """Si pynput dejó de funcionar, lo reinicia y lo dice en los mensajes."""
        from pynput import keyboard, mouse
        self.resync()
        for nombre in ("kb", "ms"):
            th = getattr(self, nombre)
            if th.is_alive():
                continue
            motivo = ""
            try:
                th.join(0.1)
            except Exception as e:
                motivo = " (%r)" % (e,)
            self._say("AVISO: el lector de %s se detuvo%s. Reiniciándolo..." %
                      ("teclado" if nombre == "kb" else "mouse", motivo))
            if nombre == "kb":
                self.kb = keyboard.Listener(on_press=self._press, on_release=self._release)
                self.kb.start()
            else:
                self.ms = self._make_ms()
                self.ms.start()

    def suppress(self, seconds):
        """Ignora el teclado un momento (cuando el propio programa teclea algo)."""
        self.suppress_until = time.time() + seconds

    def _say(self, msg):
        if self.log:
            self.log(msg)

    def _warn_focus(self, what):
        now = time.time()
        if self.mapper.link and now - self._last_warn > 5:
            self._last_warn = now
            self._say("AVISO: %s se ignoró porque la ventana del teléfono no está activa. "
                      "Haz clic dentro de esa ventana." % what)

    def _err(self, where, e):
        now = time.time()
        if now - self._last_err > 3:
            self._last_err = now
            self._say("[error en %s] %r" % (where, e))

    def _press(self, key):
        try:
            name = key_name(key)
            self._vk[name] = _key_vk(key)
            if self.capture:
                cb, self.capture = self.capture, None
                cb(name)
                return
            if time.time() < self.suppress_until:
                return
            if not self.geom.foreground():
                if self.verbose():
                    self._say("[teclado] '%s': ignorada, la ventana del teléfono no está activa" % name)
                else:
                    self._warn_focus("la tecla '%s'" % name)
                return
            res = self.mapper.on_key(name, True)
            if self.verbose() and res != "repetida":
                self._say("[teclado] '%s' -> %s" % (name, res))
        except Exception as e:
            self._err("teclado", e)

    def _release(self, key):
        try:
            # Una tecla soltada siempre se procesa: si se ignora, el mapeador la deja apretada para siempre.
            self.mapper.on_key(key_name(key), False)
        except Exception as e:
            self._err("teclado", e)

    def _click(self, x, y, button, pressed):
        try:
            name = "mouse_" + getattr(button, "name", str(button))
            if pressed and self.capture:
                cb, self.capture = self.capture, None
                cb(name)
                return
            fg = self.geom.foreground()
            if pressed and not fg:
                if self.verbose():
                    self._say("[mouse] '%s': ignorado, la ventana del teléfono no está activa" % name)
                return
            self.mapper.on_click(name, pressed, x, y)
            if pressed:
                self._mdown[name] = MOUSE_VK.get(name, 0)
            else:
                self._mdown.pop(name, None)
            if pressed and self.verbose():
                self._say("[mouse] '%s'" % name)
        except Exception as e:
            self._err("mouse", e)

    def _move(self, x, y):
        try:
            self._last_xy = (x, y)
            m = self.mapper
            if m.mira and m.raw_active:
                return                      # la cámara usa el mouse directo; esto no hace falta
            if m.mira or m.pool.used:
                m.on_move(x, y)
        except Exception as e:
            self._err("mouse", e)


# --------------------------------------------------------------------------
# Diseño visual (tema oscuro) y dibujo de los botones
# --------------------------------------------------------------------------
BG = "#0a0c11"
CARD = "#12151d"
CARD2 = "#1b2030"
FG = "#e8ebf4"
MUTED = "#8b93a7"
ACCENT = "#7c5cff"
ACCENT_H = "#9277ff"
CYAN = "#22d3ee"
AMBER = "#fbbf24"
GREEN = "#34d399"
RED = "#ef4444"
DARK = "#141824"
CAP = "#2d3447"
WHITE = "#f4f6fb"


def apply_theme(root):
    """Tema oscuro moderno. Si algo falla, se queda con el aspecto normal."""
    try:
        st = ttk.Style(root)
        st.theme_use("clam")
        root.configure(bg=BG)
        st.configure(".", background=CARD, foreground=FG, fieldbackground=CARD2, bordercolor=CARD2,
                     lightcolor=CARD, darkcolor=CARD, troughcolor=CARD2, focuscolor=CARD,
                     font=("Segoe UI", 10))
        st.configure("TFrame", background=BG)
        st.configure("Card.TFrame", background=CARD)
        st.configure("TLabel", background=BG, foreground=FG)
        st.configure("Card.TLabel", background=CARD, foreground=FG)
        st.configure("Muted.TLabel", background=CARD, foreground=MUTED, font=("Segoe UI", 9))
        st.configure("Title.TLabel", background=BG, foreground=FG, font=("Segoe UI", 22, "bold"))
        st.configure("Sub.TLabel", background=BG, foreground=MUTED)
        st.configure("CardTitle.TLabel", background=CARD, foreground=ACCENT_H, font=("Segoe UI", 9, "bold"))
        st.configure("Mode.TLabel", background=CARD, foreground=AMBER, font=("Segoe UI", 10, "bold"))
        st.configure("Card.TCheckbutton", background=CARD, foreground=FG)
        st.map("Card.TCheckbutton", background=[("active", CARD)], foreground=[("active", FG)],
               indicatorcolor=[("selected", ACCENT), ("!selected", CARD2)])
        st.configure("TButton", background=CARD2, foreground=FG, borderwidth=0, padding=(12, 7))
        st.map("TButton", background=[("active", "#2d3447"), ("disabled", CARD)],
               foreground=[("disabled", MUTED)])
        st.configure("Accent.TButton", background=ACCENT, foreground="#ffffff")
        st.map("Accent.TButton", background=[("active", ACCENT_H), ("disabled", CARD2)])
        st.configure("TCombobox", fieldbackground=CARD2, background=CARD2, foreground=FG,
                     arrowcolor=FG, bordercolor=CARD2, padding=5)
        st.map("TCombobox", fieldbackground=[("readonly", CARD2)], foreground=[("readonly", FG)],
               background=[("readonly", CARD2)])
        st.configure("TEntry", fieldbackground=CARD2, foreground=FG, insertcolor=FG, bordercolor=CARD2)
        st.configure("Horizontal.TScale", background=CARD, troughcolor=CARD2)
        st.configure("TNotebook", background=BG, borderwidth=0)
        st.configure("TNotebook.Tab", background=CARD, foreground=MUTED, padding=(16, 8), borderwidth=0)
        st.map("TNotebook.Tab", background=[("selected", CARD2)], foreground=[("selected", FG)])
        st.configure("Vertical.TScrollbar", background=CARD2, troughcolor=BG, arrowcolor=FG, bordercolor=BG)
        root.option_add("*TCombobox*Listbox.background", CARD2)
        root.option_add("*TCombobox*Listbox.foreground", FG)
        root.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    except Exception:
        pass


def make_card(parent, title):
    f = ttk.Frame(parent, style="Card.TFrame", padding=14)
    ttk.Label(f, text=title.upper(), style="CardTitle.TLabel").pack(anchor="w", pady=(0, 8))
    return f


_FrameBase = ttk.Frame if tk is not None else object


class ScrollFrame(_FrameBase):
    """Zona que se puede desplazar con la rueda del mouse (para pantallas pequeñas)."""

    def __init__(self, parent):
        super().__init__(parent)
        self.canvas = tk.Canvas(self, bg=BG, highlightthickness=0, height=300)
        sb = ttk.Scrollbar(self, orient="vertical", command=self.canvas.yview)
        self.inner = ttk.Frame(self.canvas)
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self._win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(self._win, width=e.width))
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self._wheel))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def _wheel(self, e):
        self.canvas.yview_scroll(int(-e.delta / 120), "units")


def _rrect(c, x1, y1, x2, y2, r, **kw):
    r = max(1.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r, x2, y2, x2 - r, y2,
           x1 + r, y2, x1, y2, x1, y2 - r, x1, y1 + r, x1, y1]
    return c.create_polygon(pts, smooth=True, **kw)


def _shadow_text(c, x, y, text, color, size, anchor="center"):
    f = ("Segoe UI", int(size), "bold")
    c.create_text(x + 1, y + 1, text=text, fill="#000000", font=f, anchor=anchor, justify="center")
    c.create_text(x, y, text=text, fill=color, font=f, anchor=anchor, justify="center")


def _keycap(c, cx, cy, text, size, pressed=False):
    """Tecla dibujada como un keycap."""
    fs = max(7, int(size * 0.5))
    w = max(size, len(text) * fs * 0.75 + size * 0.45)
    h = size
    x1, y1, x2, y2 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
    _rrect(c, x1, y1 + 2, x2, y2 + 3, size * 0.28, fill="#05070b", outline="")
    _rrect(c, x1, y1, x2, y2, size * 0.28, fill=GREEN if pressed else CAP,
           outline=GREEN if pressed else "#e5e9f5", width=1)
    c.create_text(cx, cy, text=text, fill="#0b0e14" if pressed else WHITE, font=("Segoe UI", fs, "bold"))


def _mouse_icon(c, cx, cy, size, which, pressed=False):
    """Mouse con el botón correspondiente resaltado."""
    w, h = size * 0.62, size * 0.98
    x1, y1, x2, y2 = cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2
    _rrect(c, x1, y1, x2, y2, w * 0.45, fill=CAP, outline=WHITE, width=1)
    ymid = y1 + h * 0.42
    col = GREEN if pressed else ACCENT_H
    if which == "left":
        c.create_rectangle(x1 + 2, y1 + 3, cx - 1, ymid - 1, fill=col, outline="")
    elif which == "right":
        c.create_rectangle(cx + 1, y1 + 3, x2 - 2, ymid - 1, fill=col, outline="")
    else:
        c.create_rectangle(cx - w * 0.09, y1 + h * 0.10, cx + w * 0.09, y1 + h * 0.32, fill=col, outline="")
    c.create_line(x1 + 1, ymid, x2 - 1, ymid, fill=WHITE)
    c.create_line(cx, y1 + 1, cx, ymid, fill=WHITE)


def draw_layout(c, p, W, H, used=(), keys_down=(), mira=True, sel=None, hint=True, show_cam=True):
    """Dibuja joystick, cámara y botones. Devuelve las zonas para arrastrar (editor)."""
    hits = []
    fs = max(8, int(H * 0.024))
    j = p.get("joystick")
    if j:
        cx, cy, r = j["x"] * W, j["y"] * H, j["radio"] * H
        on = "joy" in used
        col = GREEN if on else (WHITE if sel == ("joy", None) else CYAN)
        c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=col, width=3)
        c.create_oval(cx - r * 0.78, cy - r * 0.78, cx + r * 0.78, cy + r * 0.78, outline=col,
                      width=1, dash=(3, 4))
        k = max(14, r * 0.30)
        t = j["teclas"]
        for key, (ox, oy) in (("arriba", (0, -1)), ("abajo", (0, 1)),
                              ("izquierda", (-1, 0)), ("derecha", (1, 0))):
            _keycap(c, cx + ox * r * 0.58, cy + oy * r * 0.58, pretty_key(t[key]), k,
                    t[key] in keys_down)
        c.create_oval(cx - k * 0.4, cy - k * 0.4, cx + k * 0.4, cy + k * 0.4, fill=col, outline="")
        _shadow_text(c, cx, cy + r + fs, "MOVER", col, fs)
        hits.append(("joy", None, cx, cy, max(r, 30)))
    cam = p.get("camara")
    if cam and (mira and show_cam):
        ax, ay = cam["x"] * W, cam["y"] * H
        lx, ly = cam["limite_x"] * W, cam["limite_y"] * H
        col = WHITE if sel == ("cam", None) else AMBER
        c.create_rectangle(ax - lx, ay - ly, ax + lx, ay + ly, outline=col, dash=(6, 4), width=2)
        c.create_line(ax - 12, ay, ax + 12, ay, fill=col, width=2)
        c.create_line(ax, ay - 12, ax, ay + 12, fill=col, width=2)
        c.create_oval(ax - 4, ay - 4, ax + 4, ay + 4, fill=col, outline="")
        _shadow_text(c, ax, ay - 22, "CÁMARA", col, fs)
        hits.append(("cam", None, ax, ay, 40))
    for i, b in enumerate(p.get("botones", [])):
        bx, by = b["x"] * W, b["y"] * H
        br = max(14.0, b.get("tamano", 0.05) * H)
        on = ("btn%d" % i) in used
        chosen = sel == ("btn", i)
        ring = GREEN if on else (WHITE if chosen else ACCENT)
        c.create_oval(bx - br, by - br, bx + br, by + br, fill=DARK, outline=ring,
                      width=3 if (on or chosen) else 2)
        key = str(b.get("tecla", ""))
        if key.startswith("mouse_"):
            _mouse_icon(c, bx, by, br * 1.2, key[6:], on)
        else:
            _keycap(c, bx, by, pretty_key(key), br * 0.85, on)
        _shadow_text(c, bx, by + br + fs * 0.9, b.get("nombre", ""), WHITE, max(7, fs - 1))
        if b.get("turbo"):
            tx, ty = bx + br * 0.78, by - br * 0.78
            c.create_oval(tx - fs * 0.9, ty - fs * 0.9, tx + fs * 0.9, ty + fs * 0.9, fill=AMBER, outline="")
            c.create_text(tx, ty, text="x%d" % b["turbo"], fill="#1a1300", font=("Segoe UI", max(6, fs - 3), "bold"))
        hits.append(("btn", i, bx, by, max(br, 22)))
    if hint:
        if mira:
            _shadow_text(c, 14, 18, "MIRA ACTIVA  ·  Esc para salir", AMBER, fs, anchor="w")
        else:
            _keycap(c, 14 + fs * 1.2, 20, pretty_key(p.get("tecla_mira", "f1")), fs * 1.9)
            _shadow_text(c, 14 + fs * 3.4, 20, "modo mira", WHITE, fs, anchor="w")
    return hits


# --------------------------------------------------------------------------
# Editor de botones
# --------------------------------------------------------------------------
class Editor:
    def __init__(self, app, profile, serial, on_save):
        self.app = app
        self.p = copy.deepcopy(profile)
        self.on_save = on_save
        self.sel = ("joy", None)
        self.photo = None
        self.W, self.H = 800, 360
        self.hits = []
        self._loading = False
        self._load_screenshot(serial)

        self.win = tk.Toplevel(app.root)
        self.win.configure(bg=BG)
        self.win.title("Editor de botones - " + self.p["nombre"])
        self.win.protocol("WM_DELETE_WINDOW", self.close)
        left = ttk.Frame(self.win)
        left.pack(side="left", padx=(16, 8), pady=16, anchor="n")
        self.canvas = tk.Canvas(left, width=self.W, height=self.H, bg="#0b0d12", highlightthickness=0)
        self.canvas.pack()
        ttk.Label(left, text="Arrastra cada elemento hasta su lugar en la pantalla del juego.",
                  style="Sub.TLabel", wraplength=self.W).pack(anchor="w", pady=(8, 0))
        self.canvas.bind("<Button-1>", self.on_press)
        self.canvas.bind("<B1-Motion>", self.on_drag)

        right = ttk.Frame(self.win, style="Card.TFrame", padding=14)
        right.pack(side="left", fill="y", padx=(8, 16), pady=16)
        ttk.Button(right, text="Capturar pantalla del teléfono",
                   command=lambda: self.recapture(serial)).pack(fill="x", pady=(0, 8))
        self.listbox = tk.Listbox(right, width=32, height=8, exportselection=False, bg=CARD2, fg=FG,
                                  selectbackground=ACCENT, selectforeground="#ffffff", bd=0,
                                  highlightthickness=0, activestyle="none", font=("Segoe UI", 10))
        self.listbox.pack(fill="x", pady=4)
        self.listbox.bind("<<ListboxSelect>>", self.on_list)
        ttk.Button(right, text="Cambiar tecla o botón del mouse", style="Accent.TButton",
                   command=self.change_key).pack(fill="x", pady=(6, 2))
        ttk.Button(right, text="Cambiar teclas de movimiento", command=self.capture_joystick).pack(fill="x", pady=2)
        row = ttk.Frame(right, style="Card.TFrame")
        row.pack(fill="x", pady=2)
        ttk.Button(row, text="Añadir botón", command=self.add_button).pack(side="left", expand=True, fill="x", padx=(0, 3))
        ttk.Button(row, text="Quitar", command=self.remove_button).pack(side="left", expand=True, fill="x", padx=(3, 0))
        ttk.Label(right, text="Nombre del botón", style="Card.TLabel").pack(anchor="w", pady=(8, 0))
        self.name_var = tk.StringVar()
        ent = ttk.Entry(right, textvariable=self.name_var)
        ent.pack(fill="x")
        ent.bind("<KeyRelease>", self.on_name)
        self.lab_size, self.sc_size = self._scale(right, "Tamaño", 0.025, 0.12, 0.005, self.on_size)
        _, self.sc_turbo = self._scale(right, "Disparo rápido (toques por segundo, 0 = apagado)", 0, 100, 1, self.on_turbo)
        cam = self.p["camara"]
        _, self.sc_mx = self._scale(right, "Sensibilidad de la cámara - horizontal", 0.05, 5.0, 0.05, self.on_mx)
        _, self.sc_my = self._scale(right, "Sensibilidad de la cámara - vertical", 0.05, 5.0, 0.05, self.on_my)
        self.sc_mx.set(cam.get("mira_x", 1.0))
        self.sc_my.set(cam.get("mira_y", 1.0))
        self.status = tk.StringVar()
        ttk.Label(right, textvariable=self.status, style="Mode.TLabel", wraplength=280).pack(pady=6)
        ttk.Button(right, text="Guardar y cerrar", style="Accent.TButton", command=self.save).pack(fill="x", pady=2)
        ttk.Button(right, text="Cancelar", command=self.close).pack(fill="x", pady=2)
        self.refresh_list()
        self.draw()

    def _scale(self, parent, text, lo, hi, res, cmd):
        lab = ttk.Label(parent, text=text, style="Card.TLabel")
        lab.pack(anchor="w", pady=(8, 0))
        sc = tk.Scale(parent, from_=lo, to=hi, resolution=res, orient="horizontal", command=cmd,
                      bg=CARD, fg=FG, troughcolor=CARD2, highlightthickness=0, bd=0,
                      activebackground=ACCENT, length=260, sliderrelief="flat")
        sc.pack(fill="x")
        return lab, sc

    # ---- captura de pantalla ----
    def _load_screenshot(self, serial):
        self.photo = None
        t = self.app.tools
        if not (serial and t.ready):
            return
        try:
            r = t.run_adb("exec-out", "screencap", "-p", serial=serial, binary=True, timeout=25)
            data = r.stdout
            if r.returncode == 0 and data.startswith(b"\x89PNG"):
                img = tk.PhotoImage(data=base64.b64encode(data))
                f = max(1, math.ceil(img.width() / 900), math.ceil(img.height() / 540))
                if f > 1:
                    img = img.subsample(f)
                self.photo = img
                self.W, self.H = img.width(), img.height()
        except Exception:
            self.photo = None

    def recapture(self, serial):
        self._load_screenshot(serial)
        self.canvas.config(width=self.W, height=self.H)
        self.draw()

    # ---- dibujo ----
    def draw(self):
        c, W, H = self.canvas, self.W, self.H
        c.delete("all")
        if self.photo:
            c.create_image(0, 0, image=self.photo, anchor="nw")
        else:
            c.create_rectangle(0, 0, W, H, fill="#1a1e2b", outline="")
            c.create_text(W / 2, H - 28, fill=MUTED, width=W - 80,
                          text="Sin captura. Pon el juego en el teléfono (en horizontal), conéctalo "
                               "por USB y pulsa 'Capturar pantalla del teléfono'.")
        self.hits = draw_layout(c, self.p, W, H, sel=self.sel, hint=False)

    def _item(self):
        kind, i = self.sel
        if kind == "joy":
            return self.p["joystick"]
        if kind == "cam":
            return self.p["camara"]
        return self.p["botones"][i]

    def refresh_list(self):
        self.listbox.delete(0, "end")
        self.listbox.insert("end", "Joystick (movimiento)")
        self.listbox.insert("end", "Cámara con el mouse")
        for b in self.p["botones"]:
            self.listbox.insert("end", self._label(b))
        idx = 0 if self.sel[0] == "joy" else 1 if self.sel[0] == "cam" else 2 + self.sel[1]
        self.listbox.selection_clear(0, "end")
        self.listbox.selection_set(idx)
        self.name_var.set(self.p["botones"][self.sel[1]]["nombre"] if self.sel[0] == "btn" else "")
        self.sync_controls()

    def sync_controls(self):
        self._loading = True
        kind = self.sel[0]
        if kind == "joy":
            lo, hi, res, val, txt = 0.04, 0.30, 0.01, self.p["joystick"]["radio"], "Tamaño del joystick"
        elif kind == "cam":
            lo, hi, res, val, txt = 0.05, 0.45, 0.01, self.p["camara"]["limite_x"], "Área de la cámara"
        else:
            b = self.p["botones"][self.sel[1]]
            lo, hi, res, val, txt = 0.025, 0.12, 0.005, b.get("tamano", 0.05), "Tamaño del botón"
        self.lab_size.config(text=txt)
        self.sc_size.config(from_=lo, to=hi, resolution=res)
        self.sc_size.set(val)
        self.sc_turbo.set(self.p["botones"][self.sel[1]].get("turbo", 0) if kind == "btn" else 0)
        self._loading = False

    @staticmethod
    def _label(b):
        t = b.get("turbo", 0)
        return "%s  [%s]%s" % (b["nombre"], pretty_key(b["tecla"]), "  rápido %d/s" % t if t else "")

    # ---- interacción ----
    def on_list(self, _e):
        s = self.listbox.curselection()
        if not s:
            return
        i = s[0]
        self.sel = ("joy", None) if i == 0 else ("cam", None) if i == 1 else ("btn", i - 2)
        self.refresh_list()
        self.draw()

    def on_press(self, e):
        best, bd = None, 1e9
        for kind, i, x, y, hit in self.hits:
            d = math.hypot(e.x - x, e.y - y)
            if d <= hit and d < bd:
                best, bd = (kind, i), d
        if best:
            self.sel = best
            self.refresh_list()
            self.draw()

    def on_drag(self, e):
        fx = min(max(e.x / self.W, 0.0), 1.0)
        fy = min(max(e.y / self.H, 0.0), 1.0)
        tgt = self._item()
        tgt["x"], tgt["y"] = round(fx, 4), round(fy, 4)
        self.draw()

    def on_name(self, _e):
        if self.sel[0] == "btn":
            self.p["botones"][self.sel[1]]["nombre"] = self.name_var.get() or "Botón"
            s = self.listbox.curselection()
            self.listbox.delete(2, "end")
            for b in self.p["botones"]:
                self.listbox.insert("end", self._label(b))
            if s:
                self.listbox.selection_set(s[0])
            self.draw()

    def on_size(self, v):
        if self._loading:
            return
        v = float(v)
        kind = self.sel[0]
        if kind == "joy":
            self.p["joystick"]["radio"] = v
        elif kind == "cam":
            self.p["camara"]["limite_x"] = v
            self.p["camara"]["limite_y"] = min(0.48, round(v * 1.5, 3))
        else:
            self.p["botones"][self.sel[1]]["tamano"] = v
        self.draw()

    def on_turbo(self, v):
        if self._loading or self.sel[0] != "btn":
            return
        self.p["botones"][self.sel[1]]["turbo"] = int(float(v))
        s = self.listbox.curselection()
        self.listbox.delete(2, "end")
        for b in self.p["botones"]:
            self.listbox.insert("end", self._label(b))
        if s:
            self.listbox.selection_set(s[0])
        self.draw()

    def on_mx(self, v):
        self.p["camara"]["mira_x"] = float(v)

    def on_my(self, v):
        self.p["camara"]["mira_y"] = float(v)

    def add_button(self):
        n = len(self.p["botones"]) + 1
        self.p["botones"].append({"nombre": "Botón %d" % n, "tecla": "e", "x": 0.5, "y": 0.5,
                                  "tamano": 0.05, "turbo": 0})
        self.sel = ("btn", n - 1)
        self.refresh_list()
        self.draw()

    def remove_button(self):
        if self.sel[0] != "btn":
            return
        del self.p["botones"][self.sel[1]]
        self.sel = ("joy", None)
        self.refresh_list()
        self.draw()

    # ---- asignar teclas ----
    def _capture(self, text, cb):
        self.status.set(text)

        def got(name):
            self.win.after(0, lambda: cb(name))

        self.app.hook.capture = got

    def change_key(self):
        if self.sel[0] != "btn":
            self.status.set("Elige un botón de la lista para cambiarle la tecla.")
            return
        i = self.sel[1]

        def done(name):
            self.p["botones"][i]["tecla"] = name
            self.status.set("")
            self.refresh_list()
            self.draw()

        self._capture("Pulsa ahora la tecla (o un botón del mouse) para '%s'..." %
                      self.p["botones"][i]["nombre"], done)

    def capture_joystick(self):
        order = [("arriba", "ARRIBA"), ("abajo", "ABAJO"), ("izquierda", "IZQUIERDA"), ("derecha", "DERECHA")]

        def step(i):
            if i >= len(order):
                self.status.set("")
                self.draw()
                return
            key, lab = order[i]

            def got(name):
                self.p["joystick"]["teclas"][key] = name
                self.draw()
                step(i + 1)

            self._capture("Pulsa la tecla para ir %s..." % lab, got)

        step(0)

    def save(self):
        self.app.hook.capture = None
        self.on_save(self.p)
        self.win.destroy()

    def close(self):
        self.app.hook.capture = None
        self.win.destroy()


# --------------------------------------------------------------------------
# Estadísticas del teléfono: ping, temperatura, batería (y FPS que llega de scrcpy)
# --------------------------------------------------------------------------
class PhoneStats:
    """Mantiene una consola abierta con el teléfono para medir el ping y leer la temperatura."""

    def __init__(self, tools, serial, log, interval=1.0):
        self.interval = interval
        self.tools = tools
        self.serial = serial
        self.log = log
        self.proc = None
        self.q = queue.Queue()
        self.running = False
        self.ping = None
        self.temp = None
        self.batt = None

    def start(self):
        self.proc = subprocess.Popen([self.tools.adb, "-s", self.serial, "shell"], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                     bufsize=1, encoding="utf-8", errors="replace", creationflags=NOWIN)
        self.running = True
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._loop, daemon=True).start()

    def stop(self):
        self.running = False
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
        except Exception:
            pass

    def _read(self):
        try:
            for line in self.proc.stdout:
                self.q.put(line.strip())
        except Exception:
            pass
        self.q.put(None)

    def _cmd(self, text):
        self.proc.stdin.write(text + "\n")
        self.proc.stdin.flush()

    def _wait(self, token, timeout, collect=None):
        end = time.time() + timeout
        while time.time() < end:
            try:
                line = self.q.get(timeout=max(0.01, end - time.time()))
            except queue.Empty:
                return False
            if line is None:
                return False
            if line == token:
                return True
            if collect is not None:
                collect.append(line)
        return False

    def _loop(self):
        n = 0
        last_temp = 0.0
        try:
            while self.running and self.proc.poll() is None:
                n += 1
                tok = "TCGP%d" % n
                t0 = time.perf_counter()
                self._cmd("echo " + tok)
                if self._wait(tok, 2.0):
                    self.ping = (time.perf_counter() - t0) * 1000.0
                else:
                    self.ping = None
                if time.time() - last_temp > 10:
                    last_temp = time.time()
                    tok2 = "TCGT%d" % n
                    lines = []
                    # leer dos archivos del sistema es mucho más liviano que "dumpsys" y no estorba al juego
                    self._cmd("cat /sys/class/power_supply/battery/temp "
                              "/sys/class/power_supply/battery/capacity 2>/dev/null; echo " + tok2)
                    if self._wait(tok2, 3.0, lines):
                        nums = [ln for ln in lines if re.fullmatch(r"-?\d+", ln)]
                        if len(nums) >= 2:
                            v = int(nums[0])
                            self.temp = v / 10.0 if abs(v) > 100 else float(v)
                            self.batt = int(nums[1])
                        else:
                            tok3 = "TCGD%d" % n
                            lines = []
                            self._cmd("dumpsys battery | grep -E 'temperature|level'; echo " + tok3)
                            if self._wait(tok3, 4.0, lines):
                                for ln in lines:
                                    m = re.match(r"temperature:\s*(-?\d+)", ln)
                                    if m:
                                        self.temp = int(m.group(1)) / 10.0
                                    m = re.match(r"level:\s*(\d+)", ln)
                                    if m:
                                        self.batt = int(m.group(1))
                time.sleep(self.interval)
        except Exception:
            pass
        self.running = False


class StatsHUD:
    """Cuadrito con FPS, ping y temperatura sobre la pantalla del teléfono."""
    TITLE = "ScrcpyGamesHUD"

    def __init__(self, app):
        self.app = app
        self.win = None
        self.lbl = None
        self.shown = False
        self.pos = None
        self.text = None
        self.text_t = 0.0

    def create(self):
        w = tk.Toplevel(self.app.root)
        w.title(self.TITLE)
        w.overrideredirect(True)
        w.configure(bg="#0b0d12")
        self.lbl = tk.Label(w, text=self.app.stats_text(), bg="#0b0d12", fg="#ffffff",
                            font=("Consolas", 11, "bold"), padx=10, pady=4)
        self.lbl.pack()
        w.attributes("-topmost", True)
        w.withdraw()
        self.win = w

    def hide(self):
        if self.win and self.shown:
            self.win.withdraw()
            self.shown = False

    def destroy(self):
        try:
            if self.win:
                self.win.destroy()
        except Exception:
            pass
        self.win = None

    def update(self):
        app = self.app
        if not (app.hud_var.get() and app.running):
            self.hide()
            return
        c = app.geom.client()
        if not c:
            self.hide()
            return
        h = app.geom.find_title(self.TITLE)
        if h:
            app.geom.extra.add(h)      # esta ventana cuenta como parte del juego
        if not app.geom.foreground():
            self.hide()
            return
        if self.win is None:
            self.create()
        now = time.time()
        if now - self.text_t >= 1.0 or self.text is None:     # el texto cambia como mucho una vez por segundo
            text = app.stats_text()
            if text != self.text:
                self.lbl.config(text=text)
                self.text = text
            self.text_t = now
        pos = "+%d+%d" % (c[0] + 10, c[1] + 10)
        if pos != self.pos:
            self.win.geometry(pos)
            self.pos = pos
        if not self.shown:
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.shown = True


# --------------------------------------------------------------------------
# Retícula (mira en pantalla)
# --------------------------------------------------------------------------
RETICLE_STYLES = ["Cruz", "Punto", "Círculo", "Círculo y punto", "Cruz y punto"]
RETICLE_COLORS = [("Verde", "#00ff66"), ("Rojo", "#ff3b30"), ("Cian", "#22d3ee"), ("Amarillo", "#ffd60a"),
                  ("Blanco", "#ffffff"), ("Magenta", "#ff2d95"), ("Naranja", "#ff9f0a")]


def reticle_half(cfg):
    """Mitad del lado del cuadro que necesita la retícula."""
    return int(cfg.get("hueco", 4)) + int(cfg.get("tamano", 18)) + int(cfg.get("grosor", 2)) + 6


def draw_crosshair(c, cfg, cx, cy):
    col = cfg.get("color", "#00ff66")
    size = int(cfg.get("tamano", 18))
    th = max(1, int(cfg.get("grosor", 2)))
    gap = int(cfg.get("hueco", 4))
    style = cfg.get("estilo", "Cruz")
    outline = bool(cfg.get("contorno", True))

    def line(x1, y1, x2, y2):
        if outline:
            c.create_line(x1, y1, x2, y2, fill="#000000", width=th + 2, capstyle="butt")
        c.create_line(x1, y1, x2, y2, fill=col, width=th, capstyle="butt")

    def circle(r):
        if outline:
            c.create_oval(cx - r, cy - r, cx + r, cy + r, outline="#000000", width=th + 2)
        c.create_oval(cx - r, cy - r, cx + r, cy + r, outline=col, width=th)

    def dot(r):
        if outline:
            c.create_oval(cx - r - 1, cy - r - 1, cx + r + 1, cy + r + 1, fill="#000000", outline="")
        c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline="")

    def cross():
        for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            line(cx + dx * gap, cy + dy * gap, cx + dx * (gap + size), cy + dy * (gap + size))

    if style == "Punto":
        dot(max(2, th + 1))
    elif style == "Círculo":
        circle(max(3, size))
    elif style == "Círculo y punto":
        circle(max(3, size))
        dot(max(2, th))
    elif style == "Cruz y punto":
        cross()
        dot(max(2, th))
    else:
        cross()


def clickthrough(win):
    """Hace que la ventana flotante deje pasar los clics y no robe el foco. Devuelve sus identificadores."""
    ids = set()
    if not IS_WIN or not win:
        return ids
    try:
        u = _U
        u.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        u.GetWindowLongW.restype = ctypes.c_long
        u.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        u.GetAncestor.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        u.GetAncestor.restype = ctypes.c_void_p
        top = u.GetAncestor(win.winfo_id(), 2)      # la ventana de verdad (no la interna de Tk)
        if top:
            ex = u.GetWindowLongW(top, -20)
            u.SetWindowLongW(top, -20, ex | 0x20 | 0x08000000 | 0x80)   # transparente a clics | sin foco | herramienta
            ids.add(top)
    except Exception:
        pass
    return ids


class Crosshair:
    """Retícula flotante en el centro de la pantalla del teléfono."""
    TITLE = "ScrcpyGamesReticula"
    KEY = "#010101"

    def __init__(self, app):
        self.app = app
        self.win = None
        self.cv = None
        self.shown = False
        self.pos = None
        self.sig = None

    def create(self):
        w = tk.Toplevel(self.app.root)
        w.title(self.TITLE)
        w.overrideredirect(True)
        w.configure(bg=self.KEY)
        try:
            w.attributes("-transparentcolor", self.KEY)
        except Exception:
            pass
        self.cv = tk.Canvas(w, bg=self.KEY, highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        w.attributes("-topmost", True)
        w.withdraw()
        self.win = w

    def hide(self):
        if self.win and self.shown:
            self.win.withdraw()
            self.shown = False

    def destroy(self):
        try:
            if self.win:
                self.win.destroy()
        except Exception:
            pass
        self.win = None

    def update(self):
        app = self.app
        p = app.mapper.profile
        cfg = (p or {}).get("reticula") or {}
        if not (app.running and cfg.get("activo")):
            self.hide()
            return
        if cfg.get("solo_mira") and not app.mapper.mira:
            self.hide()
            return
        d = app.mapper.dims()
        if not d:
            self.hide()
            return
        h = app.geom.find_title(self.TITLE)
        if h:
            app.geom.extra.add(h)
        if not app.geom.foreground():
            self.hide()
            return
        if self.win is None:
            self.create()
        half = reticle_half(cfg)
        box = 2 * half
        cx = d["ox"] + d["vw"] / 2.0 + int(cfg.get("x", 0))
        cy = d["oy"] + d["vh"] / 2.0 + int(cfg.get("y", 0))
        pos = "%dx%d+%d+%d" % (box, box, int(cx - half), int(cy - half))
        if pos != self.pos:
            self.win.geometry(pos)
            self.pos = pos
        sig = (box, json.dumps(cfg, sort_keys=True))
        if sig != self.sig:
            self.sig = sig
            self.cv.delete("all")
            draw_crosshair(self.cv, cfg, half, half)
        if not self.shown:
            self.win.deiconify()
            self.win.attributes("-topmost", True)
            self.win.update_idletasks()
            for hid in clickthrough(self.win):
                app.geom.extra.add(hid)
            self.shown = True


# --------------------------------------------------------------------------
# Ventana principal
# --------------------------------------------------------------------------
PAYPAL_URL = "https://www.paypal.com/paypalme/danvill5"


def _recurso(nombre):
    """Busca un archivo junto al programa (o dentro del .exe ya compilado)."""
    bases = []
    if getattr(sys, "frozen", False):
        bases.append(Path(getattr(sys, "_MEIPASS", APP_DIR)))
    bases.append(APP_DIR)
    for b in bases:
        if (b / nombre).exists():
            return b / nombre
    return None


def preparar_ventana(root):
    """Pone el icono del programa y, en Windows 10/11, una barra de título oscura."""
    ico = _recurso("icono_scrcpy_games.ico")
    png = _recurso("icono_scrcpy_games.png")
    if IS_WIN and ico:
        try:
            root.iconbitmap(str(ico))
        except Exception:
            pass
    if png:
        try:
            img = tk.PhotoImage(file=str(png))
            img = img.subsample(max(1, img.width() // 64))
            root.iconphoto(True, img)
            root._icono_ref = img          # que Tk no borre la imagen
        except Exception:
            pass
    if IS_WIN:
        try:
            root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
            valor = ctypes.c_int(1)
            for attr in (20, 19):      # 20 en Windows 10 (2004+) y 11; 19 en versiones anteriores
                if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(valor),
                                                              ctypes.sizeof(valor)) == 0:
                    break
        except Exception:
            pass


class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Scrcpy Games Pc")
        preparar_ventana(self.root)
        self.root.geometry("760x720")
        self.tools = Tools()
        self.geom = (WinGeom if IS_WIN else X11Geom)(WINDOW_TITLE)
        self.mapper = Mapper(self.geom, self.on_mode)
        self.settings = load_settings()
        self.link = None
        self.serial = None
        self.old_stayon = None
        self.client = None
        self.running = False
        self.busy = False
        self.dev_map = {}
        self.hook = None
        self.raw = None
        self.stats = None
        self.fps_now = None
        self.fps_time = 0.0
        self.fps_hist = []
        self.cleanup_thread = None
        self._syncing = False
        restore_cursors()
        self.build_ui()
        self.hud = StatsHUD(self)
        self.crosshair = Crosshair(self)
        self.mapper.on_fullscreen = lambda: self.ui(self.toggle_fullscreen)
        self.mapper.on_profile_change = self._profile_changed
        self.root.after(300, self._hud_loop)
        self.refresh_tools()
        self.refresh_devices()
        self.start_hook()
        self.sync_turbo_ui()
        if self._slow_note:
            self.log(self._slow_note)
        threading.Thread(target=self._tick_loop, daemon=True).start()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    # ---- utilidades ----
    def ui(self, fn):
        self.root.after(0, fn)

    def log(self, msg):
        def _do():
            self.logbox.configure(state="normal")
            self.logbox.insert("end", msg + "\n")
            try:
                if int(self.logbox.index("end-1c").split(".")[0]) > 600:
                    self.logbox.delete("1.0", "150.0")
            except Exception:
                pass
            self.logbox.see("end")
            self.logbox.configure(state="disabled")
        self.ui(_do)

    def _hud_loop(self):
        try:
            self.hud.update()
            self.crosshair.update()
            self.update_stat_labels()
        except Exception:
            pass
        try:
            if self.hook is not None and hasattr(self.hook, "ensure_alive"):
                self.hook.ensure_alive()
        except Exception:
            pass
        self.root.after(self.hud_ms if self.running else 1000, self._hud_loop)

    def stats_text(self):
        st = self.stats
        fps = self.fps_now if (self.fps_now is not None and time.time() - self.fps_time < 3) else None
        ping = st.ping if st else None
        temp = st.temp if st else None
        batt = st.batt if st else None
        txt = "FPS %s   Ping %s   Temp %s" % (
            fps if fps is not None else "--",
            ("%d ms" % round(ping)) if ping is not None else "--",
            ("%.1f °C" % temp) if temp is not None else "--")
        if batt is not None:
            txt += "   Bat %d%%" % batt
        return txt

    def update_stat_labels(self):
        st = self.stats if self.running else None
        fps = self.fps_now if (self.running and self.fps_now is not None and time.time() - self.fps_time < 3) else None
        ping = st.ping if st else None
        temp = st.temp if st else None
        batt = st.batt if st else None

        def put(key, text, color):
            w = self.stat_vals[key]
            if w.cget("text") != text or str(w.cget("fg")) != color:
                w.config(text=text, fg=color)

        if self.running and len(self.fps_hist) >= 5:
            h = self.fps_hist
            txt = "Estabilidad de la imagen (últimos %d s): mínimo %d, promedio %d FPS" % (len(h), min(h), sum(h) // len(h))
            if min(h) < 0.7 * max(h):
                txt += ". Hay caídas: prueba más suavizado, menos resolución o menos bitrate."
        else:
            txt = "Estabilidad de la imagen: conecta para medirla"
        if self.fps_min_var.get() != txt:
            self.fps_min_var.set(txt)
        put("fps", "--" if fps is None else str(fps), MUTED if fps is None else (RED if fps < 20 else AMBER if fps < 40 else GREEN))
        put("ping", "--" if ping is None else "%d ms" % round(ping),
            MUTED if ping is None else (RED if ping > 100 else AMBER if ping > 50 else GREEN))
        put("temp", "--" if temp is None else "%.1f °C" % temp,
            MUTED if temp is None else (RED if temp >= 45 else AMBER if temp >= 40 else GREEN))
        put("bat", "--" if batt is None else "%d%%" % batt,
            MUTED if batt is None else (RED if batt <= 15 else AMBER if batt <= 30 else GREEN))

    def _tick_loop(self):
        """Reloj de 500 veces por segundo mientras haga falta; si no, duerme y no gasta procesador."""
        period = self.mapper.tick_period
        nxt = time.perf_counter()
        hires = False
        while True:
            m = self.mapper
            if m.link is None or not m.needs_fast():
                if hires:
                    hires = False
                    if IS_WIN:
                        try:
                            _W.timeEndPeriod(1)
                        except Exception:
                            pass
                m.wake.clear()
                if m.link is None or not m.needs_fast():
                    if m.link is not None and m.active():
                        # en reposo: el dedo apoyado se revisa 20 veces por segundo y la mira 4 veces
                        m.wake.wait(0.05 if m.cam_on else 0.25)
                        try:
                            m.tick()                # foco y recentrado; barato si no hay movimiento
                        except Exception:
                            pass
                    else:
                        m.wake.wait(0.25)
                nxt = time.perf_counter()
                continue
            if not hires:
                hires = True
                if IS_WIN:
                    try:
                        _W.timeBeginPeriod(1)
                    except Exception:
                        pass
                nxt = time.perf_counter()
            nxt += period
            d = nxt - time.perf_counter()
            if d > 0:
                time.sleep(d)
            else:
                # El trabajo del ciclo tardó más que el periodo: no se acumula el atraso y se cede el
                # procesador un momento. Antes el bucle no dormía nunca y giraba al 100 % del procesador.
                nxt = time.perf_counter()
                time.sleep(0.001)
            try:
                m.tick()
            except Exception:
                pass

    def start_hook(self):
        try:
            self.hook = InputHook(self.mapper, self.geom)
            self.hook.log = self.log
            self.hook.verbose = self.diag_var.get
            self.hook.start()
            if IS_WIN:
                self.raw = RawMouse(self.mapper.on_raw)
                self.mapper.raw_active = self.raw.start()
                self.mapper.raw_enable = self.raw.enable if self.mapper.raw_active else None
                self.log("Mira: mouse directo %s." % ("activado" if self.mapper.raw_active
                                                      else "no disponible (usando el modo alternativo)"))
        except ImportError:
            self.hook = type("H", (), {"capture": None})()
            self.log("FALTA 'pynput'. Si usas el .exe, vuelve a crearlo con CREAR_INSTALADOR.bat. Si usas Python, abre con ABRIR.bat.")

    def on_mode(self, mira):
        def _do():
            try:
                tm = pretty_key(self.special_key("tecla_mira"))
            except Exception:
                tm = "F1"
            if mira:
                self.mode_var.set("Modo: MIRA (el mouse mueve la cámara) - Esc o %s para salir" % tm)
            else:
                self.mode_var.set("Modo: PUNTERO (el mouse toca la pantalla) - %s para mira" % tm)
        self.ui(_do)

    # ---- interfaz ----
    def set_btn(self, text):
        look = {
            "DETENER": (RED, "#f87171", "● Conectado", GREEN),
            "CONECTAR": (ACCENT, ACCENT_H, "● Desconectado", MUTED),
            "Conectando...": (ACCENT, ACCENT_H, "● Conectando…", AMBER),
        }
        bg, hover, status, color = look.get(text, look["CONECTAR"])
        self.btn_connect.config(text=text, bg=bg, activebackground=hover)
        self.status_var.set(status)
        self.status_lbl.config(fg=color)

    def build_ui(self):
        apply_theme(self.root)
        sh = self.root.winfo_screenheight()
        self.root.geometry("1020x%d" % min(860, max(640, sh - 90)))
        self.root.minsize(940, 600)
        s = self.settings
        if s.get("ver", 0) < 7:          # nivel de PC nuevo: se reinician una vez y luego se respetan tus cambios
            for k in ("calidad", "fps", "bitrate", "buffer", "hud", "audio", "hwdec"):
                s.pop(k, None)
        if s.get("ver", 0) < 6:          # ajustes de calidad nuevos: se descartan los viejos
            for k in ("calidad", "fps", "rellenar", "bitrate", "buffer", "hud"):
                s.pop(k, None)
        tier = hardware_tier()
        base = TIER_DEFAULTS[tier]
        self.tier = tier
        self.mapper.tick_period = base["tick"]          # menos despertares por segundo en PCs lentas
        self.mapper.cam_interval = base["cam"]
        self.hud_ms = base["hud_ms"]
        self.stats_interval = base["ping"]
        self._slow_note = ""
        if tier != "normal" and "calidad" not in s:
            cpu = os.environ.get("PROCESSOR_IDENTIFIER", "procesador")
            ram = total_ram_mb()
            self._slow_note = ("Tu PC tiene %d núcleos%s (%s). Apliqué el ajuste '%s': %s px, %s FPS, %s Mbps, "
                               "sin el cuadro de FPS sobre la pantalla. Puedes subirlos en Conexión si va fluido."
                               % (os.cpu_count() or 2, (" y %d MB de RAM" % ram) if ram else "", cpu[:60],
                                  TIER_NAMES[tier], base["calidad"], base["fps"], base["bitrate"]))
        self.q_var = tk.StringVar(value=s.get("calidad", base["calidad"]))
        self.fps_var = tk.StringVar(value=s.get("fps", base["fps"]))
        self.bit_var = tk.StringVar(value=s.get("bitrate", base["bitrate"]))
        self.codec_var = tk.StringVar(value=s.get("codec", "H.264"))
        self.hw_var = tk.StringVar(value=s.get("hwdec", base["hwdec"]))
        self.buf_var = tk.StringVar(value=s.get("buffer", base["buffer"]))
        self.lowlat_var = tk.BooleanVar(value=s.get("baja_latencia", True))
        self.smooth_var = tk.IntVar(value=20)
        self.ret_var = tk.BooleanVar(value=False)
        self.ret_mira = tk.BooleanVar(value=False)
        self.ret_style = tk.StringVar(value="Cruz")
        self.ret_color = tk.StringVar(value="#00ff66")
        self.ret_size = tk.IntVar(value=18)
        self.ret_thick = tk.IntVar(value=2)
        self.ret_gap = tk.IntVar(value=4)
        self.ret_x = tk.IntVar(value=0)
        self.ret_y = tk.IntVar(value=0)
        self.ret_outline = tk.BooleanVar(value=True)
        self.dpi_var = tk.StringVar(value=str(s.get("dpi", 800)))
        self.sensx_var = tk.DoubleVar(value=1.0)
        self.sensy_var = tk.DoubleVar(value=1.0)
        self.keep_var = tk.BooleanVar(value=True)
        self.prime_var = tk.BooleanVar(value=True)
        self.area_var = tk.DoubleVar(value=0.25)
        self.or_var = tk.StringVar(value=s.get("orientacion", "Automática"))
        self.audio_var = tk.BooleanVar(value=s.get("audio", base["audio"]))
        self.awake_var = tk.BooleanVar(value=s.get("despierto", True))
        self.off_var = tk.BooleanVar(value=s.get("apagar", False))
        self.hud_var = tk.BooleanVar(value=s.get("hud", base["hud"]))
        self.cursor_var = tk.BooleanVar(value=s.get("ocultar_cursor", True))
        self.fs_var = tk.BooleanVar(value=s.get("pantalla_completa", False))
        self.fill_var = tk.BooleanVar(value=False)   # ya no cambia la resolución del teléfono
        self.diag_var = tk.BooleanVar(value=s.get("diagnostico", False))
        self.turbo_var = tk.BooleanVar(value=False)
        self.turbo_rate = tk.IntVar(value=12)
        self.rec_var = tk.BooleanVar(value=False)
        self.rec_force = tk.IntVar(value=30)
        self.rec_inv = tk.BooleanVar(value=False)
        self.aid_var = tk.BooleanVar(value=False)
        self.aid_pct = tk.IntVar(value=60)
        self._screen = (self.root.winfo_screenwidth(), self.root.winfo_screenheight())

        head = ttk.Frame(self.root)
        head.pack(fill="x", padx=24, pady=(14, 0))
        ttk.Label(head, text="Scrcpy Games Pc", style="Title.TLabel").pack(side="left")
        self.status_var = tk.StringVar(value="● Desconectado")
        self.status_lbl = tk.Label(head, textvariable=self.status_var, bg=CARD2, fg=MUTED,
                                   font=("Segoe UI", 10, "bold"), padx=14, pady=5)
        self.status_lbl.pack(side="right")
        ttk.Label(self.root, text="Juega los juegos de tu Android en la PC con teclado y mouse.",
                  style="Sub.TLabel").pack(anchor="w", padx=26, pady=(0, 4))

        # --- zona de abajo (siempre visible): conectar, pruebas y mensajes ---
        bottom = ttk.Frame(self.root)
        bottom.pack(side="bottom", fill="x", padx=24, pady=(4, 14))
        self.btn_connect = tk.Button(bottom, text="CONECTAR", command=self.on_connect_click, bg=ACCENT,
                                     fg="#ffffff", activebackground=ACCENT_H, activeforeground="#ffffff",
                                     relief="flat", bd=0, font=("Segoe UI", 14, "bold"), cursor="hand2", pady=10)
        self.btn_connect.pack(fill="x", pady=(0, 6))
        rt = ttk.Frame(bottom)
        rt.pack(fill="x")
        self.fs_btn = ttk.Button(rt, text="Pantalla completa (F11)", command=self.toggle_fullscreen)
        self.fs_btn.pack(side="left", padx=(0, 14))
        ttk.Label(rt, text="Pruebas:", style="Sub.TLabel").pack(side="left")
        ttk.Button(rt, text="Toque en el centro", command=self.test_touch).pack(side="left", padx=6)
        ttk.Button(rt, text="Botón Inicio", command=self.test_home).pack(side="left")
        ttk.Label(bottom, text="Mensajes (si algo falla, copia el texto de aquí)", style="Sub.TLabel").pack(
            anchor="w", pady=(8, 2))
        self.logbox = tk.Text(bottom, height=6, state="disabled", bg="#0b0d12", fg="#b8c0d4",
                              font=("Consolas", 9), relief="flat", bd=0, padx=10, pady=6,
                              insertbackground="#b8c0d4")
        self.logbox.pack(fill="x")

        # --- pestañas ---
        nb = ttk.Notebook(self.root)
        nb.pack(fill="both", expand=True, padx=18, pady=(4, 0))
        sf1, sf2, sf3 = ScrollFrame(nb), ScrollFrame(nb), ScrollFrame(nb)
        nb.add(sf1, text="   Conexión   ")
        nb.add(sf2, text="   Controles   ")
        nb.add(sf3, text="   Retícula   ")

        def columns(sf):
            sf.inner.columnconfigure(0, weight=1, uniform="col")
            sf.inner.columnconfigure(1, weight=1, uniform="col")
            a = ttk.Frame(sf.inner)
            a.grid(row=0, column=0, sticky="new", padx=6, pady=4)
            b = ttk.Frame(sf.inner)
            b.grid(row=0, column=1, sticky="new", padx=6, pady=4)
            return a, b

        l1, r1 = columns(sf1)
        l2, r2 = columns(sf2)
        l3, r3 = columns(sf3)

        # ===== pestaña Conexión =====
        c1 = make_card(l1, "Teléfono")
        c1.pack(fill="x", pady=6)
        self.dev_var = tk.StringVar()
        self.dev_combo = ttk.Combobox(c1, textvariable=self.dev_var, state="readonly")
        self.dev_combo.pack(fill="x")
        r = ttk.Frame(c1, style="Card.TFrame")
        r.pack(fill="x", pady=(8, 0))
        ttk.Button(r, text="Actualizar", command=self.refresh_devices).pack(side="left", padx=(0, 6))
        ttk.Button(r, text="Pasar a WiFi", command=self.go_wifi).pack(side="left", padx=(0, 6))
        ttk.Button(r, text="Restaurar resolución", command=self.manual_reset_resolution).pack(side="left")
        ttk.Label(c1, text="Conecta el cable USB y activa 'Depuración USB' en el teléfono.",
                  style="Muted.TLabel", wraplength=400).pack(anchor="w", pady=(8, 0))

        c2 = make_card(l1, "Pantalla y rendimiento")
        c2.pack(fill="x", pady=6)
        pr = ttk.Frame(c2, style="Card.TFrame")
        pr.pack(fill="x", pady=(0, 8))
        ttk.Label(pr, text="Ajuste rápido:", style="Muted.TLabel").grid(
            row=0, column=0, columnspan=2, sticky="w", pady=(0, 4))
        for i, (txt, key) in enumerate((("PC lenta", "pc"), ("Menos lag", "lag"),
                                        ("Equilibrado", "eq"), ("Mejor calidad", "cal"))):
            ttk.Button(pr, text=txt, command=lambda k=key: self.apply_preset(k)).grid(
                row=1 + i // 2, column=i % 2, sticky="ew", padx=(0, 6), pady=2)
        pr.columnconfigure(0, weight=1)
        pr.columnconfigure(1, weight=1)
        g = ttk.Frame(c2, style="Card.TFrame")
        g.pack(fill="x")
        campos = (
            ("Resolución (px)", self.q_var, ["Original", "1920", "1600", "1280", "1024", "800", "720", "640"], 9, 0, 0),
            ("FPS", self.fps_var, ["24", "30", "60", "90", "120"], 5, 0, 1),
            ("Bitrate (Mbps)", self.bit_var, ["2", "3", "4", "6", "8", "12", "16", "24", "32", "40"], 6, 0, 2),
            ("Pantalla", self.or_var, ["Automática", "Horizontal", "Vertical"], 11, 0, 3),
            ("Códec", self.codec_var, ["H.264", "H.265"], 7, 2, 0),
            ("Decodificación", self.hw_var, ["Automática (GPU)", "Software"], 15, 2, 1),
            ("Suavizado", self.buf_var, ["Ninguno", "Bajo (30 ms)", "Medio (60 ms)", "Alto (100 ms)"], 12, 2, 3),
        )
        for txt, var, vals, w, row, col in campos:
            ttk.Label(g, text=txt, style="Muted.TLabel").grid(row=row, column=col, sticky="w", padx=(0, 8),
                                                              pady=(6 if row else 0, 0))
            cbx = ttk.Combobox(g, textvariable=var, width=w, state="readonly", values=vals)
            cbx.grid(row=row + 1, column=col, sticky="w", padx=(0, 8))
        g.columnconfigure(2, weight=0)
        ttk.Label(c2, text="Menos lag = respuesta más rápida. Suavizado = quita tirones (suma unos milisegundos). "
                           "Más bitrate = mejor imagen. H.265 se ve mejor pero puede tener más retraso.",
                  style="Muted.TLabel", wraplength=420).pack(anchor="w", pady=(8, 0))
        c2b = make_card(l1, "Opciones")
        c2b.pack(fill="x", pady=6)
        ttk.Checkbutton(c2b, text="Sonido del teléfono en la PC", style="Card.TCheckbutton",
                        variable=self.audio_var).pack(anchor="w", pady=(10, 0))
        ttk.Checkbutton(c2b, text="Mantener el teléfono despierto", style="Card.TCheckbutton",
                        variable=self.awake_var).pack(anchor="w")
        ttk.Checkbutton(c2b, text="Apagar la pantalla del teléfono (ahorra batería)", style="Card.TCheckbutton",
                        variable=self.off_var).pack(anchor="w")
        ttk.Checkbutton(c2b, text="Abrir en pantalla completa", style="Card.TCheckbutton",
                        variable=self.fs_var).pack(anchor="w")
        ttk.Checkbutton(c2b, text="Baja latencia del codificador (menos retraso en la imagen)",
                        style="Card.TCheckbutton", variable=self.lowlat_var).pack(anchor="w")

        c6 = make_card(r1, "Estado del teléfono (en vivo)")
        c6.pack(fill="x", pady=6)
        grid = ttk.Frame(c6, style="Card.TFrame")
        grid.pack(fill="x")
        self.stat_vals = {}
        for col, (key, cap) in enumerate((("fps", "FPS"), ("ping", "PING"), ("temp", "TEMPERATURA"), ("bat", "BATERÍA"))):
            grid.columnconfigure(col, weight=1, uniform="st")
            v = tk.Label(grid, text="--", bg=CARD, fg=MUTED, font=("Segoe UI", 17, "bold"))
            v.grid(row=0, column=col)
            tk.Label(grid, text=cap, bg=CARD, fg=MUTED, font=("Segoe UI", 8, "bold")).grid(row=1, column=col)
            self.stat_vals[key] = v
        self.fps_min_var = tk.StringVar(value="Estabilidad de la imagen: conecta para medirla")
        ttk.Label(c6, textvariable=self.fps_min_var, style="Muted.TLabel", wraplength=400).pack(
            anchor="w", pady=(8, 0))

        c4 = make_card(r1, "Programa de pantalla (scrcpy)")
        c4.pack(fill="x", pady=6)
        self.tools_var = tk.StringVar()
        ttk.Label(c4, textvariable=self.tools_var, style="Card.TLabel", wraplength=300).pack(side="left")
        self.btn_dl = ttk.Button(c4, text="Descargar", command=self.download_tools)
        self.btn_dl.pack(side="right")
        c12 = make_card(r1, "Apoyar el proyecto")
        c12.pack(fill="x", pady=6)
        ttk.Label(c12, text="Si el programa te sirve, puedes apoyarlo con una donación en PayPal. ¡Gracias!",
                  style="Muted.TLabel", wraplength=300).pack(anchor="w")
        ttk.Button(c12, text="Donar con PayPal", command=lambda: webbrowser.open(PAYPAL_URL)).pack(
            anchor="w", pady=(8, 0))

        # ===== pestaña Controles =====
        c3 = make_card(l2, "Teclado y mouse")
        c3.pack(fill="x", pady=6)
        self.prof_var = tk.StringVar()
        names = list_profiles()
        self.prof_combo = ttk.Combobox(c3, textvariable=self.prof_var, state="readonly", values=names)
        self.prof_combo.pack(fill="x")
        self.prof_var.set(s.get("perfil", names[0]) if s.get("perfil") in names else names[0])
        self.prof_combo.bind("<<ComboboxSelected>>", lambda e: self.apply_profile())
        rb = ttk.Frame(c3, style="Card.TFrame")
        rb.pack(fill="x", pady=(8, 0))
        ttk.Button(rb, text="Editar botones", style="Accent.TButton", command=self.open_editor).pack(side="left", padx=(0, 6))
        ttk.Button(rb, text="Perfil nuevo", command=self.new_profile).pack(side="left")
        ttk.Checkbutton(c3, text="Mostrar FPS, ping y temperatura sobre la pantalla", style="Card.TCheckbutton",
                        variable=self.hud_var).pack(anchor="w", pady=(10, 0))
        ttk.Checkbutton(c3, text="Ocultar el cursor en modo mira", style="Card.TCheckbutton",
                        variable=self.cursor_var).pack(anchor="w")
        ttk.Checkbutton(c3, text="Mostrar las teclas detectadas en los mensajes (diagnóstico)",
                        style="Card.TCheckbutton", variable=self.diag_var).pack(anchor="w")
        self.mode_var = tk.StringVar(value="")
        ttk.Label(c3, textvariable=self.mode_var, style="Mode.TLabel", wraplength=400).pack(anchor="w", pady=(10, 0))

        c8 = make_card(l2, "Teclas especiales (puedes poner la que quieras)")
        c8.pack(fill="x", pady=6)
        self.special_btns = {}
        sg = ttk.Frame(c8, style="Card.TFrame")
        sg.pack(fill="x")
        sg.columnconfigure(0, weight=1)
        for row, (pkey, label, _d) in enumerate(SPECIALS):
            ttk.Label(sg, text=label, style="Card.TLabel").grid(row=row, column=0, sticky="w", pady=3)
            b = ttk.Button(sg, text="", width=14, command=lambda k=pkey: self.rebind(k))
            b.grid(row=row, column=1, sticky="e", padx=(14, 0), pady=3)
            self.special_btns[pkey] = b
        ttk.Label(c8, text="Pulsa el botón y luego la tecla nueva (Esc cancela).", style="Muted.TLabel").pack(
            anchor="w", pady=(6, 0))

        c5 = make_card(r2, "Modo turbo (ráfaga automática)")
        c5.pack(fill="x", pady=6)
        ttk.Checkbutton(c5, text="Turbo en el botón de disparo", style="Card.TCheckbutton",
                        variable=self.turbo_var, command=self.apply_turbo).pack(anchor="w")
        rr = ttk.Frame(c5, style="Card.TFrame")
        rr.pack(fill="x", pady=(4, 0))
        ttk.Label(rr, text="Toques por segundo", style="Muted.TLabel").pack(side="left")
        self._scale(rr, 3, 100, self.turbo_rate, lambda v: self.apply_turbo()).pack(
            side="left", fill="x", expand=True, padx=8)
        self.turbo_hint = ttk.Label(c5, text="", style="Muted.TLabel", wraplength=400)
        self.turbo_hint.pack(anchor="w", pady=(6, 0))

        c7 = make_card(r2, "Control de retroceso y ayuda de puntería")
        c7.pack(fill="x", pady=6)
        ttk.Checkbutton(c7, text="Control de retroceso (baja la mira solo mientras disparas)",
                        style="Card.TCheckbutton", variable=self.rec_var, command=self.apply_assist).pack(anchor="w")
        r3 = ttk.Frame(c7, style="Card.TFrame")
        r3.pack(fill="x", pady=(4, 0))
        ttk.Label(r3, text="Fuerza", style="Muted.TLabel").pack(side="left")
        self._scale(r3, 0, 100, self.rec_force, lambda v: self.apply_assist()).pack(
            side="left", fill="x", expand=True, padx=8)
        ttk.Checkbutton(c7, text="Invertir dirección (si la mira sube en vez de bajar)",
                        style="Card.TCheckbutton", variable=self.rec_inv, command=self.apply_assist).pack(anchor="w")
        ttk.Checkbutton(c7, text="Ayuda de puntería (menos sensibilidad al disparar o apuntar)",
                        style="Card.TCheckbutton", variable=self.aid_var, command=self.apply_assist).pack(
            anchor="w", pady=(8, 0))
        r4 = ttk.Frame(c7, style="Card.TFrame")
        r4.pack(fill="x", pady=(4, 0))
        ttk.Label(r4, text="Sensibilidad (%)", style="Muted.TLabel").pack(side="left")
        self._scale(r4, 20, 100, self.aid_pct, lambda v: self.apply_assist()).pack(
            side="left", fill="x", expand=True, padx=8)
        self.assist_hint = ttk.Label(c7, text="", style="Muted.TLabel", wraplength=400)
        self.assist_hint.pack(anchor="w", pady=(6, 0))

        c11 = make_card(r2, "Sensibilidad del mouse (mira)")
        c11.pack(fill="x", pady=6)
        rd = ttk.Frame(c11, style="Card.TFrame")
        rd.pack(fill="x")
        ttk.Label(rd, text="DPI de tu mouse", style="Muted.TLabel").pack(side="left")
        cdpi = ttk.Combobox(rd, textvariable=self.dpi_var, width=8,
                            values=["400", "800", "1200", "1600", "2400", "3200", "4000", "6400", "8000",
                                    "12000", "16000"])
        cdpi.pack(side="left", padx=8)
        cdpi.bind("<<ComboboxSelected>>", lambda e: self.apply_mouse())
        cdpi.bind("<Return>", lambda e: self.apply_mouse())
        cdpi.bind("<FocusOut>", lambda e: self.apply_mouse())
        ttk.Label(c11, text="Sensibilidad horizontal", style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
        self._fscale(c11, 0.05, 5.0, self.sensx_var, lambda v: self.apply_mouse()).pack(fill="x")
        ttk.Label(c11, text="Sensibilidad vertical", style="Muted.TLabel").pack(anchor="w", pady=(4, 0))
        self._fscale(c11, 0.05, 5.0, self.sensy_var, lambda v: self.apply_mouse()).pack(fill="x")
        ttk.Label(c11, text="Suavizado de la mira (0 = sin suavizar)", style="Muted.TLabel").pack(
            anchor="w", pady=(8, 0))
        self._scale(c11, 0, 100, self.smooth_var, lambda v: self.apply_mouse()).pack(fill="x")
        ttk.Checkbutton(c11, text="Mantener el dedo de la cámara apoyado (más suave, sin tirones)",
                        style="Card.TCheckbutton", variable=self.keep_var, command=self.apply_mouse).pack(
            anchor="w", pady=(8, 0))
        ttk.Checkbutton(c11, text="Evitar saltos al empezar a mover la cámara", style="Card.TCheckbutton",
                        variable=self.prime_var, command=self.apply_mouse).pack(anchor="w")
        ttk.Label(c11, text="Área de la cámara (más grande = menos reinicios del dedo)",
                  style="Muted.TLabel").pack(anchor="w", pady=(6, 0))
        self._fscale(c11, 0.1, 0.45, self.area_var, lambda v: self.apply_mouse(), 0.01).pack(fill="x")
        ttk.Label(c11, text="Si la cámara va demasiado rápida, baja la sensibilidad. Pon aquí los DPI reales de tu "
                            "mouse (vienen en su caja o en su programa; muchos mouse gamer traen 1600 o más): "
                            "así la sensibilidad se siente igual aunque cambies de mouse. Si no los sabes, "
                            "déjalo en 800 y baja la sensibilidad.", style="Muted.TLabel", wraplength=400).pack(
            anchor="w", pady=(6, 0))

        # ===== pestaña Retícula =====
        c9 = make_card(l3, "Retícula en pantalla")
        c9.pack(fill="x", pady=6)
        ttk.Label(c9, text="Vista previa", style="Sub.TLabel").pack(anchor="w")
        self.ret_preview = tk.Canvas(c9, width=260, height=260, bg="#1a1e2b", highlightthickness=0)
        self.ret_preview.pack(anchor="w", pady=(4, 0))
        ttk.Label(c9, text="La retícula aparece en el centro de la pantalla del teléfono. Si en tu juego la mira "
                           "no está justo en el centro, muévela con las barras. Se activa o apaga con su tecla "
                           "especial (pestaña Controles).", style="Muted.TLabel", wraplength=300).pack(
            anchor="w", pady=(6, 6))
        ttk.Checkbutton(c9, text="Mostrar la retícula", style="Card.TCheckbutton", variable=self.ret_var,
                        command=self.apply_reticle).pack(anchor="w")
        ttk.Checkbutton(c9, text="Solo en modo mira", style="Card.TCheckbutton", variable=self.ret_mira,
                        command=self.apply_reticle).pack(anchor="w")
        rs = ttk.Frame(c9, style="Card.TFrame")
        rs.pack(fill="x", pady=(8, 0))
        ttk.Label(rs, text="Estilo", style="Muted.TLabel").pack(side="left")
        cbs = ttk.Combobox(rs, textvariable=self.ret_style, state="readonly", values=RETICLE_STYLES, width=18)
        cbs.pack(side="left", padx=8)
        cbs.bind("<<ComboboxSelected>>", lambda e: self.apply_reticle())
        ttk.Label(c9, text="Color", style="Muted.TLabel").pack(anchor="w", pady=(10, 2))
        rc = ttk.Frame(c9, style="Card.TFrame")
        rc.pack(fill="x")
        for _nombre, hexc in RETICLE_COLORS:
            tk.Button(rc, bg=hexc, activebackground=hexc, width=2, relief="flat", bd=0, cursor="hand2",
                      command=lambda h=hexc: self.set_ret_color(h)).pack(side="left", padx=2)
        ttk.Button(rc, text="Otro color…", command=self.pick_ret_color).pack(side="left", padx=(10, 0))
        self.ret_swatch = tk.Label(rc, text="      ", bg="#00ff66")
        self.ret_swatch.pack(side="left", padx=8)
        for texto, var, lo, hi in (("Tamaño", self.ret_size, 4, 120), ("Grosor", self.ret_thick, 1, 10),
                                   ("Hueco en el centro", self.ret_gap, 0, 40),
                                   ("Mover a la izquierda / derecha", self.ret_x, -300, 300),
                                   ("Mover arriba / abajo", self.ret_y, -300, 300)):
            ttk.Label(c9, text=texto, style="Muted.TLabel").pack(anchor="w", pady=(8, 0))
            self._scale(c9, lo, hi, var, lambda v: self.apply_reticle()).pack(fill="x")
        ttk.Checkbutton(c9, text="Contorno negro (se ve mejor)", style="Card.TCheckbutton",
                        variable=self.ret_outline, command=self.apply_reticle).pack(anchor="w", pady=(8, 0))

    def _fscale(self, parent, lo, hi, var, cmd, res=0.05):
        return tk.Scale(parent, from_=lo, to=hi, resolution=res, orient="horizontal", variable=var,
                        command=cmd, bg=CARD, fg=FG, troughcolor=CARD2, highlightthickness=0, bd=0,
                        activebackground=ACCENT, sliderrelief="flat")

    def _scale(self, parent, lo, hi, var, cmd):
        return tk.Scale(parent, from_=lo, to=hi, resolution=1, orient="horizontal", variable=var,
                        command=cmd, bg=CARD, fg=FG, troughcolor=CARD2, highlightthickness=0, bd=0,
                        activebackground=ACCENT, sliderrelief="flat")

    # ---- scrcpy ----
    def refresh_tools(self):
        if self.tools.locate():
            self.tools_var.set("Listo (scrcpy %s)" % self.tools.version)
            self.btn_dl.state(["disabled"])
        else:
            self.tools_var.set("Falta scrcpy. Pulsa 'Descargar automáticamente'.")
            self.btn_dl.state(["!disabled"])

    def download_tools(self):
        self.btn_dl.state(["disabled"])
        self.log("Descargando scrcpy desde GitHub...")

        def work():
            last = [0]

            def prog(done, total):
                if total and done * 100 // total >= last[0] + 10:
                    last[0] = done * 100 // total
                    self.log("  descargado %d%%" % last[0])

            try:
                self.tools.download(prog)
                self.log("Descarga lista.")
            except Exception as e:
                self.log("ERROR al descargar: %s" % e)
                self.log("Puedes bajar scrcpy a mano de github.com/Genymobile/scrcpy/releases "
                         "y descomprimirlo en la carpeta 'scrcpy' junto a este programa.")
            self.ui(self.refresh_tools)
            self.ui(self.refresh_devices)

        threading.Thread(target=work, daemon=True).start()

    # ---- teléfonos ----
    def refresh_devices(self):
        """Busca teléfonos en segundo plano (así la ventana no se queda 'pensando')."""
        if not self.tools.ready:
            self._apply_devices([])
            return

        def work():
            res = []
            try:
                for serial, state, model in self.tools.devices():
                    res.append(("%s  %s  [%s]" % (model or "Android", serial, state), serial, state))
            except Exception as e:
                self.log("No pude listar teléfonos: %s" % e)
            self.ui(lambda: self._apply_devices(res))

        threading.Thread(target=work, daemon=True).start()

    def _apply_devices(self, res):
        self.dev_map = {label: (serial, state) for label, serial, state in res}
        vals = [r[0] for r in res]
        self.dev_combo["values"] = vals
        if vals:
            self.dev_combo.current(0)
        else:
            self.dev_var.set("")
        self._restore_pending()

    def selected_serial(self):
        v = self.dev_map.get(self.dev_var.get())
        return v

    def go_wifi(self):
        v = self.selected_serial()
        if not v or not self.tools.ready:
            messagebox.showinfo("Scrcpy Games Pc", "Conecta el teléfono por USB primero.")
            return

        def work():
            serial = v[0]
            try:
                out = self.tools.run_adb("shell", "ip", "route", serial=serial).stdout or ""
                m = re.search(r"dev wlan\d.*?src (\d+\.\d+\.\d+\.\d+)", out)
                if not m:
                    self.log("No pude saber la IP del teléfono. ¿Está conectado al WiFi?")
                    return
                ip = m.group(1)
                self.tools.run_adb("tcpip", "5555", serial=serial)
                time.sleep(2.5)
                r = self.tools.run_adb("connect", "%s:5555" % ip)
                self.log("WiFi: " + (r.stdout or r.stderr or "").strip())
                self.log("Ya puedes quitar el cable y elegir el teléfono %s:5555 en la lista." % ip)
            except Exception as e:
                self.log("ERROR WiFi: %s" % e)
            self.ui(self.refresh_devices)

        threading.Thread(target=work, daemon=True).start()

    # ---- perfiles ----
    def current_profile(self):
        return load_profile(self.prof_var.get())

    def apply_profile(self):
        self.mapper.profile = self.current_profile()
        self.sync_turbo_ui()

    # ---- turbo, retroceso y ayuda ----
    def sync_turbo_ui(self):
        p = self.mapper.profile or self.current_profile()
        i = fire_index(p)
        self._syncing = True
        try:
            if i is None:
                self.turbo_var.set(False)
            else:
                b = p["botones"][i]
                rate = b.get("turbo", 0) or 0
                self.turbo_var.set(rate > 0)
                self.turbo_rate.set(int(rate or b.get("turbo_last", 12) or 12))
            r = p.get("retroceso") or {}
            a = p.get("ayuda") or {}
            self.rec_var.set(bool(r.get("activo")))
            self.rec_force.set(int(r.get("fuerza", 30)))
            self.rec_inv.set(bool(r.get("invertir")))
            self.aid_var.set(bool(a.get("activo")))
            self.aid_pct.set(int(a.get("porcentaje", 60)))
            self._sync_reticle(p)
            c = p.get("camara") or {}
            self.sensx_var.set(float(c.get("mira_x", 1.0)))
            self.sensy_var.set(float(c.get("mira_y", 1.0)))
            self.smooth_var.set(int(c.get("suavizado", 20)))
            self.keep_var.set(bool(c.get("mantener", True)))
            self.prime_var.set(bool(c.get("preparar", True)))
            self.area_var.set(min(0.45, max(0.1, float(c.get("limite_x", 0.25)))))
        finally:
            self._syncing = False
        self.mapper.mouse_dpi = self._dpi_value()
        self.refresh_special_labels()

    def apply_turbo(self):
        if self._syncing:
            return
        p = self.mapper.profile if self.mapper.profile else self.current_profile()
        i = fire_index(p)
        if i is None:
            self.log("No encontré el botón de disparo en este perfil. Ponle de nombre 'Disparar' en el editor.")
            self._syncing = True
            self.turbo_var.set(False)
            self._syncing = False
            return
        rate = int(self.turbo_rate.get())
        with self.mapper.lock:
            b = p["botones"][i]
            b["turbo_last"] = rate
            b["turbo"] = rate if self.turbo_var.get() else 0
            if not self.mapper.profile:
                self.mapper.profile = p
        save_profile(p)

    def apply_assist(self):
        if self._syncing:
            return
        p = self.mapper.profile if self.mapper.profile else self.current_profile()
        with self.mapper.lock:
            p["retroceso"] = {"activo": bool(self.rec_var.get()), "fuerza": int(self.rec_force.get()),
                              "invertir": bool(self.rec_inv.get())}
            p["ayuda"] = {"activo": bool(self.aid_var.get()), "porcentaje": int(self.aid_pct.get())}
            if not self.mapper.profile:
                self.mapper.profile = p
        save_profile(p)

    def _profile_changed(self, p, label, on):
        """Se llama cuando una función se activa o apaga con su tecla (turbo, retroceso, ayuda)."""
        try:
            save_profile(p)
        except Exception:
            pass
        self.log("%s %s" % (label, "ACTIVADO" if on else "apagado"))
        self.ui(self.sync_turbo_ui)

    # ---- sensibilidad del mouse ----
    def _dpi_value(self):
        try:
            v = int(float(str(self.dpi_var.get()).replace(",", ".").strip()))
        except Exception:
            v = 800
        return max(100, min(32000, v))

    def apply_mouse(self):
        if self._syncing:
            return
        dpi = self._dpi_value()
        self.mapper.mouse_dpi = dpi
        p = self.mapper.profile if self.mapper.profile else self.current_profile()
        with self.mapper.lock:
            c = p.setdefault("camara", {})
            c["mira_x"] = round(float(self.sensx_var.get()), 2)
            c["mira_y"] = round(float(self.sensy_var.get()), 2)
            c["suavizado"] = int(self.smooth_var.get())
            c["mantener"] = bool(self.keep_var.get())
            c["preparar"] = bool(self.prime_var.get())
            area = min(0.45, max(0.1, float(self.area_var.get())))
            c["limite_x"] = round(area, 2)
            c["limite_y"] = min(0.48, round(area * 1.4, 2))
            if not self.mapper.profile:
                self.mapper.profile = p
        save_profile(p)
        self.save_settings()

    # ---- ajustes rápidos de calidad ----
    PRESETS = {
        "lag": ("1280", "60", "8", "H.264", "Automática (GPU)", "Ninguno"),
        "eq": ("1920", "60", "16", "H.264", "Automática (GPU)", "Bajo (30 ms)"),
        "cal": ("Original", "60", "32", "H.264", "Automática (GPU)", "Bajo (30 ms)"),
        "pc": ("1024", "30", "6", "H.264", "Automática (GPU)", "Bajo (30 ms)"),
    }

    def apply_preset(self, key):
        q, fps, br, codec, hw, buf = self.PRESETS[key]
        self.q_var.set(q)
        self.fps_var.set(fps)
        self.bit_var.set(br)
        self.codec_var.set(codec)
        self.hw_var.set(hw)
        self.buf_var.set(buf)
        if key == "pc":
            self.hud_var.set(False)          # el cuadro sobre la pantalla también cuesta procesador
        self.log("Ajuste aplicado. Se usa la próxima vez que pulses CONECTAR (si ya estás conectado, detén y conecta de nuevo).")

    # ---- retícula ----
    def _reticle_cfg(self):
        return {"activo": bool(self.ret_var.get()), "solo_mira": bool(self.ret_mira.get()),
                "estilo": self.ret_style.get(), "color": self.ret_color.get(),
                "tamano": int(self.ret_size.get()), "grosor": int(self.ret_thick.get()),
                "hueco": int(self.ret_gap.get()), "x": int(self.ret_x.get()), "y": int(self.ret_y.get()),
                "contorno": bool(self.ret_outline.get())}

    def _sync_reticle(self, p):
        r = p.get("reticula") or {}
        self.ret_var.set(bool(r.get("activo")))
        self.ret_mira.set(bool(r.get("solo_mira")))
        self.ret_style.set(r.get("estilo", "Cruz"))
        self.ret_color.set(r.get("color", "#00ff66"))
        self.ret_size.set(int(r.get("tamano", 18)))
        self.ret_thick.set(int(r.get("grosor", 2)))
        self.ret_gap.set(int(r.get("hueco", 4)))
        self.ret_x.set(int(r.get("x", 0)))
        self.ret_y.set(int(r.get("y", 0)))
        self.ret_outline.set(bool(r.get("contorno", True)))
        self.refresh_reticle_preview()

    def apply_reticle(self):
        if self._syncing:
            return
        p = self.mapper.profile if self.mapper.profile else self.current_profile()
        cfg = self._reticle_cfg()
        with self.mapper.lock:
            p["reticula"] = cfg
            if not self.mapper.profile:
                self.mapper.profile = p
        save_profile(p)
        self.refresh_reticle_preview()

    def set_ret_color(self, c):
        self.ret_color.set(c)
        self.apply_reticle()

    def pick_ret_color(self):
        try:
            _rgb, hx = colorchooser.askcolor(color=self.ret_color.get(), parent=self.root,
                                             title="Color de la retícula")
        except Exception:
            return
        if hx:
            self.set_ret_color(hx)

    def refresh_reticle_preview(self):
        try:
            cfg = self._reticle_cfg()
            self.ret_swatch.config(bg=cfg["color"])
            cv = self.ret_preview
            cv.delete("all")
            half = reticle_half(cfg)
            if half > 120:                      # que quepa en la vista previa
                f = 120.0 / half
                for k in ("tamano", "hueco"):
                    cfg[k] = int(cfg[k] * f)
            draw_crosshair(cv, cfg, 130, 130)
        except Exception:
            pass

    # ---- teclas especiales ----
    def special_key(self, pkey):
        default = dict((k, d) for k, _l, d in SPECIALS)[pkey]
        p = self.mapper.profile or self.current_profile()
        return p.get(pkey, default)

    def refresh_special_labels(self):
        try:
            for pkey, _label, _d in SPECIALS:
                self.special_btns[pkey].config(text=pretty_key(self.special_key(pkey)))
            k = lambda n: pretty_key(self.special_key(n))
            self.fs_btn.config(text="Pantalla completa (%s)" % k("tecla_pantalla"))
            self.turbo_hint.config(text="Mantén pulsado el disparo y se repite solo, como una ráfaga. "
                                        "En pleno juego: tecla %s para activarlo o apagarlo. Funciona con el "
                                        "botón de disparo del modo mira (%s). Hasta 100 toques por segundo; "
                                        "algunos juegos no reconocen toques tan rápidos." % (
                                            k("tecla_turbo"), k("tecla_mira")))
            self.assist_hint.config(text="En pleno juego: %s activa o apaga el control de retroceso y %s la "
                                         "ayuda de puntería. Actúan en el modo mira (%s), con el botón de "
                                         "disparo." % (k("tecla_retroceso"), k("tecla_ayuda"), k("tecla_mira")))
            self.on_mode(self.mapper.mira)
        except Exception:
            pass

    def rebind(self, pkey):
        if self.hook is None or self.hook.__class__.__name__ == "H":
            self.log("Falta 'pynput'. Si usas el .exe, vuelve a crearlo con CREAR_INSTALADOR.bat. Si usas Python, abre con ABRIR.bat.")
            return
        self.special_btns[pkey].config(text="Pulsa una tecla…")

        def got(name):
            if name.startswith("mouse_"):
                self.ui(lambda: (self.log("Elige una tecla del teclado, no un botón del mouse."),
                                 self.refresh_special_labels()))
                return
            self.ui(lambda: self._set_special(pkey, name))

        self.hook.capture = got

    def _set_special(self, pkey, name):
        p = self.mapper.profile or self.current_profile()
        if name == "esc":
            self.refresh_special_labels()
            return
        otros = [p.get(k, d) for k, _l, d in SPECIALS if k != pkey]
        if name in otros:
            self.log("Esa tecla ya la usa otra función especial. Elige otra.")
            self.refresh_special_labels()
            return
        teclas = list((p.get("joystick") or {}).get("teclas", {}).values())
        if name in teclas or any(b.get("tecla") == name for b in p.get("botones", [])):
            self.log("Esa tecla ya es de un botón del juego (movimiento o botones). Elige otra.")
            self.refresh_special_labels()
            return
        with self.mapper.lock:
            p[pkey] = name
            if not self.mapper.profile:
                self.mapper.profile = p
        save_profile(p)
        label = dict((k, l) for k, l, _d in SPECIALS)[pkey]
        self.log("%s: ahora es la tecla %s." % (label, pretty_key(name)))
        self.refresh_special_labels()

    # ---- rellenar la pantalla (resolución del teléfono) ----
    def _apply_fill(self, serial):
        t = self.tools
        txt = t.run_adb("shell", "wm", "size", serial=serial).stdout or ""
        pm = re.search(r"Physical size:\s*(\d+)x(\d+)", txt)
        om = re.search(r"Override size:\s*(\d+)x(\d+)", txt)
        if not pm:
            self.log("No pude cambiar la resolución del teléfono (no leí su tamaño).")
            return
        pw, ph = int(pm.group(1)), int(pm.group(2))
        mw, mh = self._screen
        w, h = fill_size(pw, ph, mw, mh)
        pend = load_pending()
        if pend and pend.get("serial") == serial:
            prev = pend.get("prev")          # sobra de una sesión anterior: se conserva lo original
        else:
            prev = "%sx%s" % om.groups() if om else None
        save_pending({"serial": serial, "prev": prev})
        r = t.run_adb("shell", "wm", "size", "%dx%d" % (w, h), serial=serial)
        if r.returncode != 0:
            self.log("El teléfono no aceptó el cambio de resolución: %s" % ((r.stderr or r.stdout) or "").strip())
            return
        time.sleep(1.2)
        txt2 = t.run_adb("shell", "wm", "size", serial=serial).stdout or ""
        om2 = re.search(r"Override size:\s*(\d+)x(\d+)", txt2)
        if om2:
            self.log("Pantalla rellena: monitor %dx%d, el teléfono pasó de %dx%d a %sx%s "
                     "(se restaura al detener). Usa pantalla completa (F11) para que llene todo." %
                     (mw, mh, pw, ph, om2.group(1), om2.group(2)))
        else:
            self.log("AVISO: el teléfono no aceptó el cambio de resolución, por eso verás bordes negros. "
                     "Dime el modelo del teléfono para buscar otra forma.")

    def restore_resolution(self, quiet=False):
        pend = load_pending()
        if not pend or not self.tools.ready:
            return
        serial, prev = pend.get("serial"), pend.get("prev")
        try:
            r = self.tools.run_adb("shell", "wm", "size", prev or "reset", serial=serial, timeout=10)
            if r.returncode == 0:
                clear_pending()
                if not quiet:
                    self.log("Resolución del teléfono restaurada.")
            else:
                self.log("No pude restaurar la resolución ahora (¿teléfono desconectado?). "
                         "Se intentará la próxima vez que lo conectes.")
        except Exception as e:
            self.log("No pude restaurar la resolución: %s" % e)

    def _restore_pending(self):
        pend = load_pending()
        if not pend:
            return
        if any(v[0] == pend.get("serial") and v[1] == "device" for v in self.dev_map.values()):
            self.log("Quedó cambiada la resolución del teléfono de la vez anterior. Restaurándola...")
            self.restore_resolution()

    def manual_reset_resolution(self):
        v = self.selected_serial()
        if not v or not self.tools.ready:
            messagebox.showinfo("Scrcpy Games Pc", "Conecta el teléfono por USB primero.")
            return

        def work():
            try:
                r = self.tools.run_adb("shell", "wm", "size", "reset", serial=v[0], timeout=10)
                if r.returncode == 0:
                    pend = load_pending()
                    if pend and pend.get("serial") == v[0]:
                        clear_pending()
                    self.log("Resolución original del teléfono restaurada.")
                else:
                    self.log("No pude restaurar la resolución: %s" % ((r.stderr or r.stdout) or "").strip())
            except Exception as e:
                self.log("No pude restaurar la resolución: %s" % e)

        threading.Thread(target=work, daemon=True).start()

    def new_profile(self):
        name = simpledialog.askstring("Perfil nuevo", "Nombre del juego o perfil:", parent=self.root)
        if not name:
            return
        p = copy.deepcopy(DEFAULT_PROFILE)
        p["nombre"] = safe_name(name)
        save_profile(p)
        names = list_profiles()
        self.prof_combo["values"] = names
        self.prof_var.set(p["nombre"])
        self.apply_profile()
        self.open_editor()

    def open_editor(self):
        v = self.selected_serial()
        serial = v[0] if v and v[1] == "device" else None
        Editor(self, self.current_profile(), serial, self._save_edited)

    def _save_edited(self, p):
        save_profile(p)
        self.apply_profile()
        self.log("Perfil '%s' guardado." % p["nombre"])

    # ---- conectar / detener ----
    def save_settings(self):
        store_settings({
            "calidad": self.q_var.get(), "fps": self.fps_var.get(),
            "orientacion": self.or_var.get(), "audio": self.audio_var.get(),
            "despierto": self.awake_var.get(), "apagar": self.off_var.get(),
            "hud": self.hud_var.get(), "ocultar_cursor": self.cursor_var.get(),
            "pantalla_completa": self.fs_var.get(), "diagnostico": self.diag_var.get(),
            "rellenar": self.fill_var.get(), "bitrate": self.bit_var.get(), "codec": self.codec_var.get(),
            "hwdec": self.hw_var.get(), "buffer": self.buf_var.get(), "ver": 7,
            "baja_latencia": self.lowlat_var.get(),
            "dpi": self._dpi_value(),
            "perfil": self.prof_var.get(),
        })

    def on_connect_click(self):
        if self.busy:
            return
        if self.running:
            self.stop()
            return
        if not self.tools.ready:
            messagebox.showinfo("Scrcpy Games Pc", "Primero descarga scrcpy (recuadro 1).")
            return
        if not self.hook or self.hook.__class__.__name__ == "H":
            messagebox.showinfo("Scrcpy Games Pc", "Falta 'pynput'. Si usas el .exe, vuelve a crearlo con CREAR_INSTALADOR.bat. Si usas Python, abre con ABRIR.bat.")
            return
        v = self.selected_serial()
        if not v:
            messagebox.showinfo("Scrcpy Games Pc", "No veo ningún teléfono. Conéctalo por USB y pulsa 'Actualizar'.")
            return
        if v[1] != "device":
            messagebox.showinfo("Scrcpy Games Pc",
                                "El teléfono dice '%s'. Mira su pantalla y acepta el aviso de "
                                "'Permitir depuración USB'." % v[1])
            return
        self.save_settings()
        self._screen = (self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        self.busy = True
        self.set_btn("Conectando...")
        threading.Thread(target=self._connect_worker, args=(v[0],), daemon=True).start()

    def _connect_worker(self, serial):
        t = self.tools
        link = None
        try:
            if self.cleanup_thread and self.cleanup_thread.is_alive():
                self.cleanup_thread.join(15)        # espera a que termine de cerrar la conexión anterior
            r = t.run_adb("shell", "wm", "size", serial=serial)
            sizes = re.findall(r"(\d+)x(\d+)", r.stdout or "")
            if not sizes:
                raise RuntimeError("No pude leer el tamaño de la pantalla del teléfono.")
            pw, ph = int(sizes[-1][0]), int(sizes[-1][1])
            self.log("Pantalla del teléfono: %dx%d" % (pw, ph))

            self.log("Abriendo canal de control...")
            link = ControlLink(t, serial, self.log)
            link.start()

            cmd = [t.scrcpy, "-s", serial, "--no-control", "--window-title", WINDOW_TITLE,
                   "--shortcut-mod=rctrl", "--max-fps=%s" % self.fps_var.get(),
                   "--video-bit-rate=%sM" % self.bit_var.get()]
            if self.q_var.get() != "Original":
                cmd.append("--max-size=%s" % self.q_var.get())
            if self.codec_var.get() == "H.265" and t.supports("--video-codec"):
                cmd.append("--video-codec=h265")
            if self.hw_var.get() == "Software" and t.supports("--hwdec"):
                cmd.append("--hwdec=disabled")
            ms = {"Bajo (30 ms)": 30, "Medio (60 ms)": 60, "Alto (100 ms)": 100}.get(self.buf_var.get(), 0)
            if ms and t.supports("--video-buffer"):
                cmd.append("--video-buffer=%d" % ms)
            if not self.audio_var.get():
                cmd.append("--no-audio")
            if self.fs_var.get():
                cmd.append("--fullscreen")
            if t.has_print_fps:
                cmd.append("--print-fps")
            def lanzar(c):
                cl = subprocess.Popen(c, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                      text=True, encoding="utf-8", errors="replace",
                                      creationflags=NOWIN | (0x00008000 if IS_WIN else 0))   # prioridad por encima de lo normal
                self.client = cl
                tail = []

                def pump():
                    try:
                        for line in cl.stdout:
                            line = line.strip()
                            if line:
                                m = (re.search(r"(\d+(?:\.\d+)?)\s*fps", line, re.I) or
                                     re.search(r"fps\D{0,3}(\d+(?:\.\d+)?)", line, re.I))
                                if m and "ERROR" not in line:
                                    self.fps_now = int(float(m.group(1)))
                                    self.fps_time = time.time()
                                    self.fps_hist.append(self.fps_now)
                                    del self.fps_hist[:-30]
                                    continue
                                tail.append(line)
                                if "ERROR" in line or "WARN" in line:
                                    self.log("[scrcpy] " + line)
                    except Exception:
                        pass

                threading.Thread(target=pump, daemon=True).start()
                for _ in range(30):
                    time.sleep(0.1)
                    if cl.poll() is not None:
                        return False, tail
                return True, tail

            self.fps_now = None
            quiere_baja = self.lowlat_var.get() and t.supports("--video-codec-options")
            ok, tail = False, []
            for usar in ([True, False] if quiere_baja else [False]):
                c = list(cmd)
                if usar:
                    c.append("--video-codec-options=low-latency=1,priority=0")
                self.log("Abriendo la pantalla..." + (" (baja latencia)" if usar else ""))
                ok, tail = lanzar(c)
                if ok:
                    break
                if usar:
                    self.log("El teléfono no aceptó la baja latencia. Reintentando sin ella...")
            if not ok:
                raise RuntimeError("scrcpy se cerró: " + " | ".join(tail[-4:]))

            self.link = link
            self.serial = serial
            self.old_stayon = None
            if self.awake_var.get():
                try:
                    cur = (t.run_adb("shell", "settings", "get", "global",
                                     "stay_on_while_plugged_in", serial=serial).stdout or "").strip()
                    self.old_stayon = cur if cur.isdigit() else "0"
                    t.run_adb("shell", "settings", "put", "global",
                              "stay_on_while_plugged_in", "7", serial=serial)
                except Exception:
                    self.old_stayon = None
            self.mapper.phys = (pw, ph)
            self.mapper.orient = {"Horizontal": "h", "Vertical": "v"}.get(self.or_var.get(), "auto")
            self.mapper.profile = self.current_profile()
            self.mapper.link = link
            self.mapper.hide_cursor = self.cursor_var.get()
            if self.off_var.get():
                link.set_screen(False)
            self.running = True
            self.geom.pid = self.client.pid
            try:
                self.stats = PhoneStats(t, serial, self.log, interval=self.stats_interval)
                self.stats.start()
            except Exception as e:
                self.stats = None
                self.log("No pude medir ping y temperatura: %s" % e)
            self.ui(self.sync_turbo_ui)
            self.on_mode(False)
            self.log("Ventana del teléfono encontrada: %s | Canal de control: %s" % (
                "sí" if self.geom.client() else "NO", "activo" if link.alive else "CERRADO"))
            self.log("¡Listo! Haz clic en la ventana del teléfono y juega. F1 = modo mira.")
            self.ui(lambda: self.set_btn("DETENER"))
            threading.Thread(target=self._wait_client, daemon=True).start()
        except Exception as e:
            self.log("ERROR: %s" % e)
            self.restore_resolution(quiet=True)
            if link:
                link.close()
            if self.client and self.client.poll() is None:
                self.client.terminate()
            self.ui(lambda: self.set_btn("CONECTAR"))
        finally:
            self.busy = False

    def toggle_fullscreen(self):
        """Cambia la ventana del teléfono a pantalla completa (y de vuelta)."""
        if not self.running:
            self.log("Primero pulsa CONECTAR.")
            return
        self.geom.focus()
        if self.hook is not None and hasattr(self.hook, "suppress"):
            self.hook.suppress(0.8)

        def inject():
            try:
                from pynput.keyboard import Controller, Key
                time.sleep(0.25)
                kb = Controller()
                kb.press(Key.ctrl_r)
                time.sleep(0.04)
                kb.press("f")
                time.sleep(0.04)
                kb.release("f")
                kb.release(Key.ctrl_r)
            except Exception as e:
                self.log("No pude cambiar a pantalla completa: %s" % e)

        threading.Thread(target=inject, daemon=True).start()

    def test_touch(self):
        if not self.running or not self.link:
            self.log("Primero pulsa CONECTAR.")
            return

        def work():
            d = self.mapper.dims()
            if not d:
                self.log("PRUEBA: no encuentro la ventana '%s'. ¿Se abrió la ventana del teléfono?" % WINDOW_TITLE)
                return
            ok = self.mapper.down("prueba", 0.5, 0.5)
            time.sleep(0.12)
            self.mapper.up("prueba")
            self.log("PRUEBA: toque enviado al centro (%dx%d). Canal de control: %s. "
                     "¿Se tocó algo en el teléfono?" % (d["dw"], d["dh"],
                                                         "activo" if self.link.alive else "CERRADO"))
            if not ok:
                self.log("PRUEBA: no se pudo enviar el toque.")

        threading.Thread(target=work, daemon=True).start()

    def test_home(self):
        if not self.running or not self.link:
            self.log("Primero pulsa CONECTAR.")
            return
        self.link.keycode(KEYCODES["INICIO"])
        self.log("PRUEBA: botón Inicio enviado. Canal de control: %s. ¿El teléfono volvió al inicio?" %
                 ("activo" if self.link.alive else "CERRADO"))

    def _wait_client(self):
        try:
            self.client.wait()
        except Exception:
            pass
        if self.running:
            self.log("La ventana del teléfono se cerró.")
            self.ui(self.stop)

    def stop(self, wait=False):
        self.running = False
        self.mapper.release_all()
        self.mapper.link = None
        self.mapper.set_mira(False)
        self.geom.clip(None)
        self.geom.hide_cursor(False)
        self.hud.hide()
        self.crosshair.hide()
        stats, link, client = self.stats, self.link, self.client
        old, serial = getattr(self, "old_stayon", None), self.serial
        self.stats = None
        self.link = None
        self.old_stayon = None
        self.fps_now = None
        self.fps_hist = []
        self.geom.pid = None
        self.set_btn("CONECTAR")
        self.log("Detenido.")

        def limpiar():
            try:
                if stats:
                    stats.stop()
                if link:
                    link.close()
                if old is not None and self.tools.ready:
                    try:
                        self.tools.run_adb("shell", "settings", "put", "global", "stay_on_while_plugged_in",
                                           old, serial=serial, timeout=8)
                    except Exception:
                        pass
                if client and client.poll() is None:
                    try:
                        client.terminate()
                    except Exception:
                        pass
                self.restore_resolution(quiet=True)
            except Exception:
                pass

        if wait:
            limpiar()
        else:
            self.cleanup_thread = threading.Thread(target=limpiar, daemon=True)
            self.cleanup_thread.start()

    def on_close(self):
        try:
            self.stop(wait=True)
            if self.tools.adb:
                subprocess.run([self.tools.adb, "kill-server"], capture_output=True, timeout=8,
                               creationflags=NOWIN)
            self.hud.destroy()
            self.crosshair.destroy()
            restore_cursors()
            self.color.apagar()
            if self.hook and hasattr(self.hook, "stop"):
                self.hook.stop()
        except Exception:
            pass
        self.root.destroy()

    def run(self):
        self.root.mainloop()


def main():
    try:
        sys.setswitchinterval(0.0005)   # los hilos se turnan más rápido: menos tirones en la cámara
    except Exception:
        pass
    boost_priority()
    if tk is None:
        print("Este programa necesita tkinter (viene con Python para Windows).")
        sys.exit(1)
    App().run()


if __name__ == "__main__":
    main()
