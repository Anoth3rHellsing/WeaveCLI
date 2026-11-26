"""Reiniciar el cliente de Weave, p. ej. tras fusionar una mejora de su propio núcleo.

El código nuevo del servidor (.py) solo se carga en un proceso nuevo. El cliente
viejo lanza el nuevo y se apaga; el nuevo espera (`--esperar`) a que el puerto
quede libre. Cómo se lanza depende de cómo está instalado:

- Windows, con la tarea programada «Weave panel» en modo cola (Queue): se le pide
  que arranque y Windows la encola hasta que la vieja termine. Así el cliente
  nuevo sigue siendo hijo del Programador de tareas, como al iniciar sesión.
- macOS, con el LaunchAgent: `launchctl kickstart -k`, que lo para y lo vuelve
  a arrancar.
- Si no: un proceso suelto que espera el puerto.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
TAREA = "Weave panel"
ETIQUETA_MAC = "com.weave.panel"
ESPERA = 30


def _tarea_en_cola():
    """True si la tarea programada existe y encola instancias nuevas (MultipleInstancesPolicy=Queue)."""
    try:
        r = subprocess.run(["schtasks", "/query", "/tn", TAREA, "/xml"], capture_output=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    if r.returncode != 0:
        return False
    xml = r.stdout.decode("utf-16", errors="ignore") if r.stdout[:2] in (b"\xff\xfe", b"\xfe\xff") else \
        r.stdout.decode("utf-8", errors="ignore")
    return bool(re.search(r"<MultipleInstancesPolicy>\s*Queue\s*</MultipleInstancesPolicy>", xml))


def _launch_agent():
    return (Path.home() / "Library" / "LaunchAgents" / f"{ETIQUETA_MAC}.plist").is_file()


def _python():
    p = sys.executable
    if os.name == "nt" and p.lower().endswith("pythonw.exe"):
        p = p[:-len("pythonw.exe")] + "python.exe"
    return p


def orden_de_arranque(puerto, esperar=0, python=None):
    """(carpeta, orden) para arrancar el cliente. Siempre por el guardián (guardian.py), que lo levanta
    en modo seguro o con una copia de rescate si no arranca. Desde una copia de rescate, lo que se
    arranca es la instalación de verdad (WEAVE_REPARAR): así se comprueba si ya quedó reparada."""
    raiz = Path(os.environ.get("WEAVE_REPARAR") or RAIZ)
    base = [python or _python(), "-X", "utf8", "-u"]
    cola = ["panel", "--puerto", str(puerto), "--esperar", str(esperar)]
    if (raiz / "guardian.py").is_file():
        return raiz, base + [str(raiz / "guardian.py")] + cola
    return raiz, base + ["-m", "weave"] + cola


def _suelto(puerto):
    """Un cliente nuevo como proceso suelto, que espera a que el puerto quede libre."""
    casa = Path.home() / ".weave"
    casa.mkdir(parents=True, exist_ok=True)
    registro = open(casa / "panel.log", "ab")
    raiz, cmd = orden_de_arranque(puerto, ESPERA)
    opciones = {"cwd": str(raiz), "stdout": registro, "stderr": subprocess.STDOUT, "stdin": subprocess.DEVNULL}
    if os.name == "nt":
        base = 0x00000008 | 0x00000200 | 0x08000000  # DETACHED, NEW_PROCESS_GROUP, NO_WINDOW
        try:  # fuera del job del proceso viejo, si Windows lo permite
            subprocess.Popen(cmd, creationflags=base | 0x01000000, **opciones)  # BREAKAWAY_FROM_JOB
            return
        except OSError:
            opciones["creationflags"] = base
    else:
        opciones["start_new_session"] = True
    subprocess.Popen(cmd, **opciones)


def lanzar_nuevo(puerto):
    """Deja en marcha el cliente que sustituirá al actual. Devuelve cómo se lanzó."""
    if os.name == "nt" and _tarea_en_cola():
        r = subprocess.run(["schtasks", "/run", "/tn", TAREA], capture_output=True, timeout=20)
        if r.returncode == 0:
            return "tarea programada (en cola)"
    if sys.platform == "darwin" and _launch_agent():
        # kickstart -k mata al actual y lo vuelve a arrancar: nada más que hacer aquí
        subprocess.Popen(["launchctl", "kickstart", "-k", f"gui/{os.getuid()}/{ETIQUETA_MAC}"],
                         start_new_session=True)
        return "launchctl"
    _suelto(puerto)
    return "proceso suelto"
