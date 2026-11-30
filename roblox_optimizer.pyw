# -*- coding: utf-8 -*-
"""
Optimizador automático de Roblox para Windows 11

Única función:
  1) Detectar cuando Roblox (el proceso del juego) está abierto.
  2) Cambiar la resolución a la más baja razonable para ESTA pantalla
     (misma proporción que la nativa, sin barras negras ni deformación).
  3) Poner la prioridad del proceso del juego en Alta (High).
  4) Reducir efectos visuales de Windows (transparencia y animaciones).
  5) Al cerrarse Roblox, restaurar la resolución y los efectos visuales
     exactamente como estaban antes (copia de seguridad en disco).
  6) Botón «Iniciar Roblox»: abre el cliente oficial ya instalado; las
     optimizaciones se aplican solas cuando el juego aparece.

No toca archivos de Roblox, no inyecta código, no usa prioridad Tiempo real.
Solo usa funciones estándar de Windows (las mismas que usa el Administrador
de tareas y la configuración de pantalla y de accesibilidad).
"""

import atexit
import ctypes
import json
import logging
import logging.handlers
import math
import os
import queue
import subprocess
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes

if sys.platform != "win32":
    sys.exit("Este programa solo funciona en Windows.")

import winreg

# --------------------------------------------------------------------------
# Ejecución sin consola, registro en archivo y errores fatales
# --------------------------------------------------------------------------
# Para que NO aparezca la ventana negra, el programa debe ejecutarse con
# pythonw.exe: basta con que el archivo se llame «roblox_optimizer.pyw» (o
# generar el .exe con --noconsole). Si por error se abre con python.exe, el
# programa se relanza solo con pythonw.exe (ver relaunch_without_console).
#
# Sin consola no existe stdout/stderr, así que todo lo que antes se vería allí
# va a un archivo de registro: %LOCALAPPDATA%\OptimizadorRoblox\optimizador.log
for _stream in ("stdout", "stderr"):
    if getattr(sys, _stream) is None:
        setattr(sys, _stream, open(os.devnull, "w", encoding="utf-8"))

LOG_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "OptimizadorRoblox")
LOG_FILE = os.path.join(LOG_DIR, "optimizador.log")
log = logging.getLogger("optimizador")


def _setup_logging():
    log.setLevel(logging.INFO)
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        handler = logging.handlers.RotatingFileHandler(
            LOG_FILE, maxBytes=200_000, backupCount=1, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)
    except Exception:  # noqa: BLE001  (sin registro, el programa funciona igual)
        log.addHandler(logging.NullHandler())

    def _thread_hook(args):
        log.error("Error no controlado en un hilo",
                  exc_info=(args.exc_type, args.exc_value, args.exc_traceback))

    threading.excepthook = _thread_hook
    sys.excepthook = lambda t, v, tb: log.error(
        "Error no controlado", exc_info=(t, v, tb))


_setup_logging()


def _fatal(message):
    """Error que impide arrancar: sin consola, se muestra en un cuadro y se registra."""
    log.error("FATAL: %s", message)
    try:
        ctypes.windll.user32.MessageBoxW(
            0, f"{message}\n\nRegistro: {LOG_FILE}", "Optimizador de Roblox", 0x10)
    except Exception:  # noqa: BLE001
        pass
    sys.exit(1)


def relaunch_without_console():
    """Si se abrió con python.exe (con consola), se relanza con pythonw.exe y
    esta copia termina. No hace nada con pythonw.exe, con el .exe de PyInstaller
    ni si se define la variable de entorno OPT_ROBLOX_GUI=1 (útil para depurar)."""
    if getattr(sys, "frozen", False) or os.environ.get("OPT_ROBLOX_GUI") == "1":
        return
    exe = sys.executable or ""
    if os.path.basename(exe).lower() != "python.exe":
        return
    try:
        if not ctypes.windll.kernel32.GetConsoleWindow():
            return
        pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if not os.path.isfile(pyw):
            return
        env = dict(os.environ, OPT_ROBLOX_GUI="1")
        subprocess.Popen([pyw, os.path.abspath(sys.argv[0])] + sys.argv[1:],
                         env=env, close_fds=True,
                         creationflags=0x00000008 | 0x00000200)  # DETACHED_PROCESS | NEW_PROCESS_GROUP
    except Exception as exc:  # noqa: BLE001
        log.error("No se pudo relanzar sin consola: %s", exc)
        return                    # se sigue con consola antes que no abrir nada
    sys.exit(0)


try:
    import psutil
except ImportError:
    _fatal("Falta el módulo «psutil». Instálalo con este comando y vuelve a abrir "
           "el programa:\n\npy -m pip install psutil")

# --------------------------------------------------------------------------
# Configuración
# --------------------------------------------------------------------------
# Resolución dinámica: se calcula para cada equipo (ver choose_target_mode).
MIN_SCALE = 0.66          # cada lado debe ser al menos el 66 % del nativo (calidad)
MIN_LONG_SIDE = 1024      # nunca bajar de este lado largo (px)...
MIN_SHORT_SIDE = 576      # ...ni de este lado corto (px): el juego sigue legible
ASPECT_TOLERANCE = 0.01   # 1 % de diferencia máxima en la proporción
KNOWN_ASPECTS = [("16:9", 16 / 9), ("16:10", 16 / 10), ("4:3", 4 / 3),
                 ("5:4", 5 / 4), ("3:2", 3 / 2), ("21:9", 21 / 9), ("32:9", 32 / 9)]

# Procesos que ejecutan realmente el juego (NO el launcher).
GAME_EXE = "robloxplayerbeta.exe"        # versión de escritorio (la normal)
UWP_EXE = "windows10universal.exe"       # versión de Microsoft Store (se valida la ruta)

POLL_SECONDS = 2.0                       # intervalo de comprobación
PRIORITY_RETRIES = 3                     # intentos para fijar la prioridad

