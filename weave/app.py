"""Weave en su propia ventana (pywebview), sin pasar por el navegador.

    python -m weave app            abre la ventana; si el cliente no está en marcha, lo arranca

La ventana solo muestra el cliente (http://127.0.0.1:8765). Cerrarla no para el
cliente ni las tareas que estén trabajando: siguen en segundo plano y la próxima
ventana las encuentra igual. Recuerda su tamaño y posición en ~/.weave/ventana.json.

pywebview es una dependencia opcional (la única fuera de la librería estándar,
aprobada por el usuario el 25-11-2026). El instalador la pone en un entorno
virtual propio, ~/.weave/venv; si falta, `weave app` abre el navegador.
"""

import json
import os
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
CASA = Path.home() / ".weave"
ICONO = Path(__file__).resolve().parent / "vista" / "weave.ico"
TITULO = "Weave"
FONDO = "#07050c"  # --bg del panel: sin destello blanco al abrir
TAMANO = (1280, 820)
MINIMO = (720, 480)

_mutex = None  # en Windows, el cerrojo de una sola ventana vive lo que el proceso


def url_de(puerto):
    return f"http://127.0.0.1:{puerto}/"


def panel_vivo(puerto, espera=1.5):
    try:
        with urllib.request.urlopen(url_de(puerto) + "api/modelos", timeout=espera) as r:
            return r.status == 200
    except OSError:
        return False


def arrancar_panel(puerto, casa=CASA):
    """Arranca el cliente en segundo plano, sin ventana y sin atarlo a esta ventana."""
    vbs = casa / "panel.vbs"  # el del instalador: además asegura el gateway de Hermes
    if os.name == "nt" and vbs.is_file():
        subprocess.Popen(["wscript.exe", "//B", "//Nologo", str(vbs)], cwd=str(RAIZ))
        return
    casa.mkdir(parents=True, exist_ok=True)
    registro = open(casa / "panel.log", "ab")
    opciones = {"cwd": str(RAIZ), "stdout": registro, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        opciones["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED, NEW_GROUP, NO_WINDOW
    else:
        opciones["start_new_session"] = True
    python = sys.executable
    if os.name == "nt" and python.lower().endswith("pythonw.exe"):
        python = python[:-len("pythonw.exe")] + "python.exe"
    from weave import reinicio
    raiz, orden = reinicio.orden_de_arranque(puerto, 0, python)   # por el guardián: si no arranca, modo seguro o rescate
    opciones["cwd"] = str(raiz)
    subprocess.Popen(orden, **opciones)


def esperar_panel(puerto, segundos=25):
    fin = time.monotonic() + segundos
    while time.monotonic() < fin:
        if panel_vivo(puerto, espera=1):
            return True
        time.sleep(0.25)
    return False


def leer_geometria(ruta):
    """Tamaño y posición guardados; descarta lo que no tenga sentido."""
    try:
        g = json.loads(Path(ruta).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(g, dict):
        return {}
    limpio = {}
    for k in ("width", "height", "x", "y"):
        if isinstance(g.get(k), int) and not isinstance(g.get(k), bool):
            limpio[k] = g[k]
    if limpio.get("width", 0) < MINIMO[0] or limpio.get("height", 0) < MINIMO[1]:
        limpio.pop("width", None)
        limpio.pop("height", None)
    if "x" not in limpio or "y" not in limpio or not _punto_visible(limpio["x"], limpio["y"]):
        limpio.pop("x", None)
        limpio.pop("y", None)
    return limpio


def guardar_geometria(ruta, ventana):
    try:
        g = {"width": int(ventana.width), "height": int(ventana.height), "x": int(ventana.x), "y": int(ventana.y)}
    except (AttributeError, TypeError, ValueError):
        return
    if g["x"] <= -10000 or g["y"] <= -10000:  # minimizada: Windows la pone en -32000
        return
    try:
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        Path(ruta).write_text(json.dumps(g), encoding="utf-8")
    except OSError:
        pass


def _punto_visible(x, y):
    """Que la esquina de la ventana caiga en algún monitor (por si se desconectó uno)."""
    if os.name != "nt":
        return -10000 < x < 100000 and -10000 < y < 100000
    try:
        import ctypes
        from ctypes import wintypes
        p = wintypes.POINT(x + 40, y + 20)  # un poco dentro de la barra de título
        return bool(ctypes.windll.user32.MonitorFromPoint(p, 0))  # 0: MONITOR_DEFAULTTONULL
    except (OSError, AttributeError):
        return True


def ya_abierta():
    """En Windows, si ya hay una ventana de Weave, la trae al frente y devuelve True."""
    global _mutex
    if os.name != "nt":
        return False
    try:
        import ctypes
        k32, u32 = ctypes.windll.kernel32, ctypes.windll.user32
        k32.CreateMutexW.restype = ctypes.c_void_p
        _mutex = k32.CreateMutexW(None, False, "Local\\WeaveApp")
        if k32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
            return False
        u32.FindWindowW.restype = ctypes.c_void_p
        h = u32.FindWindowW(None, TITULO)
        if h:
            u32.ShowWindow(ctypes.c_void_p(h), 9)  # SW_RESTORE
            u32.SetForegroundWindow(ctypes.c_void_p(h))
        return True
    except (OSError, AttributeError):
        return False


def _identidad_windows():
    """Botón propio en la barra de tareas (con el icono de Weave, no el de Python)."""
    if os.name == "nt":
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Weave.Cliente")
        except (OSError, AttributeError):
            pass


def abrir(puerto=8765, casa=CASA, webview=None):
    if not panel_vivo(puerto):
        arrancar_panel(puerto, casa)
        if not esperar_panel(puerto):
            print(f"El cliente de Weave no arrancó; mira {casa / 'panel.log'}")
            return 1
    if webview is None:
        try:
            import webview
        except ImportError:
            print("Falta pywebview (lo pone el instalador en ~/.weave/venv): abro el navegador.")
            webbrowser.open(url_de(puerto))
            return 0
    if ya_abierta():
        return 0
    _identidad_windows()
    geo_ruta = casa / "ventana.json"
    geo = leer_geometria(geo_ruta)
    ventana = webview.create_window(
        TITULO, url_de(puerto),
        width=geo.get("width", TAMANO[0]), height=geo.get("height", TAMANO[1]),
        x=geo.get("x"), y=geo.get("y"), min_size=MINIMO,
        background_color=FONDO, text_select=True, zoomable=True)
    ventana.events.closing += lambda: guardar_geometria(geo_ruta, ventana)
    opciones = {"private_mode": False, "storage_path": str(casa / "webview")}  # que localStorage dure
    if ICONO.is_file():
        opciones["icon"] = str(ICONO)
    webview.start(**opciones)
    return 0