ST_WAITING = "Esperando a que inicies Roblox..."
ST_DETECTED = "Roblox detectado."
ST_RESOLUTION = "Aplicando resolución optimizada..."
ST_PRIORITY = "Estableciendo prioridad Alta..."
ST_VISUAL = "Desactivando efectos visuales..."
ST_DONE = "Roblox optimizado correctamente."
ST_PARTIAL = "Roblox optimizado con problemas."
ST_RESTORING = "Roblox cerrado. Restaurando ajustes originales..."

# --------------------------------------------------------------------------
# API de pantalla de Windows (ctypes)
# --------------------------------------------------------------------------
ENUM_CURRENT_SETTINGS = 0xFFFFFFFF
CDS_TEST = 0x00000002

DM_BITSPERPEL = 0x00040000
DM_PELSWIDTH = 0x00080000
DM_PELSHEIGHT = 0x00100000
DM_DISPLAYFREQUENCY = 0x00400000
DM_DISPLAYFIXEDOUTPUT = 0x20000000     # campo "cómo se muestra una resolución menor"
DMDFO_STRETCH = 1                       # estirar a toda la pantalla (sin barras negras)
DM_INTERLACED = 0x00000002              # modos entrelazados: se descartan

DISP_ERRORS = {
    1: "se requiere reiniciar el equipo",
    -1: "falló el cambio de modo",
    -2: "el monitor/controlador no admite ese modo",
    -3: "no se pudo escribir la configuración",
    -4: "indicadores no válidos",
    -5: "parámetro no válido",
    -6: "error con varias pantallas en modo dual",
}


class DEVMODEW(ctypes.Structure):
    _fields_ = [
        ("dmDeviceName", wintypes.WCHAR * 32),
        ("dmSpecVersion", wintypes.WORD),
        ("dmDriverVersion", wintypes.WORD),
        ("dmSize", wintypes.WORD),
        ("dmDriverExtra", wintypes.WORD),
        ("dmFields", wintypes.DWORD),
        # Parte de la unión usada por pantallas (posición/orientación):
        ("dmPositionX", ctypes.c_long),
        ("dmPositionY", ctypes.c_long),
        ("dmDisplayOrientation", wintypes.DWORD),
        ("dmDisplayFixedOutput", wintypes.DWORD),
        ("dmColor", ctypes.c_short),
        ("dmDuplex", ctypes.c_short),
        ("dmYResolution", ctypes.c_short),
        ("dmTTOption", ctypes.c_short),
        ("dmCollate", ctypes.c_short),
        ("dmFormName", wintypes.WCHAR * 32),
        ("dmLogPixels", wintypes.WORD),
        ("dmBitsPerPel", wintypes.DWORD),
        ("dmPelsWidth", wintypes.DWORD),
        ("dmPelsHeight", wintypes.DWORD),
        ("dmDisplayFlags", wintypes.DWORD),
        ("dmDisplayFrequency", wintypes.DWORD),
        ("dmICMMethod", wintypes.DWORD),
        ("dmICMIntent", wintypes.DWORD),
        ("dmMediaType", wintypes.DWORD),
        ("dmDitherType", wintypes.DWORD),
        ("dmReserved1", wintypes.DWORD),
        ("dmReserved2", wintypes.DWORD),
        ("dmPanningWidth", wintypes.DWORD),
        ("dmPanningHeight", wintypes.DWORD),
    ]


user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.EnumDisplaySettingsW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(DEVMODEW)]
user32.EnumDisplaySettingsW.restype = wintypes.BOOL
user32.ChangeDisplaySettingsExW.argtypes = [
    wintypes.LPCWSTR, ctypes.POINTER(DEVMODEW), wintypes.HWND,
    wintypes.DWORD, wintypes.LPVOID]
user32.ChangeDisplaySettingsExW.restype = ctypes.c_long


def _new_devmode():
    dm = DEVMODEW()
    dm.dmSize = ctypes.sizeof(DEVMODEW)
    return dm


def _limit_fields(dm):
    """Solo ancho, alto, profundidad de color y frecuencia (sin tocar posición)."""
    dm.dmFields = DM_BITSPERPEL | DM_PELSWIDTH | DM_PELSHEIGHT | DM_DISPLAYFREQUENCY
    return dm


def get_current_mode():
    dm = _new_devmode()
    if not user32.EnumDisplaySettingsW(None, ENUM_CURRENT_SETTINGS, ctypes.byref(dm)):
        raise OSError("No se pudo leer la resolución actual de Windows.")
    return dm


def list_modes():
    """Todos los modos de pantalla que Windows y la tarjeta gráfica ofrecen
    (sin entrelazados)."""
    modes = []
    for i in range(20000):
        dm = _new_devmode()
        if not user32.EnumDisplaySettingsW(None, i, ctypes.byref(dm)):
            break
        if dm.dmDisplayFlags & DM_INTERLACED:
            continue
        modes.append(dm)
    return modes


def _same_aspect(w1, h1, w2, h2):
    """True si las dos resoluciones tienen la misma proporción (±ASPECT_TOLERANCE)."""
    return abs(w1 * h2 - w2 * h1) <= ASPECT_TOLERANCE * w2 * h1


def aspect_label(w, h):
    ratio = w / h
    for name, value in KNOWN_ASPECTS:
        if abs(ratio - value) / value <= ASPECT_TOLERANCE:
            return name
    g = math.gcd(w, h)
    return f"{w // g}:{h // g}"


def detect_native(cur, modes):
    """Resolución nativa: la mayor que Windows ofrece con la proporción de la
    pantalla actual. Así, si la pantalla ya estaba en una resolución baja (por
    ejemplo, tras un cierre inesperado), se sigue calculando sobre la nativa."""
    best_w, best_h = cur.dmPelsWidth, cur.dmPelsHeight
    for m in modes:
        w, h = m.dmPelsWidth, m.dmPelsHeight
        if _same_aspect(w, h, cur.dmPelsWidth, cur.dmPelsHeight) and w * h > best_w * best_h:
            best_w, best_h = w, h
    return best_w, best_h


def choose_target_mode(cur, modes, nat_w, nat_h):
    """Elige la resolución más baja RAZONABLE. Devuelve (modo, estado):
         "ok"      -> hay que cambiar a ese modo
         "already" -> la resolución actual ya es igual o inferior a la óptima
         "none"    -> no hay ninguna resolución adecuada (no se cambia nada)
    Condiciones de cada candidata:
      - misma proporción que la nativa (sin barras negras ni deformación),
      - menor que la nativa, pero al menos MIN_SCALE de cada lado (sin pixelado
        excesivo) y nunca por debajo de MIN_LONG_SIDE × MIN_SHORT_SIDE,
      - misma profundidad de color que la actual.
    Entre las candidatas se toma la de menor área; si es posible, una que
    conserve los Hz actuales."""
    by_res = {}
    for m in modes:
        w, h = m.dmPelsWidth, m.dmPelsHeight
        if not _same_aspect(w, h, nat_w, nat_h) or w * h >= nat_w * nat_h:
            continue
        if w / nat_w < MIN_SCALE or h / nat_h < MIN_SCALE:
            continue
        if max(w, h) < MIN_LONG_SIDE or min(w, h) < MIN_SHORT_SIDE:
            continue
        if m.dmBitsPerPel != cur.dmBitsPerPel:
            continue
        by_res.setdefault((w, h), []).append(m)
    if not by_res:
        return None, "none"
    ordered = sorted(by_res, key=lambda r: r[0] * r[1])
    chosen = next((r for r in ordered if any(
        m.dmDisplayFrequency == cur.dmDisplayFrequency for m in by_res[r])), ordered[0])
    best = max(by_res[chosen], key=lambda m: (
        m.dmDisplayFrequency == cur.dmDisplayFrequency, m.dmDisplayFrequency))
    if chosen[0] * chosen[1] >= cur.dmPelsWidth * cur.dmPelsHeight:
        return best, "already"
    return best, "ok"


def _prepare_target(mode, stretch):
    """Copia del modo con solo los campos necesarios. Con stretch=True se pide a
    Windows/controlador que estire la imagen a toda la pantalla (sin barras)."""
    dm = _limit_fields(DEVMODEW.from_buffer_copy(mode))
    if stretch:
        dm.dmFields |= DM_DISPLAYFIXEDOUTPUT
        dm.dmDisplayFixedOutput = DMDFO_STRETCH
    return dm


def _change(dm, test):
    flags = CDS_TEST if test else 0   # 0 = cambio dinámico, no se guarda en el registro
    return int(user32.ChangeDisplaySettingsExW(None, ctypes.byref(dm), None, flags, None))


def _err(code):
    return DISP_ERRORS.get(code, f"código {code}")


class ResolutionManager:
    """Cambia y restaura la resolución de la pantalla principal."""

    def __init__(self):
        self.original = None
        self.changed = False

    def apply(self):
        cur = get_current_mode()
        modes = list_modes()
        nat_w, nat_h = detect_native(cur, modes)
        info = f"pantalla {nat_w} × {nat_h}, proporción {aspect_label(nat_w, nat_h)}"

        target, status = choose_target_mode(cur, modes, nat_w, nat_h)
        if status == "none":
            return False, (
                f"No se cambió la resolución: Windows no ofrece una resolución "
                f"inferior adecuada con la misma proporción ({info}). Cambiarla "
                "provocaría barras negras, deformación o un pixelado excesivo."
            )
        tw, th = target.dmPelsWidth, target.dmPelsHeight
        if status == "already":
            return True, (f"La resolución actual ({cur.dmPelsWidth} × "
                          f"{cur.dmPelsHeight}) ya es igual o inferior a la "
                          f"óptima ({tw} × {th}). No se cambió. ({info})")

        # Se pide «estirar» para ocupar toda la pantalla; si el controlador no lo
        # acepta, se prueba sin ese campo (misma proporción: sin deformación).
        stretch = True
        trial = _prepare_target(target, True)
        code = _change(trial, test=True)
        if code != 0:
            stretch = False
            trial = _prepare_target(target, False)
            code = _change(trial, test=True)
        if code != 0:
            return False, (f"Windows rechazó {tw} × {th}: {_err(code)}. "
                           "No se cambió la resolución.")

        saved = _limit_fields(DEVMODEW.from_buffer_copy(cur))
        if stretch:
            saved.dmFields |= DM_DISPLAYFIXEDOUTPUT   # también se restaura el escalado
        code = _change(trial, test=False)
        if code != 0:
            return False, f"No se pudo aplicar {tw} × {th}: {_err(code)}."

        self.original = saved
        self.changed = True

        after = get_current_mode()
        if after.dmPelsWidth != tw or after.dmPelsHeight != th:
            return False, (f"Se pidió {tw} × {th}, pero Windows "
                           f"quedó en {after.dmPelsWidth} × {after.dmPelsHeight}.")
        msg = (f"Resolución {tw} × {th} a {after.dmDisplayFrequency} Hz aplicada "
               f"({info}).")
        if not stretch:
            msg += (" El controlador no permitió forzar «estirar»; si ves barras "
                    "negras, activa el escalado de GPU en el panel de tu tarjeta.")
        return True, msg

    def restore(self):
        if not self.changed or self.original is None:
            return True, ""
        code = _change(self.original, test=False)
        if code != 0:
            return False, f"No se pudo restaurar la resolución: {_err(code)}."
        cur = get_current_mode()
        if (cur.dmPelsWidth, cur.dmPelsHeight) != (self.original.dmPelsWidth,
                                                  self.original.dmPelsHeight):
            return False, (f"La resolución quedó en {cur.dmPelsWidth} × "
                           f"{cur.dmPelsHeight}, distinta de la original.")
        self.changed = False
        return True, f"Resolución restaurada a {cur.dmPelsWidth} × {cur.dmPelsHeight}."


# --------------------------------------------------------------------------
# Efectos visuales de Windows
# --------------------------------------------------------------------------
# Se usan las funciones documentadas de SystemParametersInfo (las mismas que
# usan "Opciones de rendimiento" y Accesibilidad > Efectos visuales). Esos
# cambios se aplican a la sesión actual y NO se escriben en tu perfil
# (sin SPIF_UPDATEINIFILE), así que si algo falla, cerrar sesión o reiniciar
# los deja como estaban.
# Única excepción: la transparencia, que Windows solo guarda en el valor de
# Registro HKCU\...\Themes\Personalize\EnableTransparency.
#
# Se desmarcan TODAS las casillas de Opciones de rendimiento > Efectos visuales
# (máximo rendimiento). Las que Windows guarda en el Registro (barra de tareas,
# Peek, miniaturas, selección translúcida, sombras de iconos) se escriben en
# HKCU y se restauran con su valor original exacto (o se borran si no existían).
#
# Antes de cambiar nada se guarda una copia de los valores originales en
# %LOCALAPPDATA%\OptimizadorRoblox\visual_backup.json. Esa copia:
#   - nunca se sobrescribe mientras exista (así no se guardan valores ya
#     optimizados como si fueran los originales),
#   - permite recuperar si Roblox o este programa se cierran de golpe,
#   - se borra solo cuando la restauración se verificó.
#
# No se toca nada fuera de las casillas de la lista de arriba.

SPIF_SENDCHANGE = 0x0002
SPI_GETANIMATION = 0x0048          # animar ventanas al minimizar/maximizar
SPI_SETANIMATION = 0x0049

# clave: (SPI de lectura, SPI de escritura)
SPI_BOOL_EFFECTS = {
    "menu_animation":        (0x1002, 0x1003),   # menús deslizantes
    "combobox_animation":    (0x1004, 0x1005),   # listas desplegables deslizantes
    "menu_fade":             (0x1012, 0x1013),   # desvanecer menús
    "selection_fade":        (0x1014, 0x1015),   # desvanecer elemento tras clic
    "tooltip_animation":     (0x1016, 0x1017),   # animación de información en pantalla
    "tooltip_fade":          (0x1018, 0x1019),   # desvanecer información en pantalla
    "cursor_shadow":         (0x101A, 0x101B),   # sombra del puntero
    "window_shadow":         (0x1024, 0x1025),   # sombras bajo las ventanas
    "client_area_animation": (0x1042, 0x1043),   # Accesibilidad > Efectos de animación
    "listbox_smooth_scroll": (0x1006, 0x1007),   # desplazamiento suave de listas
}
# Estos dos reciben el valor en uiParam al escribirse (no en pvParam).
SPI_UIPARAM_EFFECTS = {
    "drag_full_windows": (0x0026, 0x0025),       # mostrar contenido al arrastrar ventanas
    "font_smoothing":    (0x004A, 0x004B),       # suavizar bordes de fuentes
}
_SPI_IDS = {**SPI_BOOL_EFFECTS, **SPI_UIPARAM_EFFECTS}

# Casillas que Windows solo guarda en el Registro (HKCU):
# clave: (subclave, valor, valor optimizado, etiqueta)
_EXPLORER_ADV = r"Software\Microsoft\Windows\CurrentVersion\Explorer\Advanced"
REG_EFFECTS = {
    "taskbar_animations":   (_EXPLORER_ADV, "TaskbarAnimations", 0, "animaciones de la barra de tareas"),
    "translucent_select":   (_EXPLORER_ADV, "ListviewAlphaSelect", 0, "rectángulo de selección translúcido"),
    "icon_label_shadows":   (_EXPLORER_ADV, "ListviewShadow", 0, "sombras de etiquetas de iconos"),
    "thumbnails":           (_EXPLORER_ADV, "IconsOnly", 1, "miniaturas en lugar de iconos"),  # 1 = solo iconos
    "peek":                 (r"Software\Microsoft\Windows\DWM", "EnableAeroPeek", 0, "Peek"),
    "taskbar_thumb_cache":  (r"Software\Microsoft\Windows\DWM", "AlwaysHibernateThumbnails", 0,
                             "miniaturas guardadas de la barra de tareas"),
}
_ALL_KEYS = (["window_animation"] + list(SPI_BOOL_EFFECTS) + list(SPI_UIPARAM_EFFECTS))

EFFECT_LABELS = {
    "window_animation": "animar ventanas",
    "menu_animation": "animación de menús",
    "combobox_animation": "animación de listas",
    "menu_fade": "desvanecer menús",
    "selection_fade": "desvanecer selección",
    "tooltip_animation": "animación de sugerencias",
    "tooltip_fade": "desvanecer sugerencias",
    "cursor_shadow": "sombra del puntero",
    "window_shadow": "sombras de ventanas",
    "client_area_animation": "efectos de animación",
    "listbox_smooth_scroll": "desplazamiento suave de listas",
    "drag_full_windows": "contenido al arrastrar ventanas",
    "font_smoothing": "suavizado de fuentes",
}

PERSONALIZE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
TRANSPARENCY_VALUE = "EnableTransparency"

BACKUP_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "OptimizadorRoblox")
BACKUP_FILE = os.path.join(BACKUP_DIR, "visual_backup.json")


class ANIMATIONINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("iMinAnimate", ctypes.c_int)]


user32.SystemParametersInfoW.argtypes = [
    wintypes.UINT, wintypes.UINT, wintypes.LPVOID, wintypes.UINT]
user32.SystemParametersInfoW.restype = wintypes.BOOL
user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t


def _spi_get(key):
    """Valor actual (True/False) del efecto, o None si no se pudo leer."""
    try:
        if key == "window_animation":
            ai = ANIMATIONINFO(ctypes.sizeof(ANIMATIONINFO), 0)
            ok = user32.SystemParametersInfoW(
                SPI_GETANIMATION, ai.cbSize, ctypes.byref(ai), 0)
            return bool(ai.iMinAnimate) if ok else None
        val = wintypes.BOOL(0)
        ok = user32.SystemParametersInfoW(
            _SPI_IDS[key][0], 0, ctypes.byref(val), 0)
        return bool(val.value) if ok else None
    except Exception:  # noqa: BLE001
        return None


def _spi_set(key, value):
    """Cambia el efecto solo en la sesión actual. True si Windows lo aceptó."""
    try:
        if key == "window_animation":
            ai = ANIMATIONINFO(ctypes.sizeof(ANIMATIONINFO), 1 if value else 0)
            return bool(user32.SystemParametersInfoW(
                SPI_SETANIMATION, ai.cbSize, ctypes.byref(ai), SPIF_SENDCHANGE))
        if key in SPI_UIPARAM_EFFECTS:
            return bool(user32.SystemParametersInfoW(
                SPI_UIPARAM_EFFECTS[key][1], 1 if value else 0, None, SPIF_SENDCHANGE))
        return bool(user32.SystemParametersInfoW(
            SPI_BOOL_EFFECTS[key][1], 0, 1 if value else 0, SPIF_SENDCHANGE))
    except Exception:  # noqa: BLE001
        return False


def _get_transparency():
    """{'present': False} si el valor no existe, o {'present': True, 'value': n}."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY, 0,
                            winreg.KEY_READ) as k:
            value, _ = winreg.QueryValueEx(k, TRANSPARENCY_VALUE)
        return {"present": True, "value": int(value)}
    except FileNotFoundError:
        return {"present": False}


def _set_transparency(state):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY, 0,
                        winreg.KEY_SET_VALUE) as k:
        if state["present"]:
            winreg.SetValueEx(k, TRANSPARENCY_VALUE, 0, winreg.REG_DWORD,
                              int(state["value"]))
        else:
            try:
                winreg.DeleteValue(k, TRANSPARENCY_VALUE)
            except FileNotFoundError:
                pass
    # Avisa a Windows para que aplique el cambio de inmediato (igual que Configuración).
    result = ctypes.c_size_t(0)
    user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, "ImmersiveColorSet",
                               0x0002, 2000, ctypes.byref(result))


def _reg_get(key):
    """Estado de una casilla guardada en el Registro (ver REG_EFFECTS)."""
    subkey, name = REG_EFFECTS[key][0], REG_EFFECTS[key][1]
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as k:
            value, _ = winreg.QueryValueEx(k, name)
        return {"present": True, "value": int(value)}
    except FileNotFoundError:
        return {"present": False}


def _reg_set(key, state):
    subkey, name = REG_EFFECTS[key][0], REG_EFFECTS[key][1]
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0,
                            winreg.KEY_SET_VALUE) as k:
        if state["present"]:
            winreg.SetValueEx(k, name, 0, winreg.REG_DWORD, int(state["value"]))
        else:
            try:
                winreg.DeleteValue(k, name)
            except FileNotFoundError:
                pass


class VisualEffectsManager:
    """Reduce efectos visuales y restaura EXACTAMENTE los valores originales."""

    def __init__(self):
        self.original = None     # copia de los valores originales (dict)
        self.active = False      # True = hay cambios pendientes de restaurar
        self._lock = threading.RLock()

    # -- copia de seguridad ----------------------------------------------------
    @staticmethod
    def _write_backup(data):
        os.makedirs(BACKUP_DIR, exist_ok=True)
        tmp = BACKUP_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, BACKUP_FILE)     # escritura atómica

    @staticmethod
    def _load_backup():
        """None si no hay copia. Lanza error si existe pero no se puede leer."""
        if not os.path.exists(BACKUP_FILE):
            return None
        with open(BACKUP_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
        spi = data["spi"]
        if not isinstance(spi, dict):
            raise ValueError("formato no válido")
        clean = {}
        for key, val in spi.items():
            if key in _ALL_KEYS:
                if not isinstance(val, bool):
                    raise ValueError("formato no válido")
                clean[key] = val
        out = {"version": 1, "spi": clean}
        t = data.get("transparency")
        if t is not None:
            if not isinstance(t, dict) or not isinstance(t.get("present"), bool):
                raise ValueError("formato no válido")
            if t["present"]:
                if isinstance(t.get("value"), bool) or not isinstance(t.get("value"), int):
                    raise ValueError("formato no válido")
                out["transparency"] = {"present": True, "value": t["value"]}
            else:
                out["transparency"] = {"present": False}
        reg = data.get("registry")
        if reg is not None:
            if not isinstance(reg, dict):
                raise ValueError("formato no válido")
            clean_reg = {}
            for key, st in reg.items():
                if key not in REG_EFFECTS:
                    continue
                if not isinstance(st, dict) or not isinstance(st.get("present"), bool):
                    raise ValueError("formato no válido")
                if st["present"]:
                    if isinstance(st.get("value"), bool) or not isinstance(st.get("value"), int):
                        raise ValueError("formato no válido")
                    clean_reg[key] = {"present": True, "value": st["value"]}
                else:
                    clean_reg[key] = {"present": False}
            out["registry"] = clean_reg
        return out

    @staticmethod
    def _snapshot():
        spi = {}
        for key in _ALL_KEYS:
            val = _spi_get(key)
            if val is not None:       # lo que no se puede leer, no se toca
                spi[key] = val
        data = {"version": 1, "spi": spi}
        try:
            data["transparency"] = _get_transparency()
        except Exception:  # noqa: BLE001
            pass                      # sin lectura no hay cambio ni restauración
        reg = {}
        for key in REG_EFFECTS:
            try:
                reg[key] = _reg_get(key)
            except Exception:  # noqa: BLE001
                pass
        data["registry"] = reg
        return data

    # -- cambios verificados -------------------------------------------------------
    @staticmethod
    def _set_verified(key, value):
        return _spi_set(key, value) and _spi_get(key) == value

    @staticmethod
    def _set_reg_verified(key, state):
        try:
            _reg_set(key, state)
            return _reg_get(key) == state
        except Exception:  # noqa: BLE001
            return False

    @staticmethod
    def _set_transparency_verified(state):
        try:
            _set_transparency(state)
            return _get_transparency() == state
        except Exception:  # noqa: BLE001
            return False

    # -- API pública -----------------------------------------------------------------
    def apply(self):
        with self._lock:
            try:
                data = self._load_backup()
            except Exception as exc:  # noqa: BLE001
                return False, (f"No se tocaron los efectos visuales: la copia de "
                               f"seguridad está dañada ({exc}). Revisa o borra "
                               f"{BACKUP_FILE}")
            if data is None:          # primera vez: se guardan los originales
                data = self._snapshot()
                if (not data["spi"] and "transparency" not in data
                        and not data["registry"]):
                    return False, ("No se tocaron los efectos visuales: no se pudo "
                                   "leer ningún ajuste actual.")
                try:
                    self._write_backup(data)
                except Exception as exc:  # noqa: BLE001
                    return False, ("No se tocaron los efectos visuales: no se pudo "
                                   f"guardar la copia de seguridad ({exc}).")
            # Si ya había copia (sesión anterior interrumpida) se conservan sus
            # valores originales y NO se vuelve a leer el estado actual.
            self.original = data
            self.active = True

            failed, changed = [], 0
            for key, orig in data["spi"].items():
                if orig:              # solo se apaga lo que estaba encendido
                    changed += 1
                    if not self._set_verified(key, False):
                        failed.append(EFFECT_LABELS[key])
            t = data.get("transparency")
            if t is not None and not (t["present"] and t["value"] == 0):
                changed += 1
                if not self._set_transparency_verified({"present": True, "value": 0}):
                    failed.append("transparencia")
            for key in data.get("registry", {}):
                optimized = {"present": True, "value": REG_EFFECTS[key][2]}
                try:
                    cur = _reg_get(key)
                except Exception:  # noqa: BLE001
                    cur = None
                if cur != optimized:
                    changed += 1
                    if not self._set_reg_verified(key, optimized):
                        failed.append(REG_EFFECTS[key][3])

            if failed:
                return False, "Efectos visuales: no se pudo desactivar " + ", ".join(failed) + "."
            if changed == 0:
                return True, "Efectos visuales: ya estaban desactivados."
            return True, f"Efectos visuales reducidos ({changed} ajustes verificados)."

    def restore(self):
        with self._lock:
            if not self.active or self.original is None:
                return True, ""
            data = self.original
            failed = []
            for key, orig in data["spi"].items():
                if _spi_get(key) != orig and not self._set_verified(key, orig):
                    failed.append(EFFECT_LABELS[key])
            t = data.get("transparency")
            if t is not None:
                try:
                    cur = _get_transparency()
                except Exception:  # noqa: BLE001
                    cur = None
                if cur != t and not self._set_transparency_verified(t):
                    failed.append("transparencia")
            for key, orig in data.get("registry", {}).items():
                try:
                    cur = _reg_get(key)
                except Exception:  # noqa: BLE001
                    cur = None
                if cur != orig and not self._set_reg_verified(key, orig):
                    failed.append(REG_EFFECTS[key][3])
            if failed:
                return False, "No se pudieron restaurar: " + ", ".join(failed) + "."
            try:
                os.remove(BACKUP_FILE)
            except FileNotFoundError:
                pass
            except OSError as exc:
                return False, ("Efectos restaurados, pero no se pudo borrar la copia "
                               f"de seguridad ({exc}).")
            self.active = False
            self.original = None
            return True, "Efectos visuales restaurados a su configuración original."

    def recover(self):
        """Al iniciar: restaura si una sesión anterior dejó cambios sin revertir."""
        with self._lock:
            try:
                data = self._load_backup()
            except Exception as exc:  # noqa: BLE001
                return False, (f"Hay una copia de seguridad visual ilegible ({exc}): "
                               f"{BACKUP_FILE}")
            if data is None:
                return True, ""
            self.original = data
            self.active = True
            ok, msg = self.restore()
            return ok, ("Recuperación: " + msg) if msg else msg


# --------------------------------------------------------------------------
# Procesos
# --------------------------------------------------------------------------
def find_roblox_pids():
    """PIDs de los procesos que ejecutan el juego (no el launcher)."""
    pids = []
    for p in psutil.process_iter(["pid", "name"]):
        try:
            name = (p.info["name"] or "").lower()
            if name == GAME_EXE:
                pids.append(p.info["pid"])
            elif name == UWP_EXE:
                if "roblox" in (p.exe() or "").lower():
                    pids.append(p.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return pids


def set_high_priority(pid):
    """Pone prioridad Alta (nunca Tiempo real) y comprueba que se aplicó."""
    try:
        proc = psutil.Process(pid)
        proc.nice(psutil.HIGH_PRIORITY_CLASS)
        if proc.nice() == psutil.HIGH_PRIORITY_CLASS:
            return True, "ok"
        return False, "Windows no mantuvo la prioridad Alta"
    except psutil.NoSuchProcess:
        return False, "el proceso ya se cerró"
    except psutil.AccessDenied:
        return False, "acceso denegado (Windows o Roblox bloquean el cambio)"
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)


# --------------------------------------------------------------------------
# Iniciar Roblox (cliente oficial ya instalado; no descarga ni instala nada)
# --------------------------------------------------------------------------
# Método principal: el protocolo "roblox-player" que el propio Roblox registra
# en Windows. "launchmode:app" abre la aplicación de escritorio sin entrar a
# ningún juego. Si no está, se usa el acceso directo "Roblox Player" del Menú
# Inicio y, por último, la versión de Microsoft Store.
LAUNCH_URI = "roblox-player:1+launchmode:app"
STORE_PACKAGE_DIR = "ROBLOXCORPORATION.ROBLOX_55nm5eh3cm0pr"
STORE_LAUNCH = r"shell:AppsFolder\ROBLOXCORPORATION.ROBLOX_55nm5eh3cm0pr!App"
LAUNCH_TIMEOUT = 90          # segundos de espera a que aparezca el juego


def _protocol_handler_ok():
    """True si Roblox está registrado y su ejecutable existe todavía."""
    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT,
                            r"roblox-player\shell\open\command") as k:
            command, _ = winreg.QueryValueEx(k, "")
    except OSError:
        return False
    command = (command or "").strip()
    if command.startswith('"'):
        exe = command[1:].split('"', 1)[0]
    else:
        exe = command.split(" ", 1)[0]
    return bool(exe) and os.path.isfile(exe)


def _find_start_menu_shortcut():
    roots = [
        os.path.join(os.environ.get("APPDATA", ""), "Microsoft", "Windows",
                     "Start Menu", "Programs"),
        os.path.join(os.environ.get("PROGRAMDATA", ""), "Microsoft", "Windows",
                     "Start Menu", "Programs"),
    ]
    for root in roots:
        if not root or not os.path.isdir(root):
            continue
        for folder, _dirs, files in os.walk(root):
            for name in files:
                if name.lower() == "roblox player.lnk":
                    return os.path.join(folder, name)
    return None


def find_launch_method():
    """(tipo, destino) del primer método disponible, o None si no hay Roblox."""
    if _protocol_handler_ok():
        return "protocolo", LAUNCH_URI
    shortcut = _find_start_menu_shortcut()
    if shortcut:
        return "acceso directo", shortcut
    packages = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Packages",
                            STORE_PACKAGE_DIR)
    if os.path.isdir(packages):
        return "Microsoft Store", STORE_LAUNCH
    return None


def start_roblox():
    """Abre el cliente oficial. Devuelve (ok, mensaje)."""
    method = find_launch_method()
    if method is None:
        return False, ("No se encontró Roblox instalado en este equipo. "
                       "Instálalo desde roblox.com y vuelve a intentarlo.")
    _kind, target = method
    try:
        os.startfile(target)
    except OSError as exc:
        return False, f"No se pudo iniciar Roblox: {exc}"
    return True, "Roblox se está abriendo..."


# --------------------------------------------------------------------------
# Trabajador en segundo plano
# --------------------------------------------------------------------------
class Worker(threading.Thread):
    def __init__(self, post):
        super().__init__(daemon=True)
        self.post = post                  # post(estado, detalle="")
        self.stop = threading.Event()
        self.res = ResolutionManager()
        self.vis = VisualEffectsManager()
        self.roblox_running = False       # lo lee el botón «Iniciar Roblox»

    # -- ciclo principal ---------------------------------------------------
    def run(self):
        active = False
        handled = set()
        self.post(ST_WAITING)
        try:
            self._recover_visuals()
            while not self.stop.is_set():
                try:
                    pids = find_roblox_pids()
                    self.roblox_running = bool(pids)
                    if not active:
                        if pids:
                            active = True
                            handled = set()
                            self._optimize(pids, handled)
                    elif not pids:
                        self._on_closed()
                        active = False
                    else:
                        new = [p for p in pids if p not in handled]
                        if new:
                            ok, msg = self._set_priority(new, handled)
                            self.post(ST_DONE if ok else ST_PARTIAL,
                                      "Nuevo proceso de Roblox: " + msg)
                except Exception as exc:  # noqa: BLE001  (nunca cerrar por un error)
                    self.post("Ocurrió un error.", f"{type(exc).__name__}: {exc}")
                self.stop.wait(POLL_SECONDS)
        finally:
            self._restore_quietly()

    # -- optimización inicial ------------------------------------------------
    def _optimize(self, pids, handled):
        self.post(ST_DETECTED)
        self.stop.wait(0.6)

        self.post(ST_RESOLUTION)
        try:
            ok_res, msg_res = self.res.apply()
        except Exception as exc:  # noqa: BLE001
            ok_res, msg_res = False, f"Error al cambiar la resolución: {exc}"

        self.post(ST_PRIORITY, msg_res)
        ok_pri, msg_pri = self._set_priority(pids, handled)

        self.post(ST_VISUAL, f"{msg_res}\nPrioridad: {msg_pri}")
        try:
            ok_vis, msg_vis = self.vis.apply()
        except Exception as exc:  # noqa: BLE001
            ok_vis, msg_vis = False, f"Error en los efectos visuales: {exc}"

        detail = f"{msg_res}\nPrioridad: {msg_pri}\n{msg_vis}"
        self.post(ST_DONE if (ok_res and ok_pri and ok_vis) else ST_PARTIAL, detail)

    def _recover_visuals(self):
        """Si una sesión anterior se cortó sin restaurar y Roblox ya no está
        abierto, devuelve los efectos visuales a su estado original."""
        try:
            if find_roblox_pids():
                return    # Roblox sigue abierto: se reutiliza la copia al optimizar
            ok, msg = self.vis.recover()
            if msg:
                self.post(ST_WAITING, msg)
        except Exception as exc:  # noqa: BLE001
            self.post(ST_WAITING, f"No se pudo revisar la copia visual: {exc}")

    def _set_priority(self, pids, handled):
        results = []
        all_ok = True
        for pid in pids:
            handled.add(pid)
            ok, msg = False, ""
            for attempt in range(PRIORITY_RETRIES):
                ok, msg = set_high_priority(pid)
                if ok or "se cerró" in msg or self.stop.is_set():
                    break
                self.stop.wait(1.0)
            all_ok = all_ok and ok
            results.append("Alta (verificada)" if ok else f"falló ({msg})")
        return all_ok, "; ".join(results)

    # -- Roblox se cerró -------------------------------------------------------
    def _on_closed(self):
        if self.res.changed or self.vis.active:
            self.post(ST_RESTORING)
            parts = []
            if self.res.changed:
                parts.append(self._restore_with_retries()[1])
            if self.vis.active:
                parts.append(self._restore_visuals_with_retries()[1])
            self.post(ST_WAITING, "\n".join(p for p in parts if p))
        else:
            self.post(ST_WAITING)

    def _restore_visuals_with_retries(self):
        ok, msg = False, ""
        for _ in range(3):
            try:
                ok, msg = self.vis.restore()
            except Exception as exc:  # noqa: BLE001
                ok, msg = False, f"Error al restaurar efectos visuales: {exc}"
            if ok:
                break
            self.stop.wait(1.0)
        return ok, msg

    def _restore_with_retries(self):
        ok, msg = False, ""
        for _ in range(3):
            try:
                ok, msg = self.res.restore()
            except Exception as exc:  # noqa: BLE001
                ok, msg = False, f"Error al restaurar: {exc}"
            if ok:
                break
            self.stop.wait(1.0)
        return ok, msg

    def _restore_quietly(self):
        if self.res.changed:
            try:
                self.res.restore()
            except Exception:  # noqa: BLE001
                pass
        if self.vis.active:
            try:
                self.vis.restore()
            except Exception:  # noqa: BLE001
                pass

    def restore_now(self):
        self._restore_quietly()


# --------------------------------------------------------------------------
# Interfaz
# --------------------------------------------------------------------------
class App:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Optimizador de Roblox")
        self.root.geometry("420x320")
        self.closing = False
        self.root.resizable(False, False)

        # Botón «Iniciar Roblox» (se empaqueta primero, abajo, para que siempre se vea)
        self.launching = False
        self.launch_started = 0.0
        self._btn_state = None
        self.launch_q = queue.Queue()
        self.launch_msg = tk.Label(self.root, text="", font=("Segoe UI", 9),
                                   fg="#555555", wraplength=390, justify="center")
        self.launch_msg.pack(side="bottom", pady=(0, 12), padx=15)
        self.launch_btn = tk.Button(self.root, text="Iniciar Roblox", width=24,
                                    font=("Segoe UI", 10, "bold"),
                                    command=self.on_launch)
        self.launch_btn.pack(side="bottom", pady=(8, 6))

        self.status = tk.Label(self.root, text=ST_WAITING,
                               font=("Segoe UI", 13, "bold"),
                               wraplength=390, justify="center")
        self.status.pack(pady=(26, 8), padx=15)

        self.detail = tk.Label(self.root, text="", font=("Segoe UI", 9),
                               fg="#555555", wraplength=390, justify="center")
        self.detail.pack(padx=15)

        self.q = queue.Queue()
        self.worker = Worker(self._post)
        atexit.register(self.worker.restore_now)
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.worker.start()
        self.root.after(300, self.drain)

    def _post(self, status, detail=""):
        """Envía el estado a la ventana (igual que antes) y lo anota en el registro."""
        log.info("%s%s", status, (" | " + detail.replace("\n", " / ")) if detail else "")
        self.q.put((status, detail))

    def drain(self):
        last = None
        try:
            while True:
                last = self.q.get_nowait()
        except queue.Empty:
            pass
        if last is not None:
            self.status.config(text=last[0])
            self.detail.config(text=last[1])
        self.update_launch_ui()
        self.root.after(300, self.drain)

    # -- botón «Iniciar Roblox» ---------------------------------------------------
    def on_launch(self):
        if self.launching or self.closing:
            return                      # ya se está iniciando: ignorar clics repetidos
        self.launching = True
        self.launch_started = time.monotonic()
        self.launch_msg.config(text="", fg="#555555")
        self._set_button("Iniciando Roblox...", False)
        threading.Thread(target=self._launch_thread, daemon=True).start()

    def _launch_thread(self):
        try:
            if find_roblox_pids():      # nunca abrir una segunda instancia
                self.launch_q.put(("already", "Roblox ya está abierto. Las "
                                   "optimizaciones se aplican automáticamente."))
                return
            ok, msg = start_roblox()
            self.launch_q.put(("started" if ok else "error", msg))
        except Exception as exc:  # noqa: BLE001
            self.launch_q.put(("error", f"No se pudo iniciar Roblox: {exc}"))

    def _set_button(self, text, enabled):
        state = (text, enabled)
        if state != self._btn_state:
            self._btn_state = state
            self.launch_btn.config(text=text, state="normal" if enabled else "disabled")

    def update_launch_ui(self):
        try:
            while True:
                kind, msg = self.launch_q.get_nowait()
                if kind in ("error", "already"):
                    self.launching = False
                self.launch_msg.config(
                    text=msg, fg="#b00020" if kind == "error" else "#555555")
        except queue.Empty:
            pass
        running = self.worker.roblox_running
        if self.launching:
            if running:
                self.launching = False
                self.launch_msg.config(text="Roblox iniciado.", fg="#555555")
            elif time.monotonic() - self.launch_started > LAUNCH_TIMEOUT:
                self.launching = False
                self.launch_msg.config(
                    text=(f"Roblox no apareció tras {LAUNCH_TIMEOUT} s. Puede estar "
                          "actualizándose; revisa su ventana o vuelve a intentarlo."),
                    fg="#b00020")
        if self.launching:
            self._set_button("Iniciando Roblox...", False)
        elif running:
            self._set_button("Roblox en ejecución", False)
        else:
            self._set_button("Iniciar Roblox", True)

    def close(self):
        if self.closing:
            return
        self.closing = True
        self.status.config(text="Cerrando...")
        self.worker.stop.set()
        # El hilo restaura resolución y efectos visuales al terminar. Se espera
        # atendiendo la ventana: Windows avisa a todas las ventanas de los
        # cambios visuales y, si esta no responde, la restauración se retrasa.
        deadline = time.monotonic() + 15
        while self.worker.is_alive() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(0.05)
        self.root.destroy()

    def run(self):
        self.root.mainloop()


# --------------------------------------------------------------------------
# Arranque
# --------------------------------------------------------------------------
_mutex_handle = None


def ensure_single_instance():
    """Evita dos instancias (se confundirían al guardar la resolución original)."""
    global _mutex_handle
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    _mutex_handle = kernel32.CreateMutexW(None, False, "Local\\OptimizadorRobloxUnico")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        ctypes.windll.user32.MessageBoxW(
            0, "El optimizador ya se está ejecutando.", "Optimizador de Roblox", 0x40)
        sys.exit(0)


def set_dpi_awareness():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:  # noqa: BLE001
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:  # noqa: BLE001
            pass


def _tk_callback_error(self, exc, val, tb):
    log.error("Error en la interfaz", exc_info=(exc, val, tb))


if __name__ == "__main__":
    relaunch_without_console()          # antes de crear nada: la copia con consola termina
    try:
        log.info("Inicio del optimizador")
        ensure_single_instance()
        set_dpi_awareness()
        tk.Tk.report_callback_exception = _tk_callback_error
        App().run()
        log.info("Cierre del optimizador")
    except Exception as exc:  # noqa: BLE001
        log.exception("Error fatal")
        _fatal(f"El optimizador no pudo iniciarse: {type(exc).__name__}: {exc}")
